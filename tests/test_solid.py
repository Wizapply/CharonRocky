"""手で作るソリッド（命令、図面の作り直し、保存、AI への引き渡し）。AI は模擬で、外へは何も送らない。"""

import math
import time

import pytest
from test_asset import TWO_CODE, TWO_PLAN, TWO_REQUEST, ask, points, server  # noqa: F401
from test_chat import settings  # noqa: F401
from test_design import CODE, PLAN, REQUEST, as_code, as_json
from test_rocky import call, core  # noqa: F401

from rocky.code_build import CodeError, CodeSession, build_code, run_code
from rocky.drawing import Drawings, compose
from rocky.solid import SPEC, EditError, check_edits

BOX = {"op": "box", "name": "a", "at": [0, 0, 0], "size": [40, 30, 20]}
PIN = {"op": "cylinder", "name": "c", "at": [20, 15, 0], "r": 5, "h": 20, "axis": "z"}
CUT = {"op": "subtract", "of": ["a"], "by": ["c"], "keep": False}
PI = math.pi


@pytest.fixture(scope="module")
def drawings(sandbox):
    d = Drawings(lambda: sandbox)
    yield d
    d.close()


def draw(drawings, *edits):
    made = drawings.build("", {}, "steel", list(edits))
    assert made["failed"] is None, made["failed"]
    return {p["name"]: p for p in made["parts"]}


def span(p):
    return [round(v, 3) for v in (*p["min"], *(a + b for a, b in zip(p["min"], p["size"])))]


MAKE = [
    (BOX, 24000, [0, 0, 0, 40, 30, 20]),
    ({**PIN, "axis": "x"}, PI * 500, [20, 10, -5, 40, 20, 5]),
    ({**PIN, "axis": "y"}, PI * 500, [15, 15, -5, 25, 35, 5]),
    ({**PIN, "h": -20}, PI * 500, [15, 10, -20, 25, 20, 0]),
    ({"op": "cone", "name": "a", "at": [0, 0, 0], "r1": 10, "r2": 0, "h": -20, "axis": "z"}, PI * 2000 / 3, [-10, -10, -20, 10, 10, 0]),
    ({"op": "cone", "name": "a", "at": [0, 0, 0], "r1": 5, "r2": 5, "h": 10, "axis": "z"}, PI * 250, [-5, -5, 0, 5, 5, 10]),
    ({"op": "sphere", "name": "a", "at": [1, 2, 3], "r": 10}, PI * 4000 / 3, [-9, -8, -7, 11, 12, 13]),
    ({"op": "torus", "name": "a", "at": [0, 0, 0], "r1": 10, "r2": 2, "axis": "x"}, 2 * PI**2 * 40, [-2, -12, -12, 2, 12, 12]),
    ({"op": "wedge", "name": "a", "at": [10, 10, 10], "size": [40, 30, 20]}, 12000, [10, 10, 10, 50, 40, 30]),
    ({"op": "extrude", "name": "a", "points": [[0, 0], [40, 0], [40, 10], [10, 10], [10, 30], [0, 30]], "z": 5, "h": -8}, 4800, [0, 0, -3, 40, 30, 5]),
    ({"op": "revolve", "name": "a", "points": [[5, 0], [10, 0], [10, 20], [5, 20]], "at": [1, 0, 0], "angle": 360}, PI * 1500, [-9, -10, 0, 11, 10, 20]),
]


@pytest.mark.parametrize("edit,volume,where", MAKE, ids=[f"{m[0]['op']}-{i}" for i, m in enumerate(MAKE)])
def test_every_primitive_is_where_it_was_drawn(drawings, edit, volume, where):
    p, = draw(drawings, edit).values()
    assert p["volume"] == pytest.approx(volume, rel=1e-6) and span(p) == pytest.approx(where, abs=2e-3) and p["valid"]


