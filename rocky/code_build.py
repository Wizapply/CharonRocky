"""AI などが書いた形のコードから、計測済みの部品を作る。

コードを動かすプロセスと、できた形を測るプロセスを分ける（どちらも隔離の中）。どちらの返事も
信用せず、ここで形式・大きさ・数を確かめた物だけを返す。
"""

import json
import math
import re
import struct
import threading
import time

from . import catalog, imports
from .sandbox import SandboxError

MAX_CODE = 512 * 1024
MAX_PARTS = 256
MAX_BLOCKS = 100
MAX_CYLINDERS = 200
MAX_SHAPES = 64 * 1024 * 1024    # コードが返す形（BREP）の合計
MAX_FILES = 256 * 1024 * 1024    # .glb と STEP の合計
MAX_LOG = 1024 * 1024
_NAME = re.compile(r"^[^\W\d][\w-]{0,39}$")  # 部品・基準・寸法の名前
_log_lock = threading.Lock()


class CodeError(Exception):
    """作れなかった理由。line は分かるときだけ。attempts は、コードがしようとした許していない事。"""

    def __init__(self, text, line=None, attempts=()):
        super().__init__(text)
        self.line, self.attempts = line, list(attempts)


def _number(value):
    return type(value) in (int, float) and abs(value) < 1e12  # 無限大と非数も落ちる


def _vector(value):
    return isinstance(value, list) and len(value) == 3 and all(map(_number, value))


def _cylinder(value):
    return (isinstance(value, dict) and set(value) == {"d", "hole", "length", "axis", "at", "turn"}
            and type(value["hole"]) is bool and _vector(value["axis"]) and _vector(value["at"])
            and all(_number(value[k]) and value[k] >= 0 for k in ("d", "length", "turn")))


def _runs(value):
    return isinstance(value, list) and len(value) <= 1000 and all(
        isinstance(r, list) and len(r) == 2 and all(map(_number, r)) for r in value)


def _need(ok, what):
    if not ok:
        raise CodeError(f"結果を受け取れません: {what}")


def _named(value, limit):
    return isinstance(value, list) and 1 <= len(value) <= limit and all(isinstance(n, str) and _NAME.match(n) for n in value) and len(set(value)) == len(value)


def _blocks(answer, names):
    """ブロックの定義と配置 {"blocks": {名前: {"at", "parts"}}, "groups": {名前: {"block", "parts"}}}。"""
    blocks, groups = answer.get("blocks"), answer.get("groups")
    _need(isinstance(blocks, dict) and len(blocks) <= MAX_BLOCKS and all(
        _NAME.match(n) and isinstance(v, dict) and _vector(v.get("at")) and _named(v.get("parts"), MAX_PARTS) for n, v in blocks.items()), "ブロックの定義")
    _need(isinstance(groups, dict) and all(
        _NAME.match(n) and n not in names and isinstance(v, dict) and isinstance(v.get("block"), str) and v["block"] in blocks and _named(v.get("parts"), MAX_PARTS)
        and len(v["parts"]) == len(blocks[v["block"]]["parts"]) and all(k in names for k in v["parts"]) for n, v in groups.items()), "ブロックの配置")
    inside = [k for v in groups.values() for k in v["parts"]]
    _need(len(set(inside)) == len(inside), "ブロックの配置")
    return {"blocks": {n: {"at": v["at"], "parts": v["parts"]} for n, v in blocks.items()},
            "groups": {n: {"block": v["block"], "parts": v["parts"]} for n, v in groups.items()}}


def _record(sandbox, code, attempts):
    """コードがしようとした事を残す。大きくなったら 1 世代だけ残して替える。"""
    path = sandbox.folder / "attempts.log"
    line = json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "attempts": attempts, "code": code[:4000]}, ensure_ascii=False)
    with _log_lock:
        if path.exists() and path.stat().st_size > MAX_LOG:
            path.replace(path.with_suffix(".old.log"))
        with path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(line + "\n")


