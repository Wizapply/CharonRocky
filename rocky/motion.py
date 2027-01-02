"""動く機械。組立図（assembly.py）の置き場所の式に「動かす寸法」を通し、それを変えたときの全部の部品の位置を出す。

関節を解く計算はしない。位置は式でぴったり決まるので、コンロッドのような輪になったつながりも、歯車の比もずれない。
どこがどう動くか（回転、直動）は、式から出した位置を見て見つける（joints）。AI の申告には頼らない。

ばねは、置き場所に長さ（length）も持つ。高さ 1 の物を軸の向きに length 倍した動きとして、ほかの部品と同じ式の仕組みで扱う。

長さは mm、角度は度、上は +Z。動き（way）は 3 行 4 列。
"""

import ast
import math

from . import catalog
from . import plan as plans
from .solid import AXES, _fresh

MAX_DRIVERS = 6
SAMPLES = 24    # 式が途中で計算できなくならないかを見る数
POSES = 9       # 重なりを測る姿勢の数（全部の動かす寸法を合わせて）。90° の倍数だけにならない数にする
CLOSE = 0.01    # mm
STILL = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]


# ---- 動きの計算 ----------------------------------------------------------------
def after(a, b):
    """b の後に a。"""
    return [[sum(a[r][k] * b[k][c] for k in range(3)) + (a[r][3] if c == 3 else 0) for c in range(4)] for r in range(3)]


def back(a):
    """回して動かすだけの way の逆。"""
    return [[a[0][r], a[1][r], a[2][r], -sum(a[k][r] * a[k][3] for k in range(3))] for r in range(3)]


def inverse(a):
    """伸び縮みも含む way の逆。"""
    (p, q, r), (s, t, u), (v, w, x) = (row[:3] for row in a)
    size = p * (t * x - u * w) - q * (s * x - u * v) + r * (s * w - t * v)
    m = [[(t * x - u * w) / size, (r * w - q * x) / size, (q * u - r * t) / size],
         [(u * v - s * x) / size, (p * x - r * v) / size, (r * s - p * u) / size],
         [(s * w - t * v) / size, (q * v - p * w) / size, (p * t - q * s) / size]]
    return [[*m[k], -sum(m[k][c] * a[c][3] for c in range(3))] for k in range(3)]


def spot(at, rot):
    """部品の置き場所。x、y、z の順に、動かない軸のまわりに回してから at へ移す。"""
    (a, b, c), s, k = map(math.radians, rot), math.sin, math.cos
    return [[k(c) * k(b), k(c) * s(b) * s(a) - s(c) * k(a), k(c) * s(b) * k(a) + s(c) * s(a), at[0]],
            [s(c) * k(b), s(c) * s(b) * s(a) + k(c) * k(a), s(c) * s(b) * k(a) - k(c) * s(a), at[1]],
            [-s(b), k(b) * s(a), k(b) * k(a), at[2]]]


def about(at, linear):
    """at を動かさずに linear（3×3）を掛ける way。"""
    return [[*linear[r], at[r] - sum(linear[r][k] * at[k] for k in range(3))] for r in range(3)]


def put(way, p):
    return [sum(way[r][k] * p[k] for k in range(3)) + way[r][3] for r in range(3)]


def near(a, b, slack=1e-6):
    return all(abs(a[r][c] - b[r][c]) < (CLOSE if c == 3 else slack) for r in range(3) for c in range(4))


# ---- 組立図の motion ---------------------------------------------------------------
def _need(ok, message):
    if not ok:
        raise plans.PlanError(message)


def stand(one, calculate):
    """置き場所の way。ばね（length がある）は、高さ 1 の物を length に伸ばして置く。"""
    way = spot([calculate(v) for v in one["at"]], [calculate(v) for v in one.get("rot", [0, 0, 0])])
    if "length" not in one:
        return way
    long = calculate(one["length"])
    return [[a, b, c * long, d] for a, b, c, d in way]


def spots(data, params):
    """{置いた部品: way}。"""
    return {at["name"]: stand(at, lambda v: plans.calculate(v, params)) for u in data["units"] for at in u["place"]}


