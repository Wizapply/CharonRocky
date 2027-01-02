"""ばねのある機械。形は Rocky が作り、動きに合わせて伸び縮みする。AI は模擬で、外へは何も送らない。"""

import copy
import math
import xml.etree.ElementTree as ET

import pytest
from test_asset import ask, server  # noqa: F401
from test_assembly import Team, run
from test_chat import settings  # noqa: F401
from test_design import as_json
from test_rocky import call, core  # noqa: F401

from rocky import machine, motion
from rocky.assembly import compose, merge, read
from rocky.code_build import build_code
from rocky.plan import PlanError

S, C = "sin(radians(a))", "cos(radians(a))"
LEAN, LONG = f"degrees(atan(8*{S}/(60 + 8*{C})))", f"sqrt(3664 + 960*{C})"     # 支点 (0, 80, 0) からクランクのピンまでの傾きと長さ
SIT = [0, f"80 - 10*sin(radians({LEAN}))", f"10*cos(radians({LEAN}))"]        # 傾くばねの下の端


def made(name, title, spec, box, **place):
    return {"name": name, "title": title, "material": "steel", "spec": spec, "box": box, "place": [{"name": name, "at": [0, 0, 0], **place}]}


def coil(name, free, **place):
    return {"name": name, "title": "ばね", "material": "steel", "spring": {"wire_d": "wire", "outer_d": 16, "coils": 5, "free": free}, "place": [{"name": name, "at": [0, 0, 0], **place}]}


# 立てて押すばねと、支点とクランクの間で傾きながら伸び縮みするばね
DATA = {
    "title": "ばねの台", "origin": "台の上の面の中心",
    "params": {"a": {"value": 30, "source": "assumed", "title": "クランクの角度"}, "wire": {"value": 2, "source": "user", "title": "線径"}},
    "units": [
        made("base", "台", "上の面が Z 0 の角の板。30 x 30、厚さ 5 にする。", [[-15, 15], [-15, 15], [-5, 0]]),
        made("cap", "押し板", "下の面が Z 0 の角の板。20 x 20、厚さ 4 にする。", [[-10, 10], [-10, 10], [0, 4]], at=[0, 0, f"30 + 4*{S}"]),
        made("crank", "クランク", "X 12〜20 の角の棒。軸から +Z へ 8 の所がピン。", [[12, 20], [-4, 4], [-4, 12]], at=[0, 80, 60], rot=["a", 0, 0]),
        made("foot", "下の受け", "支点が原点。Z 8〜10 の角の板にする。", [[-9, 9], [-9, 9], [8, 10]], at=[0, 80, 0], rot=[LEAN, 0, 0]),
        made("head", "上の受け", "ピンが原点。Z -10〜-8 の角の板にする。", [[-9, 9], [-9, 9], [-10, -8]], at=[0, f"80 - 8*{S}", f"60 + 8*{C}"], rot=[LEAN, 0, 0]),
        coil("coil", 36, length=f"30 + 4*{S}"), coil("strut", 50, at=SIT, rot=[LEAN, 0, 0], length=f"{LONG} - 20")],
    "contacts": [], "motion": {"drivers": [{"param": "a", "title": "クランクの角度", "min": 0, "max": 360, "loop": True}]}}
CODES = {"base": "def make(p):\n    return Pos(0, 0, -2.5) * Box(30, 30, 5)\n", "cap": "def make(p):\n    return Pos(0, 0, 2) * Box(20, 20, 4)\n",
         "crank": "def make(p):\n    return Pos(16, 0, 4) * Box(8, 8, 16)\n", "foot": "def make(p):\n    return Pos(0, 0, 9) * Box(18, 18, 2)\n",
         "head": "def make(p):\n    return Pos(0, 0, -9) * Box(18, 18, 2)\n"}


def changed(name, place=None, **more):
    data = copy.deepcopy(DATA)
    u = next(u for u in data["units"] if u["name"] == name)
    u.update(more)
    u["place"][0].update(place or {})
    return data


def plan(data=DATA, edits=()):
    return machine.plan({"data": data, "codes": {}}, {n: p["value"] for n, p in data["params"].items()}, edits)


def test_a_spring_reaches_from_end_to_end():
    ready = read(DATA)
    for angle in (0, 77, 180, 290):
        at = motion.spots(DATA, {**ready["params"], "a": angle})
        assert motion.put(at["coil"], [0, 0, 1]) == pytest.approx(motion.put(at["cap"], [0, 0, 0]))
        assert motion.put(at["strut"], [0, 0, 0]) == pytest.approx(motion.put(at["foot"], [0, 0, 10]))
        assert motion.put(at["strut"], [0, 0, 1]) == pytest.approx(motion.put(at["head"], [0, 0, -10]))
    low, high = motion.lengths(DATA, ready["params"], ready["motion"])["strut"]
    assert (low, high) == (pytest.approx(math.sqrt(3664 - 960) - 20), pytest.approx(48))