def _ask(sandbox, message, blobs, timeout, limit):
    """(返事, バイト列, しようとした事)。"""
    code = message.get("code", "")
    try:
        answer, files, worker = sandbox.call(message, blobs, timeout, limit)
    except SandboxError as e:
        if e.worker is None:  # 隔離できない。コードは動いていない
            raise
        if e.worker.attempts:
            _record(sandbox, code, e.worker.attempts)
        raise CodeError(str(e), None, e.worker.attempts) from e
    if worker.attempts:
        _record(sandbox, code, worker.attempts)
    if answer.get("ok") is not True:
        line = answer.get("line")
        raise CodeError(str(answer.get("error", "作れませんでした"))[:2000], line if type(line) is int else None, worker.attempts)
    return answer, files, worker.attempts


def _check_glb(data):
    """自分で書き出した形の .glb か。外のファイルを指す物は、開いた側が読みに行くので受けない。"""
    _need(len(data) >= 20 and data[:4] == b"glTF" and struct.unpack_from("<I", data, 8)[0] == len(data), ".glb の形式")
    size, kind = struct.unpack_from("<I4s", data, 12)
    try:
        doc = json.loads(data[20:20 + size])
        ok = kind == b"JSON" and set(doc) == {"asset", "scene", "scenes", "nodes", "meshes", "materials", "buffers",
                                              "bufferViews", "accessors"} and b'"uri"' not in data[20:20 + size]
        ok = ok and len(doc["buffers"]) == 1 and set(doc["buffers"][0]) == {"byteLength"}
    except (ValueError, TypeError, KeyError, RecursionError):
        ok = False
    _need(ok, ".glb の中身")


def _sizes(m):
    """計測値の形式と範囲。"""
    return (isinstance(m, dict) and all(_vector(m.get(k)) for k in ("size", "min", "center"))
            and all(_number(m.get(k)) and m[k] > 0 for k in ("volume", "mass", "solids", "faces", "triangles"))
            and type(m.get("valid")) is bool and isinstance(m.get("cylinders"), list)
            and len(m["cylinders"]) <= MAX_CYLINDERS and all(map(_cylinder, m["cylinders"])))


def run_code(sandbox, code, params=None, material="steel", timeout=60, checked=True):
    """コードを動かすだけで、測らない。({"params", "frames", "parts": [名前], "materials": [材質], "blocks", "groups"}, [形], しようとした事)。

    形は、部品の後に、ブロックの定義の物が続く。blocks には、定義の中の材質（materials）も付く。
    """
    params = params or {}
    _given(code, params, material)
    given = imports.used(code)
    made, shapes, attempts = _ask(sandbox, {"do": "run", "code": code, "params": params, "checked": bool(checked), "imports": list(given)},
                                  list(given.values()), timeout, MAX_SHAPES)
    return _ran(made, shapes, params, material), shapes, attempts


def read_step(sandbox, data, timeout=300):
    """STEP を隔離の中で読む。{"names", "files": [sha], "ways"（solid.py の import 命令の中身）, "fixed", "broken"}。形は imports.py に入る。"""
    if not data.lstrip()[:14].startswith(b"ISO-10303-21;"):
        raise CodeError("STEP のファイルではありません（.step か .stp を選んでください）")
    answer, files, _ = _ask(sandbox, {"do": "import"}, [data], timeout, MAX_SHAPES)
    parts = answer.get("parts")
    _need(isinstance(parts, list) and _named([p.get("name") if isinstance(p, dict) else None for p in parts], MAX_PARTS) and all(
        type(p.get("file")) is int and 0 <= p["file"] < len(files) for p in parts), "部品の一覧")
    _need(all(p.get("way") is None or isinstance(p["way"], list) and len(p["way"]) == 12 and all(map(_number, p["way"])) for p in parts), "置き場所")
    _need(all(type(answer.get(k)) is int for k in ("fixed", "broken")), "直した数")
    shas = [imports.put(f) for f in files]
    return {"names": [p["name"] for p in parts], "files": [shas[p["file"]] for p in parts], "ways": [p["way"] for p in parts],
            "fixed": answer["fixed"], "broken": answer["broken"]}


