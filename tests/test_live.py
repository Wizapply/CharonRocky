"""本物の AI で測る実行部。ここでは模擬の AI だけを使い、外へは何も送らない。"""

import json

import pytest
from test_assembly import Team
from test_design import as_code, as_json

from bench import live
from bench.answers import RIGHT
from bench.tasks import BY_ID
from rocky.llm import LLMError

# E11（幅だけを変える）は、正しい計画 1 つで終わる。
PLAN = {
    "title": "板", "origin": "中心", "material": "aluminium",
    "params": {"width": {"value": 150, "source": "user"}, "depth": {"value": 60, "source": "kept"}, "thickness": {"value": 10, "source": "kept"},
               "margin": {"value": 10, "source": "kept"}, "hole_d": {"value": 6, "source": "kept"}, "corner_r": {"value": 5, "source": "kept"}},
    "parts": ["plate"], "changes": {"width": "依頼"},
    "checks": [{"kind": "size", "part": "plate", "axis": a, "value": v} for a, v in (("x", "width"), ("y", "depth"), ("z", "thickness"))]
    + [{"kind": "hole", "part": "plate", "d": "hole_d", "count": 4, "axis": "z"}, {"kind": "round", "part": "plate", "r": "corner_r", "count": 4, "axis": "z"}]}


class Mock:
    def __init__(self, *replies, tokens=100):
        self.replies, self.tokens, self.calls = list(replies), tokens, 0

    def __call__(self, messages, timeout):
        self.calls += 1
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, BaseException):
            raise reply
        return {"text": reply, "tokens": self.tokens}


def go(llm, sandbox, tmp_path, ids=("E11",), repeat=1, **more):
    said = []
    total = live.run(llm, sandbox, [BY_ID[i] for i in ids], repeat, tmp_path / "out", {"model": "m1"}, say=said.append, **more)
    path = tmp_path / "out" / "records.jsonl"
    records = [json.loads(x) for x in path.read_text("utf-8").splitlines()] if path.exists() else []
    assert json.loads((tmp_path / "out" / "summary.json").read_text("utf-8")) == total
    return total, records, "\n".join(said)


def test_results_are_scored_and_kept(sandbox, tmp_path):
    total, records, said = go(Mock(as_json(PLAN)), sandbox, tmp_path, repeat=2)
    assert (total["runs"], total["pass_rate"], total["by_task"], total["tokens_used"], total["stopped"]) == (2, 1, {"E11": "2/2"}, 200, "")
    assert total["model"] == "m1" and not total["tokens_estimated"]
    assert [r["number"] for r in records] == [1, 2] and "def build" in records[0]["code"] and records[0]["plan"]["params"]["width"] == 150
    assert said.count("合格") == 2


def test_a_wrong_answer_is_reported(sandbox, tmp_path):  # 断るべき依頼で、コードを返し続ける
    total, records, said = go(Mock(as_json({"stop": "奥行 60 では R30 が上限"}), as_code("x")), sandbox, tmp_path, ["E14", "E11"])
    assert total["by_task"] == {"E11": "0/1", "E14": "1/1"} and records[1]["status"] == "unfinished" and "不合格" in said


def test_a_machine_goes_all_the_way(sandbox, tmp_path):
    """機構の課題。部品に分けて作る往復を通り、組立図と部品のコードも記録に残る。"""
    made = RIGHT["E16"][0]
    boxes = {"case": [[0, 400], [0, 450], [0, 150]], "drawer": [[0, 376], [0, 435], [0, 120]]}
    data = {**made["data"], "units": [{**u, "box": boxes[u["name"]]} for u in made["data"]["units"]]}
    team = Team([as_json({"assembly": "動く機械"}), as_json(data)], made["codes"])
    total, records, said = go(team.answer, sandbox, tmp_path, ["E16"])
    assert total["by_task"] == {"E16": "1/1"}, records[0]["items"]
    assert total["tokens_used"] == 40 and records[0]["calls"] == 4 and records[0]["assembly"]["codes"].keys() == boxes.keys()
    assert any("部品に分けました" in s.get("text", "") for s in records[0]["steps"])


def test_it_stops_at_the_token_limit(sandbox, tmp_path):
    llm = Mock(as_json(PLAN))
    total, records, _ = go(llm, sandbox, tmp_path, repeat=5, limit=150)
    assert llm.calls == 2 and len(records) == 2 and "上限" in total["stopped"]


def test_unreported_usage_is_estimated(sandbox, tmp_path):
    total, _, _ = go(Mock(as_json(PLAN), tokens=0), sandbox, tmp_path)
    assert total["tokens_estimated"] and total["tokens_used"] > len(as_json(PLAN))


def test_it_stops_when_the_ai_is_unusable(sandbox, tmp_path):
    llm = Mock(LLMError("API キーが受け付けられませんでした"))
    total, records, _ = go(llm, sandbox, tmp_path, ["E01", "E02", "E03", "E04"])
    assert llm.calls == 2 and total["errors"] == 2 and total["pass_rate"] is None and "API キー" in total["stopped"]


def test_an_interrupted_run_keeps_what_it_has(sandbox, tmp_path):
    total, records, _ = go(Mock(as_json(PLAN), KeyboardInterrupt()), sandbox, tmp_path, repeat=3)
    assert len(records) == 1 and total["runs"] == 1 and "途中" in total["stopped"]


# ---- 命令 -----------------------------------------------------------------------
@pytest.fixture
def no_sending(monkeypatch):
    def fail(*a, **k):
        raise AssertionError("送ろうとした")
    monkeypatch.setattr(live, "Sandbox", fail)
    monkeypatch.setattr(live, "run", fail)
    for name in ("ROCKY_LLM_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)


def test_nothing_is_sent_without_permission(no_sending, tmp_path, capsys):
    with pytest.raises(SystemExit, match="⚙ 設定"):
        live.main(["--data", str(tmp_path), "--send"])
    live.Settings(tmp_path).set_llm("https://api.openai.com/v1", "some-model", "sk-test-0123456789")
    live.main(["--data", str(tmp_path)])
    text = capsys.readouterr().out
    assert "some-model" in text and "まだ何も送っていません" in text and "sk-test" not in text
    assert "E01" in text and not any(t in text for t in ("E05", "E09", "E15", "E21"))  # 取り置きの課題と、機構の課題は、番号を書いたときだけ
    live.main(["E15", "--data", str(tmp_path)])
    assert "AI の呼び出し 150 回" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        live.main(["E99", "--data", str(tmp_path)])
