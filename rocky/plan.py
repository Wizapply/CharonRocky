"""設計の計画（寸法と期待値）と、できた形との照合。

計画は、形のコードを書く前に AI が JSON で出す。ここで検査した後は書き換えない。合否は計測値から
ここで決め、AI の申告は使わない。期待値は寸法の式で受け、計算はこちらで行う（AI の暗算に頼らない）。
"""

import ast
import math
import operator
import re
import unicodedata

from . import catalog

LENGTH_TOLERANCE = 0.01   # mm。寸法、径、位置
MAX_GROUPS = 20           # 直すとき、行き先を書かせる穴・軸・丸みの種類の数
# 割合。期待値は式で正確に出るので締める。0.1 % では、板の角の丸みを忘れても気づけない。
VOLUME_TOLERANCE = 1e-5
ROUND = 0.6               # 一周のうちこれ以上あれば穴・軸と数える（キー溝で欠けた穴は入り、長穴の端は入らない）
_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,39}$")
_AXES = {"x": 0, "y": 1, "z": 2}
_KINDS = {"size", "volume", "hole", "shaft", "round"}


class PlanError(Exception):
    """計画の直し方が分かるように返す失敗。"""


def _need(ok, message):
    if not ok:
        raise PlanError(message)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value) and abs(value) < 1e9


# ---- 式 ---------------------------------------------------------------------
_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
CALLS = {"sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan, "radians": math.radians,
         "degrees": math.degrees, "asin": math.asin, "acos": math.acos, "atan": math.atan, "abs": abs}


def calculate(formula, params):
    """数、または寸法の名前と四則・べき乗・sqrt などの式。Python としては動かさない。"""
    if _number(formula):
        return float(formula)
    _need(isinstance(formula, str) and 0 < len(formula) <= 500, f"数か式を書いてください: {formula!r}"[:200])

    def value(node):
        if isinstance(node, ast.Constant) and _number(node.value):
            return float(node.value)
        if isinstance(node, ast.Name) and (node.id in params or node.id == "pi"):
            return params.get(node.id, math.pi)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return value(node.operand) * (-1 if isinstance(node.op, ast.USub) else 1)
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            return _BINARY[type(node.op)](value(node.left), value(node.right))
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
            power = value(node.right)
            _need(abs(power) <= 6, f"べき乗が大きすぎます: {formula}")
            return value(node.left) ** power
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in CALLS \
                and len(node.args) == 1 and not node.keywords:
            return CALLS[node.func.id](value(node.args[0]))
        name = f"（{node.id} は params にありません）" if isinstance(node, ast.Name) else ""
        raise PlanError(f"式に使えない書き方です: {formula}{name}")
    try:
        result = value(ast.parse(formula.strip(), mode="eval").body)
    except (SyntaxError, ValueError, ArithmeticError, RecursionError, MemoryError) as e:
        raise PlanError(f"式を計算できません: {formula}") from e
    _need(_number(result), f"式の結果が数になりません: {formula}")
    return result


# ---- 依頼文の数 ----------------------------------------------------------------
def request_numbers(text):
    """依頼文に出てくる数。{書かれた数: 同じとみなす値}。cm や m が出てくる文では、mm に直した値も同じとみなす。"""
    text = re.sub("[\u2460-\u2473]", " ", text)  # ①② は指した所の印。寸法ではない（NFKC にかけると 1、2 になる）
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)          # 1,000
    text = re.sub(r"(?<![\d.])1\s*(?=[つ個枚本](?!所))", "", text)  # 「1 個」は寸法ではない
    scales = [1] + [10] * bool(re.search(r"cm|センチ", text)) + [1000] * bool(re.search(r"\d\s*m(?![a-zA-Z0-9])|メートル", text))
    return {float(n): [float(n) * k for k in scales] for n in re.findall(r"\d+(?:\.\d+)?", text)}


def same(value, meanings, old=None):
    """old は直す前の値。「5 mm 厚く」「2 倍に」のように、差や倍率で頼まれた値も同じとみなす。"""
    wanted = list(meanings)
    if old is not None:
        wanted += [v for m in meanings for v in (old + m, old - m, old * m, old / m if m else old)]
    return any(math.isclose(abs(value), abs(m), rel_tol=1e-9) for m in wanted)