CHANGE = [
    ([CUT], {"a": 24000 - PI * 500}),
    ([{**CUT, "keep": True}], {"a": 24000 - PI * 500, "c": PI * 500}),
    ([{**PIN, "name": "d", "h": 40}, {"op": "union", "of": ["a", "d"]}], {"a": 24000 + PI * 500, "c": PI * 500}),
    ([{"op": "intersect", "of": ["a", "c"]}], {"a": PI * 500}),
    ([{"op": "fillet", "of": "a", "edges": [[0, 0, 10], [40, 30, 10]], "r": 5}], {"a": 24000 - 2 * (1 - PI / 4) * 25 * 20, "c": PI * 500}),
    ([{"op": "chamfer", "of": "a", "edges": [[20, 0, 20]], "d": 3}], {"a": 24000 - 180, "c": PI * 500}),
    ([{"op": "press", "of": "a", "face": [20, 15, 20], "d": 10}], {"a": 36000, "c": PI * 500}),
    ([{"op": "press", "of": "a", "face": [40, 15, 10], "d": -10}], {"a": 18000, "c": PI * 500}),
    ([{"op": "shell", "of": "a", "faces": [[20, 15, 20]], "t": 2}], {"a": 24000 - 36 * 26 * 18, "c": PI * 500}),
    ([{"op": "scale", "of": ["a"], "at": [0, 0, 0], "by": 2}], {"a": 192000, "c": PI * 500}),
    ([{"op": "delete", "of": ["a"]}], {"c": PI * 500}),
    ([{"op": "rename", "of": "a", "name": "台"}], {"台": 24000, "c": PI * 500}),
]


@pytest.mark.parametrize("edits,volumes", CHANGE, ids=[f"{c[0][-1]['op']}-{i}" for i, c in enumerate(CHANGE)])
def test_every_change_gives_the_theoretical_volume(drawings, edits, volumes):
    made = draw(drawings, BOX, PIN, *edits)
    assert {n: p["volume"] for n, p in made.items()} == pytest.approx(volumes, rel=1e-6)


@pytest.mark.parametrize("edit,change", [
    ({"op": "fillet", "of": "a", "edges": [[0, 0, 10]], "r": 5}, -(1 - PI / 4) * 25 * 20),
    ({"op": "chamfer", "of": "a", "edges": [[0, 0, 10]], "d": 3}, -90),
    ({"op": "press", "of": "a", "face": [2, 2, 20], "d": 10}, 12000 - PI * 250),
    ({"op": "shell", "of": "a", "faces": [[2, 2, 20]], "t": 2}, -(36 * 26 - PI * 49) * 18),
])
def test_earlier_cuts_survive_later_edits(drawings, edit, change):
    """くり抜いた後に丸めても、穴が埋まらない（辺が、加工前の形を親として覚えていることがある）。"""
    for move in ([], [{"op": "move", "of": ["a"], "by": [0, 0, 0]}], [{"op": "rename", "of": "a", "name": "b"}, {"op": "rename", "of": "b", "name": "a"}]):
        assert draw(drawings, BOX, PIN, CUT, *move, edit)["a"]["volume"] == pytest.approx(24000 - PI * 500 + change, rel=1e-6)


def test_picked_edges_follow_when_the_part_is_resized(drawings):
    """履歴で箱の大きさを変えても、丸めた角は付いてくる。外形を渡さなければ、別の辺に当てずに失敗する。"""
    cut = {"op": "fillet", "of": "a", "edges": [[40, 30, 7]], "r": 5}
    made = draw(drawings, {**BOX, "size": [70, 50, 20]}, {**cut, "in": [0, 0, 0, 40, 30, 20]})
    assert made["a"]["volume"] == pytest.approx(70 * 50 * 20 - (1 - PI / 4) * 25 * 20)
    assert "見つかりません" in drawings.build("", {}, "steel", [{**BOX, "size": [70, 50, 20]}, cut])["failed"]["error"]
    with pytest.raises(EditError):
        check_edits([{**cut, "in": [0, 0, 0]}])


