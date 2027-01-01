"""画面の AI 欄（依頼の管理と API）。AI は模擬で、外へは何も送らない。"""

import json
import threading
import time

import pytest
from test_design import CODE, PLAN, REQUEST, as_code, as_json
from test_llm import fake, no_real_keys, said  # noqa: F401
from test_rocky import call

from rocky.chat import Jobs
from rocky.config import Settings
from rocky.design import MAX_REQUEST
from rocky.llm import LLMError
from rocky.server import RockyServer
from rocky.store import Conflict


class Ai:
    """決めた返事を順に返す。関数なら呼ぶ。"""

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def __call__(self, config, cancelled):
        def llm(messages, timeout):
            self.seen.append(messages)
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return {"text": reply(cancelled) if callable(reply) else reply, "tokens": 100}
        return llm


@pytest.fixture
def settings(tmp_path):
    s = Settings(tmp_path)
    s.set_llm("http://127.0.0.1:1/v1", "m1")
    return s


def finish(job):
    job.thread.join(120)
    assert job.result is not None
    return job.public()


def asked(ai, n=-1):
    return ai.seen[n][-1]["content"]


def test_a_request_becomes_a_shape(settings, sandbox):
    few = CODE.replace("2, 2)", "2, 1)")
    shapes = []
    jobs = Jobs(settings, sandbox, Ai(as_json(PLAN), as_code(few), lambda _: shapes.append(job.public()) or as_code(CODE)))
    job = jobs.start(REQUEST)
    r = finish(job)
    middle, = shapes                                            # 直している間も、途中の形を見られる
    assert (middle["status"], middle["shape"], len(middle["parts"])) == ("running", 1, 1)
    assert (r["status"], r["title"], r["shape"], r["tokens"]) == ("done", "取付板", 2, 300)
    assert r["parts"][0]["size"] == pytest.approx([80, 50, 6]) and "def build" in r["code"]
    assert [s["ok"] for s in r["steps"]] == [True, False, True] and "φ5 の穴の数" in r["steps"][1]["text"]
    assert jobs.file(job.id, 2, 0, "step")[1].startswith(b"ISO-10303") and jobs.file(job.id, 2, 0, "glb")[1].startswith(b"glTF")
    for shape, index in ((1, 0), (2, 1)):
        with pytest.raises(KeyError):
            jobs.file(job.id, shape, index, "glb")
    json.dumps(r, allow_nan=False)


def test_the_next_request_edits_the_shape(settings, sandbox):
    kept = {n: {"value": p["value"], "source": "kept"} for n, p in PLAN["params"].items()}
    edit = {**PLAN, "changes": {"width": "依頼"}, "params": {**kept, "width": {"value": 120, "source": "user"}}}
    ai = Ai(as_json(PLAN), as_code(CODE), as_json(edit))
    jobs = Jobs(settings, sandbox, ai)
    one = jobs.start(REQUEST)
    finish(one)
    r = finish(jobs.start("幅を120に", one.id))
    assert (r["status"], r["editing"]) == ("done", "取付板") and r["parts"][0]["size"][0] == pytest.approx(120)
    assert "x 方向の外形" in [c["name"] for c in r["changes"]]
    assert REQUEST not in asked(ai) and CODE.strip() in asked(ai)  # 前の依頼の数を、もう一度満たせとは言わない
    assert one.public()["parts"][0]["size"][0] == pytest.approx(80) and len(jobs.list()) == 2  # 前の形も残る


def test_an_answer_continues_the_request(settings, sandbox):
    ai = Ai(as_json({"question": "厚さは 3 mm と 6 mm のどちらですか"}), as_json(PLAN), as_code(CODE))
    jobs = Jobs(settings, sandbox, ai)
    one = jobs.start(REQUEST.replace("、厚さ6 mm", ""))
    assert finish(one)["status"] == "question" and one.public()["parts"] == []
    r = finish(jobs.start("厚さは6 mm", one.id))
    assert r["status"] == "done", r["message"]                    # 質問にだけ出てくる 3 を、依頼の数とみなさない
    assert "幅80" in asked(ai, 1) and "厚さは6 mm" in asked(ai, 1) and "どちらですか" in asked(ai, 1)


