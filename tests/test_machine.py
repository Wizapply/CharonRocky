"""動く機械を、Core の関節とモーターに直す所（machine.py、core_link.py）。Core は模擬で、本物では test_core_batch.py。"""

import copy
import math
import xml.etree.ElementTree as ET

import numpy as np
import pytest
from test_asset import ask, server  # noqa: F401
from test_assembly import Team
from test_chat import settings  # noqa: F401
from test_core_batch import MACHINES, assembly, cube, parts_of, turn, unit
from test_design import as_json
from test_motion import CODES, DATA
from test_rocky import call, core  # noqa: F401

from rocky import machine
from rocky.core_link import CoreLink
from rocky.hull import weigh


def values(data):
    return {n: p["value"] for n, p in data["data"]["params"].items()}


def planned(data, edits=()):
    return machine.plan(data, values(data), edits)


def test_only_what_the_joints_leave_free_is_driven():
    crank = planned(MACHINES["crank"])
    assert [(j["type"], j["a"]) for j in crank["joints"]] == [("hinge", -1), ("slide", -1), ("hinge", 0), ("hinge", 1)]
    assert crank["drivers"][0]["joint"] == 0 and crank["drivers"][0]["by"] == pytest.approx(math.radians(1))
    assert crank["gears"] == crank["follows"] == []          # ピストンとロッドは、つながりだけで決まる
    assert crank["groups"][0] == ["crank", "pin"]            # 一緒に回る物は 1 つの組


def test_gears_belts_and_cams():
    made = planned(MACHINES["gears"])
    names = [g[0] for g in made["groups"]]

    def moved(i):
        return names[made["joints"][i]["b"]]
    assert {moved(g["b"]): g["ratio"] for g in made["gears"]} == {"two": pytest.approx(-0.5), "belt": pytest.approx(0.5)}     # 負は逆回り
    follows = {moved(f["joint"]): f["by"][0][1] for f in made["follows"]}
    assert set(follows) == {"valve", "rocker"} and len(follows["valve"]) == machine.POINTS + 1
    lift = [q for _, q in follows["valve"]]
    assert max(lift) - min(lift) == pytest.approx(10, abs=1e-3)


def test_each_driver_gets_its_own_motor():
    made = planned(MACHINES["arm"])
    assert len({d["joint"] for d in made["drivers"]}) == 2 and not made["follows"]
    nut = planned(MACHINES["screws"])
    assert nut["follows"][0]["by"][0][1] == pytest.approx(1 / 180)


def test_machines_joints_cannot_hold_are_refused():
    alone = assembly([unit("a1", (0, 0, 0), ("a", 0, 0)), unit("ball", ("5*sin(radians(a))", "7*sin(radians(2*a))", "9*cos(radians(a))"))], [turn("a")], a=10)
    with pytest.raises(machine.MachineError, match="ball"):
        planned(alone)
    back_and_forth = assembly([unit("s", ("10*sin(radians(a))", 0, 0))], [turn("a")], a=10)
    with pytest.raises(machine.MachineError, match="直接動く"):      # 行って戻る物だけでは、どこを押せばよいか決まらない
        planned(back_and_forth)
    assert machine.plan({"data": {**DATA, "motion": None}, "codes": {}}, {}) is None


def test_hand_edits_are_followed():
    """動かした物・写した物・裏返した物も、その場所で同じようにつながる。"""
    data = assembly([unit("wheel", (0, 20, 0), ("a", 0, 0))], [turn("a")], a=10)
    made = planned(data, [{"op": "move", "of": ["wheel"], "by": [5, 100, 0]}, {"op": "mirror", "of": ["wheel"], "names": ["other"], "at": [0, 0, 0], "axis": "y"}])
    at = {made["groups"][j["b"]][0]: j["at"][1] for j in made["joints"] if j["a"] < 0}
    assert at == {"wheel": pytest.approx(120), "other": pytest.approx(-120)}
    assert made["gears"][0]["ratio"] == pytest.approx(-1)       # 鏡に映した物は逆に回る