def test_scaling_keeps_the_base_point(drawings):
    """動かしたり回したりした後でも、尺度変更は打った基点から測る。"""
    half = {"op": "scale", "of": ["a"], "at": [0, 0, 0], "by": 0.5}
    move = {"op": "move", "of": ["a"], "by": [25, 5, 0]}
    turn = {"op": "rotate", "of": ["a"], "at": [0, 0, 0], "axis": "z", "angle": 90}
    assert span(draw(drawings, BOX, move, half)["a"]) == [12.5, 2.5, 0, 32.5, 17.5, 10]
    assert span(draw(drawings, BOX, move, {**half, "at": [25, 5, 0]})["a"]) == [25, 5, 0, 45, 20, 10]
    assert span(draw(drawings, BOX, turn, move, half, move)["a"]) == [22.5, 7.5, 0, 37.5, 27.5, 10]
    assert span(draw(drawings, BOX, move, half, {**half, "by": 2})["a"]) == [25, 5, 0, 65, 35, 20]


def test_moving_and_copying(drawings):
    made = draw(drawings, BOX, {"op": "material", "of": ["a"], "material": "brass"}, {"op": "move", "of": ["a"], "by": [1, 2, 3]},
                {"op": "copy", "of": ["a"], "names": ["b", "d"], "by": [50, 0, 0]}, {"op": "rotate", "of": ["b"], "at": [0, 0, 0], "axis": "z", "angle": 90},
                {"op": "mirror", "of": ["a"], "names": ["m"], "at": [0, 0, 0], "axis": "x"}, {**PIN, "at": [20, 0, 0]},
                {"op": "polar", "of": ["c"], "names": ["c2", "c3"], "at": [0, 0, 0], "axis": "z", "angle": 120},
                {"op": "insert", "name": "bolt", "spec": {"part": "cap_screw"}, "at": [0, 0, 50]})
    assert span(made["a"]) == [1, 2, 3, 41, 32, 23] and span(made["d"]) == [101, 2, 3, 141, 32, 23]
    assert span(made["b"]) == [-32, 51, 3, -2, 91, 23] and span(made["m"]) == [-41, 2, 3, -1, 32, 23]
    assert made["c3"]["center"] == pytest.approx([-10, -math.sqrt(300), 10], abs=1e-6)
    assert [made[n]["material"] for n in ("a", "d", "m", "c", "bolt")] == ["brass", "brass", "brass", "steel", "steel"]
    assert made["a"]["mass"] == pytest.approx(24000e-9 * 8500)


@pytest.mark.parametrize("edits,index,text", [
    ([BOX, BOX], 1, "もう使われています"), ([CUT], 0, "a がありません"), ([BOX, {"op": "fillet", "of": "a", "edges": [[10, 10, 10]], "r": 2}], 1, "見つかりません"),
    ([BOX, {"op": "fillet", "of": "a", "edges": [[0, 0, 10]], "r": 50}], 1, "作れません"), ([BOX, {"op": "press", "of": "a", "face": [40, 15, 10], "d": -50}], 1, "なくなります"),
    ([{"op": "extrude", "name": "k", "points": [[0, 0], [10, 10], [10, 0], [0, 10]], "z": 0, "h": 8}], 0, "交わっている"),
    ([BOX, PIN, {"op": "press", "of": "c", "face": [25, 15, 10], "d": 5}], 2, "平らな面だけ"),
])
def test_what_fails_is_said_and_the_rest_stays(drawings, edits, index, text):
    made = drawings.build("", {}, "steel", edits)
    assert made["failed"]["index"] == index and text in made["failed"]["error"]
    assert len(made["parts"]) == index
    assert draw(drawings, BOX)["a"]["volume"] == pytest.approx(24000)  # 失敗した後も使える


