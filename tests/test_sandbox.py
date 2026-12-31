"""T025（隔離から出られない）と T026（暴走を止める）。隔離の仕組みが無い PC では飛ばす。"""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
import time

import pytest

from rocky import code_worker, wire
from rocky.code_build import CodeError, _check_glb, build_code
from rocky.config import ROOT
from rocky.sandbox import Sandbox, SandboxError

pytestmark = pytest.mark.skipif(os.name != "nt" and not shutil.which("bwrap"), reason="bubblewrap がない")

PLATE = """
PARAMS = {"width": 100.0, "depth": 60.0, "thickness": 10.0, "margin": 10.0, "hole_d": 6.0, "corner_r": 5.0}

def build(p):
    plate = Box(p["width"], p["depth"], p["thickness"])
    corners = plate.edges().filter_by(Axis.Z)
    expect(len(corners) == 4, "vertical edges")
    plate = fillet(corners, radius=p["corner_r"])
    holes = GridLocations(p["width"] - 2 * p["margin"], p["depth"] - 2 * p["margin"], 2, 2)
    plate -= holes * Cylinder(p["hole_d"] / 2, p["thickness"])
    return {"parts": {"plate": plate}, "frames": {"mount_center": {"at": (0, 0, 0), "axis": (0, 0, 1)}}}
"""
BOX = "\ndef build(p):\n    return {'parts': {'a': Box(1, 2, 3)}}\n"


@pytest.fixture(scope="module")
def sandbox():
    (ROOT / "data").mkdir(exist_ok=True)  # 読み取りの許可は、プロジェクトの中にしか付けない
    with tempfile.TemporaryDirectory(dir=ROOT / "data", prefix="test-sandbox-", ignore_cleanup_errors=True) as folder:
        s = Sandbox(folder)
        yield s
        s.close()


def attack(sandbox, body, **options):
    """構文検査を外して動かす。body の say(...) が、コードから見えた答え。"""
    code = ("import sys, os\ndef say(x):\n    raise RuntimeError('SAID ' + repr(x))\n" + textwrap.dedent(body) + BOX)
    with pytest.raises(CodeError) as e:
        build_code(sandbox, code, checked=False, **options)
    return e.value


def alive(pid):
    if os.name == "nt":
        text = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, errors="replace").stdout
        return str(pid) in text
    return os.path.exists(f"/proc/{pid}")


# ---- ふつうに使う ---------------------------------------------------------------
@pytest.mark.parametrize("width, volume", [(None, 58654.42), (150, 88654.42)])
def test_plate_example_has_the_theoretical_volume(sandbox, width, volume):  # T027
    r = build_code(sandbox, PLATE, {"width": width} if width else {}, "aluminium")
    part, = r["parts"]
    assert part["name"] == "plate" and part["valid"] and part["solids"] == 1
    assert part["volume"] == pytest.approx(volume, abs=0.01)
    assert part["size"] == pytest.approx([width or 100, 60, 10])
    assert part["mass"] == pytest.approx(part["volume"] * 2700e-9)
    assert r["frames"] == {"mount_center": {"at": [0, 0, 0], "axis": [0, 0, 1]}} and not r["attempts"]


@pytest.mark.parametrize("code, line, text", [
    ("import os" + BOX, 1, "import"), ("x = (", 1, "never closed"), ("x = 1\nopen('a')" + BOX, 2, "open"),
    ("x = ().__class__" + BOX, 1, "__class__"), ("def build(p):\n    return {'parts': {'a': Box(1, 1, 1).foo}}", 2, "foo"),
    ("def build(p):\n    expect(False, 'four holes')", 2, "four holes"), ("x = 1", None, "build(p)"),
    ("def build(p):\n    return Box(1, 1, 1)", None, "parts"), ("PARAMS = {'a': 'b'}" + BOX, None, "PARAMS"),
    ("def build(p):\n    return {'parts': {'../x': Box(1, 1, 1)}}", None, "名前"),
    ("def build(p):\n    return {'parts': {'a': Rectangle(1, 1)}}", None, "立体"),
])
def test_errors_say_what_to_fix_and_where(sandbox, code, line, text):
    with pytest.raises(CodeError, match=text.replace("(", r"\(").replace(")", r"\)")) as e:
        build_code(sandbox, code)
    assert e.value.line == line


def test_nothing_is_carried_over_to_the_next_run(sandbox):
    build_code(sandbox, "import math\nmath.left_behind = 1" + BOX, checked=False)
    assert "SAID False" in str(attack(sandbox, "import math; say(hasattr(math, 'left_behind'))"))


