"""画面で手を動かして作る、ソリッドの命令（AutoCAD の BOX、SUBTRACT、FILLETEDGE などに当たる）。

設計は、この命令の並び（edits）をもとの形に順に当てた物。命令は JSON で、長さは mm、角度は度、上は +Z。
check_edits は build123d を読み込まない（画面の依頼を受けた所で確かめる）。形を作るのは隔離の中だけ。
辺と面は番号ではなく、その上の点で指す。前の命令を直して形が変わったら、選んだときの外形（in）に対する割合でも探す。
どちらの近くにも無ければ、黙って別の辺に当てずに失敗させる。

ブロックは、いくつかの部品をまとめて名前を付けた物（定義）。block で作ると、もとの部品が 1 つ目の配置になる。place と複写で
同じ物をいくつでも置ける。配置は 1 つの物として、その名前で動かす。中の部品に触るには explode で分ける。
"""

import math
import re

from . import catalog

MAX_EDITS = 500
MAX_PARTS = 256
MAX_BLOCKS = 100
MAX_LENGTH = 100_000  # mm
IMPORTS = {}  # 取り込んだ形 {sha: 形}。隔離の中で、親から受け取った物だけが入る（code_worker.py）
NAME = re.compile(r"^[^\W\d][\w-]{0,39}$")
AXES = {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}
TITLES = {"box": "直方体", "cylinder": "円柱", "cone": "円錐", "sphere": "球", "torus": "輪", "wedge": "くさび", "extrude": "押し出し",
          "revolve": "回転体", "insert": "標準部品", "move": "移動", "copy": "複写", "rotate": "回転", "mirror": "鏡像", "polar": "円形状に複写",
          "scale": "拡大・縮小", "union": "和", "subtract": "差", "intersect": "交差", "fillet": "フィレット", "chamfer": "面取り",
          "press": "押し引き", "shell": "シェル", "delete": "削除", "rename": "名前の変更", "material": "材質",
          "import": "STEP の取り込み", "block": "ブロック化", "place": "ブロックの配置", "explode": "ブロックの分解"}
WHOLE = {"move", "copy", "rotate", "mirror", "polar", "scale", "delete", "rename", "material", "block", "explode"}  # ブロックの配置をそのまま指定できる命令


class EditError(Exception):
    """命令を当てられない理由。index は何番目の命令か（0 から）。"""

    def __init__(self, text, index=None):
        super().__init__(text)
        self.index = index


# ---- 命令の検査 ----------------------------------------------------------------
def _number(v, low=-MAX_LENGTH, high=MAX_LENGTH):
    return type(v) in (int, float) and math.isfinite(v) and low <= v <= high


def _vector(v):
    return isinstance(v, list) and len(v) == 3 and all(map(_number, v))


def _names(v, low=1):
    return isinstance(v, list) and low <= len(v) <= MAX_PARTS and all(isinstance(n, str) and NAME.match(n) for n in v) and len(set(v)) == len(v)


