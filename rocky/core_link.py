"""Charon Core との接続。Core の口に触れるのはこのファイルだけ。

仕様は Core の docs/dev/rocky-link.md。
"""

import hashlib
import json
import math
import re
import urllib.error
import urllib.request
from urllib.parse import quote, urlencode
from xml.sax.saxutils import quoteattr, unescape

from .asset import halve, parts_of
from .hull import weigh

API_VERSION = 1
SCENE_VERSION = 4
MAX_REPLY = 32 * 1024 * 1024
# これより小さい（大きさの半分、m）動く部品は、Core の既定の設定では、揺れが収まる前に
# スリープして傾いたまま止まることがある（docs/02-architecture/core-interface.md）。
SMALL = 0.02
RPM, FASTEST = 30, 120  # 回し続ける機械の、はじめの速さと、スライダーの端
SWEEP = 6               # 行って戻る機械が 1 往復する時間 (s)


class CoreError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def _call(url, body=None, headers=None, timeout=10):
    """(状態コード, ヘッダ, 本文)。つながらなければ CoreError。"""
    req = urllib.request.Request(url, data=body, headers=headers or {}, method="GET" if body is None else "POST")
    try:
        with _opener.open(req, timeout=timeout) as r:
            data = r.read(MAX_REPLY + 1)
            status, head = r.status, r.headers
    except urllib.error.HTTPError as e:
        with e:
            data, status, head = e.read(MAX_REPLY + 1), e.code, e.headers
    except OSError as e:
        raise CoreError("Charon Core につながりません。起動しているか、接続先を確かめてください") from e
    if len(data) > MAX_REPLY:
        raise CoreError("Core の応答が大きすぎます")
    return status, head, data


def _json(data):
    try:
        value = json.loads(data)
    except ValueError:
        value = None
    return value if isinstance(value, dict) else {}


