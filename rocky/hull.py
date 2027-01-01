"""凸包の体積重心。Core は凸包の剛体の原点をここへ寄せるので、部品の .glb の原点も合わせる。

形状エンジン（build123d）を読み込まずに使えるよう、shapes.py と分けてある。
"""

import numpy as np
from scipy.spatial import ConvexHull


def hull_center(points):
    hull = ConvexHull(points)
    inside = points[hull.vertices].mean(axis=0)
    tri = points[hull.simplices] - inside
    vol = np.abs(np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2]))) / 6
    return inside + (tri.sum(axis=1) / 4 * vol[:, None]).sum(axis=0) / vol.sum()
