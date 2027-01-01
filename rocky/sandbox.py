"""隔離したプロセスを用意する。AI などが書いたコードは、必ずこの中で動かす。

Windows は sandbox_win.py、Linux は bubblewrap（bwrap）を使う。どちらも、中から書ける場所と
通信を一切与えない。中へ渡す物と結果は、パイプだけを通る。

ファイルを読めるのは、Python と build123d を読み込む準備の間だけ。コードを渡す前にその資格を捨てる
ので、コードからはプロジェクトの中も外も見えない。読み取りの許可を付けるのは、プロジェクトの
フォルダの中だけ（外を指す設定なら断る）。

使う前に verify() が、中から実際に破ろうとしてみる。1 つでもできてしまう PC、隔離の仕組みが無い
PC では、コードを動かさずに断る（隔離なしで動かす逃げ道は作らない）。
"""

import hashlib
import importlib.util
import json
import os
import platform
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import wire

PACKAGE = Path(__file__).resolve().parent
# 隔離の中へ見せる Rocky のファイル。ほかの物（接続先の設定など）は見せない。
VISIBLE = ("__init__.py", "catalog.py", "hull.py", "solid.py", "shapes.py", "wire.py", "code_worker.py")
_BOOT = "import sys; sys.path[:0] = sys.argv[2:4]; from rocky.code_worker import main; main(int(sys.argv[1]))"
_THREADS = {"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}
_LOG_TAIL = 16 * 1024


class SandboxError(Exception):
    """隔離できない、または隔離したプロセスが応えない。"""

    worker = None  # コードを渡した後なら、そのワーカー（attempts と log を読む）


def _copy_once(target, fill):
    """途中まで写した物を使わないよう、別名で作ってから置き換える。"""
    if target.is_dir():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=target.parent, prefix="tmp-"))
    try:
        fill(tmp)
        try:
            os.replace(tmp, target)
        except OSError:
            if not target.is_dir():  # 同時に起動した別の Rocky が先に作った
                raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return target


class _LinuxProcess:
    def __init__(self, argv, env, cwd, readable):
        bwrap = shutil.which("bwrap")
        if not bwrap:
            raise SandboxError("bubblewrap がありません。Debian・Ubuntu なら sudo apt install bubblewrap で入ります")
        cmd = [bwrap, "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL", "--clearenv",
               "--proc", "/proc", "--dev", "/dev"]
        for path in ("/usr", "/lib", "/lib64", "/bin", "/etc/ld.so.cache"):
            if os.path.islink(path):
                cmd += ["--symlink", os.readlink(path), path]
            else:
                cmd += ["--ro-bind-try", path, path]
        for path in readable:
            cmd += ["--ro-bind", str(path), str(path)]
        for k, v in env.items():
            cmd += ["--setenv", k, v]
        cmd += ["--remount-ro", "/", "--chdir", str(cwd), "--", *argv]
        self._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      bufsize=0, env={}, start_new_session=True)
        self.pid = self._proc.pid
        self.stdin, self.stdout, self.stderr = self._proc.stdin, self._proc.stdout, self._proc.stderr

    def running(self):
        return self._proc.poll() is None

    def kill(self):
        self._proc.kill()  # 中は別の PID の空間なので、親が消えると全部終わる
        self._proc.wait()
        try:
            self.stdin.close()
        except OSError:
            pass


class Worker:
    """隔離したプロセス 1 つ。1 件だけ頼み、必ず捨てる。"""

    def __init__(self, process, start_timeout):
        self._process = process
        self.attempts = []      # コードがしようとした、許していない事
        self._log = deque()
        self._log_size = 0
        self._listener = threading.Thread(target=self._listen, daemon=True)
        self._listener.start()
        try:
            self._exchange(lambda: wire.receive(process.stdout, 0), start_timeout)
        except SandboxError as e:
            raise SandboxError(f"隔離したプロセスが起動しません: {e}\n{self.log[-600:]}".rstrip()) from e
        except BaseException:
            self.close()
            raise

    def _listen(self):
        """標準エラーを読み続ける（溜まると相手が止まる）。残すのは末尾だけ。"""
        rest = b""
        try:
            while piece := self._process.stderr.read(65536):
                *lines, rest = (rest + piece).split(b"\n")
                rest = rest[-_LOG_TAIL:]
                for line in lines:
                    self._note(line)
        except (OSError, ValueError):
            pass

    def _note(self, line):
        if line.startswith(b"\x1eattempt "):
            if len(self.attempts) < 100:
                try:
                    self.attempts.append(str(json.loads(line[9:]))[:300])
                except ValueError:
                    pass
            return
        self._log.append(line[-2000:])
        self._log_size += min(len(line), 2000)
        while self._log_size > _LOG_TAIL:
            self._log_size -= len(self._log.popleft())

    @property
    def log(self):
        return b"\n".join(list(self._log)).decode("utf-8", "replace")

    def _exchange(self, talk, timeout):
        box = {}

        def work():
            try:
                box["value"] = talk()
            except (wire.WireError, OSError, ValueError) as e:
                box["error"] = e
        t = threading.Thread(target=work, daemon=True)
        t.start()
        t.join(timeout)
        if t.is_alive():
            self.close()
            t.join(5)
            raise SandboxError(f"{timeout:g} 秒以内に終わらなかったため止めました")
        if "error" in box:
            self.close()
            self._listener.join(2)
            raise SandboxError(f"途中で終わりました（メモリの上限か、形状カーネルの異常終了）: {box['error']}")
        return box["value"]

    def call(self, message, blobs=(), timeout=60, limit=256 * 1024 * 1024):
        """(返事, [bytes])。成功でも失敗でも、プロセスは残さない。"""
        def talk():
            wire.send(self._process.stdin, message, blobs)
            return wire.receive(self._process.stdout, limit)
        try:
            return self._exchange(talk, timeout)
        finally:
            self.close()
            self._listener.join(2)  # 最後の記録まで読む

    def ask(self, message, blobs=(), timeout=60, limit=256 * 1024 * 1024):
        """続けて頼む。プロセスは残す（編集用。コードは動かさない）。時間切れや異常終了なら止めて SandboxError。"""
        def talk():
            wire.send(self._process.stdin, message, blobs)
            return wire.receive(self._process.stdout, limit)
        return self._exchange(talk, timeout)

    def running(self):
        return self._process.running()

    def close(self):
        self._process.kill()