_TYPES = {
    "name": (lambda v: isinstance(v, str) and bool(NAME.match(v)), "文字で始まる 40 字までの名前"),
    "names": (_names, "部品の名前の並び"),
    "names2": (lambda v: _names(v, 2), "部品の名前を 2 つ以上"),
    "names?": (lambda v: v is None or _names(v), "部品の名前の並び"),
    "vector": (_vector, "3 つの数"),
    "vectors": (lambda v: isinstance(v, list) and 1 <= len(v) <= 200 and all(map(_vector, v)), "点の並び"),
    "size": (lambda v: _vector(v) and min(v) > 1e-3, "0 より大きい 3 つの数"),
    "points": (lambda v: isinstance(v, list) and 3 <= len(v) <= 500 and all(
        isinstance(p, list) and len(p) == 2 and all(map(_number, p)) for p in v), "3 つ以上の [x, y]"),
    "plus": (lambda v: _number(v, 1e-3), "0 より大きい数"),
    "zero": (lambda v: _number(v, 0), "0 以上の数"),
    "number": (_number, "数"),
    "length": (lambda v: _number(v) and abs(v) > 1e-3, "0 でない数"),
    "angle": (lambda v: _number(v, -360, 360) and abs(v) > 1e-6, "0 でない ±360 までの角度"),
    "turn": (lambda v: _number(v, -360, 360), "±360 までの角度"),
    "axis": (lambda v: isinstance(v, str) and v in AXES, "x, y, z のどれか"),
    "flag": (lambda v: type(v) is bool, "true か false"),
    "material": (lambda v: isinstance(v, str) and v in catalog.MATERIALS, "材質の名前"),
    "spec": (lambda v: isinstance(v, dict), "部品の指定"),
    "shas": (lambda v: isinstance(v, list) and all(isinstance(s, str) and re.fullmatch("[0-9a-f]{64}", s) for s in v), "取り込んだ形の印の並び"),
    "ways": (lambda v: isinstance(v, list) and all(w is None or isinstance(w, list) and len(w) == 12 and all(map(_number, w)) for w in v), "置き場所（null か 12 個の数）の並び"),
    "box?": (lambda v: isinstance(v, list) and len(v) == 6 and all(map(_number, v)) and min(v[3:]) >= 0, "選んだときの外形（最小の角と大きさの 6 つの数）"),
}
SPEC = {
    "box": {"name": "name", "at": "vector", "size": "size"},
    "cylinder": {"name": "name", "at": "vector", "r": "plus", "h": "length", "axis": "axis"},
    "cone": {"name": "name", "at": "vector", "r1": "zero", "r2": "zero", "h": "length", "axis": "axis"},
    "sphere": {"name": "name", "at": "vector", "r": "plus"},
    "torus": {"name": "name", "at": "vector", "r1": "plus", "r2": "plus", "axis": "axis"},
    "wedge": {"name": "name", "at": "vector", "size": "size"},
    "extrude": {"name": "name", "points": "points", "z": "number", "h": "length"},
    "revolve": {"name": "name", "points": "points", "at": "vector", "angle": "angle"},
    "insert": {"name": "name", "spec": "spec", "at": "vector"},
    "import": {"names": "names", "files": "shas", "ways": "ways"},
    "move": {"of": "names", "by": "vector"},
    "copy": {"of": "names", "names": "names", "by": "vector"},
    "rotate": {"of": "names", "at": "vector", "axis": "axis", "angle": "angle"},
    "mirror": {"of": "names", "names": "names?", "at": "vector", "axis": "axis"},
    "polar": {"of": "names", "names": "names", "at": "vector", "axis": "axis", "angle": "angle"},
    "scale": {"of": "names", "at": "vector", "by": "plus"},
    "union": {"of": "names2"},
    "subtract": {"of": "names", "by": "names", "keep": "flag"},
    "intersect": {"of": "names2"},
    "fillet": {"of": "name", "edges": "vectors", "r": "plus", "in": "box?"},
    "chamfer": {"of": "name", "edges": "vectors", "d": "plus", "in": "box?"},
    "press": {"of": "name", "face": "vector", "d": "length", "in": "box?"},
    "shell": {"of": "name", "faces": "vectors", "t": "plus", "in": "box?"},
    "delete": {"of": "names"},
    "rename": {"of": "name", "name": "name"},
    "material": {"of": "names", "material": "material"},
    "block": {"name": "name", "of": "names", "at": "vector"},
    "place": {"name": "name", "block": "name", "at": "vector", "axis": "axis", "angle": "turn"},
    "explode": {"of": "names"},
}


