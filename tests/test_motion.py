"""動く機械（組立図の motion）。AI は模擬で、外へは何も送らない。"""

import copy
import json
import math

import pytest
from test_asset import ask, server  # noqa: F401
from test_assembly import Team, run
from test_chat import finish, settings  # noqa: F401
from test_design import as_json
from test_rocky import call, core  # noqa: F401

from rocky import motion
from rocky.assembly import merge, read
from rocky.code_build import build_code
from rocky.plan import PlanError

R, L = 10, 40
SIN, COS = "sin(radians(a))", "cos(radians(a))"
DATA = {
    "title": "クランクとピストン", "origin": "クランク軸の中心",
    "params": {"a": {"value": 30, "source": "assumed", "title": "クランクの角度"}, "r": {"value": R, "source": "assumed"}, "l": {"value": L, "source": "assumed"}},
    "units": [
        {"name": "base", "title": "台", "material": "steel", "spec": "原点はクランク軸の中心。X -30〜-20、高さ 85 の板にする。", "box": [[-30, -20], [-15, 15], [-15, 70]], "place": [{"name": "base", "at": [0, 0, 0]}]},
        {"name": "crank", "title": "クランク", "material": "steel", "spec": "X の向きの円板。半径 14、X -6〜0。角度 0 でピンは +Z。", "box": [[-6, 0], [-14, 14], [-14, 14]],
         "place": [{"name": "crank", "at": [0, 0, 0], "rot": ["a", 0, 0]}]},
        {"name": "rod", "title": "ロッド", "material": "steel", "spec": "大端の中心が原点で、+Z へ伸びる。X 1〜5。", "box": [[1, 5], [-3, 3], [-3, "l + 3"]],
         "place": [{"name": "rod", "at": [0, f"-r*{SIN}", f"r*{COS}"], "rot": [f"-degrees(asin(r*{SIN}/l))", 0, 0]}]},
        {"name": "piston", "title": "ピストン", "material": "aluminium", "spec": "小端の中心が原点の角柱。X 6〜16、幅 16、高さ 10 にする。", "box": [[6, 16], [-8, 8], [-5, 5]],
         "place": [{"name": "piston", "at": [0, 0, f"r*{COS} + sqrt(l**2 - (r*{SIN})**2)"]}]}],
    "contacts": [], "motion": {"drivers": [{"param": "a", "title": "クランクの角度", "min": 0, "max": 360, "loop": True}]}}
CODES = {
    "base": "def make(p):\n    return Pos(-25, 0, 27.5) * Box(10, 30, 85)\n",
    "crank": "def make(p):\n    return Pos(-3, 0, 0) * Rot(0, 90, 0) * Cylinder(14, 6)\n",
    "rod": "def make(p):\n    return Pos(3, 0, p[\"l\"] / 2) * Box(4, 6, p[\"l\"] + 6)\n",
    "piston": "def make(p):\n    return Pos(11, 0, 0) * Box(10, 16, 10)\n"}


def changed(**more):
    return {**copy.deepcopy(DATA), **more}


def placed(which, **more):
    data = copy.deepcopy(DATA)
    next(u for u in data["units"] if u["name"] == which)["place"][0].update(more)
    return data


def test_the_range_and_the_number_of_parts_count_as_used():
    """依頼にある行程や部品の数を、「使っていない数」と知らせない。"""
    assert read(DATA, "部品は4つ。クランクを0〜360度回す。棒は40 mm、幅は77 mm")["missing"] == [77]
    data = changed()
    data["units"][0]["spec"] += "軸は 2 本とも台と一体にする。"
    assert read(data, "台の2つの軸")["missing"] == [] and read(DATA, "台の2つの軸")["missing"] == [2]


def test_everything_follows_the_crank_and_the_joints_are_found():
    ready = read(DATA)
    for angle in (0, 77, 180, 290):
        at = motion.spots(DATA, {**ready["params"], "a": angle})
        pin = [0, -R * math.sin(math.radians(angle)), R * math.cos(math.radians(angle))]
        assert motion.put(at["crank"], [0, 0, R]) == pytest.approx(pin)
        assert motion.put(at["rod"], [0, 0, 0]) == pytest.approx(pin)                                # ロッドの大端は、いつもピンの所
        assert motion.put(at["rod"], [0, 0, L]) == pytest.approx(motion.put(at["piston"], [0, 0, 0]))    # 小端は、いつもピストンの所
    links = motion.joints(DATA, ready["params"], ready["motion"])
    names = [g[0] for g in links["groups"]]
    found = {(j["type"], "" if j["a"] < 0 else names[j["a"]], names[j["b"]]): j for j in links["joints"]}
    assert set(found) == {("hinge", "", "crank"), ("slide", "", "piston"), ("hinge", "crank", "rod"), ("hinge", "rod", "piston")} and not links["loose"]
    turn, pin = found["hinge", "", "crank"], found["hinge", "crank", "rod"]
    assert [abs(v) for v in turn["axis"]] == pytest.approx([1, 0, 0]) and turn["at"][1:] == pytest.approx([0, 0], abs=1e-6)
    assert pin["at"][1:] == pytest.approx([-R * math.sin(math.radians(30)), R * math.cos(math.radians(30))], abs=1e-6)     # 今の姿勢（30°）でのピンの所
    assert [abs(v) for v in found["slide", "", "piston"]["axis"]] == pytest.approx([0, 0, 1], abs=1e-9)


def test_a_rod_that_floats_is_told():
    wrong = placed("rod", rot=[f"-degrees(asin(r*{SIN}/l))*0.8", 0, 0], at=[0, f"-r*{SIN}*1.1", f"r*{COS}"])
    ready = read(wrong)
    assert motion.joints(wrong, ready["params"], ready["motion"])["loose"] == ["rod"]
    wrong["motion"]["free"] = ["rod"]
    ready = read(wrong)
    assert motion.joints(wrong, ready["params"], ready["motion"])["loose"] == []


