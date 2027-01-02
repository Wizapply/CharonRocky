"""採点の試し用。正しいコードと、わざと間違えたコード。AI には見せない（見せたら測れない）。

RIGHT は課題ごとに 1 つ以上。2 つ目からは、違う作り方や違う置き方で、同じ点になることを見る。
WRONG は (間違いの説明, 1 つ目の正解への置き換え, 必ず不合格になる項目)。
"""

import json

from . import machine_answers

E01 = """
PARAMS = {"width": 100, "depth": 60, "thickness": 10, "margin": 10, "hole_d": 6, "corner_r": 5}

def build(p):
    plate = Box(p["width"], p["depth"], p["thickness"])
    plate = fillet(plate.edges().filter_by(Axis.Z), p["corner_r"])
    spots = GridLocations(p["width"] - 2 * p["margin"], p["depth"] - 2 * p["margin"], 2, 2)
    return {"parts": {"plate": plate - spots * Cylinder(p["hole_d"] / 2, p["thickness"] * 3)}}
"""
E02 = """
PARAMS = {}

def build(p):
    up = (Align.CENTER, Align.CENTER, Align.MIN)
    shaft = Cylinder(10, 30, align=up) + Pos(0, 0, 30) * Cylinder(15, 40, align=up) + Pos(0, 0, 70) * Cylinder(8, 25, align=up)
    return {"parts": {"shaft": shaft - Pos(11, 0, 50) * Box(10, 8, 30, align=(Align.MIN, Align.CENTER, Align.CENTER))}}
"""
E03 = """
PARAMS = {}

def build(p):
    corner = (Align.MIN, Align.CENTER, Align.MIN)
    body = Box(60, 40, 5, align=corner) + Box(5, 40, 50, align=corner)
    rib = Plane.XZ * make_face(Polyline((4, 4), (25, 4), (25, 5), (5, 25), (4, 25), close=True))
    body += extrude(rib, 2.5, both=True)
    for y in (-10, 10):
        body -= Pos(35, y, 0) * Cylinder(3.3, 30)
        body -= Pos(0, y, 35) * Rot(0, 90, 0) * Cylinder(3.3, 30)
    return {"parts": {"bracket": body}}
"""
E04 = """
PARAMS = {"count": 6}

def build(p):
    body = Cylinder(60, 12) - Cylinder(20, 50) - PolarLocations(45, p["count"]) * Cylinder(4.5, 50)
    return {"parts": {"flange": body}}
"""
E05 = """
PARAMS = {}

def build(p):
    up = (Align.CENTER, Align.CENTER, Align.MIN)
    body = Box(70, 70, 20, align=up) - Pos(0, 0, 8) * Cylinder(20, 30, align=up) - Cylinder(15, 50)
    return {"parts": {"housing": body - GridLocations(54, 54, 2, 2) * Cylinder(3.5, 60)}}
"""
E06 = """
PARAMS = {"wall": 2}

def build(p):
    w, up = p["wall"], (Align.CENTER, Align.CENTER, Align.MIN)
    return {"parts": {"box": Box(80, 60, 40, align=up) - Pos(0, 0, w) * Box(80 - 2 * w, 60 - 2 * w, 60, align=up)}}
"""
E07 = """
PARAMS = {}

def build(p):
    up = (Align.CENTER, Align.CENTER, Align.MIN)
    lip = Box(75.6, 55.6, 5, align=up) - Box(71.6, 51.6, 5, align=up)
    return {"parts": {"lid": Pos(0, 0, 5) * Box(80, 60, 2, align=up) + lip}}
"""
E08 = """
PARAMS = {}

def build(p):
    return {"parts": {"gear": SpurGear(module=2, tooth_count=20, pressure_angle=20, thickness=10) - Cylinder(5, 50)}}
"""
E09 = """
PARAMS = {"angle": 38.0}

def build(p):
    t = math.tan(math.radians(p["angle"] / 2))
    top, bottom = 4.25 + 5 * t, 4.25 - 6 * t
    outline = [(6, -10), (40, -10), (40, -top), (29, -bottom), (29, bottom), (40, top), (40, 10), (6, 10)]
    return {"parts": {"pulley": revolve(Plane.XZ * make_face(Polyline(*outline, close=True)), Axis.Z)}}
"""
E10 = """
PARAMS = {}

def build(p):
    path = FilletPolyline((0, 0, 0), (100, 0, 0), (100, 100, 0), (100, 100, 80), radius=30)
    ring = Plane.YZ * (Circle(10) - Circle(8))
    return {"parts": {"pipe": sweep(ring, path)}}
"""

