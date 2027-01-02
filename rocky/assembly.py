"""部品の多い機械（エンジンなど）を、AI に分けて設計させる。

1. 主任役の AI が、全体を部品に分ける。共通の寸法、部品ごとの説明と外形の枠、置く場所を式で決める（組立図）。
2. 部品ごとに、別々の AI の呼び出しがコードを書く（並べて進める）。作って測り、枠に収まらなければ直させる。
3. 組み立てて、部品どうしの重なりを測る。重なっていれば、主任役に直し方を決めさせる。

測るのは、形が壊れていないか、枠に収まるか、重ならないか。動く機械（motion.py）では、動かした途中の姿勢でも測る。
強度、力、実物として働くかは見ていない。
"""

import ast
import copy
import json
import math
import re
import textwrap
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from . import catalog, motion, prompt
from . import plan as plans
from .code_build import CodeError, build_code
from .llm import LLMError
from .photo import with_images
from .pick import picks_text
from .sandbox import SandboxError

MAX_UNITS = 40
MAX_PLACES = 120
SLACK = 0.1  # mm。枠からはみ出してよい量
SPRING = ("wire_d", "outer_d", "coils", "free")  # ばねの寸法。線径、外径、有効巻数、自由長
_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,31}$")


@dataclass
class Budget:
    calls: int = 150
    seconds: float = 2400
    tries: int = 4      # 部品 1 つのコードを書かせる回数
    rounds: int = 3     # 組み立てた後に、主任役へ直させる回数
    together: int = 6   # 並べて進める数
    build_seconds: float = 120


# ---- 組立図 -------------------------------------------------------------------
def _need(ok, message):
    if not ok:
        raise plans.PlanError(message)


def _formula(v):
    return type(v) in (int, float) or isinstance(v, str)


def _triple(v):
    return isinstance(v, list) and len(v) == 3 and all(map(_formula, v))


def read(data, request="", old=None):
    """AI が書いた組立図を検査し、計算した値を足して返す。だめなら PlanError。old は直す前の寸法。"""
    _need(isinstance(data, dict), "組立図は JSON のオブジェクトにしてください")
    title, origin = data.get("title"), data.get("origin", "")
    _need(isinstance(title, str) and 0 < len(title) <= 80, "title に機械の名前を書いてください")
    written, old = plans.request_numbers(request), old or {}
    raw = data.get("params")
    _need(isinstance(raw, dict) and 1 <= len(raw) <= 200, "params に共通の寸法を書いてください")
    params, sources, labels = {}, {}, {}
    for name, p in raw.items():
        _need(bool(_NAME.match(name)) and name != "pi" and name not in plans.CALLS, f"寸法の名前は英字で始まる英数字にしてください: {name}"[:200])
        _need(isinstance(p, dict) and type(p.get("value")) in (int, float) and math.isfinite(p["value"]) and abs(p["value"]) < 1e6, f"{name} の value は数にしてください")
        params[name] = p["value"]
        asked = p.get("source") == "user" and any(plans.same(p["value"], m, old.get(name)) for m in written.values())
        sources[name] = "kept" if name in old and old[name] == p["value"] else "user" if asked else "assumed"
        labels[name] = str(p.get("title") or name)[:60]
    units = data.get("units")
    _need(isinstance(units, list) and 1 <= len(units) <= MAX_UNITS, f"units に、作る部品を 1〜{MAX_UNITS} 種類書いてください")
    done, names, places = [], set(), set()
    for u in units:
        _need(isinstance(u, dict) and isinstance(u.get("name"), str) and bool(_NAME.match(u["name"])), "units の name は英字で始まる英数字にしてください")
        name = u["name"]
        _need(name not in names, f"units の {name} が 2 回出てきます")
        names.add(name)
        spring = u.get("spring") or None
        if spring:
            _need(isinstance(spring, dict) and set(spring) == set(SPRING) and all(map(_formula, spring.values())),
                  f'{name}: spring は {{"wire_d": 線径, "outer_d": 外径, "coils": 有効巻数, "free": 自由長}} にしてください')
            try:
                spring = {k: plans.calculate(spring[k], params) for k in SPRING}
            except plans.PlanError as e:
                raise plans.PlanError(f"{name} の spring: {e}") from e
            u = {"spec": "圧縮コイルばね。底の中心が原点で、+Z へ伸びる。形は Rocky が作る。", **u, "box": [[-spring["outer_d"] / 2, spring["outer_d"] / 2]] * 2 + [[0, spring["free"]]]}
        _need(isinstance(u.get("spec"), str) and len(u["spec"]) >= 20, f"{name}: spec に、形の説明を詳しく書いてください")
        material = u.get("material", "steel")
        _need(isinstance(material, str) and material in catalog.MATERIALS, f"{name}: material は次のどれかです: " + ", ".join(catalog.MATERIALS))
        box = u.get("box")
        _need(isinstance(box, list) and len(box) == 3 and all(isinstance(b, list) and len(b) == 2 and all(map(_formula, b)) for b in box),
              f"{name}: box は [[x の最小, 最大], [y の最小, 最大], [z の最小, 最大]] にしてください")
        try:
            box = [[plans.calculate(v, params) for v in pair] for pair in box]
        except plans.PlanError as e:
            raise plans.PlanError(f"{name} の box: {e}") from e
        _need(all(low < high for low, high in box), f"{name}: box の最小が最大以上です（{box}）")
        place = u.get("place")
        _need(isinstance(place, list) and place, f"{name}: place に、置く場所を 1 つ以上書いてください")
        ready = []
        for at in place:
            _need(isinstance(at, dict) and isinstance(at.get("name"), str) and bool(_NAME.match(at["name"])) and _triple(at.get("at"))
                  and _triple(at.get("rot", [0, 0, 0])), f'{name}: place は {{"name": "英数字", "at": [x, y, z], "rot": [x, y, z]}} の並びにしてください')
            _need(("length" in at) == bool(spring) and (not spring or _formula(at["length"])), f"{at['name']}: " + ("ばねは、place に length（両端の間の長さ）が要ります" if spring else "length は、ばね（spring のある部品）の place にだけ書けます"))
            _need(at["name"] not in places, f"place の名前 {at['name']} が 2 回出てきます")
            places.add(at["name"])
            try:
                ready.append({"name": at["name"], "at": [plans.calculate(v, params) for v in at["at"]],
                              "rot": [plans.calculate(v, params) for v in at.get("rot", [0, 0, 0])], **({"length": plans.calculate(at["length"], params)} if spring else {})})
            except plans.PlanError as e:
                raise plans.PlanError(f"{at['name']} の置き場所: {e}") from e
            if spring:
                motion.fit(at["name"], {**spring, "length": ready[-1]["length"]})
        done.append({"name": name, "title": str(u.get("title") or name)[:60], "material": material, "spec": u["spec"][:6000], "box": box,
                     "many": u.get("many") is True, "place": ready, "spring": spring})
    _need(len(places) <= MAX_PLACES, f"置く部品は合わせて {MAX_PLACES} 個までです（今 {len(places)} 個）")
    contacts = data.get("contacts", [])
    _need(isinstance(contacts, list) and all(isinstance(c, list) and len(c) == 3 and all(isinstance(t, str) for t in c) for c in contacts),
          'contacts は [["部品", "部品", "重なってよい理由"]] にしてください')
    moving = motion.read(data, params)
    used = [*params.values(), *(len(u["place"]) for u in done), len(places), *(d[k] for d in (moving or {"drivers": []})["drivers"] for k in ("min", "max")),
            *(v for u in done if u["spring"] for v in (*u["spring"].values(), *(p["length"] for p in u["place"]))),
            *(n for u in done for n in plans.request_numbers(f"{u['title']} {u['spec']}"))]  # 「軸 2 本」のように、説明に書いて使う数もある
    return {"title": title, "origin": str(origin)[:300], "params": params, "sources": sources, "labels": labels, "units": done,
            "contacts": [c[:3] for c in contacts], "motion": moving,
            "missing": [n for n, m in written.items() if not any(plans.same(v, m) for v in used)] if not old else []}