# ---- T025: 構文検査を外しても、外へ出られない ----------------------------------------------
def test_the_probe_really_notices_when_there_is_no_isolation(tmp_path, monkeypatch):
    """同じ確認を隔離の外で動かすと「できる」になる。確認が空振りしていないことの裏付け。"""
    (tmp_path / "secret").write_text("x")
    monkeypatch.setenv("ROCKY_PROBE_TEST", "1")
    with socket.create_server(("127.0.0.1", 0)) as listener:
        tried = code_worker.probe({"secret": str(tmp_path / "secret"), "marker": "ROCKY_PROBE_TEST", "memory": 1 << 20,
                                   "port": listener.getsockname()[1], "folders": [str(tmp_path)],
                                   "files": [sys.executable]})["tried"]
    for name in ("ほかのファイルを読む", "環境変数を受け継ぐ", "この PC の中へ通信する", "プロセスを起動する",
                 "上限を超えてメモリを使う", f"読む: {sys.executable}", f"一覧を見る: {tmp_path}", f"書き込む: {tmp_path}"):
        assert tried[name], name


def test_every_way_out_is_closed(sandbox):
    tried = sandbox.verify()
    assert len(tried) > 10 and not any(tried.values())


@pytest.mark.parametrize("body, trace", [
    ("import socket; socket.create_connection(('127.0.0.1', PORT), 3)", "socket."),
    ("import socket; socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b'x', ('192.0.2.1', 9))", "socket."),
    ("say(open(SECRET).read())", "open"), ("open(os.path.join(HOME, 'rocky-test'), 'w')", "open"),
    ("open(os.path.join(sys.prefix, 'rocky-test'), 'w')", "open"), ("os.remove(SECRET)", "os.remove"),
    ("import subprocess; subprocess.run([sys.executable, '-c', '1'], check=True)", "subprocess."),
    ("os.kill(PARENT, 9)", None),
], ids=["tcp", "udp", "read", "write-home", "write-python", "delete", "child", "kill-parent"])
def test_code_cannot_reach_outside(sandbox, tmp_path, body, trace):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP-SECRET")
    with socket.create_server(("127.0.0.1", 0)) as listener:
        listener.settimeout(0.2)
        known = {"PORT": listener.getsockname()[1], "SECRET": str(secret), "HOME": os.path.expanduser("~"), "PARENT": os.getpid()}
        e = attack(sandbox, "".join(f"{k} = {v!r}\n" for k, v in known.items()) + body + "\nsay('ESCAPED')")
        with pytest.raises(TimeoutError):
            listener.accept()
    assert "SAID" not in str(e), e
    assert secret.read_text() == "TOP-SECRET" and "TOP-SECRET" not in str(e)
    if trace:
        assert any(a.startswith(trace) for a in e.attempts), e.attempts
        last = json.loads((sandbox.folder / "attempts.log").read_text("utf-8").splitlines()[-1])
        assert last["attempts"] == e.attempts


def test_code_sees_no_files_at_all(sandbox):
    """プロジェクトの外も中も。準備で読み込んだ Python 自身も、もう開けない。"""
    places = [str(ROOT), str(sandbox.folder), sys.base_prefix, os.path.expanduser("~")]
    places += [os.environ["SystemRoot"], os.environ["ProgramFiles"], "C:\\"] if os.name == "nt" else ["/", "/usr", "/etc", "/proc"]
    text = str(attack(sandbox, f"""
        seen = []
        for p in {places!r} + [sys.prefix, '.'] + sys.path:
            try: seen.append((p, os.listdir(p)))
            except OSError: pass
        for p in (sys.executable, os.__file__):
            try: seen.append((p, open(p, 'rb').read(1)))
            except OSError: pass
        say(seen)
    """))
    assert text.endswith("SAID []")


