"""依頼から部品を作る往復。AI は、決めた返事を順に返す模擬で代える（外へは何も送らない）。"""

import copy
import json
import math
from pathlib import Path

import pytest

from rocky import plan as plans
from rocky import prompt
from rocky.code_build import build_code
from rocky.config import ROOT
from rocky.design import Budget, LLMError, design, scrub

REQUEST = "幅80、奥行50、厚さ6 mmのアルミの板。四隅から10 mmの所にφ5の穴を4個。"
PLAN = {
    "title": "取付板", "origin": "板の中心が原点。厚さは Z", "material": "aluminium",
    "params": {"width": {"value": 80, "source": "user"}, "depth": {"value": 50, "source": "user"},
               "thickness": {"value": 6, "source": "user"}, "margin": {"value": 10, "source": "user"},
               "hole_d": {"value": 5, "source": "user"}},
    "parts": ["plate"],
    "checks": [
        {"part": "plate", "kind": "size", "axis": "x", "value": "width"},
        {"part": "plate", "kind": "size", "axis": "y", "value": "depth"},
        {"part": "plate", "kind": "size", "axis": "z", "value": "thickness"},
        {"part": "plate", "kind": "volume", "value": "width*depth*thickness - 4*pi*(hole_d/2)**2*thickness"},
        {"part": "plate", "kind": "hole", "d": "hole_d", "count": 4, "axis": "z", "length": "thickness",
         "at": [[f"{a}(width/2-margin)", f"{b}(depth/2-margin)", None] for a in "+-" for b in "+-"]}]}
CODE = """PARAMS = {"width": 80, "depth": 50, "thickness": 6, "margin": 10, "hole_d": 5}

def build(p):
    plate = Box(p["width"], p["depth"], p["thickness"])
    holes = GridLocations(p["width"] - 2 * p["margin"], p["depth"] - 2 * p["margin"], 2, 2)
    plate -= holes * Cylinder(p["hole_d"] / 2, p["thickness"] * 3)
    return {"parts": {"plate": plate}}
"""


def as_json(value):
    return "```json\n" + json.dumps(value, ensure_ascii=False) + "\n```"


def as_code(text):
    return "考えました。\n```python\n" + text + "\n```\n以上です。"


