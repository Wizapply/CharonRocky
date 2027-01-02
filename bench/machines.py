"""機構と組立の課題（E15〜E21）。

AI が付けた名前、立てた計画、「重なってよい」という申告は使わない。部品は、形と、動き方（何に対して、どの軸で回るか）で見分ける。
寸法は動かす寸法が 0 の姿勢で測る。位置は、依頼文で決めた所（回る軸など）から測り、全体をどこに置いたかは問わない。
"""

import math

from rocky.motion import STILL, after, back, joints, put, tracks

from .common import ANGLE, LENGTH, Task, close, same, show

STEPS = 180     # 何周したかを数えるときの刻み
POSES = 13      # 重なりを測る姿勢の数。90 度や歯の間隔の倍数だけにならない数にする
AXES = {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}


class Unfit(Exception):
    """機構の組み立てが依頼と違い、続きを測れない。args は採点の行（項目、合否、期待、実際）。"""

    def __init__(self, name, want, got):
        super().__init__(name, False, want, got)


class Machine:
    """作った機械。built は動かす寸法が home のときに測った物。"""

    def __init__(self, built, data, params, motion, home):
        self.parts = {p["name"]: p for p in built["parts"]}
        self.driver, self.home, self.probe = motion["drivers"][0], home, {}
        _, self._shift = tracks(data, params, motion)
        self.links = joints(data, params, motion)
        self.groups = self.links["groups"]
        self.moving = [n for g in self.groups for n in g]
        self.still = [n for n in self.parts if n not in self.moving]
        self.low, self.high = self.driver["min"], self.driver["max"]
        self.near, self.far = sorted((self.low, self.high), key=lambda v: abs(v - home))     # 動く範囲の、始めの姿勢に近い端と遠い端

    def ways(self, value):
        """動かす寸法を value にしたときの、{部品: home からの動き}。"""
        return self._shift({self.driver["name"]: value})

    def group(self, name):
        return next((i for i, g in enumerate(self.groups) if name in g), -1)

    def members(self, i):
        return self.still if i < 0 else self.groups[i]

    def steps(self, count=STEPS):
        return [self.low + (self.high - self.low) * i / count for i in range(count + 1)]

    def poses(self):
        """重なりを測る姿勢の値。"""
        each = [self.low + (self.high - self.low) * i / (POSES if self.driver["loop"] else POSES - 1) for i in range(POSES)]
        return [v for v in each if abs(v - self.home) > 1e-9]

    def _rel(self, name, value, other):
        now = self.ways(value)
        return after(back(now.get(other, STILL)), now.get(name, STILL))

    def turn(self, name, value, axis, other=None):
        """home からの、軸のまわりの回転（度、-180〜180）。other があれば、その部品から見た回転。"""
        w, a = self._rel(name, value, other), AXES[axis]
        sine = ((w[2][1] - w[1][2]) * a[0] + (w[0][2] - w[2][0]) * a[1] + (w[1][0] - w[0][1]) * a[2]) / 2
        return math.degrees(math.atan2(sine, (w[0][0] + w[1][1] + w[2][2] - 1) / 2))

    def turns(self, name, axis, other=None):
        """端から端までの回転 [(動かす寸法, 度)]。何周しても続けて数える。始めの端を 0 とする。"""
        out, start = [], None
        for v in self.steps():
            q = self.turn(name, v, axis, other)
            if start is None:
                start = q
            last = out[-1][1] if out else 0
            q -= start
            out.append((v, q + 360 * round((last - q) / 360)))
        return out

    def gone(self, name, value, point=None):
        """部品の点（省けば重心）が home からどれだけ動いたか。"""
        point = point or self.parts[name]["center"]
        return [a - b for a, b in zip(put(self.ways(value).get(name, STILL), point), point)]

    def rounds(self, name, d, hole, axis, at=None):
        """一周のうち 6 割以上ある円筒。at があれば、その点を通る軸の物だけ。"""
        i = "xyz".index(axis)
        return [c for c in self.parts[name]["cylinders"] if c["hole"] == hole and c["turn"] >= 0.6 and abs(c["d"] - d) <= LENGTH and abs(c["axis"][i]) > 1 - 1e-6
                and (at is None or math.dist(_flat(c["at"], axis), _flat(at, axis)) <= LENGTH)]