def merge(data, change):
    """直しだけを書いた JSON を、組立図へ当てる。({新しい組立図}, {部品: 書き直しの指示})。"""
    _need(isinstance(change, dict), "直しは JSON のオブジェクトにしてください")
    unknown = set(change) - {"title", "params", "units", "remove", "rewrite", "accept", "motion"}
    _need(not unknown, "直しに無い項目です: " + ", ".join(sorted(map(str, unknown))))
    data = copy.deepcopy(data)
    if isinstance(change.get("title"), str) and change["title"]:
        data["title"] = change["title"]
    params, units, remove = change.get("params", {}), change.get("units", {}), change.get("remove", [])
    rewrite, accept = change.get("rewrite", {}), change.get("accept", [])
    _need(isinstance(params, dict) and isinstance(units, dict) and isinstance(rewrite, dict) and isinstance(remove, list) and isinstance(accept, list),
          "params、units、rewrite は {名前: …}、remove、accept は並びにしてください")
    for name, p in params.items():
        p = p if isinstance(p, dict) else {"value": p}
        data["params"][name] = {"source": "assumed", **{k: v for k, v in data["params"].get(name, {}).items() if k != "source"}, **p}
    known = {u["name"]: u for u in data["units"]}
    write = {}
    for name, u in units.items():
        _need(isinstance(u, dict), f"units の {name} は {{項目: 値}} にしてください")
        if name not in known:
            known[name] = {**u, "name": name}
            data["units"].append(known[name])
            write[name] = ""
        else:
            if u.get("spring") and not known[name].get("spring"):  # 固まった形だったときの「重なってよい」は、伸び縮みするばねには要らない
                old = {name, *(p.get("name") for p in known[name].get("place", []) if isinstance(p, dict))}
                data["contacts"] = [c for c in data.get("contacts", []) if not (isinstance(c, list) and old & set(map(str, c[:2])))]
            known[name].update({k: v for k, v in u.items() if k != "name"})
            if "spec" in u or "box" in u:
                write[name] = "説明か枠が変わりました。今のコードを、新しい説明に合わせて直してください。"
    for name in remove:
        places = [p for u in data["units"] for p in u.get("place", []) if isinstance(p, dict) and p.get("name") == name]
        _need(name in known or places, f"remove の {name} がありません")
        data["units"] = [u for u in data["units"] if u["name"] != name]
        for u in data["units"]:
            u["place"] = [p for p in u["place"] if p not in places]
        data["units"] = [u for u in data["units"] if u["place"]]
    left = {u["name"] for u in data["units"] if not u.get("spring")}  # ばねの形は Rocky が作るので、書き直させない
    for name, why in rewrite.items():
        _need(name in left and isinstance(why, str) and why, f"rewrite の {name} がありません")
        write[name] = why
    data["contacts"] = [*data.get("contacts", []), *accept]
    if "motion" in change:
        data["motion"] = change["motion"]
    return data, {n: w for n, w in write.items() if n in left}