@pytest.mark.parametrize("edit", [
    {"op": "nope"}, {}, 5, {**BOX, "size": [1, 2, 0]}, {**BOX, "size": [1, 2]}, {**BOX, "at": [0, 0, float("nan")]}, {**BOX, "x": 1}, {**BOX, "name": "a b"},
    {**BOX, "name": "__import__('os')"}, {**PIN, "axis": "w"}, {**PIN, "r": True}, {**PIN, "h": 0}, {**CUT, "of": []}, {**CUT, "of": ["a", "a"]},
    {"op": "insert", "name": "k", "spec": {"part": "nope"}, "at": [0, 0, 0]}, {"op": "torus", "name": "k", "at": [0, 0, 0], "r1": 2, "r2": 3, "axis": "z"},
    {"op": "copy", "of": ["a", "b"], "names": ["c"], "by": [1, 0, 0]}, {"op": "material", "of": ["a"], "material": "gold"},
])
def test_bad_edits_are_refused(edit):
    with pytest.raises(EditError):
        check_edits([edit])


def test_untouched_parts_are_reused_and_it_is_quick(drawings):
    first = draw(drawings, BOX, PIN)
    started = time.monotonic()
    second = draw(drawings, BOX, PIN, {"op": "move", "of": ["c"], "by": [1, 0, 0]})
    assert time.monotonic() - started < 1
    assert second["a"] == first["a"] and second["c"]["sha"] == first["c"]["sha"]      # 動かしただけなら、形は送り直さない
    assert first["c"]["matrix"] is None and second["c"]["matrix"] == pytest.approx([1, 0, 0, 0.001, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1])
    assert draw(drawings, BOX, PIN)["c"] == first["c"]                                # 元に戻す
    doc, at = points(drawings.file(first["a"]["sha"]))
    assert doc["accessors"][0]["count"] == len(at) and max(p[1] for p in at) == pytest.approx(0.02)
    assert drawings.clashes("", {}, "steel", [BOX, PIN])[0][:3] == ("a", "c", pytest.approx(PI * 500))


def test_turned_parts_are_measured_where_they_are(drawings):
    """形を使い回しても、外形・重心・置き場所は、動かした後の物になる。"""
    turn = {"op": "rotate", "of": ["a"], "at": [0, 0, 0], "axis": "z", "angle": 30}
    a = draw(drawings, BOX, turn, {"op": "move", "of": ["a"], "by": [0, 0, 5]})["a"]
    c, s = math.cos(math.radians(30)), 0.5
    assert span(a) == pytest.approx([-30 * s, 0, 5, 40 * c, 40 * s + 30 * c, 25], abs=2e-3)
    assert a["center"] == pytest.approx([20 * c - 15 * s, 20 * s + 15 * c, 15]) and a["volume"] == pytest.approx(24000)
    m, (_, at) = a["matrix"], points(drawings.file(a["sha"]))
    there = [[sum(m[r * 4 + k] * p[k] for k in range(3)) + m[r * 4 + 3] for r in range(3)] for p in at]  # 画面の座標（m、Y が上）
    assert [f(p[k] for p in there) for k, f in ((0, min), (0, max), (1, min), (1, max), (2, min), (2, max))] == pytest.approx(
        [-0.015, 0.04 * c, 0.005, 0.025, -(0.04 * s + 0.03 * c), 0], abs=1e-5)
    cut = draw(drawings, BOX, turn, {**PIN, "at": [0, 0, 0], "r": 2}, CUT)["a"]                        # 動かした後に削った物は、別の形
    assert cut["sha"] != a["sha"] and cut["matrix"] is None and cut["volume"] < 24000


