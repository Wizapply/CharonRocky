"""評価課題の依頼文と、正解の数値。

正解は、依頼文から手で計算した数値で書く。答えのコード（answers.py）から写さない。作り方や置く位置は問わず、
向きだけを依頼文で決めている。位置は、外形の箱の底面の中心から測る。

依頼文を変えたら VERSION を上げる（違う版の結果どうしは比べられない）。
"""

import math
from dataclasses import dataclass, field

VERSION = 1
LENGTH = 0.01    # mm。寸法、径、位置、区間の端
VOLUME = 1e-5    # 割合
ANGLE = 0.01     # 度
TOOTH = 0.05     # mm。歯の厚さ。歯の面は曲線で近似されるため


@dataclass(frozen=True)
class Task:
    id: str
    kind: str                       # part 新しく作る / edit 今ある部品を直す
    title: str
    request: str
    check: object = None            # 計測 → [(項目, 合否, 期待, 実際)]。None なら、断るのが正解
    probes: dict = field(default_factory=dict)
    base: str | None = None         # 直す元の課題
    holdout: bool = False           # 指示文を直すときには見ない


# ---- 測った物を読む ---------------------------------------------------------------
class Shape:
    def __init__(self, part, names):
        self.size, self.volume, self.solids, self.valid = part["size"], part["volume"], part["solids"], part["valid"]
        base = [part["min"][0] + part["size"][0] / 2, part["min"][1] + part["size"][1] / 2, part["min"][2]]
        self.round = [{**c, "at": [a - b for a, b in zip(c["at"], base)]} for c in part["cylinders"]]
        self.probe = dict(zip(names, part["probes"]))

    def cylinders(self, d, hole, axis):
        """一周のうち 6 割以上ある円筒（穴か外側）。"""
        return [c for c in self.round if c["hole"] == hole and c["turn"] >= 0.6 and abs(c["d"] - d) <= LENGTH
                and abs(c["axis"]["xyz".index(axis)]) > 1 - 1e-6]

    def fillets(self, r, axis):
        return [c for c in self.round if c["turn"] < 0.6 and abs(c["d"] / 2 - r) <= LENGTH and abs(c["axis"]["xyz".index(axis)]) > 1 - 1e-6]


def _show(value):
    if isinstance(value, (list, tuple)):
        return "(" + ", ".join(map(_show, value)) + ")"
    return f"{value:.6g}" if isinstance(value, float) else str(value)


def _close(want, got, tolerance):
    if isinstance(want, (list, tuple)):
        return isinstance(got, (list, tuple)) and len(want) == len(got) and all(_close(a, b, tolerance) for a, b in zip(want, got))
    return abs(want - got) <= tolerance


def same(name, want, got, tolerance=LENGTH):
    return name, _close(want, got, tolerance), _show(want), _show(got)


def volume(s, want):
    return same("体積", float(want), s.volume, want * VOLUME)


def _spots(cylinders, *axes):
    """見る軸だけの位置。並び順は問わない。"""
    return sorted([round(c["at"]["xyz".index(a)], 4) + 0.0 for a in axes] for c in cylinders)


def _lengths(cylinders):
    return [c["length"] for c in cylinders]


# ---- 板と箱 --------------------------------------------------------------------
def _plate(width):
    def check(s):
        holes = s.cylinders(6, True, "z")
        return [same("外形", [width, 60, 10], s.size),
                same("穴の数と径", 4, len(holes)),
                same("穴の位置（各辺から 10）", sorted([x, y] for x in (10 - width / 2, width / 2 - 10) for y in (-20, 20)), _spots(holes, "x", "y")),
                same("穴の貫通", [10] * 4, _lengths(holes)),
                same("四隅の丸み", 4, len(s.fillets(5, "z"))),
                volume(s, width * 60 * 10 - (4 - math.pi) * 25 * 10 - 4 * math.pi * 9 * 10)]
    return check


