"""部品の多い機械を、AI に分けて設計させる往復。AI は模擬で、外へは何も送らない。"""

import copy
import json
import math
import re
import threading

import pytest
from test_asset import ask, server  # noqa: F401
from test_chat import finish, settings  # noqa: F401
from test_design import as_code, as_json
from test_rocky import call, core  # noqa: F401

from rocky import assembly, prompt
from rocky.assembly import Budget, compose, design_assembly, matrix, merge, read
from rocky.code_build import build_code
from rocky.design import Design
from rocky.plan import PlanError

PI = math.pi
REQUEST = "径 20 mm の軸が入った、2 気筒の小さなエンジン"
DATA = {
    "title": "小さなエンジン", "origin": "台の底の中心",
    "params": {"shaft_d": {"value": 20, "source": "user", "title": "軸の径"}, "gap": {"value": 0.5, "source": "assumed", "title": "すき間"},
               "w": {"value": 60, "source": "assumed", "title": "台の幅"}, "h": {"value": 40, "source": "assumed"},
               "pitch": {"value": 30, "source": "assumed"}},
    "units": [
        {"name": "block", "title": "台", "material": "iron", "spec": "原点は底の中心。幅 w の角の台に、X に沿う軸の穴を高さ h/2 に開ける。",
         "box": [["-w/2", "w/2"], ["-w/2", "w/2"], [0, "h"]], "place": [{"name": "block", "at": [0, 0, 0]}]},
        {"name": "shaft", "title": "軸", "material": "steel", "spec": "原点は中心。Z に沿う径 shaft_d、長さ w + 20 の丸い棒にする。",
         "box": [["-shaft_d/2", "shaft_d/2"], ["-shaft_d/2", "shaft_d/2"], ["-w/2 - 10", "w/2 + 10"]],
         "place": [{"name": "shaft", "at": [0, 0, "h/2"], "rot": [0, 90, 0]}]},
        {"name": "piston", "title": "ピストン", "material": "aluminium", "spec": "原点は底の中心。径 16、高さ 10 の円柱で、上の角を丸める。",
         "box": [[-8, 8], [-8, 8], [0, 10]],
         "place": [{"name": f"piston_{i}", "at": [f"{s}pitch/2", 0, "h"]} for i, s in ((1, "-"), (2, ""))]}],
    "contacts": []}
CODES = {
    "block": """def make(p):
    low = (Align.CENTER, Align.CENTER, Align.MIN)
    return Box(p["w"], p["w"], p["h"], align=low) - Pos(0, 0, p["h"] / 2) * Rot(0, 90, 0) * Cylinder(p["shaft_d"] / 2 + p["gap"], p["w"] * 2)
""",
    "shaft": "def make(p):\n    return Cylinder(p[\"shaft_d\"] / 2, p[\"w\"] + 20)\n",
    "piston": "def make(p):\n    return Cylinder(8, 10, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"}


class Team:
    """指示文で、主任役と担当者を見分けて答える。担当者は並んで来るので、部品の名前で選ぶ。"""

    def __init__(self, chief, codes=CODES):
        self.chief, self.codes, self.seen, self.lock = list(chief), {k: [v] if isinstance(v, str) else list(v) for k, v in codes.items()}, [], threading.Lock()

    def __call__(self, config, cancelled):
        return self.answer

    def answer(self, messages, timeout):
        with self.lock:
            self.seen.append(messages)
            unit = re.search(r"あなたが作る部品: (\w+)", messages[1]["content"])
            if unit:
                left = self.codes[unit[1]]
                return {"text": as_code(left.pop(0) if len(left) > 1 else left[0]), "tokens": 10}
            return {"text": self.chief.pop(0), "tokens": 10}

    def asked(self, name):
        return [m for m in self.seen if f"あなたが作る部品: {name}" in m[1]["content"]]


def run(sandbox, team, base=None, budget=None, request=REQUEST, shown=None):
    return design_assembly(team.answer, sandbox, request, Design(), budget, base=base, on_built=(shown if shown is not None else []).append)


def changed(**more):
    return {**copy.deepcopy(DATA), **more}