# ---- 計画 --------------------------------------------------------------------
def read(data, request, before=None):
    """AI が出した計画を検査し、使う形に揃える。だめなら PlanError。

    before は、今ある部品を直すときの元の部品 {"params", "material", "parts"（計測値）}。
    """
    old = before["params"] if before else {}
    _need(isinstance(data, dict), "計画は JSON のオブジェクトにしてください")
    unknown = set(data) - {"title", "origin", "material", "params", "parts", "checks", "unused"} - ({"changes"} if before else set())
    _need(not unknown, "計画に無い項目です: " + ", ".join(sorted(map(str, unknown))))
    title, origin = data.get("title"), data.get("origin")
    _need(isinstance(title, str) and 0 < len(title) <= 80, "title に部品の名前を書いてください")
    _need(isinstance(origin, str) and 0 < len(origin) <= 300, "origin に、原点と向きの決め方を書いてください")
    material = data.get("material", before["material"] if before else "steel")
    _need(isinstance(material, str) and material in catalog.MATERIALS, "material は次のどれかです: " + ", ".join(catalog.MATERIALS))

    written = request_numbers(request)
    params, sources = {}, {}
    raw = data.get("params")
    _need(isinstance(raw, dict) and (1 if before is None else 0) <= len(raw) <= 100, "params に寸法を書いてください")
    labels = {n: p["title"][:60] for n, p in raw.items() if isinstance(p, dict) and isinstance(p.get("title"), str) and p["title"]}
    for name, p in raw.items():
        _need((_NAME.match(name) or name in old) and name != "pi" and name not in CALLS, f"寸法の名前は英字で始まる英数字にしてください: {name}"[:200])
        p = {k: v for k, v in p.items() if k != "title"} if isinstance(p, dict) else p
        _need(isinstance(p, dict) and set(p) == {"value", "source"} and _number(p["value"])
              and p["source"] in ("user", "assumed", *(["kept"] if before else [])),
              f'{name} は {{"value": 数, "source": "user" か "assumed"' + (' か "kept"' if before else "") + "}} にしてください")
        params[name] = p["value"]
        # 依頼に無い数を「利用者の指定」と名乗らせない。
        asked = p["source"] == "user" and any(same(p["value"], m, old.get(name)) for m in written.values())
        sources[name] = "kept" if name in old and old[name] == p["value"] else "user" if asked else "assumed"

    parts = data.get("parts")
    _need(isinstance(parts, list) and 1 <= len(parts) <= 16, "parts に、作る部品の名前を並べてください")
    had = [p["name"] for p in before["parts"]] if before else []
    _need(all(isinstance(n, str) and (_NAME.match(n) or n in had) for n in parts) and len(set(parts)) == len(parts),
          "parts は、重ならない英数字の名前の並びにしてください")

    checks = data.get("checks")
    _need(isinstance(checks, list) and len(checks) <= 200, "checks に期待値を並べてください")
    ready = [_check(c, i, parts, params, old) for i, c in enumerate(checks, 1)]
    for part in parts:
        for axis in _AXES:
            _need(any(c["part"] == part and c["kind"] == "size" and c["axis"] == axis for c in ready),
                  f"{part} の {axis} 方向の外形（size）が checks にありません")

    unused = data.get("unused", {})
    _need(isinstance(unused, dict) and all(isinstance(v, str) and v for v in unused.values()), 'unused は {"数": "使わない理由"} にしてください')
    used = [(v, old.get(n) if old.get(n) != v else None) for n, v in params.items()] + [(c["count"], None) for c in ready if "count" in c]
    missing = [n for n, m in written.items() if not any(same(v, m, o) for v, o in used) and f"{n:g}" not in unused]
    _need(not missing, "依頼にある数が、params にも count にもありません: " + "、".join(f"{n:g}" for n in missing)
          + "。寸法なら params へ、寸法でなければ unused に理由を書いてください")
    if before:
        _need_explained(data.get("changes", {}), before, params, material, parts, ready)
    mentioned = " ".join(c["words"] for c in ready)
    return {"title": title, "origin": origin, "material": material, "params": params, "sources": sources, "labels": labels, "parts": parts,
            "checks": ready, "unused": {str(k)[:40]: v[:200] for k, v in unused.items()},
            "changed": {n: [v, params.get(n)] for n, v in old.items() if params.get(n) != v},
            "unchecked": [n for n in params if not re.search(rf"\b{re.escape(n)}\b", mentioned)]}


