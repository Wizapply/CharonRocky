"""AI の部品の保存と、Core への配置。AI は模擬で、外へは何も送らない。"""

import io
import json
import struct
import threading
import xml.etree.ElementTree as ET
import zipfile

import pytest
from test_chat import Ai, asked, finish, settings  # noqa: F401
from test_design import CODE, PLAN, REQUEST, as_code, as_json
from test_rocky import BUILD, FakeCore, call, core  # noqa: F401

from rocky import asset
from rocky.chat import Jobs
from rocky.core_link import CoreError, CoreLink
from rocky.server import RockyServer
from rocky.store import Store

TWO_PLAN = {
    "title": "台とピン", "origin": "台の底の中心", "material": "steel",
    "params": {"w": {"value": 40, "source": "user"}, "t": {"value": 10, "source": "user"}, "d": {"value": 8, "source": "user"},
               "h": {"value": 30, "source": "user"}},
    "parts": ["base", "pin"],
    "checks": [{"part": "base", "kind": "size", "axis": "x", "value": "w"}, {"part": "base", "kind": "size", "axis": "y", "value": "w"},
               {"part": "base", "kind": "size", "axis": "z", "value": "t"}, {"part": "base", "kind": "volume", "value": "w*w*t"},
               {"part": "pin", "kind": "size", "axis": "x", "value": "d"}, {"part": "pin", "kind": "size", "axis": "y", "value": "d"},
               {"part": "pin", "kind": "size", "axis": "z", "value": "h"}, {"part": "pin", "kind": "volume", "value": "pi*(d/2)**2*h"},
               {"part": "pin", "kind": "shaft", "d": "d", "count": 1, "axis": "z", "length": "h"}]}
TWO_CODE = """PARAMS = {"w": 40, "t": 10, "d": 8, "h": 30}

def build(p):
    low = (Align.CENTER, Align.CENTER, Align.MIN)
    return {"parts": {"base": Box(p["w"], p["w"], p["t"], align=low),
                      "pin": Pos(10, 5, p["t"]) * Cylinder(p["d"] / 2, p["h"], align=low)}}
"""
TWO_REQUEST = "40 mm 角で厚さ 10 mm の鋼の台と、径 8 mm、長さ 30 mm のピン"


def points(glb):
    size = struct.unpack_from("<I", glb, 12)[0]
    doc = json.loads(glb[20:20 + size])
    count = doc["accessors"][0]["count"]
    flat = struct.unpack_from(f"<{count * 3}f", glb, 28 + size)
    return doc, [flat[i:i + 3] for i in range(0, len(flat), 3)]


@pytest.fixture
def server(settings, sandbox, tmp_path, core):  # noqa: F811
    """start(返事…) で、模擬の AI と模擬の Core につないだ Rocky を返す。"""
    running = []

    def start(*replies):
        settings.port = 0
        settings.set_core_url(f"http://127.0.0.1:{core.server_port}")
        ai = Ai(*replies)
        s = RockyServer(settings, None, Store(tmp_path / "designs"), Jobs(settings, sandbox, ai))
        s.ai = ai
        threading.Thread(target=s.serve_forever, daemon=True).start()
        running.append(s)
        return s
    yield start
    for s in running:
        s.shutdown()
        s.server_close()


def ask(server, text, **more):
    status, job = call(server, "POST", "/api/ai", {"text": text, **more})
    assert status == 200, job
    r = finish(server.jobs.get(job["id"]))
    assert r["status"] == "done", r["message"]
    return r