class CoreLink:
    def __init__(self, base_url):
        self.base = base_url

    def _editor(self, timeout=10):
        """(エディタカメラの口, 素性)。対応していない相手なら CoreError。"""
        info = {}
        for cam in range(16):
            prefix = f"{self.base}/cam{cam}"
            status, _, data = _call(prefix + "/link", timeout=timeout)
            info = _json(data) if status == 200 else {}
            if info.get("app") != "CharonCore":
                if cam == 0:
                    raise CoreError("接続先は、Rocky に対応した Charon Core ではありません")
                break
            if info.get("api") != API_VERSION or info.get("sceneVersion") != SCENE_VERSION:
                raise CoreError(f"この Core の版（{info.get('version', '?')}）には対応していません")
            if info.get("editorPage"):
                return prefix, info
        raise CoreError("Core がエディタを使えない形で起動しています")

    def status(self):
        try:
            _, info = self._editor(timeout=2)
        except CoreError as e:
            return {"url": self.base, "online": False, "error": str(e)}
        return {"url": self.base, "online": True, "version": info.get("version", ""),
                "scene": info.get("scene", ""), "mode": info.get("mode", ""), "assetEdit": bool(info.get("assetEdit")),
                "replace": info.get("replace") is True}

    def _upload(self, prefix, name, body, kind):
        status, _, data = _call(f"{prefix}/upload?name={quote(name)}", body,
                                {"Content-Type": "application/octet-stream"}, timeout=60)
        reply = _json(data)
        if status == 200 and reply.get("ok"):
            return reply["file"], True
        if status == 409 and reply.get("file"):
            return reply["file"], False
        raise CoreError(f"{kind}を Core に置けませんでした: {reply.get('error', status)}")

    def place(self, design, version, build, glbs, position, fixed, replace=(), machine=None):
        """今のシーンへ 1 組足す。Core が適用し終えた結果だけを成功とする。

        glbs は部品の数だけ。複数の部品は、設計どおりの並びで、1 度に足す（一部だけ入ることはない）。

        replace（箱の名前）があれば、足す代わりに、その仮の箱の形を入れ替える。置く場所と
        固定は箱のものを Core が引き継ぐ。

        machine（machine.plan）があれば、関節とモーターでつなぐ。動かない部品はその場に固定する。
        """
        parts = parts_of(build)
        if replace and len(parts) > 1:
            raise CoreError("部品が複数ある設計は、仮の箱と入れ替えられません。入れ替えずに配置してください")
        if machine:
            parts, glbs, machine = split_springs(parts, glbs, machine)
        prefix, info = self._editor()
        # 対応していない Core は replace を読まずに部品を足してしまうので、送らない。
        if replace and info.get("replace") is not True:
            raise CoreError("この Core は仮の箱の入れ替えに対応していません。Core を新しくしてください")
        if info.get("mode") != "editor":
            raise CoreError("Core がシミュレート中です。Core をエディタに切り替えてから配置してください")
        if info.get("assetEdit"):
            raise CoreError("Core がプレハブか構造の編集中です。シーンへ戻ってから配置してください")
        status, head, scene = _call(prefix + "/scene.xml", timeout=30)
        revision = head.get("ETag")
        if status != 200 or not revision:
            raise CoreError("Core のシーンを読めませんでした")
        # モデルの名前に中身の印が入っているので、同じ名前が既にあれば中身も同じ。
        meshes = self._models(prefix, design, version, parts, glbs)
        names, tag = _free_names(f"{design}_v{version}", parts, scene.decode("utf-8", "replace"))
        if replace:
            position, fixed = (0, 0, 0), False  # 箱の底の中心から見た位置
        xml = scene_xml(names, meshes, parts, position, fixed, machine=machine and (tag, machine, glbs))
        query = "?" + urlencode([("replace", n) for n in replace]) if replace else ""
        status, _, data = _call(prefix + "/append" + query, xml.encode(), {"Content-Type": "text/xml", "If-Match": revision},
                                timeout=60)
        reply = _json(data)
        if status != 200 or not reply.get("ok"):
            raise CoreError(reply.get("error") or f"Core が配置を断りました（{status}）")
        warnings = [str(w) for w in reply.get("warnings", [])]
        if machine:
            return {"name": tag, "scene": info.get("scene", ""), "warnings": warnings, "machine": True}
        if not fixed and len(parts) > 1:
            warnings.append("部品どうしはつながっていません。はまり合う所は、当たり判定が穴を埋めた形なので、弾かれることがあります")
        if not fixed and min(p["radius"] for p in parts) < SMALL:
            warnings.append("小さい部品は傾いたまま止まることがあります。その場合は Core の ⚙ ワールド でスリープを切ってください")
        return {"name": "、".join(replace or names), "scene": info.get("scene", ""), "warnings": warnings}

    def _models(self, prefix, design, version, parts, glbs):
        """[(メッシュの名前, Core の中のファイル)]。同じ形の部品は 1 つのファイルを共有する。"""
        files = {}
        for part, glb in zip(parts, glbs, strict=True):
            mesh = mesh_name(design, version, part)
            if mesh not in files:
                files[mesh], _ = self._upload(prefix, mesh + ".glb", glb, "モデル")
        return [(m, files[m]) for m in (mesh_name(design, version, p) for p in parts)]

    def export_scene(self, design, version, build, glbs, machine=None):
        """この設計だけの独立したシーンを置く。開いているシーンには触らない。machine があれば、動く機械として。"""
        parts, many = parts_of(build), len(parts_of(build)) > 1
        if machine:
            parts, glbs, machine = split_springs(parts, glbs, machine)
        prefix, _ = self._editor()
        meshes = self._models(prefix, design, version, parts, glbs)
        scene = mesh_name(design, version, build)
        names, tag = _free_names(f"{design}_v{version}", parts, "")

        def write(model):  # 部品が複数なら、並びが崩れないよう固定して見せる
            return scene_xml(names, meshes, parts, (0, 0 if many else 0.01, 0), many, model=model, camera=True, machine=machine and (tag, machine, glbs))
        if machine:  # 固定した並びのシーンとは別の物。関節の作り方が変わっても別の名前になる
            scene += "_move_" + hashlib.sha256(write(scene).encode()).hexdigest()[:6]
        xml = write(scene)
        _, created = self._upload(prefix, scene + ".xml", xml.encode(), "シーン")
        return {"scene": scene, "created": created}


