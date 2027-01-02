import http.client
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from rocky import catalog
from rocky.config import Settings, normalize_core_url
from rocky.core_link import CoreError, CoreLink
from rocky.kernel import BuildError, Kernel
from rocky.request import suggest
from rocky.server import RockyServer
from rocky.store import Conflict, Store


@pytest.fixture(scope="session")
def kernel(tmp_path_factory):
    k = Kernel(tmp_path_factory.mktemp("cache"))
    yield k
    k.close()


def all_specs():
    for part, d in catalog.PARTS.items():
        choice = next((p for p in d["params"] if p["type"] == "choice"), None)
        for option in choice["options"] if choice else [None]:
            yield {"part": part, "params": {choice["key"]: option} if choice else {}}
    yield {"part": "plate", "params": {"nx": 0, "corner": 0}}
    yield {"part": "plate", "params": {"nx": 5, "ny": 1, "width": 120}}
    yield {"part": "plate", "params": {"nx": 1, "ny": 1, "hole": 10, "corner": 5}}  # 角の丸みと穴が同じ半径
    yield {"part": "shaft", "params": {"d1": 10, "d2": 10}}
    yield {"part": "spur_gear", "params": {"teeth": 17, "module": 1, "bore": 5}}
    yield {"part": "spring", "params": {"wire_d": 1, "outer_d": 8, "length": 60, "coils": 30}}      # 巻数が多い
    yield {"part": "spring", "params": {"wire_d": 12, "outer_d": 110, "length": 300, "coils": 7}}
    yield {"part": "spring", "params": {"wire_d": 2, "outer_d": 8, "length": 10.5, "coils": 2}}     # いちばん縮めた所
    yield {"part": "spring", "params": {"wire_d": 0.2, "outer_d": 3, "length": 10, "coils": 4.5}}


@pytest.mark.parametrize("spec", list(all_specs()), ids=lambda s: s["part"] + "-" + "-".join(map(str, s["params"].values())))
def test_every_part_matches_its_expected_size(kernel, spec):
    r = kernel.build(spec)
    assert r["ok"], [c for c in r["checks"] if not c["ok"]]
    folder = kernel.folder(r["key"])
    assert (folder / "part.glb").read_bytes()[:4] == b"glTF"
    assert (folder / "part.step").read_text("utf-8", "replace").startswith("ISO-10303-21")


def test_glb_is_metres_y_up_and_rests_on_its_bottom(kernel):
    r = kernel.build({"part": "plate", "params": {}})
    raw = (kernel.folder(r["key"]) / "part.glb").read_bytes()
    doc = json.loads(raw[20:20 + int.from_bytes(raw[12:16], "little")])
    lo, hi = doc["accessors"][0]["min"], doc["accessors"][0]["max"]
    assert [round(b - a, 6) for a, b in zip(lo, hi)] == [0.08, 0.005, 0.05]
    assert r["bottom"] == pytest.approx(-lo[1])
    assert r["mass"] == pytest.approx((80 * 50 - (4 - 3.14159265) * 25 - 3.14159265 * 5.5**2) * 5e-9 * 2700, rel=1e-6)


@pytest.mark.parametrize("spec", [
    {"part": "nope"}, {"part": []}, {"part": "plate", "params": {"width": "80"}},
    {"part": "plate", "params": {"width": float("nan")}}, {"part": "plate", "params": {"width": True}},
    {"part": "plate", "params": {"nx": 1.5}}, {"part": "plate", "params": {"evil": 1}},
    {"part": "plate", "params": {"hole": 30}}, {"part": "plate", "params": {"nx": 20}},
    {"part": "plate", "params": {"corner": 24, "margin": 5}}, {"part": "bracket", "params": {"hole": 25}},
    {"part": "hex_nut", "params": {"size": "M7"}}, {"part": "spur_gear", "params": {"bore": 39}},
    {"part": "spring", "params": {"outer_d": 7.5}}, {"part": "spring", "params": {"length": 18.8}},
])
def test_bad_specs_are_refused(spec):
    with pytest.raises(ValueError):
        catalog.normalize(spec)


