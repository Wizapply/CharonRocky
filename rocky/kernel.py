"""形状ワーカーの起動・停止と、作り置き。"""

import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from importlib import metadata
from pathlib import Path

from . import catalog
from .config import ROOT, write_json

_KEY = re.compile(r"^[0-9a-f]{24}$")


class BuildError(Exception):
    pass


def versions():
    """形に影響するライブラリの版。"""
    return {n: metadata.version(n) for n in ("build123d", "bd_warehouse", "cadquery-ocp-novtk")}


class Kernel:
    def __init__(self, cache_dir, start_timeout=180, build_timeout=60):
        self.cache = Path(cache_dir)
        self.start_timeout, self.build_timeout = start_timeout, build_timeout
        self.versions = versions()
        self._lock = threading.Lock()   # ワーカーは 1 件ずつ
        self._proc = None
        self._lines = None
        self.ready = False
        self._closed = False

    def warm_up(self):
        """読み込みに時間がかかるので、起動時に裏で済ませておく。"""
        def run():
            with self._lock:
                try:
                    self._start()
                except BuildError as e:
                    print(f"[kernel] {e}", file=sys.stderr)
        threading.Thread(target=run, daemon=True).start()

    def close(self):
        self._closed = True
        self._stop()

    def _stop(self):
        proc, self._proc, self.ready = self._proc, None, False
        if proc:
            proc.kill()
            proc.wait()

    def _start(self):
        if self._closed:
            raise BuildError("終了処理中です")
        if self._proc and self._proc.poll() is None:
            return
        self._stop()
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        proc = subprocess.Popen([sys.executable, "-m", "rocky.worker"], cwd=ROOT, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, creationflags=flags)
        lines = queue.Queue()

        def pump():
            for raw in proc.stdout:
                lines.put(raw)
            lines.put(None)
        threading.Thread(target=pump, daemon=True).start()
        self._proc, self._lines = proc, lines
        self._receive(self.start_timeout)
        self.ready = True

    def _receive(self, timeout):
        try:
            raw = self._lines.get(timeout=timeout)
        except queue.Empty:
            self._stop()
            raise BuildError(f"{timeout} 秒以内に終わらなかったため止めました") from None
        if raw is None:
            self._stop()
            raise BuildError("形状ワーカーが途中で終了しました")
        return json.loads(raw)

    def key(self, spec):
        text = json.dumps([spec, catalog.REVISION, catalog.MATERIALS[spec["material"]], self.versions], sort_keys=True)
        return hashlib.sha256(text.encode()).hexdigest()[:24]

    def folder(self, key):
        if not isinstance(key, str) or not _KEY.match(key):
            raise KeyError(key)
        path = self.cache / key
        if not (path / "build.json").is_file():
            raise KeyError(key)
        return path

    def load(self, key):
        return json.loads((self.folder(key) / "build.json").read_text("utf-8"))

    def build(self, raw_spec):
        spec = catalog.normalize(raw_spec)
        key = self.key(spec)
        with self._lock:
            try:
                return self.load(key)
            except KeyError:
                pass
            self._start()
            self.cache.mkdir(parents=True, exist_ok=True)
            tmp = Path(tempfile.mkdtemp(dir=self.cache, prefix="tmp-"))
            try:
                job = json.dumps({"spec": spec, "out": str(tmp)}) + "\n"
                try:
                    self._proc.stdin.write(job.encode())
                    self._proc.stdin.flush()
                except OSError as e:
                    self._stop()
                    raise BuildError("形状ワーカーが途中で終了しました") from e
                answer = self._receive(self.build_timeout)
                if "error" in answer:
                    raise BuildError(answer["error"])
                sha = hashlib.sha256((tmp / "part.glb").read_bytes()).hexdigest()
                result = {"key": key, "spec": spec, "sha": sha, "versions": self.versions, **answer["result"]}
                write_json(tmp / "build.json", result)
                shutil.rmtree(self.cache / key, ignore_errors=True)  # 途中で壊れた作り置き
                os.replace(tmp, self.cache / key)
                return result
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
