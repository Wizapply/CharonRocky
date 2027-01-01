"""AI との通信と設定。相手は手元に立てた模擬のサーバーで、外へは何も送らない。"""

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from test_design import CODE, PLAN, REQUEST, as_code, as_json
from test_rocky import call

from rocky.config import Settings, normalize_llm_url
from rocky.design import design
from rocky.llm import LLM, LLMError
from rocky.server import RockyServer

KEY = "sk-test-0123456789abcdef"


@pytest.fixture(autouse=True)
def no_real_keys(monkeypatch):
    for name in ("ROCKY_LLM_API_KEY", "OPENAI_API_KEY", "HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy"):
        monkeypatch.delenv(name, raising=False)


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.answer(None)

    def do_POST(self):
        self.answer(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

    def answer(self, body):
        self.server.seen.append((self.path, dict(self.headers), body))
        if self.path.endswith("/models"):
            status, head, value = self.server.models
        else:
            replies = self.server.replies
            status, head, value = replies.pop(0) if len(replies) > 1 else replies[0]
        if callable(value):
            return value(self)
        data = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.send_response(status)
        for k, v in {"Content-Length": str(len(data)), **head}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)


def said(text, reason="stop", usage=(10, 5)):
    return 200, {}, {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": reason}],
                     "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1]}}


@pytest.fixture
def fake():
    s = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    s.daemon_threads = True
    s.seen, s.replies, s.models = [], [said("はい")], (200, {}, {"data": [{"id": "m1"}, {"id": "m2"}, {"x": 1}]})
    s.url = f"http://127.0.0.1:{s.server_port}/v1"
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s
    s.shutdown()
    s.server_close()


def client(fake, tmp_path, key=KEY, model="m1", **config):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"llm": config}), "utf-8")
    settings = Settings(tmp_path, 0, config_path=path)
    return LLM(settings.set_llm(fake.url, model, key))


ASK = [{"role": "user", "content": "こんにちは"}]


# ---- 通信 -----------------------------------------------------------------------
def test_only_the_needed_fields_are_sent(fake, tmp_path):
    llm = client(fake, tmp_path)
    assert llm(ASK, 10) == {"text": "はい", "tokens": 15}
    (path, head, body), = fake.seen
    assert path == "/v1/chat/completions" and head["Authorization"] == "Bearer " + KEY
    assert body == {"model": "m1", "messages": ASK, "stream": False}
    client(fake, tmp_path, temperature=0.2)(ASK, 10)
    assert fake.seen[-1][2]["temperature"] == 0.2
    assert llm.usage == {"calls": 1, "prompt": 10, "completion": 5}


def test_local_models_need_no_key(fake, tmp_path):
    client(fake, tmp_path, key="")(ASK, 10)
    assert "Authorization" not in fake.seen[0][1]