def _given(code, params, material):
    if not isinstance(code, str) or len(code.encode("utf-8", "replace")) > MAX_CODE:
        raise CodeError("コードが長すぎます")
    if not isinstance(params, dict) or not all(isinstance(k, str) and _number(v) for k, v in params.items()):
        raise CodeError("寸法は、名前と数の組にしてください")
    if material not in catalog.MATERIALS:
        raise CodeError("材質が正しくありません")


def _ran(made, shapes, params, material):
    """コードの返事を確かめて、使う形に揃える。"""
    used, names, frames, materials = made.get("params"), made.get("parts"), made.get("frames"), made.get("materials")
    _need(isinstance(used, dict) and len(used) <= 200 and all(_NAME.match(k) and _number(v) for k, v in used.items())
          and all(used.get(k) == v for k, v in params.items()), "寸法")
    _need(_named(names, MAX_PARTS), "部品の名前（文字で始まる 40 字までの英数字・日本語・_・-）")
    blocks = _blocks(made, names)
    for n, v in blocks["blocks"].items():
        inner = made["blocks"][n].get("materials")
        _need(isinstance(inner, dict) and all(k in v["parts"] and isinstance(m, str) and m in catalog.MATERIALS for k, m in inner.items()), "ブロックの材質")
        v["materials"] = inner
    _need(len(shapes) == len(names) + sum(len(v["parts"]) for v in blocks["blocks"].values()), "形の数")
    _need(isinstance(frames, dict) and len(frames) <= 200 and all(
        _NAME.match(k) and isinstance(f, dict) and set(f) == {"at", "axis"} and _vector(f["at"]) and _vector(f["axis"])
        for k, f in frames.items()), "基準の位置")
    _need(isinstance(materials, dict) and all(k in names and isinstance(v, str) and v in catalog.MATERIALS for k, v in materials.items()), "部品ごとの材質")
    return {"params": used, "frames": frames, "parts": names, "materials": [materials.get(n, material) for n in names], **blocks}


def _overlaps(found, names):
    _need(isinstance(found, list) and len(found) <= 200 and all(
        isinstance(c, list) and len(c) == 5 and all(type(i) is int and 0 <= i < len(names) for i in c[:2]) and _number(c[2])
        and _vector(c[3]) and _vector(c[4]) for c in found), "重なりの一覧")
    return [(names[a], names[b], *rest) for a, b, *rest in found]


