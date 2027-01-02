"""形を作る（build123d / bd_warehouse）。形状ワーカーの中だけで読み込む。

単位は mm、Z が上。書き出す .glb は Core に合わせて m、Y が上。
"""

import json
import math
import struct
from pathlib import Path

import numpy as np
from bd_warehouse.bearing import SingleRowDeepGrooveBallBearing
from bd_warehouse.fastener import HexNut, PlainWasher, SocketHeadCapScrew
from bd_warehouse.gear import SpurGear
from build123d import (Align, Axis, Box, Compound, Cylinder, Face, GeomType, Pos, RectangleRounded, Rectangle, Rot,
                       Solid, Wire, export_step, extrude)
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.collections import Array1_double, Array1_int, Array2_double, Array2_gp_Pnt
from OCP.Geom import Geom_BSplineSurface
from OCP.gp import gp_Pnt
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_Orientation
from OCP.TopLoc import TopLoc_Location
from scipy.interpolate import make_interp_spline

from . import catalog
from .hull import hull_center

TURN = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], dtype=float)  # CAD の (x, y, z) → Core の (x, z, -y)
_BOTTOM = (Align.CENTER, Align.CENTER, Align.MIN)


def _line(count, span):
    return [0.0] if count == 1 else [-span / 2 + span * i / (count - 1) for i in range(count)]


def _plate(p):
    outline = RectangleRounded(p["width"], p["depth"], p["corner"]) if p["corner"] > 0 else Rectangle(p["width"], p["depth"])
    part = extrude(outline, p["thickness"])
    drill = Cylinder(p["hole"] / 2, p["thickness"] * 3)
    cuts = [Pos(x, y, 0) * drill for x in _line(p["nx"], p["width"] - 2 * p["margin"]) if p["nx"]
            for y in _line(p["ny"], p["depth"] - 2 * p["margin"]) if p["ny"]]
    return part - cuts if cuts else part


def _bracket(p):
    a, b, w, t = p["leg_a"], p["leg_b"], p["width"], p["thickness"]
    corner = (Align.MIN, Align.CENTER, Align.MIN)
    part = Box(a, w, t, align=corner) + Box(t, w, b, align=corner)
    drill = Cylinder(p["hole"] / 2, t * 3)
    cuts = []
    for y in (-w / 4, w / 4):
        cuts.append(Pos(t + (a - t) / 2, y, t / 2) * drill)
        cuts.append(Pos(t / 2, y, t + (b - t) / 2) * Rot(0, 90, 0) * drill)
    return part - cuts


def _shaft(p):
    return Cylinder(p["d1"] / 2, p["l1"], align=_BOTTOM) + Pos(0, 0, p["l1"]) * Cylinder(p["d2"] / 2, p["l2"], align=_BOTTOM)


def _gear(p):
    gear = SpurGear(module=p["module"], tooth_count=p["teeth"], pressure_angle=20, thickness=p["thickness"])
    return gear - Cylinder(p["bore"] / 2, p["thickness"] * 3)


def _bearing(p):
    d, big, width = catalog.BEARING[p["size"]]
    return SingleRowDeepGrooveBallBearing(f"M{d}-{big}-{width}", "SKT")