def springs(data, params):
    """{置いたばね: {"unit", "wire_d", "outer_d", "coils", "free", "length"}}。計算した値。"""
    return {at["name"]: {"unit": u["name"], **{k: plans.calculate(u["spring"][k], params) for k in ("wire_d", "outer_d", "coils", "free")}, "length": plans.calculate(at["length"], params)}
            for u in data["units"] if u.get("spring") for at in u["place"]}


def fit(name, s, when=""):
    """ばねの長さが、密着長より長く、自由長より短いか。だめなら PlanError。"""
    try:
        catalog.spring_need(s["wire_d"], s["outer_d"], s["length"], s["coils"])
    except ValueError as e:
        raise plans.PlanError(f"{name}{when}: {e}") from e
    _need(s["length"] <= s["free"] + 1e-6, f"{name}{when}: ばねの長さ {s['length']:.4g} mm が、自由長 {s['free']:.4g} mm より長くなります。圧縮ばねは、自由長より伸びません（free を長くするか、端の位置を見直してください）")


def lengths(data, params, motion):
    """{置いたばね: (最も短い長さ, 最も長い長さ)}。"""
    found = [springs(data, params)]
    for d in motion["drivers"] if motion and found[0] else []:
        found += [springs(data, {**params, d["name"]: v}) for v in [*_steps(d, SAMPLES), d["max"]]]
    return {n: (min(f[n]["length"] for f in found), max(f[n]["length"] for f in found)) for n in found[0]}


def _steps(d, count):
    """min から max までを等しく分けた値。くり返す物は、始めと同じになる終わりを除く。"""
    return [d["min"] + (d["max"] - d["min"]) * i / (count if d["loop"] else count - 1) for i in range(count)]


def read(data, params):
    """組立図の motion を検査し、使う形で返す。無ければ None。だめなら PlanError。"""
    raw = data.get("motion")
    if raw is None:
        return None
    _need(isinstance(raw, dict) and not set(raw) - {"drivers", "free"} and isinstance(raw.get("drivers"), list) and 1 <= len(raw["drivers"]) <= MAX_DRIVERS,
          'motion は {"drivers": [{"param": "動かす寸法", "title": "名前", "min": 数, "max": 数, "loop": true か false}]} にしてください（' + f"{MAX_DRIVERS} 個まで）")
    drivers = []
    for d in raw["drivers"]:
        _need(isinstance(d, dict) and isinstance(d.get("param"), str) and d["param"] in params, "motion の param は、params にある寸法の名前にしてください")
        name = d["param"]
        _need(name not in [k["name"] for k in drivers], f"motion に {name} が 2 回出てきます")
        try:
            low, high = (plans.calculate(d.get(k), params) for k in ("min", "max"))
        except plans.PlanError as e:
            raise plans.PlanError(f"motion の {name}: min と max は数にしてください（{e}）") from e
        _need(low < high, f"motion の {name}: min は max より小さくしてください")
        _need(low - 1e-9 <= params[name] <= high + 1e-9, f"motion の {name}: params の値（{params[name]:g}）を、min〜max（{low:g}〜{high:g}）の中にしてください")
        drivers.append({"name": name, "title": str(d.get("title") or name)[:60], "min": low, "max": high, "loop": d.get("loop") is True, "value": params[name],
                        "unit": "mm" if d.get("unit") == "mm" else "°"})
    places, was = spots(data, params), {u["name"]: [list(u["spring"].values())] if u.get("spring") else u["box"] for u in data["units"]}
    for d in drivers:
        for name, box in was.items():
            _need(not any(isinstance(v, str) and d["name"] in _names(v) for pair in box for v in pair), f"{name} の box か spring に、動かす寸法 {d['name']} を使えません（形は変わらず、置き場所と、ばねの length だけが変わる）")
        ends, moves = [], False
        for value in [*_steps(d, SAMPLES), d["max"]]:
            try:
                now = spots(data, {**params, d["name"]: value})
            except plans.PlanError as e:
                raise plans.PlanError(f"{d['title']}（{d['name']}）が {value:g} のとき、置き場所を計算できません: {e}") from e
            for n, s in springs(data, {**params, d["name"]: value}).items():
                fit(n, s, f"（{d['title']} が {value:g} のとき）")
            moves = moves or any(not near(now[n], places[n]) for n in places)
            ends = [ends[0] if ends else now, now]
        _need(moves, f"動かす寸法 {d['name']} を変えても、どの部品も動きません。place の at か rot の式に入れてください")
        if d["loop"]:
            off = [n for n in places if not near(ends[0][n], ends[1][n], 1e-4)]
            _need(not off, f"{d['title']}（{d['name']}）は loop なのに、{d['min']:g} と {d['max']:g} で位置が違います: " + "、".join(off[:6])
                  + "。遅く回る部品も元へ戻る範囲にするか、loop を false にしてください")
    free = raw.get("free", [])
    _need(isinstance(free, list) and all(isinstance(n, str) for n in free), 'motion の free は、["部品"] の並びにしてください')
    return {"drivers": drivers, "free": free}


