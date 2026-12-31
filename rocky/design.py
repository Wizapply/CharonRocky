"""依頼から部品を作る往復。計画 → コード → 隔離して構築・計測 → 照合 → 直す。

どの AI を使うかは知らない。llm(messages, timeout) が {"text": 返事, "tokens": 使った数（分かれば）} を返し、だめなら LLMError を投げればよい。
ここから外へ送る物は、指示文、依頼、計画、AI 自身のコード、計測値とエラーだけ。
"""

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import plan as plans
from . import prompt
from .code_build import CodeError, build_code
from .config import ROOT
from .sandbox import SandboxError

MAX_REQUEST = 4000
MAX_REPLY = 100_000
KEEP = 3  # AI に見せる、直前までの試みの数


class LLMError(Exception):
    """AI につながらない、答えない。"""


@dataclass
class Budget:
    calls: int = 20     # AI を呼ぶ回数
    builds: int = 20    # 形を作る回数
    same: int = 2       # 同じ失敗のまま、続けて直させる回数
    seconds: float = 600
    build_seconds: float = 60


@dataclass
class Design:
    """status: done 合格 / unfinished 合格しなかった（一番良い形を残す）/ question 聞きたいことがある /
    stopped AI が作れないと判断した / cancelled 取り消し / error AI か隔離が使えない。"""
    status: str = "unfinished"
    message: str = ""
    plan: dict | None = None
    code: str | None = None
    built: dict | None = None       # code_build の結果。best の形
    checks: list = field(default_factory=list)
    steps: list = field(default_factory=list)
    calls: int = 0
    builds: int = 0
    tokens: int = 0
    seconds: float = 0

    @property
    def assumed(self):
        """利用者が指定していない寸法。"""
        return [n for n, s in self.plan["sources"].items() if s == "assumed"] if self.plan else []

    @property
    def unchecked(self):
        """どの期待値にも出てこない寸法。合っているとは言えない。"""
        return self.plan["unchecked"] if self.plan else []