def _flat(point, axis):
    """軸に沿う向きを除いた座標。"""
    return [v for v, a in zip(point, "xyz") if a != axis]


def _end(part, axis, top=True):
    i = "xyz".index(axis)
    return part["min"][i] + (part["size"][i] if top else 0)


def _count(name, want, got):
    if want != got:
        raise Unfit(name, show(want), show(got))
    return name, True, show(want), show(got)


def _hinge(m, name, link, axis, pin, hole):
    """link の軸の所で、片側の軸（pin）が、もう片側の穴（hole）に通っているか。"""
    sides = [m.members(link["a"]), m.members(link["b"])]
    best = 0.0
    for one, two in (sides, sides[::-1]):
        pins = [c for n in one for c in m.rounds(n, pin, False, axis, link["at"])]
        holes = [c for n in two for c in m.rounds(n, hole, True, axis, link["at"])]
        i = "xyz".index(axis)
        for p in pins:
            for h in holes:
                best = max(best, min(p["at"][i] + p["length"] / 2, h["at"][i] + h["length"] / 2) - max(p["at"][i] - p["length"] / 2, h["at"][i] - h["length"] / 2))
    return name, best >= 2, f"φ{pin:g} の軸が φ{hole:g} の穴に 2 mm 以上入る", f"{best:.4g} mm"


def _along(axis, link):
    return abs(link["axis"]["xyz".index(axis)]) > 1 - 1e-6


# ---- 蝶番と引き出し ----------------------------------------------------------------
def _door_of(m):
    _count("動くのは、1 つの軸で回る扉だけ", ["hinge"], [j["type"] for j in m.links["joints"]])
    if not _along("z", m.links["joints"][0]):
        raise Unfit("軸の向き", "Z", show(m.links["joints"][0]["axis"]))
    if not m.still:
        raise Unfit("枠は動かない", "動かない", "全部が動く")
    door = max(m.moving, key=lambda n: m.parts[n]["volume"])
    return m.links["joints"][0], door, max(m.still, key=lambda n: m.parts[n]["volume"])


def _door_look(m):
    """扉の板は、軸から見て X 0〜400、Y 12〜32。"""
    link, door, frame = _door_of(m)
    (x, y, _), low = link["at"], m.parts[door]["min"][2]
    return {"door_x": (door, {"line": [[x - 50, y + 22, low + 150], [x + 450, y + 22, low + 150]]}), "door_y": (door, {"line": [[x + 200, y, low + 150], [x + 200, y + 50, low + 150]]}),
            "door_z": (door, {"line": [[x + 200, y + 22, low - 10], [x + 200, y + 22, low + 610]]}),
            "frame_x": (frame, {"line": [[x - 50, y + 22, low + 150], [x + 450, y + 22, low + 150]]}), "frame_y": (frame, {"line": [[x - 20, y, low + 150], [x - 20, y + 50, low + 150]]}),
            "frame_z": (frame, {"line": [[x + 200, y + 22, low - 50], [x + 200, y + 22, low + 650]]})}


def _door(m):
    link, door, _ = _door_of(m)
    return [same("扉の幅と、軸の位置（X）", [[50, 450]], m.probe["door_x"]),
            same("扉の厚さと、軸の位置（Y）", [[12, 32]], m.probe["door_y"]),
            same("扉の高さ", [[10, 610]], m.probe["door_z"]),
            same("枠の幅と、左右のすき間", [[7, 47], [453, 493]], m.probe["frame_x"]),
            same("枠の高さと、上下のすき間", [[7, 47], [653, 693]], m.probe["frame_z"]),
            same("枠の厚さと、前の面がそろうこと", [[12, 32]], m.probe["frame_y"]),
            same("開く向きと角度（手前へ 110 度まで）", [0.0, -110.0], [m.turn(door, v, "z") for v in (m.near, m.far)], ANGLE),
            _hinge(m, "軸が穴に通っている", link, "z", 10, 10.4)]


