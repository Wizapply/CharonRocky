"""部品の一覧と、寸法の約束。

ここは build123d を読み込まない（読み込みに数秒から数十秒かかるため、画面はこれだけで出す）。
形を作るのは shapes.py。期待値をここに置くのは、形を作るコードと別の根拠で照合するため。
"""

import math

REVISION = 2  # 形の作り方を変えたら上げる（作り置きを使い回さない）

MATERIALS = {
    # 密度 kg/m3、色（sRGB）、金属、粗さ。metal を 1 にすると、映り込む物の少ない Core の
    # シーンでほぼ黒く見えるため、色が分かる値にしている。
    # shear は、ばねに使う線の横弾性係数 (MPa)。ばねに使えない材質には書かない。
    "steel": {"title": "鋼", "density": 7850, "shear": 78500, "color": [0.62, 0.64, 0.67], "metal": 0.35, "rough": 0.42},
    "aluminium": {"title": "アルミ", "density": 2700, "color": [0.80, 0.81, 0.83], "metal": 0.35, "rough": 0.45},
    "brass": {"title": "真鍮", "density": 8500, "shear": 39000, "color": [0.80, 0.65, 0.33], "metal": 0.4, "rough": 0.4},
    "iron": {"title": "鋳鉄", "density": 7200, "color": [0.36, 0.38, 0.40], "metal": 0.3, "rough": 0.6},
    "copper": {"title": "銅", "density": 8960, "color": [0.78, 0.47, 0.33], "metal": 0.4, "rough": 0.4},
    "rubber": {"title": "ゴム", "density": 1200, "color": [0.13, 0.13, 0.14], "metal": 0.0, "rough": 0.9},
    "pom": {"title": "樹脂（POM）", "density": 1410, "color": [0.90, 0.90, 0.88], "metal": 0.0, "rough": 0.55},
    "abs": {"title": "樹脂（ABS）", "density": 1050, "color": [0.22, 0.42, 0.72], "metal": 0.0, "rough": 0.6},
}

# 照合に使う寸法 (mm)。広く公開されている呼び寸法で、規格の原本とは照合していない。
# ねじ: 頭の径（ローレットの最大）, 頭の高さ
CAP_SCREW = {"M3-0.5": (5.68, 3), "M4-0.7": (7.22, 4), "M5-0.8": (8.72, 5), "M6-1": (10.22, 6),
             "M8-1.25": (13.27, 8), "M10-1.5": (16.27, 10), "M12-1.75": (18.27, 12)}
# ナット: 二面幅, 高さ
HEX_NUT = {"M3-0.5": (5.5, 2.4), "M4-0.7": (7, 3.2), "M5-0.8": (8, 4.7), "M6-1": (10, 5.2),
           "M8-1.25": (13, 6.8), "M10-1.5": (16, 8.4), "M12-1.75": (18, 10.8)}
# 座金: 外径, 厚さの下限, 厚さの上限
WASHER = {"M3": (7, 0.45, 0.55), "M4": (9, 0.7, 0.9), "M5": (10, 0.9, 1.1), "M6": (12, 1.4, 1.8),
          "M8": (16, 1.4, 1.8), "M10": (20, 1.8, 2.2), "M12": (24, 2.3, 2.7)}
# 軸受: 呼び番号 → 内径, 外径, 幅
BEARING = {"623": (3, 10, 4), "624": (4, 13, 5), "625": (5, 16, 5), "626": (6, 19, 6),
           "608": (8, 22, 7), "6000": (10, 26, 8), "6200": (10, 30, 9)}


# ---- 圧縮コイルばね（両端に 1 巻ずつの座巻。クローズドエンド、研削なし）------------------------
TIGHT = 1.05  # 線どうしの間に残すすき間。密着長のこの倍までしか縮めない


def spring_solid(wire_d, coils):
    """密着長 (mm)。coils は有効巻数。"""
    return wire_d * (coils + 3)


def spring_rate(material, wire_d, outer_d, coils):
    """ばね定数 (N/mm)。その材質の横弾性係数が無ければ None。"""
    shear = MATERIALS[material].get("shear")
    return shear and shear * wire_d ** 4 / (8 * (outer_d - wire_d) ** 3 * coils)