def check_edits(edits):
    """形式だけを確かめ、使う形に揃えて返す。だめなら EditError。"""
    if not isinstance(edits, list) or len(edits) > MAX_EDITS:
        raise EditError(f"編集は {MAX_EDITS} 個までの並びにしてください")
    done = []
    for i, e in enumerate(edits):
        spec = SPEC.get(e.get("op")) if isinstance(e, dict) and isinstance(e.get("op"), str) else None
        if spec is None:
            raise EditError("知らない命令です", i)
        title = TITLES[e["op"]]
        spec = {k: kind for k, kind in spec.items() if k in e or kind != "box?"}
        if set(e) != {"op", *spec}:
            raise EditError(f"{title}: 項目が違います（要る物: {', '.join(spec)}）", i)
        for key, kind in spec.items():
            ok, what = _TYPES[kind]
            if not ok(e[key]):
                raise EditError(f"{title}: {key} は{what}にしてください", i)
        if e["op"] == "insert":
            try:
                e = {**e, "spec": catalog.normalize(e["spec"])}
            except ValueError as error:
                raise EditError(f"{title}: {error}", i) from error
        if e["op"] == "import" and not len(e["names"]) == len(e["files"]) == len(e["ways"]):
            raise EditError(f"{title}: 名前と形の数が合いません", i)
        if e["op"] in ("copy", "polar") and len(e["names"]) % len(e["of"]):
            raise EditError(f"{title}: 新しい名前の数が合いません", i)
        if e["op"] == "mirror" and e["names"] is not None and len(e["names"]) != len(e["of"]):
            raise EditError(f"{title}: 新しい名前の数が合いません", i)
        if e["op"] == "cone" and max(e["r1"], e["r2"]) < 1e-3:
            raise EditError(f"{title}: 半径が両方とも 0 です", i)
        if e["op"] == "torus" and e["r2"] >= e["r1"]:
            raise EditError(f"{title}: 管の半径は、輪の半径より小さくしてください", i)
        done.append({"op": e["op"], **{k: e[k] for k in spec}})
    return done


# ---- 形を作る（隔離の中だけ）------------------------------------------------------
def _tidy(shape):
    """和や差の結果を、立体だけの形に揃える。"""
    import build123d as b
    solids = list(shape.solids()) if isinstance(shape, b.Shape) else [s for part in (shape or []) for s in part.solids()]
    solids = [s for s in solids if s.volume > 1e-9]
    if not solids:
        raise EditError("形がなくなります")
    return solids[0] if len(solids) == 1 else b.Compound(solids)


def _turned(shape, at, axis):
    """+Z を向いて原点にある形を、axis の向きにして at へ置く。"""
    import build123d as b
    turn = {"x": b.Rot(0, 90, 0), "y": b.Rot(-90, 0, 0), "z": b.Rot(0, 0, 0)}[axis]
    return b.Pos(*at) * turn * shape


def _standing(make, h):
    """高さが負なら、下へ伸ばす。"""
    import build123d as b
    shape = make(abs(h), (b.Align.CENTER, b.Align.CENTER, b.Align.MIN))
    return shape if h > 0 else b.Pos(0, 0, h) * shape


def _face_of(points, plane):
    import build123d as b
    clean = [p for i, p in enumerate(points) if math.dist(p, points[i - 1]) > 1e-6]
    if len(clean) < 3:
        raise EditError("囲む線になっていません")
    try:
        face = plane * b.make_face(b.Polyline(*[tuple(p) for p in clean], close=True))
        if not face.area > 1e-6 or not face.is_valid:
            raise ValueError
    except Exception as e:
        raise EditError("囲む線が交わっているか、面積がありません") from e
    return face


def _create(e):
    import build123d as b
    op, low = e["op"], (b.Align.MIN,) * 3
    if op == "box":
        return b.Pos(*e["at"]) * b.Box(*e["size"], align=low)
    if op == "cylinder":
        return _turned(_standing(lambda h, a: b.Cylinder(e["r"], h, align=a), e["h"]), e["at"], e["axis"])
    if op == "cone":
        if abs(e["r1"] - e["r2"]) < 1e-6:
            return _create({**e, "op": "cylinder", "r": e["r1"]})
        r = (e["r1"], e["r2"]) if e["h"] > 0 else (e["r2"], e["r1"])
        return _turned(_standing(lambda h, a: b.Cone(*r, h, align=a), e["h"]), e["at"], e["axis"])
    if op == "sphere":
        return b.Pos(*e["at"]) * b.Sphere(e["r"])
    if op == "torus":
        return _turned(b.Torus(e["r1"], e["r2"]), e["at"], e["axis"])
    if op == "wedge":  # 左の面が立ち、右へ下る
        w, d, h = e["size"]
        side = _face_of([[0, 0], [w, 0], [0, h]], b.Plane.XZ)
        return b.Pos(*e["at"]) * b.Pos(0, d, 0) * b.extrude(side, d, dir=(0, -1, 0))
    if op == "extrude":
        return b.Pos(0, 0, e["z"]) * b.extrude(_face_of(e["points"], b.Plane.XY), e["h"], dir=(0, 0, 1))
    if op == "revolve":
        if min(p[0] for p in e["points"]) < -1e-6:
            raise EditError("囲む線が、回す軸をまたいでいます")
        return b.Pos(*e["at"]) * b.revolve(_face_of(e["points"], b.Plane.XZ), b.Axis.Z, e["angle"])
    from . import shapes
    return b.Pos(*e["at"]) * shapes.BUILDERS[e["spec"]["part"]](e["spec"]["params"])