def _need_explained(changes, before, params, material, parts, checks):
    """直すときの計画に、変える物の理由と、今ある穴・軸・丸みの行き先が書いてあるか。"""
    _need(isinstance(changes, dict) and all(isinstance(v, str) and v for v in changes.values()), 'changes は {"名前": "変える理由"} にしてください')
    moved = [f"{n}（今は {v:g}）" for n, v in before["params"].items() if params.get(n) != v and n not in changes]
    moved += [f"部品 {p['name']}" for p in before["parts"] if p["name"] not in parts and p["name"] not in changes]
    if material != before["material"] and "material" not in changes:
        moved.append(f"material（今は {before['material']}）")
    _need(not moved, "今と違うのに changes に理由がありません: " + "、".join(moved) + "。頼まれていないなら、今の値のまま残してください")
    lost = [f"{p['name']} の {_group_text(g)}" for p in before["parts"] if p["name"] in parts for g in _groups(p)[:MAX_GROUPS]
            if not any(_covers(c, p["name"], g, c["d"]) or _covers(c, p["name"], g, c["d_before"]) for c in checks if "d" in c)]
    _need(not lost, "今の形にある次の物が checks にありません: " + "、".join(lost[:8])
          + "。残すなら今の数で、無くすか径を変えるなら count を 0 にして書いてください")


def _check(c, number, parts, params, old):
    where = f"checks の {number} 番目"
    _need(isinstance(c, dict) and isinstance(c.get("kind"), str) and c["kind"] in _KINDS, f"{where}: kind は " + ", ".join(sorted(_KINDS)))
    kind = c["kind"]
    allowed = {"size": {"axis", "value"}, "volume": {"value"}, "round": {"r", "count", "axis"}}.get(
        kind, {"d", "count", "axis", "at", "length"})
    _need(set(c) <= allowed | {"part", "kind"}, f"{where}: {kind} に使えるのは part, " + ", ".join(sorted(allowed)))
    _need(c.get("part") in parts, f"{where}: part が parts にありません")
    axis = c.get("axis")
    _need(axis in _AXES or (axis is None and kind != "size"), f"{where}: axis は x, y, z のどれかです")
    done = {"part": c["part"], "kind": kind, "axis": axis,
            "words": " ".join(str(v) for k, v in c.items() if k not in ("part", "kind", "axis"))}
    if kind in ("size", "volume"):
        done["value"] = calculate(c.get("value"), params)
        _need(done["value"] > 0, f"{where}: value が 0 以下です")
        return done
    twice, formula = (2, c.get("r")) if kind == "round" else (1, c.get("d"))
    done["d"] = twice * calculate(formula, params)
    try:  # 直す前の寸法で計算した径。どの穴の事かを、元の形と突き合わせるため
        done["d_before"] = twice * calculate(formula, {**params, **old})
    except PlanError:
        done["d_before"] = done["d"]
    count = calculate(c.get("count"), params)
    _need(done["d"] > 0 and count == int(count) and 0 <= count <= 200, f"{where}: {'r' if kind == 'round' else 'd'} は正の数、count は 0〜200 の整数です")
    done["count"] = int(count)
    done["length"] = None if c.get("length") is None else calculate(c["length"], params)
    done["at"] = None
    if c.get("at") is not None:
        at = c["at"]
        _need(isinstance(at, list) and len(at) == count and all(isinstance(p, list) and len(p) == 3 for p in at),
              f"{where}: at は、count と同じ数の [x, y, z] にしてください（問わない軸は null）")
        done["at"] = [[None if v is None else calculate(v, params) for v in p] for p in at]
    return done


# ---- 照合 --------------------------------------------------------------------
def _near(a, b):
    return abs(a - b) <= LENGTH_TOLERANCE