def _drawer_of(m):
    _count("動くのは、まっすぐ滑る引き出しだけ", ["slide"], [j["type"] for j in m.links["joints"]])
    if [len(m.moving), len(m.still)] != [1, 1]:
        raise Unfit("引き出しだけが動き、外箱は動かない", "1 個と 1 個", f"{len(m.moving)} 個と {len(m.still)} 個")
    return m.moving[0], m.still[0]


def _drawer_look(m):
    out = {}
    for key, n in zip(("in", "out"), _drawer_of(m)):
        low, size = m.parts[n]["min"], m.parts[n]["size"]
        middle = [a + b / 2 for a, b in zip(low, size)]
        for i, a in enumerate("xyz"):
            ends = [[low[i] if k == i else v for k, v in enumerate(middle)], [low[i] + size[i] if k == i else v for k, v in enumerate(middle)]]
            out[key + a] = (n, {"line": ends})
    return out


def _drawer(m):
    inner, outer = _drawer_of(m)
    return [same("外箱の外形", [400, 450, 150], m.parts[outer]["size"]),
            same("外箱の板厚（左右、奥だけ、上下）", [[[0, 10], [390, 400]], [[440, 450]], [[0, 10], [140, 150]]], [m.probe["out" + a] for a in "xyz"]),
            same("引き出しの外形", [376, 435, 120], m.parts[inner]["size"]),
            same("引き出しの肉厚（左右、前後、底だけ）", [[[0, 8], [368, 376]], [[0, 8], [427, 435]], [[0, 8]]], [m.probe["in" + a] for a in "xyz"]),
            same("閉じたときの位置（左右、手前の面、底）", [12, 0, 10], [a - b for a, b in zip(m.parts[inner]["min"], m.parts[outer]["min"])]),
            same("行程と向き（手前へ 300 mm まで）", [[0, 0, 0], [0, -300, 0]], [m.gone(inner, v) for v in (m.near, m.far)])]


# ---- 台車 ----------------------------------------------------------------------
def _cart(m):
    wheels = [n for n in m.moving if m.rounds(n, 100, False, "y")]
    _count("車輪の数（外径 100、軸は Y）", 4, len(wheels))
    body = max((n for n in m.parts if n not in wheels), key=lambda n: m.parts[n]["volume"])
    if body not in m.moving:
        raise Unfit("車体が進む", "動く", "動かない")
    at = {n: m.rounds(n, 100, False, "y")[0]["at"] for n in wheels}
    middle = [sum(p[i] for p in at.values()) / 4 for i in range(3)]
    floor = min(p["min"][2] for p in m.parts.values())
    values = [m.low + (m.high - m.low) * i / 7 for i in range(8)]
    roll = {n: dict(m.turns(n, "y", body)) for n in wheels}
    slip = max(abs(roll[n][v] - roll[n][m.low] - math.degrees((m.gone(body, v)[0] - m.gone(body, m.low)[0]) / 50)) for n in wheels for v in m.steps())
    return [same("車輪の幅", [20] * 4, [m.parts[n]["size"][1] for n in wheels]),
            same("軸間 300 と左右の間 240", sorted([x, y] for x in (-150, 150) for y in (-120, 120)), sorted([round(a - b, 4) for a, b in zip(p[:2], middle)] for p in at.values())),
            same("4 輪とも地面に着いている", [0] * 4, [m.parts[n]["min"][2] - floor for n in wheels]),
            ("車体は地面から浮いている", m.parts[body]["min"][2] > floor + 1, "浮いている", f"{m.parts[body]['min'][2] - floor:.4g} mm"),
            same("前（+X）へ 500 mm 進む", [[0, 0, 0], [500, 0, 0]], [m.gone(body, v) for v in (m.near, m.far)]),
            same("車体は傾かない", [0.0] * 8, [m.turn(body, v, "y") for v in values], ANGLE),
            ("滑らずに転がる（向きと回転の量）", slip <= ANGLE, "ずれ 0 度", f"最大 {slip:.4g} 度"),
            *(_hinge(m, f"車輪 {i} が車体の軸で回る", {"a": m.group(body), "b": m.group(n), "at": at[n]}, "y", 12, 12.4) for i, n in enumerate(sorted(wheels, key=lambda n: at[n]), 1))]


