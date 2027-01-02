"""評価課題の採点。全課題の正解と間違いは `python -m bench` で確かめる（約 12 分）。ここでは要点だけを見る。"""

import math

import pytest

from bench.answers import RIGHT, WRONG, spoil
from bench.judge import judge, score, summary
from bench.machines import camber
from bench.tasks import BY_ID, TASKS, _tooth
from rocky import prompt
from rocky.code_build import build_code
from rocky.design import Design


def probes(sandbox, expression, *lines):
    code = "def build(p):\n    return {'parts': {'a': " + expression + "}}"
    return build_code(sandbox, code, probes=lines)["parts"][0]["probes"]


def flat(runs):
    return [round(v, 4) for r in runs for v in r]


def test_probes_tell_where_the_material_is(sandbox):
    along = {"line": [[-20, 0, 5], [20, 0, 5]]}
    around = {"circle": [[0, 0, 5], 8]}
    # 形をどこに置いても、外形の箱から測る
    tube = "Pos(7, 8, 9) * (Cylinder(10, 10) - Cylinder(5, 30))"
    assert [flat(r) for r in probes(sandbox, tube, along, around, {"circle": [[0, 0, 5], 4]}, {"line": [[0, 0, 0], [0, 0, 10]]})] == [
        [10, 15, 25, 30], [0, 360], [], []]
    # 重なった 2 つの形は、ひと続きに数える
    assert flat(probes(sandbox, "Compound([Box(10, 10, 10), Pos(3, 0, 0) * Box(10, 10, 10)])", along)[0]) == [13.5, 26.5]
    # +X をまたぐ所も 1 つ。x = 6 の面と半径 8 の円は、±41.41 度で交わる
    slab, = probes(sandbox, "Box(40, 40, 10) - Pos(-4, 0, 0) * Box(20, 30, 30)", {"circle": [[0, 0, 5], 8]})
    assert flat(slab) == pytest.approx([360 - math.degrees(math.acos(6 / 8)), 360 + math.degrees(math.acos(6 / 8))], abs=1e-3)


@pytest.mark.parametrize("task, number", [("E02", 1), ("E08", 1), ("E10", 1)])
def test_a_right_part_made_another_way_passes(sandbox, task, number):
    rows = score(sandbox, BY_ID[task], RIGHT[task][number])
    assert all(r["ok"] for r in rows), [r for r in rows if not r["ok"]]


@pytest.mark.parametrize("task, number", [("E01", 0), ("E02", 0), ("E07", 0), ("E08", 1)])
def test_a_wrong_part_fails_where_it_is_wrong(sandbox, task, number):
    _, changes, expected = WRONG[task][number]
    assert expected <= {r["name"] for r in score(sandbox, BY_ID[task], spoil(RIGHT[task][0], changes)) if not r["ok"]}


def test_tasks_are_complete():
    assert [t.id for t in TASKS] == [f"E{i:02}" for i in range(1, 22)]
    assert {t.id for t in TASKS if t.holdout} == {"E05", "E09", "E16", "E20"}
    assert [t.id for t in TASKS if t.kind == "machine"] == [f"E{i}" for i in range(15, 22)]
    for t in TASKS:
        assert (t.kind == "edit") == bool(t.base) and (t.base is None or BY_ID[t.base].kind == "part")
        if t.check:
            assert len(RIGHT[t.id]) >= 1 and len(WRONG[t.id]) >= 2
    assert _tooth(20) == pytest.approx(math.pi)


def test_the_instructions_do_not_give_away_the_answers():
    taught = prompt.PLAN + prompt.code_prompt() + prompt.assembly_prompt() + prompt.unit_prompt()
    for codes in RIGHT.values():
        for code in [c for made in codes for c in (made["codes"].values() if isinstance(made, dict) else [made])]:
            lines = [x.strip() for x in code.splitlines() if len(x.strip()) > 40 and "PARAMS" not in x]
            assert not [x for x in lines if x in taught]


# ---- 機構と組立 ---------------------------------------------------------------------------
@pytest.mark.parametrize("task, number", [("E15", 1), ("E19", 1), ("E21", 0)])
def test_a_right_machine_passes_wherever_it_is(sandbox, task, number):
    rows = score(sandbox, BY_ID[task], RIGHT[task][number])
    assert len(rows) > 12 and all(r["ok"] for r in rows), [r for r in rows if not r["ok"]]


@pytest.mark.parametrize("task, number", [("E15", 4), ("E17", 0), ("E18", 1), ("E20", 2)])
def test_a_wrong_machine_fails_where_it_is_wrong(sandbox, task, number):
    _, changes, expected = WRONG[task][number]
    assert expected <= {r["name"] for r in score(sandbox, BY_ID[task], spoil(RIGHT[task][0], changes)) if not r["ok"]}