# ---- 1 つのコードにまとめる --------------------------------------------------------
class _Names(ast.NodeTransformer):
    def visit_Name(self, node):
        if node.id == "pi":
            return ast.parse("math.pi", mode="eval").body
        return ast.Subscript(ast.Name("p", ast.Load()), ast.Constant(node.id), ast.Load())

    def visit_Call(self, node):
        name = node.func.id
        node.args = [self.visit(a) for a in node.args]
        node.func = ast.Name("abs", ast.Load()) if name == "abs" else ast.Attribute(ast.Name("math", ast.Load()), name, ast.Load())
        return node


def _python(formula):
    """組立図の式を、コードの式にする（計算できることは read が確かめてある）。"""
    if not isinstance(formula, str):
        return repr(formula)
    return ast.unparse(_Names().visit(ast.parse(formula.strip(), mode="eval").body))


def compose(data, codes, ready):
    """できた部品だけで、そのまま動くコードにする。data は AI が書いた組立図、ready は read の結果。"""
    units = [u for u in data["units"] if u.get("spring") or codes.get(u["name"])]
    text = [f"# 組立: {ready['title']}".replace("\n", " "), f"PARAMS = {ready['params']!r}", ""]
    for u in units:
        if spring := u.get("spring"):
            text += ["", f"def unit_{u['name']}(p, length):", f"    # {u.get('title', u['name'])}".replace("\n", " "),
                     f"    return CompressionSpring({_python(spring['wire_d'])}, {_python(spring['outer_d'])}, length, {_python(spring['coils'])})", ""]
            continue
        text += ["", f"def unit_{u['name']}(p):", f"    # {u.get('title', u['name'])}".replace("\n", " "), textwrap.indent(codes[u["name"]].strip("\n"), "    "),
                 "    return make(p)", ""]
    text += ["", "def build(p):"]
    text += [f"    {u['name']}_shape = unit_{u['name']}(p)" for u in units if not u.get("spring")]
    text += ['    return {"parts": {']
    for u in units:
        for at in u["place"]:
            x, y, z = map(_python, at["at"])
            turn = [_python(v) for v in at.get("rot", [0, 0, 0])]
            rot = "".join(f"Rot({', '.join(turn[i] if k == i else '0' for k in range(3))}) * " for i in (2, 1, 0) if turn[i] not in ("0", "0.0"))
            text.append(f'        "{at["name"]}": Pos({x}, {y}, {z}) * {rot}' + (f'unit_{u["name"]}(p, {_python(at["length"])}),' if u.get("spring") else f'{u["name"]}_shape,'))
    text += ['    }, "materials": {']
    text += [f'        "{at["name"]}": "{u.get("material", "steel")}",' for u in units for at in u["place"]]
    return "\n".join(text + ["    }}", ""])


def titles(assembly):
    """{置いた部品の名前: 日本語の名前}。組立でなければ空。"""
    return {at["name"]: str(u.get("title") or u["name"])[:60] for u in assembly["data"]["units"] for at in u["place"]} if assembly else {}


def matrix(at, rot, long=1):
    """部品の置き場所（long は、ばねの伸び）を、画面の座標（m、Y が上）の 4×4 の行列にする。x、y、z の順に、動かない軸のまわりに回す。"""
    m = [[a, b, c * long, d] for a, b, c, d in motion.spot(at, rot)]
    # 画面の (X, Y, Z) = CAD の (x, z, -y)
    way, sign = (0, 2, 1), (1, 1, -1)
    rows = [[sign[i] * sign[k] * m[way[i]][way[k]] for k in range(3)] + [sign[i] * at[way[i]] / 1000] for i in range(3)]
    return [v for row in rows for v in row] + [0, 0, 0, 1]


# ---- 照合 --------------------------------------------------------------------
def _span(pair):
    return f"{pair[0]:.5g}〜{pair[1]:.5g}"


def judge_unit(unit, part):
    """部品 1 つの照合。枠からはみ出さず、枠をほぼ使っているか。"""
    rows = []

    def add(name, ok, want, got):
        rows.append({"part": unit["name"], "name": name, "ok": bool(ok), "want": want, "got": got})
    add("形が壊れていない", part["valid"], "正常", "正常" if part["valid"] else "不正")
    if not unit["many"]:
        add("1 つにつながっている", part["solids"] == 1, "1 個", f"{part['solids']} 個")
    for i, axis in enumerate("xyz"):
        low, high = unit["box"][i]
        got = part["min"][i], part["min"][i] + part["size"][i]
        room = max(1.0, (high - low) * 0.05)
        add(f"{axis} 方向の枠", low - SLACK <= got[0] <= low + room and high - room <= got[1] <= high + SLACK, _span((low, high)), _span(got))
    return rows


