"""書き出した動く機械を、本物の Core のバッチで走らせ、全部の動く部品の位置を Rocky の式と比べる（T053）。

Core の実行フォルダ（Release/ と assets/ がある、確認用の写し）を環境変数 ROCKY_CORE_RUN で渡したときだけ走る。
"""

import csv
import math
import os
import re
import subprocess
from pathlib import Path

import pytest

from rocky import machine, motion
from rocky.core_link import CoreLink, _foot, _plain

RUN = os.environ.get("ROCKY_CORE_RUN")
pytestmark = pytest.mark.skipif(not RUN, reason="ROCKY_CORE_RUN が無い（本物の Core で確かめるときだけ）")


def cube(half=0.02):
    """Rocky が書く .glb と同じ形の立方体。"""
    import numpy as np

    from rocky.shapes import glb_bytes
    v = np.array([(x, y, z) for x in (-half, half) for y in (-half, half) for z in (-half, half)])
    f = np.array([(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)])
    return glb_bytes(v, v / half, f, {"color": [0.5, 0.5, 0.5], "metal": 0, "rough": 1})


def unit(name, at, rot=(0, 0, 0), size=8):
    return {"name": name, "title": name, "material": "steel", "spec": "角の部品。中心が原点で、1 辺が小さい物にする。", "box": [[-size, size]] * 3,
            "place": [{"name": name, "at": list(at), "rot": list(rot)}]}


def assembly(units, drivers, **params):
    return {"data": {"title": "試し", "origin": "原点", "params": {n: {"value": v, "source": "assumed"} for n, v in params.items()}, "units": [unit("base", (0, 0, -60)), *units],
                     "contacts": [], "motion": {"drivers": drivers}}, "codes": {}}


def turn(name, **more):
    return {"param": name, "title": name, "min": 0, "max": 360, "loop": True, **more}


S, C = "sin(radians(a))", "cos(radians(a))"
CRANK = [unit("crank", (0, 0, 0), ("a", 0, 0)), unit("pin", (20, f"-10*{S}", f"10*{C}"), ("a", 0, 0)),
         unit("rod", (40, f"-10*{S}", f"10*{C}"), (f"-degrees(asin(10*{S}/40))", 0, 0)), unit("piston", (60, 0, f"10*{C} + sqrt(1600 - (10*{S})**2)"))]
# 固定 80、クランク 20、連結 70、揺れ腕 50 の四節リンク（T033）
F2, LEAN = f"(6800 - 3200*{C})", f"degrees(atan(20*{S}/(80 - 20*{C})))"
FOUR = [unit("crank", (0, 0, 0), ("a", 0, 0)), unit("rod", (20, f"20*{C}", f"20*{S}"), (f"degrees(acos(({F2} + 2400)/(140*sqrt({F2})))) - {LEAN}", 0, 0)),
        unit("rocker", (40, 80, 0), (f"180 - {LEAN} - degrees(acos(({F2} - 2400)/(100*sqrt({F2}))))", 0, 0))]
MACHINES = {
    "four": assembly(FOUR, [turn("a")], a=30),
    "crank": assembly(CRANK, [turn("a")], a=30),
    # 外歯車 2:1、同じ向きに回るベルト、カムで押される弁、リンクで揺れる腕
    "gears": assembly([unit("one", (0, 0, 0), ("a", 0, 0)), unit("two", (0, 50, 0), ("-a/2", 0, 0)), unit("belt", (0, -60, 20), ("a/2", 0, 0)),
                       unit("valve", (0, -60, "50 + 5*(1 - cos(radians(a/2)))")), unit("rocker", (0, 100, 0), ("20*sin(radians(a/2))", 0, 0))],
                      [turn("a", max=720)], a=100),
    "arm": assembly([unit("turret", (0, 0, 0), (0, 0, "p")), unit("arm", ("30*cos(radians(p))", "30*sin(radians(p))", 20), (0, "-q", "p")),
                     unit("slider", ("40*cos(radians(p))*cos(radians(q)) + 30*cos(radians(p))", "40*sin(radians(p))*cos(radians(q)) + 30*sin(radians(p))", "20 + 40*sin(radians(q))"), (0, "-q", "p"))],
                    [turn("p", min=-90, max=120, loop=False), turn("q", min=-30, max=60, loop=False)], p=10, q=20),
    # 回すと進むナットと、回りながら進むねじ
    "screws": assembly([unit("lead", (0, 0, 0), ("a", 0, 0)), unit("nut", ("30 + a/180", 0, 0))], [turn("a", max=1440, loop=False)], a=0),
}