def _nearest(items, point, shape, before, what):
    """point に最も近い辺か面。離れていたら、選んだときの外形 before の中での割合を、今の外形に当てて探す。"""
    import build123d as b
    box, tries = shape.bounding_box(), [point]
    if before:
        now = [*box.min, *box.size]
        tries.append([now[i] + (p - before[i]) * (now[i + 3] / before[i + 3] if before[i + 3] > 1e-9 else 1) for i, p in enumerate(point)])
    for p in tries:
        at = b.Vector(*p)
        found = min(items, key=lambda i: i.distance_to(at))
        if found.distance_to(at) <= max(0.2, box.diagonal / 400):
            return found
    raise EditError(f"選んだ{what}が見つかりません。前の編集で形が変わったようです。選び直してください")


def _edges(shape, e):
    found = []
    for p in e["edges"]:
        edge = _nearest(shape.edges(), p, shape, e.get("in"), "辺")
        if not any(edge.is_same(f) for f in found):
            found.append(edge)
    return found


def _round(shape, e):
    import build123d as b
    edges, value = _edges(shape, e), e.get("r", e.get("d"))
    try:
        done = b.fillet(edges, value) if e["op"] == "fillet" else b.chamfer(edges, value)
        if not done.is_valid:
            raise ValueError
        return done
    except Exception as error:
        raise EditError(f"この大きさ（{value:g}）では作れません。小さくするか、辺を減らしてください") from error


def _press(shape, e):
    import build123d as b
    face = _nearest(shape.faces(), e["face"], shape, e.get("in"), "面")
    if face.geom_type != b.GeomType.PLANE:
        raise EditError("押し引きできるのは、平らな面だけです")
    normal = face.normal_at()
    grown = b.extrude(face, abs(e["d"]), dir=normal if e["d"] > 0 else -normal)
    return shape + grown if e["d"] > 0 else shape - grown


def _shell(shape, e):
    import build123d as b
    openings = []
    for p in e["faces"]:
        face = _nearest(shape.faces(), p, shape, e.get("in"), "面")
        if not any(face.is_same(f) for f in openings):
            openings.append(face)
    try:
        solid = shape.solids()
        done = b.offset(solid[0], -e["t"], openings=openings) if len(solid) == 1 else None
        if done is None or not 1e-9 < done.volume < shape.volume:
            raise ValueError
        return done
    except Exception as error:
        raise EditError(f"肉厚 {e['t']:g} ではシェルを作れません") from error


def _fresh(want, used):
    """want に近い、まだ無い名前。"""
    name, k = want[:40], 2
    while name in used:
        name, k = f"{want[:36]}_{k}", k + 1
    return name


def start(made):
    """build(p) の返す物を、命令を当てる形に揃える。

    blocks は定義 {名前: {"at": 基点, "parts": {部品: 形}, "materials"}}、groups は配置 {名前: {"block": 定義の名前, "parts": [部品の名前]}}。
    groups の parts は、定義の parts と同じ並び。
    """
    return {"parts": dict(made["parts"]), **{k: dict(made.get(k) or {}) for k in ("materials", "blocks", "groups")}}


