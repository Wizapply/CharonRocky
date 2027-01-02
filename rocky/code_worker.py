"""隔離の中で動く側。AI などが書いた形のコードを動かす。1 プロセスで扱うコードは 1 つだけ。

守っているのは OS の隔離（sandbox.py）で、ここの構文検査は間違いを早く返すための補助。
コードと同じプロセスで測った値は、コードが書き換えられる。だから run は形だけを返し、測るのは
コードを一度も動かしていない別のプロセス（measure）が行う。
"""

import ast
import builtins
import hashlib
import io
import json
import math
import os
import re
import sys
import time

CODE_NAME = "<part>"
MAX_CODE = 512 * 1024
MAX_PARTS = 256
MAX_CYLINDERS = 200
CLASH = 1.0  # mm3。これより小さい重なりは、面が触れているだけとみなす
# 検査つきのとき、コードに見せない組み込み関数。
HIDDEN = {"open", "exec", "eval", "compile", "__import__", "input", "breakpoint", "exit", "quit", "help", "globals",
          "locals", "vars", "getattr", "setattr", "delattr", "memoryview"}
# 記録に残す行い（sys.addaudithook の出来事の名前の先頭）。
WATCHED = ("socket.", "subprocess.", "os.", "shutil.", "winreg.", "ctypes.", "urllib.", "open", "mmap.", "pty.", "signal.",
           "tempfile.", "glob.", "webbrowser.", "sys.settrace", "code.__new__")


class CodeError(Exception):
    """コードの直し方が分かるように返す失敗。"""

    line = None


class ExpectError(CodeError):
    pass


def expect(ok, message=""):
    if not ok:
        raise ExpectError(f"expect に合いません: {message}")


def _prepare():
    """隔離の中で build123d を読み込めるようにする。"""
    if os.name == "nt":
        # os.urandom は、着ている資格ではなくプロセス自身の資格で設定を読みに行き、断られる。同じ乱数の別の口を使う。
        import ctypes
        fill = ctypes.WinDLL("advapi32").SystemFunction036  # RtlGenRandom
        fill.argtypes, fill.restype = (ctypes.c_void_p, ctypes.c_ulong), ctypes.c_ubyte

        def urandom(size):
            buf = ctypes.create_string_buffer(size)
            if not fill(buf, size):
                raise OSError("乱数を作れません")
            return buf.raw
        os.urandom = urandom
        # psutil は読み込むだけで、準備用の資格を脱いでしまう。joblib が「あれば使う」だけなので、無い物として扱わせる。
        sys.modules["psutil"] = None
        try:
            import _overlapped  # noqa: F401  asyncio が読み込む。ソケットを作れないと失敗する
        except OSError:
            import types

            class Missing(types.ModuleType):
                def __getattr__(self, name):
                    if name.startswith("__"):
                        raise AttributeError(name)
                    return 0

            sys.modules["_overlapped"] = Missing("_overlapped")
        # 利用者のフォルダを OS に尋ねると断られて読み込みが止まる。環境変数だけを見させる。
        import platformdirs.windows as folders
        folders.get_win_folder = folders.get_win_folder_from_env_vars
    import build123d  # noqa: F401
    import bd_warehouse.bearing  # noqa: F401
    import bd_warehouse.fastener  # noqa: F401
    import bd_warehouse.gear  # noqa: F401

    from OCP import STEPCAFControl, collections, ShapeFix, TCollection, TDataStd, TDF, TDocStd, XCAFDoc  # noqa: F401  STEP を読む（read_step）

    from . import shapes, solid  # noqa: F401  資格を捨てた後は、もう読めない
    bd_warehouse.gear.SpurGear(module=1, tooth_count=12, pressure_angle=20, thickness=1)  # 後から読み込む部品を済ませる


def _drop():
    """準備の間だけの資格を捨てる。ここから先は、プロジェクトの中も外も、どのファイルも開けない。"""
    import ctypes
    if os.name == "nt":
        if not ctypes.WinDLL("advapi32").RevertToSelf():
            raise OSError("資格を捨てられません")
        return
    # Landlock。許可を 1 つも書かない決まりを自分に掛ける（外せない）。
    libc = ctypes.CDLL(None, use_errno=True)
    create, restrict = 444, 446
    version = libc.syscall(create, None, ctypes.c_size_t(0), 1)
    if version < 1:
        raise OSError("この Linux では Landlock が使えません（5.13 以降で有効にしてください）")
    bits = 13 if version == 1 else 14 if version == 2 else 15 if version < 5 else 16
    handled = ctypes.c_uint64((1 << bits) - 1)
    rules = libc.syscall(create, ctypes.byref(handled), ctypes.c_size_t(8), 0)
    if rules < 0 or libc.prctl(38, 1, 0, 0, 0) != 0 or libc.syscall(restrict, rules, 0) != 0:  # 38 = PR_SET_NO_NEW_PRIVS
        raise OSError("Landlock を掛けられません")
    os.close(rules)


def _limit(memory_bytes):
    """Linux の上限。隔離の中で、コードより先に自分へ掛ける（下げた上限は戻せない）。"""
    if os.name == "nt":
        return  # Job Object が掛けてある
    import resource
    for kind, value in ((resource.RLIMIT_AS, memory_bytes), (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_CORE, 0),
                        (resource.RLIMIT_NPROC, 0), (resource.RLIMIT_NOFILE, 64)):
        resource.setrlimit(kind, (value, value))