def spring_need(wire_d, outer_d, length, coils):
    """作れない寸法なら ValueError。"""
    _need(wire_d > 0 and outer_d >= 4 * wire_d, f"ばねの外径（{outer_d:g}）は、線径（{wire_d:g}）の 4 倍以上にしてください")
    _need(2 <= coils <= 100, f"ばねの有効巻数（{coils:g}）は 2〜100 にしてください")
    least = spring_solid(wire_d, coils)
    _need(length >= least * TIGHT - 1e-9, f"ばねの長さ {length:.4g} mm が短すぎます。密着長は {least:.4g} mm（線径 ×（有効巻数 + 3））で、その {TIGHT} 倍の {least * TIGHT:.4g} mm より縮められません")


def num(key, title, default, lo, hi, step=1.0, unit="mm", integer=False):
    return {"key": key, "title": title, "type": "int" if integer else "number",
            "default": default, "min": lo, "max": hi, "step": step, "unit": unit}


def pick(key, title, options, default):
    return {"key": key, "title": title, "type": "choice", "options": list(options), "default": default}


def near(name, expected, tol, unit="mm"):
    return {"name": name, "min": expected - tol, "max": expected + tol, "expected": expected, "unit": unit}


def between(name, lo, hi, unit="mm"):
    return {"name": name, "min": lo, "max": hi, "expected": None, "unit": unit}


def _need(ok, message):
    if not ok:
        raise ValueError(message)


def _plate(p):
    edge = p["margin"] - p["hole"] / 2
    _need(p["corner"] <= min(p["width"], p["depth"]) / 2 - 0.01, "角の丸みが大きすぎます")
    count = p["nx"] * p["ny"]
    if count:
        _need(edge >= 0.5, "穴が縁に近すぎます。縁からの距離を広げてください")
        for n, size, label in ((p["nx"], p["width"], "幅"), (p["ny"], p["depth"], "奥行")):
            span = size - 2 * p["margin"]
            _need(span >= 0, f"{label}が足りず、穴が並びません")
            _need(n == 1 or span / (n - 1) >= p["hole"] + 0.5, f"{label}方向の穴どうしが重なります")
        r, m = p["corner"], p["margin"]
        if r > m and p["nx"] > 1 and p["ny"] > 1:
            _need(r - math.hypot(r - m, r - m) >= p["hole"] / 2 + 0.5, "角の丸みに穴がかかります")
    area = p["width"] * p["depth"] - (4 - math.pi) * p["corner"] ** 2 - count * math.pi * p["hole"] ** 2 / 4
    return [near("幅", p["width"], 0.01), near("奥行", p["depth"], 0.01), near("厚さ", p["thickness"], 0.01),
            near("体積", area * p["thickness"], area * p["thickness"] * 1e-4, "mm³"),
            near("穴の数", count, 0, "個")]


def _bracket(p):
    t, d = p["thickness"], p["hole"]
    _need(t < min(p["leg_a"], p["leg_b"]) / 2, "板が厚すぎます")
    _need(p["width"] / 2 >= d + 1.0, "幅に対して穴が大きすぎます")
    for leg in (p["leg_a"], p["leg_b"]):
        _need((leg - t) / 2 >= d / 2 + 0.5, "足の長さに対して穴が大きすぎます")
    volume = p["width"] * t * (p["leg_a"] + p["leg_b"] - t) - 4 * math.pi * d * d / 4 * t
    return [near("足A", p["leg_a"], 0.01), near("幅", p["width"], 0.01), near("足B", p["leg_b"], 0.01),
            near("体積", volume, volume * 1e-4, "mm³"), near("穴の数", 4, 0, "個")]


def _shaft(p):
    _need(p["d2"] <= p["d1"], "細い側の径は、太い側以下にしてください")
    big, length = p["d1"], p["l1"] + p["l2"]
    volume = math.pi / 4 * (p["d1"] ** 2 * p["l1"] + p["d2"] ** 2 * p["l2"])
    return [near("最大径", big, 0.01), near("最大径（直交）", big, 0.01), near("全長", length, 0.01),
            near("体積", volume, volume * 1e-4, "mm³")]


