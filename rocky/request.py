"""Core から届いた依頼文（例「平歯車、モジュール2、20歯」）から、部品と寸法を読み取る。

LLM は使わず、決まった言い方だけを読む。分からない物を推測で埋めると、利用者は間違いに
気づけない。読めなかった数、標準のままにした寸法、作れない種類は、必ず言葉で返す。
"""

import re
import unicodedata

from . import catalog

MAX_TEXT = 1000
N = r"(\d+(?:\.\d+)?)"
U = r"\s*(mm|cm|m|ミリ|センチ|メートル)?(?![a-z])"
SCALE = {"cm": 10, "センチ": 10, "m": 1000, "メートル": 1000}

# 部品を表す言葉。「軸穴」「ボルト穴」のような、別の部品の説明に出る言い方は除く。
WORDS = {
    "spur_gear": r"歯車|ギア|ギヤ|\bgears?\b",
    "shaft": r"シャフト|(?<!主)軸(?!受|穴|径|方向|間|付)|丸棒|\bshafts?\b(?!\s*(?:holes?|bore|dia))|\bround bar\b",
    "bracket": r"ブラケット|l字|\bbrackets?\b",
    "plate": r"プレート|板(?!厚|ばね|バネ)|\bplates?\b",
    "cap_screw": r"ボルト(?!穴)|(?:ねじ|ネジ)(?!穴|山)|スクリュー|\b(?:screws?|bolts?)\b(?!\s*(?:holes?|pattern|circle))",
    "hex_nut": r"ナット|\bnuts?\b",
    "washer": r"座金|ワッシャ|\bwashers?\b",
    "bearing": r"軸受|ベアリング|\bbearings?\b",
    "spring": r"(?:ばね|バネ|スプリング)(?!\s*(?:座金|ワッシャ|ピン|鋼))|コイル(?!\s*径)|\bsprings?\b(?!\s*(?:washer|pin|steel))",
}
# 同じ言葉で呼ばれるが、ここでは作れない種類。
OTHER_KINDS = {
    "spur_gear": r"傘|かさ歯車|はすば|ウォーム|内歯|ラック|遊星|bevel|helical|worm|internal|\brack\b|planetary",
    "cap_screw": r"六角ボルト|\bhex(?:agon)?(?:\s+head)?\s+(?:bolt|screw)|皿|なべ|トラス|ボタン|止めねじ|イモねじ|木ねじ|タッピング"
                 r"|button|flat\s?head|countersunk|set screw|wood screw|eye ?bolt",
    "hex_nut": r"蝶|袋ナット|フランジ|ロックナット|\b(?:wing|flange|lock|cap|square)\s?nut",
    "washer": r"ばね座金|スプリング|歯付|spring|\block\s?washer",
    "bearing": r"スラスト|ころ|ニードル|すべり|滑り|ピロー|アンギュラ|自動調心|thrust|roller|needle|plain|pillow|angular",
    "spring": r"引張|引っ張|引きばね|ねじり|トーション|板ばね|板バネ|皿ばね|皿バネ|渦巻|ぜんまい|円錐|空気|ガス|tension|extension|torsion|leaf|disc|belleville|conical|\bgas\b",
}
MATERIALS = {
    "aluminium": r"a\s?(?:2017|5052|6061|6063|7075)\b|アルミ(?:ニウム)?|alumini?um",
    "brass": r"真鍮|黄銅|brass",
    "pom": r"\bpom\b|ジュラコン|ポリアセタール|acetal|delrin",
    "abs": r"\babs\b|abs樹脂",
    "steel": r"s\d\dc|ss\s?400|scm\s?\d+|\bsw[pc]\b|ピアノ線|music wire|鋼|スチール|鉄|\bsteel\b|\biron\b",
}
NO_MATERIAL = (r"ステンレス(?:鋼)?|sus\s?\d*|stainless(?:\s+steel)?(?:\s*\d{3})?|鋳鉄|cast iron|チタン|titanium|銅|copper"
               r"|ナイロン|nylon|樹脂|プラスチック|plastic|木製|wood(?:en)?")