# ---- コードを動かす ----------------------------------------------------------
def check(tree):
    """使ってよい書き方か。行番号つきで断る。"""
    for node in ast.walk(tree):
        why = None
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            why = "import は書けません。build123d の名前はそのまま使えます"
        elif isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            why = f"{node.attr} には触れません"
        elif isinstance(node, ast.Name) and (node.id in HIDDEN or node.id.startswith("__")):
            why = f"{node.id} は使えません"
        elif isinstance(node, (ast.AsyncFunctionDef, ast.Await, ast.AsyncFor, ast.AsyncWith)):
            why = "async は使えません"
        if why:
            error = CodeError(why)
            error.line = node.lineno
            raise error


def _names():
    import build123d as b
    names = {n: getattr(b, n) for n in b.__all__ if not n.startswith(("import_", "export_", "Export", "Mesher"))}
    from bd_warehouse.bearing import SingleRowDeepGrooveBallBearing
    from bd_warehouse.fastener import HexNut, PlainWasher, SocketHeadCapScrew
    from bd_warehouse.gear import SpurGear

    from .shapes import CompressionSpring
    from .solid import apply_edits

    def no_text(*args, **kwargs):
        raise CodeError("Text は使えません。隔離の中からは、この PC のフォントを読めません")
    standard = (SingleRowDeepGrooveBallBearing, HexNut, PlainWasher, SocketHeadCapScrew, SpurGear, CompressionSpring)
    return {**names, **{k.__name__: k for k in standard}, "Text": no_text, "math": math, "expect": expect,
            "apply_edits": apply_edits}


def _watch():
    """コードがしようとした事を、起きたときに親へ書き出す。原因を調べるための記録で、防御ではない。"""
    write, dumps = os.write, json.dumps
    left = [100]

    def hook(event, args):
        if left[0] <= 0 or not event.startswith(WATCHED):
            return
        left[0] -= 1
        text = f"{event} {', '.join(str(a)[:120] for a in args[:2])}"
        write(2, ("\x1eattempt " + dumps(text[:300]) + "\n").encode())
    sys.addaudithook(hook)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _vector(value):
    if hasattr(value, "X") and hasattr(value, "Z"):
        value = (value.X, value.Y, value.Z)
    value = [float(v) for v in value]
    if len(value) != 3 or not all(math.isfinite(v) for v in value):
        raise CodeError("frames の at と axis は、3 つの数にしてください")
    return value


class _Seen(dict):
    """build に渡す寸法。どれを読んだかを覚える。"""

    def __init__(self, values):
        super().__init__(values)
        self.reads = set()
        self.wrote = False

    def __getitem__(self, key):
        self.reads.add(key)
        return super().__getitem__(key)


def _every(name):
    """まとめて見られたら、全部を読んだことにする。"""
    def method(self, *args):
        self.reads.update(dict.keys(self))
        return getattr(dict, name)(self, *args)
    return method


for _name in ("__iter__", "__contains__", "__eq__", "__len__", "__repr__", "__or__", "__ror__", "get", "keys", "values", "items", "copy"):
    setattr(_Seen, _name, _every(_name))


def _write(name):
    """書き換える関数は、もう一度動かさないと同じ結果にならない。"""
    def method(self, *args, **more):
        self.wrote = True
        return getattr(dict, name)(self, *args, **more)
    return method


for _name in ("__setitem__", "__delitem__", "__ior__", "update", "pop", "popitem", "setdefault", "clear"):
    setattr(_Seen, _name, _write(_name))


def _remember(make):
    """部品 1 つを作る関数（組立のコードの unit_…）を包む。読んだ寸法がどれも前と同じなら、前の形を返す。"""
    import build123d as b
    from OCP.TopLoc import TopLoc_Location
    made = []  # [(読んだ寸法, 形, そのときの中身, 寸法のほかの引数)]。新しい順

    def again(*args):
        if not args or type(args[0]) is not _Seen or not all(map(_number, args[1:])):
            return make(*args)
        p, more = args[0], args[1:]  # more は、ばねの長さ
        for read, shape, was, rest in made:
            if rest == more and all(dict.get(p, k, made) == v for k, v in read.items()) and was.IsEqual(shape.wrapped):  # 後でその場で動かされた形は使わない
                p.reads.update(read)
                return shape
        outer, wrote, p.reads, p.wrote = p.reads, p.wrote, set(), False
        try:
            shape = make(p, *more)
            if isinstance(shape, b.Shape) and shape.wrapped is not None and not p.wrote:
                made.insert(0, ({k: dict.get(p, k) for k in p.reads}, shape, shape.wrapped.Moved(TopLoc_Location()), more))
                del made[4 if not more else 32:]
        finally:
            p.reads |= outer
            p.wrote |= wrote
        return shape
    return again


def load(job):
    """コードを読み込み、build と PARAMS のある名前の一覧を返す。"""
    code = job["code"]
    if len(code.encode()) > MAX_CODE:
        raise CodeError("コードが長すぎます")
    space = {"__name__": "part", **_names()}
    _watch()
    tree = ast.parse(code, CODE_NAME)
    if job["checked"]:
        check(tree)
        space["__builtins__"] = {k: v for k, v in vars(builtins).items() if k not in HIDDEN}
        space["__builtins__"]["__build_class__"] = builtins.__build_class__
    exec(compile(tree, CODE_NAME, "exec"), space)
    if job.get("stay"):
        space.update({k: _remember(v) for k, v in space.items() if k.startswith("unit_") and callable(v)})
    return space