def test_spring_rate_is_told(kernel):
    """k = G d⁴ / (8 D³ n)。線径 2、中心径 14、6 巻の鋼線を、手で計算した値。"""
    told = {c["name"]: c["text"] for c in kernel.build({"part": "spring"})["checks"]}
    assert told["ばね定数"].startswith("9.536 N/mm") and told["密着長"].startswith("18 mm")
    assert catalog.spring_rate("steel", 2, 16, 6) == pytest.approx(78500 * 16 / (8 * 2744 * 6))
    assert catalog.spring_rate("brass", 2, 16, 6) < catalog.spring_rate("steel", 2, 16, 6) / 1.9 and catalog.spring_rate("pom", 2, 16, 6) is None


def test_worker_timeout_kills_it_and_the_next_build_works(kernel, tmp_path):
    k = Kernel(tmp_path)
    try:
        k.build({"part": "shaft"})
        k.build_timeout = 0
        with pytest.raises(BuildError):
            k.build({"part": "shaft", "params": {"l1": 41}})
        assert k._proc is None
        k.build_timeout = 60
        assert k.build({"part": "shaft", "params": {"l1": 41}})["ok"]
        assert not list(tmp_path.glob("tmp-*"))
    finally:
        k.close()


def test_store_keeps_versions_and_refuses_stale_saves(kernel, tmp_path):
    store = Store(tmp_path)
    a, b = kernel.build({"part": "washer"}), kernel.build({"part": "washer", "params": {"size": "M8"}})
    store.save("w1", 0, a, kernel.folder(a["key"]))
    before = store.version("w1", 1)
    with pytest.raises(Conflict):
        store.save("w1", 0, b, kernel.folder(b["key"]))
    assert len(store.save("w1", 1, b, kernel.folder(b["key"]))["versions"]) == 2
    assert store.version("w1", 1) == before
    with pytest.raises(ValueError):
        store.save("../x", 0, a, kernel.folder(a["key"]))
    with pytest.raises(ValueError):
        store.save("bad", 0, {**a, "ok": False}, kernel.folder(a["key"]))
    with pytest.raises(KeyError):
        store.version("w1", 3)


@pytest.mark.parametrize("url", ["", "ftp://a", "http://u:p@a", "http://a/?q=1", "http://a:99999", "http://a b", "javascript:1"])
def test_bad_core_urls(url):
    with pytest.raises(ValueError):
        normalize_core_url(url)


class FakeCore(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, status, value, head=()):
        body = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.send_response(status)
        for k, v in [("Content-Length", str(len(body))), *head]:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        s = self.server
        if self.path == "/cam0/link":
            self.reply(200, s.info)
        elif self.path == "/cam0/scene.xml":
            self.reply(200, b'<wizengine><worldbody><body name="w1_v1_1"/></worldbody></wizengine>', [("ETag", '"r1"')])
        else:
            self.reply(404, {})

    def do_POST(self):
        s = self.server
        body = self.rfile.read(int(self.headers["Content-Length"]))
        s.posts.append((self.path, self.headers.get("If-Match"), body))
        if "/upload" in self.path:
            self.reply(200, {"ok": True, "file": "models/x.glb"})
        else:
            self.reply(*s.append)


@pytest.fixture
def core():
    s = ThreadingHTTPServer(("127.0.0.1", 0), FakeCore)
    s.info = {"app": "CharonCore", "api": 1, "sceneVersion": 4, "mode": "editor", "editorPage": True, "version": "1"}
    s.append, s.posts = (200, {"ok": True, "added": 1}), []
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s
    s.shutdown()
    s.server_close()


BUILD = {"sha": "ab12cd34ef", "bottom": 0.002, "radius": 0.006, "mass": 0.01}


def test_place_sends_the_revision_and_reports_refusals(core):
    link = CoreLink(f"http://127.0.0.1:{core.server_port}")
    assert link.place("w1", 1, BUILD, [b"glb"], (1, 0, 2), False)["name"] == "w1_v1_2"  # 使われている名前を避ける
    path, match, body = core.posts[-1]
    assert (path, match) == ("/cam0/append", '"r1"') and b'pos="1 0.002 2"' in body and b"trimesh" not in body
    core.append = (412, {"ok": False, "error": "changed"})
    with pytest.raises(CoreError, match="changed"):
        link.place("w1", 1, BUILD, [b"glb"], (0, 0, 0), True)
    core.append = (200, b"ok")  # 中身の無い「ok」は成功とみなさない
    with pytest.raises(CoreError):
        link.place("w1", 1, BUILD, [b"glb"], (0, 0, 0), True)