def unit(which, **more):
    data = copy.deepcopy(DATA)
    next(u for u in data["units"] if u["name"] == which).update(more)
    return data


def test_units_are_made_and_put_together(sandbox):
    team, shown = Team([as_json(DATA)]), []
    r = run(sandbox, team, shown=shown)
    assert r.status == "done", r.message
    assert r.calls == 4 and [p["name"] for p in r.built["parts"]] == ["block", "shaft", "piston_1", "piston_2"]
    parts = {p["name"]: p for p in r.built["parts"]}
    assert parts["block"]["volume"] == pytest.approx(60 * 60 * 40 - PI * 10.5**2 * 60)
    assert parts["shaft"]["min"] == pytest.approx([-40, -10, 10]) and parts["piston_2"]["min"] == pytest.approx([7, -8, 40])
    assert [p["material"] for p in r.built["parts"]] == ["iron", "steel", "aluminium", "aluminium"]
    assert r.plan["sources"]["shaft_d"] == "user" and r.plan["labels"]["shaft_d"] == "軸の径" and r.savable
    assert len(shown) >= 4 and all("matrix" in p for p in shown[0]["parts"])        # できた物から見せる
    assert build_code(sandbox, r.code, {"w": 80})["parts"][1]["size"][0] == pytest.approx(100)     # 寸法だけでも動かせる


def test_placing_on_the_screen_matches_the_code(sandbox):
    """途中の表示（行列）と、組み立てた形の位置が同じ。"""
    at, rot = [5, -7, 11], [20, 35, 50]
    data = unit("piston", place=[{"name": "piston_1", "at": at, "rot": rot}])
    ready = read(data)
    made = build_code(sandbox, compose(data, {"piston": CODES["piston"]}, ready))["parts"][0]["center"]
    m = matrix(at, rot)
    x, y, z = (sum(a * b for a, b in zip(m[i * 4:i * 4 + 4], (0, 0.005, 0, 1))) for i in range(3))   # 部品の重心 (0, 0, 5) mm
    assert [x * 1000, -z * 1000, y * 1000] == pytest.approx(made, abs=1e-6)


def test_standard_parts_fit_the_boxes_told_to_the_chief(sandbox):
    """指示文の表の式を全部作る。表の枠をそのまま書けば、枠の照合に通る。"""
    table, length = prompt.standards(), 20
    code = "def build(p):\n    return {'parts': {" + ", ".join(f"'s{i}': {formula.replace(' L,', f' {length},')}" for i, (_, formula, _) in enumerate(table)) + "}}"
    for (name, formula, box), part in zip(table, build_code(sandbox, code, timeout=300)["parts"], strict=True):
        box = [[-length if v == "-L" else v for v in pair] for pair in box]
        rows = assembly.judge_unit({"name": name, "many": "軸受" in name, "box": box}, part)
        assert all(r["ok"] for r in rows), rows
        assert f"`{formula}`" in prompt.assembly_prompt()


def test_a_unit_out_of_its_box_is_sent_back(sandbox):
    team = Team([as_json(DATA)], {**CODES, "shaft": [CODES["shaft"].replace("+ 20", "+ 40"), "def make(p):\n    return 1 / 0\n", CODES["shaft"]]})
    r = run(sandbox, team)
    assert r.status == "done", r.message
    tries = team.asked("shaft")
    assert len(tries) == 3 and "z 方向の枠" in tries[1][-1]["content"] and "ZeroDivisionError" in tries[2][-1]["content"]


def test_a_clash_is_fixed_by_the_chief(sandbox):
    """軸の穴が無い台 → 重なりを測って、主任役が台だけを作り直させる。"""
    solid = "def make(p):\n    return Box(p[\"w\"], p[\"w\"], p[\"h\"], align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
    team = Team([as_json(DATA), as_json({"rewrite": {"block": "高さ h/2 に、X に沿う軸の穴を開ける"}})], {**CODES, "block": [solid, CODES["block"]]})
    r = run(sandbox, team)
    assert r.status == "done", r.message
    assert "block と shaft が重なっていない" in team.seen[4][1]["content"] and len(team.asked("shaft")) == 1
    last = team.asked("block")[1][1]["content"]
    assert "軸の穴を開ける" in last and solid.strip() in last