def _names(formula):
    return {n.id for n in ast.walk(ast.parse(formula.strip(), mode="eval")) if isinstance(n, ast.Name)}


def _shifts(data, params, values):
    """今の位置からの動き {部品: way}。動かない部品は入れない。"""
    old, new = spots(data, params), spots(data, {**params, **values})
    bent = springs(data, params)
    return {n: after(new[n], (inverse if n in bent else back)(old[n])) for n in old if not near(new[n], old[n], 1e-9)}


def poses(data, params, motion):
    """重なりを測る姿勢。[(説明, {部品: way})]。"""
    each = max(4, math.ceil(POSES / len(motion["drivers"])))
    return [(f"{d['title']} {value:.4g}{d['unit']}", _shifts(data, params, {d["name"]: value})) for d in motion["drivers"] for value in _steps(d, each)]


# ---- つながりを見つける ------------------------------------------------------------
def _relation(ways):
    """ways（相手から見た動き。今の姿勢が STILL）が、1 つの軸のまわりの回転か、1 つの向きへの直動か。{"type", "at", "axis"} か None。"""
    def angle(w):
        return math.acos(max(-1.0, min(1.0, (w[0][0] + w[1][1] + w[2][2] - 1) / 2)))
    # 180° に近いと、回転の軸が数値で決まりにくい
    most = max(ways, key=lambda w: math.sin(angle(w)))
    if all(angle(w) < 1e-6 for w in ways):
        far = max(ways, key=lambda w: math.hypot(*(r[3] for r in w)))
        length = math.hypot(*(r[3] for r in far))
        if length < CLOSE:
            return None
        axis = [r[3] / length for r in far]
        for w in ways:
            along = sum(r[3] * a for r, a in zip(w, axis))
            if math.dist([r[3] for r in w], [along * a for a in axis]) > CLOSE:
                return None
        return {"type": "slide", "at": [0.0, 0.0, 0.0], "axis": axis}
    turn = angle(most)
    if math.sin(turn) < 1e-4:
        return None
    axis = [(most[a][b] - most[b][a]) / (2 * math.sin(turn)) for a, b in ((2, 1), (0, 2), (1, 0))]
    size = math.hypot(*axis)
    axis = [v / size for v in axis]
    move = [r[3] for r in most]
    along = sum(m * a for m, a in zip(move, axis))
    flat = [m - along * a for m, a in zip(move, axis)]
    side = [axis[1] * flat[2] - axis[2] * flat[1], axis[2] * flat[0] - axis[0] * flat[2], axis[0] * flat[1] - axis[1] * flat[0]]
    at = [f / 2 + s / (2 * math.tan(turn / 2)) for f, s in zip(flat, side)]
    screw = False
    for w in ways:
        if math.dist([sum(w[r][k] * axis[k] for k in range(3)) for r in range(3)], axis) > 1e-5:
            return None
        gone = [a - b for a, b in zip(put(w, at), at)]
        run = sum(g * a for g, a in zip(gone, axis))
        if math.dist(gone, [run * a for a in axis]) > CLOSE:
            return None
        screw = screw or abs(run) > CLOSE
    return {"type": "screw" if screw else "hinge", "at": at, "axis": axis}