def test_a_failed_request_can_simply_be_sent_again(settings, sandbox):
    ai = Ai(LLMError("つながりません"), as_json(PLAN), as_code(CODE))
    jobs = Jobs(settings, sandbox, ai)
    one = jobs.start(REQUEST)
    assert finish(one)["status"] == "error"
    assert finish(jobs.start(REQUEST, one.id))["status"] == "done"
    assert asked(ai, 1).count("幅80") == 1


def test_only_one_runs_and_it_can_be_stopped(settings, sandbox):
    def wait(cancelled):
        while not cancelled():
            time.sleep(0.02)
        return as_json(PLAN)
    jobs = Jobs(settings, sandbox, Ai(wait))
    job = jobs.start(REQUEST)
    with pytest.raises(Conflict):
        jobs.start(REQUEST)
    jobs.cancel(job.id)
    r = finish(job)
    assert (r["status"], r["parts"]) == ("cancelled", [])
    assert jobs.cancel(job.id).public()["phase"] != "止めています"   # 終わった物は変えない


def test_bad_requests_are_refused_before_anything_is_sent(settings, sandbox, tmp_path):
    jobs = Jobs(settings, sandbox, Ai())
    for text, after in ((" ", None), (5, None), ("板", 5), ("板", "000000000000"), ("あ" * (MAX_REQUEST + 1), None)):
        with pytest.raises(ValueError):
            jobs.start(text, after)
    with pytest.raises(ValueError, match="⚙ 設定"):
        Jobs(Settings(tmp_path / "new"), sandbox, Ai()).start("板")
    assert jobs.list() == []


def test_an_unexpected_failure_ends_the_request(settings, sandbox, capsys):
    jobs = Jobs(settings, sandbox, Ai(RuntimeError("C:\\secret")))
    r = finish(jobs.start(REQUEST))
    assert r["status"] == "error" and "secret" not in r["message"] and "secret" in capsys.readouterr().err


def test_stopping_does_not_wait_for_the_ai(fake, tmp_path, sandbox):  # noqa: F811
    settings = Settings(tmp_path)
    settings.set_llm(fake.url, "m1")
    fake.replies = [(200, {}, lambda handler: time.sleep(5))]
    jobs = Jobs(settings, sandbox)
    job = jobs.start(REQUEST)
    while not fake.seen:
        time.sleep(0.02)
    started = time.monotonic()
    jobs.cancel(job.id)
    assert finish(job)["status"] == "cancelled" and time.monotonic() - started < 1


def test_http(fake, tmp_path, sandbox):  # noqa: F811
    settings = Settings(tmp_path, 0, "http://127.0.0.1:1")
    settings.set_llm(fake.url, "m1")
    fake.replies = [said(as_json(PLAN)), said(as_code(CODE))]
    server = RockyServer(settings, None, None, Jobs(settings, sandbox))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert call(server, "GET", "/api/ai")[1] == {"jobs": []}
        assert call(server, "POST", "/api/ai", {"text": REQUEST}, Origin="http://evil.example")[0] == 403
        assert call(server, "POST", "/api/ai", {"text": ""})[0] == 400
        status, job = call(server, "POST", "/api/ai", {"text": REQUEST, "after": None})
        assert (status, job["status"]) == (200, "running")
        assert call(server, "POST", "/api/ai", {"text": REQUEST})[0] == 409
        finish(server.jobs.get(job["id"]))
        job = call(server, "GET", f"/api/ai/{job['id']}")[1]
        assert job["status"] == "done", job["message"]
        base = f"/api/ai/{job['id']}"
        assert call(server, "GET", f"{base}/{job['shape']}/0.glb")[1].startswith(b"glTF")
        assert call(server, "GET", f"{base}/{job['shape']}/0.step")[1].startswith(b"ISO-10303")
        for path in (f"{base}/9/0.glb", f"{base}/{job['shape']}/9.glb", "/api/ai/000000000000"):
            assert call(server, "GET", path)[0] == 404
        assert call(server, "POST", f"{base}/stop", {})[1]["status"] == "done"
    finally:
        server.shutdown()
        server.server_close()
