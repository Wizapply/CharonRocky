"""利用者が 3D で指した所（面、辺、部品）を、AI に伝える文にする。

依頼文とは分けて渡す。混ぜると、画面が測った数まで「依頼にある数」として扱われる（plan.request_numbers）。
座標は図面の mm で、Z が上。
"""

import math

from .solid import NAME

MAX_PICKS = 12
MARKS = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫"
_NUMBERS = {"at", "normal", "low", "high", "axis", "center"}
_FACES = {"plane": "平らな面", "cylinder": "円筒の面", "curve": "曲面"}
_EDGES = {"line": "まっすぐな辺", "circle": "円い辺", "curve": "曲がった辺"}


def _number(v):
    return type(v) in (int, float) and math.isfinite(v) and abs(v) < 1e7


def _vector(v):
    return isinstance(v, list) and len(v) == 3 and all(map(_number, v))


def read_picks(data):
    """画面から来た一覧を検査し、使う項目だけを返す。だめなら ValueError。"""
    if not isinstance(data, list) or len(data) > MAX_PICKS:
        raise ValueError(f"指す所は {MAX_PICKS} か所までです")
    done = []
    for p in data:
        kind = p.get("kind") if isinstance(p, dict) else None
        shapes = {"face": _FACES, "edge": _EDGES, "part": {None: ""}}.get(kind) if isinstance(kind, str) else None
        if not shapes or not isinstance(p.get("part"), str) or not NAME.match(p["part"]) or not isinstance(p.get("shape"), str | None) or p.get("shape") not in shapes:
            raise ValueError("指した所の形式が正しくありません")
        keep = {"kind": kind, "part": p["part"], "shape": p.get("shape")}
        for key in _NUMBERS & p.keys():
            if not _vector(p[key]):
                raise ValueError("指した所の座標が正しくありません")
            keep[key] = [float(v) for v in p[key]]
        if "r" in p:
            if not _number(p["r"]) or p["r"] <= 0:
                raise ValueError("指した所の半径が正しくありません")
            keep["r"] = float(p["r"])
        keep["hole"] = p.get("hole") is True
        if kind != "part" and "at" not in keep or "low" not in keep or "high" not in keep:
            raise ValueError("指した所の座標が足りません")
        done.append(keep)
    return done


def title(pick):
    """一覧に出す短い名前。"""
    return f"{pick['part']} の{'穴の面' if pick['kind'] == 'face' and pick['hole'] else {**_FACES, **_EDGES}[pick['shape']]}" if pick["shape"] else f"部品 {pick['part']}"


def _point(v):
    return "(" + ", ".join(f"{round(x, 3) + 0.0:g}" for x in v) + ")"


def _way(v):
    """向き。軸に沿っていれば +X のように書く。"""
    for i, a in enumerate("XYZ"):
        if abs(v[i]) > 0.9999:
            return ("+" if v[i] > 0 else "-") + a
    return _point(v)


def picks_text(picks, local=None):
    """AI に渡す文。無ければ空。local(部品, 点) は、部品の座標での点を「unit 名 (x, y, z)」の文で返す（組立だけ）。"""
    rows = []
    for mark, p in zip(MARKS, picks):
        row = f"{mark} {title(p)}"
        if p["kind"] != "part":
            row += f"。指した点 {_point(p['at'])}"
            if text := local and local(p["part"], p["at"]):
                row += f"（{text}）"
        if p["shape"] == "plane" and "normal" in p:
            row += f"、外向き {_way(p['normal'])}"
        if "r" in p:
            row += f"、φ{2 * p['r']:.5g}" + (f"、中心 {_point(p['center'])}" if "center" in p else "") + (f"、軸の向き {_way(p['axis'])}" if "axis" in p else "")
        row += "、範囲 " + "、".join(f"{a} {round(low, 3) + 0.0:g}〜{round(high, 3) + 0.0:g}" for a, low, high in zip("xyz", p["low"], p["high"]))
        rows.append(row)
    return ("\n\n利用者が画面で指した所（依頼の「ここ」「この面」「①」などは、これを指す。座標は今の図面の mm。この数は依頼の寸法ではなく、どこの事かを示すだけ）\n"
            + "\n".join(rows)) if rows else ""
