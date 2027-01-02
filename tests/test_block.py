"""ブロック（まとめる、置く、複写する、分解する）。手の命令と、AI からの命令。AI は模擬で、外へは何も送らない。"""

import json
import math

import pytest
from test_assembly import DATA, REQUEST, Team
from test_asset import ask, server  # noqa: F401
from test_chat import finish, settings  # noqa: F401
from test_design import as_json
from test_rocky import call, core  # noqa: F401
from test_solid import BOX, CUT, PIN, draw, drawings, span  # noqa: F401

from rocky import solid
from rocky.code_build import build_code
from rocky.drawing import compose
from rocky.solid import EditError, check_edits

PI = math.pi
LID = {"op": "box", "name": "lid", "at": [0, 0, 20], "size": [40, 30, 5]}
SET = {"op": "block", "name": "case", "of": ["a", "lid"], "at": [0, 0, 0]}
PUT = {"op": "place", "name": "two", "block": "case", "at": [100, 0, 0], "axis": "z", "angle": 90}


def whole(drawings, *edits):  # noqa: F811
    made = drawings.build("", {}, "steel", list(edits))
    assert made["failed"] is None, made["failed"]
    return made, {p["name"]: p for p in made["parts"]}


def test_a_block_is_made_and_placed(drawings):  # noqa: F811
    brass = {"op": "material", "of": ["lid"], "material": "brass"}
    made, parts = whole(drawings, BOX, LID, brass, SET, PUT)
    assert made["blocks"]["case"] == {"at": [0, 0, 0], "parts": ["a", "lid"], "shapes": [{k: parts[n][k] for k in ("material", "sha", "matrix")} for n in ("a", "lid")]}
    assert made["groups"] == {"case_1": {"block": "case", "parts": ["a", "lid"]}, "two": {"block": "case", "parts": ["two_a", "two_lid"]}}
    assert span(parts["a"]) == [0, 0, 0, 40, 30, 20]                                  # もとの部品は動かない
    assert span(parts["two_a"]) == [70, 0, 0, 100, 40, 20] and span(parts["two_lid"]) == [70, 0, 20, 100, 40, 25]
    assert parts["two_lid"]["material"] == "brass" and parts["two_a"]["volume"] == pytest.approx(24000)
    corner = whole(drawings, BOX, LID, {**SET, "at": [40, 30, 0]}, {**PUT, "angle": 0})[1]
    assert span(corner["two_a"]) == [60, -30, 0, 100, 0, 20]                          # 基点が、置いた点に来る


def test_a_placement_moves_as_one(drawings):  # noqa: F811
    made, parts = whole(
        drawings, BOX, LID, SET, {"op": "move", "of": ["case_1"], "by": [0, 0, 5]}, {"op": "copy", "of": ["case_1"], "names": ["c2", "c3"], "by": [50, 0, 0]},
        {"op": "mirror", "of": ["case_1"], "names": ["m"], "at": [0, 0, 0], "axis": "x"}, {"op": "polar", "of": ["case_1"], "names": ["p"], "at": [0, 0, 0], "axis": "z", "angle": 180},
        {"op": "rotate", "of": ["c2"], "at": [50, 0, 0], "axis": "z", "angle": 90}, {"op": "scale", "of": ["c3"], "at": [100, 0, 5], "by": 2},
        {"op": "material", "of": ["c3"], "material": "abs"}, {"op": "rename", "of": "m", "name": "left"}, {"op": "delete", "of": ["p"]})
    assert list(made["groups"]) == ["case_1", "c2", "c3", "left"] and {g["block"] for g in made["groups"].values()} == {"case"}
    assert span(parts["lid"]) == [0, 0, 25, 40, 30, 30] and span(parts["c2_lid"]) == [20, 0, 25, 50, 40, 30]
    assert span(parts["c3_lid"]) == [100, 0, 45, 180, 60, 55] and span(parts["m_a"]) == [-40, 0, 5, 0, 30, 25]
    shape = made["blocks"]["case"]["shapes"][0]
    assert shape["matrix"] is None and parts["a"]["matrix"][7] == pytest.approx(0.005) and shape["sha"] == parts["a"]["sha"] and drawings.file(shape["sha"])   # 定義は動かない
    assert parts["c3_a"]["material"] == parts["c3_lid"]["material"] == "abs" and not any(n.startswith("p_") for n in parts)


def test_changing_what_is_inside_changes_every_placement(drawings):  # noqa: F811
    """ブロック化より前の値を直すと、置いた物がすべて変わる。"""
    parts = whole(drawings, {**BOX, "size": [60, 30, 20]}, PIN, CUT, LID, SET, PUT, {**PUT, "name": "three", "at": [300, 0, 0]})[1]
    assert [parts[n]["volume"] for n in ("a", "two_a", "three_a")] == pytest.approx([36000 - PI * 500] * 3)


