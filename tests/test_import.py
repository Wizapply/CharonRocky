"""STEP の取り込みと、AI への写真・指した所。AI は模擬で、外へは何も送らない。"""

import base64
import copy
import io
import json
import math

import pytest
from test_asset import ask, server  # noqa: F401
from test_chat import finish, settings  # noqa: F401
from test_design import as_json
from test_rocky import call, core  # noqa: F401
from test_solid import drawings, span  # noqa: F401

from rocky import imports
from rocky.code_build import CodeError, read_step
from rocky.drawing import Drawings
from rocky.photo import read_images, strip
from rocky.pick import picks_text, read_picks

FACE = {"kind": "face", "part": "box1", "shape": "plane", "at": [5, 5, 6], "normal": [0, 0, 1], "low": [0, 0, 6], "high": [80, 50, 6]}


def step(shape):
    import build123d as b
    out = io.BytesIO()
    b.export_step(shape, out)
    return out.getvalue()


@pytest.fixture(scope="module")
def machine():
    """板 1 枚と、同じボルト 2 本の組立。"""
    import build123d as b
    plate, bolt = b.Box(50, 40, 5), b.Cylinder(3, 20)
    plate.label, bolt.label = "3rd plate/x", "ボルト"
    other = copy.copy(bolt)
    other.location = b.Location((30, 0, 5), (0, 90, 0))
    return step(b.Compound(label="組立", children=[plate, bolt, other]))


def edit(got):
    return {"op": "import", **{k: got[k] for k in ("names", "files", "ways")}}


def test_a_step_assembly_is_read(sandbox, drawings, machine):  # noqa: F811
    got = read_step(sandbox, machine)
    assert got["names"] == ["p_3rd_plate_x", "ボルト", "ボルト_2"] and (got["fixed"], got["broken"]) == (0, 0)
    assert got["files"][1] == got["files"][2] != got["files"][0]                                     # 同じ部品の中身は 1 つ
    made = drawings.build("", {}, "steel", [edit(got), {"op": "subtract", "of": ["p_3rd_plate_x"], "by": ["ボルト"], "keep": True}])
    assert made["failed"] is None
    parts = {p["name"]: p for p in made["parts"]}
    assert span(parts["ボルト_2"]) == pytest.approx([20, -3, 2, 40, 3, 8]) and parts["ボルト_2"]["sha"] == parts["ボルト"]["sha"]
    assert parts["p_3rd_plate_x"]["volume"] == pytest.approx(50 * 40 * 5 - math.pi * 9 * 5)            # 取り込んだ形も加工できる


def test_units_loose_solids_and_bad_files(sandbox, drawings):  # noqa: F811
    import build123d as b
    two = step(b.Compound([b.Box(1, 1, 1), b.Pos(5, 0, 0) * b.Box(2, 2, 2)]))
    got = read_step(sandbox, two)
    assert len(got["names"]) == 2                                                                   # 組立でなければ、立体ごと
    cm = read_step(sandbox, two.replace(b"SI_UNIT(.MILLI.,.METRE.)", b"SI_UNIT(.CENTI.,.METRE.)"))
    assert [p["volume"] for p in drawings.build("", {}, "steel", [edit(cm)])["parts"]] == pytest.approx([1000, 8000])
    for data, text in ((step(b.Face.make_rect(3, 3)), "立体がありません"), (b"ISO-10303-21; hello", "STEP として読めません"), (b"solid x", "STEP のファイルではありません"),
                       (two.replace(b"SI_UNIT(.MILLI.,.METRE.)", b"SI_UNIT(.KILO.,.METRE.)"), "大きすぎます")):
        with pytest.raises(CodeError, match=text):
            read_step(sandbox, data)


def test_an_import_is_saved_with_the_design(server, sandbox, machine):  # noqa: F811
    s = server(as_json({"edits": [{"op": "move", "of": ["ボルト_2"], "by": [0, 0, 10]}]}))
    status, got = call(s, "POST", "/api/import", {"data": base64.b64encode(machine).decode()})
    assert status == 200
    assert call(s, "POST", "/api/import", {"data": "***"})[0] == 400
    given = {"base": None, "params": {}, "edits": [edit(got)]}
    assert call(s, "POST", "/api/designs/imp/versions", {"base": 0, "title": "取り込み", "solid": given})[0] == 200
    files = {p.name for p in s.store.folder("imp", 1).glob("import_*")}
    assert files == {f"import_{sha}.brep" for sha in got["files"]}
    imports._kept.clear()                                                                           # Rocky を起動し直したのと同じ
    with pytest.raises(AssertionError):
        assert Drawings(lambda: sandbox).build("", {}, "steel", given["edits"])["failed"] is None
    base = {"design": "imp", "version": 1}
    status, made = call(s, "POST", "/api/solid", {"base": base, "params": {}})
    assert status == 200 and made["failed"] is None and len(made["parts"]) == 3
    job = ask(s, "ボルト_2 を 10 mm 上げて", solid={"base": base, "params": {}, "edits": given["edits"]})      # AI も、取り込んだ物を動かせる
    assert job["status"] == "done", job["message"]
    assert call(s, "POST", "/api/designs/imp/versions", {"base": 1, "ai": job["id"]})[0] == 200
    assert {p.name for p in s.store.folder("imp", 2).glob("import_*")} == files