def _allowed(ready, a, b):
    unit = {p["name"]: u["name"] for u in ready["units"] for p in u["place"]}
    unit = {a: a, b: b, **unit}  # 手で足した部品は、組立図に無い
    for x, y, _ in ready["contacts"]:
        if {x, y} <= {a, b, unit[a], unit[b]} and ((x in (a, unit[a]) and y in (b, unit[b])) or (x in (b, unit[b]) and y in (a, unit[a]))):
            return True
    return False


def judge_clashes(ready, clashes):
    rows = [{"part": "", "name": f"{a} と {b} が重なっていない", "ok": False, "want": "0 mm³",
             "got": f"{volume:.4g} mm³（{', '.join(f'{v:.4g}' for v in low)} から {' × '.join(f'{v:.3g}' for v in size)}）"}
            for a, b, volume, low, size in clashes if not _allowed(ready, a, b)]
    return rows or [{"part": "", "name": "部品どうしが重なっていない", "ok": True, "want": "なし", "got": "なし"}]


def judge_motion(ready, built, tried, links):
    """動かした途中の姿勢での重なりと、どこにもつながらずに動く部品。tried は測った姿勢の説明。"""
    worst, rows = {}, []
    still = {frozenset(c[:2]) for c in built["clashes"]}
    for number, a, b, volume, low, size in built["sweep"]:
        pair = frozenset((a, b))
        if pair not in still and not _allowed(ready, a, b) and volume > worst.get(pair, (0,))[0]:
            worst[pair] = volume, number, a, b, low, size
    for volume, number, a, b, low, size in sorted(worst.values(), key=lambda w: -w[0])[:40]:
        rows.append({"part": "", "name": f"動かしても {a} と {b} が重ならない", "ok": False, "want": "0 mm³",
                     "got": f"{tried[number]} のとき {volume:.4g} mm³（{', '.join(f'{v:.4g}' for v in low)} から {' × '.join(f'{v:.3g}' for v in size)}）"})
    if built["swept"] < len(tried):
        rows.append({"part": "", "name": "動かした途中の重なりを測り終えた", "ok": True, "want": f"{len(tried)} 姿勢", "got": f"{built['swept']} 姿勢で時間切れ（残りは確かめていない）"})
    elif not worst:
        rows.append({"part": "", "name": "動かしても部品どうしが重ならない", "ok": True, "want": "なし", "got": f"{len(tried)} 姿勢でなし"})
    return rows + [{"part": n, "name": "動く部品が、軸か滑る所でほかとつながっている", "ok": False, "want": "つながる", "got": "どの部品から見ても、1 つの軸の回転でも直動でもない。位置か傾きの式が合っていない"}
                   for n in links["loose"]]


def judge_springs(data, ready, built, rings):
    """ばねの両端が、一緒に動く部品に触れているか。長さの範囲は read で確かめてあるので、ここでは値を知らせる。"""
    rows = []
    for ring, found in zip(rings, built["rings"], strict=True):
        got = "一緒に動く部品が無い（端の位置、長さ、傾きの式が、支える部品と合っていない）" if not ring["with"] else "近くに部品が無い" if not found else f"{found[0]} まで {found[1]:.3g} mm"
        rows.append({"part": ring["part"], "name": f"ばねの{ring['end']}の端が、支える部品に触れている", "ok": bool(found) and found[1] <= SLACK, "want": f"0〜{SLACK:g} mm", "got": got})
    spans = motion.lengths(data, ready["params"], ready["motion"])
    for u in ready["units"]:
        if s := u["spring"]:
            low, high = min(spans[p["name"]][0] for p in u["place"]), max(spans[p["name"]][1] for p in u["place"])
            rate = catalog.spring_rate(u["material"], s["wire_d"], s["outer_d"], s["coils"])
            force = f"。ばね定数 {rate:.4g} N/mm、力 {rate * (s['free'] - high):.4g}〜{rate * (s['free'] - low):.4g} N" if rate else ""
            rows.append({"part": u["name"], "name": "ばねの長さが、密着長と自由長の間", "ok": True, "want": f"{catalog.spring_solid(s['wire_d'], s['coils']):.4g}〜{s['free']:.4g} mm", "got": f"{low:.4g}〜{high:.4g} mm{force}"})
    return rows


def hand_clashes(assembly, built):
    """手で加えた編集を重ねた後の、重なりの照合。組立図に無い部品（手で足した物）も見る。"""
    ready = read(assembly["data"])
    known = {p["name"] for u in ready["units"] for p in u["place"]}
    return [r for c in built["clashes"] for r in judge_clashes({**ready, "contacts": ready["contacts"] if {c[0], c[1]} <= known else []}, [c]) if not r["ok"]]