def apply_one(made, e):
    """図面（start の形）に命令を 1 つ当てた物を返す。もとの物は変えない。触らない部品は同じ物のまま（測り直さずに済む）。"""
    import build123d as b
    made, op = start(made), e["op"]
    parts, materials, blocks, groups = made["parts"], made["materials"], made["blocks"], made["groups"]
    given = e.get("of", [])
    of = [given] if isinstance(given, str) else given
    inside = {n: g for g, v in groups.items() for n in v["parts"]}
    for n in [*of, *(e["by"] if op == "subtract" else [])]:
        if n in groups:
            if op not in WHOLE:
                raise EditError(f"{n} はブロックです。中の部品を加工するには、先に分解（EXPLODE）してください")
        elif n not in parts:
            raise EditError(f"部品 {n} がありません")
        elif n in inside:
            raise EditError(f"部品 {n} は、ブロック {inside[n]} の中にあります。{inside[n]} をまとめて指定するか、先に分解（EXPLODE）してください")
        elif op == "explode":
            raise EditError(f"{n} はブロックではありません")
    new = [e["name"]] if "name" in e else e.get("names") or []
    for n in new:
        if op != "block" and (n in parts or n in groups) and not (op == "rename" and n == e["of"]):
            raise EditError(f"名前 {n} は、もう使われています")
    inner = [k for n in of for k in (groups[n]["parts"] if n in groups else [n])]  # ブロックは、中の部品すべて

    def lay(name, block, shapes):
        """ブロックの配置を 1 つ足す。shapes は [(形, 材質)] で、定義と同じ並び。"""
        names = []
        for member, (shape, material) in zip(blocks[block]["parts"], shapes, strict=True):
            n = _fresh(f"{name}_{member}", parts.keys() | groups.keys() | set(new))
            parts[n] = shape
            if material:
                materials[n] = material
            names.append(n)
        groups[name] = {"block": block, "parts": names}

    def put(name, shape, like=None):
        parts[name] = _tidy(shape)
        if like in materials:
            materials[name] = materials[like]

    if op == "block":
        if e["name"] in blocks:
            raise EditError(f"ブロック {e['name']} は、もうあります。別の名前にしてください")
        if len(blocks) >= MAX_BLOCKS:
            raise EditError(f"ブロックは {MAX_BLOCKS} 種類までです")
        blocks[e["name"]] = {"at": e["at"], "parts": {n: parts[n] for n in inner}, "materials": {n: materials[n] for n in inner if n in materials}}
        for n in of:
            groups.pop(n, None)  # 中のブロックは、ほどいて平らにまとめる
        groups[_fresh(f"{e['name'][:37]}_1", parts.keys() | groups.keys())] = {"block": e["name"], "parts": inner}
    elif op == "place":
        if e["block"] not in blocks:
            raise EditError(f"ブロック {e['block']} がありません")
        block = blocks[e["block"]]
        way = _shift(v - o for v, o in zip(e["at"], block["at"])), _spin(e["at"], e["axis"], e["angle"])
        lay(e["name"], e["block"], [(placed(s, *way), block["materials"].get(n)) for n, s in block["parts"].items()])
    elif op == "explode":
        for n in of:
            del groups[n]
    elif op == "import":
        for n, sha, way in zip(new, e["files"], e["ways"]):
            if sha not in IMPORTS:
                raise EditError("取り込んだ形が残っていません。STEP をもう一度取り込んでください")
            parts[n] = placed(IMPORTS[sha], _rigid(way)) if way else IMPORTS[sha]
    elif "of" not in e:
        put(e["name"], _create(e))
        if op == "insert":
            materials[e["name"]] = e["spec"]["material"]
    elif op in ("move", "rotate", "scale") or op == "mirror" and not new:
        for n in inner:
            parts[n] = _moved(parts[n], e)
    elif op in ("copy", "polar", "mirror"):
        for i, n in enumerate(new):
            source, times = of[i % len(of)], i // len(of) + 1
            if source in groups:
                lay(n, groups[source]["block"], [(_moved(parts[k], e, times), materials.get(k)) for k in groups[source]["parts"]])
                continue
            parts[n] = _moved(parts[source], e, times)
            if source in materials:
                materials[n] = materials[source]
    elif op in ("union", "intersect"):
        shape = parts[of[0]]
        for n in of[1:]:
            shape = _tidy(shape + parts[n] if op == "union" else _common(shape, parts[n]))
            del parts[n]
            materials.pop(n, None)
        parts[of[0]] = shape
    elif op == "subtract":
        if set(of) & set(e["by"]):
            raise EditError("引かれる部品と引く部品が同じです")
        for n in of:
            shape = parts[n]
            for tool in e["by"]:
                shape = _tidy(shape - parts[tool])
            parts[n] = shape
        if not e["keep"]:
            for n in e["by"]:
                del parts[n]
                materials.pop(n, None)
    elif op in ("fillet", "chamfer"):
        put(e["of"], _round(parts[e["of"]], e))
    elif op == "press":
        put(e["of"], _press(parts[e["of"]], e))
    elif op == "shell":
        put(e["of"], _shell(parts[e["of"]], e))
    elif op == "delete":
        for n in inner:
            del parts[n]
            materials.pop(n, None)
        for n in of:
            groups.pop(n, None)
    elif op == "rename":
        parts, materials, groups = ({e["name"] if k == e["of"] else k: v for k, v in d.items()} for d in (parts, materials, groups))
    elif op == "material":
        materials.update({n: e["material"] for n in inner})
    if len(parts) > MAX_PARTS:
        raise EditError(f"部品は {MAX_PARTS} 個までです")
    if not all(isinstance(s, b.Shape) for s in parts.values()):
        raise EditError("立体になりません")
    for shape in parts.values():
        shape.topo_parent = None  # 残すと、辺や面が加工前の形を親として覚え、フィレットで前の加工が消える
    return {"parts": parts, "materials": materials, "blocks": blocks, "groups": groups}