def test_a_design_survives_a_restart_and_can_be_edited(server, core):  # noqa: F811
    one = server(as_json(PLAN), as_code(CODE))
    job = ask(one, REQUEST)
    assert (job["home"], job["saved"]) == ("", 0)
    assert call(one, "POST", "/api/designs/Bad%20Name/versions", {"base": 0, "ai": job["id"]})[0] == 400
    assert call(one, "POST", "/api/designs/hook/versions", {"base": 0, "ai": job["id"]})[0] == 200
    assert call(one, "POST", "/api/designs/hook/versions", {"base": 0, "ai": job["id"]})[0] == 409
    job = call(one, "GET", f"/api/ai/{job['id']}")[1]
    assert (job["home"], job["saved"]) == ("hook", 1)
    assert call(one, "GET", "/api/designs")[1]["designs"] == [{"name": "hook", "part": "ai", "title": "取付板", "latest": 1}]
    build = call(one, "GET", "/api/designs/hook/v1")[1]
    assert build["request"] == REQUEST and build["spec"] == {"part": "ai", "material": "aluminium", "params": {n: p["value"] for n, p in PLAN["params"].items()}}
    assert call(one, "GET", "/api/designs/hook/v1/part.step")[1].startswith(b"ISO-10303")

    kept = {n: {"value": p["value"], "source": "kept"} for n, p in PLAN["params"].items()}
    edit = {**PLAN, "changes": {"width": "依頼"}, "params": {**kept, "width": {"value": 120, "source": "user"}}}
    two = server(as_json(edit))                                     # 起動し直した Rocky。前の依頼は覚えていない
    job = ask(two, "幅を120に", solid={"base": {"design": "hook", "version": 1}})
    assert (job["editing"], job["home"], job["saved"]) == ("取付板", "hook", 0) and CODE.strip() in asked(two.ai)
    saved = call(two, "POST", "/api/designs/hook/versions", {"base": 1, "ai": job["id"]})[1]
    assert [v["note"] for v in saved["versions"]] == [REQUEST, "幅を120に"]
    assert [call(two, "GET", f"/api/designs/hook/v{v}")[1]["parts"][0]["size"][0] for v in (1, 2)] == pytest.approx([80, 120])
    saved = call(two, "POST", "/api/designs/hook/versions", {"base": 2, "restore": 1})[1]
    assert saved["versions"][2]["note"] == "v1 に戻した"
    assert call(two, "GET", "/api/designs/hook/v3/part.glb")[1] == call(two, "GET", "/api/designs/hook/v1/part.glb")[1]
    for body in ({"base": 3, "restore": "1"}, {"base": 3, "restore": True}):
        assert call(two, "POST", "/api/designs/hook/versions", body)[0] == 400
    for body in ({"base": 3, "restore": 9}, {"base": 3, "ai": "000000000000"}):
        assert call(two, "POST", "/api/designs/hook/versions", body)[0] == 404
    for base, status in (({"design": "none", "version": 1}, 404), ({"design": "../x", "version": 1}, 400), ("hook", 400)):
        assert call(two, "POST", "/api/ai", {"text": "幅を130に", "solid": {"base": base}})[0] == status

    core.info["replace"] = True
    assert call(two, "POST", "/api/designs/hook/v2/place", {"replace": ["箱"]})[0] == 200
    body = ET.fromstring(core.posts[-1][2]).find("worldbody/body")
    assert body.get("pos") == "0 0.003 0"                           # 箱の底の中心から、板の中心まで