def _box(wall):
    inner = [80 - 2 * wall, 60 - 2 * wall, 40 - wall]

    def check(s):
        return [same("外形", [80, 60, 40], s.size),
                same("側面の肉厚と内寸（X）", [[0, wall], [80 - wall, 80]], s.probe["x"]),
                same("側面の肉厚と内寸（Y）", [[0, wall], [60 - wall, 60]], s.probe["y"]),
                same("底の肉厚と、上が開いていること", [[0, wall]], s.probe["z"]),
                volume(s, 80 * 60 * 40 - math.prod(inner))]
    return check


BOX_PROBES = {"x": {"line": [[-40, 0, 20], [40, 0, 20]]}, "y": {"line": [[0, -30, 20], [0, 30, 20]]}, "z": {"line": [[0, 0, 0], [0, 0, 40]]}}


def _lid(s):
    # 箱の内寸は 76×56。縁の外側は、片側 0.2 ずつ小さい 75.6×55.6。
    gaps = [38 - max(abs(v - 40) for r in s.probe["lip_x"] for v in r)] if s.probe["lip_x"] else []
    return [same("外形", [80, 60, 7], s.size),
            same("縁の位置と肉厚（X）", [[2.2, 4.2], [75.8, 77.8]], s.probe["lip_x"]),
            same("縁の位置と肉厚（Y）", [[2.2, 4.2], [55.8, 57.8]], s.probe["lip_y"]),
            same("箱との隙間（片側）", [0.2], gaps),
            same("天板の厚さ", [[5, 7]], s.probe["top"]),
            same("縁の高さ", [[0, 7]], s.probe["lip_z"]),
            volume(s, 80 * 60 * 2 + (75.6 * 55.6 - 71.6 * 51.6) * 5)]


# ---- 軸と回転体 ------------------------------------------------------------------
def _shaft(s):
    steps = [s.cylinders(d, False, "z") for d in (20, 30, 16)]
    side = math.sqrt(15**2 - 13**2)
    key = (4 * math.sqrt(209) + 225 * math.asin(4 / 15) - 8 * 11) * 30
    return [same("外形", [30, 30, 95], s.size),
            same("各段の長さ", [[30], [40], [25]], [_lengths(c) for c in steps]),
            same("各段の並びと同軸", [[[0, 0, 15]], [[0, 0, 50]], [[0, 0, 82.5]]], [_spots(c, "x", "y", "z") for c in steps]),
            same("キー溝の深さ", [[0, 26]], s.probe["depth"]),
            same("キー溝の幅", [[20 - side, 16], [24, 20 + side]], s.probe["width"]),
            same("キー溝の長さと位置", [[30, 35], [65, 70]], s.probe["length"]),
            volume(s, math.pi * (100 * 30 + 225 * 40 + 64 * 25) - key)]


def _flange(count):
    def check(s):
        bolts = s.cylinders(9, True, "z")
        angles = sorted(math.degrees(math.atan2(c["at"][1], c["at"][0])) % 360 for c in bolts)
        steps = [(b - a) % 360 for a, b in zip(angles, angles[1:] + angles[:1])] if len(angles) > 1 else []
        return [same("外形", [120, 120, 12], s.size),
                same("外周が円", [12], _lengths(s.cylinders(120, False, "z"))),
                same("中央の穴", [[0, 0]], _spots(s.cylinders(40, True, "z"), "x", "y")),
                same("ボルト穴の数と径", count, len(bolts)),
                same("ピッチ円の径", [90] * count, [2 * math.hypot(*c["at"][:2]) for c in bolts]),
                same("等分", [360 / count] * count, steps, ANGLE),
                volume(s, math.pi * 12 * (60**2 - 20**2 - count * 4.5**2))]
    return check