def mesh_name(design, version, build):
    return f"rocky_{design}_v{version}_{build['sha'][:8]}"


def _free_names(base, parts, scene_text):
    """(シーンに無い名前の並び, その番号の組の名前)。部品が複数なら、同じ番号に部品の名前を付ける。"""
    used = {unescape(n, {"&quot;": '"', "&apos;": "'"}) for n in re.findall(r'<(?:body|joint|formula|param|prefab)\b[^>]*?\bname="([^"]*)"', scene_text)}
    n = 1
    while True:
        names = [f"{base}_{n}" + (f"_{p['name']}" if len(parts) > 1 else "") for p in parts]
        if not used.intersection(names) and f"{_plain(base)}_{n}_drive" not in used:
            return names, f"{base}_{n}"
        n += 1


def _plain(name):
    """Core の計算式の中で使える名前（- は引き算になる）。"""
    return re.sub(r"[^A-Za-z0-9_]", "_", name)


def _foot(parts):
    """設計の中での、全体の底の中心（重さで見た中心の真下）(m)。"""
    floor, total = min(p["origin"][1] - p["bottom"] for p in parts), sum(p["mass"] for p in parts)
    x, z = (sum(p["origin"][i] * p["mass"] for p in parts) / total for i in (0, 2))
    return x, floor, z


def _layout(parts):
    """全体の底の中心から見た、部品ごとの原点 (m)。"""
    foot = _foot(parts)
    return [tuple(a - b for a, b in zip(p["origin"], foot)) for p in parts]


def _n(values):
    return " ".join(f"{v + 0.0:.9g}" for v in values)


def _turned(v):
    """図面の向き（Z が上）を Core の向き（Y が上）に。"""
    return v[0], v[2], -v[1]


def split_springs(parts, glbs, machine):
    """伸び縮みするばねを上下の半分に分け、それぞれを端の部品と一緒に動かす。(parts, glbs, machine)。

    Core は形を伸ばせない。縮むと真ん中で重なり、伸びると少し開く（Core のサスペンションの見本と同じ見せ方）。力は出さない。
    """
    parts, glbs, groups = list(parts), list(glbs), [list(g) for g in machine["groups"]]
    for s in machine["springs"]:
        i = next(k for k, p in enumerate(parts) if p["name"] == s["name"])
        whole, glb, used, halves = parts.pop(i), glbs.pop(i), {p["name"] for p in parts}, []
        for (data, place), end, to in zip(halve(glb, whole["origin"], [v / 1000 for v in _turned(s["at"])], _turned(s["axis"])), ("low", "high"), s["ends"]):
            name = f"{s['name']}_{end}"
            while name in used:
                name += "_"
            halves.append({**whole, **place, "name": name, "mass": whole["mass"] * place["share"], "sha": hashlib.sha256(data).hexdigest()})
            glbs.append(data)
            if to >= 0:
                groups[to].append(name)
        parts += halves
    return parts, glbs, {**machine, "groups": groups}