def CompressionSpring(wire_d, outer_d, length, coils):
    """圧縮コイルばね。底の中心が原点で、+Z へ伸びる。coils は有効巻数で、両端に座巻が 1 巻ずつ付く。

    座巻は 2/3 巻を平らな輪にし、残りで線 1 本分だけ上がる。断面は円のまま（巻く向きだけを補間する）。
    掃引して平らに切る作り方は、寸法によって形状カーネルが失敗するので使わない。
    """
    catalog.spring_need(wire_d, outer_d, length, coils)
    d, a, r, total, flat, soft = wire_d, wire_d / 2, (outer_d - wire_d) / 2, coils + 2, 2 / 3, 0.25

    def ease(u):
        u = min(1.0, max(0.0, u))
        return u ** 3 * (u * (6 * u - 15) + 10)

    def active(t):
        """有効部に入ってからの巻数。入口と出口をなめらかにする。"""
        def since(x):
            u = (x - 1 + soft) / (2 * soft)
            return 0.0 if u <= 0 else x - 1 if u >= 1 else 2 * soft * (u ** 3 - u ** 4 / 2)
        return since(t) - since(t - coils)
    lift, span = catalog.TIGHT * d, active(total)

    def height(t):
        return a + lift * (ease((t - flat) / (1 - flat)) + ease((t - total + 1) / (1 - flat))) + (length - d - 2 * lift) * active(t) / span
    # 形の変わり目に点を置く。ずらすと、補間が座の面から少しはみ出す
    ends, step = np.linspace(0, 1, 25), 1e-4
    turns = np.concatenate([ends[:-1], np.linspace(1, total - 1, math.ceil(coils * 24) + 1), total - 1 + ends[1:]])
    ring, rows = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1), (1, 0)], []
    for t in turns:
        low, high, turn = max(0.0, t - step), min(total, t + step), 2 * math.pi * t
        tall = a * math.hypot(1, (height(high) - height(low)) / ((high - low) * 2 * math.pi * r))  # 傾いた線を、軸を含む面で切った高さ
        rows.append([((r + a * x) * math.cos(turn), (r + a * x) * math.sin(turn), height(t) + tall * y) for x, y in ring])
    curve = make_interp_spline(turns, np.array(rows), 3)
    knots, count = np.unique(curve.t, return_counts=True)
    poles, weights = Array2_gp_Pnt(1, len(curve.c), 1, 9), Array2_double(1, len(curve.c), 1, 9)
    for i, row in enumerate(curve.c):
        for k, p in enumerate(row):
            poles.SetValue(i + 1, k + 1, gp_Pnt(*map(float, p)))
            weights.SetValue(i + 1, k + 1, math.sqrt(0.5) if k % 2 else 1.0)

    def array(kind, values):
        out = kind(1, len(values))
        for i, v in enumerate(values):
            out.SetValue(i + 1, v)
        return out
    surface = Geom_BSplineSurface(poles, weights, array(Array1_double, knots.tolist()), array(Array1_double, [0.0, 0.25, 0.5, 0.75, 1.0]),
                                  array(Array1_int, count.tolist()), array(Array1_int, [3, 2, 2, 2, 3]), 3, 2)
    tube, sewing = Face(BRepBuilderAPI_MakeFace(surface, 1e-6).Face()), BRepBuilderAPI_Sewing(1e-5)
    sewing.Add(tube.wrapped)
    for edge in tube.edges():
        if edge.is_closed:  # 線の両端
            sewing.Add(Face(Wire([edge])).wrapped)
    sewing.Perform()
    solid = Solid(BRepBuilderAPI_MakeSolid(Compound.cast(sewing.SewedShape()).shells()[0].wrapped).Solid())
    BRepLib.OrientClosedSolid_s(solid.wrapped)
    return solid


def winding(shape):
    """何巻もあるばねのような、長い曲面があるか。"""
    for face in shape.faces().filter_by(GeomType.BSPLINE):
        surface = BRepAdaptor_Surface(face.wrapped)
        if max(surface.NbUKnots(), surface.NbVKnots()) > 60:
            return True
    return False


def bulk(solid):
    """(体積, 重心)。長い曲面は、普通の求め方では体積が 2 割も狂うことがあるので、精度を決めて求める。"""
    if winding(solid):
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(solid.wrapped, props, 1e-4)
        center = props.CentreOfMass()
        return props.Mass(), (center.X(), center.Y(), center.Z())
    center = solid.center()
    return solid.volume, (center.X, center.Y, center.Z)


BUILDERS = {
    "plate": _plate, "bracket": _bracket, "shaft": _shaft, "spur_gear": _gear, "bearing": _bearing,
    "cap_screw": lambda p: SocketHeadCapScrew(p["size"], p["length"], "iso4762", simple=True),
    "hex_nut": lambda p: HexNut(p["size"], "iso4032", simple=True),
    "washer": lambda p: PlainWasher(p["size"], "iso7089"),
    "spring": lambda p: CompressionSpring(p["wire_d"], p["outer_d"], p["length"], p["coils"]),
}


def fineness(shape, size):
    """三角形に分ける細かさ (mm, rad)。ばねは、ほかと同じにすると 1 本で 5 万を超えるので、粗くする。"""
    return max(0.01, min(0.1, max(size) / 1000)), 0.4 if winding(shape) else 0.2


AROUND = 20  # ばねを三角形に分ける数。1 巻きと、線の 1 まわり