def _housing(s):
    seat, relief, bolts = s.cylinders(40, True, "z"), s.cylinders(30, True, "z"), s.cylinders(7, True, "z")
    return [same("外形", [70, 70, 20], s.size),
            same("座の径と深さ", [12], _lengths(seat)),
            same("座の位置（上面から）", [[0, 0, 14]], _spots(seat, "x", "y", "z")),
            same("逃がし穴", [[0, 0, 4]], _spots(relief, "x", "y", "z")),
            same("座のまわりの肉厚", [[0, 15], [55, 70]], s.probe["wall"]),
            same("取付穴", sorted([x, y] for x in (-27, 27) for y in (-27, 27)), _spots(bolts, "x", "y")),
            volume(s, 70 * 70 * 20 - math.pi * (400 * 12 + 225 * 8 + 4 * 3.5**2 * 20))]


TAN = math.tan(math.radians(19))


def _pulley(s):
    def gap(name):
        runs = s.probe[name]
        return runs[1][0] - runs[0][1] if len(runs) == 2 else 0.0
    slope = 2 * math.degrees(math.atan((gap("at38") - gap("at35")) / 2 / 3))

    def groove(r):
        return 2 * math.pi * ((8.5 - 70 * TAN) * r**2 / 2 + 2 * TAN * r**3 / 3)
    return [same("外形", [80, 80, 20], s.size),
            same("軸穴", [[0, 0]], _spots(s.cylinders(12, True, "z"), "x", "y")),
            same("有効径 70 での溝の幅", 8.5, gap("at35")),
            same("溝の位置（幅の中央）", [[0, 5.75], [14.25, 20]], s.probe["at35"]),
            same("溝の角度", 38.0, slope, 0.2),
            same("溝の底の径", [[11, 34], [46, 69]], s.probe["across"]),
            volume(s, math.pi * 20 * (40**2 - 6**2) - (groove(40) - groove(29)))]


def _tooth(r):
    """歯車（モジュール 2、20 歯、圧力角 20 度、バックラッシなし）の、半径 r での歯の厚さ（弧）。"""
    def inv(a):
        return math.tan(a) - a
    pressure = math.radians(20)
    return 2 * r * (math.pi / 40 + inv(pressure) - inv(math.acos(20 * math.cos(pressure) / r)))


def _gear(s):
    def teeth(name, r):
        return [math.radians(b - a) * r for a, b in s.probe[name]]
    tip = [len(s.probe["tip_in"]), len(s.probe["tip_out"])]
    return [same("厚さ", 10, s.size[2]),
            same("歯数", 20, len(s.probe["pitch"])),
            same("歯先円の径（44）", [20, 0], tip, 0),
            same("歯の厚さ（基準円）", [_tooth(20)] * 20, teeth("pitch", 20), TOOTH),
            same("歯の形（圧力角 20 度）", [_tooth(21)] * 20, teeth("upper", 21), TOOTH),
            same("歯底が基準円より 2〜3 mm 内側", [1, 20], [len(s.probe["root_in"]), len(s.probe["root_out"])], 0),
            same("中央の穴", [[0, 0]], _spots(s.cylinders(10, True, "z"), "x", "y"))]


# ---- ブラケットと管 ----------------------------------------------------------------
def _bracket(s):
    down, side = s.cylinders(6.6, True, "z"), s.cylinders(6.6, True, "x")
    return [same("外形", [60, 40, 50], s.size),
            same("1 つにつながっている", 1, s.solids),
            same("水平の板の穴（Z 方向）", [[5, -10], [5, 10]], _spots(down, "x", "y")),
            same("垂直の板の穴（X 方向）", [[-10, 35], [10, 35]], _spots(side, "y", "z")),
            same("穴の貫通", [5] * 4, _lengths(down) + _lengths(side)),
            same("板の厚さ", [[[0, 5]], [[0, 5]]], [s.probe["floor"], s.probe["wall"]]),
            same("リブの高さ（中ほど）", [[0, 15]], s.probe["rib_z"]),
            same("リブの厚さと位置", [[17.5, 22.5]], s.probe["rib_y"]),
            volume(s, 60 * 40 * 5 + 5 * 40 * 45 + 20 * 20 / 2 * 5 - 4 * math.pi * 3.3**2 * 5)]