THICK = r"厚さ|厚み|板厚|thickness"
# 寸法ごとの (名詞, 数の後だけに付く英語)。名詞は「幅80」「width 80」「80 mm width」と読む。
FIELDS = {
    "spur_gear": {"thickness": (r"歯幅|歯厚|幅|face width|width|" + THICK, "wide|thick"),
                  "bore": (r"軸穴の?径|軸穴|軸径|穴径|内径|穴|bore(?: diameter)?|(?:shaft )?hole(?: diameter)?|shaft diameter", None)},
    "plate": {"width": (r"横幅|幅|横|width", "wide"), "depth": (r"奥行き?|縦|長さ|depth|length", "long|deep"),
              "thickness": (THICK, "thick"),
              "margin": (r"縁から(?:穴の中心まで)?|margin|edge distance", None),
              "corner": (r"角の丸み|角丸|角r|corner radius|(?<![a-z])r(?=\s?\d)", None),
              "hole": (r"穴の?直径|穴の?径|穴|hole diameter|holes?", None)},
    "bracket": {"legs": (r"足の?長さ|脚の?長さ|一辺|leg length|legs?", None), "width": (r"幅|width", "wide"),
                "thickness": (THICK, "thick"), "hole": (r"穴の?直径|穴の?径|穴|hole diameter|holes?", None)},
    "shaft": {"d1": (r"太い側の?(?:直径|径)|大径", None), "d2": (r"細い側の?(?:直径|径)|小径", None),
              "l1": (r"太い側の?長さ", None), "l2": (r"細い側の?長さ", None),
              "dia": (r"直径|外径|軸径|径|diameter|dia\.?", None), "length": (r"全長|長さ|length", "long")},
    "cap_screw": {"length": (r"首下の?長さ|首下|呼び長さ|長さ|length", "long")},
    "spring": {"wire_d": (r"線の?(?:直径|径|太さ)|線材径|wire (?:diameter|dia\.?)|wire", None),
               "mean": (r"(?:コイル)?(?:平均径|中心径)|mean (?:coil )?diameter", None), "inner": (r"(?:コイル)?内径|inner diameter|\bid\b", None),
               "outer_d": (r"(?:コイル)?外径|コイル径|outer diameter|\bod\b|直径|diameter", None),
               "length": (r"自由長さ?|自由高さ|全長|長さ|高さ|free length|length", "long")},
    "bearing": {"inner": (r"内径|bore(?: diameter)?|inner diameter|\bid\b", None),
                "outer": (r"外径|outer diameter|\bod\b", None), "width": (r"幅|width", "wide")},
}
GRID = {1: (1, 1), 2: (2, 1), 3: (3, 1), 4: (2, 2), 6: (3, 2), 8: (4, 2), 9: (3, 3)}


def _search(pattern, text):
    """語の境目は英数字だけで見る（「pom製」の pom を 1 語と読む）。"""
    return re.search(pattern, text, re.ASCII)


class _Reader:
    """文を少しずつ読む。読んだ所は空白にして、同じ数を二度使わない。"""

    def __init__(self, text):
        self.rest = text

    def take(self, pattern):
        m = _search(pattern, self.rest)
        if m:
            self.rest = self.rest[:m.start()] + "\0" * (m.end() - m.start()) + self.rest[m.end():]
        return m

    def fields(self, spec):
        out = {}

        def put(key, pattern):
            if key not in out and (m := self.take(pattern)):
                out[key] = _mm(m[1], m[2])

        # 「8 mm bore 10 mm wide」の 10 を bore が取らないよう、数の後にだけ付く語を先に読む。
        for key, (_, after) in spec.items():
            if after:
                put(key, rf"{N}{U}[\s-]*(?:{after})\b")
        for key, (noun, _) in spec.items():
            put(key, rf"(?:{noun})\s*(?:[:=はが]|of|is)?\s*φ?\s*{N}{U}(?!\s*(?:つ|個|箇所|[かヶ]所))")
        for key, (noun, _) in spec.items():
            put(key, rf"φ?{N}{U}\s*(?:の\s*(?:{noun})|(?<=[\sm])(?:{noun})(?![\w]))")
        return out


def _mm(number, unit):
    return round(float(number) * SCALE.get(unit, 1), 6)


def _show(value):
    return f"{value:g}" if isinstance(value, float) else str(value)


def _find_part(text):
    # 「M6ボルト用の座金」「holes for M5 bolts」の、相手の部品の名前は見ない。
    text = re.sub(r"[^\s、,。・]*?用の?|\bfor\b[^,、。;]*", " ", text, flags=re.ASCII)
    found = {part for part, words in WORDS.items() if _search(words, text)}
    if "bracket" in found:
        found.discard("plate")  # 「L字の板」
    return found


def _count(reader):
    if reader.take(r"穴(?:なし|無し|は無|はな)|\b(?:no|without) holes?\b"):
        return 0
    m = (reader.take(r"穴[^\d、,。]{0,6}(\d+)\s*(?:つ|個|箇所|[かヶ]所)") or reader.take(r"(\d+)\s*(?:つ|個|箇所|[かヶ]所)の?[^\d、,。]{0,8}穴")
         or reader.take(r"\b(\d+)\s+(?!mm|cm|m\b)(?:[a-z]+\s+){0,2}(?=holes?\b)"))
    return int(m[1]) if m else None


def _box(reader):
    m = reader.take(rf"{N}{U}\s*[x×*]\s*{N}{U}\s*[x×*]\s*{N}{U}")
    if not m:
        return None
    last = m[6]  # 「80x50x5 mm」は全部 mm
    return [_mm(m[i], m[i + 1] or last) for i in (1, 3, 5)]