def differences(before, built):
    """直した前と後の違い。ブロックの配置、置き場所、大きさ、材質。"""
    old, new, rows = {p["name"]: p for p in before["parts"]}, {p["name"]: p for p in built["parts"]}, []
    was, now = before.get("groups", {}), built.get("groups", {})
    for name in dict.fromkeys((*was, *now)):
        if name not in was or name not in now:
            a, b = (f"{g[name]['block']}（部品 {len(g[name]['parts'])} 個）" if name in g else "無い" for g in (was, now))
            rows.append({"part": name, "name": "ブロックの配置", "before": a, "after": b})
    inside = {n for g, v in (*was.items(), *now.items()) if g not in was or g not in now for n in v["parts"]}

    def size(p):
        return " × ".join(f"{v:.5g}" for v in p["size"]) + " mm"
    for name in dict.fromkeys((*old, *new)):
        a, b = old.get(name), new.get(name)
        if not a or not b:
            if name not in inside:
                rows.append({"part": name, "name": "部品", "before": "ある" if a else "無い", "after": "ある" if b else "無い"})
        elif any(abs(x - y) > 0.01 for x, y in zip(a["size"], b["size"])):
            rows.append({"part": name, "name": "外形", "before": size(a), "after": size(b)})
        elif not math.isclose(a["volume"], b["volume"], rel_tol=1e-6):
            rows.append({"part": name, "name": "体積", "before": f"{a['volume']:.6g} mm³", "after": f"{b['volume']:.6g} mm³"})
        elif math.dist(a["center"], b["center"]) > 0.01:
            rows.append({"part": name, "name": "位置", "before": ", ".join(f"{v:.5g}" for v in a["center"]), "after": ", ".join(f"{v:.5g}" for v in b["center"])})
        if a and b and a["material"] != b["material"]:
            rows.append({"part": name, "name": "材質", "before": catalog.MATERIALS[a["material"]]["title"], "after": catalog.MATERIALS[b["material"]]["title"]})
    return rows[:60]


def table(built):
    """置いた部品の外形。AI に渡す。"""
    return "\n".join(f"{p['name']}: " + "、".join(f"{a} {_span((p['min'][i], p['min'][i] + p['size'][i]))}" for i, a in enumerate("xyz")) for p in built["parts"])