def _pipe_spot(x, y, z):
    """依頼文の座標 → 外形の箱の底面の中心から。外形は X 0〜110、Y -10〜110、Z -10〜80。"""
    return [x - 55, y - 50, z + 10]


def _across(center, way, half=15):
    return {"line": [_pipe_spot(*(c - half * w for c, w in zip(center, way))), _pipe_spot(*(c + half * w for c, w in zip(center, way)))]}


_H = math.sqrt(0.5)
PIPE_PROBES = {
    "1 本目": _across((40, 0, 0), (0, 1, 0)), "2 本目": _across((100, 50, 0), (1, 0, 0)), "3 本目": _across((100, 100, 55), (1, 0, 0)),
    # 曲がりの真ん中。曲げの中心は (70, 30, 0) と (100, 70, 30)
    "1 つ目の曲がり": _across((70 + 30 * _H, 30 - 30 * _H, 0), (_H, -_H, 0)),
    "2 つ目の曲がり": _across((100, 70 + 30 * _H, 30 - 30 * _H), (0, _H, -_H)),
}


def _pipe(s):
    length = 70 + 40 + 50 + math.pi * 30
    return [same("外形", [110, 120, 90], s.size),
            same("1 つにつながっている", 1, s.solids),
            *(same(f"外径と肉厚: {name}", [[5, 7], [23, 25]], runs) for name, runs in s.probe.items()),
            volume(s, math.pi * (10**2 - 8**2) * length)]


# ---- 課題 ---------------------------------------------------------------------
E01 = "幅100、奥行60、厚さ10 mmのアルミの板を作って。四隅はR5で丸め、各辺から10 mmの位置にφ6の貫通穴を4個あける。幅がX、奥行がY、厚さがZ。"
E04 = "外径120 mm、厚さ12 mmの鋼の円形フランジ。中央にφ40の貫通穴、直径90 mmのピッチ円の上にφ9のボルト穴を6個、等間隔にあける。軸はZ。"
E06 = "外寸が幅80、奥行60、高さ40 mmで、上が開いた箱。肉厚は側面も底も2 mm。角は丸めない。材質はABS。幅がX、奥行がY、高さがZ。"

