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

from . import catalog
from .sandbox import SandboxError

MAX_CODE = 64 * 1024
MAX_PARTS = 64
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


def build_code(sandbox, code, params=None, material="steel", timeout=60, checked=True, probes=()):
    """{"params", "frames", "parts": [{"name", "glb", "step", 計測値…}], "attempts"}。

    失敗は CodeError（コードを直せばよい）か SandboxError（この PC では動かせない）。
    probes は、形に通して中身のある区間を測る線と円（code_worker.probe_shape）。どの部品にも同じ物を通す。
    checked=False は構文検査を外す。隔離だけで守れているかの試験に使う。
    """
    params = params or {}
    if not isinstance(code, str) or len(code.encode("utf-8", "replace")) > MAX_CODE:
        raise CodeError("コードが長すぎます")
    if not isinstance(params, dict) or not all(isinstance(k, str) and _number(v) for k, v in params.items()):
        raise CodeError("寸法は、名前と数の組にしてください")
    if material not in catalog.MATERIALS:
        raise CodeError("材質が正しくありません")

    made, shapes, attempts = _ask(sandbox, {"do": "run", "code": code, "params": params, "checked": bool(checked)},
                                  (), timeout, MAX_SHAPES)
    used, names, frames = made.get("params"), made.get("parts"), made.get("frames")
    _need(isinstance(used, dict) and len(used) <= 200 and all(_NAME.match(k) and _number(v) for k, v in used.items())
          and all(used.get(k) == v for k, v in params.items()), "寸法")
    _need(isinstance(names, list) and 1 <= len(names) <= MAX_PARTS and len(names) == len(shapes)
          and all(isinstance(n, str) and _NAME.match(n) for n in names) and len(set(names)) == len(names),
          "部品の名前（文字で始まる 40 字までの英数字・日本語・_・-）")
    _need(isinstance(frames, dict) and len(frames) <= 200 and all(
        _NAME.match(k) and isinstance(f, dict) and set(f) == {"at", "axis"} and _vector(f["at"]) and _vector(f["axis"])
        for k, f in frames.items()), "基準の位置")

    measured, files, _ = _ask(sandbox, {"do": "measure", "material": material, "probes": list(probes)}, shapes, timeout, MAX_FILES)
    parts = measured.get("parts")
    _need(isinstance(parts, list) and len(parts) == len(names) and len(files) == 2 * len(names), "計測値の数")
    result = []
    for i, (name, m) in enumerate(zip(names, parts)):
        _need(isinstance(m, dict) and all(_vector(m.get(k)) for k in ("size", "min", "center"))
              and all(_number(m.get(k)) and m[k] > 0 for k in ("volume", "mass", "solids", "faces", "triangles"))
              and type(m.get("valid")) is bool and isinstance(m.get("cylinders"), list)
              and len(m["cylinders"]) <= MAX_CYLINDERS and all(map(_cylinder, m["cylinders"]))
              and isinstance(m.get("probes"), list) and len(m["probes"]) == len(probes) and all(map(_runs, m["probes"])), "計測値")
        glb, step = files[2 * i:2 * i + 2]
        _check_glb(glb)
        _need(step.startswith(b"ISO-10303-21;"), "STEP の形式")
        result.append({"name": name, "glb": glb, "step": step, **{k: m[k] for k in (
            "size", "min", "center", "volume", "mass", "solids", "faces", "triangles", "valid", "cylinders", "probes")}})
    return {"params": used, "frames": frames, "parts": result, "attempts": attempts}