# ---- 歯車 ----------------------------------------------------------------------
def _gears_of(m):
    _count("動くのは、Z の軸で回る 2 つの歯車だけ", [["hinge", True]] * 2, [[j["type"], _along("z", j) and j["a"] < 0] for j in m.links["joints"]])
    return sorted(((m.groups[j["b"]][0], j) for j in m.links["joints"]), key=lambda g: m.parts[g[0]]["volume"])


def _gears_look(m):
    out = {}
    for n, j in _gears_of(m):
        key, r = ("small", 20) if not out else ("big", 60)
        middle = m.parts[n]["min"][2] + m.parts[n]["size"][2] / 2
        for name, way in (("pitch", r), ("tip_in", r + 1.98), ("tip_out", r + 2.02)):
            out[f"{key}_{name}"] = (n, {"circle": [[*j["at"][:2], middle], way]})
    return out


def _gears(m):
    (small, a), (big, b) = _gears_of(m)
    one, two = (m.turns(n, "z") for n in (small, big))
    far = max(abs(q) for _, q in one)
    off = max(abs(q2 + q1 / 3) for (_, q1), (_, q2) in zip(one, two))
    span = [[_end(m.parts[n], "z", False), _end(m.parts[n], "z")] for n in (small, big)]
    return [same("歯数（小、大）", [20, 60], [len(m.probe["small_pitch"]), len(m.probe["big_pitch"])], 0),
            same("歯先円の径（44 と 124）", [20, 0, 60, 0], [len(m.probe[k]) for k in ("small_tip_in", "small_tip_out", "big_tip_in", "big_tip_out")], 0),
            same("歯幅", [10, 10], [b - a for a, b in span]),
            same("歯の高さがそろっている", span[0], span[1]),
            same("軸間", 80, math.dist(a["at"][:2], b["at"][:2])),
            ("速度比 3:1 で逆向きに回る", off <= ANGLE, "大 = −小 / 3", f"ずれは最大 {off:.4g} 度"),
            ("小歯車が 3 回転する", far >= 1080 - ANGLE, "1080 度", f"{far:.6g} 度"),
            _hinge(m, "小歯車が台の軸で回る", a, "z", 10, 10.4), _hinge(m, "大歯車が台の軸で回る", b, "z", 10, 10.4)]


# ---- リンク ---------------------------------------------------------------------
def _loop(m, axis):
    """4 つの軸でできた輪。{"first", "second"（台に付いたリンク 2 つ）, "rod"（間のリンク）} の順に、番号と軸。"""
    name, all_ = "4 つの軸で閉じた輪になる", m.links["joints"]
    if [j["type"] for j in all_] != ["hinge"] * 4 or not all(_along(axis, j) for j in all_):
        raise Unfit(name, f"{axis.upper()} 向きの軸 4 つ", show([[j["type"], *(round(v, 3) for v in j["axis"])] for j in all_]))
    held = {j["b"]: j for j in all_ if j["a"] < 0}
    rods = [i for i in range(len(m.groups)) if i not in held]
    if len(held) != 2 or len(rods) != 1:
        raise Unfit(name, "台に付いたリンク 2 つと、間のリンク 1 つ", f"{len(held)} つと {len(rods)} つ")
    return rods[0], [(i, j, next(k for k in all_ if {k["a"], k["b"]} == {i, rods[0]})) for i, j in held.items()]