def coil_grid(face):
    """CompressionSpring の線の面なら、巻きと断面に沿った格子の点 (巻き, まわり, 3)。切られた物や、ほかの面なら None。

    形状エンジンに任せると、粗くすれば継ぎ目が輪郭の線に見え、細かくすれば 1 本で 5 万を超える。
    """
    s = BRepAdaptor_Surface(face.wrapped)
    if face.geom_type != GeomType.BSPLINE or s.NbVKnots() != 5 or s.VDegree() != 2 or not s.IsVClosed() or s.NbUKnots() <= 60 or len(face.edges()) != 3:
        return None
    first, last, edges = s.FirstUParameter(), s.LastUParameter(), sorted(e.length for e in face.edges())
    if edges[1] > edges[2] / 2:
        return None
    count = math.ceil((last - first) * AROUND)
    return np.array([[(q.X(), q.Y(), q.Z()) for q in (s.Value(first + (last - first) * i / count, k / AROUND) for k in range(AROUND))] for i in range(count + 1)])


def tessellate(shape, tolerance, angle):
    """面ごとに三角形へ分ける。角は立ち、円筒は滑らかに見える法線を付ける。"""
    grids = [coil_grid(f) for f in shape.faces()]
    if any(g is None for g in grids):
        shape.mesh(tolerance, angle)
    points, indices, base = [], [], 0
    rings = [g[i] for g in grids if g is not None for i in (0, -1)]  # 線の両端。ふたを、同じ点で作る
    for face, grid in zip(shape.faces(), grids, strict=True):
        v = None
        if grid is not None:
            v, k = grid.reshape(-1, 3), np.arange(len(grid) - 1)[:, None] * AROUND
            a, b = k + np.arange(AROUND), k + (np.arange(AROUND) + 1) % AROUND
            t = np.concatenate([np.stack([a, a + AROUND, b + AROUND], axis=-1), np.stack([a, b + AROUND, b], axis=-1)]).reshape(-1, 3).astype(np.uint32)
        elif rings and face.geom_type == GeomType.PLANE and len(face.edges()) == 1:
            middle = np.array([*face.center()])
            v = next((np.vstack([r, middle]) for r in rings if np.linalg.norm(r.mean(axis=0) - middle) < 1e-3 * np.linalg.norm(r[0] - middle)), None)
            if v is not None:
                normal = np.array([*face.normal_at()]) * (-1 if face.wrapped.Orientation() == TopAbs_Orientation.TopAbs_REVERSED else 1)
                t = np.stack([np.full(AROUND, AROUND), np.arange(AROUND), (np.arange(AROUND) + 1) % AROUND], axis=1).astype(np.uint32)
                if np.cross(v[0] - middle, v[1] - middle) @ normal < 0:
                    t = t[:, [0, 2, 1]]
        if v is not None:
            if face.wrapped.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
                t = t[:, [0, 2, 1]]
            points.append(v)
            indices.append(t + np.uint32(base))
            base += len(v)
            continue
        place = TopLoc_Location()
        mesh = BRep_Tool.Triangulation_s(face.wrapped, place)
        if mesh is None or not mesh.NbTriangles():
            continue
        v = np.array([(q.X(), q.Y(), q.Z()) for q in map(mesh.Node, range(1, mesh.NbNodes() + 1))], dtype=np.float64)
        if not place.IsIdentity():
            way = place.Transformation()
            m = np.array([[way.Value(r, c) for c in range(1, 5)] for r in range(1, 4)])
            v = v @ m[:, :3].T + m[:, 3]
        t = np.array([(q.Value(1), q.Value(2), q.Value(3)) for q in map(mesh.Triangle, range(1, mesh.NbTriangles() + 1))], dtype=np.uint32) - 1
        if face.wrapped.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
            t = t[:, [0, 2, 1]]
        points.append(v)
        indices.append(t + np.uint32(base))
        base += len(v)
    v, t = np.vstack(points), np.vstack(indices)
    # 頂点は面ごとに分かれているので、まとめて足しても、隣の面の向きは混ざらない
    cross = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])
    n = np.stack([sum(np.bincount(t[:, k], cross[:, a], len(v)) for k in range(3)) for a in range(3)], axis=1)
    length = np.linalg.norm(n, axis=1, keepdims=True)
    return v, np.divide(n, length, out=np.tile([0.0, 0.0, 1.0], (len(n), 1)), where=length > 1e-12), t