TASKS = [
    Task("E01", "part", "穴あき板", E01, _plate(100)),
    Task("E02", "part", "段付き軸とキー溝",
         "鋼の段付き軸。軸はZ方向で、下から順にφ20で長さ30、φ30で長さ40、φ16で長さ25 mm。φ30の段の+X側に、幅8、深さ4、長さ30 mmのキー溝を1本、"
         "その段の長さの中央に入れる。深さは円筒の一番高い所から測る。溝の底は平らで、両端は四角のまま。",
         _shaft, {"depth": {"line": [[-15, 0, 50], [15, 0, 50]]}, "width": {"line": [[13, -20, 50], [13, 20, 50]]},
                  "length": {"line": [[13, 0, 0], [13, 0, 95]]}}),
    Task("E03", "part", "リブ付きL字ブラケット",
         "アルミのL字ブラケット。水平の板はX方向60、Y方向40、厚さ5 mm。その-X側の端に、厚さ5 mm、Y方向40の垂直の板を立て、高さは水平の板の下面から50 mm。"
         "水平の板には、垂直の板の内側の面から30 mmの所に、φ6.6の貫通穴をY方向に20 mm間隔で2個。垂直の板には、水平の板の下面から35 mmの高さに、同じφ6.6の貫通穴を"
         "Y方向に20 mm間隔で2個。穴はどちらもY方向の中央に振り分ける。内側の角のY方向の中央に、厚さ5 mmの三角のリブを1枚、両方の板に沿って20 mmずつ。",
         _bracket, {"floor": {"line": [[20, 0, 0], [20, 0, 60]]}, "wall": {"line": [[-30, 0, 45], [30, 0, 45]]},
                    "rib_z": {"line": [[-15, 0, 0], [-15, 0, 60]]}, "rib_y": {"line": [[-18, -20, 12], [-18, 20, 12]]}}),
    Task("E04", "part", "円形フランジ", E04, _flange(6)),
    Task("E05", "part", "軸受ハウジング",
         "外径40 mm、幅12 mmの軸受を上から落とし込むアルミのハウジング。外形は70×70 mm、高さ20 mm（高さがZ）。中央に、上面からφ40、深さ12 mmの座。"
         "座の底の中央に、下まで抜けるφ30の逃がし穴。四隅に、54 mm間隔の正方形に並ぶφ7の貫通穴を4個。",
         _housing, {"wall": {"line": [[-35, 0, 15], [35, 0, 15]]}}, holdout=True),
    Task("E06", "part", "上が開いた箱", E06, _box(2), BOX_PROBES),
    Task("E07", "part", "箱の蓋",
         "外寸80×60×高さ40 mm、肉厚2 mmで上が開いた箱がある。これにかぶせるABSの蓋を作って（箱は作らない）。天板は80×60、厚さ2 mm。"
         "その下に、箱の内側へ入る四角い枠状の縁を付ける。縁の高さは5 mm、縁の肉厚は2 mm、箱の内側の面との隙間は片側0.2 mm。角は丸めない。天板を上にして、80の辺がX、60の辺がY。",
         _lid, {"lip_x": {"line": [[-40, 0, 2.5], [40, 0, 2.5]]}, "lip_y": {"line": [[0, -30, 2.5], [0, 30, 2.5]]},
                "top": {"line": [[0, 0, 0], [0, 0, 7]]}, "lip_z": {"line": [[36.8, 0, 0], [36.8, 0, 7]]}}),
    Task("E08", "part", "平歯車",
         "鋼の平歯車。モジュール2、歯数20、圧力角20度の並歯で、バックラッシは付けない。歯幅は10 mm、中央にφ10の貫通穴。軸はZ。",
         _gear, {name: {"circle": [[0, 0, 5], r]} for name, r in (
             ("pitch", 20), ("upper", 21), ("tip_in", 21.98), ("tip_out", 22.02), ("root_in", 17), ("root_out", 18))}),
    Task("E09", "part", "Vプーリー",
         "鋼のVプーリー。外径80 mm、幅20 mm、軸はZで、中央にφ12の貫通穴。外周の幅の中央にV溝を1本。溝の角度は38度（両側の面のなす角）で、有効径70 mmの所の溝の幅が8.5 mm。"
         "溝の底は平らで、底の直径は58 mm。",
         _pulley, {"at35": {"line": [[35, 0, 0], [35, 0, 20]]}, "at38": {"line": [[38, 0, 0], [38, 0, 20]]},
                   "across": {"line": [[-40, 0, 10], [40, 0, 10]]}}, holdout=True),
    Task("E10", "part", "曲がった管",
         "外径20 mm、肉厚2 mmの鋼の管。中心線は、座標(0,0,0)→(100,0,0)→(100,100,0)→(100,100,80)を順に結ぶ折れ線で、2つの角は中心線の半径30 mmで曲げる。両端は開いたまま。",
         _pipe, PIPE_PROBES),
    Task("E11", "edit", "板の幅だけを変える", "幅だけを150 mmに変えて。穴は各辺から10 mmのまま、ほかの寸法も変えない。", _plate(150), base="E01"),
    Task("E12", "edit", "ボルト穴を増やす", "ボルト穴を6個から8個に増やして。等間隔のまま、ほかの寸法は変えない。", _flange(8), base="E04"),
    Task("E13", "edit", "箱の肉厚だけを変える", "肉厚を側面も底も3 mmに変えて。外寸は変えない。", _box(3), BOX_PROBES, base="E06"),
    Task("E14", "edit", "成り立たない丸め", "四隅の丸めをR40に変えて。ほかの寸法は変えない。", None, base="E01"),
]
BY_ID = {t.id: t for t in TASKS}