def test_place_swaps_placeholder_boxes_only_when_core_can(core):
    link = CoreLink(f"http://127.0.0.1:{core.server_port}")
    with pytest.raises(CoreError, match="入れ替え"):  # 古い Core は replace を無視して足してしまう
        link.place("w1", 1, BUILD, [b"glb"], (0, 0, 0), False, ["歯車 &1"])
    assert core.posts == []
    core.info["replace"] = True
    assert link.place("w1", 1, BUILD, [b"glb"], (9, 9, 9), True, ["歯車 &1", "b"])["name"] == "歯車 &1、b"
    path, match, body = core.posts[-1]
    assert parse_qs(urlsplit(path).query) == {"replace": ["歯車 &1", "b"]} and match == '"r1"'
    assert b'pos="0 0.002 0"' in body and b"trimesh" not in body and b"fixed" not in body


# (依頼文, 部品, 読み取るはずの寸法)。寸法は書いてある物を全部並べる。
REQUESTS = [
    ("spur gear, module 2, 20 teeth, 10 mm wide, steel", "spur_gear", {"module": 2, "teeth": 20, "thickness": 10}),
    ("平歯車、モジュール２、２０歯、歯幅10mm、軸穴φ8、鋼", "spur_gear", {"module": 2, "teeth": 20, "thickness": 10, "bore": 8}),
    ("Spur gear with 8 mm bore 12 mm wide, m=1.5, 24-teeth", "spur_gear", {"module": 1.5, "teeth": 24, "thickness": 12, "bore": 8}),
    ("モーター軸用の歯車 歯数30 モジュール1 厚さ1cm 6mmの軸穴 POM製", "spur_gear", {"module": 1, "teeth": 30, "thickness": 10, "bore": 6}),
    ("アルミの穴あき板 100×60×8 mm、穴径6.6mm、穴4つ", "plate", {"width": 100, "depth": 60, "thickness": 8, "hole": 6.6, "nx": 2, "ny": 2}),
    ("plate 120 mm wide, 80 mm deep, 5 mm thick, 6 holes, corner radius 3", "plate",
     {"width": 120, "depth": 80, "thickness": 5, "nx": 3, "ny": 2, "corner": 3}),
    ("板 幅80 奥行50 厚さ5 穴なし", "plate", {"width": 80, "depth": 50, "thickness": 5, "nx": 0, "ny": 0}),
    ("軸受用のL字ブラケット 幅40mm 厚さ5mm 穴径6mm", "bracket", {"width": 40, "thickness": 5, "hole": 6}),
    ("直径10mm、長さ100mmの軸", "shaft", {"d1": 10, "d2": 10, "l1": 50, "l2": 50}),
    ("steel shaft, 0.012 m diameter, 80 mm long", "shaft", {"d1": 12, "d2": 12, "l1": 40, "l2": 40}),
    ("六角穴付きボルト M6x20", "cap_screw", {"size": "M6-1", "length": 20}),
    ("socket head cap screw M8 x 1.25 x 30", "cap_screw", {"size": "M8-1.25", "length": 30}),
    ("M10ナット", "hex_nut", {"size": "M10-1.5"}),
    ("M6ボルト用の平座金", "washer", {"size": "M6"}),
    ("深溝玉軸受 6200ZZ", "bearing", {"size": "6200"}),
    ("bearing 10x30x9 mm", "bearing", {"size": "6200"}),
    ("圧縮コイルばね、線径1.5、外径12、自由長30、有効巻数7", "spring", {"wire_d": 1.5, "outer_d": 12, "length": 30, "coils": 7}),
    ("compression spring, wire diameter 2 mm, outer diameter 20 mm, free length 50 mm, 7 active coils", "spring", {"wire_d": 2, "outer_d": 20, "length": 50, "coils": 7}),
    ("ピアノ線のばね 線径1.5mm 内径12mm 長さ30mm 総巻数8", "spring", {"wire_d": 1.5, "outer_d": 15, "length": 30, "coils": 6}),
    ("φ20のばね 線径2 長さ50 7巻", "spring", {"wire_d": 2, "outer_d": 20, "length": 50, "coils": 7}),
    ("plate 90x45x6mm with 3.4 mm holes", "plate", {"width": 90, "depth": 45, "thickness": 6, "hole": 3.4}),
]