def _read_gear(r, notes):
    p = {}
    if m := r.take(rf"(?:モジュール|\bmodule|\bmod\.?|\bm\s*=)\s*[:=は]?\s*{N}"):
        p["module"] = float(m[1])
    if m := r.take(r"歯数\s*[:=はが]?\s*(\d+)\s*枚?") or r.take(r"(\d+)\s*(?:枚歯|枚|歯(?!幅|厚)|-?\s*(?:teeth|tooth)\b|t\b)"):
        p["teeth"] = int(m[1])
    p |= r.fields(FIELDS["spur_gear"])
    if "bore" not in p and ("module" in p or "teeth" in p):
        # 小さい歯車では標準の軸穴が入らない。歯元が残る大きさまで下げる。
        room = p.get("module", 2) * (p.get("teeth", 20) - 4.5)
        if 1 <= room < 8:
            p["bore"] = int(room * 2) / 2
            notes.append(f"軸穴の指定が無く、標準の 8 mm は入らないので {p['bore']:g} mm にしました")
    return p


def _read_plate(r, notes):
    p, count = {}, _count(r)
    if box := _box(r):
        p = dict(zip(("width", "depth", "thickness"), box))
    p |= r.fields(FIELDS["plate"])
    if "hole" not in p and (m := r.take(rf"φ\s*{N}{U}")):
        p["hole"] = _mm(m[1], m[2])
    if count == 0:
        p["nx"] = p["ny"] = 0
    elif count in GRID:
        p["nx"], p["ny"] = GRID[count]
    elif count:
        notes.append(f"穴 {count} 個の並べ方は決められません。穴の数を入れてください")
    small = min(p.get("width", 80), p.get("depth", 50))
    if small < 40:  # 小さい板では、標準の縁の距離と角の丸みが入らない
        p.setdefault("margin", max(1.0, int(small / 4 * 2) / 2))
        p.setdefault("corner", int(p["margin"]) / 2)
    return p


def _read_bracket(r, notes):
    p = r.fields(FIELDS["bracket"])
    if "legs" in p:
        p["leg_a"] = p["leg_b"] = p.pop("legs")
    return p


def _read_shaft(r, notes):
    p = r.fields(FIELDS["shaft"])
    dia, length = p.pop("dia", None), p.pop("length", None)
    phi = []
    while m := r.take(rf"φ\s*{N}{U}"):
        phi.append(_mm(m[1], m[2]))
    if dia is None and phi:
        dia = phi.pop(0)
    if dia is not None and "d1" not in p:
        p["d1"] = dia
        p.setdefault("d2", phi.pop(0) if phi else dia)
        if p["d1"] == p["d2"]:
            notes.append("同じ太さの軸なので、太い側と細い側を同じ径にしました")
    if length is not None and not {"l1", "l2"} & set(p):
        if p.get("d1") == p.get("d2") and "d1" in p:
            p["l1"] = p["l2"] = length / 2
        else:
            notes.append(f"全長 {length:g} mm だけでは段の位置が決まりません。それぞれの長さを入れてください")
    return p


def _read_thread(part):
    def read(r, notes):
        p = {}
        options = next(d["options"] for d in catalog.PARTS[part]["params"] if d["key"] == "size")
        m = r.take(rf"(?<![a-z])m\s?{N}(?:\s*[x×-]\s*{N})?(?:\s*[x×]\s*{N})?")
        if m:
            name, second, third = m[1], m[2], m[3]
            hit = next((o for o in options if o.split("-")[0] == f"M{float(name):g}"), None)
            if hit:
                p["size"] = hit
            else:
                notes.append(f"M{name} は作れません（{options[0].split('-')[0]}〜{options[-1].split('-')[0]}）")
            # 「M6x20」は長さ、「M6x1x20」はピッチと長さ。3 未満なら長さでなくピッチと読む。
            pitch, length = (second, third) if third else (None, second) if second and float(second) >= 3 else (second, None)
            if pitch and hit and "-" in hit and float(pitch) != float(hit.split("-")[1]):
                notes.append(f"ピッチ {pitch} は作れないので、並目の {hit.split('-')[1]} にしました")
            if length and part == "cap_screw":
                p["length"] = float(length)
            elif length:
                notes.append(f"読み取っていない数があります: {length}")
        if part == "cap_screw":
            p |= r.fields(FIELDS["cap_screw"])
        return p
    return read