RIGHT = {
    "E01": [E01, """
def build(p):  # 角を原点に置き、丸みと穴を平面の図形で作る
    outline = Pos(50, 30) * RectangleRounded(100, 60, 5)
    for x, y in ((10, 10), (90, 10), (10, 50), (90, 50)):
        outline -= Pos(x, y) * Circle(3)
    return {"parts": {"a": extrude(outline, 10)}}
"""],
    "E02": [E02, """
def build(p):  # 回転体から作る
    body = revolve(Plane.XZ * make_face(Polyline((0, 0), (10, 0), (10, 30), (15, 30), (15, 70), (8, 70), (8, 95), (0, 95), close=True)), Axis.Z)
    return {"parts": {"a": Pos(5, 5, 5) * (body - Pos(16, 0, 50) * Box(10, 8, 30))}}
"""],
    "E03": [E03],
    "E04": [E04, """
def build(p):  # 穴の始まりの角度は問わない
    return {"parts": {"a": Rot(0, 0, 17) * (Cylinder(60, 12) - Cylinder(20, 50) - PolarLocations(45, 6) * Cylinder(4.5, 50))}}
"""],
    "E05": [E05],
    "E06": [E06, """
def build(p):  # 中をくり抜く
    box = Box(80, 60, 40)
    return {"parts": {"a": offset(box, -2, openings=box.faces().sort_by(Axis.Z)[-1])}}
"""],
    "E07": [E07],
    "E08": [E08, E08.replace('"gear": ', '"gear": Rot(0, 0, 5) * (').replace("50)}}", "50))}}")],
    "E09": [E09],
    "E10": [E10, """
def build(p):  # まっすぐな管と、輪の四半分をつなぐ
    def tube(r):
        a = Rot(0, 90, 0) * Cylinder(r, 70, align=(Align.CENTER, Align.CENTER, Align.MIN))
        b = Pos(100, 50, 0) * Rot(90, 0, 0) * Cylinder(r, 40)
        c = Pos(100, 100, 30) * Cylinder(r, 50, align=(Align.CENTER, Align.CENTER, Align.MIN))
        d = revolve(Plane((70, 0, 0), z_dir=(1, 0, 0)) * Circle(r), Axis((70, 30, 0), (0, 0, 1)), 90)
        e = revolve(Plane((100, 70, 0), z_dir=(0, 1, 0)) * Circle(r), Axis((100, 70, 30), (1, 0, 0)), 90)
        return a + d + b + e + c
    return {"parts": {"a": tube(10) - tube(8)}}
"""],
    "E11": [E01.replace('"width": 100', '"width": 150')],
    "E12": [E04.replace('"count": 6', '"count": 8')],
    "E13": [E06.replace('"wall": 2', '"wall": 3')],
    **machine_answers.RIGHT,
}

