"""動く機械（motion.py）を、関節とモーターで動く物に直す。Core に渡す前の、どの関節をどう動かすかの計画（ADR-030）。

motion.py は「つながりの種類と位置」まで見つける。ここでは、自由度を数えて次を決める。
  - 動かす寸法 1 つにつき、モーターを付ける関節 1 つ
  - つながりだけでは決まらない動き（歯車、カムで押される弁、いつも上を向く握り）を、歯車の拘束か、追従するモーターで決める
力は Core が解く。歯や接触で押す力はここでは作らないので、追従するモーターの所では、力が元の軸へ伝わらない。

長さは mm、角度は度（関節の回転だけ rad）、上は +Z。Core の書き方への直しは core_link.py。
"""

import math

import numpy as np

from . import motion as moves
from .motion import CLOSE, after, back, put

POINTS = 240       # 追従する動きを折れ線にするときの区切りの数（動かす範囲の全体で）
STRAIGHT = 1e-4    # 比例しているとみなすずれ（rad か mm）
SIZE = 100.0       # 階数を数えるときに、長さと角度の大きさをそろえる (mm)


class MachineError(ValueError):
    """関節では表せない機械。理由は利用者に見せる文。"""


def _slide(joint, way):
    return sum(r[3] * a for r, a in zip(way, joint["axis"]))


def _turn(joint, way):
    """軸のまわりの回転 (rad、-π〜π)。"""
    a = joint["axis"]
    sine = ((way[2][1] - way[1][2]) * a[0] + (way[0][2] - way[2][0]) * a[1] + (way[1][0] - way[0][1]) * a[2]) / 2
    return math.atan2(sine, (way[0][0] + way[1][1] + way[2][2] - 1) / 2)


def _cross(p):
    return np.array([[0, -p[2], p[1]], [p[2], 0, -p[0]], [-p[1], p[0], 0]], dtype=float)


def _sides(axis):
    """軸に直交する 2 つの向き。"""
    other = np.eye(3)[int(np.argmin(np.abs(axis)))]
    one = np.cross(axis, other)
    one /= np.linalg.norm(one)
    return np.array([one, np.cross(axis, one)])


class _Freedom:
    """ある姿勢で、まだ決まっていない動きを数える。動きは、組ごとの（原点の速さ / SIZE、角速度）。"""

    def __init__(self, count, ways):
        self.count, self.ways, self.rows = count, ways, []

    def _row(self, joint, speed, turn):
        """「a から見た b」の、速さの成分 speed と角速度の成分 turn の和を 0 にする式。"""
        where = np.array(joint["at"]) if joint["a"] < 0 else np.array(put(self.ways[joint["a"]], joint["at"]))
        row = np.zeros((len(speed), 6 * self.count))
        for k, sign in ((joint["a"], -1), (joint["b"], 1)):
            if k >= 0:
                row[:, 6 * k:6 * k + 3] = sign * speed
                row[:, 6 * k + 3:6 * k + 6] = sign * (turn - speed @ _cross(where / SIZE))
        return row

    def axis(self, joint):
        a = np.array(joint["axis"])
        return a if joint["a"] < 0 else np.array([r[:3] for r in self.ways[joint["a"]]]) @ a

    def along(self, joint):
        """関節の、自由に動ける向きの速さ。"""
        a = self.axis(joint)[None]
        return self._row(joint, a, a * 0) if joint["type"] == "slide" else self._row(joint, a * 0, a)

    def hold(self, joint):
        a, zero = self.axis(joint), np.zeros((3, 3))
        sides = _sides(a)
        if joint["type"] == "slide":
            self.rows += [self._row(joint, sides, sides * 0), self._row(joint, zero, np.eye(3))]
        else:
            self.rows += [self._row(joint, sides, sides * 0), self._row(joint, sides * 0, sides)]
            self.rows.append(self._row(joint, a[None], -a[None] * joint.get("pitch", 0) / (2 * math.pi * SIZE)))

    def left(self):
        """決まっていない動き（列ごとに 1 つ）。"""
        _, size, v = np.linalg.svd(np.vstack(self.rows), full_matrices=True)
        return v[int((size > 1e-7 * size[0]).sum()):].T