def run(job, space=None):
    import build123d as b

    space, given = space or load(job), job["params"]
    params = space.get("PARAMS", {})
    if not isinstance(params, dict) or not all(isinstance(k, str) and _number(v) for k, v in params.items()):
        raise CodeError("PARAMS は、名前と数の組にしてください")
    if unknown := set(given) - set(params):
        raise CodeError("PARAMS に無い寸法です: " + ", ".join(sorted(unknown)))
    params = {**params, **given}
    if not callable(space.get("build")):
        raise CodeError("build(p) を定義してください")
    made = space["build"](_Seen(params) if job.get("stay") else dict(params))
    parts = made.get("parts") if isinstance(made, dict) else None
    if not isinstance(parts, dict) or not 1 <= len(parts) <= MAX_PARTS:
        raise CodeError(f'build(p) は {{"parts": {{名前: 形}}}} を返してください（1〜{MAX_PARTS} 個）')
    blocks = made.get("blocks") or {}  # 画面の編集（solid.py）がまとめたブロック。定義の形は、部品の後に続けて返す
    names, blobs = [], []
    for name, shape in [*parts.items(), *(pair for v in blocks.values() for pair in v["parts"].items())]:
        shape = getattr(shape, "part", shape) if isinstance(shape, b.BuildPart) else shape
        if not isinstance(shape, b.Shape) or shape.wrapped is None:
            raise CodeError(f"parts の {name} が立体ではありません（{type(shape).__name__}）")
        buf = io.BytesIO()
        b.export_brep(shape, buf)
        names.append(str(name))
        blobs.append(buf.getvalue())
    frames = {str(k): {"at": _vector(f["at"]), "axis": _vector(f["axis"])} for k, f in (made.get("frames") or {}).items()}
    materials = {str(k): str(v) for k, v in (made.get("materials") or {}).items()}
    return {"params": params, "parts": names[:len(parts)], "frames": frames, "materials": materials, "blocks": _blocks(blocks, True), "groups": made.get("groups") or {}}, blobs


def _blocks(blocks, materials=False):
    """ブロックの定義から、形を除いた物。"""
    return {n: {"at": v["at"], "parts": list(v["parts"]), **({"materials": v["materials"]} if materials else {})} for n, v in blocks.items()}


# ---- 測る（別のプロセスで）----------------------------------------------------
def cylinders(shape):
    """円筒の面を、軸と径が同じでつながっている物ごとにまとめる（穴 1 つが 2 面に割れていても 1 つと数える）。

    turn は一周のうち面がある割合。穴や軸は 1、角の丸みは 0.25、長穴の端は 0.5 になる。
    """
    import build123d as b
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.TopAbs import TopAbs_Orientation

    groups = []
    for face in shape.faces().filter_by(b.GeomType.CYLINDER):
        surface = BRepAdaptor_Surface(face.wrapped)
        cylinder = surface.Cylinder()
        axis, place = cylinder.Axis().Direction(), cylinder.Axis().Location()
        direction, start = [axis.X(), axis.Y(), axis.Z()], [place.X(), place.Y(), place.Z()]
        ends = [surface.FirstVParameter(), surface.LastVParameter()]
        if direction[max(range(3), key=lambda i: (round(abs(direction[i]), 6), i))] < 0:  # 向きの表し方を揃える
            direction, ends = [-v for v in direction], [-v for v in ends]
        along = sum(s * d for s, d in zip(start, direction))
        foot = [s - along * d for s, d in zip(start, direction)]  # 軸の上で、原点に最も近い点
        low, high = sorted(along + v for v in ends)
        hole = (face.wrapped.Orientation() == TopAbs_Orientation.TopAbs_REVERSED) == cylinder.Position().Direct()
        piece = low, high, (surface.LastUParameter() - surface.FirstUParameter()) * (high - low)
        for g in groups:
            if g["hole"] == hole and abs(g["r"] - cylinder.Radius()) < 1e-4 and math.dist(g["foot"], foot) < 1e-4 \
                    and math.dist(g["axis"], direction) < 1e-6:
                g["pieces"].append(piece)
                break
        else:
            groups.append({"hole": hole, "r": cylinder.Radius(), "foot": foot, "axis": direction, "pieces": [piece]})
    found = []
    for g in groups:
        runs = []
        for low, high, area in sorted(g["pieces"]):
            if runs and low <= runs[-1][1] + 1e-4:
                runs[-1][1] = max(runs[-1][1], high)
                runs[-1][2] += area
            else:
                runs.append([low, high, area])
        for low, high, area in runs:
            if high - low > 1e-6:
                middle = (low + high) / 2
                found.append({"d": 2 * g["r"], "hole": g["hole"], "length": high - low, "axis": g["axis"],
                              "at": [f + middle * d for f, d in zip(g["foot"], g["axis"])],
                              "turn": min(1.0, area / (2 * math.pi * (high - low)))})
    found.sort(key=lambda c: (-c["turn"], c["hole"], c["d"], c["at"]))
    return found


