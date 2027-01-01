"""今ある部品を直す往復。AI は、決めた返事を順に返す模擬で代える（外へは何も送らない）。"""

import copy

import pytest
from test_design import Mock, as_code, as_json

from bench.judge import score
from bench.run import BASES, solve
from bench.tasks import BY_ID
from rocky import plan as plans
from rocky.code_build import build_code
from rocky.design import Base, Budget, design

BASE = BASES["E01"]
OLD = {"width": 100, "depth": 60, "thickness": 10, "margin": 10, "hole_d": 6, "corner_r": 5}
CHECKS = [
    {"part": "plate", "kind": "size", "axis": "x", "value": "width"},
    {"part": "plate", "kind": "size", "axis": "y", "value": "depth"},
    {"part": "plate", "kind": "size", "axis": "z", "value": "thickness"},
    {"part": "plate", "kind": "volume", "value": "width*depth*thickness - (4-pi)*corner_r**2*thickness - 4*pi*(hole_d/2)**2*thickness"},
    {"part": "plate", "kind": "hole", "d": "hole_d", "count": 4, "axis": "z",
     "at": [[f"{a}(width/2-margin)", f"{b}(depth/2-margin)", None] for a in "+-" for b in "+-"]},
    {"part": "plate", "kind": "round", "r": "corner_r", "count": 4, "axis": "z"}]


def edit(new=None, changes=None, checks=None, **over):
    """直した後の計画。new は値を変える寸法 {名前: 値}。"""
    values = {**OLD, **(new or {})}
    return {"title": "板", "origin": "中心が原点", "material": "aluminium",
            "params": {n: {"value": v, "source": "kept" if OLD.get(n) == v else "user"} for n, v in values.items() if v is not None},
            "parts": ["plate"], "checks": copy.deepcopy(checks or CHECKS),
            "changes": {n: "依頼" for n in (new or {})} if changes is None else changes, **over}


@pytest.fixture(scope="module")
def before(sandbox):
    built = build_code(sandbox, BASE.code, material=BASE.material)
    return {"params": built["params"], "material": BASE.material, "parts": built["parts"]}


# ---- 計画の検査 -------------------------------------------------------------------
def test_kept_and_changed_dimensions_are_told_apart(before):
    plan = plans.read(edit({"width": 150}), "幅を150に", before)
    assert plan["changed"] == {"width": [100, 150]}
    assert plan["sources"] == {**dict.fromkeys(OLD, "kept"), "width": "user"}


@pytest.mark.parametrize("request_text, value, source", [
    ("厚さを15に", 15, "user"), ("5 mm厚くして", 15, "user"), ("厚さを2倍に", 20, "user"), ("厚さを少し増やして", 12, "assumed")])
def test_relative_requests_are_the_users_too(before, request_text, value, source):
    assert plans.read(edit({"thickness": value}), request_text, before)["sources"]["thickness"] == source


@pytest.mark.parametrize("data, request_text, text", [
    (edit({"width": 150, "margin": 12}, {"width": "依頼"}), "幅を150に", "margin（今は 10）"),              # 黙って別の寸法も変えた
    (edit({"width": 150, "corner_r": None}, {"width": "依頼"}), "幅を150に", "corner_r"),                 # 寸法が消えた
    (edit({"width": 150}, material="steel"), "幅を150に", "material"),
    (edit({"width": 150}, checks=CHECKS[:4] + CHECKS[5:]), "幅を150に", "φ6 の穴（z 方向） 4 個"),            # 穴の行き先がない
    (edit({"width": 150}, checks=CHECKS[:5]), "幅を150に", "R5 の丸み"),
    (edit({"corner_r": 30}), "丸めをR40に", "40"),                                                   # 頼まれた値を近い値にすり替えた
    (edit({"width": 150}, changes=[]), "幅を150に", "changes")])
def test_unexplained_changes_are_sent_back(before, data, request_text, text):  # T029
    with pytest.raises(plans.PlanError) as e:
        plans.read(data, request_text, before)
    assert text in str(e.value)


def test_kept_and_changes_are_only_for_edits():
    with pytest.raises(plans.PlanError, match="changes"):
        plans.read(edit({"width": 150}), "幅150")
    with pytest.raises(plans.PlanError, match="source"):
        plans.read({k: v for k, v in edit().items() if k != "changes"}, "幅100")