def _pair(places, found):
    """決めた位置すべてに、別々の円筒を割り当てられるか。割り当てられなかった位置を返す。"""
    near = [[i for i, c in enumerate(found) if all(v is None or _near(v, c["at"][k]) for k, v in enumerate(p))] for p in places]
    owner = {}

    def take(place, seen):
        for i in near[place]:
            if i not in seen:
                seen.add(i)
                if i not in owner or take(owner[i], seen):
                    owner[i] = place
                    return True
        return False
    return [places[i] for i in range(len(places)) if not take(i, set())]


def _point(p):
    return "(" + ", ".join("-" if v is None else f"{v:.6g}" for v in p) + ")"


def _round_check(c, part):
    title = "穴" if c["kind"] == "hole" else "軸"
    where = f"（{c['axis']} 方向）" if c["axis"] else ""
    if c["kind"] == "round":
        same = [o for o in part["cylinders"] if o["turn"] < ROUND and _near(o["d"], c["d"])
                and (c["axis"] is None or abs(o["axis"][_AXES[c["axis"]]]) > 1 - 1e-6)]
        return [(f"R{c['d'] / 2:g} の丸みの数{where}", len(same) == c["count"], f"{c['count']} か所", f"{len(same)} か所")]
    same = [o for o in part["cylinders"] if o["hole"] == (c["kind"] == "hole") and o["turn"] >= ROUND and _near(o["d"], c["d"])
            and (c["axis"] is None or abs(o["axis"][_AXES[c["axis"]]]) > 1 - 1e-6)]
    rows = [(f"φ{c['d']:g} の{title}の数{where}", len(same) == c["count"], f"{c['count']} 個", f"{len(same)} 個")]
    if c["length"] is not None:
        rows.append((f"φ{c['d']:g} の{title}の長さ", bool(same) and all(_near(o["length"], c["length"]) for o in same),
                     f"{c['length']:.6g} mm", "、".join(f"{o['length']:.6g}" for o in same[:8]) + " mm" if same else "なし"))
    if c["at"]:
        left = _pair(c["at"], same)
        rows.append((f"φ{c['d']:g} の{title}の位置", not left, "、".join(map(_point, (left or c["at"])[:8])),
                     "、".join(_point(o["at"]) for o in same[:8]) if same else "なし"))
    return rows


def judge(plan, built):
    """[{part, name, ok, want, got}]。built は code_build.build_code の結果。"""
    rows = []

    def add(part, name, ok, want, got):
        rows.append({"part": part, "name": name, "ok": bool(ok), "want": want, "got": got})
    made = {p["name"]: p for p in built["parts"]}
    add("", "部品の顔ぶれ", set(made) == set(plan["parts"]), "、".join(plan["parts"]), "、".join(made))
    extra = sorted(set(built["params"]) - set(plan["params"]))
    add("", "計画に無い寸法が PARAMS に無い", not extra, "なし", "、".join(extra) or "なし")
    for name in plan["parts"]:
        part = made.get(name)
        if part is None:
            continue
        add(name, "形が壊れていない", part["valid"], "正常", "正常" if part["valid"] else "不正")
        add(name, "1 つにつながっている", part["solids"] == 1, "1 個", f"{part['solids']} 個")
    for c in plan["checks"]:
        part = made.get(c["part"])
        if part is None:
            add(c["part"], f"{c['kind']} の照合", False, "部品がある", "部品が無い")
        elif c["kind"] == "size":
            got = part["size"][_AXES[c["axis"]]]
            add(c["part"], f"{c['axis']} 方向の外形", _near(got, c["value"]), f"{c['value']:.6g} mm", f"{got:.6g} mm")
        elif c["kind"] == "volume":
            add(c["part"], "体積", abs(part["volume"] - c["value"]) <= c["value"] * VOLUME_TOLERANCE,
                f"{c['value']:.8g} mm³", f"{part['volume']:.8g} mm³")
        else:
            for row in _round_check(c, part):
                add(c["part"], *row)
    return rows