def build_code(sandbox, code, params=None, material="steel", timeout=60, checked=True, probes=(), clashes=False, poses=(), rings=()):
    """{"params", "frames", "parts": [{"name", "material", "glb", "step", 計測値…}], "blocks", "groups", "clashes", "attempts"}。

    失敗は CodeError（コードを直せばよい）か SandboxError（この PC では動かせない）。
    probes は、形に通して中身のある区間を測る線と円（code_worker.probe_shape）。どの部品にも同じ物を通す。
    checked=False は構文検査を外す。隔離だけで守れているかの試験に使う。
    clashes を付けると、部品どうしの重なりも測る。[(名前, 名前, 体積 mm3, 最小の角, 大きさ)]。
    poses は、部品を動かした姿勢 [{部品: 今の位置からの動き（motion.py の way）}]。それぞれでの重なりが
    "sweep" [(姿勢の番号, 名前, 名前, 体積, 最小の角, 大きさ)]、時間内に測れた姿勢の数が "swept" に入る。
    rings は、ばねの端の輪 [{"at", "axis", "r", "with": [部品]}]。with の中でいちばん近い部品と距離が "rings" [(名前, mm) か None] に入る。
    """
    made, shapes, attempts = run_code(sandbox, code, params, material, timeout, checked)
    names = made["parts"]
    places = [{str(names.index(n)): [float(v) for row in way for v in row] for n, way in pose.items() if n in names} for pose in poses]
    measured, files, _ = _ask(sandbox, {"do": "measure", "materials": made["materials"], "probes": list(probes), "clashes": bool(clashes), "poses": places, "seconds": timeout * 0.6,
                                         "rings": [{**r, "with": [names.index(n) for n in r["with"] if n in names]} for r in rings]},
                              shapes[:len(names)], timeout, MAX_FILES)
    parts, overlaps = measured.get("parts"), measured.get("clashes")
    _need(isinstance(parts, list) and len(parts) == len(names) and len(files) == 2 * len(names), "計測値の数")
    overlaps = _overlaps(overlaps, names)
    swept, done = measured.get("sweep"), measured.get("swept")
    _need(type(done) is int and 0 <= done <= len(places) and isinstance(swept, list) and len(swept) <= 1000 and all(isinstance(c, list) and c and type(c[0]) is int and 0 <= c[0] < len(places) for c in swept), "動かした姿勢の重なり")
    moved = [(c[0], *_overlaps([c[1:]], names)[0]) for c in swept]
    near = measured.get("rings")
    _need(isinstance(near, list) and len(near) == len(rings) and all(
        r is None or isinstance(r, list) and len(r) == 2 and type(r[0]) is int and 0 <= r[0] < len(names) and _number(r[1]) for r in near), "ばねの端の距離")
    result = []
    for i, (name, m) in enumerate(zip(names, parts)):
        _need(_sizes(m) and isinstance(m.get("probes"), list) and len(m["probes"]) == len(probes) and all(map(_runs, m["probes"])), "計測値")
        glb, step = files[2 * i:2 * i + 2]
        _check_glb(glb)
        _need(step.startswith(b"ISO-10303-21;"), "STEP の形式")
        result.append({"name": name, "material": made["materials"][i], "glb": glb, "step": step, **{k: m[k] for k in (
            "size", "min", "center", "volume", "mass", "solids", "faces", "triangles", "valid", "cylinders", "probes")}})
    return {"params": made["params"], "frames": made["frames"], "parts": result, "attempts": attempts,
            "clashes": overlaps, "sweep": moved, "swept": done, "rings": [r and (names[r[0]], r[1]) for r in near], "blocks": {n: {"at": v["at"], "parts": v["parts"]} for n, v in made["blocks"].items()}, "groups": made["groups"]}


class CodeSession:
    """同じコードを、寸法を変えながら動かす。コードは 1 つだけで、測るのは別のプロセス（EditSession）。

    組立のコードでは、読む寸法が変わっていない部品を作り直さない。
    """

    def __init__(self, sandbox, code):
        self._sandbox, self._code = sandbox, code
        self._worker, self._noted, self._first = sandbox.worker(), 0, True

    def run(self, params, material, timeout=120):
        """run_code と同じ (返事, [形])。コードの失敗（CodeError）の後も、続けて使える。"""
        _given(self._code, params, material)
        given, self._first = imports.used(self._code) if self._first else {}, False
        message = {"do": "run", "params": params, "code": self._code, "checked": True, "stay": True, "imports": list(given)}
        try:
            made, shapes = self._worker.ask(message, list(given.values()), timeout, MAX_SHAPES)
        except SandboxError as e:
            raise CodeError(str(e), None, self._worker.attempts) from e
        finally:
            if tried := self._worker.attempts[self._noted:]:
                _record(self._sandbox, self._code, tried)
                self._noted += len(tried)
        if made.get("ok") is not True:
            line = made.get("line")
            raise CodeError(str(made.get("error", "作れませんでした"))[:2000], line if type(line) is int else None, self._worker.attempts)
        return _ran(made, shapes, params, material), shapes

    def running(self):
        return self._worker.running()

    def close(self):
        self._worker.close()