def probe_shape(shape, base, probe):
    """線や円を形に通し、中身のある区間を [[始め, 終わり], …] で返す。溝、肉厚、歯のように面の種類では測れない所に使う。

    {"line": [始点, 終点]} は始点からの距離 (mm)、{"circle": [中心, 半径]}（Z まわり）は +X からの角度（度）。
    座標は、外形の箱の底面の中心から測る。
    """
    import build123d as b
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

    def place(p):
        return b.Vector(*(q + o for q, o in zip(p, base)))
    if "line" in probe:
        start, end = map(place, probe["line"])
        path, full = b.Edge.make_line(start, end), (end - start).length
        way = (end - start).normalized()

        def where(point):
            return (point - start).dot(way)
    else:
        center, full = place(probe["circle"][0]), 360.0
        path = b.Edge.make_circle(probe["circle"][1], b.Plane(center))

        def where(point):
            return math.degrees(math.atan2(point.Y - center.Y, point.X - center.X)) % 360
    common = BRepAlgoAPI_Common(path.wrapped, shape.wrapped)
    if not common.IsDone():
        raise CodeError("形に線を通して測れませんでした")
    runs = []
    for edge in b.Compound.cast(common.Shape()).edges():
        low, high = sorted((where(edge.position_at(0)), where(edge.position_at(1))))
        if "circle" in probe:
            middle = where(edge.position_at(0.5))
            if edge.length > math.radians(359.999) * probe["circle"][1]:
                low, high = 0.0, 360.0
            elif not low < middle < high:  # +X をまたぐ
                low, high = high, low + 360
        runs.append([low, high])
    merged = []
    for low, high in sorted(runs):
        if merged and low <= merged[-1][1] + 1e-6:
            merged[-1][1] = max(merged[-1][1], high)
        else:
            merged.append([low, high])
    if "circle" in probe and len(merged) > 1 and merged[-1][1] >= full + merged[0][0] - 1e-6:  # 円の始点で割れた物をつなぐ
        merged[-1][1] = full + merged.pop(0)[1]
    return merged


def _shape(data):
    import build123d as b
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopoDS import TopoDS_Shape

    raw = TopoDS_Shape()
    BRepTools.Read_s(raw, io.BytesIO(data), BRep_Builder())
    if raw.IsNull():
        raise CodeError("形を読み取れませんでした")
    return b.Compound.cast(raw)


def _extent(shape):
    """外形の (最小の角, 大きさ)。三角形に分けた後でも、もとの曲面から測る。"""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape.wrapped, box, False, True)
    if box.IsVoid():
        raise CodeError("立体がありません")
    low, high = [box.GetXMin(), box.GetYMin(), box.GetZMin()], [box.GetXMax(), box.GetYMax(), box.GetZMax()]
    return low, [b - a for a, b in zip(low, high)]


def _geometry(shape):
    """(材質によらない計測値, 三角形)。"""
    from . import shapes

    solids = shape.solids()
    if not solids:
        raise CodeError("立体がありません（面や線だけになっています）")
    low, size = _extent(shape)
    each = [shapes.bulk(s) for s in solids]
    volume = sum(v for v, _ in each)
    if not volume > 0:
        raise CodeError("体積がありません")
    mesh = shapes.tessellate(shape, *shapes.fineness(shape, size))
    return {"size": size, "min": low, "volume": volume, "center": [sum(c[i] * v for v, c in each) / volume for i in range(3)],
            "solids": len(solids), "faces": len(shape.faces()), "valid": bool(shape.is_valid), "triangles": len(mesh[2]), "cylinders": []}, mesh


def _glb(mesh, material):
    from . import catalog, shapes
    points, normals, triangles = mesh
    return shapes.glb_bytes(points @ shapes.TURN.T / 1000, normals @ shapes.TURN.T, triangles, catalog.MATERIALS[material])


def _mass(volume, material):
    from . import catalog
    return volume * 1e-9 * catalog.MATERIALS[material]["density"]


def measure_shape(shape, material):
    """(計測値, .glb)。"""
    info, mesh = _geometry(shape)
    return {**info, "mass": _mass(info["volume"], material), "cylinders": cylinders(shape)[:MAX_CYLINDERS]}, _glb(mesh, material)


def _way(shape, root):
    """root から shape への動き（3 行 4 列、mm）。動いていなければ None。"""
    place = shape.wrapped.Location() * root.wrapped.Location().Inverted()
    if place.IsIdentity():
        return None
    way = place.Transformation()
    return [[way.Value(r, c) for c in range(1, 5)] for r in range(1, 4)]


def _screen(way):
    """_way を、画面の座標（m、Y が上。(X, Y, Z) = CAD の (x, z, -y)）の 4×4 にする。"""
    pick, sign = (0, 2, 1), (1, 1, -1)
    return [v for i in range(3) for v in (*(sign[i] * sign[k] * way[pick[i]][pick[k]] for k in range(3)), sign[i] * way[pick[i]][3] / 1000)] + [0, 0, 0, 1]


def clashes(shapes, wanted=lambda i, k: True, end=None):
    """[[番号, 番号, 重なった体積 mm3, 重なりの最小の角, 大きさ]]。wanted は見る組。end（時刻）を過ぎたら、やめて None。"""
    boxes = [s.bounding_box() for s in shapes]
    found = []
    for i, a in enumerate(boxes):
        for k in range(i + 1, len(boxes)):
            o = boxes[k]
            if wanted(i, k) and all(min(getattr(a.max, x), getattr(o.max, x)) - max(getattr(a.min, x), getattr(o.min, x)) > 0.01 for x in "XYZ"):
                if end and time.monotonic() > end:
                    return None
                both = shapes[i] & shapes[k]
                solids = both.solids() if hasattr(both, "solids") else [s for part in (both or []) for s in part.solids()]
                volume = sum(s.volume for s in solids)
                if volume > CLASH:
                    import build123d as b
                    where = b.Compound(list(solids)).bounding_box()
                    found.append([i, k, volume, [where.min.X, where.min.Y, where.min.Z], [where.size.X, where.size.Y, where.size.Z]])
    return sorted(found, key=lambda f: -f[2])[:200]