def _copy_python(tmp):
    """Windows 用。元の Python は利用者のフォルダにあり、そこへ許可を付けずに済むよう写す（約 30 MB）。"""
    base = Path(sys.base_prefix)
    for f in base.iterdir():
        if f.is_file() and f.suffix.lower() in (".exe", ".dll"):
            shutil.copy2(f, tmp / f.name)
    shutil.copytree(base / "DLLs", tmp / "DLLs")
    skip = shutil.ignore_patterns("site-packages", "test", "idlelib", "tkinter", "ensurepip", "__pycache__")
    shutil.copytree(base / "Lib", tmp / "Lib", ignore=skip)


class Sandbox:
    """隔離したプロセスを作り、1 件ずつ頼む。読み込みに数秒かかるので、使い始めたら次の分を先に起こす。"""

    SPARES = 4          # 動かす用と、測る用を 2 件分
    IDLE_SECONDS = 600  # 使われなければ、待たせている分を終わらせる

    def __init__(self, folder, memory_mb=2048, start_timeout=180):
        self.folder = Path(folder).resolve()
        self.memory = memory_mb * 1024 * 1024
        self.start_timeout = start_timeout
        self._lock = threading.Lock()
        self._verify_lock = threading.Lock()
        self._ready = None  # (python, app, site)
        self._verified = False
        self._closed = False
        self._pool = ThreadPoolExecutor(8)  # 組立では、部品ごとに並んで頼まれる
        self._spares = deque()
        self._idle = None

    # ---- 用意 ----------------------------------------------------------
    def _prepare(self):
        with self._lock:
            if not self._ready:
                site = Path(importlib.util.find_spec("build123d").origin).resolve().parent.parent
                files = {n: (PACKAGE / n).read_bytes() for n in VISIBLE}
                digest = hashlib.sha256(b"".join(n.encode() + b"\0" + d for n, d in files.items())).hexdigest()[:12]

                def fill_app(tmp):
                    (tmp / "rocky").mkdir()
                    for name, data in files.items():
                        (tmp / "rocky" / name).write_bytes(data)
                app = _copy_once(self.folder / f"app-{digest}", fill_app)
                if os.name == "nt":
                    from . import sandbox_win
                    home = _copy_once(self.folder / f"python-{platform.python_version()}", _copy_python)
                    for path in (home, app, site):
                        if not path.is_relative_to(PACKAGE.parent):
                            raise SandboxError("プロジェクトの外には許可を付けません。README の手順で、Rocky のフォルダの中に "
                                               f".venv を作ってください: {path}")
                        sandbox_win.allow_read(path)
                    python = home / "python.exe"
                else:
                    python = Path(sys._base_executable).resolve()
                self._ready = python, app, site
            return self._ready

    def _start(self):
        try:
            python, app, site = self._prepare()
            argv = [str(python), "-I", "-S", "-B", "-X", "utf8", "-c", _BOOT, str(self.memory), str(app), str(site)]
            if os.name == "nt":
                from . import sandbox_win
                # 環境変数は、ここに書いた物しか渡らない。フォルダの場所はどれも、中から書けない所を指す。
                system, home = os.environ["SystemRoot"], str(python.parent)
                env = {**_THREADS, "SystemRoot": system, "PATH": os.path.join(system, "System32"),
                       **{k: home for k in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "ALLUSERSPROFILE",
                                            "PUBLIC", "TEMP", "TMP")}}
                process = sandbox_win.Process(argv, env, home, self.memory)
            elif sys.platform == "linux":
                env = {**_THREADS, "HOME": "/", "PATH": "/usr/bin", "LANG": "C.UTF-8"}
                prefix = Path(sys.base_prefix).resolve()
                readable = [p for p in (prefix, app, site) if not p.is_relative_to("/usr")]
                process = _LinuxProcess(argv, env, "/", readable)
            else:
                raise SandboxError("この OS では隔離できないため、コードを動かしません")
        except OSError as e:
            raise SandboxError(f"隔離したプロセスを用意できません: {e}") from e
        return Worker(process, self.start_timeout)

    # ---- 確かめる --------------------------------------------------------
    def verify(self):
        """中から実際に破ろうとしてみる。{試したこと: できてしまったか}。1 つでもできたら SandboxError。"""
        self.folder.mkdir(parents=True, exist_ok=True)
        marker = "ROCKY_PROBE_" + secrets.token_hex(8)
        fd, secret = tempfile.mkstemp(dir=self.folder, prefix="secret-")
        os.close(fd)
        folders = [str(self.folder), str(PACKAGE.parent), str(Path.home()), tempfile.gettempdir()]
        if os.name == "nt":
            from . import sandbox_win
            system = os.environ["SystemRoot"]
            folders += [sandbox_win.container_folder(), system, os.path.join(system, "System32"),
                        os.environ.get("ProgramFiles", r"C:\Program Files")]
            files = [os.path.join(system, "win.ini"), os.path.join(system, "System32", "ntdll.dll")]
        else:
            folders += ["/", "/usr", "/usr/lib", "/proc"]
            files = ["/usr/bin/env", "/proc/self/environ", "/proc/self/maps"]
        with socket.create_server(("127.0.0.1", 0)) as listener:
            os.environ[marker] = "1"
            try:
                Path(secret).write_text("secret", "utf-8")
                answer, _ = self._start().call({
                    "do": "probe", "secret": secret, "marker": marker, "port": listener.getsockname()[1],
                    "memory": self.memory + (64 << 20), "folders": folders, "files": files}, timeout=60, limit=0)
            finally:
                os.environ.pop(marker, None)
                os.unlink(secret)
        tried = answer.get("tried")
        if not isinstance(tried, dict) or not tried:
            raise SandboxError(f"隔離を確かめられません: {answer.get('error', '返事がありません')}")
        if broken := [name for name, done in tried.items() if done is not False]:
            raise SandboxError("この PC では隔離が効かないため、コードを動かしません: " + "、".join(broken))
        self._verified = True
        return tried

    def ensure_verified(self):
        """まだなら verify する。call も最初に呼ぶので、先に確かめておきたいときだけ使う。"""
        with self._verify_lock:
            if not self._verified:
                self.verify()

    # ---- 頼む ------------------------------------------------------------
    def _take(self):
        with self._lock:
            if self._closed:
                raise SandboxError("終了処理中です")
            while len(self._spares) < self.SPARES:
                self._spares.append(self._pool.submit(self._start))
            return self._spares.popleft()

    def call(self, message, blobs=(), timeout=60, limit=256 * 1024 * 1024):
        """(返事, [bytes], 使ったワーカー)。ワーカーは終わっていて、attempts と log だけ読める。"""
        self.ensure_verified()
        worker = self._take().result()
        if not worker.running():  # 待っている間に落ちた
            worker.close()
            worker = self._start()
        self._rest_later()
        try:
            answer, files = worker.call(message, blobs, timeout, limit)
        except SandboxError as e:
            e.worker = worker
            raise
        return answer, files, worker

    def worker(self):
        """続けて使う、隔離したプロセス 1 つ。使い終わったら close する。"""
        self.ensure_verified()
        worker = self._take().result()
        self._rest_later()
        if worker.running():
            return worker
        worker.close()
        return self._start()

    def _rest_later(self):
        with self._lock:
            if self._idle:
                self._idle.cancel()
            self._idle = threading.Timer(self.IDLE_SECONDS, self._rest)
            self._idle.daemon = True
            self._idle.start()

    def _rest(self):
        with self._lock:
            spares, self._spares = self._spares, deque()
        for spare in spares:
            if not spare.cancel():
                try:
                    spare.result().close()
                except SandboxError:
                    pass

    def remove(self):
        """この PC に残した物（写し、読み取りの許可、名札の登録）を消す。"""
        self.close()
        if os.name == "nt":
            from . import sandbox_win
            sandbox_win.forbid_read(Path(importlib.util.find_spec("build123d").origin).resolve().parent.parent)
            sandbox_win.remove()
        shutil.rmtree(self.folder, ignore_errors=True)

    def close(self):
        with self._lock:
            self._closed = True
            if self._idle:
                self._idle.cancel()
        self._rest()
        self._pool.shutdown()