def test_ends_go_with_the_parts_they_touch():
    made = plan()
    groups = [g[0] for g in made["groups"]] + ["固定"]
    assert groups == ["cap", "crank", "foot", "head", "固定"]          # ばねは、関節でつながる物に入れない
    ends = {s["name"]: [groups[i] for i in s["ends"]] for s in made["springs"]}
    assert ends == {"coil": ["固定", "cap"], "strut": ["foot", "head"]}
    moved = plan(edits=[{"op": "move", "of": ["base", "cap", "coil"], "by": [50, 0, 0]}])
    assert next(s for s in moved["springs"] if s["name"] == "coil")["at"] == pytest.approx([50, 0, 16])


@pytest.mark.parametrize("data, text", [
    (changed("coil", {"length": f"20 + 4*{S}"}), "縮められません"),                           # 16 まで縮む（密着長 16 の 1.05 倍が要る）
    (changed("coil", spring={"wire_d": 2, "outer_d": 16, "coils": 5, "free": 33}), "自由長"),
    (changed("coil", spring={"wire_d": 2, "outer_d": 16, "coils": "a/10", "free": 36}), "動かす寸法"),
    (changed("coil", spring={"wire_d": 2, "outer_d": 16}), "spring は"),
    (changed("coil", spring={"wire_d": 5, "outer_d": 16, "coils": 2, "free": 36}), "4 倍以上"),
    (changed("cap", {"length": 5}), "ばね（spring のある部品）"),
])
def test_bad_springs_are_refused(data, text):
    with pytest.raises(PlanError, match=text):
        read(data)
    bare = copy.deepcopy(DATA)
    del bare["units"][5]["place"][0]["length"]
    with pytest.raises(PlanError, match="length（両端の間の長さ）が要ります"):
        read(bare)


def test_rocky_makes_the_springs_and_measures_the_ends(sandbox):
    team = Team([as_json(DATA)], CODES)                       # ばねの担当者はいない。頼めば KeyError になる
    r = run(sandbox, team)
    assert r.status == "done", r.message
    assert all(len(team.asked(n)) == 1 for n in CODES) and not team.asked("coil") and not team.asked("strut")
    ends = [c for c in r.checks if "の端が、支える部品に触れている" in c["name"]]
    assert len(ends) == 4 and all(c["ok"] for c in ends)
    parts = {p["name"]: p for p in r.built["parts"]}
    assert parts["coil"]["size"] == pytest.approx([16, 16, 32], abs=0.02)
    told = next(c for c in r.checks if c["part"] == "coil" and "密着長" in c["name"])
    assert "16〜36 mm" in told["want"] and told["got"].startswith("26〜34 mm。ばね定数 11.44 N/mm、力 22.89〜114.4 N")      # k = G d⁴/(8 D³ n)


@pytest.mark.parametrize("where, text", [({"at": [0, 0, f"31 + 4*{S}"]}, "ばねの上の端"), ({"at": [0, 0, 32]}, "ばねの上の端")])
def test_an_end_that_floats_is_told(sandbox, where, text):
    """端が 1 mm 離れている。今の姿勢では触れていても、端と一緒に動かない。"""
    r = run(sandbox, Team([as_json(changed("cap", where)), as_json({"stop": "直せません"})], CODES))
    assert r.status != "done" and any(c["part"] == "coil" and text in c["name"] and not c["ok"] for c in r.checks)


def test_a_stretched_spring_is_measured_on_the_way(sandbox):
    """縮んだ所でだけ重なる壁。伸び縮みした形で測る。"""
    data = changed("base", box=[[-15, 15], [-15, 15], [-5, 31]])
    ready = read(data)
    poses = motion.poses(data, ready["params"], ready["motion"])
    wall = "def make(p):\n    return Pos(0, 0, -2.5) * Box(30, 30, 5) + Pos(0, 0, 32.5) * Box(4, 20, 1)\n"     # 一番長い所（33〜34）で、ばねの上の座に当たる
    made = build_code(sandbox, compose(data, {**CODES, "base": wall}, ready), clashes=True, poses=[p for _, p in poses], timeout=300)
    assert not [c for c in made["clashes"] if "coil" in c[:2]]
    hit = {poses[n][0] for n, a, b, *_ in made["sweep"] if {a, b} == {"base", "coil"}}
    assert "クランクの角度 80°" in hit and "クランクの角度 200°" not in hit