def tracks(data, params, motion, edits=()):
    """([動くことのある部品], 動かす寸法の値 → {部品: 今の位置からの動き})。手で加えた編集の後の部品で答える。"""
    moving, places, was = {d["name"] for d in motion["drivers"]}, {at["name"]: at for u in data["units"] for at in u["place"]}, {d["name"]: d["value"] for d in motion["drivers"]}
    trees = {n: [[_tree(v, params, moving) for v in at.get(k, [0, 0, 0])] for k in ("at", "rot")] + ([[_tree(at["length"], params, moving)]] if "length" in at else []) for n, at in places.items()}
    trees = {n: dict(zip(("at", "rot", "length"), [*two[:2], *(one[0] for one in two[2:])])) for n, two in trees.items() if any(not isinstance(v, float) for one in two for v in one)}

    def now(n, values):
        return stand(trees[n], lambda v: _value(v, values))
    homes = {n: (inverse if "length" in trees[n] else back)(now(n, was)) for n in trees}
    made = {n: (source, way, undo(way)) for n, (source, way) in follow(edits, places).items() if source in trees}

    def shift(values):
        values = {**was, **values}
        gone = {n: after(now(n, values), homes[n]) for n in trees}
        return {n: after(after(way, gone[source]), unway) for n, (source, way, unway) in made.items()}
    return list(made), shift


def undo(way):
    """回す・動かす・裏返す・同じ倍率で伸ばす way の逆。"""
    k = sum(way[0][c] ** 2 for c in range(3))
    turned = [[way[c][r] / k for c in range(3)] for r in range(3)]
    return [[*turned[r], -sum(turned[r][c] * way[c][3] for c in range(3))] for r in range(3)]


def joints(data, params, motion, edits=()):
    """{"groups": [[一緒に動く部品]], "joints": [{"type", "a", "b", "at", "axis"}], "loose": [どこともつながらずに動く部品], "springs": ばね}。

    a と b は groups の番号で、-1 は動かない側。at と axis は、今の姿勢での図面の座標。
    ばねは groups に入れず、{"name", "ends": [{"at", "to": [端と一緒に動く組の番号。向きも合う物が先]}]（下、上）} で返す。
    """
    made, shift = tracks(data, params, motion, edits)
    tries = []
    for i in range(7):  # 動かす寸法をばらばらに変えた姿勢
        tries.append(shift({d["name"]: d["min"] + (d["max"] - d["min"]) * ((0.137 + 0.161 * i + 0.291 * k * (i + 1)) % 1) for k, d in enumerate(motion["drivers"])}))
    bent = _bent(data, params, edits)
    names = [n for n in made if n not in bent and any(not near(t[n], STILL, 1e-9) for t in tries)]
    groups, ways = [], []
    for n in names:
        mine = [t[n] for t in tries]
        for g, w in zip(groups, ways):
            if all(near(a, b) for a, b in zip(mine, w)):
                g.append(n)
                break
        else:
            groups.append([n])
            ways.append(mine)
    found, held = [], set()
    for i, w in enumerate(ways):
        if link := _relation(w):
            found.append({**link, "a": -1, "b": i})
            held.add(i)
    for i, w in enumerate(ways):
        for k in range(len(ways)):
            # どちらかが、動かない側に軸で支えられていない組だけを見る（平行な 2 本の軸のように、支えられた物どうしは要らない）
            if k > i and not (i in held and k in held) and (link := _relation([after(back(a), b) for a, b in zip(w, ways[k])])):
                found.append({**link, "a": i, "b": k})
    linked = {j[k] for j in found for k in ("a", "b")}
    return {"groups": groups, "joints": found, "loose": [g[0] for i, g in enumerate(groups) if i not in linked and not set(g) & set(motion["free"])],
            "springs": [{"name": n, "ends": _ends(way, [t.get(n, STILL) for t in tries], ways)} for n, way in bent.items()]}


def _bent(data, params, edits):
    """{ばね: 今の置き場所の way（手の編集の後）}。"""
    flex, at = springs(data, params), spots(data, params)
    return {n: after(way, at[source]) for n, (source, way) in follow(edits, at).items() if source in flex}


def _ends(home, mine, ways):
    """ばねの下と上の端が、どの組と一緒に動くか。home は今の置き場所、mine はばねの、ways は組ごとの、姿勢ごとの動き。"""
    ends, count = [put(home, [0, 0, z]) for z in (0, 1)], len(mine)
    found, length = [], math.dist(*ends)
    along = [(b - a) / length for a, b in zip(*ends)]
    for p in ends:
        can = []
        for i, w in [(-1, [STILL] * count), *enumerate(ways)]:
            if all(math.dist(put(a, p), put(b, p)) < CLOSE for a, b in zip(mine, w)):
                tilt = 0
                for a, b in zip(mine, w):
                    low, high = (put(a, e) for e in ends)
                    tilt = max(tilt, math.dist([sum(b[r][k] * along[k] for k in range(3)) for r in range(3)], [(y - x) / math.dist(low, high) for x, y in zip(low, high)]))
                can.append((tilt > 1e-3, i))
        found.append({"at": p, "to": [i for _, i in sorted(can)]})
    return found