def test_parts_keep_their_places(server, core):  # noqa: F811
    s = server(as_json(TWO_PLAN), as_code(TWO_CODE))
    job = ask(s, TWO_REQUEST)
    assert call(s, "POST", "/api/designs/set/versions", {"base": 0, "ai": job["id"]})[0] == 200
    build = call(s, "GET", "/api/designs/set/v1")[1]
    base, pin = build["parts"]
    assert base["origin"] == pytest.approx([0, 0.005, 0], abs=1e-6) and pin["origin"] == pytest.approx([0.01, 0.025, -0.005], abs=1e-6)
    for file, part, height in (("part.glb", base, 0.01), ("part2.glb", pin, 0.03)):
        doc, at = points(call(s, "GET", f"/api/designs/set/v1/{file}")[1])
        low, high = [[f(p[i] for p in at) for i in range(3)] for f in (min, max)]
        assert doc["accessors"][0]["min"] == pytest.approx(low) and doc["accessors"][0]["max"] == pytest.approx(high)
        assert high[1] - low[1] == pytest.approx(height) and part["bottom"] == pytest.approx(height / 2)
    for file in ("part3.glb", "part2.py", "plan.json"):
        assert call(s, "GET", f"/api/designs/set/v1/{file}")[0] == 404
    with zipfile.ZipFile(io.BytesIO(call(s, "GET", "/api/designs/set/v1/steps.zip")[1])) as z:
        assert z.namelist() == ["base.step", "pin.step"] and z.read("pin.step").startswith(b"ISO-10303")

    status, reply = call(s, "POST", "/api/designs/set/v1/place", {"position": [1, 2, 3], "fixed": False})
    assert status == 200 and reply["name"] == "set_v1_1_base、set_v1_1_pin" and "弾かれる" in "".join(reply["warnings"])
    assert [p.split("?")[0] for p, *_ in core.posts] == ["/cam0/upload", "/cam0/upload", "/cam0/append"]  # 足すのは 1 度だけ
    doc = ET.fromstring(core.posts[-1][2])
    a, b = ([float(v) for v in e.get("pos").split()] for e in doc.iterfind("worldbody/body"))
    assert [q - p for p, q in zip(a, b)] == pytest.approx([0.01, 0.02, -0.005], abs=1e-5) and a[1] == pytest.approx(2.005)
    assert (a[0] * base["mass"] + b[0] * pin["mass"]) / (base["mass"] + pin["mass"]) == pytest.approx(1, abs=1e-5)

    core.posts.clear()
    core.info["replace"] = True
    status, reply = call(s, "POST", "/api/designs/set/v1/place", {"replace": ["箱"]})
    assert status == 502 and "複数" in reply["error"] and core.posts == []
    assert call(s, "POST", "/api/designs/set/v1/export", {})[0] == 200
    doc = ET.fromstring(core.posts[-1][2])
    assert [e.get("fixed") for e in doc.iterfind("worldbody/body")] == ["true", "true"]
    assert doc.get("model") == f"rocky_set_v1_{build['sha'][:8]}"


def test_same_parts_share_a_model_and_names_do_not_clash(core):  # noqa: F811
    part = {**BUILD, "origin": [0, 0, 0]}
    build = {"sha": "ffffffffff", "spec": {"part": "ai"}, "parts": [{**part, "name": "1"}, {**part, "name": "ピン", "origin": [0.1, 0, 0]}]}
    reply = CoreLink(f"http://127.0.0.1:{core.server_port}").place("w1", 1, build, [b"a", b"a"], (0, 0, 0), True)
    assert reply["name"] == "w1_v1_1_1、w1_v1_1_ピン" and reply["warnings"] == []
    assert len(core.posts) == 2 and len(ET.fromstring(core.posts[-1][2]).findall("asset/mesh")) == 1


def test_unfinished_shapes_are_not_saved(settings, sandbox):  # noqa: F811
    wrong = as_code(CODE.replace("2, 2)", "2, 1)"))
    jobs = Jobs(settings, sandbox, Ai(as_json(PLAN), wrong, wrong, wrong))
    job = jobs.start(REQUEST)
    assert finish(job)["status"] == "unfinished" and job.built
    with pytest.raises(ValueError, match="検査"):
        jobs.pack(job.id)


def flat_glb(at, **change):
    doc = {"accessors": [{"count": len(at), **change}], "bufferViews": [{"byteOffset": 0}]}
    head = json.dumps(doc).encode()
    head += b" " * (-len(head) % 4)
    blob = b"".join(struct.pack("<3f", *p) for p in at)
    return struct.pack("<4sII", b"glTF", 2, 28 + len(head) + len(blob)) + struct.pack("<I4s", len(head), b"JSON") + head \
        + struct.pack("<I4s", len(blob), b"BIN\0") + blob


@pytest.mark.parametrize("data", [
    b"", b"glTF" + bytes(30), flat_glb([(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)]),
    flat_glb([(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, float("nan"))]), flat_glb([(0, 0, 0)] * 4, count=10**6), flat_glb([(0, 0, 0)] * 4, count=-5)])
def test_models_that_are_not_solid_are_refused(data):
    with pytest.raises(ValueError, match="保存できません"):
        asset.recenter(data)
