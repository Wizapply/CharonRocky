"""Charon Core との接続。Core の口に触れるのはこのファイルだけ。

仕様は Core の docs/dev/rocky-link.md。
"""

import json
import math
import re
import urllib.error
import urllib.request
from urllib.parse import quote, urlencode
from xml.sax.saxutils import quoteattr, unescape

from .asset import parts_of

API_VERSION = 1
SCENE_VERSION = 4
MAX_REPLY = 32 * 1024 * 1024
# これより小さい（大きさの半分、m）動く部品は、Core の既定の設定では、揺れが収まる前に
# スリープして傾いたまま止まることがある（docs/02-architecture/core-interface.md）。
SMALL = 0.02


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
            prefix, info = self._editor(timeout=2)
        except CoreError as e:
            return {"url": self.base, "online": False, "error": str(e)}
        return {"url": self.base, "online": True, "page": prefix + "/", "version": info.get("version", ""),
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

    def place(self, design, version, build, glbs, position, fixed, replace=()):
        """今のシーンへ 1 組足す。Core が適用し終えた結果だけを成功とする。

        glbs は部品の数だけ。複数の部品は、設計どおりの並びで、1 度に足す（一部だけ入ることはない）。

        replace（箱の名前）があれば、足す代わりに、その仮の箱の形を入れ替える。置く場所と
        固定は箱のものを Core が引き継ぐ。
        """
        parts = parts_of(build)
        if replace and len(parts) > 1:
            raise CoreError("部品が複数ある設計は、仮の箱と入れ替えられません。入れ替えずに配置してください")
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
        names = _free_names(f"{design}_v{version}", parts, scene.decode("utf-8", "replace"))
        if replace:
            position, fixed = (0, 0, 0), False  # 箱の底の中心から見た位置
        xml = scene_xml(names, meshes, parts, position, fixed)
        query = "?" + urlencode([("replace", n) for n in replace]) if replace else ""
        status, _, data = _call(prefix + "/append" + query, xml.encode(), {"Content-Type": "text/xml", "If-Match": revision},
                                timeout=60)
        reply = _json(data)
        if status != 200 or not reply.get("ok"):
            raise CoreError(reply.get("error") or f"Core が配置を断りました（{status}）")
        warnings = [str(w) for w in reply.get("warnings", [])]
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

    def export_scene(self, design, version, build, glbs):
        """この設計だけの独立したシーンを置く。開いているシーンには触らない。"""
        parts, many = parts_of(build), len(parts_of(build)) > 1
        prefix, _ = self._editor()
        meshes = self._models(prefix, design, version, parts, glbs)
        scene = mesh_name(design, version, build)
        # 部品が複数なら、並びが崩れないよう固定して見せる。
        xml = scene_xml(_free_names(f"{design}_v{version}", parts, ""), meshes, parts, (0, 0 if many else 0.01, 0), many,
                        model=scene, camera=True)
        _, created = self._upload(prefix, scene + ".xml", xml.encode(), "シーン")
        return {"scene": scene, "created": created}


def mesh_name(design, version, build):
    return f"rocky_{design}_v{version}_{build['sha'][:8]}"


def _free_names(base, parts, scene_text):
    """シーンに無い名前。部品が複数なら、同じ番号に部品の名前を付ける。"""
    used = {unescape(n, {"&quot;": '"', "&apos;": "'"}) for n in re.findall(r'<body\b[^>]*?\bname="([^"]*)"', scene_text)}
    n = 1
    while True:
        names = [f"{base}_{n}" + (f"_{p['name']}" if len(parts) > 1 else "") for p in parts]
        if not used.intersection(names):
            return names
        n += 1


def _layout(parts):
    """全体の底の中心（重さで見た中心の真下）から見た、部品ごとの原点 (m)。"""
    floor, total = min(p["origin"][1] - p["bottom"] for p in parts), sum(p["mass"] for p in parts)
    x, z = (sum(p["origin"][i] * p["mass"] for p in parts) / total for i in (0, 2))
    return [(p["origin"][0] - x, p["origin"][1] - floor, p["origin"][2] - z) for p in parts]


def scene_xml(names, meshes, parts, position, fixed, model="rocky", camera=False):
    """position は全体の底の中心 (m)。Core の剛体の原点は凸包の重心なので、部品ごとにその高さを足す。"""
    attr, places = quoteattr, _layout(parts)
    # 固定した物は穴やくぼみまで当たる。動く物は Core が安定して扱える凸包にする。
    collision = ' collision="trimesh"' if fixed else ""
    view = option = ""
    if camera:
        reach = max(math.hypot(x, z) + p["radius"] for p, (x, _, z) in zip(parts, places))
        reach = max(reach, max(y - p["bottom"] + 2 * p["radius"] for p, (_, y, _) in zip(parts, places)) / 2)
        middle = sum(y * p["mass"] for p, (_, y, _) in zip(parts, places)) / sum(p["mass"] for p in parts)
        view = f'    <camera name="cam0" target="0 {middle:.6g} 0" azimuth="35" elevation="25" radius="{max(0.3, reach * 6):.6g}"/>\n'
        # 自分のシーンなので、小さい部品でも落ち着く設定にする。
        option = '  <option envelope="0.0002" sleeping="false"/>\n'
    assets = "".join(f'    <mesh name={attr(mesh)} file={attr(file)} scale="1"/>\n' for mesh, file in dict.fromkeys(meshes))
    bodies = "".join(
        f'    <body name={attr(name)} pos="{" ".join(f"{a + b:.6g}" for a, b in zip(position, place))}"{" fixed=" + attr("true") if fixed else ""}>\n'
        f'      <geom type="mesh" mesh={attr(mesh)} size="{p["radius"]:.6g}" mass="{p["mass"]:.6g}"{collision}/>\n    </body>\n'
        for name, (mesh, _), p, place in zip(names, meshes, parts, places))
    return (f'<wizengine model={attr(model)} version="{SCENE_VERSION}">\n{option}  <asset>\n{assets}  </asset>\n'
            f'  <worldbody>\n{view}{bodies}  </worldbody>\n</wizengine>\n')