def test_what_stays_wrong_is_told_and_the_best_is_kept(sandbox):
    """直しても悪くなるなら、前の物に戻す。残った重なりは隠さない。保存はできる。"""
    data = unit("piston", place=[{"name": "piston_1", "at": [0, 0, "h - 5"]}])
    worse = as_json({"units": {"piston": {"place": [{"name": "piston_1", "at": [0, 0, "h - 10"]}, {"name": "piston_2", "at": [0, 0, "h - 9"]}]}}})
    r = run(sandbox, Team([as_json(data), worse]), budget=Budget(rounds=1))
    assert r.status == "unfinished" and "1 か所" in r.message and r.savable
    assert len(r.built["parts"]) == 3 and [c["ok"] for c in r.checks if "重なって" in c["name"]] == [False]
    allowed = {**data, "contacts": [["piston", "block", "圧入"]]}
    r = run(sandbox, Team([as_json(allowed)]))
    assert r.status == "done" and "重なりを許した所: 1 組" in r.message


def test_changing_it_later_only_touches_what_changed(sandbox):
    base = {"data": DATA, "codes": CODES}
    team = Team([as_json({"params": {"shaft_d": {"value": 24, "source": "user"}}})])
    r = run(sandbox, team, base, request="軸の径を 24 mm に")
    assert r.status == "done", r.message
    assert r.calls == 1 and r.built["parts"][1]["size"][1] == pytest.approx(24)             # コードは寸法の式なので、AI に書かせない
    assert {c["part"] for c in r.changes} == {"block", "shaft"} and r.plan["sources"]["shaft_d"] == "user" and r.plan["sources"]["w"] == "kept"

    cap = {"title": "ふた", "material": "abs", "spec": "原点は底の中心。幅 w、厚さ 3 の四角い板にする。下の面が台の横に付く。",
           "box": [["-w/2", "w/2"], ["-w/2", "w/2"], [0, 3]], "place": [{"name": "cap", "at": [0, 0, -3]}]}
    team = Team([as_json({"units": {"cap": cap}, "remove": ["piston_2"]})],
                {"cap": "def make(p):\n    return Box(p[\"w\"], p[\"w\"], 3, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"})
    r = run(sandbox, team, base, request="下にふたを足して、ピストンを 1 つに")
    assert r.status == "done" and [p["name"] for p in r.built["parts"]] == ["block", "shaft", "piston_1", "cap"] and r.calls == 2


@pytest.mark.parametrize("data,text", [
    ([], "オブジェクト"), (changed(units=[]), "units"), (changed(title=""), "title"), (unit("shaft", material="gold"), "material"), (unit("shaft", spec="棒"), "spec"),
    (unit("shaft", box=[[0, 1], [0, 1]]), "box"), (unit("shaft", box=[[1, 0], [0, 1], [0, 1]]), "最小が最大以上"), (unit("shaft", box=[["nope", 1], [0, 1], [0, 1]]), "nope"),
    (unit("shaft", place=[]), "place"), (unit("shaft", place=[{"name": "block", "at": [0, 0, 0]}]), "2 回"), (unit("shaft", name="a b"), "name"),
    (unit("shaft", place=[{"name": "s", "at": [0, 0, "__import__('os')"]}]), "置き場所"), (changed(contacts=["x"]), "contacts"),
    (unit("shaft", place=[{"name": f"s{i}", "at": [0, 0, 0]} for i in range(121)]), "120 個"),
])
def test_bad_drawings_are_refused(data, text):
    with pytest.raises(PlanError, match=re.escape(text)):
        read(data, REQUEST)


@pytest.mark.parametrize("change", [5, {"x": 1}, {"remove": ["none"]}, {"rewrite": {"none": "x"}}, {"units": {"block": 5}}, {"params": []}])
def test_bad_changes_are_refused(change):
    with pytest.raises(PlanError):
        merge(DATA, change)


