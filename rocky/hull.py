"""凸包の体積重心と、三角形の形の重心・慣性。Core は凸包の剛体の原点をここへ寄せるので、部品の .glb の原点も合わせる。

形状エンジン（build123d）を読み込まずに使えるよう、shapes.py と分けてある。
"""

import json
import struct

import numpy as np
from scipy.spatial import ConvexHull


def hull_center(points):
    hull = ConvexHull(points)
    inside = points[hull.vertices].mean(axis=0)
    tri = points[hull.simplices] - inside
    vol = np.abs(np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2]))) / 6
    return inside + (tri.sum(axis=1) / 4 * vol[:, None]).sum(axis=0) / vol.sum()


def weigh(glb, mass):
    """(重心 (m), 重心まわりの慣性の行列 (kg·m²))。中身の詰まった一様な物とみなす。glb は shapes.glb_bytes の形。"""
    size = struct.unpack_from("<I", glb, 12)[0]
    doc, start = json.loads(glb[20:20 + size]), 28 + size
    primitive = doc["meshes"][0]["primitives"][0]
    spot, index = (doc["accessors"][k] for k in (primitive["attributes"]["POSITION"], primitive["indices"]))
    at = [start + doc["bufferViews"][a["bufferView"]]["byteOffset"] for a in (spot, index)]
    points = np.frombuffer(glb, "<f4", spot["count"] * 3, at[0]).reshape(-1, 3).astype(float)
    tri = points[np.frombuffer(glb, "<u4", index["count"], at[1]).reshape(-1, 3)]
    # 原点と三角形で作る四面体を、符号つきで足す
    vol = np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])) / 6
    total, every = vol.sum(), tri.sum(axis=1)
    if not total > 0:
        raise ValueError("形の体積を計算できません")
    center = (every / 4 * vol[:, None]).sum(axis=0) / total
    second = (np.einsum("i,ij,ik->jk", vol, every, every) + np.einsum("i,inj,ink->jk", vol, tri, tri)) / 20
    second = second / total - np.outer(center, center)
    return center, mass * (np.trace(second) * np.eye(3) - second)