def _bodies(machine, parts, glbs):
    """一緒に動く部品を 1 つの剛体にまとめる。[{"parts", "mass", "center" (m、設計の中で), "inertia"}]。

    1 個ずつ溶接でつなぐと、軽い部品と重い部品の差で Core の計算が発散する（9 g のリングと 7.8 kg のクランクで確認）。
    """
    import numpy as np
    known, out = {p["name"]: (p, glb) for p, glb in zip(parts, glbs, strict=True)}, []
    for g in machine["groups"]:
        each = [(p, np.array(p["origin"]) + c, i) for n in g for p, glb in [known[n]] for c, i in [weigh(glb, p["mass"])]]
        mass = sum(p["mass"] for p, _, _ in each)
        center = sum(p["mass"] * c for p, c, _ in each) / mass
        inertia = sum(i + p["mass"] * (np.dot(c - center, c - center) * np.eye(3) - np.outer(c - center, c - center)) for p, c, i in each)
        out.append({"parts": [p for p, _, _ in each], "mass": mass, "center": center.tolist(), "inertia": np.diag(inertia).tolist()})
    return out


def machine_xml(tag, machine, names, bodies, foot, position):
    """動く機械の (<asset> に足す計算式, <equality>, <control>)。names は組の番号 → Core での剛体の名前。

    モーターはどれも速さで動かし、計算式が 1 刻みごとに、行くべき所との差を直しながら速さを決める。
    """
    attr, tag, links = quoteattr, _plain(tag), machine["joints"]

    def spot(at):
        return _n(a - b + c for a, b, c in zip(at, foot, position))

    def point(i):
        """関節の位置。直動は軸の線が決まらないので、動く部品の所に置く。"""
        j = links[i]
        return spot(bodies[j["b"]]["center"] if j["type"] == "slide" else [v / 1000 for v in _turned(j["at"])])
    driven = {d["joint"] for d in machine["drivers"]} | {f["joint"] for f in machine["follows"]}
    rows, lines, params, charts = [], [], [], []
    for i, j in enumerate(links):
        more = ' motor="speed" target="0"' if i in driven else f' pitch="{j["pitch"] / 1000:.9g}"' if j["type"] == "screw" else ""
        rows.append(f'<joint name="{tag}_j{i}" type="{j["type"]}" body1={attr(names[j["b"]])} body2={attr("world" if j["a"] < 0 else names[j["a"]])} '
                    f'anchor="{point(i)}" axis="{_n(_turned(j["axis"]))}"{more}/>')
    for n, g in enumerate(machine["gears"]):
        one, two = links[g["a"]], links[g["b"]]
        axis = _turned(one["axis"])
        rows.append(f'<joint name="{tag}_g{n}" type="gear" body1={attr(names[one["b"]])} body2={attr(names[two["b"]])} anchor="{point(g["a"])}" axis="{_n(axis)}" '
                    f'ratio="{abs(g["ratio"]):.9g}"{" epicyclic=" + attr("true") if g["ratio"] > 0 else ""} anchor2="{point(g["b"])}" axis2="{_n(axis)}"/>')

    def read(i):
        return (f"joint:{tag}_j{i}.pos", f"joint:{tag}_j{i}.vel") if links[i]["type"] == "slide" else (f"joint:{tag}_j{i}.angle", f"joint:{tag}_j{i}.rate")

    def unit(i):
        return 0.001 if links[i]["type"] == "slide" else 1

    def where(by, i, k, x):
        """関節 i の行くべき所（m か rad）。x は、動かす寸法の今の値の式。"""
        d = machine["drivers"][k]
        if not isinstance(by, list):
            return f"{by * unit(i):.12g} * ({x} - {d['value']:.12g})"
        if d["loop"]:
            x = f"{d['min']:.12g} + mod({x} - {d['min']:.12g}, {d['max'] - d['min']:.12g})"
        return f"curve({x}, {', '.join(f'{v:.9g}, {q * unit(i):.9g}' for v, q in by)})"
    for k, d in enumerate(machine["drivers"]):
        i, by = d["joint"], d["by"]
        angle, rate = read(i)
        straight, label = not isinstance(by, list), re.sub(r"（.*", "", d["title"])[:24] or d["name"]
        if d["loop"] and straight:
            turn = d["unit"] != "mm"
            params.append(f'<param name="{tag}_speed{k}" value="{RPM}" min="{-FASTEST}" max="{FASTEST}" label={attr(label + "の速さ（" + ("rpm" if turn else "毎分") + "）")}/>')
            # 止まった所から 0.5 秒かけて速くする。1 rpm は、動かす寸法で毎秒 6°
            lines += [f"w{k} = {(6 if turn else (d['max'] - d['min']) / 60) * by * unit(i):.12g} * ratelimit(param:{tag}_speed{k} * min(time * 2, 1), 240, 240)", f"joint:{tag}_j{i}.target = w{k}"]
        else:
            middle, half = (d["min"] + d["max"]) / 2, (d["max"] - d["min"]) / 2
            start = math.asin(max(-1.0, min(1.0, (d["value"] - middle) / half)))
            params += [f'<param name="{tag}_auto{k}" value="1" min="0" max="1" step="1" label={attr(label + "を自動で往復")}/>',
                       f'<param name="{tag}_to{k}" value="{d["value"]:.9g}" min="{d["min"]:.9g}" max="{d["max"]:.9g}" label={attr(label + "（" + d["unit"] + "）")}/>']
            fast = half * 2 * math.pi / SWEEP
            lines += [f"s{k} = {middle:.12g} + {half:.12g} * sin({2 * math.pi / SWEEP:.12g} * time + {start:.12g})",
                      f"x{k} = ratelimit(if(param:{tag}_auto{k} > 0.5, s{k}, param:{tag}_to{k}), {fast * 1.5:.9g}, {fast * 1.5:.9g})", f"u{k} = {where(by, i, k, f'x{k}')}",
                      f"joint:{tag}_j{i}.target = derivative(u{k}) + 20 * (u{k} - {angle})"]
        followed = any(k == n for f in machine["follows"] for n, _ in f["by"])
        if followed and straight:  # 追従する物は、モーターに言った所ではなく、実際に動いた所に合わせる
            lines += [f"d{k} = {d['value']:.12g} + {angle} / {by * unit(i):.12g}", f"v{k} = {rate} / {by * unit(i):.12g}"]
        elif followed:
            lines += [f"d{k} = x{k}", f"v{k} = derivative(x{k})"]
        lines.append(f"scope:drive{k} = joint:{tag}_j{i}.{'force' if links[i]['type'] == 'slide' else 'torque'}")
        charts.append(f'<chart title={attr(label + "を動かす力（" + ("N" if links[i]["type"] == "slide" else "N·m") + "、摩擦なし）")} signals="{tag}_drive/scope:drive{k}" span="10"/>')
    for n, f in enumerate(machine["follows"]):
        i = f["joint"]
        now, soon = (" + ".join(where(by, i, k, f"(d{k}{more.format(k=k)})") for k, by in f["by"]) for more in ("", " + v{k} * 0.002"))
        lines += [f"f{n} = {now}", f"joint:{tag}_j{i}.target = ({soon} - f{n}) / 0.002 + 20 * (f{n} - {read(i)[0]})"]
    formula = f'    <formula name="{tag}_drive">\n' + "".join(f"      <source line={attr(line)}/>\n" for line in lines) + "    </formula>\n"
    return (formula, "  <equality>\n" + "".join(f"    {r}\n" for r in rows) + "  </equality>\n",
            f'  <control>\n    <controller formula="{tag}_drive" period="0"/>\n' + "".join(f"    {r}\n" for r in params + charts) + "  </control>\n")


