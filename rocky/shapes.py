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
from build123d import (Align, Axis, Box, Cylinder, GeomType, Pos, RectangleRounded, Rectangle, Rot,
                       export_step, extrude)
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_Orientation
from OCP.TopLoc import TopLoc_Location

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


BUILDERS = {
    "plate": _plate, "bracket": _bracket, "shaft": _shaft, "spur_gear": _gear, "bearing": _bearing,
    "cap_screw": lambda p: SocketHeadCapScrew(p["size"], p["length"], "iso4762", simple=True),
    "hex_nut": lambda p: HexNut(p["size"], "iso4032", simple=True),
    "washer": lambda p: PlainWasher(p["size"], "iso7089"),
}


def tessellate(shape, tolerance, angle):
    """面ごとに三角形へ分ける。角は立ち、円筒は滑らかに見える法線を付ける。"""
    shape.mesh(tolerance, angle)
    points, indices, base = [], [], 0
    for face in shape.faces():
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
    volume = sum(s.volume for s in solids)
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

    # 軸受は玉と溝が多く、細かく分けると Core の当たり判定が重くなる。
    points, normals, triangles = tessellate(shape, max(0.01, min(0.1, max(size) / 1000)),
                                            0.45 if spec["part"] == "bearing" else 0.2)
    world = points @ TURN.T / 1000.0
    origin = hull_center(world)
    world -= origin
    mass_center = np.array([sum(getattr(s.center(), a) * s.volume for s in solids) / volume for a in "XYZ"])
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