def _four(m):
    _, arms = _loop(m, "z")

    def length(a, b):
        return math.dist(_flat(a["at"], "z"), _flat(b["at"], "z"))
    arms.sort(key=lambda a: length(a[1], a[2]))
    (crank, c0, c1), (rocker, r0, r1) = arms
    swing = [q for _, q in m.turns(m.groups[rocker][0], "z")]
    # 余弦定理。クランクと連結棒が一直線になる 2 つの姿勢
    want = math.degrees(math.acos((100**2 + 70**2 - 120**2) / 14000) - math.acos((100**2 + 70**2 - 60**2) / 14000))
    return [("4 つの軸で閉じた輪になる", True, "Z 向きの軸 4 つ", "4 つ"),
            same("長さ（台、クランク、連結棒、揺れ腕）", [100, 30, 90, 70], [length(c0, r0), length(c0, c1), length(c1, r1), length(r0, r1)]),
            same("クランクが 1 回転する", 360.0, max(abs(q) for _, q in m.turns(m.groups[crank][0], "z")), ANGLE),
            same("揺れ腕の振れ幅", want, max(swing) - min(swing), 0.1),     # 刻みの間に端があるので、少しゆるい
            *(_hinge(m, f"{n}の軸が穴に通っている", j, "z", 6, 6.4) for n, j in (("台とクランク", c0), ("クランクと連結棒", c1), ("連結棒と揺れ腕", r1), ("台と揺れ腕", r0)))]


LOWER, UPPER = ((0, 0), (300, 0)), ((80, 200), (280, 200))      # 設計位置の (Y, Z)。車体側、外側


def camber(rise):
    """下アームの外側の軸が rise 上がったときの、ナックルの傾き（度、X まわり。正は上が内側へ倒れる）。2 つの円の交点から出す。"""
    low = math.sqrt(300**2 - rise**2), rise
    a, b = 200.0, math.dist(LOWER[1], UPPER[1])
    gap = math.dist(UPPER[0], low)
    along = (a**2 - b**2 + gap**2) / (2 * gap)
    side = math.sqrt(a**2 - along**2)
    way = [(p - q) / gap for p, q in zip(low, UPPER[0])]
    top = UPPER[0][0] + along * way[0] - side * way[1], UPPER[0][1] + along * way[1] + side * way[0]
    now, was = (math.atan2(p[1] - q[1], p[0] - q[0]) for p, q in ((top, low), (UPPER[1], LOWER[1])))
    return math.degrees(now - was)


def _wishbone(m):
    rod, arms = _loop(m, "x")
    (low, l0, l1), (_, u0, u1) = sorted(arms, key=lambda a: a[1]["at"][2])
    spot = [[round(a - b, 4) for a, b in zip(j["at"][1:], l0["at"][1:])] for j in (l1, u0, u1)]
    wheels = [n for n in m.groups[rod] if m.rounds(n, 400, False, "y")]
    _count("車輪はナックルに付いて動く（外径 400、軸は Y）", 1, len(wheels))
    wheel = m.parts[wheels[0]]
    center = m.rounds(wheels[0], 400, False, "y")[0]["at"]
    rises = [-50, -25, 25, 50]

    def rise(v):
        return m.gone(m.groups[low][0], v, l1["at"])[2]
    return [("4 つの軸で閉じた輪になる", True, "X 向きの軸 4 つ", "4 つ"),
            same("軸の位置（Y、Z）", [list(LOWER[1]), *map(list, UPPER)], spot),
            same("車輪の幅と位置", [100, 380, 100], [wheel["size"][1], center[1] - l0["at"][1], center[2] - l0["at"][2]]),
            same("行程（上下 50 mm）", [-50, 50], sorted([rise(m.low), rise(m.high)])),
            same("動かす寸法が、外側の軸の上下の量", rises, [rise(v) for v in rises]),
            same("キャンバーの変化（-50、-25、25、50 mm）", [camber(v) for v in rises], [m.turn(wheels[0], v, "x") for v in rises], ANGLE),
            *(_hinge(m, f"{n}の軸が穴に通っている", j, "x", 12, 12.4) for n, j in (("下アームの車体側", l0), ("下アームの外側", l1), ("上アームの車体側", u0), ("上アームの外側", u1)))]