class _End(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


# ---- 外へ出す文から、この PC の事を消す ---------------------------------------------------
_HOME = Path.home()
_PLACES = sorted({str(p) for p in (ROOT, _HOME)}, key=len, reverse=True)
_PATH = re.compile(r"(?:[A-Za-z]:|\\\\)[\\/][^\s'\"<>|,)]*|/(?:home|Users|root|tmp|usr|opt)/[^\s'\"<>,)]*")


def scrub(text):
    """フォルダの場所と、利用者の名前を消す。"""
    text = str(text)
    for escaped in (False, True):
        for place in _PLACES:
            place = place.replace("\\", "\\\\") if escaped else place
            text = re.sub(re.escape(place) + r"[^\s'\"<>|,)]*", "<path>", text, flags=re.IGNORECASE)
    text = _PATH.sub("<path>", text)
    if len(_HOME.name) >= 3:
        text = re.sub(re.escape(_HOME.name), "<user>", text, flags=re.IGNORECASE)
    return text


# ---- 返事を読む ----------------------------------------------------------------
def _block(text, *kinds):
    """```で囲まれた最後の塊。考えを先に書く AI があるので、最後を採る。"""
    found = re.findall(r"```[ \t]*([A-Za-z0-9]*)[ \t]*\r?\n(.*?)\r?\n?[ \t]*```", text, re.DOTALL)
    return next((body for kind, body in reversed(found) if kind.lower() in kinds), None)


def _no_constant(text):
    raise ValueError(text)


def _json(text):
    body = _block(text, "json", "")
    if body is None and text.strip().startswith("{"):
        body = text
    if body is None:
        return None
    try:
        return json.loads(body, parse_constant=_no_constant)
    except (ValueError, RecursionError):
        return None


def _said(data, key):
    """{"question": "..."} などの、計画でもコードでもない返事。"""
    if isinstance(data, dict) and isinstance(data.get(key), str) and data[key].strip():
        return data[key].strip()[:2000]
    return None


# ---- AI に返す文 ----------------------------------------------------------------
def _measures(built):
    lines = []
    for part in built["parts"]:
        size = " × ".join(f"{v:.6g}" for v in part["size"])
        low = ", ".join(f"{v:.6g}" for v in part["min"])
        lines.append(f"部品 {part['name']}: 外形 {size} mm、最小の角 ({low})、体積 {part['volume']:.8g} mm³、立体 {part['solids']} 個")
        for c in part["cylinders"][:20]:
            kind = "穴" if c["hole"] else "外側の円筒"
            lines.append(f"  {kind} φ{c['d']:.6g}、長さ {c['length']:.6g}、中心 ({', '.join(f'{v:.6g}' for v in c['at'])})、"
                         f"軸 ({', '.join(f'{v:.4g}' for v in c['axis'])})" + ("" if c["turn"] > 0.999 else f"、一周の {c['turn']:.0%}"))
        if len(part["cylinders"]) > 20:
            lines.append(f"  円筒はほかに {len(part['cylinders']) - 20} 個")
    return "\n".join(lines)


def _feedback(built, bad):
    rows = "\n".join(f"- {(r['part'] + ' の ') if r['part'] else ''}{r['name']}: 期待 {r['want']}、実際 {r['got']}" for r in bad[:30])
    return scrub(f"形はできましたが、計画と合いません。\n{rows}\n\n測った値\n{_measures(built)}\n\n原因を直した全体のコードを返してください。")


# ---- 往復 --------------------------------------------------------------------
def design(llm, sandbox, request, budget=None, cancelled=lambda: False, on_step=lambda step: None):
    """Design を返す。AI や隔離が使えなかったときも、例外ではなく status と message で知らせる。"""
    budget, result, started = budget or Budget(), Design(), time.monotonic()

    def left():
        return budget.seconds - (time.monotonic() - started)

    def guard():
        if cancelled():
            raise _End("cancelled", "取り消しました")
        if left() <= 0:
            raise _End("unfinished", f"時間の上限（{budget.seconds:g} 秒）に達しました")

    def note(kind, **what):
        step = {"kind": kind, "at": round(time.monotonic() - started, 2), **what}
        result.steps.append(step)
        on_step(step)

    def ask(messages):
        guard()
        if result.calls >= budget.calls:
            raise _End("unfinished", f"AI を呼ぶ回数の上限（{budget.calls} 回）に達しました")
        result.calls += 1
        answer = llm(messages, left())
        text, tokens = answer["text"], answer.get("tokens") or 0
        result.tokens += tokens
        guard()  # 待っている間に取り消されたら、届いた返事は使わない
        if not isinstance(text, str) or len(text) > MAX_REPLY:
            raise _End("error", "AI の返事が長すぎるか、文章ではありません")
        return text

    class Repeats:
        """同じ失敗が続いた数。続けて budget.same 回直しても変わらなければ終える。"""
        last, count = None, 0

        def hit(self, failure):
            self.count = self.count + 1 if failure == self.last else 0
            self.last = failure
            if self.count >= budget.same:
                raise _End("unfinished", f"同じ失敗が {self.count + 1} 回続いたため止めました: {failure}"[:600])

    def make_plan():
        base = [{"role": "system", "content": prompt.PLAN}, {"role": "user", "content": request}]
        tail, repeats = [], Repeats()
        while True:
            text = ask(base + tail)
            data = _json(text)
            if said := _said(data, "question"):
                raise _End("question", said)
            if said := _said(data, "stop"):
                raise _End("stopped", said)
            try:
                if data is None:
                    raise plans.PlanError("```json で囲んだ、正しい JSON を 1 つ返してください")
                plan = plans.read(data, request)
            except plans.PlanError as e:
                note("plan", ok=False, error=str(e))
                repeats.hit(str(e))
                tail = [{"role": "assistant", "content": text},
                        {"role": "user", "content": f"計画を受け取れません: {e}\n直した計画の全体を返してください。"}]
                continue
            note("plan", ok=True, plan=plan)
            return plan, data

    def make_part(plan, data):
        shown = json.dumps(data, ensure_ascii=False, indent=1)
        base = [{"role": "system", "content": prompt.code_prompt()},
                {"role": "user", "content": f"依頼\n{request}\n\n計画\n{shown}"}]
        tries, repeats, best = [], Repeats(), -1.0
        while True:
            text = ask(base + [m for pair in tries[-KEEP:] for m in pair])
            code = _block(text, "python", "py")
            if code is None:
                if said := _said(_json(text), "stop"):
                    raise _End("stopped", said)
                note("code", ok=False, error="コードがない")
                repeats.hit("コードがない")
                tries.append(({"role": "assistant", "content": text[:4000]},
                              {"role": "user", "content": "```python で囲んだコードを 1 つ返してください。"}))
                continue
            if result.builds >= budget.builds:
                raise _End("unfinished", f"形を作る回数の上限（{budget.builds} 回）に達しました")
            result.builds += 1
            try:
                built = build_code(sandbox, code, plan["params"], plan["material"], max(1, min(budget.build_seconds, left())))
            except CodeError as e:
                failure = f"{e.line} 行目: {e}" if e.line else str(e)
                note("build", ok=False, code=code, error=scrub(failure), attempts=e.attempts)
                if result.code is None:  # 形が 1 つもできなかったときに見られるように
                    result.code = code
                guard()
                repeats.hit(scrub(str(e)))
                reply = f"コードを動かせませんでした。\n{scrub(failure)}\n\n直した全体のコードを返してください。"
            else:
                rows = plans.judge(plan, built)
                bad = [r for r in rows if not r["ok"]]
                note("build", ok=not bad, code=code, checks=rows, attempts=built["attempts"])
                score = 1 - len(bad) / len(rows)
                if score > best:
                    best, result.code, result.built, result.checks = score, code, built, rows
                guard()
                if not bad:
                    return
                repeats.hit("、".join(f"{r['part']} {r['name']}（実際 {r['got']}）".strip() for r in bad))
                reply = _feedback(built, bad)
            tries.append(({"role": "assistant", "content": f"```python\n{code}\n```"}, {"role": "user", "content": reply}))

    try:
        if not isinstance(request, str) or not request.strip() or len(request) > MAX_REQUEST:
            raise _End("error", f"依頼は 1〜{MAX_REQUEST} 字で書いてください")
        result.plan, data = make_plan()
        make_part(result.plan, data)
        result.status, result.message = "done", "すべての照合に合格しました"
    except _End as e:
        result.status, result.message = e.status, str(e)
    except (LLMError, SandboxError) as e:
        result.status, result.message = "error", scrub(e)
    result.seconds = time.monotonic() - started
    return result