def _linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def glb_bytes(points, normals, triangles, material):
    pos, nrm = points.astype("<f4"), normals.astype("<f4")
    idx = triangles.astype("<u4").reshape(-1)
    blob = pos.tobytes() + nrm.tobytes() + idx.tobytes()
    doc = {
        "asset": {"version": "2.0", "generator": "Charon Rocky"},
        "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1}, "indices": 2, "material": 0}]}],
        "materials": [{"pbrMetallicRoughness": {
            "baseColorFactor": [_linear(c) for c in material["color"]] + [1.0],
            "metallicFactor": material["metal"], "roughnessFactor": material["rough"]}}],
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": pos.nbytes, "target": 34962},
            {"buffer": 0, "byteOffset": pos.nbytes, "byteLength": nrm.nbytes, "target": 34962},
            {"buffer": 0, "byteOffset": pos.nbytes + nrm.nbytes, "byteLength": idx.nbytes, "target": 34963}],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": len(pos), "type": "VEC3",
             "min": pos.min(axis=0).tolist(), "max": pos.max(axis=0).tolist()},
            {"bufferView": 1, "componentType": 5126, "count": len(nrm), "type": "VEC3"},
            {"bufferView": 2, "componentType": 5125, "count": len(idx), "type": "SCALAR"}],
    }
    head = json.dumps(doc, separators=(",", ":")).encode()
    head += b" " * (-len(head) % 4)
    total = 12 + 8 + len(head) + 8 + len(blob)
    return (struct.pack("<4sII", b"glTF", 2, total) + struct.pack("<I4s", len(head), b"JSON") + head
            + struct.pack("<I4s", len(blob), b"BIN\0") + blob)


def build(spec, out_dir):
    """形を作って計測し、.glb と .step を書く。計測と照合の結果を返す。"""
    material = catalog.MATERIALS[spec["material"]]
    shape = BUILDERS[spec["part"]](spec["params"])
    box = shape.bounding_box(optimal=True)
    size = [box.size.X, box.size.Y, box.size.Z]
    solids = shape.solids()
    each = [bulk(s) for s in solids]
    volume = sum(v for v, _ in each)
    actual = {"幅": size[0], "体積": volume}
    expected = catalog.expectations(spec)
    checks = [{"name": "形が壊れていない", "ok": bool(shape.is_valid), "text": "正常" if shape.is_valid else "不正"}]
    if spec["part"] != "bearing":
        checks.append({"name": "1 つにつながっている", "ok": len(solids) == 1, "text": f"{len(solids)} 個"})
    for i, e in enumerate(expected):
        if i < 3:
            value = size[i]
        elif e["name"] == "体積":
            value = volume
        else:  # 穴の数。穴と同じ半径の円筒の面を数える
            r = spec["params"]["hole"] / 2
            value = sum(1 for f in shape.faces().filter_by(GeomType.CYLINDER) if abs(f.radius - r) < 1e-6
                        and f.is_circular_concave)
        want = f"{e['expected']:g}" if e["expected"] is not None else f"{e['min']:.2f}〜{e['max']:.2f}"
        checks.append({"name": e["name"], "ok": bool(e["min"] - 1e-9 <= value <= e["max"] + 1e-9),
                       "text": f"{value:.6g} {e['unit']}（期待 {want}）"})

    if facts := catalog.PARTS[spec["part"]].get("facts"):
        checks += [{"name": name, "ok": True, "text": text} for name, text in facts(spec["params"], spec["material"])]

    # 軸受は玉と溝が多く、細かく分けると Core の当たり判定が重くなる。
    tolerance, angle = fineness(shape, size)
    points, normals, triangles = tessellate(shape, tolerance, 0.45 if spec["part"] == "bearing" else angle)
    world = points @ TURN.T / 1000.0
    origin = hull_center(world)
    world -= origin
    mass_center = np.array([sum(c[i] * v for v, c in each) / volume for i in range(3)])
    offset = np.linalg.norm(mass_center @ TURN.T / 1000.0 - origin)
    out = Path(out_dir)
    (out / "part.glb").write_bytes(glb_bytes(world, normals @ TURN.T, triangles, material))
    if not export_step(shape, str(out / "part.step")):
        raise RuntimeError("STEP の書き出しに失敗しました")
    lo, hi = world.min(axis=0), world.max(axis=0)
    return {
        "size": [round(v, 4) for v in size], "volume": round(volume, 3),
        "mass": volume * 1e-9 * material["density"], "solids": len(solids), "triangles": len(triangles),
        "bottom": float(-lo[1]), "radius": float(np.max(hi - lo) / 2), "centerOffset": round(float(offset) * 1000, 3),
        "checks": checks, "ok": all(c["ok"] for c in checks),
    }