class EditSession:
    """画面で編集している間、隔離したプロセスを 1 つ使い続ける。返事はコードの物と同じに確かめる。"""

    def __init__(self, sandbox, names, materials, shapes, blocks, groups):
        self._worker = sandbox.worker()
        self._files = {}  # 番号 → .glb
        self._sent = set()  # もう渡した、取り込んだ形
        self.load(names, materials, shapes, blocks, groups)

    def load(self, names, materials, shapes, blocks, groups):
        """もとの形を渡す。2 度目からは、前と同じ部品を測り直さない（寸法を変えたとき）。"""
        self._call({"do": "load", "parts": names, "materials": materials, "blocks": blocks, "groups": groups}, shapes)

    def _call(self, message, blobs=(), timeout=60):
        answer, files = self._worker.ask(message, blobs, timeout, MAX_FILES)
        if answer.get("ok") is not True:
            raise CodeError(str(answer.get("error", "作れませんでした"))[:2000])
        return answer, files

    def edit(self, edits, material):
        """{"parts": [{"name", "material", "glb", "matrix", 計測値…}], "blocks"（"shapes": [{"material", "glb", "matrix"}] つき）, "groups", "failed": {"index", "error"} か None}。

        matrix は .glb の置き場所（画面の座標の 4×4）。None なら、そのまま。
        """
        given = imports.used(json.dumps([e["files"] for e in edits if e["op"] == "import"]), self._sent)
        answer, files = self._call({"do": "edit", "edits": edits, "material": material, "imports": list(given)}, list(given.values()))
        self._sent |= given.keys()
        parts, failed, files = answer.get("parts"), answer.get("failed"), iter(files)
        _need(isinstance(parts, list) and len(parts) <= MAX_PARTS, "部品の数")
        _need(failed is None or isinstance(failed, dict) and type(failed.get("index")) is int and isinstance(failed.get("error"), str), "失敗の理由")
        result = []

        def shape(p):
            _need(isinstance(p, dict) and isinstance(p.get("material"), str) and p["material"] in catalog.MATERIALS and type(p.get("number")) is int, "形の番号")
            if p.get("file") is True:
                glb = next(files, b"")
                _check_glb(glb)
                self._files[p["number"]] = glb
            _need(p["number"] in self._files, ".glb")
            m = p.get("matrix")
            _need(m is None or isinstance(m, list) and len(m) == 16 and all(map(_number, m)), "置き場所")
            return {"material": p["material"], "glb": self._files[p["number"]], "matrix": m}
        for p in parts:
            _need(_sizes(p) and isinstance(p.get("name"), str) and _NAME.match(p["name"]), "計測値")
            result.append({"name": p["name"], **shape(p), **{k: p[k] for k in (
                "size", "min", "center", "volume", "mass", "solids", "faces", "triangles", "valid")}})
        made = _blocks(answer, {p["name"] for p in result})
        for n, v in made["blocks"].items():
            shapes = answer["blocks"][n].get("shapes")
            _need(isinstance(shapes, list) and len(shapes) == len(v["parts"]), "ブロックの形")
            v["shapes"] = list(map(shape, shapes))
        alive = answer.get("alive")
        _need(isinstance(alive, list) and all(type(n) is int for n in alive), "番号の一覧")
        self._files = {n: self._files[n] for n in alive if n in self._files}
        return {"parts": result, **made, "failed": failed and {"index": failed["index"], "error": failed["error"]}}

    def clashes(self):
        """今の形の、部品どうしの重なり。[(名前, 名前, 体積 mm3, 最小の角, 大きさ)]。"""
        answer, _ = self._call({"do": "clash"}, (), 300)
        names = answer.get("parts")
        _need(isinstance(names, list) and all(isinstance(n, str) and _NAME.match(n) for n in names), "部品の名前")
        return _overlaps(answer.get("clashes"), names)

    def running(self):
        return self._worker.running()

    def close(self):
        self._worker.close()
