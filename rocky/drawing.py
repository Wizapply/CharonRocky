"""手で編集する図面。もとの形（AI のコード。無ければ何もない所から）に、命令の並び（solid.py）を当てた物。

保存する形は 1 つの Python コードにまとめる（compose）。だから、手で直した物を AI がそのまま続けて直せる。
画面で編集している間は、隔離したプロセスを 1 つ使い続け、変わった所だけを作り直す。
"""

import hashlib
import json
import re
import threading
from collections import OrderedDict

from .code_build import CodeError, CodeSession, EditSession
from .solid import check_edits

KEEP_FILES = 800   # 覚えておく .glb の数（元に戻す操作で、また要る）
SESSIONS = 2


def compose(code, edits):
    """もとのコードと命令を、そのまま動く 1 つのコードにする。"""
    if not edits:
        return code
    n = len(re.findall(r"^def build\(", code, re.MULTILINE))  # もう一度まとめても、前の名前とぶつからない
    mark = f"_{n}" if n > 1 else ""
    rows = "".join(f"    {e!r},\n" for e in edits)
    if not code:
        return f"PARAMS = {{}}\n\n# 画面で手で作った形（上から順に当てる）\nEDITS = [\n{rows}]\n\ndef build(p):\n    return apply_edits({{\"parts\": {{}}}}, EDITS)\n"
    return (f"{code.rstrip()}\n\n# 画面で手で加えた編集（上から順に当てる）\nEDITS{mark} = [\n{rows}]\nbuild_base{mark} = build\n\n"
            f"def build(p):\n    return apply_edits(build_base{mark}(p), EDITS{mark})\n")


class Drawings:
    def __init__(self, sandbox):
        self._sandbox = sandbox         # 呼ぶと Sandbox を返す（AI 欄と同じ物を使う）
        self._lock = threading.Lock()   # 編集は 1 件ずつ。待っている間に新しい版が来ても、順に済ませる
        self._open = OrderedDict()      # コード → (寸法, 使った寸法, EditSession)
        self._coder = None              # (コード, CodeSession)。寸法を変えるときに使う。最後に開いた設計の分だけ
        self._files = OrderedDict()     # sha → .glb

    def build(self, code, params, material, edits):
        """{"params", "parts": [{"name", "material", 計測値…, "sha"}], "blocks", "groups", "failed"}。失敗した命令の手前までの形を返す。"""
        edits = check_edits(edits)
        with self._lock:
            session, used = self._session(code, params, material)
            try:
                made = session.edit(edits, material)
            except Exception:
                self._drop(code)
                raise
            marks = {}  # 同じ .glb を並べた図面で、印を何度も計算しない
            for p in [*made["parts"], *(s for b in made["blocks"].values() for s in b["shapes"])]:
                glb = p.pop("glb")
                if id(glb) not in marks:
                    marks[id(glb)] = hashlib.sha256(glb).hexdigest()
                p["sha"] = marks[id(glb)]
                self._files[p["sha"]] = glb
                self._files.move_to_end(p["sha"])
            while len(self._files) > KEEP_FILES:
                self._files.popitem(last=False)
            return {**made, "params": used}

    def clashes(self, code, params, material, edits):
        """今の図面の、部品どうしの重なり。"""
        self.build(code, params, material, edits)
        with self._lock:
            if code not in self._open:
                raise CodeError("もう一度やり直してください")
            return self._open[code][2].clashes()

    def file(self, sha):
        with self._lock:
            return self._files[sha]

    def _session(self, code, params, material):
        key = json.dumps([params, material], sort_keys=True)
        session = None
        if code in self._open:
            old, used, session = self._open[code]
            self._open.move_to_end(code)
            if not session.running():
                self._drop(code)
                session = None
            elif old == key:
                return session, used
        sandbox = self._sandbox()
        made, shapes = {"parts": [], "materials": [], "params": {}, "blocks": {}, "groups": {}}, []
        if code:
            made, shapes = self._run(sandbox, code, params, material)
        given = made["parts"], dict(zip(made["parts"], made["materials"])), shapes, made["blocks"], made["groups"]
        if session:  # 寸法だけが変わった。同じプロセスに渡し直すと、変わらない部品を測り直さずに済む
            try:
                session.load(*given)
            except Exception:
                self._drop(code)
                raise
        else:
            session = EditSession(sandbox, *given)
        self._open[code] = key, made["params"], session
        while len(self._open) > SESSIONS:
            self._drop(next(iter(self._open)))
        return session, made["params"]

    def _run(self, sandbox, code, params, material):
        if self._coder and (self._coder[0] != code or not self._coder[1].running()):
            self._coder[1].close()
            self._coder = None
        if not self._coder:
            self._coder = code, CodeSession(sandbox, code)
        return self._coder[1].run(params or {}, material)

    def _drop(self, code):
        if code in self._open:
            self._open.pop(code)[2].close()

    def close(self):
        with self._lock:
            for code in list(self._open):
                self._drop(code)
            if self._coder:
                self._coder[1].close()
                self._coder = None