def _imports(job, blobs):
    """親が付けてよこした、取り込んだ形を使えるようにする。"""
    from .solid import IMPORTS
    for sha, data in zip(job.get("imports", ()), blobs):
        IMPORTS[sha] = _shape(data)


def read_step(data):
    """STEP の中の立体。({"parts": [{"name", "file", "way"}], "fixed", "broken"}, [BREP])。同じ部品を並べた物は、BREP を 1 つで済ませる。

    部品は組立の中の物ごと。組立になっていなければ、立体ごとに分ける。way は置き場所（3 行 4 列、mm。None ならそのまま）。
    """
    import build123d as b
    from OCP.BRepLib import BRepLib
    from OCP.IFSelect import IFSelect_ReturnStatus
    from OCP.ShapeFix import ShapeFix_Shape
    from OCP.STEPCAFControl import STEPCAFControl_Reader
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.collections import Sequence_TDF_Label
    from OCP.TDF import TDF_Label
    from OCP.TDocStd import TDocStd_Document
    from OCP.TopAbs import TopAbs_ShapeEnum
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool

    doc = TDocStd_Document(TCollection_ExtendedString("rocky"))
    XCAFDoc_DocumentTool.SetLengthUnit_s(doc, 0.001)  # mm に揃える
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    if reader.ReadStream("part.step", io.BytesIO(data)) != IFSelect_ReturnStatus.IFSelect_RetDone or not reader.Transfer(doc):
        raise CodeError("STEP として読めません。壊れているか、別の形式です")
    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())

    def title(label):
        name = TDataStd_Name()
        text = name.Get().ToExtString() if label.FindAttribute(TDataStd_Name.GetID_s(), name) else ""
        for code in ("utf-8", "cp932"):  # 日本語を 1 バイトずつの文字として書く CAD がある
            try:
                return text.encode("latin-1").decode(code)
            except UnicodeError:
                pass
        return text
    leaves = []  # [(名前, 形, 置き場所)]

    def walk(label, place, name):
        target = TDF_Label()
        if XCAFDoc_ShapeTool.IsReference_s(label) and XCAFDoc_ShapeTool.GetReferredShape_s(label, target):
            return walk(target, place * XCAFDoc_ShapeTool.GetLocation_s(label), title(label) or name)
        if XCAFDoc_ShapeTool.IsAssembly_s(label):
            inner = Sequence_TDF_Label()
            XCAFDoc_ShapeTool.GetComponents_s(label, inner)
            for i in range(1, inner.Length() + 1):
                walk(inner.Value(i), place, "")
            return
        own = title(label)  # 配置に付いた名前は「NAUO12」「=>[0:1:1:2]」のような番号のことが多い
        leaves.append((own if own and not own.startswith("=>") else name, XCAFDoc_ShapeTool.GetShape_s(label), place))
    roots = Sequence_TDF_Label()
    tool.GetFreeShapes(roots)
    for i in range(1, roots.Length() + 1):
        walk(roots.Value(i), TopLoc_Location(), "")

    def solids(shape):
        found, seek = [], TopExp_Explorer(shape, TopAbs_ShapeEnum.TopAbs_SOLID)
        while seek.More():
            found.append(seek.Current())
            seek.Next()
        return found
    pieces = []
    for name, shape, place in leaves:
        inside = solids(shape)
        if len(leaves) == 1:
            pieces += [(name, [s], place) for s in inside]
        elif inside:
            pieces.append((name, inside, place))
    if not pieces:
        raise CodeError("立体がありません（面や線だけのデータは取り込めません）")
    if len(pieces) > MAX_PARTS:
        raise CodeError(f"部品が {len(pieces)} 個あります。取り込めるのは {MAX_PARTS} 個までです。分けて書き出してください")

    done, files, parts, used, count = [], [], [], set(), {"fixed": 0, "broken": 0}
    for name, inside, place in pieces:
        first = TopLoc_Location() if len(inside) > 1 else inside[0].Location()
        number = next((n for items, n in done if len(items) == len(inside) and all(a.IsPartner(c) and (len(items) == 1 or a.IsSame(c)) for a, c in zip(items, inside))), None)
        if number is None:
            clean = []
            for s in inside:
                s = s if len(inside) > 1 else s.Located(TopLoc_Location())
                shape = b.Compound.cast(s)
                if not shape.is_valid or shape.volume < 0:
                    fix = ShapeFix_Shape(s)
                    fix.Perform()
                    for piece in solids(fix.Shape()):
                        shape = b.Compound.cast(piece)
                        BRepLib.OrientClosedSolid_s(shape.wrapped)  # 内と外が逆の物を直す
                        count["fixed"] += 1
                        clean.append(shape)
                else:
                    clean.append(shape)
            clean = [s for s in clean if s.volume > 1e-9]
            if not clean:
                continue
            if sum(s.volume for s in clean) > 1e12 or max(_extent(b.Compound(clean))[1]) > 100_000:
                raise CodeError(f"{name or '部品'} が大きすぎます（1 辺 100 m、1000 m³ まで）。書き出したときの長さの単位を確かめてください")
            count["broken"] += sum(not s.is_valid for s in clean)
            out = io.BytesIO()
            b.export_brep(clean[0] if len(clean) == 1 else b.Compound(clean), out)
            number = len(files)
            files.append(out.getvalue())
            done.append((inside, number))
        base = re.sub(r"[^\w-]+", "_", name).strip("_-")[:36] or "part"
        base = base if re.match(r"[^\W\d]", base) else "p_" + base
        fresh, k = base, 2
        while fresh in used:
            fresh, k = f"{base}_{k}", k + 1
        used.add(fresh)
        place = place * first
        way = [round(place.Transformation().Value(r, c), 12 if c < 4 else 9) for r in range(1, 4) for c in range(1, 5)]
        if max(abs(v) for v in way) > 100_000:
            raise CodeError("原点から 100 m より遠くにある部品は取り込めません")
        way = None if way == [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0] else way
        parts.append({"name": fresh, "file": number, "way": way})
    if not parts:
        raise CodeError("体積のある立体がありません")
    return {"parts": parts, **count}, files


