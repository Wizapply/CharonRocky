"""設計と版の保存。版は一度書いたら変えない。

data/designs/<名前>/design.json        … 名前と版の一覧
data/designs/<名前>/v1/                … build.json・part.glb・part.step（AI の部品は asset.py の一覧）
"""

import json
import os
import re
import shutil
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

from .config import write_json

_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
FILES = ("part.glb", "part.step")


class Conflict(Exception):
    pass


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self._lock = threading.Lock()

    def _dir(self, name):
        if not isinstance(name, str) or not _NAME.match(name):
            raise ValueError("設計の名前は、英小文字・数字・_・- で 32 文字までにしてください")
        return self.root / name

    def get(self, name):
        path = self._dir(name) / "design.json"
        if not path.is_file():
            raise KeyError(name)
        return json.loads(path.read_text("utf-8"))

    def list(self):
        found = []
        for path in sorted(self.root.glob("*/design.json")):
            if _NAME.match(path.parent.name):
                d = json.loads(path.read_text("utf-8"))
                last = d["versions"][-1]
                found.append({"name": d["name"], "part": last["part"], "title": last.get("title", ""), "latest": len(d["versions"])})
        return found

    def folder(self, name, version):
        path = self._dir(name) / f"v{int(version)}"
        if int(version) < 1 or int(version) > len(self.get(name)["versions"]):
            raise KeyError(version)
        return path

    def version(self, name, version):
        return json.loads((self.folder(name, version) / "build.json").read_text("utf-8"))

    def restore(self, name, base, version):
        """前の版を、新しい版として積み直す。"""
        folder, build = self.folder(name, version), self.version(name, version)
        files = {p.name: p.read_bytes() for p in folder.iterdir() if p.name != "build.json"}
        return self.save(name, base, build, files, f"v{version} に戻した")

    def save(self, name, base, build, source, note=""):
        """base = 画面が見ていた最新の版（新規は 0）。違えば上書きせず Conflict。

        source は、同梱の部品なら FILES のあるフォルダ、AI の部品なら {ファイル名: バイト列}。
        """
        target = self._dir(name)
        if not build["ok"]:
            raise ValueError("検査に通っていない形は保存できません")
        with self._lock:
            try:
                design = self.get(name)
            except KeyError:
                design = {"name": name, "versions": []}
            latest = len(design["versions"])
            if base != latest:
                raise Conflict("同じ名前の設計が既にあります" if base == 0 else
                               f"別の画面で v{latest} が保存されています。開き直してください")
            target.mkdir(parents=True, exist_ok=True)
            tmp = Path(tempfile.mkdtemp(dir=target, prefix="tmp-"))
            try:
                if isinstance(source, dict):
                    for f, data in source.items():
                        (tmp / f).write_bytes(data)
                else:
                    for f in FILES:
                        shutil.copyfile(Path(source) / f, tmp / f)
                write_json(tmp / "build.json", build)
                final = target / f"v{latest + 1}"
                # design.json に載っていない版の残り（前回の保存が途中で落ちた）は使わない。
                shutil.rmtree(final, ignore_errors=True)
                os.replace(tmp, final)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            design["versions"].append({
                "version": latest + 1, "part": build["spec"]["part"], "key": build["key"], "note": str(note)[:200],
                "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                **({"title": build["title"]} if build.get("title") else {})})
            write_json(target / "design.json", design)
            return design
