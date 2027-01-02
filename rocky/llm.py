"""AI との通信。OpenAI 互換の POST {url}/chat/completions。

送るのは model と messages だけ（写真を付けたときは、messages に image_url で入る。temperature は設定したときだけ）。max_tokens などは、提供元とモデルの世代で
名前や可否が違い、送ると断られることがあるので送らない（Charon Core と同じ）。

キーは Authorization にだけ載せ、エラー文や記録には出さない。転送（リダイレクト）には従わない。
"""

import json
import queue
import re
import socket
import threading
import time
import urllib.error
import urllib.request

MAX_REPLY = 4 * 1024 * 1024
RETRY = {429, 502, 503, 529}  # 混雑。答えを作り始めていないので、送り直しても二重の費用になりにくい
TRIES = 3


class LLMError(Exception):
    """AI につながらない、答えない。"""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _error_text(body):
    try:
        data = json.loads(body)
        error = data.get("error", data)
        return str(error.get("message") or error.get("code") or "") if isinstance(error, dict) else str(error)
    except (ValueError, AttributeError):
        return body.decode("utf-8", "replace") if not body.lstrip().startswith(b"<") else ""


_WHY = {400: "依頼の形式か、モデルの指定が受け付けられませんでした", 401: "API キーが受け付けられませんでした", 403: "この API キーでは使えません",
        402: "残高が足りません", 404: "モデル名か接続先が見つかりません", 413: "送る文が長すぎます", 429: "混雑しているか、利用の上限に達しています"}