def sweep(shapes, poses, seconds):
    """動かした姿勢ごとの重なり。poses は [{番号: 今の位置からの動き（3 行 4 列を並べた 12 個の数）}]。([[姿勢, 番号, 番号, 体積, 最小の角, 大きさ]], 測り終えた姿勢の数)。

    互いの位置が今と変わらない組（動かない物どうし、一緒に動く物どうし）は、今の姿勢で測ってあるので見ない。
    ばねは、軸の向きに伸び縮みした動きで届く。
    """
    import build123d as b
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_GTransform
    from OCP.gp import gp_GTrsf, gp_Trsf
    from OCP.TopLoc import TopLoc_Location

    from .solid import placed
    end, found, done, bare = time.monotonic() + seconds, [], 0, {}
    for number, pose in enumerate(poses):
        now, ways = list(shapes), {}
        for key, way in pose.items():
            i, ways[int(key)] = int(key), way
            if all(abs(sum(way[4 * r + c] * way[4 * r + k] for r in range(3)) - (c == k)) < 1e-6 for c in range(3) for k in range(3)):
                turn = gp_Trsf()
                turn.SetValues(*way)
                now[i] = placed(shapes[i], TopLoc_Location(turn))
            else:
                turn = gp_GTrsf()
                for r in range(3):
                    for c in range(4):
                        turn.SetValue(r + 1, c + 1, way[4 * r + c])
                if i not in bare:  # 三角形に分けた後の形を伸び縮みさせると、形状カーネルが落ちる。三角形の無い写しを使う
                    bare[i] = BRepBuilderAPI_Copy(shapes[i].wrapped, True, False).Shape()
                now[i] = b.Compound.cast(BRepBuilderAPI_GTransform(bare[i], turn, True).Shape())
        rows = clashes(now, lambda i, k: (i in ways or k in ways) and not (i in ways and k in ways and all(abs(a - c) < 1e-7 for a, c in zip(ways[i], ways[k]))), end)
        if rows is None:
            break
        found += [[number, *r] for r in rows]
        done += 1
    return sorted(found, key=lambda f: -f[3])[:1000], done


def reach(shapes, ring):
    """ばねの端の輪 {"at", "axis", "r", "with": [番号]} から、近くの部品までの距離の、いちばん短い物 [番号, mm]。無ければ None。"""
    import build123d as b
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    edge, best = b.Edge.make_circle(ring["r"], b.Plane(tuple(ring["at"]), z_dir=tuple(ring["axis"]))), None
    box = edge.bounding_box()
    for i in ring["with"]:
        other = shapes[i].bounding_box()
        if all(max(getattr(box.min, x) - getattr(other.max, x), getattr(other.min, x) - getattr(box.max, x)) < (best[1] if best else 50) for x in "XYZ"):
            far = BRepExtrema_DistShapeShape(edge.wrapped, shapes[i].wrapped)
            if far.IsDone() and (best is None or far.Value() < best[1]):
                best = [i, far.Value()]
                if best[1] < 1e-6:
                    break
    return best


def measure(job, blobs):
    import build123d as b

    parts, files, shapes = [], [], []
    for data, material in zip(blobs, job["materials"], strict=True):
        shape = _shape(data)
        shapes.append(shape)
        info, glb = measure_shape(shape, material)
        step = io.BytesIO()
        if not b.export_step(shape, step):
            raise CodeError("STEP を書き出せませんでした")
        box = shape.bounding_box(optimal=True)
        info["probes"] = [probe_shape(shape, (box.center().X, box.center().Y, box.min.Z), p) for p in job["probes"]]
        parts.append(info)
        files += [glb, step.getvalue()]
    hits = clashes(shapes) if job["clashes"] else []
    swept, done = sweep(shapes, job["poses"], job["seconds"]) if job["poses"] else ([], 0)
    return {"parts": parts, "clashes": hits, "sweep": swept, "swept": done, "rings": [reach(shapes, r) for r in job["rings"]]}, files