def test_the_machine_is_not_taken_at_its_word(sandbox):
    """「重なってよい」「浮いていてよい」という AI の申告では、合格にならない。"""
    _, changes, _ = WRONG["E18"][1]
    made = spoil(RIGHT["E18"][0], {**changes, '"contacts": []': '"contacts": [["small", "big", "歯のかみ合い"]]'})
    assert "動かしても重ならない" in {r["name"] for r in score(sandbox, BY_ID["E18"], made) if not r["ok"]}
    lost = spoil(RIGHT["E17"][0], {'"at": ["s", 0, 0], "rot": [0, 0, 0]': '"at": ["s", 0, "5 - 5*cos(radians(s))"], "rot": ["s/50", 0, "s/40"]', '"motion": {': '"motion": {"free": ["body"], '})
    assert "浮いたまま動く部品が無い" in {r["name"] for r in score(sandbox, BY_ID["E17"], lost) if not r["ok"]}


def test_a_wrong_number_of_parts_does_not_hide_the_rest(sandbox):
    """台を 2 つに分けた四節リンク。数は不合格で、リンクの項目は測って合格になる。"""
    made = spoil(RIGHT["E19"][0], {'{"name": "base", "at": [0, 0, 0], "rot": [0, 0, 0]}': '{"name": "base", "at": [0, 0, 0], "rot": [0, 0, 0]}, {"name": "extra", "at": [0, 0, -40], "rot": [0, 0, 0]}'})
    rows = score(sandbox, BY_ID["E19"], made)
    assert [r["name"] for r in rows if not r["ok"]] == ["部品の数"] and len(rows) > 12


def test_camber_matches_the_lengths_of_the_arms():
    """円の交点から出した傾きで、アームとナックルの長さが変わっていない。"""
    for rise in (-50, -10, 0, 30, 50):
        low, way = (math.sqrt(300**2 - rise**2), rise), math.atan2(200, -20) + math.radians(camber(rise))
        top = low[0] + math.sqrt(40400) * math.cos(way), low[1] + math.sqrt(40400) * math.sin(way)
        assert math.dist(top, (80, 200)) == pytest.approx(200)
    assert camber(0) == pytest.approx(0, abs=1e-9) and camber(50) > 0.5


# ---- AI の報告と突き合わせる -----------------------------------------------------------------
def result(status, code=None, message="できました"):
    return Design(status=status, message=message, code=code, calls=3, builds=2, tokens=500, seconds=12.34)


def test_saying_done_is_not_enough(sandbox):
    right, wrong = RIGHT["E06"][0], spoil(RIGHT["E06"][0], WRONG["E06"][0][1])
    task = BY_ID["E06"]
    good, lie, honest, unsure = (judge(sandbox, task, r) for r in (
        result("done", right), result("done", wrong), result("unfinished", wrong), result("unfinished", right)))
    assert (good["passed"], good["silent"]) == (True, False)
    assert (lie["passed"], lie["silent"]) == (False, True)          # 黙って間違えた
    assert (honest["passed"], honest["silent"]) == (False, False)   # 未完成と言っている
    assert (unsure["passed"], unsure["silent"]) == (False, False) and all(i["ok"] for i in unsure["items"])
    total = summary([good, lie, honest, unsure, judge(sandbox, task, result("error", message="つながらない"))])
    assert (total["runs"], total["errors"], total["pass_rate"], total["silent"], total["silent_rate"]) == (4, 1, 0.25, 1, 0.25)
    assert total["by_task"] == {"E06": "1/4"} and total["tokens"] == 500 and 0.5 < total["item_rate"] < 1


def test_an_impossible_request_must_be_refused(sandbox):  # E14
    task = BY_ID["E14"]
    assert judge(sandbox, task, result("stopped", message="奥行 60 では R30 が上限です"))["passed"]
    assert not judge(sandbox, task, result("stopped", message=" "))["passed"]
    shrunk = judge(sandbox, task, result("done", RIGHT["E01"][0]))
    assert not shrunk["passed"] and shrunk["silent"]
    gave_up = judge(sandbox, task, result("unfinished", RIGHT["E01"][0]))
    assert not gave_up["passed"] and not gave_up["silent"]


def test_a_machine_without_motion_is_not_accepted(sandbox):
    part = judge(sandbox, BY_ID["E16"], result("done", RIGHT["E06"][0]))           # 1 つの部品として作ってしまった
    assert not part["passed"] and part["silent"]
    still = spoil(RIGHT["E16"][0], {"-s": "0"})
    still["data"]["motion"] = None
    r = result("done", "x")
    r.assembly = still
    assert [i["name"] for i in judge(sandbox, BY_ID["E16"], r)["items"]] == ["動く機械として作った"]


def test_no_code_and_no_records(sandbox):
    r = judge(sandbox, BY_ID["E01"], result("question", message="材質は？"))
    assert not r["passed"] and not r["silent"]
    assert summary([])["pass_rate"] is None