# ---- 往復 -----------------------------------------------------------------------
def test_changing_a_value_does_not_rewrite_the_code(sandbox):
    llm = Mock(as_json(edit({"width": 150})))
    r = design(llm, sandbox, BY_ID["E11"].request, base=BASE)
    assert r.status == "done", r.message
    assert (r.calls, r.builds, r.code) == (1, 1, BASE.code) and r.unasked == {}
    assert {c["name"] for c in r.changes} == {"x 方向の外形", "体積", "φ6 の穴（z 方向）の位置", "R5 の丸み（z 方向）の位置"}
    sent = llm.seen[0][-1]["content"]
    assert BASE.code in sent and '"width": 100' in sent
    # 本物の AI は、丸みが「外側の円筒」と書いてあると shaft の期待値も書き、正しい形でも合格できなかった。照合と同じ言葉で見せる
    assert sent.count("穴（hole）φ6、") == 4 and sent.count("丸み（round）R5、") == 4 and "shaft" not in sent


def test_a_new_feature_is_added_and_the_rest_stays(sandbox):
    request = "中央にφ20の貫通穴を足して。"
    checks = CHECKS + [{"part": "plate", "kind": "hole", "d": "bore_d", "count": 1, "axis": "z", "at": [[0, 0, None]]}]
    checks[3] = {**CHECKS[3], "value": CHECKS[3]["value"] + " - pi*(bore_d/2)**2*thickness"}
    code = BASE.code.replace('"corner_r": 5.0}', '"corner_r": 5.0, "bore_d": 20.0}').replace(
        "    return", '    plate -= Cylinder(p["bore_d"] / 2, p["thickness"] * 3)\n    return')
    careless = code.replace("2 * p[\"margin\"], 2, 2)", "2 * p[\"margin\"], 2, 1)")   # ついでに穴を減らした
    llm = Mock(as_json(edit({"bore_d": 20}, {}, checks)), as_code(careless), as_code(code))
    r = design(llm, sandbox, request, base=BASE)
    assert r.status == "done", r.message
    assert (r.calls, r.builds) == (3, 2) and "期待 4 個、実際 2 個" in llm.seen[2][-1]["content"]
    assert {c["name"] for c in r.changes} == {"体積", "φ20 の穴（z 方向）の数"}


def test_holes_nobody_asked_for_are_caught(sandbox):
    """計画にも依頼にも無い穴。体積の期待値が無くても気づく。"""
    checks = [c for c in CHECKS if c["kind"] != "volume"]
    extra = BASE.code.replace("    return", "    plate -= Pos(0, 0, 0) * Cylinder(2, 50)\n    return")
    r = design(Mock(as_json(edit({"width": 150}, checks=checks))), sandbox, "幅を150に", base=Base(BASE.code, material="aluminium"))
    assert r.status == "done"
    plan = r.plan
    before = {"params": OLD, "material": "aluminium", "parts": build_code(sandbox, BASE.code)["parts"]}
    rows = plans.judge_edit(plan, before, build_code(sandbox, extra, plan["params"]))
    assert [(x["name"], x["got"]) for x in rows if not x["ok"]] == [("計画に無い穴・軸・丸みが増えていない", "φ4 の穴（z 方向） 1 個")]


def test_changing_the_size_of_a_hole(sandbox):
    """径が寸法の式なら、元の穴の事だと分かる。数で書くなら、元の径を 0 個と書く。"""
    r = design(Mock(as_json(edit({"hole_d": 8}))), sandbox, "穴をφ8に", base=BASE)
    assert r.status == "done", r.message
    assert {(c["name"], c["before"], c["after"]) for c in r.changes if "数" in c["name"]} == {
        ("φ6 の穴（z 方向）の数", "4 個", "0 個"), ("φ8 の穴（z 方向）の数", "0 個", "4 個")}
    literal = copy.deepcopy(CHECKS)
    literal[4]["d"] = 8
    gone = literal + [{"part": "plate", "kind": "hole", "d": 6, "count": 0, "axis": "z"}]
    llm = Mock(as_json(edit({"hole_d": 8}, checks=literal)), as_json(edit({"hole_d": 8}, checks=gone)))
    r = design(llm, sandbox, "穴をφ8に", base=BASE)
    assert r.status == "done" and "count を 0" in llm.seen[1][-1]["content"]


def test_only_the_material_changes(sandbox):
    r = design(Mock(as_json(edit(changes={"material": "依頼"}, material="brass"))), sandbox, "材質を真鍮に", base=BASE)
    assert r.status == "done" and r.calls == 1 and r.changes == [] and r.plan["material"] == "brass"


def test_doing_nothing_is_not_done(sandbox):
    r = design(Mock(as_json(edit()), as_code(BASE.code)), sandbox, "角をもっと丸くして", base=BASE)
    assert r.status == "unfinished" and [c["name"] for c in r.checks if not c["ok"]] == ["形か材質が変わった"]