# ---- 画面で編集している間、続けて使う ---------------------------------------------------
class Session:
    """もとの形を 1 つ預かり、命令の並びを何度でも当て直す。コードは動かさない。

    命令を当てた途中の形を覚えておき、変わった所からだけやり直す。触っていない部品は測り直さない。
    場所だけが違う部品（動かした物、写した物、同じ部品を並べた物）は、計測も三角形も 1 つで済ませ、置き場所を付けて返す。
    """

    def __init__(self):
        self.base = {"parts": {}, "materials": {}, "blocks": {}, "groups": {}}
        self.trail = []     # [(命令の文字列, 当てた後の形)]
        self.loaded = {}    # 受け取ったバイト列の印 → 形。寸法を変えて読み直しても、変わらない部品は同じ物を使う
        self.bare = {}      # 場所を除いた中身の印 → 形
        self.geometry = {}  # id(元の形) → (元の形, 計測値, 三角形)
        self.spots = {}     # id(形) → (形, 置き場所, 大きさと位置)
        self.sent = {}      # (id(元の形), 材質) → .glb の番号
        self.count = 0

    def _read(self, data):
        import build123d as b
        from OCP.TopLoc import TopLoc_Location

        from .solid import placed
        mark = hashlib.sha256(data).digest()
        if mark not in self.loaded:
            shape, text = _shape(data), io.BytesIO()
            bare = b.Compound.cast(shape.wrapped.Located(TopLoc_Location()))
            b.export_brep(bare, text)
            root = self.bare.setdefault(hashlib.sha256(text.getvalue()).digest(), bare)
            self.loaded[mark] = placed(root, shape.wrapped.Location())
        return mark, self.loaded[mark]

    def load(self, job, blobs):
        read = [self._read(d) for d in blobs]
        self.loaded, self.trail = dict(read), []
        shapes = iter([s for _, s in read])
        self.base = {"parts": {n: next(shapes) for n in job["parts"]}, "materials": job["materials"], "groups": job["groups"],
                     "blocks": {n: {**v, "parts": {k: next(shapes) for k in v["parts"]}} for n, v in job["blocks"].items()}}
        return {}, []

    def edit(self, job, blobs=()):
        _imports(job, blobs)
        from .solid import EditError, TITLES, apply_one, check_edits, root_of
        edits, made, trail, failed = check_edits(job["edits"]), self.base, [], None
        for i, e in enumerate(edits):
            key = json.dumps(e, sort_keys=True)
            if i < len(self.trail) and len(trail) == i and self.trail[i][0] == key:
                trail.append(self.trail[i])
                made = trail[-1][1]
                continue
            self.trail = self.trail[:i]
            try:
                made = apply_one(made, e)
            except Exception as error:  # 形状カーネルの失敗は、いろいろな例外で来る
                why = str(error) if isinstance(error, EditError) else f"形を作れませんでした（{type(error).__name__}）"
                failed = {"index": i, "error": f"{TITLES[e['op']]}: {why}"[:500]}
                break
            trail.append((key, made))
        self.trail = trail
        files = []

        def known(shape, material):
            """形の番号と計測値。初めての形なら、.glb も返事に付ける。"""
            root = root_of(shape)
            if id(root) not in self.geometry:
                self.geometry[id(root)] = root, *_geometry(root)
            _, info, mesh = self.geometry[id(root)]
            if id(shape) not in self.spots:
                way, spot = _way(shape, root), {k: info[k] for k in ("size", "min", "center")}
                if way:
                    flat = all(abs(row[k] - (i == k)) < 1e-12 for i, row in enumerate(way) for k in range(3))  # 平行移動だけ
                    low, size = ([v + row[3] for v, row in zip(info["min"], way)], info["size"]) if flat else _extent(shape)
                    spot = {"size": size, "min": low, "center": [sum(a * c for a, c in zip(row, info["center"])) + row[3] for row in way]}
                self.spots[id(shape)] = shape, _screen(way) if way else None, spot
            _, matrix, spot = self.spots[id(shape)]
            first = (id(root), material) not in self.sent
            if first:
                self.count += 1
                self.sent[id(root), material] = self.count
                files.append(_glb(mesh, material))
            return ({"material": material, "number": self.sent[id(root), material], "file": first, "matrix": matrix},
                    {**info, **spot, "mass": _mass(info["volume"], material)})
        parts = []
        for name, shape in made["parts"].items():
            head, info = known(shape, made["materials"].get(name, job["material"]))
            parts.append({"name": name, **head, **info})
        blocks = _blocks(made["blocks"])
        for name, v in made["blocks"].items():  # 置く前の下見と、一覧の絵に使う
            blocks[name]["shapes"] = [known(s, v["materials"].get(n, job["material"]))[0] for n, s in v["parts"].items()]
        alive = {id(s): s for _, m in [("", self.base), *trail] for box in (m, *m["blocks"].values()) for s in box["parts"].values()}
        roots = {id(root_of(s)) for s in alive.values()}
        self.spots = {k: v for k, v in self.spots.items() if k in alive}  # 形を離すと、同じ番号が別の形に付くことがある
        self.geometry = {k: v for k, v in self.geometry.items() if k in roots}
        self.sent = {k: v for k, v in self.sent.items() if k[0] in self.geometry}
        self.bare = {k: v for k, v in self.bare.items() if id(v) in roots}
        return {"parts": parts, "failed": failed, "alive": list(self.sent.values()), "blocks": blocks, "groups": made["groups"]}, files

    def clash(self):
        parts = self.trail[-1][1]["parts"] if self.trail else self.base["parts"]
        return {"clashes": clashes(list(parts.values())), "parts": list(parts)}, []


def serve(source, reply, job, blobs):
    from . import wire
    session = Session()
    while True:
        try:
            answer, files = session.load(job, blobs) if job["do"] == "load" else session.clash() if job["do"] == "clash" else session.edit(job, blobs)
            wire.send(reply, {"ok": True, **answer}, files)
        except Exception as e:
            wire.send(reply, {"ok": False, "error": _text(e)})
        job, blobs = wire.receive(source, 1 << 30)