def test_weight_matches_hand_calculation():
    center, inertia = weigh(cube(0.02), 0.05)
    assert center == pytest.approx([0, 0, 0], abs=1e-9)
    assert inertia == pytest.approx(np.eye(3) * 0.05 * 0.04**2 / 6, rel=1e-5, abs=1e-12)


def test_scene_for_core(core):  # noqa: F811
    data = MACHINES["gears"]
    parts, plan = parts_of(data), planned(data)
    reply = CoreLink(f"http://127.0.0.1:{core.server_port}").place("g-1", 1, {"sha": "ab" * 8, "spec": {"part": "ai"}, "parts": parts}, [cube()] * len(parts), (1, 2, 3), False, machine=plan)
    assert reply["machine"] and reply["name"] == "g-1_v1_1"
    doc = ET.fromstring(core.posts[-1][2])
    bodies = {b.get("name"): b for b in doc.iterfind("worldbody/body")}
    assert [n for n, b in bodies.items() if b.get("fixed")] == ["g-1_v1_1_base"] and len(bodies) == 6
    joints = doc.findall("equality/joint")
    assert all(j.get("body1") in bodies and (j.get("body2") == "world" or j.get("body2") in bodies) for j in joints)
    one = next(j for j in joints if j.get("body1") == "g-1_v1_1_one")
    base = [float(v) for v in bodies["g-1_v1_1_base"].get("pos").split()]
    assert [float(v) for v in one.get("anchor").split()] == pytest.approx([base[0], base[1] + 0.06, base[2]], abs=1e-6)     # 図面の (0, 0, 0)。台は 60 mm 下
    assert [abs(float(v)) for v in one.get("axis").split()] == pytest.approx([1, 0, 0]) and one.get("motor") == "speed"
    gears = {j.get("body2"): j for j in joints if j.get("type") == "gear"}
    assert gears["g-1_v1_1_two"].get("epicyclic") is None and gears["g-1_v1_1_belt"].get("epicyclic") == "true"
    used = {p.get("name") for p in doc.iterfind("asset/prefab")}
    assert used == {b.find("prefab").get("name") for b in bodies.values() if b.find("prefab") is not None}
    text = " ".join(s.get("line") for s in doc.iterfind("asset/formula/source"))
    assert "g-1" not in text and doc.find("control/param").get("name") == "g_1_v1_1_speed0"     # 式の中では - が引き算になる


def test_place_and_export_from_the_page(server, core):  # noqa: F811
    s = server()
    s.jobs.connect = Team([as_json({"assembly": "動く機械"}), as_json(DATA)], CODES)
    job = ask(s, "クランクを回すとピストンが動く機械")
    assert call(s, "POST", "/api/designs/m/versions", {"base": 0, "ai": job["id"]})[0] == 200
    status, reply = call(s, "POST", "/api/designs/m/v1/place", {"position": [0, 0, 0], "move": True})
    assert status == 200 and reply["machine"] and len(ET.fromstring(core.posts[-1][2]).findall("equality/joint")) == 4
    status, reply = call(s, "POST", "/api/designs/m/v1/place", {"position": [0, 0, 0], "fixed": True})      # 動かさないとき
    assert status == 200 and "machine" not in reply and ET.fromstring(core.posts[-1][2]).find("equality") is None
    status, reply = call(s, "POST", "/api/designs/m/v1/export", {"move": True})
    assert status == 200 and reply["moves"] and "_move_" in reply["scene"]
    still = call(s, "POST", "/api/designs/m/v1/export", {})[1]
    assert not still["moves"] and "_move_" not in still["scene"]


def test_a_design_without_motion_is_not_moved(server, core):  # noqa: F811
    s = server()
    flat = copy.deepcopy(DATA)
    del flat["motion"]
    s.jobs.connect = Team([as_json({"assembly": "止まった機械"}), as_json(flat)], CODES)
    job = ask(s, "クランクとピストンの並び")
    assert call(s, "POST", "/api/designs/m/versions", {"base": 0, "ai": job["id"]})[0] == 200
    status, reply = call(s, "POST", "/api/designs/m/v1/place", {"position": [0, 0, 0], "move": True})
    assert status == 400 and "動かす寸法" in reply["error"] and core.posts == []