def test_stretching_after_the_triangles_are_made():
    """三角形に分けた後の形を、そのまま伸び縮みさせると、プロセスごと落ちる。"""
    import build123d as b

    from rocky import shapes
    from rocky.code_worker import sweep
    spring, stop = shapes.CompressionSpring(2.4, 20.4, 37, 6), b.Pos(0, 0, 32) * b.Box(30, 30, 2)
    spring.mesh(0.03, 0.4)
    hits, done = sweep([spring, stop], [{"0": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, k, 0]} for k in (0.83, 0.9)], 60)
    assert done == 2 and {h[0] for h in hits} == {1}        # 30.7 mm なら、31 mm の止めに当たらない


@pytest.mark.parametrize("size", [(2.4, 20.4, 37, 6), (1, 8, 60, 30), (2, 8, 10.5, 2)])
def test_triangles_of_a_spring_are_closed_and_few(size):
    import numpy as np

    from rocky import shapes
    spring = shapes.CompressionSpring(*size)
    points, _, index = shapes.tessellate(spring, *shapes.fineness(spring, size[1:3]))
    assert len(index) == (size[3] + 2) * 800 + 40
    at = {}
    index = np.array([at.setdefault(tuple(p), len(at)) for p in points.round(5).tolist()])[index]
    sides = [(t[k], t[(k + 1) % 3]) for t in index.tolist() for k in range(3)]
    assert len(set(sides)) == len(sides)
    assert set(sides) == {(b, a) for a, b in sides}         # どの辺も、向きの合う 2 枚が分け合う
    corner = np.array(list(at))[index]
    volume = np.einsum("ij,ij->i", corner[:, 0], np.cross(corner[:, 1], corner[:, 2])).sum() / 6
    assert volume == pytest.approx(shapes.bulk(spring)[0], rel=0.04)


def test_later_changes_keep_or_change_the_spring():
    data, redo = merge(DATA, {"units": {"coil": {"spring": {"wire_d": 1.5, "outer_d": 16, "coils": 5, "free": 36}}}})[:2]
    assert read(data)["units"][5]["spring"]["wire_d"] == 1.5 and "coil" not in redo
    with pytest.raises(PlanError):
        merge(DATA, {"rewrite": {"coil": "太くする"}})
    stiff = {**copy.deepcopy(DATA), "contacts": [["coil", "cap", "固まった形で表すため"], ["crank", "head", "ピン"]]}
    stiff["units"][5] = made("coil", "固まったばね", "径 16 の筒で表したばね。高さ 26 にする。", [[-8, 8], [-8, 8], [0, 26]])
    data, redo = merge(stiff, {"units": {"coil": DATA["units"][5]}})[:2]
    assert data["contacts"] == [["crank", "head", "ピン"]] and not redo and read(data)["units"][5]["spring"]


def test_core_gets_two_halves(server, core):  # noqa: F811
    """Core は形を伸ばせないので、半分ずつを両端の部品と一緒に動かす。"""
    s = server()
    s.jobs.connect = Team([as_json({"assembly": "ばねのある機械"}), as_json(DATA)], CODES)
    job = ask(s, "クランクでばねを押す機械")
    assert job["status"] == "done", job["message"]
    assert job["motion"]["springs"] == ["coil", "strut"] and "length" in job["motion"]["parts"]["coil"]
    assert call(s, "POST", "/api/designs/sp/versions", {"base": 0, "ai": job["id"]})[0] == 200
    status, reply = call(s, "POST", "/api/designs/sp/v1/place", {"position": [0, 0, 0], "move": True})
    assert status == 200 and reply["machine"], reply
    doc = ET.fromstring(core.posts[-1][2])
    looks = [{p.get("name") for p in f.iterfind("part")} for f in doc.iterfind("asset/prefab")]
    assert {"cap", "coil_high"} in looks and {"foot", "strut_low"} in looks and {"head", "strut_high"} in looks
    still = [b.get("name").split("_v1_1_")[1] for b in doc.iterfind("worldbody/body") if b.get("fixed")]
    assert sorted(still) == ["base", "coil_low"]
    turned = call(s, "POST", "/api/solid", {"base": {"design": "sp", "version": 1}, "params": {"a": 90}, "edits": []})[1]       # 「この姿勢にする」
    assert next(p for p in turned["parts"] if p["name"] == "coil")["size"][2] == pytest.approx(34, abs=0.02)