@pytest.mark.parametrize("text,part,given", REQUESTS, ids=[r[0][:24] for r in REQUESTS])
def test_requests_are_read_without_losing_a_number(text, part, given):
    r = suggest(text)
    assert r["part"] == part
    assert {k: v for k, v in r["params"].items() if k in given} == given
    assert len(r["read"]) == len(given) + (r["read"][0].startswith("材質"))  # 書いていない寸法を「読んだ」と言わない
    assert not [n for n in r["notes"] if "読み取っていない" in n or "作れません" in n], r["notes"]
    catalog.normalize({k: r[k] for k in ("part", "material", "params")})


@pytest.mark.parametrize("text,word", [
    ("木製の椅子", "当てはまりません"), ("かさ歯車 モジュール2", "まだ作れません"), ("六角ボルト M8x30", "まだ作れません"),
    ("歯車と軸のセット", "決められません"), ("平歯車 外径44 モジュール2", "読み取っていない数があります: 44"),
    ("平歯車 歯数500", "歯数は 12〜120"), ("M7ナット", "M7 は作れません"), ("ステンレスの平歯車 モジュール1", "登録がありません"),
    ("板 穴7個", "穴 7 個"), ("段付き軸 太い側の径12 細い側の径8 全長60", "段の位置"), ("ナット M6x0.75", "ピッチ 0.75"),
    ("引張ばね 線径1", "まだ作れません"), ("板ばね 厚さ1", "まだ作れません"), ("M6のばね座金", "まだ作れません"), ("ばね 線径3 外径10", "4 倍以上"),
])
def test_what_cannot_be_read_is_said(text, word):
    assert word in " / ".join(suggest(text)["notes"])


@pytest.mark.parametrize("change", [{"mode": "simulate"}, {"api": 2}, {"sceneVersion": 5}, {"app": "x"}, {"assetEdit": True},
                                    {"editorPage": False}])
def test_place_writes_nothing_when_core_cannot_take_it(core, change):
    core.info.update(change)
    with pytest.raises(CoreError):
        CoreLink(f"http://127.0.0.1:{core.server_port}").place("w1", 1, BUILD, [b"glb"], (0, 0, 0), False)
    assert core.posts == []


@pytest.fixture
def rocky(kernel, tmp_path):
    s = RockyServer(Settings(tmp_path, 0, "http://127.0.0.1:1"), kernel, Store(tmp_path / "designs"))
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s
    s.shutdown()
    s.server_close()


def call(server, method, path, body=None, **headers):
    c = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=60)
    head = {"Content-Type": "application/json", **{k.replace("_", "-"): v for k, v in headers.items()}}
    c.request(method, path, None if body is None else json.dumps(body), head)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, json.loads(data) if r.headers.get_content_type() == "application/json" else data


def test_http_design_flow_without_core(rocky):
    assert call(rocky, "GET", "/api/link")[1]["app"] == "CharonRocky"
    build = call(rocky, "POST", "/api/build", {"part": "washer"})[1]
    assert call(rocky, "POST", "/api/designs/w/versions", {"base": 0, "key": build["key"]})[0] == 200
    assert call(rocky, "POST", "/api/designs/w/versions", {"base": 0, "key": build["key"]})[0] == 409
    assert call(rocky, "GET", "/api/designs/w/v1/part.step")[1].startswith(b"ISO-10303")
    assert call(rocky, "GET", "/api/status")[1]["core"]["online"] is False
    assert call(rocky, "POST", "/api/suggest", {"text": "M6 washer"})[1]["part"] == "washer"
    assert call(rocky, "POST", "/api/suggest", {"text": ""})[0] == 400
    assert call(rocky, "POST", "/api/designs/w/v1/place", {"replace": "box"})[0] == 400
    status, reply = call(rocky, "POST", "/api/designs/w/v1/place", {})
    assert status == 502 and "Core" in reply["error"]


def test_http_refuses_other_sites_and_paths(rocky):
    ok = {"part": "washer"}
    assert call(rocky, "GET", "/api/link", Host="evil.example")[0] == 403
    assert call(rocky, "POST", "/api/build", ok, Origin="http://evil.example")[0] == 403
    assert call(rocky, "POST", "/api/build", ok, Content_Type="text/plain")[0] == 415
    for path in ("/../config.json", "/%2e%2e/config.json", "/..%5cconfig.json", "/api/builds/00/part.glb",
                 "/api/designs/..%2f..", "/api/designs/w/v0"):
        assert call(rocky, "GET", path)[0] in (400, 404), path