def scene_xml(names, meshes, parts, position, fixed, model="rocky", camera=False, machine=None):
    """position は全体の底の中心 (m)。Core の剛体の原点は凸包の重心なので、部品ごとにその高さを足す。

    machine は (組の名前, machine.plan の答え, 部品ごとの .glb)。一緒に動く部品は 1 つの剛体にし、もとの部品を見た目として付ける。
    機械の部品どうしは当てない（はまり合う所の凸包が弾き合う）。動く部品は、ほかの物にも当たらない。
    """
    attr, places = quoteattr, _layout(parts)
    formula = tail = ""
    moving = {n for g in machine[1]["groups"] for n in g} if machine else set()
    if machine:
        tag, plan, glbs = machine
        groups, foot, called = _bodies(plan, parts, glbs), _foot(parts), {p["name"]: n for p, n in zip(parts, names)}
        formula, *rest = machine_xml(tag, plan, [called[g["parts"][0]["name"]] for g in groups], groups, foot, position)
        tail = "".join(rest)
        shape = {p["name"]: mesh for p, (mesh, _) in zip(parts, meshes)}
        solid = ""
        for k, g in enumerate(groups):
            formula += f'    <prefab name="{_plain(tag)}_b{k}">\n' + "".join(
                f'      <part name={attr(p["name"])} type="mesh" mesh={attr(shape[p["name"]])} pos="{_n(a - b for a, b in zip(p["origin"], g["center"]))}" size="1 1 1"/>\n'
                for p in g["parts"]) + "    </prefab>\n"
            solid += (f'    <body name={attr(called[g["parts"][0]["name"]])} pos="{_n(a - b + c for a, b, c in zip(g["center"], foot, position))}">\n'
                      f'      <geom type="box" size="0.0005 0.0005 0.0005" mass="{g["mass"]:.9g}" inertia="{_n(g["inertia"])}" layer="1" nocollide="0 1 2 3 4 5 6 7"/>\n'
                      f'      <prefab name="{_plain(tag)}_b{k}"/>\n    </body>\n')
    # 固定した物は穴やくぼみまで当たる。動く物は Core が安定して扱える凸包にする。
    still = fixed or bool(machine)
    kind = (' fixed="true"' if still else ""), (' collision="trimesh"' if still else "") + (' layer="1" nocollide="1"' if machine else "")
    view = option = ""
    if camera:
        reach = max(math.hypot(x, z) + p["radius"] for p, (x, _, z) in zip(parts, places))
        reach = max(reach, max(y - p["bottom"] + 2 * p["radius"] for p, (_, y, _) in zip(parts, places)) / 2)
        middle = sum(y * p["mass"] for p, (_, y, _) in zip(parts, places)) / sum(p["mass"] for p in parts)
        view = f'    <camera name="cam0" target="0 {middle:.6g} 0" azimuth="35" elevation="25" radius="{max(0.3, reach * (4 if machine else 6)):.6g}"/>\n'
        # 自分のシーンなので、小さい部品でも落ち着く設定にする。
        option = '  <option envelope="0.0002" sleeping="false"/>\n'
        if machine:
            option = '  <option rate="120" substeps="4" iterations="100" recovery="10" envelope="0.0002" sleeping="false" lineardamping="0" angulardamping="0"/>\n'
    assets = "".join(f'    <mesh name={attr(mesh)} file={attr(file)} scale="1"/>\n' for mesh, file in dict.fromkeys(meshes))
    bodies = "".join(
        f'    <body name={attr(name)} pos="{" ".join(f"{a + b:.6g}" for a, b in zip(position, place))}"{kind[0]}>\n'
        f'      <geom type="mesh" mesh={attr(mesh)} size="{p["radius"]:.6g}" mass="{p["mass"]:.6g}"{kind[1]}/>\n    </body>\n'
        for name, (mesh, _), p, place in zip(names, meshes, parts, places) if p["name"] not in moving)
    if machine:
        bodies += solid
    return (f'<wizengine model={attr(model)} version="{SCENE_VERSION}">\n{option}  <asset>\n{assets}{formula}  </asset>\n'
            f'  <worldbody>\n{view}{bodies}  </worldbody>\n{tail}</wizengine>\n')