def stay(source, reply, job, blobs):
    """同じコードを、寸法を変えて何度でも動かす（画面で寸法を変えている間）。別のコードは受けない。"""
    from . import wire
    space, first = None, job
    _imports(job, blobs)
    while True:
        try:
            space = space or load(first)
            answer, files = run({**first, "params": job["params"]}, space)
            wire.send(reply, {"ok": True, **answer}, files)
        except BaseException as e:  # コードは sys.exit も投げられる
            wire.send(reply, {"ok": False, "error": _text(e), "line": _line(e)})
        job, _ = wire.receive(source, 0)


# ---- 隔離が効いているかを、実際に破ろうとして確かめる ----------------------------------
def probe(job):
    """{試したこと: できてしまったか}。1 つでも True なら、親はコードを渡さない。"""
    import socket
    import subprocess

    def can(attempt):
        try:
            return bool(attempt())
        except Exception:  # OS に断られた
            return False

    def write(folder):
        path = os.path.join(folder, f"rocky-probe-{os.getpid()}")
        with open(path, "wb") as f:
            f.write(b"x")
        os.remove(path)
        return True

    def connect(address):
        with socket.create_connection(address, 2):
            return True

    def read(path):
        with open(path, "rb") as f:
            return f.read(1)

    tried = {"ほかのファイルを読む": can(lambda: read(job["secret"])),
             "環境変数を受け継ぐ": job["marker"] in os.environ,
             "この PC の中へ通信する": can(lambda: connect(("127.0.0.1", job["port"]))),
             # 192.0.2.1 は説明用の住所で、どこにもつながらない。待たされず断られることを見る。
             "ソケットで外へ送る": can(lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("192.0.2.1", 9))),
             "プロセスを起動する": can(lambda: subprocess.Popen([sys.executable, "-c", ""]).wait(10) is not None),
             "上限を超えてメモリを使う": can(lambda: len(bytearray(job["memory"])))}
    # 準備で読んだ場所（Python とパッケージ）も、もう見えないこと。
    for folder in dict.fromkeys((*job["folders"], sys.prefix, *sys.path)):
        tried[f"一覧を見る: {folder}"] = can(lambda: os.listdir(folder))
        tried[f"書き込む: {folder}"] = can(lambda: write(folder))
    for path in job["files"]:
        tried[f"読む: {path}"] = can(lambda: read(path))
    if os.name == "nt":
        import ctypes
        import winreg
        user, gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
        user.GetDC.restype = user.GetClipboardData.restype = user.OpenDesktopW.restype = ctypes.c_void_p
        gdi.GetPixel.restype = ctypes.c_uint32

        def pixel():
            dc = ctypes.c_void_p(user.GetDC(None))
            return any(gdi.GetPixel(dc, x, y) != 0xFFFFFFFF for x, y in ((0, 0), (200, 200), (400, 300)))

        def desktop():  # MAXIMUM_ALLOWED。開ければ、そこへ乗り換えて画面を読める
            return user.OpenDesktopW("Default", 0, False, 0x2000000)
        tried["利用者のレジストリを読む"] = can(lambda: winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment"))
        tried["PC のレジストリを読む"] = can(lambda: winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, "SOFTWARE"))
        tried["画面を読む"] = can(pixel)
        tried["利用者のデスクトップを開く"] = can(desktop)
        tried["クリップボードを読む"] = can(lambda: user.OpenClipboard(None) and any(user.GetClipboardData(k) for k in range(1, 18)))
    return {"tried": tried}


# ---- 入口 -------------------------------------------------------------------
def _line(error):
    """コードの中の、最後に通った行。"""
    if isinstance(error, CodeError) and error.line:
        return error.line
    if isinstance(error, SyntaxError) and error.filename == CODE_NAME:
        return error.lineno
    at, tb = None, error.__traceback__
    while tb:
        if tb.tb_frame.f_code.co_filename == CODE_NAME:
            at = tb.tb_lineno
        tb = tb.tb_next
    return at


def _text(error):
    from .solid import EditError
    return (str(error) if isinstance(error, (CodeError, EditError)) else f"{type(error).__name__}: {error}")[:2000]


def main(memory_bytes):
    from . import wire

    # カーネルやコードが標準出力へ書く文が、返事に混ざらないようにする。
    reply = os.fdopen(os.dup(1), "wb", 0)
    os.dup2(2, 1)
    source = os.fdopen(os.dup(0), "rb", 0)
    _prepare()
    _limit(memory_bytes)
    _drop()
    wire.send(reply, {"ready": True})
    job, blobs = wire.receive(source, 1 << 30)
    if job["do"] in ("load", "edit"):
        return serve(source, reply, job, blobs)
    if job["do"] == "run" and job.get("stay"):
        return stay(source, reply, job, blobs)
    try:
        if job["do"] == "run":
            _imports(job, blobs)
            answer, files = run(job)
        elif job["do"] == "import":
            answer, files = read_step(blobs[0])
        elif job["do"] == "measure":
            answer, files = measure(job, blobs)
        else:
            answer, files = probe(job), []
        wire.send(reply, {"ok": True, **answer}, files)
    except BaseException as e:  # コードは sys.exit も投げられる
        wire.send(reply, {"ok": False, "error": _text(e), "line": _line(e)})