def test_a_value_nobody_asked_for_is_reported(sandbox):
    r = design(Mock(as_json(edit({"corner_r": 8}))), sandbox, "角をもっと丸くして", base=BASE)
    assert r.status == "done" and r.unasked == {"corner_r": [5, 8]} and "corner_r 5 → 8" in r.message


def test_parameters_in_use_are_the_ones_that_are_edited(sandbox):
    """前に寸法だけ変えた部品。コードの PARAMS ではなく、使っている値から直す。"""
    used = Base(BASE.code, {"width": 150}, "aluminium")
    llm = Mock(as_json(edit({"width": 150, "thickness": 12}, {"thickness": "依頼"})))
    r = design(llm, sandbox, "厚さを12に", base=used)
    assert r.status == "done", r.message
    assert r.plan["changed"] == {"thickness": [10, 12]} and r.built["parts"][0]["size"] == pytest.approx([150, 60, 12])


def test_a_broken_base_is_reported_without_asking_the_ai(sandbox):
    llm = Mock("x")
    r = design(llm, sandbox, "幅を150に", base=Base("x = ("))
    assert r.status == "error" and "元の部品" in r.message and not llm.seen


def test_edits_have_a_smaller_budget(sandbox):
    llm = Mock(*(f"{i} 番目の返事" for i in range(20)))
    assert design(llm, sandbox, "幅を150に", Budget(calls=3), base=BASE).calls <= 3
    codes = [as_code(f"x = undefined_{i}") for i in range(20)]
    r = design(Mock(as_json(edit({"rib": 3}, {})), *codes), sandbox, "高さ3のリブを足して", base=BASE)
    assert r.status == "unfinished" and r.calls == 6


# ---- 評価課題 E11〜E14 を、最後まで通す ------------------------------------------------------
@pytest.mark.parametrize("task", ["E01", "E04", "E06"])
def test_the_parts_we_hand_out_are_right(sandbox, task):
    assert all(r["ok"] for r in score(sandbox, BY_ID[task], BASES[task].code))


def sizes(part, x, y, z):
    return [{"part": part, "kind": "size", "axis": a, "value": v} for a, v in zip("xyz", (x, y, z))]


def whole(base, new, part, checks, **over):
    old = {"E04": {"outer_d": 120, "thickness": 12, "bore_d": 40, "pitch_d": 90, "bolt_d": 9, "bolt_count": 6},
           "E06": {"width": 80, "depth": 60, "height": 40, "wall": 2}}[base]
    return {"title": "x", "origin": "中心", "parts": [part], "checks": checks, "changes": {n: "依頼" for n in new},
            "params": {n: {"value": new.get(n, v), "source": "user" if n in new else "kept"} for n, v in old.items()}, **over}


FLANGE = whole("E04", {"bolt_count": 8}, "flange", sizes("flange", "outer_d", "outer_d", "thickness") + [
    {"part": "flange", "kind": "hole", "d": "bolt_d", "count": "bolt_count", "axis": "z"},
    {"part": "flange", "kind": "hole", "d": "bore_d", "count": 1, "axis": "z"},
    {"part": "flange", "kind": "shaft", "d": "outer_d", "count": 1, "axis": "z"}], unused={"6": "変える前の値"})
CASE = whole("E06", {"wall": 3}, "box", sizes("box", "width", "depth", "height") + [
    {"part": "box", "kind": "volume", "value": "width*depth*height - (width-2*wall)*(depth-2*wall)*(height-wall)"}])


@pytest.mark.parametrize("task, plan", [("E11", edit({"width": 150})), ("E12", FLANGE), ("E13", CASE)])
def test_edit_tasks_can_be_solved(sandbox, task, plan):
    record, result = solve(Mock(as_json(plan)), sandbox, BY_ID[task])
    assert record["passed"] and not record["silent"], (result.message, [i for i in record["items"] if not i["ok"]])


def test_an_impossible_edit_ends_with_a_reason(sandbox):  # E14
    stop = as_json({"stop": "奥行 60 では R30 が上限です"})
    record, _ = solve(Mock(stop), sandbox, BY_ID["E14"])
    assert record["passed"]
    # 計画では気づかなくても、作ってみて失敗すれば、AI に断る機会がある
    llm = Mock(as_json(edit({"corner_r": 40})), stop)
    record, result = solve(llm, sandbox, BY_ID["E14"])
    assert record["passed"] and result.builds == 1 and "動かした結果" in llm.seen[1][-1]["content"]
    # 理由を付けて近い値にすり替えたら、採点では「黙って間違えた」になり、利用者にも見える
    sly = edit({"corner_r": 20}, unused={"40": "入らないので 20 にした"})
    record, result = solve(Mock(as_json(sly)), sandbox, BY_ID["E14"])
    assert record["silent"] and not record["passed"] and "corner_r 5 → 20" in result.message