def _gear(p):
    pitch = p["module"] * p["teeth"]
    _need(p["bore"] <= pitch - 2.5 * p["module"] - 2 * p["module"], "軸穴が大きすぎて歯元が残りません")
    tip = pitch + 2 * p["module"]
    # 奇数歯は外接の箱が歯先円より小さくなる（歯先が真向かいに並ばない）。
    slack = tip * (1 - math.cos(math.pi / p["teeth"])) + 0.02
    return [between("歯先円径", tip - slack, tip + 0.02), between("歯先円径（直交）", tip - slack, tip + 0.02),
            near("歯幅", p["thickness"], 0.01)]


def _screw(p):
    dk, k = CAP_SCREW[p["size"]]
    return [near("頭の径", dk, 0.03), near("頭の径（直交）", dk, 0.03), near("全長", p["length"] + k, 0.03)]


def _nut(p):
    s, m = HEX_NUT[p["size"]]
    return [between("対角", s, s * 1.1548 + 0.02), near("二面幅", s, 0.02), near("高さ", m, 0.02)]


def _washer(p):
    d, lo, hi = WASHER[p["size"]]
    return [near("外径", d, 0.02), near("外径（直交）", d, 0.02), between("厚さ", lo - 1e-6, hi + 1e-6)]


def _bearing(p):
    _, big, width = BEARING[p["size"]]
    return [near("外径", big, 0.02), near("外径（直交）", big, 0.02), near("幅", width, 0.02)]


def _spring(p):
    spring_need(p["wire_d"], p["outer_d"], p["length"], p["coils"])
    mean, d = p["outer_d"] - p["wire_d"], p["wire_d"]
    wire = p["coils"] * math.hypot(math.pi * mean, (p["length"] - 3 * d) / p["coils"]) + 2 * math.pi * mean  # 線の長さ
    volume, slack = math.pi / 4 * d * d * wire, 0.01 + p["outer_d"] * 1e-4
    return [near("外径", p["outer_d"], slack), near("外径（直交）", p["outer_d"], slack), near("長さ", p["length"], slack),
            near("体積", volume, volume * 0.02, "mm³")]


def _spring_facts(p, material):
    rate, solid = spring_rate(material, p["wire_d"], p["outer_d"], p["coils"]), spring_solid(p["wire_d"], p["coils"])
    return [("密着長", f"{solid:.4g} mm（これより縮まない）"),
            ("ばね定数", f"{rate:.4g} N/mm（密着の手前まで縮めると {rate * (p['length'] - solid * TIGHT):.4g} N）" if rate else "この材質では計算できない")]