UNITS = """
PARAMS = {"w": 10, "h": 20, "t": 5}
calls = []
def unit_a(p):
    calls.append("a")
    return Box(p["w"], 10, 10)
def unit_b(p):
    calls.append("b")
    return Box(p["h"], 10, 10)
def unit_c(p):
    calls.append("c")
    p["t"] = p["t"] + 1
    return Box(5, 5, p["t"])
def unit_d(p):
    calls.append("d")
    return Box(3, 3, 3)
def build(p):
    if p["w"] > 90:
        raise ValueError("広すぎます")
    a, b, c, d = unit_a(p), unit_b(p), unit_c(p), unit_d(p)
    d.move(Location((p["t"], 0, 0)))
    n = Box(len(calls), 1, 1)
    return {"parts": {"a": a, "b": Pos(0, 50, 0) * b, "c": Pos(0, 100, 0) * c, "d": Pos(0, 150, 0) * d, "n": Pos(0, 200, 0) * n}}
"""


def test_changing_a_size_only_makes_what_reads_it(sandbox, drawings):
    """寸法を変えると、その寸法を読む部品だけを作り直す。結果は、初めから作った物と同じ。"""
    coder = CodeSession(sandbox, UNITS)
    try:
        first = coder.run({}, "steel")[1]
        again = coder.run({"w": 12}, "steel")[1]
        fresh = run_code(sandbox, UNITS, {"w": 12})[1]
        assert again[:4] == fresh[:4] and again[1:4] == first[1:4] and again[0] != first[0]
        with pytest.raises(CodeError, match="広すぎます"):
            coder.run({"w": 99}, "steel")
        assert coder.running() and coder.run({}, "steel")[1][:4] == first[:4]                         # 失敗しても続けられる
    finally:
        coder.close()
    made = [{p["name"]: p for p in drawings.build(UNITS, {"w": w}, "steel", [])["parts"]} for w in (10, 12)]
    assert made[0]["b"] == made[1]["b"] and [m["a"]["size"][0] for m in made] == pytest.approx([10, 12])
    assert made[1]["n"]["size"][0] == pytest.approx(4 + 3)                                            # 2 度目は a・c・d だけ（c は寸法を書き換え、d はその場で動かされる）
    with pytest.raises(CodeError, match="広すぎます"):
        drawings.build(UNITS, {"w": 99}, "steel", [])
    assert drawings.build(UNITS, {"w": 12}, "steel", [BOX | {"name": "z"}])["failed"] is None


def test_one_code_makes_the_same_shape(sandbox):
    """保存する part.py だけで、同じ形になる。重ねてまとめても壊れない。"""
    one = compose(CODE, [{"op": "press", "of": "plate", "face": [0, 0, 3], "d": 4}])
    two = compose(one, [{"op": "delete", "of": ["plate"]}, BOX])
    three = compose(two, [PIN, CUT])
    assert build_code(sandbox, one, {"width": 100})["parts"][0]["size"] == pytest.approx([100, 50, 10])
    assert build_code(sandbox, two)["parts"][0]["volume"] == pytest.approx(24000)
    assert build_code(sandbox, three)["parts"][0]["volume"] == pytest.approx(24000 - PI * 500)
    assert compose(CODE, []) == CODE and set(SPEC) >= {"box", "subtract"}