def _common(a, other):
    return a & other


def root_of(shape):
    """場所だけを変えた物なら、その元の形。計測や三角形を使い回すときの目印にする。"""
    root = getattr(shape, "rocky_root", None)
    return root if root is not None and shape.wrapped.IsPartner(root.wrapped) else shape  # 加工した後の物に、古い印が残っていても使わない


def placed(shape, *locations):
    """場所だけを、順に変えた写し。形の中身は元と共有するので、大きな部品でも一瞬で済む。"""
    import build123d as b
    wrapped = shape.wrapped
    for location in locations:
        wrapped = wrapped.Moved(location)
    made = b.Compound.cast(wrapped)
    made.rocky_root = root_of(shape)
    return made


def _rigid(way):
    """3 行 4 列を並べた 12 個の数を、置き場所に。"""
    from OCP.gp import gp_Trsf
    from OCP.TopLoc import TopLoc_Location
    turn = gp_Trsf()
    turn.SetValues(*map(float, way))
    return TopLoc_Location(turn)


def _shift(by):
    import build123d as b
    return b.Location(tuple(by)).wrapped


def _spin(at, axis, angle):
    import build123d as b
    from OCP.gp import gp_Trsf
    from OCP.TopLoc import TopLoc_Location
    turn = gp_Trsf()
    turn.SetRotation(b.Axis(tuple(at), AXES[axis]).wrapped, math.radians(angle))
    return TopLoc_Location(turn)


def _moved(shape, e, times=1):
    import build123d as b
    op = e["op"]
    if op in ("move", "copy"):
        return placed(shape, _shift(v * times for v in e["by"]))
    if op in ("rotate", "polar"):
        return placed(shape, _spin(e["at"], e["axis"], e["angle"] * times))
    at, axis = e["at"], AXES[e["axis"]] if "axis" in e else None
    if op == "mirror":
        return _tidy(b.mirror(shape, b.Plane(tuple(at), z_dir=axis)))
    return _tidy(b.scale(shape, e["by"], about=tuple(at)))  # about を省くと、形の置き場所が基点になる


def apply_edits(made, edits):
    """AI のコードと、保存した part.py からも呼ぶ。made は build(p) の返す物。"""
    made = start(made)
    for i, e in enumerate(check_edits(edits)):
        try:
            made = apply_one(made, e)
        except EditError as error:
            raise EditError(f"編集 {i + 1}（{TITLES[e['op']]}）: {error}", i) from error
        except Exception as error:  # 形状カーネルの失敗は、いろいろな例外で来る
            raise EditError(f"編集 {i + 1}（{TITLES[e['op']]}）: 形を作れませんでした（{type(error).__name__}）", i) from error
    return made