@pytest.mark.parametrize("data, text", [
    (changed(motion={"drivers": []}), "motion は"),
    (changed(motion={"drivers": [{"param": "zz", "min": 0, "max": 1}]}), "params にある"),
    (changed(motion={"drivers": [{"param": "a", "min": 40, "max": 90}]}), "中にしてください"),
    (changed(motion={"drivers": [{"param": "a", "min": 90, "max": 0}]}), "小さく"),
    (changed(motion={"drivers": [{"param": "a", "min": 0, "max": 300, "loop": True}]}), "位置が違います"),
    (changed(motion={"drivers": [{"param": "r", "min": 1, "max": 90}]}), "計算できません"),                 # r > l では、ロッドが届かない
    (changed(motion={"drivers": [{"param": "l", "min": 20, "max": 60}]}), "形は変わらず"),                  # 枠に使う寸法は、動かせない
])
def test_bad_motions_are_refused(data, text):
    with pytest.raises(PlanError, match=text):
        read(data)


def test_a_moving_machine_is_made_and_the_way_is_checked(sandbox):
    r = run(sandbox, Team([as_json(DATA)], CODES))
    assert r.status == "done", r.message
    assert any(c["name"] == "動かしても部品どうしが重ならない" and c["ok"] for c in r.checks)
    wall = changed()
    wall["units"][0] |= {"box": [[6, 16], [-15, 15], [52, 60]]}
    hit = run(sandbox, Team([as_json(wall), as_json({"stop": "直せません"})], {**CODES, "base": "def make(p):\n    return Pos(11, 0, 56) * Box(10, 30, 8)\n"}))
    assert hit.status != "done"                                                                      # 今の姿勢では離れているが、上死点でぶつかる
    bad = [c for c in hit.checks if not c["ok"]]
    assert bad and all(c["name"].startswith("動かしても base と piston") for c in bad) or hit.status == "stopped"


def test_overlaps_on_the_way_are_measured(sandbox):
    """上死点とその両隣だけで重なる。体積は手で計算した値（壁の下の面は Z = 50）。"""
    data = changed(params={**DATA["params"], "a": {"value": 90, "source": "assumed"}})
    code = "def build(p):\n    return {\"parts\": {\"wall\": Pos(0, 0, 52) * Box(10, 10, 4), \"piston\": Pos(0, 0, 38.7298334620742) * Box(10, 10, 10)}}\n"
    ready = read(data)
    poses = motion.poses(data, ready["params"], ready["motion"])
    made = build_code(sandbox, code, clashes=True, poses=[p for _, p in poses])
    assert made["clashes"] == [] and made["swept"] == len(poses) == 9
    top = R * math.cos(math.radians(40)) + math.sqrt(L**2 - (R * math.sin(math.radians(40)))**2) + 5
    found = {poses[n][0]: v for n, a, b, v, *_ in made["sweep"]}
    assert found == {f"クランクの角度 {a}°": pytest.approx(v, rel=1e-6) for a, v in ((0, 400), (40, 100 * (top - 50)), (320, 100 * (top - 50)))}


def test_motion_can_be_added_and_removed_later():
    still = {k: v for k, v in DATA.items() if k != "motion"}
    assert read(still)["motion"] is None
    assert read(merge(still, {"motion": DATA["motion"]})[0])["motion"]["drivers"][0]["name"] == "a"
    assert read(merge(DATA, {"motion": None})[0])["motion"] is None


def test_hand_edits_move_together():
    """手で動かした物は、動かした先で同じように動く。足した物は動かない。"""
    edits = [{"op": "move", "of": ["piston"], "by": [100, 0, 0]}, {"op": "copy", "of": ["crank"], "names": ["crank_2"], "by": [0, 50, 0]},
             {"op": "box", "name": "b", "at": [0, 0, 0], "size": [1, 1, 1]}, {"op": "import", "names": ["c"], "files": ["0" * 64], "ways": [None]}, {"op": "delete", "of": ["rod"]}]
    out = motion.public({"data": DATA}, {"a": 30}, edits)
    assert set(out["parts"]) == {"piston", "crank", "crank_2"} and out["drivers"][0]["value"] == 30
    assert out["parts"]["crank_2"]["before"] == [1, 0, 0, 0, 0, 1, 0, 50, 0, 0, 1, 0]
    assert motion.public({"data": {**DATA, "motion": None}}, {}, []) is None


def test_ask_save_and_open(server):  # noqa: F811
    team = Team([as_json({"assembly": "動く機械"}), as_json(DATA)], CODES)
    s = server()
    s.jobs.connect = team
    job = ask(s, "クランクを回すとピストンが動く機械")
    assert job["status"] == "done", job["message"]
    assert set(job["motion"]["parts"]) == {"crank", "rod", "piston"}
    assert call(s, "POST", "/api/designs/engine/versions", {"base": 0, "ai": job["id"]})[0] == 200
    opened = call(s, "GET", "/api/designs/engine/v1")[1]
    assert json.dumps(opened["motion"], sort_keys=True) == json.dumps(job["motion"], sort_keys=True)
    base = {"design": "engine", "version": 1}
    turned = call(s, "POST", "/api/solid", {"base": base, "params": {"a": 180}, "edits": []})[1]      # 「この姿勢にする」
    assert turned["motion"]["drivers"][0]["value"] == 180
    piston = next(p for p in turned["parts"] if p["name"] == "piston")
    assert piston["center"][2] == pytest.approx(L - R)