def _read_bearing(r, notes):
    if m := r.take(r"(?<![\d.])(" + "|".join(catalog.BEARING) + r")(?:zz|2rs|rs|z|dd)?(?![\d.])"):
        return {"size": m[1]}
    box = _box(r)
    want = dict(zip(("inner", "outer", "width"), box)) if box else {}
    want |= r.fields(FIELDS["bearing"])
    keys = ("inner", "outer", "width")
    hit = [n for n, dims in catalog.BEARING.items() if want and all(dims[keys.index(k)] == v for k, v in want.items())]
    if len(hit) == 1:
        return {"size": hit[0]}
    if want:
        notes.append("その寸法に当たる呼び番号を 1 つに決められません。選んでください" if hit else "その寸法の軸受はありません")
    return {}


def _read_spring(r, notes):
    p = {}
    for pattern, ends in ((rf"総巻き?数\s*[:=はが]?\s*{N}\s*巻?き?", 2), (rf"{N}\s*total (?:coils?|turns?)\b", 2), (rf"(?:有効)?巻き?数\s*[:=はが]?\s*{N}\s*巻?き?", 0),
                          (rf"{N}\s*(?:巻き?|(?:active )?(?:coils?|turns?)\b)", 0)):
        if "coils" not in p and (m := r.take(pattern)):
            p["coils"] = float(m[1]) - ends
            if ends:
                notes.append(f"総巻数 {float(m[1]):g} から両端の座巻 2 を引いて、有効巻数 {p['coils']:g} にしました")
    p |= r.fields(FIELDS["spring"])
    if not {"outer_d", "mean", "inner"} & set(p) and (m := r.take(rf"φ\s*{N}{U}")):
        p["outer_d"] = _mm(m[1], m[2])
    for key, title, sign in (("mean", "中心径", 1), ("inner", "内径", 2)):
        value = p.pop(key, None)
        if value is None:
            continue
        outer = value + sign * p.get("wire_d", 2)
        if "outer_d" not in p:
            p["outer_d"] = outer
            notes.append(f"{title} {value:g} mm と線径から、外径を {outer:g} mm にしました")
        elif abs(p["outer_d"] - outer) > 0.01:
            notes.append(f"{title} {value:g} mm は、外径と線径に合いません（外径を使います）")
    return p


READERS = {"spur_gear": _read_gear, "plate": _read_plate, "bracket": _read_bracket, "shaft": _read_shaft,
           "cap_screw": _read_thread("cap_screw"), "hex_nut": _read_thread("hex_nut"), "washer": _read_thread("washer"),
           "bearing": _read_bearing, "spring": _read_spring}


def suggest(text):
    """{part, material, params, read, assumed, notes}。part が None なら利用者が選ぶ。"""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("依頼文がありません")
    if len(text) > MAX_TEXT:
        raise ValueError("依頼文が長すぎます")
    text = re.sub("[ø⌀]", "φ", unicodedata.normalize("NFKC", text).lower())
    text = re.sub(r"(?<=[\d\smc])[x*](?=\s*\d)", "×", text)  # 「80x50」
    empty = {"part": None, "material": None, "params": {}, "read": [], "assumed": []}
    found = _find_part(text)
    if len(found) != 1:
        titles = "・".join(catalog.PARTS[k]["title"] for k in WORDS if k in found)
        return {**empty, "notes": [f"どの部品か決められません（{titles}）。Assets から選んでください" if found
                                   else "今ある部品には当てはまりません。近い物があれば Assets から選んでください"]}
    part = found.pop()
    title = catalog.PARTS[part]["title"]
    if part in OTHER_KINDS and _search(OTHER_KINDS[part], text):
        return {**empty, "notes": [f"この種類はまだ作れません（作れるのは{title}だけです）"]}

    notes, r = [], _Reader(text)
    if part == "cap_screw" and not _search(r"六角穴|キャップ|socket|\bcap\b", text):
        notes.append("種類の指定が無いので、六角穴付きボルトで始めます")
    material = None
    if m := r.take(NO_MATERIAL):
        notes.append(f"材質「{m[0]}」は登録がありません。近い物を選んでください")
    else:
        material = next((k for k, words in MATERIALS.items() if r.take(words)), None)
    given = READERS[part](r, notes)
    left = re.findall(N, r.rest)
    if left:
        notes.append("読み取っていない数があります: " + "、".join(left))

    read, assumed, params = [], [], {}
    if material:
        read.append("材質 " + catalog.MATERIALS[material]["title"])
    else:
        assumed.append("材質 " + catalog.MATERIALS[catalog.PARTS[part]["material"]]["title"])
    for d in catalog.PARTS[part]["params"]:
        params[d["key"]] = value = given.get(d["key"], d["default"])
        (read if d["key"] in given else assumed).append(f"{d['title']} {_show(value)} {d.get('unit', '')}".rstrip())
    spec = {"part": part, "material": material or catalog.PARTS[part]["material"], "params": params}
    try:
        spec = catalog.normalize(spec)
    except ValueError as e:
        notes.append(f"このままでは作れません: {e}")
    return {**spec, "read": read, "assumed": assumed, "notes": notes}