def parts_of(data):
    at = motion.spots(data["data"], {n: p["value"] for n, p in data["data"]["params"].items()})
    return [{"name": n, "origin": [w[0][3] / 1000, w[2][3] / 1000, -w[1][3] / 1000], "bottom": 0.02, "radius": 0.02, "mass": 0.05, "sha": "d0" * 8} for n, w in at.items()]


USUAL = (b'<option gravity="0 -9.81 0" rate="60" substeps="2" iterations="60" envelope="0.002" recovery="0.2" friction="0.6" restitution="0" '
         b'lineardamping="0.05" angulardamping="0.1" sleeping="true"/>')


class ToDisk(CoreLink):
    """Core の代わりに、確認用の実行フォルダへ直に置く。シーンには、部品の位置を記録する式を足す。"""
    def _editor(self, timeout=10):
        return "", {}

    def _upload(self, prefix, name, body, kind):
        if name.endswith(".xml"):
            self.scene = name[:-4]
            names = re.findall(r'<body name="([^"]*)"', body.decode())
            # 名前に - や日本語があっても引けるよう、全部 " で囲む
            log = "".join(f"<source line='\"scope:{n}.{k}\" = \"body:{n}.{k}\"'/>" for n in names for k in ("x", "y", "z", "qw", "qx", "qy", "qz"))
            tag = re.search(r'formula="(\w+)_drive"', body.decode())[1]
            joints = re.findall(rf'name="{tag}_j(\d+)" type="(\w+)"', body.decode())
            log += "".join(f'<source line="scope:j{i} = joint:{tag}_j{i}.{"pos" if t == "slide" else "angle"}"/>' for i, t in joints)
            body = body.replace(b"  </asset>", f'<formula name="log">{log}</formula>  </asset>'.encode()).replace(b"  <control>\n", b'  <control>\n<controller formula="log" period="0"/>\n')
            if self.plain:  # 利用者が作るシーンと同じ、Core の既定の設定
                body = re.sub(rb"  <option [^>]*/>\n", USUAL, body)
        (Path(RUN) / "assets" / ("scenes" if name.endswith(".xml") else "models") / name).write_bytes(body)
        return name if name.endswith(".xml") else "models/" + name, True


def back_from(by, q):
    """折れ線 [[動かす寸法, 関節の位置], …] の逆。"""
    by = sorted((place, value) for value, place in by)
    i = next((i for i in range(1, len(by) - 1) if by[i][0] >= q), len(by) - 1)
    (a, v), (b, w) = by[i - 1:i + 1]
    return v + (w - v) * (q - a) / (b - a)