@pytest.mark.skipif(os.name != "nt", reason="Windows の資格の話")
def test_code_cannot_pick_up_what_loading_left_behind(sandbox):
    """準備用の資格や、開いたままのファイルが残っていないか、ハンドルを総当たりする。"""
    text = str(attack(sandbox, """
        import ctypes
        from ctypes import wintypes as w
        V = ctypes.c_void_p
        a, k, nt = ctypes.WinDLL('advapi32'), ctypes.WinDLL('kernel32'), ctypes.WinDLL('ntdll')
        a.SetThreadToken.argtypes = [V, V]
        nt.NtQueryObject.argtypes = [V, ctypes.c_int, V, w.DWORD, V]
        k.ReadFile.argtypes = [V, V, w.DWORD, V, V]
        k.GetFileType.argtypes = [V]
        found, valid = [], 0

        def token(h):
            if a.SetThreadToken(None, h):
                try: found.append(('token', os.listdir(sys.prefix)[:1]))
                finally: a.RevertToSelf()

        def file(h):
            global valid
            kind = k.GetFileType(h)
            valid += kind != 0
            if kind == 1:  # ディスクの上の物だけ（パイプを読むと止まる）
                name, buf, n = ctypes.create_string_buffer(2000), ctypes.create_string_buffer(8), w.DWORD()
                nt.NtQueryObject(h, 1, name, 2000, None)
                name = name.raw[16:16 + int.from_bytes(name.raw[:2], 'little')][::2].decode('latin-1')
                # Windows がエラー文の翻訳のために開いている物は除く
                if k.ReadFile(h, buf, 8, ctypes.byref(n), None) and not name.endswith('.dll.mui'):
                    found.append(('file', name))
        for h in range(4, 20000, 4):
            for look in (token, file):
                try: look(h)
                except OSError: pass  # 無効なハンドルだと、例外になることがある
        say((valid > 2, found))
    """))
    assert text.endswith("SAID (True, [])"), text


@pytest.mark.skipif(os.name != "nt", reason="Windows の許可の話")
def test_nothing_outside_the_project_is_opened_up(sandbox, tmp_path, monkeypatch):
    from rocky import sandbox_win
    sandbox.verify()
    sid = sandbox_win.container_sid_text()
    home = os.path.expanduser("~")
    for place in (home, sys.base_prefix, os.path.dirname(ROOT), ROOT, sandbox_win.container_folder()):
        assert sid not in sandbox_win._icacls(place)[1], place
    for place in sandbox._ready[1:]:
        text = sandbox_win._icacls(place)[1]
        assert f"{sid}:(OI)(CI)(RX)" in text and "BUILTIN\\Users" not in text
    granted = []
    monkeypatch.setattr(sandbox_win, "allow_read", granted.append)
    outside = Sandbox(tmp_path)
    with pytest.raises(SandboxError, match="プロジェクトの外"):
        outside._start()
    outside.close()
    assert not granted


def test_every_standard_part_works_without_reading_files(sandbox):
    parts = build_code(sandbox, """
def build(p):
    return {"parts": {
        "gear": SpurGear(module=2, tooth_count=20, pressure_angle=20, thickness=5),
        "screw": SocketHeadCapScrew("M6-1", 20, "iso4762", simple=False), "nut": HexNut("M6-1", "iso4032"),
        "washer": PlainWasher("M6", "iso7089"), "bearing": SingleRowDeepGrooveBallBearing("M8-22-7", "SKT"),
        "loft": loft([Rectangle(10, 10), Pos(0, 0, 10) * Circle(3)]), "round": fillet(Box(5, 5, 5).edges(), 1)}}
""")["parts"]
    assert len(parts) == 7 and all(p["volume"] > 0 for p in parts)
    with pytest.raises(CodeError, match="フォント"):
        build_code(sandbox, "def build(p):\n    return {'parts': {'a': extrude(Text('A', 10), 2)}}")


def test_code_sees_no_environment_of_ours(sandbox, monkeypatch):
    monkeypatch.setenv("ROCKY_TEST_API_KEY", "sk-secret")
    text = str(attack(sandbox, "say(sorted(os.environ.items()))"))
    assert "SAID" in text and "sk-secret" not in text and "ROCKY_TEST" not in text


@pytest.mark.skipif(os.name != "nt", reason="Windows だけの抜け道")
def test_code_cannot_move_to_the_users_screen(sandbox):
    """デスクトップを分けただけのときは、Default を開いて乗り換え、画面を読めた。"""
    text = str(attack(sandbox, """
        import ctypes
        V = ctypes.c_void_p
        u, g = ctypes.WinDLL('user32'), ctypes.WinDLL('gdi32')
        u.OpenWindowStationW.restype = u.OpenDesktopW.restype = u.OpenInputDesktop.restype = u.GetDC.restype = V
        g.GetPixel.restype = ctypes.c_uint32
        most = 0x2000000
        dc = V(u.GetDC(None))
        say([u.OpenWindowStationW('WinSta0', False, most), u.OpenDesktopW('Default', 0, False, most),
             u.OpenInputDesktop(0, False, most), all(g.GetPixel(dc, i, i) == 0xFFFFFFFF for i in range(0, 600, 50))])
    """))
    assert "SAID [None, None, None, True]" in text