# ---- 往復 --------------------------------------------------------------------
class _End(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def design_assembly(llm, sandbox, request, result, budget=None, cancelled=lambda: False, on_step=lambda step: None, base=None, asked="",
                    on_built=lambda built: None, draw=None, picks=(), images=()):
    """result（design.Design）を埋めて返す。base は直す組立 {"data": 組立図, "codes": {部品: コード}, "edits": 手で加えた命令}。

    draw(返事, 今の図面) は、主任役が組立図の代わりに {"edits": …} を返したときに呼ぶ（戻らない。だめなら PlanError）。
    """
    from .design import block, blocks_text, said, scrub, to_json
    from .drawing import compose as overlay
    budget, started, lock = budget or Budget(), time.monotonic(), threading.Lock()
    state = {"data": copy.deepcopy(base["data"]) if base else None, "ready": None, "codes": dict(base["codes"]) if base else {}, "units": {}, "rows": {}, "springs": {}}

    def left():
        return budget.seconds - (time.monotonic() - started)

    def guard():
        if cancelled():
            raise _End("cancelled", "取り消しました")
        if left() <= 0:
            raise _End("unfinished", f"時間の上限（{budget.seconds / 60:g} 分）に達しました")

    def note(text, ok=True):
        step = {"kind": "text", "at": round(time.monotonic() - started, 2), "ok": ok, "text": text}
        with lock:
            result.steps.append(step)
        on_step(step)

    def ask(messages):
        guard()
        with lock:
            if result.calls >= budget.calls:
                raise _End("unfinished", f"AI を呼ぶ回数の上限（{budget.calls} 回）に達しました")
            result.calls += 1
        try:
            answer = llm(messages, left())
        except LLMError:  # 並べて何十回も呼ぶので、1 回の通信の失敗で全体を捨てない
            guard()
            time.sleep(3)
            answer = llm(messages, left())
        with lock:
            result.tokens += answer.get("tokens") or 0
        guard()
        if not isinstance(answer["text"], str) or len(answer["text"]) > 400_000:
            raise _End("error", "AI の返事が長すぎるか、文章ではありません")
        return answer["text"]

    def decide(opening, accept):
        """正しい JSON が返るまで頼む。accept が PlanError を投げたら、理由を返して直させる。"""
        tail = []
        for _ in range(4):
            text = ask(opening + tail)
            data = to_json(text)
            for key, status in (("question", "question"), ("stop", "stopped")):
                if words := said(data, key):
                    raise _End(status, words)
            try:
                if data is None:
                    raise plans.PlanError("```json で囲んだ、正しい JSON を 1 つ返してください")
                return accept(data)
            except plans.PlanError as e:
                note(f"組立図を直させます: {e}", False)
                tail = [{"role": "assistant", "content": text}, {"role": "user", "content": f"受け取れません: {e}\n直した全体を返してください。"}]
        raise _End("unfinished", "AI の組立図が、決まった形になりませんでした")

    # ---- 部品 1 つ ----------------------------------------------------------
    def try_unit(unit, code):
        """(照合の結果, 計測値, 直しの文)。作れなければ計測値は None。"""
        ready = state["ready"]
        whole = f"{code}\n\nPARAMS = {ready['params']!r}\n\ndef build(p):\n    return {{'parts': {{'{unit['name']}': make(p)}}}}\n"
        try:
            part = build_code(sandbox, whole, {}, unit["material"], max(1, min(budget.build_seconds, left())))["parts"][0]
        except CodeError as e:
            why = scrub(f"{e.line} 行目: {e}" if e.line else str(e))
            return [{"part": unit["name"], "name": "コードが動く", "ok": False, "want": "動く", "got": why[:300]}], None, f"コードを動かせませんでした。\n{why}"
        with lock:
            result.builds += 1
        rows = judge_unit(unit, part)
        for d in (ready["motion"] or {"drivers": []})["drivers"]:
            if re.search(rf"\b{d['name']}\b", code):
                rows.append({"part": unit["name"], "name": f"動かす寸法 {d['name']} を形に使っていない", "ok": False, "want": "使わない", "got": "使っている（置き場所だけが変わる寸法）"})
        bad = [f"- {r['name']}: 期待 {r['want']}、実際 {r['got']}" for r in rows if not r["ok"]]
        return rows, part, "形はできましたが、組立図と合いません。\n" + "\n".join(bad)

    def make_unit(unit, instruction=""):
        name, ready, data = unit["name"], state["ready"], state["data"]
        raw = next(u for u in data["units"] if u["name"] == name)
        others = "\n".join(f"- {u['name']}（{u['title']}）× {len(u['place'])}" for u in ready["units"])
        sizes = json.dumps({n: [v, ready["labels"][n]] for n, v in ready["params"].items()}, ensure_ascii=False)
        user = (f"機械: {ready['title']}（依頼: {request[:600]}）\n\n部品の一覧\n{others}\n\n共通の寸法 {{名前: [値, 意味]}}\n{sizes}\n\n"
                f"あなたが作る部品: {name}（{unit['title']}、材質 {unit['material']}）\n{unit['spec']}\n\n"
                f"外形の枠（部品の座標、mm）\n式: {json.dumps(raw['box'], ensure_ascii=False)}\n値: x {_span(unit['box'][0])}、y {_span(unit['box'][1])}、z {_span(unit['box'][2])}"
                + ("\nこの部品は、離れた立体の集まりでもよい。" if unit["many"] else ""))
        best, tail = None, []
        if old := state["codes"].get(name):
            user += f"\n\n今のコード\n```python\n{old}\n```\n\n直すこと\n{instruction or '寸法か枠が変わりました。合わせてください。'}"
        opening = [{"role": "system", "content": prompt.unit_prompt()}, {"role": "user", "content": user}]
        for _ in range(budget.tries):
            text = ask(opening + tail)
            code = block(text, "python", "py")
            if code is None:
                reply, code = "```python で囲んだコードを 1 つ返してください。", ""
            else:
                rows, part, reply = try_unit(unit, code)
                score = sum(r["ok"] for r in rows) if part else -1
                if best is None or score > best[0]:
                    best = score, code, part, rows
                if part and all(r["ok"] for r in rows):
                    break
            tail = tail[-2:] + [{"role": "assistant", "content": f"```python\n{code}\n```"}, {"role": "user", "content": reply + "\n\n直した全体のコードを返してください。"}]
        return best

    def coil():
        """ばねの形。AI に書かせず、寸法から作る。画面に見せる分と、作れるかの確認で、実際の長さの物は assemble が作る。"""
        for u in state["ready"]["units"]:
            if not u["spring"] or state["springs"].get(u["name"]) == (key := (u["spring"], u["place"][0]["length"], u["material"])):
                continue
            guard()
            state["codes"].pop(u["name"], None)  # 固まった形だったときのコード
            s, long = u["spring"], u["place"][0]["length"]
            code = f"def build(p):\n    return {{'parts': {{'{u['name']}': CompressionSpring({s['wire_d']!r}, {s['outer_d']!r}, {long!r}, {s['coils']!r})}}}}\n"
            try:
                part = build_code(sandbox, code, {}, u["material"], max(1, min(budget.build_seconds, left())))["parts"][0]
            except CodeError as e:
                state["units"].pop(u["name"], None)
                state["rows"][u["name"]] = [{"part": u["name"], "name": "ばねの形ができる", "ok": False, "want": "できる", "got": scrub(e)[:300]}]
                continue
            result.builds += 1
            state["springs"][u["name"]], state["units"][u["name"]] = key, part
            state["rows"][u["name"]] = [r for r in judge_unit({**u, "box": [*u["box"][:2], [0, long]]}, part)]

    def work(jobs):
        """{部品: 直しの指示} を並べて進める。できた物から見せる。"""
        coil()
        todo = {u["name"]: u for u in state["ready"]["units"] if u["name"] in jobs}
        if not todo:
            return
        finished, total = 0, len(todo)

        def one(name):
            nonlocal finished
            best = make_unit(todo[name], jobs[name])
            with lock:
                finished += 1
                count = finished
                if best and best[2]:
                    state["codes"][name], state["units"][name], state["rows"][name] = best[1:]
                elif name not in state["units"]:
                    state["codes"].pop(name, None)
            ok = bool(best and best[2] and all(r["ok"] for r in best[3]))
            tail = "" if ok else "（作れませんでした）" if not best or not best[2] else "（枠と合わない所が残りました）"
            note(f"{count}/{total} {todo[name]['title']}ができました" if ok else f"{count}/{total} {todo[name]['title']}{tail}", ok)
            show()
        with ThreadPoolExecutor(budget.together) as pool:
            tasks = [pool.submit(one, name) for name in todo]
            errors = [t.exception() for t in tasks]
        for e in errors:
            if e:
                raise e

    def show():
        """できた部品だけを、置き場所に並べて見せる。"""
        with lock:
            parts = [{**state["units"][u["name"]], "name": at["name"], "material": u["material"], "matrix": matrix(at["at"], at["rot"], at["length"] / u["place"][0]["length"] if u["spring"] else 1)}
                     for u in state["ready"]["units"] if u["name"] in state["units"] for at in u["place"]]
            if parts:
                on_built({"params": state["ready"]["params"], "parts": parts, "frames": {}, "clashes": [], "attempts": []})

    def recheck(names):
        """コードはそのままで、寸法や枠だけが変わった部品を作り直す。{合わない部品: 直しの指示}。"""
        units = [u for u in state["ready"]["units"] if u["name"] in names and u["name"] in state["codes"] and not u["spring"]]
        with ThreadPoolExecutor(budget.together) as pool:
            done = list(pool.map(lambda u: try_unit(u, state["codes"][u["name"]]), units))
        wrong = {}
        for u, (rows, part, reply) in zip(units, done):
            if part:
                state["units"][u["name"]], state["rows"][u["name"]] = part, rows
            if not part or not all(r["ok"] for r in rows):
                wrong[u["name"]] = reply
        return wrong

    def assemble():
        """組み立てて測り、結果に入れる。合わない所の一覧を返す。"""
        guard()
        ready = state["ready"]
        code = compose(state["data"], state["codes"], ready)
        tried = motion.poses(state["data"], ready["params"], ready["motion"]) if ready["motion"] else []
        links = motion.joints(state["data"], ready["params"], ready["motion"]) if tried else None
        rings = motion.rings(state["data"], ready["params"], ready["motion"], [p["name"] for u in ready["units"] for p in u["place"]], links) if any(u["spring"] for u in ready["units"]) else []
        try:
            built = build_code(sandbox, code, {}, "steel", max(60, min(600 if tried else 400, left())), clashes=True, poses=[ways for _, ways in tried], rings=rings)
        except CodeError as e:
            note(f"組み立てられません: {scrub(e)}", False)
            return [{"part": "", "name": "組み立て", "ok": False, "want": "できる", "got": scrub(e)[:500]}]
        rows = [r for u in ready["units"] for r in state["rows"].get(u["name"]) or [{"part": u["name"], "name": "部品ができた", "ok": False, "want": "できる", "got": "作れなかった"}]]
        rows += judge_clashes(ready, built["clashes"])
        if tried:
            rows += judge_motion(ready, built, [name for name, _ in tried], links)
        if rings:
            rows += judge_springs(state["data"], ready, built, rings)
        result.code, result.built, result.checks = code, built, rows
        result.assembly = {"data": copy.deepcopy(state["data"]), "codes": dict(state["codes"])}
        result.raw_plan = result.assembly["data"]
        result.plan = {"title": ready["title"], "material": "steel", "params": ready["params"], "sources": ready["sources"], "labels": ready["labels"], "unchecked": []}
        on_built(built)
        return [r for r in rows if not r["ok"]]

    def local(name, point):
        """図面の点を、その部品の座標で言い直す。部品の形を直す担当者は、部品の座標で考える。"""
        for u in state["ready"]["units"]:
            for at in u["place"]:
                if at["name"] == name:
                    return f"units の {u['name']} の座標では (" + ", ".join(f"{round(v, 3) + 0.0:g}" for v in motion.put(motion.back(motion.spot(at["at"], at["rot"])), point)) + ")"
        return None

    def change(extra, kind, words):
        """主任役に、直す所だけを決めさせて当てる。({書き直す部品: 指示}, 前の寸法)。"""
        before = state["ready"]["params"]

        def accept(data):
            if draw and kind == "user" and isinstance(data, dict) and "edits" in data:
                draw(data, now)
            merged, write = merge(state["data"], data)
            return merged, write, read(merged, words, before if kind == "user" else None)
        shown = json.dumps(state["data"], ensure_ascii=False)
        pictures = images if kind == "user" else ()
        opening = [{"role": "system", "content": prompt.assembly_prompt() + prompt.ASSEMBLY_CHANGE + (prompt.DRAW if draw and kind == "user" else "") + (prompt.PHOTO if pictures else "")},
                   {"role": "user", "content": with_images(f"依頼\n{request}\n\n今の組立図\n{shown}\n\n{extra}", pictures)}]
        merged, write, ready = decide(opening, accept)
        sources = state["ready"]["sources"]
        ready["sources"] = {n: sources.get(n, s) if s != "user" and before.get(n) == ready["params"][n] and kind != "user" else s for n, s in ready["sources"].items()}
        ready["missing"] = []
        state["data"], state["ready"] = merged, ready
        gone = set(state["codes"]) - {u["name"] for u in ready["units"]}
        for name in gone:
            for box in (state["codes"], state["units"], state["rows"], state["springs"]):
                box.pop(name, None)
        moved = {n for n in ready["params"] if before.get(n) != ready["params"][n]}
        touched = {u["name"] for u in ready["units"] if u["name"] not in write and any(re.search(rf"\b{n}\b", state["codes"].get(u["name"], "")) for n in moved)}
        return write, touched

    try:
        before = now = None
        if base:
            state["ready"] = read(state["data"])
            state["ready"]["sources"] = {n: "kept" for n in state["ready"]["params"]}
            old, edits = compose(state["data"], state["codes"], state["ready"]), base.get("edits")
            try:
                now = build_code(sandbox, overlay(old, edits), {}, "steel", 400, clashes=True)
            except CodeError as e:
                raise _End("error", f"今の図面を作れません: {scrub(e)}") from e
            note("今の組立を測りました")
            extra = "利用者の依頼のとおりに直してください。頼まれていない所は変えません。" + (f"\n利用者が手で加えた編集（この後に、そのまま重ねます）\n{edits}" if edits else "") \
                + f"\n\n今ある部品の外形（組立の座標、mm）\n{table(now)}{blocks_text(now)}" \
                + (f"\n前にあなたが返したこと（依頼の最後の行は、これへの返事）\n{scrub(asked)}" if asked else "")
            write, touched = change(extra + picks_text(picks, None if edits else local), "user", request)
            # 組立図が変わると決まってから、部品を作り直す。前から枠に合わない部品には、頼まれなければ触らない。
            before = build_code(sandbox, old, {}, "steel", 400) if edits else now
            wrong = recheck({u["name"] for u in state["ready"]["units"]})
            jobs = {**{n: w for n, w in wrong.items() if n in touched and n not in write}, **write}
        else:
            opening = [{"role": "system", "content": prompt.assembly_prompt() + (prompt.PHOTO if images else "")},
                       {"role": "user", "content": with_images(request + (f"\n\n前にあなたが返したこと（依頼の最後の行は、これへの返事）\n{scrub(asked)}" if asked else ""), images)}]
            state["data"], state["ready"] = decide(opening, lambda data: (data, read(data, request)))
            ready = state["ready"]
            note(f"{len(ready['units'])} 種類・{sum(len(u['place']) for u in ready['units'])} 個の部品に分けました: " + "、".join(u["title"] for u in ready["units"]))
            jobs = {u["name"]: "" for u in ready["units"] if not u["spring"]}
        names = {u["name"]: u["title"] for u in state["ready"]["units"]}
        if base:
            note("直す部品: " + ("、".join(names[n] for n in jobs) if jobs else "なし（寸法・置き場所・材質だけ）"))
        work(jobs)
        show()
        bad = assemble()
        for number in range(budget.rounds):
            if not bad or not result.built:
                break
            note(f"組み立てると合わない所が {len(bad)} か所あるので、直させます（{number + 1} 回目）: " + "、".join(r["name"] if not r["part"] else f"{r['part']} {r['name']}" for r in bad[:4]), False)
            keep = copy.deepcopy(state), copy.copy(result), len(bad)
            problems = "\n".join(f"- {(r['part'] + ' の ') if r['part'] else ''}{r['name']}: 期待 {r['want']}、実際 {r['got']}" for r in bad[:60])
            write, touched = change(f"組み立てて測ったら、次の所が合いません。\n{problems}\n\n置いた部品の外形（組立の座標、mm）\n{table(result.built)}\n\n合わない所だけを直してください。", "fix", request)
            work({**{n: w for n, w in recheck(touched).items() if n not in write}, **write})
            bad = assemble()
            if len(bad) > keep[2]:  # 直して悪くなったら、前の物に戻す
                state.update(keep[0])
                for key in ("code", "built", "checks", "assembly", "raw_plan", "plan"):
                    setattr(result, key, getattr(keep[1], key))
                bad = [r for r in result.checks if not r["ok"]]
                on_built(result.built)
        if before and result.built:
            result.changes = differences(before, result.built)
        if not result.built:
            raise _End("unfinished", "組み立てられる部品ができませんでした")
        count = len(result.built["parts"])
        allowed = f"。重なりを許した所: {len(state['ready']['contacts'])} 組" if state["ready"]["contacts"] else ""
        unused = "。依頼にあるのに使っていない数: " + "、".join(f"{n:g}" for n in state["ready"]["missing"]) if state["ready"]["missing"] else ""
        if bad:
            raise _End("unfinished", f"部品 {count} 個を組み立てましたが、合わない所が {len(bad)} か所残っています{allowed}{unused}")
        result.status, result.message = "done", f"部品 {count} 個を組み立て、重なりがないことを確かめました{'（動かした途中の姿勢でも）' if state['ready']['motion'] else ''}{allowed}{unused}"
    except _End as e:
        result.status, result.message = e.status, str(e)
    except (LLMError, SandboxError) as e:
        result.status, result.message = ("cancelled", "取り消しました") if cancelled() else ("error", scrub(e))
    if not result.built and state["units"] and result.status not in ("question", "stopped"):
        try:  # 途中で止まっても、できた所までは残す
            sandbox_left = state["ready"] and compose(state["data"], state["codes"], state["ready"])
            if sandbox_left and result.status != "cancelled":
                assemble()
        except (_End, LLMError, SandboxError):
            pass
    result.seconds = time.monotonic() - started
    return result