# ---- 組立 ----------------------------------------------------------------------
CORNERS = sorted([x, y] for x in (-30, 30) for y in (-20, 20))


def _stack(m):
    """(下の板, 上の板, 軸受, 軸, ボルト, ナット)。形で見分ける。"""
    plates = sorted((n for n, p in m.parts.items() if close([80, 60, 10], p["size"], LENGTH)), key=lambda n: m.parts[n]["min"][2])
    _count("板は 80×60×10 が 2 枚", 2, len(plates))
    shafts = [n for n in m.parts if m.rounds(n, 8, False, "z") and max(m.parts[n]["size"][:2]) < 8 + LENGTH]
    _count("φ8 の軸は 1 本", 1, len(shafts))
    bearings = [n for n in m.parts if m.rounds(n, 22, False, "z")]
    _count("外径 22 の軸受は 1 個", 1, len(bearings))
    left = [n for n in m.parts if n not in (*plates, *shafts, *bearings)]
    bolts = [n for n in left if m.parts[n]["size"][2] > 12]
    nuts = [n for n in left if n not in bolts]
    _count("ボルトとナットは 4 個ずつ", [4, 4], [len(bolts), len(nuts)])
    return *plates, bearings[0], shafts[0], bolts, nuts


def _bolted(m):
    lower, upper, bearing, shaft, bolts, nuts = _stack(m)
    top, mid, floor = _end(m.parts[upper], "z"), _end(m.parts[lower], "z"), m.parts[lower]["min"][2]
    zero = [m.parts[upper]["min"][0] + 40, m.parts[upper]["min"][1] + 30]

    def spots(names):
        return sorted([round(m.parts[n]["min"][i] + m.parts[n]["size"][i] / 2 - zero[i], 4) + 0.0 for i in (0, 1)] for n in names)

    def holes(n, d):
        return [[round(c["at"][0] - zero[0], 4) + 0.0, round(c["at"][1] - zero[1], 4) + 0.0] for c in m.rounds(n, d, True, "z")]
    seat = m.rounds(upper, 22, True, "z")
    heads = [[round(_end(m.parts[n], "z") - top, 2), round(top - m.parts[n]["min"][2], 2)] for n in bolts]
    wide = [max(m.parts[n]["size"][:2]) for n in bolts]
    links = m.links["joints"]
    return [same("板がぴったり重なっている", [0, 0, 0], [m.parts[upper]["min"][0] - m.parts[lower]["min"][0], m.parts[upper]["min"][1] - m.parts[lower]["min"][1], m.parts[upper]["min"][2] - mid]),
            same("ボルト穴 φ6.6（両方の板、各辺から 10）", [CORNERS, CORNERS], [sorted(holes(n, 6.6)) for n in (lower, upper)]),
            same("座（φ22、上の面から深さ 7）", [[0, 0, 7, 0]], [[*holes(upper, 22)[i], c["length"], top - c["at"][2] - c["length"] / 2] for i, c in enumerate(seat)]),
            same("逃がし穴 φ12（両方の板）", [[[0, 0]]] * 2, [holes(n, 12) for n in (lower, upper)]),
            same("軸受の外形と位置（座の底に着く）", [22, 22, 7, [[0, 0]], -7], [*m.parts[bearing]["size"], spots([bearing]), m.parts[bearing]["min"][2] - top]),
            same("軸受の内径（608 は 8）", 8, min((c["d"] for c in m.parts[bearing]["cylinders"] if c["hole"]), default=0.0)),
            same("ボルトの位置", CORNERS, spots(bolts)),
            same("ボルトの頭の高さ 6 と、首下の長さ 30", [[6, 30]] * 4, heads, 0.05),
            ("ボルトの頭の径（M6 は 9.78〜10.22）", all(9.78 - LENGTH <= w <= 10.22 + LENGTH for w in wide), "9.78〜10.22", show(wide)),
            same("ナットの位置（ボルトと同じ）", CORNERS, spots(nuts)),
            ("ナットの高さ（M6 は 4.9〜5.2）と、板の下に着くこと", all(4.9 - LENGTH <= m.parts[n]["size"][2] <= 5.2 + LENGTH and abs(_end(m.parts[n], "z") - floor) <= LENGTH for n in nuts),
             "4.9〜5.2、すき間 0", show([[m.parts[n]["size"][2], floor - _end(m.parts[n], "z")] for n in nuts])),
            ("ナットの二面幅（M6 は 10）", all(9.7 <= min(m.parts[n]["size"][:2]) <= 11.2 for n in nuts), "10（斜めに置くと 11.2 まで）", show([min(m.parts[n]["size"][:2]) for n in nuts])),
            same("軸の長さと位置（上の端は板の上の面から 30）", [60, 30, [[0, 0]]], [m.parts[shaft]["size"][2], _end(m.parts[shaft], "z") - top, spots([shaft])]),
            ("回るのは軸だけ", m.moving == [shaft], "軸", "、".join(m.moving)),
            same("軸が自分の中心で 1 回転する", [True, 0.0, 360.0], [[j["type"] for j in links] == ["hinge"] and _along("z", links[0]), math.dist(links[0]["at"][:2], zero) if links else 999.0,
                                                                  max(abs(q) for _, q in m.turns(shaft, "z"))], ANGLE)]