def test_explode_and_nested_blocks(drawings):  # noqa: F811
    made, parts = whole(drawings, BOX, LID, SET, PUT, {"op": "explode", "of": ["two"]}, {"op": "fillet", "of": "two_a", "edges": [[70, 0, 10]], "r": 5})
    assert list(made["groups"]) == ["case_1"] and parts["two_a"]["volume"] == pytest.approx(24000 - (1 - PI / 4) * 25 * 20)
    assert parts["a"]["volume"] == pytest.approx(24000)
    made, parts = whole(drawings, BOX, LID, SET, {**PIN, "at": [20, 15, 25]}, {"op": "block", "name": "big", "of": ["case_1", "c"], "at": [0, 0, 0]}, {**PUT, "block": "big"})
    assert made["groups"] == {"big_1": {"block": "big", "parts": ["a", "lid", "c"]}, "two": {"block": "big", "parts": ["two_a", "two_lid", "two_c"]}}
    assert list(made["blocks"]) == ["case", "big"]                                    # 中にしたブロックも、後からまた置ける


@pytest.mark.parametrize("edit,text", [
    ({"op": "move", "of": ["lid"], "by": [1, 0, 0]}, "ブロック case_1 の中"), ({"op": "fillet", "of": "case_1", "edges": [[0, 0, 10]], "r": 1}, "分解"),
    ({"op": "subtract", "of": ["case_1"], "by": ["c"], "keep": True}, "分解"), ({"op": "subtract", "of": ["c"], "by": ["a"], "keep": True}, "case_1 の中"),
    ({"op": "explode", "of": ["c"]}, "ブロックではありません"), ({"op": "block", "name": "case", "of": ["c"], "at": [0, 0, 0]}, "もうあります"),
    ({**PUT, "block": "none"}, "ブロック none がありません"), ({**PUT, "name": "c"}, "もう使われています"), ({**PUT, "name": "case_1"}, "もう使われています"),
    ({"op": "copy", "of": ["c"], "names": ["case_1"], "by": [1, 0, 0]}, "もう使われています")])
def test_what_cannot_be_done_is_said(drawings, edit, text):  # noqa: F811
    made = drawings.build("", {}, "steel", [BOX, LID, SET, PIN, edit])
    assert made["failed"]["index"] == 4 and text in made["failed"]["error"]


def test_names_never_collide(drawings):  # noqa: F811
    long = "x" * 40
    made, parts = whole(drawings, {**BOX, "name": long}, {**LID, "name": "two_lid"}, {**SET, "name": long, "of": [long, "two_lid"]}, {**PUT, "block": long}, {**PUT, "name": "two2", "block": long})
    assert len(parts) == 6 and all(len(n) <= 40 for n in [*parts, *made["groups"]])
    for bad in ({**PUT, "angle": 400}, {**PUT, "axis": "w"}, {**SET, "of": []}, {**SET, "name": "a b"}, {k: v for k, v in PUT.items() if k != "angle"}):
        with pytest.raises(EditError):
            check_edits([bad])


def test_many_parts_are_limited(drawings):  # noqa: F811
    row = {"op": "copy", "of": ["case_1"], "names": [f"c{i}" for i in range(128)], "by": [50, 0, 0]}
    assert f"{solid.MAX_PARTS} 個まで" in drawings.build("", {}, "steel", [BOX, LID, SET, row])["failed"]["error"]
    assert len(whole(drawings, BOX, LID, SET, {**row, "names": row["names"][:127]})[1]) == solid.MAX_PARTS == 256


def test_one_code_keeps_the_blocks(sandbox, drawings):  # noqa: F811
    """まとめた part.py だけで同じ形とブロックになり、その続きでも、まだ置いていないブロックを置ける。"""
    code = compose("", [BOX, LID, {"op": "material", "of": ["lid"], "material": "brass"}, SET, {"op": "delete", "of": ["case_1"]}, PIN])
    built = build_code(sandbox, code)
    assert [p["name"] for p in built["parts"]] == ["c"] and built["groups"] == {} and built["blocks"]["case"]["parts"] == ["a", "lid"]
    made = drawings.build(code, {}, "steel", [PUT])
    assert made["failed"] is None and [(p["name"], p["material"]) for p in made["parts"]] == [("c", "steel"), ("two_a", "steel"), ("two_lid", "brass")]


def test_save_and_open(server):  # noqa: F811
    s = server()
    doc = {"base": None, "edits": [BOX, LID, SET, PUT]}
    assert call(s, "POST", "/api/designs/cases/versions", {"base": 0, "solid": doc})[0] == 200
    build = call(s, "GET", "/api/designs/cases/v1")[1]
    assert build["groups"]["two"] == {"block": "case", "parts": ["two_a", "two_lid"]} and build["blocks"]["case"]["at"] == [0, 0, 0]
    saved = call(s, "POST", "/api/designs/cases/versions", {"base": 1, "solid": {"base": {"design": "cases", "version": 1}, "edits": [*doc["edits"], {**PUT, "name": "three", "at": [0, 200, 0]}]}})[1]
    assert saved["versions"][1]["note"] == "手で編集: ブロックの配置"
    assert call(s, "POST", "/api/designs/cases/v2/place", {})[0] == 200