def rings(data, params, motion, names, links=None):
    """ばねの端が部品に触れているかを測る輪 [{"part", "end", "at", "axis", "r", "with": [部品]}]。端と一緒に動く部品だけを相手にする。"""
    flex, out = springs(data, params), []
    links = links or (joints(data, params, motion) if motion else {"groups": [], "springs": [{"name": n, "ends": _ends(w, [STILL], [])} for n, w in _bent(data, params, ()).items()]})
    moving = {n for g in links["groups"] for n in g} | set(flex)
    for s in links["springs"]:
        low, high = (e["at"] for e in s["ends"])
        for end, which in zip(s["ends"], ("下", "上")):
            out.append({"part": s["name"], "end": which, "at": end["at"], "axis": [(b - a) / math.dist(low, high) for a, b in zip(low, high)], "r": (flex[s["name"]]["outer_d"] - flex[s["name"]]["wire_d"]) / 2,
                        "with": [n for i in end["to"] for n in (links["groups"][i] if i >= 0 else [k for k in names if k not in moving])]})
    return out


# ---- 画面へ渡す --------------------------------------------------------------------
_MARKS = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.Pow: "**"}


def _tree(formula, params, moving):
    """式を、画面で計算できる形にする。数、動かす寸法の名前、[計算, 値, …]。動かす寸法を含まない所は、先に計算しておく。"""
    def walk(node):
        if not any(isinstance(n, ast.Name) and n.id in moving for n in ast.walk(node)):
            return float(plans.calculate(ast.unparse(node), params))
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.UnaryOp):
            return ["*", -1 if isinstance(node.op, ast.USub) else 1, walk(node.operand)]
        if isinstance(node, ast.BinOp):
            return [_MARKS[type(node.op)], walk(node.left), walk(node.right)]
        return [node.func.id, walk(node.args[0])]
    return walk(ast.parse(formula.strip(), mode="eval").body) if isinstance(formula, str) else float(formula)


def _value(tree, values):
    """_tree で作った物の値。"""
    if not isinstance(tree, list):
        return values[tree] if isinstance(tree, str) else tree
    a = [_value(v, values) for v in tree[1:]]
    if len(a) == 1:
        return plans.CALLS[tree[0]](a[0])
    return a[0] + a[1] if tree[0] == "+" else a[0] - a[1] if tree[0] == "-" else a[0] * a[1] if tree[0] == "*" else a[0] / a[1] if tree[0] == "/" else a[0] ** a[1]


def _way_of(e, times=1):
    """命令（solid.py）の動き。"""
    op, axis = e["op"], AXES.get(e.get("axis"))
    if op in ("move", "copy"):
        return [[*STILL[r][:3], e["by"][r] * times] for r in range(3)]
    if op == "scale":
        return about(e["at"], [[e["by"] * (r == c) for c in range(3)] for r in range(3)])
    if op == "mirror":
        return about(e["at"], [[(r == c) - 2 * axis[r] * axis[c] for c in range(3)] for r in range(3)])
    return about(e["at"], [row[:3] for row in spot([0, 0, 0], [v * e["angle"] * times for v in axis])])