class LLM:
    """rocky.design に渡す llm。config は config.LLMConfig。cancelled が真を返したら、返事を待たずに終える。"""

    def __init__(self, config, cancelled=lambda: False):
        self.config, self.cancelled = config, cancelled
        self.usage = {"calls": 0, "prompt": 0, "completion": 0}  # 費用の見積もり用。答えが返った分だけ
        self._lock = threading.Lock()
        proxy = [urllib.request.ProxyHandler({})] if config.local else []  # 手元のモデルへは、代理のサーバーを通さない
        self._opener = urllib.request.build_opener(_NoRedirect, *proxy)

    def _clean(self, text):
        """相手が返した文から、キー（提供元が一部を伏せて返す物も）を消す。"""
        text = " ".join(str(text).split())
        if self.config.key:
            text = text.replace(self.config.key, "<key>")
        return re.sub(r"\b(?:sk|gsk|xai|key)-[\w*.\-]{6,}", "<key>", text)[:300]

    def _request(self, path, body, deadline):
        """deadline を必ず守る。通信の時間切れは、つなぐ・待つ・読むのそれぞれに掛かり、足すと上限を超えるので、別のスレッドで待つ。"""
        done = queue.SimpleQueue()

        def run():
            try:
                done.put((self._send(path, body, deadline), None))
            except BaseException as e:
                done.put((None, e))
        threading.Thread(target=run, daemon=True).start()
        while True:
            try:
                value, error = done.get(timeout=min(0.2, max(0.01, deadline - time.monotonic())))
            except queue.Empty:
                if self.cancelled():
                    raise LLMError("取り消しました") from None
                if time.monotonic() >= deadline:
                    raise LLMError("時間内に AI の返事がありませんでした") from None
                continue
            if error:
                raise error
            return value

    def _send(self, path, body, deadline):
        head = {"Accept": "application/json", "User-Agent": "openai-compatible-client/1.0"}  # 既定の名前は、断る提供元がある
        if self.config.key:
            head["Authorization"] = "Bearer " + self.config.key
        data = None
        if body is not None:
            data, head["Content-Type"] = json.dumps(body, ensure_ascii=False).encode(), "application/json"
        request = urllib.request.Request(self.config.url + path, data, head)
        for number in range(1, TRIES + 1):
            try:
                with self._opener.open(request, timeout=max(0.1, deadline - time.monotonic())) as reply:
                    return self._read(reply, deadline)
            except urllib.error.HTTPError as e:
                with e:
                    text, wait = _error_text(e.read(65536)), e.headers.get("Retry-After", "")
                wait = float(wait) if re.fullmatch(r"\d{1,4}(\.\d+)?", wait) else 2.0 ** number
                if e.code in RETRY and number < TRIES and "quota" not in text.lower() and time.monotonic() + wait < deadline:
                    time.sleep(wait)
                    if self.cancelled():  # 誰も待っていない依頼を送り直さない
                        raise LLMError("取り消しました") from None
                    continue
                if 300 <= e.code < 400:
                    raise LLMError("接続先が別の住所へ転送しようとしました。キーを守るため従いません。URL を確かめてください") from None
                why = _WHY.get(e.code, "AI のサーバーが失敗しました")
                if e.code in (400, 404, 415, 422) and b'"image_url"' in (data or b""):
                    why += "。写真を受け取れないモデルかもしれません。写真を外すか、画像を読めるモデルにしてください"
                raise LLMError(f"{why}（HTTP {e.code}）" + (f": {self._clean(text)}" if text else "")) from None
            except (TimeoutError, socket.timeout):
                raise LLMError("時間内に AI の返事がありませんでした") from None
            except (urllib.error.URLError, OSError, ValueError) as e:
                reason = getattr(e, "reason", e)
                if isinstance(reason, TimeoutError):
                    raise LLMError("時間内に AI の返事がありませんでした") from None
                raise LLMError(f"AI の接続先につながりません: {self._clean(reason)}") from None
        raise AssertionError

    def _read(self, reply, deadline):
        data = bytearray()
        while piece := reply.read1(65536):  # 考えている間、空白を送り続ける提供元がある
            data += piece
            if len(data) > MAX_REPLY:
                raise LLMError("AI の返事が大きすぎます")
            if time.monotonic() > deadline:
                raise LLMError("時間内に AI の返事が終わりませんでした")
        try:
            value = json.loads(data)
        except (ValueError, RecursionError):
            value = None
        if not isinstance(value, dict):
            raise LLMError("AI の返事の形式が違います。接続先が OpenAI 互換の URL（多くは /v1 で終わる）か確かめてください")
        return value

    def __call__(self, messages, timeout):
        """{"text", "tokens"}。だめなら LLMError。"""
        if not self.config.ready:
            raise LLMError("AI の接続先とモデルを、⚙ 設定で入れてください")
        body = {"model": self.config.model, "messages": messages, "stream": False}
        if self.config.temperature is not None:
            body["temperature"] = self.config.temperature
        reply = self._request("/chat/completions", body, time.monotonic() + min(timeout, self.config.timeout))
        used = reply.get("usage") if isinstance(reply.get("usage"), dict) else {}
        prompt, completion = (v if type(v := used.get(k)) is int and v >= 0 else 0 for k in ("prompt_tokens", "completion_tokens"))
        with self._lock:
            for k, v in (("calls", 1), ("prompt", prompt), ("completion", completion)):
                self.usage[k] += v
        try:
            choice = reply["choices"][0]
            content = choice["message"].get("content")
            reason = choice.get("finish_reason")
        except (KeyError, IndexError, TypeError, AttributeError):
            raise LLMError("AI の返事の形式が違います") from None
        if isinstance(content, list):  # [{"type": "text", "text": …}] で返す実装がある
            content = "".join(p["text"] for p in content if isinstance(p, dict) and isinstance(p.get("text"), str))
        if reason == "length":
            raise LLMError("AI の返事が長さの上限で切れました")
        if not isinstance(content, str) or not content.strip():
            raise LLMError(f"AI が何も答えませんでした（{self._clean(reason or '理由なし')}）")
        # 考えた過程を本文に混ぜるモデルがある。
        return {"text": re.sub(r"^\s*<think>.*?</think>", "", content, flags=re.DOTALL), "tokens": prompt + completion}

    def models(self, timeout=20):
        """使えるモデルの名前。一覧を出さない提供元なら LLMError。"""
        found = self._request("/models", None, time.monotonic() + timeout).get("data")
        if not isinstance(found, list):
            raise LLMError("モデルの一覧がありません")
        return sorted({m["id"] for m in found if isinstance(m, dict) and isinstance(m.get("id"), str) and len(m["id"]) <= 200})[:500]

    def check(self, timeout=60):
        """つながるかを確かめる。短い文を 1 回だけ送る（外部のサービスでは、わずかに費用がかかる）。"""
        try:
            models = self.models()
        except LLMError:
            models = []
        if not self.config.model:
            if not models:
                raise LLMError("モデルの一覧を取れませんでした。モデル名を入れてください")
            return {"models": models, "seconds": None}
        started = time.monotonic()
        try:
            self([{"role": "user", "content": "Reply with OK."}], timeout)
        except LLMError as e:
            hint = "" if not models or self.config.model in models else f"。一覧に {self.config.model} がありません"
            raise LLMError(f"{e}{hint}") from None
        return {"models": models, "seconds": round(time.monotonic() - started, 1)}