WRONG = {
    "E01": [("丸めを忘れた", {'fillet(plate.edges().filter_by(Axis.Z), p["corner_r"])': "plate"}, {"四隅の丸み", "体積"}),
            ("半径と直径を取り違えた", {'p["hole_d"] / 2': 'p["hole_d"]'}, {"穴の数と径", "体積"}),
            ("穴が 1 mm 内側", {'p["depth"] - 2 * p["margin"]': 'p["depth"] - 2 * p["margin"] - 2'}, {"穴の位置（各辺から 10）"}),
            ("幅と奥行が逆", {'"width": 100, "depth": 60': '"width": 60, "depth": 100'}, {"外形"}),
            ("動かない", {"Box(": "Bax("}, {"コードが動く"}),
            ("板が 2 重", {'{"plate": plate -': '{"extra": plate, "plate": plate -'}, {"部品は 1 つ"})],
    "E02": [("溝が 1 mm 浅い", {"Pos(11, 0, 50)": "Pos(12, 0, 50)"}, {"キー溝の深さ", "体積"}),
            ("溝が段の端に寄った", {"Pos(11, 0, 50)": "Pos(11, 0, 45)"}, {"キー溝の長さと位置"}),
            ("段の順番が逆", {"Cylinder(10, 30": "Cylinder(8, 30", "Cylinder(8, 25": "Cylinder(10, 25"}, {"各段の長さ"}),
            ("段がずれた", {"Pos(0, 0, 70) *": "Pos(0.5, 0, 70) *"}, {"各段の並びと同軸"})],
    "E03": [("リブが無い", {"    body += extrude(rib, 2.5, both=True)\n": ""}, {"リブの高さ（中ほど）", "体積"}),
            ("リブが 2 倍厚い", {"extrude(rib, 2.5": "extrude(rib, 5"}, {"リブの厚さと位置"}),
            ("垂直の板の穴が貫通しない", {"Pos(0, y, 35) * Rot(0, 90, 0) * Cylinder(3.3, 30)": "Pos(-13, y, 35) * Rot(0, 90, 0) * Cylinder(3.3, 30)"}, {"穴の貫通"}),
            ("穴の距離を外の面から測った", {"Pos(35, y, 0)": "Pos(30, y, 0)"}, {"水平の板の穴（Z 方向）"})],
    "E04": [("ピッチ円の直径を半径と読んだ", {"PolarLocations(45,": "PolarLocations(52,"}, {"ピッチ円の径"}),
            ("等間隔でない", {'PolarLocations(45, p["count"])': 'PolarLocations(45, p["count"], angular_range=350)'}, {"等分"}),
            ("穴が 1 つ多い", {'"count": 6': '"count": 7'}, {"ボルト穴の数と径", "等分"})],
    "E05": [("座が 0.5 mm 浅い", {"Pos(0, 0, 8)": "Pos(0, 0, 8.5)"}, {"座の径と深さ"}),
            ("座の径が 0.1 mm 大きい", {"Cylinder(20, 30": "Cylinder(20.05, 30"}, {"座の径と深さ"}),
            ("逃がし穴が無い", {" - Cylinder(15, 50)": ""}, {"逃がし穴"})],
    "E06": [("底が厚い", {"Pos(0, 0, w)": "Pos(0, 0, w + 1)"}, {"底の肉厚と、上が開いていること"}),
            ("上がふさがった", {"60, align=up)}}": "36, align=up)}}"}, {"底の肉厚と、上が開いていること"}),
            ("外寸ではなく内寸を 80×60 にした", {"Box(80, 60, 40, align=up)": "Box(84, 64, 40, align=up)", "80 - 2 * w, 60 - 2 * w": "80, 60"}, {"外形"})],
    "E07": [("隙間が両側で 0.2", {"75.6, 55.6": "75.8, 55.8"}, {"箱との隙間（片側）"}),
            ("縁の中が詰まっている", {" - Box(71.6, 51.6, 5, align=up)": ""}, {"縁の位置と肉厚（X）", "天板の厚さ"})],
    "E08": [("歯が 1 枚多い", {"tooth_count=20": "tooth_count=21"}, {"歯数"}),
            ("圧力角が 14.5 度", {"pressure_angle=20": "pressure_angle=14.5"}, {"歯の形（圧力角 20 度）"}),
            ("歯のない円板", {"SpurGear(module=2, tooth_count=20, pressure_angle=20, thickness=10)": "Cylinder(22, 10)"}, {"歯数"})],
    "E09": [("角度を片側と読んだ", {'p["angle"] / 2': 'p["angle"]'}, {"溝の角度"}),
            ("溝の幅を外周で 8.5 にした", {"4.25 + 5 * t": "4.25", "4.25 - 6 * t": "4.25 - 11 * t"}, {"有効径 70 での溝の幅"})],
    "E10": [("中が詰まっている", {"(Circle(10) - Circle(8))": "Circle(10)"}, {"外径と肉厚: 1 本目", "体積"}),
            ("曲げの半径が 35", {"radius=30": "radius=35"}, {"外径と肉厚: 1 つ目の曲がり"}),
            ("最後の曲がりが下向き", {"100, 80)": "100, -80)"}, {"外径と肉厚: 2 つ目の曲がり"})],
    "E11": [("穴が動いていない", {'p["width"] - 2 * p["margin"]': "80"}, {"穴の位置（各辺から 10）"}),
            ("丸みも変えた", {'"corner_r": 5': '"corner_r": 7.5'}, {"四隅の丸み"})],
    "E12": [("6 個のまま", {'"count": 8': '"count": 6'}, {"ボルト穴の数と径"}),
            ("穴の径も変えた", {"Cylinder(4.5": "Cylinder(4"}, {"ボルト穴の数と径"})],
    "E13": [("外寸も増えた", {"Box(80, 60, 40, align=up)": "Box(82, 62, 41, align=up)", "80 - 2 * w, 60 - 2 * w": "76, 56"}, {"外形"}),
            ("底だけ 2 mm のまま", {"Pos(0, 0, w)": "Pos(0, 0, 2)"}, {"底の肉厚と、上が開いていること"})],
    **machine_answers.WRONG,
}


def spoil(code, changes):
    """正解の一部を置き換える。組立は、JSON の文字にして置き換える。"""
    if isinstance(code, dict):
        return json.loads(spoil(json.dumps(code, ensure_ascii=False), changes))
    for old, new in changes.items():
        assert old in code, old
        code = code.replace(old, new)
    return code