def follow(edits, names):
    """手で加えた編集の後の、{部品: (もとの部品, もとからの way)}。solid.py の apply_one と同じ名前の付け方をたどる。"""
    parts, groups, blocks = {n: (n, STILL) for n in names}, {}, {}

    def moved(one, way):
        return one and (one[0], after(way, one[1]))

    def lay(name, block, ones, new):
        placed = []
        for member, one in zip(blocks[block][1], ones, strict=True):
            n = _fresh(f"{name}_{member}", parts.keys() | groups.keys() | set(new))
            parts[n] = one
            placed.append(n)
        groups[name] = {"block": block, "parts": placed}
    for e in edits:
        try:
            op, given = e["op"], e.get("of", [])
            of = [given] if isinstance(given, str) else given
            inner = [k for n in of for k in (groups[n]["parts"] if n in groups else [n])]
            if op == "block":
                blocks[e["name"]] = e["at"], inner, [parts[n] for n in inner]
                for n in of:
                    groups.pop(n, None)
                groups[_fresh(f"{e['name'][:37]}_1", parts.keys() | groups.keys())] = {"block": e["name"], "parts": inner}
            elif op == "place":
                at, _, ones = blocks[e["block"]]
                way = after(_way_of({**e, "op": "rotate"}), [[*STILL[r][:3], e["at"][r] - at[r]] for r in range(3)])
                lay(e["name"], e["block"], [moved(one, way) for one in ones], [e["name"]])
            elif op == "explode":
                for n in of:
                    del groups[n]
            elif "of" not in e:
                parts.update(dict.fromkeys([e["name"]] if "name" in e else e["names"]))
            elif op in ("move", "rotate", "scale") or op == "mirror" and not e["names"]:
                for n in inner:
                    parts[n] = moved(parts[n], _way_of(e))
            elif op in ("copy", "polar", "mirror"):
                for i, n in enumerate(e["names"]):
                    source, way = of[i % len(of)], _way_of(e, i // len(of) + 1)
                    if source in groups:
                        lay(n, groups[source]["block"], [moved(parts[k], way) for k in groups[source]["parts"]], e["names"])
                    else:
                        parts[n] = moved(parts[source], way)
            elif op in ("union", "intersect", "delete") or op == "subtract" and not e["keep"]:
                for n in of[1:] if op in ("union", "intersect") else e["by"] if op == "subtract" else inner:
                    del parts[n]
                for n in of if op == "delete" else []:
                    groups.pop(n, None)
            elif op == "rename":
                parts, groups = ({e["name"] if k == e["of"] else k: v for k, v in d.items()} for d in (parts, groups))
        except (KeyError, ValueError):  # 当てられない命令。図面もここで止まっている
            break
    return {n: one for n, one in parts.items() if one}


def ready(assembly, params):
    """(組立図, 計算した寸法, 検査した motion)。動く機械でなければ None。"""
    from .assembly import read as read_assembly
    if not assembly or not assembly["data"].get("motion"):
        return None
    data = {**assembly["data"], "params": {n: {**p, "value": params.get(n, p["value"])} for n, p in assembly["data"]["params"].items()}}
    try:
        made = read_assembly(data)
    except plans.PlanError:  # 寸法を変えて、動かせなくなった
        return None
    return data, made["params"], {**made["motion"], "contacts": made["contacts"]}


def public(assembly, params, edits=()):
    """画面が動かすのに要る物。動く機械でなければ None。

    {"drivers", "parts": {部品: {"at", "rot", "length"（ばねだけ）, "before"}}, "springs": [ばね], "allowed": [[[部品], [部品]]]（重なってよい組）, "joints": [{"type", "parts", "to", "at", "axis"}]}。
    """
    found = ready(assembly, params)
    if not found:
        return None
    data, params, motion = found
    moving, places = {d["name"] for d in motion["drivers"]}, {at["name"]: at for u in data["units"] for at in u["place"]}
    out = {}
    for name, (source, way) in follow(edits, places).items():
        at, rot = ([_tree(v, params, moving) for v in places[source].get(k, [0, 0, 0])] for k in ("at", "rot"))
        long = [_tree(places[source]["length"], params, moving)] if "length" in places[source] else []
        if all(isinstance(v, float) for v in at + rot + long):
            continue
        out[name] = {"at": at, "rot": rot, **({"length": long[0]} if long else {}), **({} if way == STILL else {"before": [v for row in way for v in row]})}
    links = joints(data, params, motion, edits)
    units = {u["name"]: [p["name"] for p in u["place"]] for u in data["units"]}
    return {"drivers": motion["drivers"], "parts": out, "allowed": [[units.get(n, [n]) for n in pair[:2]] for pair in motion["contacts"]], "groups": links["groups"], "loose": links["loose"], "springs": [s["name"] for s in links["springs"]],
            "joints": [{**j, "at": [round(v, 4) for v in j["at"]], "axis": [round(v, 6) for v in j["axis"]]} for j in links["joints"]]}