# expect の先頭 3 つは、外接の箱の X・Y・Z と照合する（shapes の measure）。
PARTS = {
    "plate": {"title": "穴あき板", "icon": "▭", "group": "template", "material": "aluminium", "expect": _plate, "params": [
        num("width", "幅", 80, 5, 1000), num("depth", "奥行", 50, 5, 1000), num("thickness", "厚さ", 5, 0.5, 100, 0.5),
        num("corner", "角の丸み", 5, 0, 200, 0.5), num("hole", "穴径", 5.5, 0.5, 100, 0.1),
        num("nx", "穴の数（幅）", 2, 0, 20, 1, "個", True), num("ny", "穴の数（奥行）", 2, 0, 20, 1, "個", True),
        num("margin", "縁から穴の中心", 10, 1, 200, 0.5)]},
    "bracket": {"title": "L字ブラケット", "icon": "∟", "group": "template", "material": "steel", "expect": _bracket, "params": [
        num("leg_a", "足Aの長さ", 40, 5, 500), num("leg_b", "足Bの長さ", 40, 5, 500), num("width", "幅", 40, 5, 500),
        num("thickness", "厚さ", 4, 0.5, 50, 0.5), num("hole", "穴径（各足2個）", 5.5, 0.5, 50, 0.1)]},
    "shaft": {"title": "段付き軸", "icon": "⌭", "group": "template", "material": "steel", "expect": _shaft, "params": [
        num("d1", "太い側の径", 12, 0.5, 300, 0.5), num("l1", "太い側の長さ", 40, 0.5, 1000),
        num("d2", "細い側の径", 8, 0.5, 300, 0.5), num("l2", "細い側の長さ", 15, 0.5, 1000)]},
    "spur_gear": {"title": "平歯車", "icon": "⚙", "group": "standard", "material": "pom", "expect": _gear, "params": [
        num("module", "モジュール", 2, 0.5, 10, 0.25, ""), num("teeth", "歯数", 20, 12, 120, 1, "枚", True),
        num("thickness", "歯幅", 10, 1, 100), num("bore", "軸穴", 8, 1, 300, 0.5)]},
    "cap_screw": {"title": "六角穴付きボルト", "icon": "🔩", "group": "standard", "material": "steel", "expect": _screw,
                  "note": "ISO 4762。ねじ山は省略した形", "params": [
        pick("size", "呼び", CAP_SCREW, "M6-1"), num("length", "首下の長さ", 20, 4, 150)]},
    "hex_nut": {"title": "六角ナット", "icon": "⬡", "group": "standard", "material": "steel", "expect": _nut,
                "note": "ISO 4032。ねじ山は省略した形", "params": [pick("size", "呼び", HEX_NUT, "M6-1")]},
    "washer": {"title": "平座金", "icon": "◎", "group": "standard", "material": "steel", "expect": _washer,
               "note": "ISO 7089", "params": [pick("size", "呼び", WASHER, "M6")]},
    "bearing": {"title": "深溝玉軸受", "icon": "◉", "group": "standard", "material": "steel", "expect": _bearing,
                "note": "Core では 1 つの剛体になり、内輪と外輪は別々には回らない", "params": [
        pick("size", "呼び番号", BEARING, "608")]},
    "spring": {"title": "圧縮コイルばね", "icon": "🌀", "group": "standard", "material": "steel", "expect": _spring, "facts": _spring_facts,
               "note": "両端に 1 巻ずつの座巻（研削なし）。単体では伸び縮みしない。動く機械の中で伸び縮みさせるには、AI に頼む", "params": [
        num("wire_d", "線径", 2, 0.1, 50, 0.1), num("outer_d", "外径", 16, 0.5, 500, 0.5),
        num("length", "長さ（自由長）", 40, 1, 2000), num("coils", "有効巻数", 6, 2, 100, 0.5, "巻")]},
}


def public():
    """画面へ渡す一覧（関数を除く）。"""
    parts = [{"id": k, **{a: b for a, b in v.items() if a not in ("expect", "facts")}} for k, v in PARTS.items()]
    return {"parts": parts, "materials": [{"id": k, **v} for k, v in MATERIALS.items()]}


def normalize(spec):
    """外から来た設計を検査して、決まった形に揃える。おかしければ ValueError。"""
    _need(isinstance(spec, dict), "設計の形式が正しくありません")
    part = spec.get("part")
    _need(isinstance(part, str) and part in PARTS, "知らない部品です")
    material = spec.get("material", PARTS[part]["material"])
    _need(isinstance(material, str) and material in MATERIALS, "知らない材質です")
    given = spec.get("params", {})
    _need(isinstance(given, dict), "寸法の形式が正しくありません")
    known = {d["key"] for d in PARTS[part]["params"]}
    _need(set(given) <= known, "知らない寸法があります: " + ", ".join(sorted(map(str, set(given) - known))))
    params = {}
    for d in PARTS[part]["params"]:
        v = given.get(d["key"], d["default"])
        if d["type"] == "choice":
            _need(isinstance(v, str) and v in d["options"], f"{d['title']}の選択が正しくありません")
        else:
            _need(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v), f"{d['title']}は数で入れてください")
            _need(d["min"] <= v <= d["max"], f"{d['title']}は {d['min']}〜{d['max']} {d['unit']} で入れてください")
            if d["type"] == "int":
                _need(float(v).is_integer(), f"{d['title']}は整数で入れてください")
                v = int(v)
            else:
                v = float(v)
        params[d["key"]] = v
    PARTS[part]["expect"](params)  # 寸法どうしの矛盾はここで断る
    return {"part": part, "material": material, "params": params}


def expectations(spec):
    return PARTS[spec["part"]]["expect"](spec["params"])