# ---- 課題 ---------------------------------------------------------------------
MACHINES = [
    Task("E15", "machine", "蝶番の扉",
         "蝶番で開く、動かせる扉。幅がX、厚さがY、高さがZで、-Yが手前。部品は、枠・扉・蝶番の軸の3つだけ。扉の板は幅400、高さ600、厚さ20 mm。枠は、閉じた扉の板のまわりを、"
         "上下左右とも3 mmのすき間をあけて囲む四角い枠で、枠の幅は40 mm、厚さは20 mm。閉じたとき、枠と扉の板の手前の面がそろう。蝶番の軸はφ10でZ方向。軸の中心は、Xは扉の板の-X側の端と同じ所、"
         "Yは扉の板の手前の面からさらに12 mm手前。枠と扉のそれぞれに、軸を通すφ10.4の穴のあいた筒を付ける（筒どうしは高さをずらし、扉の下の端から高さ200〜400 mmの間に置く）。動かす寸法は扉の開き角1つだけで、0度で閉じ、手前へ110度まで開く。",
         _door, count=3, look=_door_look),
    Task("E16", "machine", "引き出し",
         "動かせる引き出し。幅がX、奥行がY、高さがZで、-Yが手前。部品は、外箱と引き出しの2つだけ。外箱は、外形が幅400、奥行450、高さ150 mm、板厚10 mmで、手前の面だけが開いた箱。"
         "引き出しは、外形が幅376、奥行435、高さ120 mm、肉厚8 mmで、上だけが開いた箱。取っ手は付けない。左右のすき間は同じで、底は外箱の底板の上の面に載る。閉じたとき、引き出しの手前の面が外箱の手前の端とそろう。"
         "動かす寸法は引き出した長さ1つだけで、0 mmで閉じ、手前へ300 mmまでまっすぐ出る。",
         _drawer, count=2, look=_drawer_look, holdout=True),
    Task("E17", "machine", "4輪の台車",
         "転がって進む、動かせる4輪の台車。前がX、左右がY、上がZ。部品は、車体1つと車輪4つの5つだけ。車輪は外径100、幅20 mmの円板で、中央にφ12.4の穴。車体は、車輪を支えるφ12の軸4本と一体で、"
         "台の大きさは長さ400、幅200、厚さ20 mm。前後の車軸の間は300 mm、左右の車輪の幅の中央どうしの間は240 mm。4輪とも同じ地面に着き、車体は地面に触れない。"
         "動かす寸法は前（+X）へ進んだ距離1つだけで、0〜500 mm。車輪は、滑らずに転がる分だけ回る。",
         _cart, count=5),
    Task("E18", "machine", "減速比3:1の平歯車",
         "かみ合って回る、減速比3:1の平歯車の対。軸はZ方向で、軸間は80 mm。部品は、台・小歯車・大歯車の3つだけ。歯車はモジュール2、圧力角20度の並歯で、歯幅はどちらも10 mm、高さをそろえる。"
         "中央の穴はどちらもφ10.4で、台と一体のφ10の軸2本に1つずつはまって回る。歯どうしは重ならないように、山と谷を合わせる。動かす寸法は小歯車の回転角1つだけで、0〜1080度（大歯車がちょうど1回転する）を回り続ける。",
         _gears, count=3, look=_gears_look),
    Task("E19", "machine", "四節リンク",
         "クランクを回すと腕が揺れる四節リンク。動く面はXYで、軸はすべてZ方向。部品は、台・クランク・連結棒・揺れ腕の4つだけ。軸の中心どうしの長さは、台の2つの軸の間が100、クランクが30、連結棒が90、揺れ腕が70 mm。"
         "4か所の軸はφ6で、どちらかの部品と一体にし、相手の穴はφ6.4。リンクどうしは高さをずらして、ぶつからないようにする。動かす寸法はクランクの角度1つだけで、0〜360度を回り続ける。",
         _four, count=4),
    Task("E20", "machine", "ダブルウィッシュボーン",
         "前から見た片輪のダブルウィッシュボーン式サスペンション。左右がYで+Yが外側、上がZ、前後がX。回る軸はすべてX方向。部品は、車体側の台・下アーム・上アーム・ナックル・車輪の5つだけ。"
         "設計位置での軸の中心（Y, Z）は、下アームの車体側が(0, 0)、外側が(300, 0)、上アームの車体側が(80, 200)、外側が(280, 200)。ナックルは外側の2つの軸をつなぐ。車輪は外径400、幅100 mmの円柱で、"
         "設計位置での中心が(380, 100)、軸はY方向。ナックルに固定し、回さない。4か所の軸はφ12で、どちらかの部品と一体にし、相手の穴はφ12.4。動かす寸法は、下アームの外側の軸が設計位置から上がった高さ1つだけで、-50〜50 mm。"
         "アームの長さは変わらず、ナックルと車輪の傾きはリンクで決まる。",
         _wishbone, count=5, holdout=True),
    Task("E21", "machine", "ボルト締結と軸受",
         "板2枚をM6で締結し、608軸受でφ8の軸を支える、軸が回る組立。部品は、下の板・上の板・軸受・軸・ボルト4本・ナット4個の12個だけ。板はどちらも幅80（X）、奥行60（Y）、厚さ10 mm（Z）で、ぴったり重ねる。"
         "四隅の、各辺から10 mmの所にφ6.6の穴をあけ、M6の六角穴付きボルト（ISO 4762）を上から通して、下の板の下の面でM6の六角ナット（ISO 4032）で締める。ボルトの長さは、ナットから2 mm以上出る、いちばん短い規格の長さにする。"
         "上の板の中央に、上の面から深さ7 mmのφ22の座をあけ、608の深溝玉軸受を落とし込む。その下は、両方の板にφ12の逃がし穴を通す。軸はφ8、長さ60 mmのまっすぐな丸棒で、軸受の中央をZ方向に通し、上の端は上の板の上の面から30 mm上。"
         "軸受は、内輪と外輪に分けずに1つの部品とし、動かさない。動かす寸法は軸の回転角1つだけで、0〜360度を回り続ける。",
         _bolted, count=12, many=1),
]