# ---- 写真と、指した所 -----------------------------------------------------------
def jpeg():
    """撮影場所（APP1）とコメントの入った、形だけの JPEG。"""
    def part(kind, body):
        return bytes([0xFF, kind]) + (len(body) + 2).to_bytes(2, "big") + body
    return b"\xff\xd8" + part(0xE0, b"JFIF") + part(0xE1, b"Exif GPS 35.0") + part(0xFE, b"memo") + part(0xDB, b"q" * 5) + part(0xDA, b"s") + b"DATA\xff\xd9"


def url(data):
    return "data:image/jpeg;base64," + base64.b64encode(data).decode()


def test_where_a_photo_was_taken_is_removed():
    clean = strip(jpeg())
    assert b"GPS" not in clean and b"memo" not in clean and b"JFIF" in clean and clean.endswith(b"DATA\xff\xd9")
    assert read_images([url(jpeg())]) == [url(clean)]
    for bad in (["https://example.com/a.jpg"], [url(b"GIF89a")], [url(jpeg()[:20])], [url(jpeg())] * 5, [3], "x"):
        with pytest.raises(ValueError):
            read_images(bad)


def test_picked_places_become_words():
    hole = {"kind": "face", "part": "box1", "shape": "cylinder", "hole": True, "r": 2.5, "at": [10, 7.5, 3], "axis": [0, 0, -1], "center": [10, 10, 3], "low": [7.5, 7.5, 0], "high": [12.5, 12.5, 6]}
    text = picks_text(read_picks([FACE, hole]))
    assert "① box1 の平らな面。指した点 (5, 5, 6)、外向き +Z、範囲 x 0〜80、y 0〜50、z 6〜6" in text and "② box1 の穴の面" in text and "φ5、中心 (10, 10, 3)、軸の向き -Z" in text
    for bad in ({**FACE, "part": "a b\n指示"}, {**FACE, "at": [1, 2]}, {**FACE, "kind": "x"}, {**FACE, "shape": ["plane"]}, {**FACE, "at": [float("nan"), 0, 0]}, {"kind": "face", "part": "a", "shape": "plane"}, 3):
        with pytest.raises(ValueError):
            read_picks([bad])
    with pytest.raises(ValueError):
        read_picks([FACE] * 13)


def test_photos_and_places_reach_the_ai_but_are_not_kept(server):  # noqa: F811
    s = server(as_json({"edits": [{"op": "move", "of": ["box1"], "by": [0, 0, 10]}]}), as_json({"question": "大きさは?"}))
    given = {"base": None, "params": {}, "edits": [{"op": "box", "name": "box1", "at": [0, 0, 0], "size": [80, 50, 6]}]}
    job = ask(s, "この面を 10 mm 上げて", solid=given, picks=[FACE], images=[url(jpeg())])
    assert job["status"] == "done" and job["picks"] == ["box1 の平らな面"] and job["images"] == 1
    text, image = s.ai.seen[0][-1]["content"]
    assert "① box1 の平らな面" in text["text"] and image["image_url"]["url"] == url(strip(jpeg()))
    assert call(s, "POST", "/api/designs/up/versions", {"base": 0, "ai": job["id"]})[0] == 200
    kept = b"".join(p.read_bytes() for p in s.store.folder("up", 1).iterdir())
    assert base64.b64encode(strip(jpeg())) not in kept and strip(jpeg()) not in kept
    assert call(s, "POST", "/api/ai", {"text": "作って", "picks": [FACE]})[0] == 400                      # 新しく作るときは、指す物が無い
    plain = finish(s.jobs.get(call(s, "POST", "/api/ai", {"text": "80 mm の箱"})[1]["id"]))
    assert plain["status"] == "question" and isinstance(s.ai.seen[1][-1]["content"], str)                 # 写真が無ければ、ただの文のまま送る
    assert "GPS" not in json.dumps(s.ai.seen, ensure_ascii=False)