def test_a_bad_drawing_is_sent_back_and_questions_pass(sandbox):
    team = Team([as_json(unit("shaft", box=[["nope", 1], [0, 1], [0, 1]])), as_json(DATA)])
    assert run(sandbox, team).status == "done" and "nope" in team.seen[1][-1]["content"]
    r = run(sandbox, Team([as_json({"stop": "作れない"})]))
    assert (r.status, r.message, r.built) == ("stopped", "作れない", None)


def test_when_the_budget_ends_what_was_made_is_kept(sandbox):
    r = run(sandbox, Team([as_json(DATA)]), budget=Budget(calls=3, together=1))
    assert r.status == "unfinished" and "3 回" in r.message and len(r.built["parts"]) == 2 and r.savable


def test_ask_save_edit_by_hand_and_ask_again(server):  # noqa: F811
    """画面からの一連の流れ。保存すると組立図も残り、起動し直した後も、部品ごとに直せる。"""
    s = server()
    s.jobs.connect = team = Team([as_json({"assembly": "部品が多い"}), as_json(DATA)])
    job = ask(s, REQUEST)
    assert job["assembly"] and job["savable"] and len(job["parts"]) == 4 and "4 個" in job["message"]
    hole = [{"op": "cylinder", "name": "tool", "at": [20, 20, -5], "r": 3, "h": 60, "axis": "z"}, {"op": "subtract", "of": ["block"], "by": ["tool"], "keep": False}]
    doc = {"base": {"job": job["id"]}, "edits": hole, "params": {"w": 70}}
    made = call(s, "POST", "/api/solid", doc)[1]
    assert made["failed"] is None and made["parts"][0]["size"][0] == pytest.approx(70)
    assert call(s, "POST", "/api/solid/clashes", doc)[1] == {"clashes": []}
    assert call(s, "POST", "/api/designs/engine/versions", {"base": 0, "solid": doc})[0] == 200

    two = server()
    two.jobs.connect = team = Team([as_json({"params": {"h": {"value": 50, "source": "user"}}})])
    job = ask(two, "高さを 50 に", solid={"base": {"design": "engine", "version": 1}})
    assert json.loads(re.search(r"今の組立図\n(.*)", team.seen[0][1]["content"])[1])["params"]["w"]["value"] == 70     # 手で変えた寸法が元になる
    block = job["parts"][0]
    assert block["size"] == pytest.approx([70, 70, 50]) and block["volume"] == pytest.approx(70 * 70 * 50 - PI * 10.5**2 * 70 - PI * 9 * 50)   # 手の穴も残る
    assert len(job["edits"]) == 2
    assert call(two, "POST", "/api/designs/engine/versions", {"base": 1, "ai": job["id"]})[0] == 200
    assert call(two, "POST", "/api/designs/engine/v2/place", {})[0] == 200
    build = call(two, "GET", "/api/designs/engine/v2")[1]
    assert build["edits"] == hole and build["titles"]["piston_2"] == job["titles"]["piston_2"] == "ピストン"
    assert assembly.MAX_PLACES <= 128


def test_overlaps_made_by_hand_are_told(server):  # noqa: F811
    """AI の直しだけなら重ならなくても、手で足した物や動かした物が重なっていれば「重なりなし」とは言わない。"""
    s = server()
    s.jobs.connect = Team([as_json({"assembly": "部品が多い"}), as_json(DATA)])
    job = ask(s, REQUEST)
    hand = [{"op": "box", "name": "extra", "at": [20, 20, 30], "size": [20, 20, 5]}, {"op": "move", "of": ["piston_1"], "by": [0, 0, -2]}]
    s.jobs.connect = Team([as_json({"params": {"h": {"value": 42, "source": "user"}}})])
    status, job = call(s, "POST", "/api/ai", {"text": "高さを 42 に", "solid": {"base": {"job": job["id"]}, "edits": hand, "params": {}}})
    assert status == 200, job
    job = finish(s.jobs.get(job["id"]))
    told = [c["name"] for c in job["checks"] if not c["ok"]]
    assert len(told) == 2 and any("extra" in n and "block" in n for n in told) and any("piston_1" in n and "block" in n for n in told), told
    assert job["savable"] and len(job["edits"]) == 2 and "2 か所" in job["message"]
    assert not any(c["ok"] and c["name"].startswith("部品どうしが") for c in job["checks"])