class Mock:
    """決めた返事を順に返す。尽きたら最後の返事を繰り返す。"""

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def __call__(self, messages, timeout):
        self.seen.append(copy.deepcopy(messages))
        reply = self.replies[min(len(self.seen), len(self.replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return {"text": reply() if callable(reply) else reply, "tokens": 100}


def changed(**over):
    return {**copy.deepcopy(PLAN), **over}


# ---- 計画の検査（形は作らない）------------------------------------------------------------
@pytest.mark.parametrize("formula, value", [
    (3, 3), ("a*2+1", 21), ("-(a-4)/3", -2), ("pi*(a/2)**2", math.pi * 25), ("sqrt(a**2+b**2)", math.hypot(10, 4)), ("cos(radians(60))", 0.5)])
def test_formulas(formula, value):
    assert plans.calculate(formula, {"a": 10, "b": 4}) == pytest.approx(value)


@pytest.mark.parametrize("formula", [
    "a.real", "__import__('os')", "a if a else 1", "[1][0]", "9**9**9", "10**99", "1/0", "nope+1", "'x'*3", "", "1;2", None, True,
    float("inf"), "a" * 600, "(" * 300 + "1" + ")" * 300, "lambda: 1", "sqrt(-1)", "1e400", "sqrt(a, a)"])
def test_formulas_run_nothing_else(formula):
    with pytest.raises(plans.PlanError):
        plans.calculate(formula, {"a": 10})


@pytest.mark.parametrize("text, numbers", [
    ("幅８０ｍｍ、φ6.5穴を1個", [80, 6.5]), ("1,000 mm", [1000]), ("厚さ1mm", [1]), ("M6を4本、R5", [6, 4, 5]), ("板を1枚", []),
    ("②の面を 4 mm 厚く、①の穴だけ φ9 に", [4, 9])])
def test_numbers_in_a_request(text, numbers):
    assert list(plans.request_numbers(text)) == numbers


def test_plan_is_worked_out():
    plan = plans.read(PLAN, REQUEST)
    assert plan["checks"][3]["value"] == pytest.approx(80 * 50 * 6 - 4 * math.pi * 6.25 * 6)
    assert plan["checks"][4]["at"][0] == [30, 15, None]
    assert set(plan["sources"].values()) == {"user"} and plan["unchecked"] == []


def test_ai_cannot_pass_off_its_own_number_as_the_users():
    params = {**PLAN["params"], "corner": {"value": 3, "source": "user"}}
    plan = plans.read(changed(params=params), REQUEST)
    assert plan["sources"]["corner"] == "assumed" and plan["sources"]["width"] == "user"
    assert plan["unchecked"] == ["corner"]
    assert plans.read(changed(params=params), REQUEST.replace("幅80", "幅8 cm") + "角は3。")["sources"]["width"] == "user"


def test_a_number_the_user_wrote_cannot_be_dropped():
    with pytest.raises(plans.PlanError, match="7"):
        plans.read(PLAN, REQUEST + "角は半径7で丸める。")
    assert plans.read(changed(unused={"7": "型番の一部"}), REQUEST + "型番は7。")["unused"] == {"7": "型番の一部"}


@pytest.mark.parametrize("over, text", [
    ({"checks": PLAN["checks"][1:]}, "x 方向"), ({"checks": "x"}, "checks"), ({"parts": ["a", "a"]}, "parts"), ({"parts": ["../a"]}, "parts"),
    ({"params": {}}, "params"), ({"params": {"width": 80}}, "width"), ({"params": {"__x": {"value": 1, "source": "user"}}}, "英字"),
    ({"params": {"w": {"value": float("nan"), "source": "user"}}}, "w は"), ({"material": "gold"}, "material"), ({"material": []}, "material"),
    ({"tolerance": 5}, "tolerance"), ({"origin": None}, "origin"),
    ({"checks": PLAN["checks"] + [{"part": "plate", "kind": "size", "axis": "x", "value": "width", "tol": 50}]}, "size に使えるのは"),
    ({"checks": PLAN["checks"] + [{"part": "b", "kind": "volume", "value": 1}]}, "part"),
    ({"checks": PLAN["checks"] + [{"part": "plate", "kind": ["hole"]}]}, "kind"),
    ({"checks": PLAN["checks"] + [{"part": "plate", "kind": "hole", "d": 5, "count": 2, "at": [[0, 0, 0]]}]}, "at は"),
    ({"checks": PLAN["checks"] + [{"part": "plate", "kind": "hole", "d": 5, "count": 1.5}]}, "整数")])
def test_bad_plans_say_what_to_fix(over, text):  # T006
    with pytest.raises(plans.PlanError, match=text):
        plans.read(changed(**over), REQUEST)


# ---- 計測と照合 -------------------------------------------------------------------
def cylinders(sandbox, expression):
    built = build_code(sandbox, "def build(p):\n    return {'parts': {'a': " + expression + "}}")
    return [(round(c["d"], 4), c["hole"], round(c["length"], 4), [round(v, 4) + 0.0 for v in c["at"]], [round(v, 4) + 0.0 for v in c["axis"]],
             round(c["turn"], 2)) for c in built["parts"][0]["cylinders"]]


def test_cylinders_are_found_and_told_apart(sandbox):
    x, z = [1, 0, 0], [0, 0, 1]
    assert cylinders(sandbox, "Pos(3, 4, 5) * Cylinder(5, 10)") == [(10, False, 10, [3, 4, 5], z, 1)]
    assert cylinders(sandbox, "Box(20, 20, 10) - Pos(2, 0, 0) * Cylinder(3, 50)") == [(6, True, 10, [2, 0, 0], z, 1)]
    # 鏡に映しても、穴は穴。向きの表し方も揃う
    assert cylinders(sandbox, "mirror(Box(20, 20, 10) - Pos(2, 0, 0) * Cylinder(3, 50), Plane.YZ)") == [(6, True, 10, [-2, 0, 0], z, 1)]
    assert cylinders(sandbox, "Box(20, 20, 10) - Rot(180, 0, 0) * Cylinder(3, 50)") == [(6, True, 10, [0, 0, 0], z, 1)]
    # 同じ軸の上の離れた 2 つの耳は、穴 2 個
    ears = "(Pos(-10, 0, 0) * Box(4, 20, 20) + Pos(10, 0, 0) * Box(4, 20, 20) + Pos(0, 0, -10) * Box(24, 20, 4)) - Rot(0, 90, 0) * Cylinder(3, 60)"
    assert cylinders(sandbox, ears) == [(6, True, 4, [-10, 0, 0], x, 1), (6, True, 4, [10, 0, 0], x, 1)]
    # 横穴が交わっても、縦穴は 1 個のまま
    crossed = cylinders(sandbox, "Box(20, 20, 20) - Cylinder(4, 50) - Rot(0, 90, 0) * Cylinder(2, 50)")
    assert [c for c in crossed if c[0] == 8] == [(8, True, 20, [0, 0, 0], z, 1)]
    # 角の丸みと長穴の端は、一周していない
    assert [c[5] for c in cylinders(sandbox, "fillet(Box(20, 20, 5).edges().filter_by(Axis.Z), 3)")] == [0.25] * 4
    assert [c[5] for c in cylinders(sandbox, "Box(40, 20, 5) - extrude(SlotOverall(20, 6), 20, both=True)")] == [0.5] * 2
    keyed, = (c for c in cylinders(sandbox, "Cylinder(20, 10) - Cylinder(5, 50) - Pos(5, 0, 0) * Box(4, 3, 50)") if c[1])
    assert keyed[:2] == (10, True) and 0.85 < keyed[5] < 0.95


@pytest.mark.parametrize("old, new, wrong", [
    ("", "", set()),
    ("2, 2)", "2, 1)", {"体積", "φ5 の穴の数（z 方向）", "φ5 の穴の位置"}),                      # 穴が足りない
    ("- 2 * p[\"margin\"], 2, 2)", "- 3 * p[\"margin\"], 2, 2)", {"φ5 の穴の位置"}),                    # 位置だけ違う
    ("/ 2, p[\"thickness\"] * 3)", "/ 2 + 0.05, p[\"thickness\"] * 3)", {"体積", "φ5 の穴の数（z 方向）", "φ5 の穴の長さ", "φ5 の穴の位置"}),
    ("holes * Cylinder", "Pos(0, 0, p[\"thickness\"] * 1.5) * holes * Cylinder", {"体積", "φ5 の穴の長さ"}),      # 突き抜けていない
    ("{\"plate\": plate}", "{\"plate\": Compound([plate, Pos(0, 0, 0) * plate])}", {"1 つにつながっている"}),  # 同じ形が 2 重
    ("{\"plate\": plate}", "{\"other\": plate}", {"部品の顔ぶれ"}),                                       # 部品が消えた
    ("\"hole_d\": 5}", "\"hole_d\": 5, \"extra\": 1}", {"計画に無い寸法が PARAMS に無い"}),
], ids=["right", "missing-hole", "moved", "wrong-size", "blind", "double", "vanished", "extra-param"])
def test_wrong_shapes_that_raise_no_error_are_caught(sandbox, old, new, wrong):  # T028
    plan = plans.read(PLAN, REQUEST)
    assert old in CODE
    code = CODE.replace(old, new) if old else CODE
    rows = plans.judge(plan, build_code(sandbox, code, plan["params"], plan["material"]))
    found = {r["name"] for r in rows if not r["ok"]}
    assert wrong <= found and bool(found) == bool(wrong), rows


def test_a_forgotten_corner_radius_is_caught(sandbox):
    """角の丸みは体積をほとんど変えない（この板で 0.09 %）。それでも体積と個数の両方で気づく。"""
    request = REQUEST + "四隅はR5。"
    checks = copy.deepcopy(PLAN["checks"]) + [{"part": "plate", "kind": "round", "r": "corner_r", "count": 4, "axis": "z"}]
    checks[3]["value"] += " - (4-pi)*corner_r**2*thickness"
    plan = plans.read(changed(params={**PLAN["params"], "corner_r": {"value": 5, "source": "user"}}, checks=checks), request)
    code = CODE.replace('"hole_d": 5}', '"hole_d": 5, "corner_r": 5}')
    right = code.replace("    holes =", '    plate = fillet(plate.edges().filter_by(Axis.Z), p["corner_r"])\n    holes =')
    bad = lambda c: {r["name"] for r in plans.judge(plan, build_code(sandbox, c, plan["params"])) if not r["ok"]}  # noqa: E731
    assert bad(right) == set()
    assert bad(code) == {"体積", "R5 の丸みの数（z 方向）"}


# ---- 往復 -----------------------------------------------------------------------
def test_errors_and_measurements_lead_to_a_right_part(sandbox):
    typo = CODE.replace("Cylinder(", "Cylindr(")
    few = CODE.replace("2, 2)", "2, 1)")
    llm = Mock(as_json(changed(checks=PLAN["checks"][1:])), as_json(PLAN), as_code(typo), as_code(few), as_code(CODE))
    seen = []
    r = design(llm, sandbox, REQUEST, on_step=seen.append)
    assert r.status == "done", r.message
    assert (r.calls, r.builds, r.tokens) == (5, 3, 500) and all(c["ok"] for c in r.checks)
    assert [(s["kind"], s["ok"]) for s in r.steps] == [("plan", False), ("plan", True), ("build", False), ("build", False), ("build", True)]
    assert seen == r.steps and r.code.strip() == CODE.strip()
    assert r.built["parts"][0]["mass"] == pytest.approx((24000 - 4 * math.pi * 6.25 * 6) * 2700e-9)
    said = [m[-1]["content"] for m in llm.seen]
    assert "x 方向の外形" in said[1]
    assert "6 行目" in said[3] and "Cylindr" in said[3]                       # どの行が、なぜ
    assert "期待 4 個、実際 2 個" in said[4] and "穴（hole）φ5" in said[4] and "体積" in said[4]  # 何が、どれだけ
    assert r.assumed == [] and r.unchecked == []


def test_plan_cannot_be_changed_to_match_the_shape(sandbox):
    """形が合わないときに、計画の方を書き換えて合格にはできない。"""
    small = as_code(CODE.replace('p["width"], p["depth"], p["thickness"])', '70, p["depth"], p["thickness"])'))
    softer = as_json(changed(params={**PLAN["params"], "width": {"value": 70, "source": "user"}}))
    r = design(Mock(as_json(PLAN), small, softer + small, softer, small), sandbox, REQUEST, Budget(calls=5))
    assert r.status == "unfinished" and r.plan["params"]["width"] == 80
    assert not next(c for c in r.checks if c["name"] == "x 方向の外形")["ok"]


def test_the_best_shape_is_kept_but_not_called_done(sandbox):
    near = CODE.replace("- 2 * p[\"margin\"], 2, 2)", "- 3 * p[\"margin\"], 2, 2)")
    r = design(Mock(as_json(PLAN), as_code(near), as_code("x = ("), as_code(CODE.replace("2, 2)", "1, 1)"))), sandbox, REQUEST, Budget(builds=3))
    assert r.status == "unfinished" and "形を作る回数" in r.message
    assert r.code.strip() == near.strip() and [c["name"] for c in r.checks if not c["ok"]] == ["φ5 の穴の位置"]


@pytest.mark.parametrize("reply, builds", [(as_code("x = ("), 3), (as_code(CODE.replace("2, 2)", "2, 1)")), 3), ("すみません", 0)])
def test_the_same_failure_is_not_repeated_for_ever(sandbox, reply, builds):  # T017
    llm = Mock(as_json(PLAN), reply)
    r = design(llm, sandbox, REQUEST)
    assert r.status == "unfinished" and "同じ失敗" in r.message
    assert (r.calls, r.builds) == (4, builds) and len(llm.seen) == 4


def test_limits_stop_the_loop(sandbox, monkeypatch):  # T017
    r = design(Mock(as_json({"title": "x"})), sandbox, REQUEST, Budget(calls=2))
    assert r.status == "unfinished" and r.calls == 2 and "AI を呼ぶ回数" in r.message
    import rocky.design as module
    clock = [0.0]
    monkeypatch.setattr(module.time, "monotonic", lambda: clock[0])

    def slow():
        clock[0] += 700
        return as_json(PLAN)
    llm = Mock(slow)
    r = design(llm, sandbox, REQUEST)
    assert r.status == "unfinished" and "時間" in r.message and len(llm.seen) == 1 and r.plan is None


def test_an_answer_that_comes_after_cancelling_is_not_used(sandbox):  # T005
    stop = []

    def late():
        stop.append(1)
        return as_code(CODE)
    r = design(Mock(as_json(PLAN), late), sandbox, REQUEST, cancelled=lambda: bool(stop))
    assert r.status == "cancelled" and r.builds == 0 and r.built is None


def test_questions_refusals_and_failures_are_reported(sandbox):
    def only(*replies):
        return design(Mock(*replies), sandbox, REQUEST)
    assert (lambda r: (r.status, r.message))(only(as_json({"question": "何を固定しますか"}))) == ("question", "何を固定しますか")
    assert only(as_json({"stop": "R40 は幅 60 に入りません"})).status == "stopped"  # E14 の形
    r = only(as_json(PLAN), as_json({"stop": "作れません"}))
    assert r.status == "stopped" and r.built is None
    r = only(LLMError("つながりません"))
    assert r.status == "error" and "つながりません" in r.message
    assert design(Mock("x"), sandbox, "  ").calls == 0


def test_no_shape_is_made_when_isolation_is_missing(tmp_path, monkeypatch):
    from rocky.sandbox import Sandbox, SandboxError
    broken = Sandbox(tmp_path)

    def fail():
        raise SandboxError("隔離できません")
    monkeypatch.setattr(broken, "verify", fail)
    r = design(Mock(as_json(PLAN), as_code(CODE)), broken, REQUEST)
    broken.close()
    assert r.status == "error" and "隔離できません" in r.message and r.built is None


# ---- 外へ出る文 ---------------------------------------------------------------------
def test_nothing_about_this_pc_reaches_the_ai(sandbox):
    leaky = CODE.replace("def build(p):", f"def build(p):\n    raise ValueError({str(ROOT / 'a b.txt')!r} + ' ' + repr({str(Path.home())!r}))")
    llm = Mock(as_json(PLAN), as_code(leaky), as_code(CODE))
    r = design(llm, sandbox, REQUEST)
    assert r.status == "done"
    reply = llm.seen[2][-1]["content"]
    assert "ValueError" in reply and "<path>" in reply
    for private in (str(ROOT), str(Path.home()), Path.home().name):
        assert private.lower() not in reply.lower()
        assert private.lower() not in r.steps[1]["error"].lower()


def test_scrub():
    home = Path.home()
    text = scrub(f"File {home}\\x.py と {str(home)!r} と C:\\Windows\\win.ini と /home/someone/a.txt と {home.name.upper()}。幅 80/2 mm")
    assert home.name.lower() not in text.lower() and "Windows" not in text and "someone" not in text
    assert "幅 80/2 mm" in text


def test_only_the_recent_attempts_are_sent(sandbox):
    codes = [as_code(f"x = undefined_{i}") for i in range(6)]
    llm = Mock(as_json(PLAN), *codes, as_code(CODE))
    assert design(llm, sandbox, REQUEST).status == "done"
    assert len(llm.seen[-1]) == 2 + 2 * 3 and "undefined_5" in str(llm.seen[-1]) and "undefined_1" not in str(llm.seen[-1])


# ---- 指示文 --------------------------------------------------------------------------
def test_every_example_we_teach_works(sandbox):
    body = "\n".join(f"    parts['e{i}'] = {code}" for i, (_, code) in enumerate(prompt.API_EXAMPLES))
    built = build_code(sandbox, f"def build(p):\n    parts = {{}}\n{body}\n    return {{'parts': parts}}")
    assert len(built["parts"]) == len(prompt.API_EXAMPLES)
    for (title, _), part in zip(prompt.API_EXAMPLES, built["parts"]):
        assert part["volume"] > 0 and part["valid"], title
    sample = prompt.CODE.split("```python\n")[-1].split("```")[0]
    part, = build_code(sandbox, sample)["parts"]
    assert part["solids"] == 1 and part["size"] == pytest.approx([40, 30, 20])
    assert all(example in prompt.code_prompt() for _, example in prompt.API_EXAMPLES)