def test_draw_save_open_and_go_on(server):  # noqa: F811
    s = server()
    made = call(s, "POST", "/api/solid", {"base": None, "edits": [BOX, PIN, CUT]})[1]
    assert made["failed"] is None and call(s, "GET", f"/api/solid/{made['parts'][0]['sha']}.glb")[1][:4] == b"glTF"
    doc = {"base": None, "edits": [BOX, PIN, CUT]}
    assert call(s, "POST", "/api/designs/mine/versions", {"base": 0, "solid": doc, "title": "穴の箱"})[0] == 200
    build = call(s, "GET", "/api/designs/mine/v1")[1]
    assert (build["title"], build["edits"], build["spec"]["params"]) == ("穴の箱", [BOX, PIN, CUT], {})
    doc = {"base": {"design": "mine", "version": 1}, "edits": [BOX, {**PIN, "r": 6}, CUT]}                      # 前の命令の値だけを直す
    saved = call(s, "POST", "/api/designs/mine/versions", {"base": 1, "solid": doc})[1]
    assert saved["versions"][1]["note"] == "手で編集: 円柱"
    assert call(s, "GET", "/api/designs/mine/v2")[1]["parts"][0]["volume"] == pytest.approx(24000 - PI * 720)
    assert call(s, "POST", "/api/designs/mine/v2/place", {})[0] == 200
    for bad, status in (({"base": None, "edits": [{"op": "x"}]}, 422), ({"base": 5}, 400), ({"base": {"design": "none", "version": 1}}, 404),
                        ({"base": None, "params": {"w": 5}}, 400), ("x", 400), ({"base": {"job": "000000000000"}}, 404)):
        assert call(s, "POST", "/api/solid", bad)[0] == status, bad
    assert call(s, "POST", "/api/designs/mine/versions", {"base": 2, "solid": {"base": None, "edits": [BOX, CUT]}})[0] == 422


def test_ai_parts_can_be_edited_by_hand_and_by_ai_again(server):  # noqa: F811
    s = server(as_json(PLAN), as_code(CODE))
    job = ask(s, REQUEST)
    hole = {"op": "cylinder", "name": "tool", "at": [0, 0, -10], "r": 10, "h": 20, "axis": "z"}
    cut = {"op": "subtract", "of": ["plate"], "by": ["tool"], "keep": False}
    doc = {"base": {"job": job["id"]}, "params": {"width": 100}, "edits": [hole, cut]}
    made = call(s, "POST", "/api/solid", doc)[1]
    assert made["parts"][0]["size"] == pytest.approx([100, 50, 6]) and made["params"]["width"] == 100
    assert made["parts"][0]["volume"] == pytest.approx(100 * 50 * 6 - 4 * PI * 2.5**2 * 6 - PI * 600)
    assert call(s, "POST", "/api/designs/p/versions", {"base": 0, "solid": doc})[0] == 200
    build = call(s, "GET", "/api/designs/p/v1")[1]
    assert build["sources"]["width"] == "user" and build["spec"]["params"]["width"] == 100 and len(build["edits"]) == 2

    params = {n: {"value": 100 if n == "width" else p["value"], "source": "kept"} for n, p in PLAN["params"].items()}
    checks = [c for c in PLAN["checks"] if c["kind"] != "volume"] + [{"part": "plate", "kind": "hole", "d": 20, "count": 1, "axis": "z"}]
    params["thickness"] = {"value": 8, "source": "user"}
    s.ai.replies += [as_json({**PLAN, "params": params, "checks": checks, "changes": {"thickness": "依頼"}})]
    job = ask(s, "厚さを8に", solid={"base": {"design": "p", "version": 1}, "params": {}, "edits": build["edits"]})
    assert (job["home"], job["edits"]) == ("p", []) and "apply_edits" in job["code"] and "'r': 10" in s.ai.seen[2][-1]["content"]
    assert job["parts"][0]["volume"] == pytest.approx(100 * 50 * 8 - 4 * PI * 2.5**2 * 8 - PI * 800)   # 手で開けた穴も残る


def test_hand_edits_on_two_parts_keep_materials(server):  # noqa: F811
    s = server(as_json(TWO_PLAN), as_code(TWO_CODE))
    job = ask(s, TWO_REQUEST)
    doc = {"base": {"job": job["id"]}, "edits": [{"op": "material", "of": ["pin"], "material": "brass"}]}
    assert call(s, "POST", "/api/solid/clashes", doc)[1] == {"clashes": []}
    assert call(s, "POST", "/api/designs/two/versions", {"base": 0, "solid": doc})[0] == 200
    assert [p["material"] for p in call(s, "GET", "/api/designs/two/v1")[1]["parts"]] == ["steel", "brass"]