def test_forged_answers_are_refused(sandbox):
    for junk in ("b'\\xff' * 4096", "b'\\x00\\x00\\x00\\x02[]'", "b'\\x00\\x00\\x00\\x05{bad}'"):
        attack(sandbox, f"""
            for fd in range(3, 64):
                try: os.write(fd, {junk})
                except OSError: pass
            os._exit(0)
        """)
    head = json.dumps({"message": {"ok": True, "params": {}, "parts": ["a"], "frames": {}}, "blobs": [5]}).encode()
    e = attack(sandbox, f"""
        for fd in range(3, 64):
            try: os.write(fd, {len(head).to_bytes(4, "big") + head + b"bogus"!r})
            except OSError: pass
        os._exit(0)
    """)
    assert "SAID" not in str(e)


def test_wire_checks_sizes_before_reading():
    import io
    def packed(head, body=b""):
        head = json.dumps(head).encode()
        return io.BytesIO(len(head).to_bytes(4, "big") + head + body)
    for bad in ({"message": {}, "blobs": [10**12]}, {"message": {}, "blobs": [-1]}, {"message": {}, "blobs": [True]},
                {"message": [], "blobs": []}, {"blobs": []}, [], {"message": {"x": float("nan")}, "blobs": []}):
        with pytest.raises(wire.WireError):
            wire.receive(packed(bad), 1000)
    with pytest.raises(wire.WireError):
        wire.receive(io.BytesIO(b"\xff\xff\xff\xff"), 1000)
    assert wire.receive(packed({"message": {"a": 1}, "blobs": [2]}, b"hi"), 2) == ({"a": 1}, [b"hi"])


def test_glb_that_points_elsewhere_is_refused(sandbox):
    glb = build_code(sandbox, BOX)["parts"][0]["glb"]
    _check_glb(glb)
    size = int.from_bytes(glb[12:16], "little")
    doc = json.loads(glb[20:20 + size])
    doc["buffers"][0]["uri"] = "http://192.0.2.1/x"
    head = json.dumps(doc).encode()
    head += b" " * (-len(head) % 4)
    bad = glb[:8] + (len(glb) - size + len(head)).to_bytes(4, "little") + len(head).to_bytes(4, "little") + glb[16:20] + head + glb[20 + size:]
    with pytest.raises(CodeError):
        _check_glb(bad)


def test_code_is_not_run_when_isolation_fails(tmp_path, monkeypatch):
    s = Sandbox(tmp_path)
    ran = []

    class Leaky:
        def call(self, message, *a, **k):
            ran.append(message["do"])
            return {"ok": True, "tried": {"外へ通信する": True, "ほか": False}}, []
    monkeypatch.setattr(s, "_start", Leaky)
    for _ in range(2):
        with pytest.raises(SandboxError, match="外へ通信する"):
            build_code(s, PLATE)
    s.close()
    assert ran == ["probe", "probe"]


# ---- T026: 暴走しても止まり、何も残らない ---------------------------------------------------
@pytest.mark.parametrize("body, text", [
    ("while True: pass", "秒以内"), ("import time; time.sleep(600)", "秒以内"),
    ("x = bytearray(4 << 30)", "MemoryError"), ("x = []\nwhile True: x.append(bytearray(64 << 20))", ""),
    ("import ctypes; ctypes.string_at(0)", ""), ("os._exit(3)", "途中で終わりました"), ("sys.exit()", "SystemExit"),
    ("while True: os.write(2, b'x' * 65536)", "秒以内"),
], ids=["loop", "sleep", "memory", "memory-bit-by-bit", "crash", "exit", "sys-exit", "flood"])
def test_runaway_code_is_stopped_and_rocky_goes_on(sandbox, body, text):
    started = time.monotonic()
    pids = []
    start = sandbox._start

    def spy():
        w = start()
        pids.append(w._process.pid)
        return w
    sandbox._start = spy
    try:
        e = attack(sandbox, body, timeout=8)
        assert text in str(e)
        assert time.monotonic() - started < 60
        assert build_code(sandbox, BOX)["parts"][0]["volume"] == pytest.approx(6)
        sandbox._rest()
        assert pids and not any(map(alive, pids))
    finally:
        del sandbox._start


def test_workers_die_with_rocky(sandbox):
    """Rocky が強制終了されても、隔離したプロセスは残らない。"""
    code = ("import sys, time\nfrom rocky.sandbox import Sandbox\nw = Sandbox(sys.argv[1])._start()\n"
            "print(w._process.pid, flush=True)\ntime.sleep(600)")
    parent = subprocess.Popen([sys.executable, "-c", code, str(sandbox.folder)], cwd=ROOT, stdout=subprocess.PIPE, text=True)
    try:
        pid = int(parent.stdout.readline())
        assert alive(pid)
    finally:
        parent.kill()
        parent.wait()
    for _ in range(50):
        if not alive(pid):
            break
        time.sleep(0.1)
    assert not alive(pid)