def drive(design, data, plain=False, until=6, settings=(), parts=None, glbs=None, params=None):
    """(ずれの最大 mm, 動いた範囲 mm, 記録)。"""
    params = params or {n: p["value"] for n, p in data["data"]["params"].items()}
    plan, parts = machine.plan(data, params), parts or parts_of(data)
    link = ToDisk("")
    link.plain = plain
    link.export_scene(design, 1, {"sha": "ab" * 8, "spec": {"part": "ai"}, "parts": parts}, glbs or [cube()] * len(parts), plan)
    out = Path(RUN) / "out" / link.scene
    done = subprocess.run([str(Path(RUN) / "Release" / "CharonCore.exe"), "batch", link.scene, "--until", str(until), "--out", str(out), *settings], cwd=RUN, capture_output=True, timeout=600, input=b"")
    text = (done.stdout + done.stderr).decode("utf-8", "replace")
    assert done.returncode == 0, text[-2000:]
    bad = [line for line in text.splitlines() if re.search(r"WARN|ERROR", line) and not re.search("config.json|triangles is a lot", line)]
    assert not bad, "\n".join(bad[:5])
    with open(out / "run_0001" / "log.csv", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    ready, params, found = motion.ready(data, params)
    names, shift = motion.tracks(ready, params, found)
    names = [n for n in names if n not in {s["name"] for s in plan["springs"]}]    # ばねは半分ずつ、両端の部品と同じ剛体に入る
    homes, tag, lead = {p["name"]: p["origin"] for p in parts}, f"{design}_v1_1", {n: g[0] for g in plan["groups"] for n in g}
    first, worst, reach = rows[0], 0, 0

    def where(row, n, home):
        """Core での部品の点 n。剛体の、始めの位置からの動きで出す。"""
        at = [float(row[f"scope:{tag}_{lead[n]}.{k}"]) for k in "xyz"]
        w, *v = (float(row[f"scope:{tag}_{lead[n]}.{k}"]) for k in ("qw", "qx", "qy", "qz"))
        arm = [a - b for a, b in zip(home, [float(first[f"scope:{tag}_{lead[n]}.{k}"]) for k in "xyz"])]
        side = [2 * (v[(i + 1) % 3] * arm[(i + 2) % 3] - v[(i + 2) % 3] * arm[(i + 1) % 3]) for i in range(3)]
        return [at[i] + arm[i] + w * side[i] + v[(i + 1) % 3] * side[(i + 2) % 3] - v[(i + 2) % 3] * side[(i + 1) % 3] for i in range(3)]
    foot = _foot(parts)
    for row in rows[::7]:
        values = {}
        for d in plan["drivers"]:
            q = float(row[f"scope:j{d['joint']}"]) * (1000 if plan["joints"][d["joint"]]["type"] == "slide" else 1)
            values[d["name"]] = d["value"] + q / d["by"] if not isinstance(d["by"], list) else back_from(d["by"], q)
        now = shift(values)
        for n in names:
            o = [a + b for a, b in zip(homes[n], (0.01, 0.007, 0.005))]     # 重心から外れた点。回転の違いも見える
            want = motion.put(now[n], [o[0] * 1000, -o[2] * 1000, o[1] * 1000])
            gone = [want[0] / 1000 - o[0], want[2] / 1000 - o[1], -want[1] / 1000 - o[2]]
            stood = [a - b for a, b in zip(o, foot)]
            real = [a - b for a, b in zip(where(row, n, stood), stood)]
            worst, reach = max(worst, math.dist(gone, real) * 1000), max(reach, math.hypot(*gone) * 1000)
    return worst, reach, rows, plan


@pytest.mark.parametrize("plain", [False, True])
@pytest.mark.parametrize("name", MACHINES)
def test_core_moves_as_designed(name, plain):
    worst, reach, _, plan = drive("t-" + name, MACHINES[name], plain)
    print(name, plain, round(worst, 4), round(reach, 2), len(plan["gears"]), len(plan["follows"]))
    assert reach > 5 and worst < (0.5 if plain else 0.1)
    assert _plain("t-x") == "t_x"


@pytest.mark.parametrize("task", [f"E{i}" for i in range(15, 22)])
def test_the_benchmark_machines_move_in_core(sandbox, task):
    """評価課題の正解（実際の形・質量・慣性）を、Core の関節とモーターで動かす。"""
    from bench.answers import RIGHT
    from rocky.asset import recenter
    from rocky.assembly import compose, read
    from rocky.code_build import build_code
    made, parts, glbs = RIGHT[task][0], [], []
    for p in build_code(sandbox, compose(made["data"], made["codes"], read(made["data"])), timeout=300)["parts"]:
        glb, place = recenter(p["glb"])
        parts.append({"name": p["name"], "mass": p["mass"], "sha": "d1" * 8, **place})
        glbs.append(glb)
    worst, reach, _, plan = drive("b" + task, made, parts=parts, glbs=glbs)
    print(task, round(worst, 4), round(reach, 2), len(plan["gears"]), len(plan["follows"]))
    assert worst < 0.1


def test_springs_follow_both_ends_in_core(sandbox):
    """半分に分けたばねを付けても、両端の部品が図面どおりに動く。"""
    from test_spring import CODES, DATA

    from rocky.asset import recenter
    from rocky.assembly import compose, read
    from rocky.code_build import build_code
    parts, glbs, data = [], [], {"data": DATA, "codes": CODES}
    for p in build_code(sandbox, compose(DATA, CODES, read(DATA)), timeout=300)["parts"]:
        glb, place = recenter(p["glb"])
        parts.append({"name": p["name"], "mass": p["mass"], "sha": f"{len(parts):02d}" * 8, **place})
        glbs.append(glb)
    worst, reach, _, plan = drive("t-spring", data, parts=parts, glbs=glbs)
    print("spring", round(worst, 4), round(reach, 2), [s["ends"] for s in plan["springs"]])
    assert len(plan["springs"]) == 2 and worst < 0.1


def test_four_bar_linkage_swings_as_in_theory():
    """揺れ腕の振れ幅は、クランクと連結棒が一直線になる 2 つの姿勢の差（余弦定理）。"""
    _, _, rows, plan = drive("t-swing", MACHINES["four"])
    k = next(i for i, j in enumerate(plan["joints"]) if j["a"] < 0 and "rocker" in plan["groups"][j["b"]])
    angles = [float(r[f"scope:j{k}"]) for r in rows]
    assert max(angles) - min(angles) == pytest.approx(math.acos(0.1) - math.acos(0.8), abs=1e-3)