@pytest.mark.parametrize("reply, text", [
    (said([{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]), "ab"), (said("<think>うーん\n</think>答え"), "答え"),
    ((200, {}, b"   \n\n" + json.dumps(said("x")[2]).encode()), "x"), ((200, {}, {"choices": [{"message": {"content": "y"}}]}), "y")])
def test_answers_come_in_several_shapes(fake, tmp_path, reply, text):
    fake.replies = [reply]
    assert client(fake, tmp_path)(ASK, 10)["text"] == text


@pytest.mark.parametrize("reply, text", [
    ((401, {}, {"error": {"message": f"Incorrect API key provided: {KEY}"}}), "API キーが受け付けられません"),
    ((401, {}, {"error": {"message": "Incorrect API key provided: sk-tes*****cdef."}}), "<key>"),
    ((404, {}, {"error": {"message": "model not found"}}), "model not found"), ((500, {}, b"<html>secret page</html>"), "HTTP 500"),
    ((429, {}, {"error": {"message": "x", "code": "y"}, "m": "insufficient_quota"}), "上限"),
    ((200, {}, b"<html>"), "OpenAI 互換"), ((200, {}, []), "OpenAI 互換"), ((200, {}, {"choices": []}), "形式"),
    ((200, {}, {"choices": [{"message": None}]}), "形式"), (said(""), "何も答えません"), (said(None, "content_filter"), "content_filter"),
    (said("途中ま", "length"), "切れました"), ((302, {"Location": "http://127.0.0.1:1/"}, b""), "転送")])
def test_failures_say_why_and_never_show_the_key(fake, tmp_path, monkeypatch, reply, text):
    monkeypatch.setattr("rocky.llm.time.sleep", lambda s: None)
    fake.replies = [reply]
    with pytest.raises(LLMError) as e:
        client(fake, tmp_path)(ASK, 10)
    assert text in str(e.value) and KEY not in str(e.value) and "cdef" not in str(e.value) and "secret page" not in str(e.value)


def test_busy_servers_are_asked_again(fake, tmp_path, monkeypatch):
    waits = []
    monkeypatch.setattr("rocky.llm.time.sleep", waits.append)
    busy = {"error": {"message": "slow down"}}
    fake.replies = [(429, {"Retry-After": "3"}, busy), (503, {}, busy), said("やっと")]
    assert client(fake, tmp_path)(ASK, 60)["text"] == "やっと" and waits == [3, 4]
    fake.seen.clear()
    fake.replies = [(429, {"Retry-After": "30"}, busy)]          # 待つと時間切れになるなら、待たない
    with pytest.raises(LLMError):
        client(fake, tmp_path)(ASK, 5)
    assert len(fake.seen) == 1
    fake.seen.clear()
    fake.replies = [(429, {}, {"error": {"message": "You exceeded your current quota"}})]  # 待っても直らない
    with pytest.raises(LLMError, match="quota"):
        client(fake, tmp_path)(ASK, 60)
    assert len(fake.seen) == 1


def test_waiting_ends(fake, tmp_path):
    def silent(handler):
        time.sleep(3)

    def dripping(handler):
        handler.send_response(200)
        handler.end_headers()
        for _ in range(30):
            handler.wfile.write(b" ")
            handler.wfile.flush()
            time.sleep(0.1)
    def stalling(handler):  # 遅れて頭だけ返し、黙る
        time.sleep(0.4)
        handler.send_response(200)
        handler.end_headers()
        handler.wfile.flush()
        time.sleep(3)
    for reply in (silent, dripping, stalling):
        fake.replies, started = [(200, {}, reply)], time.monotonic()
        with pytest.raises(LLMError, match="時間内"):
            client(fake, tmp_path)(ASK, 0.5)
        assert time.monotonic() - started < 0.8
    with pytest.raises(LLMError, match="つながりません"):
        LLM(Settings(tmp_path).set_llm("http://127.0.0.1:1/v1", "m"))(ASK, 10)


def test_checking_the_connection(fake, tmp_path):
    r = client(fake, tmp_path).check()
    assert r["models"] == ["m1", "m2"] and r["seconds"] is not None
    assert client(fake, tmp_path, model="").check() == {"models": ["m1", "m2"], "seconds": None}  # 一覧だけ。文は送らない
    fake.replies = [(404, {}, {"error": {"message": "no"}})]
    with pytest.raises(LLMError, match="一覧に m9 がありません"):
        client(fake, tmp_path, model="m9").check()
    fake.models, fake.replies = (404, {}, b""), [said("OK")]     # 一覧を出さない提供元でも使える
    assert client(fake, tmp_path).check()["models"] == []


def test_design_works_through_the_real_client(fake, tmp_path, sandbox):
    fake.replies = [said(as_json(PLAN), usage=(900, 300)), said(as_code(CODE), usage=(1500, 200))]
    llm = client(fake, tmp_path)
    r = design(llm, sandbox, REQUEST)
    assert r.status == "done", r.message
    assert r.tokens == 2900 and llm.usage == {"calls": 2, "prompt": 2400, "completion": 500}
    assert KEY not in json.dumps([b for _, _, b in fake.seen])
    fake.replies = [(401, {}, {"error": {"message": KEY}})]
    r = design(llm, sandbox, REQUEST)
    assert r.status == "error" and "API キー" in r.message and KEY not in r.message


# ---- 設定 -----------------------------------------------------------------------
@pytest.mark.parametrize("text, url, local", [
    ("https://api.openai.com/v1/", "https://api.openai.com/v1", False), ("https://a.example/v1/chat/completions", "https://a.example/v1", False),
    ("http://localhost:11434/v1", "http://localhost:11434/v1", True), ("http://192.168.1.5:8000/v1", "http://192.168.1.5:8000/v1", True),
    ("http://[::1]:1/v1", "http://[::1]:1/v1", True)])
def test_llm_urls(text, url, local):
    assert normalize_llm_url(text)[::2] == (url, local)


@pytest.mark.parametrize("url", ["", "http://api.openai.com/v1", "http://8.8.8.8/v1", "ftp://a/v1", "https://u:p@a/v1", "https://a/v1?key=1", "https://a:99999",
                                 "file:///c:/x", "https://a b/v1", "https://a/v1\r\nX: 1"])
def test_bad_llm_urls(url):
    with pytest.raises(ValueError):
        normalize_llm_url(url)


def test_the_key_is_kept_out_of_sight(tmp_path):
    s = Settings(tmp_path)
    config = s.set_llm("https://api.openai.com/v1", "m", f"  {KEY}\n")
    assert config.key == KEY and config.key_from == "saved"
    assert KEY not in repr(config) and KEY not in json.dumps(config.public())
    text = "".join(p.read_text("utf-8") for p in tmp_path.glob("*.json"))
    if os.name == "nt":
        import base64
        assert KEY not in text and KEY.encode() not in base64.b64decode(json.loads((tmp_path / "llm-key.json").read_text())["key"])
    assert Settings(tmp_path).llm.key == KEY                       # 起動し直しても使える
    s.set_core_url("http://127.0.0.1:9")
    assert Settings(tmp_path).llm.model == "m"                     # ほかの設定を保存しても消えない
    s.set_llm("https://api.openai.com/v1", "m2")
    assert s.llm.key == KEY and Settings(tmp_path).core_url == "http://127.0.0.1:9"
    s.set_llm("https://api.openai.com/v1", "m2", "")
    assert s.llm.key == "" and not (tmp_path / "llm-key.json").exists()


def test_a_key_is_only_used_where_it_was_meant_for(tmp_path, monkeypatch):
    s = Settings(tmp_path)
    s.set_llm("https://api.openai.com/v1", "m", KEY)
    assert s.set_llm("https://other.example/v1", "m").key == ""    # 接続先だけ変えても、前のキーは渡さない
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-only")
    assert s.llm.key == ""
    monkeypatch.setenv("ROCKY_LLM_API_KEY", "for-rocky")
    assert (s.llm.key, s.llm.key_from) == ("for-rocky", "env")
    s.set_llm("https://api.openai.com/v1", "m", "")
    monkeypatch.delenv("ROCKY_LLM_API_KEY")
    assert s.llm.key == "sk-openai-only"


def test_config_json_chooses_the_ai(tmp_path):
    path = tmp_path / "config.json"

    def start(url, model):
        path.write_text(json.dumps({"llm": {"url": url, "model": model}}), "utf-8-sig")  # メモ帳などが付ける BOM があっても読む
        return Settings(tmp_path / "data", config_path=path)
    s = start("https://api.openai.com/v1/", "m1")
    assert (s.llm.url, s.llm.model, s.llm.ready) == ("https://api.openai.com/v1", "m1", True)
    s.set_llm("https://api.openai.com/v1", "m1", KEY)              # 画面でキーだけを保存しても
    s = start("https://api.openai.com/v1", "m2")
    assert (s.llm.model, s.llm.key) == ("m2", KEY)                 # config.json の変更が効く
    s.set_llm("https://api.openai.com/v1", "m3")
    assert start("https://api.openai.com/v1", "m4").llm.model == "m3"  # 画面で変えた分が先
    start("https://api.openai.com/v1", "m4").set_llm("https://api.openai.com/v1", "m4")
    assert start("https://api.openai.com/v1", "m5").llm.model == "m5"  # 画面で同じ値に戻せば、また config.json に従う
    s = start("https://other.example/v1", "m5")
    assert s.llm.key == "" and s.llm.public()["stored"]            # 接続先を変えたら、前のキーは渡さない


def test_the_key_can_come_from_the_config_files(tmp_path, monkeypatch):
    path, own = tmp_path / "config.json", tmp_path / "config.local.json"
    monkeypatch.setenv("ROCKY_LLM_API_KEY", "from-env")
    path.write_text(json.dumps({"llm": {"url": "https://a.example/v1", "model": "m1", "apiKey": KEY}}))

    def start():
        return Settings(tmp_path / "data", config_path=path)
    s = start()
    assert (s.llm.key, s.llm.key_from, s.key_in_git) == (KEY, "config", True)
    assert KEY not in repr(s.llm) and KEY not in json.dumps(s.llm.public())
    s.set_llm("https://other.example/v1", "m1")
    assert s.llm.key == "from-env"                                 # 画面で接続先を変えたら、config のキーは渡さない
    s.set_llm("https://a.example/v1", "m1", "from-screen")
    assert (s.llm.key, s.llm.key_from) == ("from-screen", "saved")
    s.set_llm("https://a.example/v1", "m1", "")
    assert KEY not in "".join(p.read_text("utf-8") for p in (tmp_path / "data").glob("*.json"))
    path.write_text(json.dumps({"llm": {"url": "https://a.example/v1", "model": "m1"}}))
    own.write_text(json.dumps({"llm": {"apiKey": "own-key"}}))     # Git に入らない方。書いた分だけ上書きする
    s = start()
    assert (s.llm.url, s.llm.model, s.llm.key, s.key_in_git) == ("https://a.example/v1", "m1", "own-key", False)
    own.write_text('{"llm": {"apiKey": "' + KEY)                   # 書き損じても、キーをエラーに出さない
    with pytest.raises(ValueError, match="config.local.json") as e:
        start()
    assert KEY not in str(e.value)


def test_unreadable_keys_and_bad_settings(tmp_path):
    s = Settings(tmp_path)
    s.set_llm("https://api.openai.com/v1", "m", KEY)
    for broken in ("", "{}", '{"origin": "https://api.openai.com:443", "key": "AAAA", "protected": true}', "[]"):
        (tmp_path / "llm-key.json").write_text(broken)
        if os.name == "nt" or "protected" not in broken:
            assert s.llm.key == ""
    for key in ("a b", "a\nb", "キー", 5, "x" * 3000):
        with pytest.raises(ValueError, match="API キー"):
            s.set_llm("https://api.openai.com/v1", "m", key)
    with pytest.raises(ValueError):
        s.set_llm("https://api.openai.com/v1", "m\nx")
    path = tmp_path / "config.json"
    for llm in ({"apiKey": KEY + " x"}, {"apiKey": 5}, {"temperature": 9}, {"timeoutSec": "x"}, {"url": "http://api.openai.com"},
                {"model": 5}, {"api_key": KEY}, KEY):
        path.write_text(json.dumps({"llm": llm}))
        with pytest.raises(ValueError) as e:
            Settings(tmp_path / "new", config_path=path)
        assert KEY not in str(e.value)


def test_http_never_returns_the_key(fake, tmp_path):
    server = RockyServer(Settings(tmp_path, 0, "http://127.0.0.1:1"), None, None)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert call(server, "GET", "/api/llm")[1]["ready"] is False
        status, reply = call(server, "POST", "/api/llm", {"url": fake.url, "model": "m1", "key": KEY})
        assert status == 200 and reply == {"url": fake.url, "model": "m1", "key": "saved", "stored": True, "local": True, "ready": True}
        assert call(server, "POST", "/api/llm/check", {})[1]["models"] == ["m1", "m2"]
        assert KEY not in json.dumps(call(server, "GET", "/api/llm")[1])
        assert call(server, "POST", "/api/llm", {"url": "http://api.openai.com/v1", "model": "m"})[0] == 400
        assert call(server, "POST", "/api/llm/check", {}, Origin="http://evil.example")[0] == 403
        fake.replies = [(401, {}, {"error": {"message": KEY}})]
        status, reply = call(server, "POST", "/api/llm/check", {})
        assert status == 502 and "API キー" in reply["error"] and KEY not in reply["error"]
    finally:
        server.shutdown()
        server.server_close()