# ---- AI から ------------------------------------------------------------------
def test_ai_makes_and_places_a_block_in_a_hand_drawing(server):  # noqa: F811
    near = {"edits": [SET, {**PUT, "at": [20, 0, 0], "angle": 0}]}
    s = server(as_json({"edits": [{**SET, "of": ["a", "none"]}]}), as_json(near), as_json({"edits": [SET, {**PUT, "angle": 0}]}))
    job = ask(s, "箱とふたをまとめて、隣にもう 1 組", solid={"base": None, "edits": [BOX, LID]})
    assert job["status"] == "done", job["message"]
    assert "none がありません" in s.ai.seen[1][-1]["content"] and "重なりができます" in s.ai.seen[2][-1]["content"]     # 間違いと重なりは、直させる
    assert job["edits"] == [BOX, LID, SET, {**PUT, "angle": 0}] and job["code"] == "" and list(job["groups"]) == ["case_1", "two"]
    assert [c["part"] for c in job["changes"]] == ["case_1", "two"] and "ブロック化 1、ブロックの配置 1" in job["message"]

    s.ai.replies += [as_json({"edits": [{"op": "copy", "of": ["two"], "names": ["three"], "by": [0, 50, 0]}]})]                       # 続けて頼む
    nxt = ask(s, "もう 1 つ奥に", after=job["id"])
    assert nxt["status"] == "done" and len(nxt["parts"]) == 6 and len(nxt["edits"]) == 5
    assert "今あるブロック\n- case: 基点 (0, 0, 0)、配置 case_1（a・lid）、two（two_a・two_lid）" in s.ai.seen[-1][-1]["content"]
    assert call(s, "POST", "/api/designs/ai-cases/versions", {"base": 0, "ai": nxt["id"]})[0] == 200
    assert call(s, "GET", "/api/designs/ai-cases/v1")[1]["edits"] == nxt["edits"]


def test_ai_may_overlap_only_with_a_reason(server):  # noqa: F811
    s = server(as_json({"edits": [{**PUT, "name": "x", "block": "case", "at": [30, 0, 0], "angle": 0}], "accept": "はめ込む"}))
    job = ask(s, "はめ込んで", solid={"base": None, "edits": [BOX, LID, SET]})
    assert job["status"] == "done" and "重なりを許した所" in job["message"] and "はめ込む" in job["message"]
    s.ai.replies += [as_json({"edits": [{**BOX, "name": "k"}]})] * 3                     # 形を作る命令は、AI には使わせない
    status, job = call(s, "POST", "/api/ai", {"text": "箱を足して", "solid": {"base": None, "edits": [BOX]}})
    job = finish(s.jobs.get(job["id"]))
    assert job["status"] == "unfinished" and "使えるのは" in job["message"] and not job["parts"]


def test_ai_copies_a_block_in_an_assembly(server):  # noqa: F811
    """組立では、部品を作り直さずに済み、組立図も残るので、後で寸法を変えると写した物にも届く。"""
    s = server()
    pair = {"op": "block", "name": "pair", "of": ["piston_1", "piston_2"], "at": [0, 0, 40]}
    put = {"op": "place", "name": "far", "block": "pair", "at": [0, 100, 40], "axis": "z", "angle": 90}
    s.jobs.connect = Team([as_json({"assembly": "部品が多い"}), as_json(DATA)])
    first = ask(s, REQUEST)
    s.jobs.connect = team = Team([as_json({"edits": [pair, put]})])
    job = ask(s, "ピストン 2 個をブロックにして、もう 1 組を離して置いて", after=first["id"])
    assert job["status"] == "done", job["message"]
    assert len(team.seen) == 1 and "piston_1: x -23〜-7、y -8〜8、z 40〜50" in team.seen[0][1]["content"]
    assert job["assembly"] and len(job["parts"]) == 6 and job["groups"]["far"] == {"block": "pair", "parts": ["far_piston_1", "far_piston_2"]}
    assert {p["name"]: [round(v, 3) for v in p["min"]] for p in job["parts"]}["far_piston_2"] == [-8, 107, 40]

    s.jobs.connect = Team([as_json({"params": {"pitch": {"value": 40, "source": "user"}}})])
    job = ask(s, "ピッチを 40 に", after=job["id"])
    assert job["status"] == "done", job["message"]
    assert len(job["edits"]) == 2 and {p["name"]: [round(v, 3) for v in p["min"]] for p in job["parts"]}["far_piston_2"] == [-8, 112, 40]
    json.dumps(job, allow_nan=False)