def plan(assembly, params, edits=()):
    """{"groups", "joints", "drivers": [{…, "joint", "by": 動き}], "gears": [{"a", "b", "ratio"}], "follows": [{"joint", "by": [(動かす寸法の番号, 動き)]}],
    "springs": [{"name", "at", "axis", "ends": [下の端が付く組, 上の端が付く組]}]}。

    動く機械でなければ None。関節では表せなければ MachineError。
    joint、a、b は joints の番号。動きは、傾き（動かす寸法 1 あたり）か、[[動かす寸法, 関節の位置], …]。
    gears の ratio は、b の回転 ÷ a の回転（負は逆回り）。
    springs は伸び縮みするばね。at は真ん中で、-1 は動かない側。伸び縮みしない物は入れない（どれかの組に入るか、動かない部品になる）。
    """
    ready = moves.ready(assembly, params)
    if not ready:
        return None
    data, params, motion = ready
    names, shift = moves.tracks(data, params, motion, edits)
    found = moves.joints(data, params, motion, edits)
    if found["loose"] or any(n in names for n in motion["free"]):
        lone = found["loose"] or [n for n in motion["free"] if n in names]
        raise MachineError("どこともつながらずに動く部品（" + "、".join(lone[:4]) + "）があるので、関節にできません")
    groups, links, drivers = found["groups"], found["joints"], motion["drivers"]
    if not groups:
        raise MachineError("動く部品が残っていません")

    springs = []
    for s in found["springs"]:
        ends, (low, high) = [e["to"][:1] for e in s["ends"]], (e["at"] for e in s["ends"])
        if not all(ends):
            raise MachineError(f"ばね（{s['name']}）の端が、どの部品とも一緒に動かないので、関節にできません")
        both = [i for i in s["ends"][0]["to"] if i in s["ends"][1]["to"]]
        if both == [-1]:
            continue  # 動かない側に置いたままのばね
        length = math.dist(low, high)
        springs.append({"name": s["name"], "at": [(a + b) / 2 for a, b in zip(low, high)], "axis": [(b - a) / length for a, b in zip(low, high)], "ends": [both[0]] * 2 if both else [e[0] for e in ends]})

    def rel(joint, now):
        ways = [moves.STILL if k < 0 else now.get(groups[k][0], moves.STILL) for k in (joint["a"], joint["b"])]
        return after(back(ways[0]), ways[1])

    # 動かす寸法を 1 つずつ端から端まで動かし、関節ごとの位置を出す
    sweeps = []
    for d in drivers:
        values = [d["min"] + (d["max"] - d["min"]) * i / POINTS for i in range(POINTS + 1)]
        first = next(i for i in range(POINTS + 1) if values[i] >= d["value"] - 1e-9)
        # 今の値から両側へたどると、回転が何周しても数えられる
        sweeps.append((values, first, [shift({d["name"]: v}) for v in values]))
    for j in links:
        if j["type"] == "screw":
            far = max((rel(j, now) for _, _, all_ in sweeps for now in all_), key=lambda w: abs(math.sin(_turn(j, w))))
            j["pitch"] = 2 * math.pi * sum((a - b) * c for a, b, c in zip(put(far, j["at"]), j["at"], j["axis"])) / _turn(j, far)

    def track(joint, k):
        """動かす寸法 k だけを変えたときの関節の動き。動かなければ None、比例すれば傾き、ほかは折れ線。"""
        values, first, all_ = sweeps[k]
        raw = [(_slide if joint["type"] == "slide" else _turn)(joint, rel(joint, now)) for now in all_]
        if joint["type"] != "slide":
            for run in (range(first, POINTS + 1), range(first - 1, -1, -1)):
                last = 0.0
                for i in run:
                    raw[i] += 2 * math.pi * round((last - raw[i]) / (2 * math.pi))
                    last = raw[i]
        if max(map(abs, raw)) < STRAIGHT:
            return None
        now = drivers[k]["value"]
        far = max(range(POINTS + 1), key=lambda i: abs(values[i] - now))
        slope = raw[far] / (values[far] - now)
        if all(abs(q - slope * (v - now)) < STRAIGHT for v, q in zip(values, raw)):
            return slope
        return [[v, q] for v, q in zip(values, raw)]

    table = [[track(j, k) for k in range(len(drivers))] for j in links]
    motors, used = [], set()
    for k, d in enumerate(drivers):
        def score(i, k=k):
            by = table[i][k]
            straight = not isinstance(by, list)
            return (not straight, links[i]["a"] >= 0, abs(abs(by) - (math.radians(1) if links[i]["type"] == "hinge" else 1)) > 1e-6 if straight else True, i)

        def drives(i, k=k, d=d):
            by = table[i][k]
            if links[i]["type"] == "screw" or i in used or by is None or any(table[i][n] is not None for n in range(len(drivers)) if n != k):
                return False
            steps = [b[1] - a[1] for a, b in zip(by, by[1:])] if isinstance(by, list) else [by]
            return min(steps) > 0 or max(steps) < 0  # 行って戻る関節を押しても、どこにいるか決まらない
        can = sorted(filter(drives, range(len(links))), key=score)
        if not can:
            raise MachineError(f"「{d['title']}」で直接動く軸や直動が無いので、モーターを付けられません")
        used.add(can[0])
        motors.append({**d, "joint": can[0], "by": table[can[0]][k]})

    # 特別な姿勢（上死点など）では自由度を数え間違えるので、半端な姿勢で数える
    some = [d["min"] + (d["max"] - d["min"]) * ((0.2371 + 0.1733 * k) % 1) for k, d in enumerate(drivers)]
    odd = shift({d["name"]: v for d, v in zip(drivers, some)})
    free = _Freedom(len(groups), [odd.get(g[0], moves.STILL) for g in groups])
    for j in links:
        free.hold(j)
    free.rows += [free.along(links[i]) for i in used]
    gears, follows = [], []
    while (left := free.left()).shape[1]:
        can = [i for i, j in enumerate(links) if j["type"] != "screw" and np.abs(free.along(j) @ left).max() > 1e-6]
        if not can:
            lone = sorted({groups[k // 6][0] for k in np.flatnonzero(np.abs(left).max(axis=1) > 1e-6)})
            raise MachineError("動きが 1 つに決まらない部品（" + "、".join(lone[:4]) + "）があるので、関節にできません")
        i = min(can, key=lambda i: (links[i]["a"] >= 0, any(isinstance(by, list) for by in table[i]), i))
        free.rows.append(free.along(links[i]))
        by = [(k, t) for k, t in enumerate(table[i]) if t is not None]
        if len(by) > 1:  # 2 つの寸法の足し算になっているか
            off = (_slide if links[i]["type"] == "slide" else _turn)(links[i], rel(links[i], odd)) - sum(_at(t, drivers[k], some[k]) for k, t in by)
            if links[i]["type"] != "slide":
                off -= 2 * math.pi * round(off / (2 * math.pi))
            if abs(off) > 0.01:
                raise MachineError(f"{groups[links[i]['b']][0]} の動きが、複数の動かす寸法の組み合わせで決まるので、関節にできません")
        gear = _gear(links, motors, i, by)
        if gear:
            gears.append(gear)
        else:
            follows.append({"joint": i, "by": by})
    return {"groups": groups, "joints": links, "drivers": motors, "gears": gears, "follows": follows, "springs": springs}


def _at(by, driver, value):
    if not isinstance(by, list):
        return by * (value - driver["value"])
    return float(np.interp(value, [v for v, _ in by], [q for _, q in by]))


def _gear(links, motors, i, by):
    """動かない軸どうしの、平行な 2 本の回転なら、歯車の拘束にできる（力も伝わる）。"""
    if len(by) != 1 or isinstance(by[0][1], list):
        return None
    k, slope = by[0]
    one, two = links[motors[k]["joint"]], links[i]
    if one["type"] != "hinge" or two["type"] != "hinge" or one["a"] >= 0 or two["a"] >= 0 or isinstance(motors[k]["by"], list):
        return None
    same = sum(a * b for a, b in zip(one["axis"], two["axis"]))
    gap = np.subtract(two["at"], one["at"])
    gap = gap - np.dot(gap, one["axis"]) * np.array(one["axis"])
    if abs(abs(same) - 1) > 1e-6 or np.linalg.norm(gap) < CLOSE * 100:
        return None
    return {"a": motors[k]["joint"], "b": i, "ratio": slope / motors[k]["by"] * (1 if same > 0 else -1)}
