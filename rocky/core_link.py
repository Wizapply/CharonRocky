"""Charon Core との接続。Core の口に触れるのはこのファイルだけ。

仕様は Core の docs/dev/rocky-link.md。
"""

import json
import re
import urllib.error
import urllib.request
from urllib.parse import quote, urlencode
from xml.sax.saxutils import quoteattr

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

    def place(self, design, version, build, glb, position, fixed, replace=()):
        """今のシーンへ 1 個足す。Core が適用し終えた結果だけを成功とする。

        replace（箱の名前）があれば、足す代わりに、その仮の箱の形を入れ替える。置く場所と
        固定は箱のものを Core が引き継ぐ。
        """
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
        mesh = mesh_name(design, version, build)
        file, _ = self._upload(prefix, mesh + ".glb", glb, "モデル")
        name = _free_name(f"{design}_v{version}", scene.decode("utf-8", "replace"))
        if replace:
            position, fixed = (0, 0, 0), False  # 箱の底の中心から見た位置
        xml = scene_xml(name, mesh, file, build, position, fixed)
        query = "?" + urlencode([("replace", n) for n in replace]) if replace else ""
        status, _, data = _call(prefix + "/append" + query, xml.encode(), {"Content-Type": "text/xml", "If-Match": revision},
                                timeout=60)
        reply = _json(data)
        if status != 200 or not reply.get("ok"):
            raise CoreError(reply.get("error") or f"Core が配置を断りました（{status}）")
        warnings = [str(w) for w in reply.get("warnings", [])]
        if not fixed and build["radius"] < SMALL:
            warnings.append("小さい部品は傾いたまま止まることがあります。その場合は Core の ⚙ ワールド でスリープを切ってください")
        return {"name": "、".join(replace) or name, "scene": info.get("scene", ""), "warnings": warnings}

    def export_scene(self, design, version, build, glb):
        """部品 1 個だけの独立したシーンを置く。開いているシーンには触らない。"""
        prefix, _ = self._editor()
        mesh = mesh_name(design, version, build)
        file, _ = self._upload(prefix, mesh + ".glb", glb, "モデル")
        xml = scene_xml(f"{design}_v{version}", mesh, file, build, (0, 0.01, 0), False, model=mesh, camera=True)
        _, created = self._upload(prefix, mesh + ".xml", xml.encode(), "シーン")
        return {"scene": mesh, "created": created}


def mesh_name(design, version, build):
    return f"rocky_{design}_v{version}_{build['sha'][:8]}"


def _free_name(base, scene_text):
    used = set(re.findall(r'<body\b[^>]*?\bname="([^"]*)"', scene_text))
    n = 1
    while f"{base}_{n}" in used:
        n += 1
    return f"{base}_{n}"


def scene_xml(name, mesh, file, build, position, fixed, model="rocky", camera=False):
    """position は部品の底の中心 (m)。Core の剛体の原点は凸包の重心なので、その高さを足す。"""
    x, y, z = position
    attr = quoteattr
    # 固定した物は穴やくぼみまで当たる。動く物は Core が安定して扱える凸包にする。
    collision = ' collision="trimesh"' if fixed else ""
    view = option = ""
    if camera:
        far = max(0.3, build["radius"] * 6)
        view = f'    <camera name="cam0" target="0 {build["bottom"]:.6g} 0" azimuth="35" elevation="25" radius="{far:.6g}"/>\n'
        # 自分のシーンなので、小さい部品でも落ち着く設定にする。
        option = '  <option envelope="0.0002" sleeping="false"/>\n'
    return (f'<wizengine model={attr(model)} version="{SCENE_VERSION}">\n{option}  <asset>\n'
            f'    <mesh name={attr(mesh)} file={attr(file)} scale="1"/>\n  </asset>\n  <worldbody>\n{view}'
            f'    <body name={attr(name)} pos="{x:.6g} {y + build["bottom"]:.6g} {z:.6g}"{" fixed=" + attr("true") if fixed else ""}>\n'
            f'      <geom type="mesh" mesh={attr(mesh)} size="{build["radius"]:.6g}" mass="{build["mass"]:.6g}"{collision}/>\n'
            f'    </body>\n  </worldbody>\n</wizengine>\n')