# ---- 直す前と後を比べる --------------------------------------------------------------
def _groups(part):
    """径・種類・向きが同じ円筒をまとめる。"""
    groups = []
    for c in part["cylinders"]:
        kind = "round" if c["turn"] < ROUND else "hole" if c["hole"] else "shaft"
        axis = next((a for a, i in _AXES.items() if abs(c["axis"][i]) > 1 - 1e-6), None)
        for g in groups:
            if g["kind"] == kind and g["axis"] == axis and _near(g["d"], c["d"]):
                g["all"].append(c)
                break
        else:
            groups.append({"kind": kind, "axis": axis, "d": c["d"], "all": [c]})
    return groups


def _group_name(g):
    size = f"R{g['d'] / 2:.6g} の丸み" if g["kind"] == "round" else f"φ{g['d']:.6g} の{'穴' if g['kind'] == 'hole' else '軸'}"
    return f"{size}（{g['axis'] + ' 方向' if g['axis'] else '斜め'}）"


def _group_text(g):
    return f"{_group_name(g)} {len(g['all'])} 個"


def _covers(check, part, group, d):
    return (check["part"] == part and check["kind"] == group["kind"] and _near(d, group["d"])
            and check["axis"] in (None, group["axis"]))


def _like(group, groups):
    return next((g for g in groups if g["kind"] == group["kind"] and g["axis"] == group["axis"] and _near(g["d"], group["d"])), None)


def differences(before, built):
    """[{part, name, before, after}]。測った値のうち、変わった物すべて。"""
    rows, old, new = [], {p["name"]: p for p in before["parts"]}, {p["name"]: p for p in built["parts"]}

    def add(part, name, a, b):
        rows.append({"part": part, "name": name, "before": a, "after": b})
    for name in dict.fromkeys((*old, *new)):
        if name not in old or name not in new:
            add(name, "部品", "ある" if name in old else "無い", "ある" if name in new else "無い")
            continue
        a, b = old[name], new[name]
        for axis, i in _AXES.items():
            if not _near(a["size"][i], b["size"][i]):
                add(name, f"{axis} 方向の外形", f"{a['size'][i]:.6g} mm", f"{b['size'][i]:.6g} mm")
        if not math.isclose(a["volume"], b["volume"], rel_tol=1e-7):
            add(name, "体積", f"{a['volume']:.8g} mm³", f"{b['volume']:.8g} mm³")
        if math.dist(a["center"], b["center"]) > LENGTH_TOLERANCE:
            add(name, "重心", _point(a["center"]), _point(b["center"]))
        was, now = _groups(a), _groups(b)
        for g in was + [g for g in now if _like(g, was) is None]:
            x, y = _like(g, was), _like(g, now)
            x, y = x["all"] if x else [], y["all"] if y else []
            if len(x) != len(y):
                add(name, f"{_group_name(g)}の数", f"{len(x)} 個", f"{len(y)} 個")
                continue
            if _pair([c["at"] for c in x], y):
                add(name, f"{_group_name(g)}の位置", "、".join(_point(c["at"]) for c in x[:8]), "、".join(_point(c["at"]) for c in y[:8]))
            if not all(map(_near, sorted(c["length"] for c in x), sorted(c["length"] for c in y))):
                add(name, f"{_group_name(g)}の長さ", "、".join(f"{c['length']:.6g}" for c in x[:8]), "、".join(f"{c['length']:.6g}" for c in y[:8]))
    return rows


def judge_edit(plan, before, built):
    """直すときだけの照合。計画に書いていない穴などが増えていないか、そもそも何か変わったか。"""
    rows, old = [], {p["name"]: _groups(p) for p in before["parts"]}
    for part in built["parts"]:
        extra = []
        for g in _groups(part):
            was = _like(g, old.get(part["name"], []))
            if not any(_covers(c, part["name"], g, c["d"]) for c in plan["checks"] if "d" in c) and (not was or len(was["all"]) != len(g["all"])):
                extra.append(_group_text(g))
        rows.append({"part": part["name"], "name": "計画に無い穴・軸・丸みが増えていない", "ok": not extra, "want": "なし", "got": "、".join(extra[:8]) or "なし"})
    changed = plan["material"] != before["material"] or bool(differences(before, built))
    rows.append({"part": "", "name": "形か材質が変わった", "ok": changed, "want": "変わる", "got": "変わった" if changed else "元のまま"})
    return rows