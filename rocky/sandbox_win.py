"""Windows の隔離。標準ライブラリの ctypes だけで、OS の仕組みを 4 つ重ねる。

- AppContainer（LPAC）: 名札（SID）に許可を書いた物しか開けない。通信の能力を渡さないので、
  ソケットを作ることもできない（同じ PC の中の 127.0.0.1 も含む）。
- 制限付きトークン: プロセス自身は、利用者・Users・Everyone を含む資格をすべて外して作る。何も開けない。
  Python と build123d を読み込む間だけ、最初のスレッドに準備用の資格を着せ、コードを渡す前に
  脱がせる（code_worker._drop）。脱いだ資格は、中からは取り戻せない。
- 別のウィンドウステーション: AppContainer でも画面の画素は読める。デスクトップを分けるだけでは、
  中から利用者のデスクトップへ乗り換えられた（実測）ので、その入れ物ごと分ける。
- Job Object: メモリとプロセス数の上限、クリップボードの遮断。Rocky が落ちてハンドルが閉じると、
  中のプロセスも終わる。
"""

import ctypes
import msvcrt
import os
import subprocess
import threading
from ctypes import wintypes as w

CONTAINER = "CharonRocky.ShapeWorker"

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_adv = ctypes.WinDLL("advapi32", use_last_error=True)
_u32 = ctypes.WinDLL("user32", use_last_error=True)
_env = ctypes.WinDLL("userenv")
_kbase = ctypes.WinDLL("kernelbase", use_last_error=True)

_EXTENDED_STARTUPINFO, _UNICODE_ENVIRONMENT, _DETACHED = 0x00080000, 0x00000400, 0x00000008
_HANDLE_LIST, _SECURITY_CAPABILITIES, _JOB_LIST = 0x00020002, 0x00020009, 0x0002000D
_CHILD_PROCESS_POLICY, _ALL_PACKAGES_POLICY = 0x0002000E, 0x0002000F


class _STARTUPINFO(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("lpReserved", w.LPWSTR), ("lpDesktop", w.LPWSTR), ("lpTitle", w.LPWSTR),
                ("dwX", w.DWORD), ("dwY", w.DWORD), ("dwXSize", w.DWORD), ("dwYSize", w.DWORD),
                ("dwXCountChars", w.DWORD), ("dwYCountChars", w.DWORD), ("dwFillAttribute", w.DWORD),
                ("dwFlags", w.DWORD), ("wShowWindow", w.WORD), ("cbReserved2", w.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", w.HANDLE), ("hStdOutput", w.HANDLE),
                ("hStdError", w.HANDLE)]


class _STARTUPINFOEX(ctypes.Structure):
    _fields_ = [("StartupInfo", _STARTUPINFO), ("lpAttributeList", ctypes.c_void_p)]


class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", w.HANDLE), ("hThread", w.HANDLE), ("dwProcessId", w.DWORD), ("dwThreadId", w.DWORD)]


class _SECURITY_CAPABILITIES_T(ctypes.Structure):
    _fields_ = [("AppContainerSid", ctypes.c_void_p), ("Capabilities", ctypes.c_void_p),
                ("CapabilityCount", w.DWORD), ("Reserved", w.DWORD)]


class _SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", w.DWORD)]


class _SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", w.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", w.BOOL)]


class _BASIC_LIMIT(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", w.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", w.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", w.DWORD), ("SchedulingClass", w.DWORD)]


class _EXTENDED_LIMIT(ctypes.Structure):
    _fields_ = [("Basic", _BASIC_LIMIT), ("IoInfo", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t)]


def _proto(dll, name, result, *args):
    f = getattr(dll, name)
    f.restype, f.argtypes = result, args
    return f


_P = ctypes.c_void_p
_derive_sid = _proto(_env, "DeriveAppContainerSidFromAppContainerName", ctypes.c_long, w.LPCWSTR, ctypes.POINTER(_P))
_sid_text = _proto(_adv, "ConvertSidToStringSidW", w.BOOL, _P, ctypes.POINTER(_P))
_free_sid = _proto(_adv, "FreeSid", _P, _P)
_local_free = _proto(_k32, "LocalFree", _P, _P)
_create_job = _proto(_k32, "CreateJobObjectW", w.HANDLE, _P, w.LPCWSTR)
_set_job = _proto(_k32, "SetInformationJobObject", w.BOOL, w.HANDLE, ctypes.c_int, _P, w.DWORD)
_kill_job = _proto(_k32, "TerminateJobObject", w.BOOL, w.HANDLE, w.UINT)
_close = _proto(_k32, "CloseHandle", w.BOOL, w.HANDLE)
_wait = _proto(_k32, "WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
_init_attrs = _proto(_k32, "InitializeProcThreadAttributeList", w.BOOL, _P, w.DWORD, w.DWORD, ctypes.POINTER(ctypes.c_size_t))
_set_attr = _proto(_k32, "UpdateProcThreadAttribute", w.BOOL, _P, w.DWORD, ctypes.c_size_t, _P, ctypes.c_size_t, _P, _P)
_del_attrs = _proto(_k32, "DeleteProcThreadAttributeList", None, _P)
_create_process = _proto(_adv, "CreateProcessAsUserW", w.BOOL, w.HANDLE, w.LPCWSTR, w.LPWSTR, _P, _P, w.BOOL, w.DWORD,
                         _P, w.LPCWSTR, _P, ctypes.POINTER(_PROCESS_INFORMATION))
_create_profile = _proto(_env, "CreateAppContainerProfile", ctypes.c_long, w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, _P, w.DWORD,
                         ctypes.POINTER(_P))
_delete_profile = _proto(_env, "DeleteAppContainerProfile", ctypes.c_long, w.LPCWSTR)
_capability = _proto(_kbase, "DeriveCapabilitySidsFromName", w.BOOL, w.LPCWSTR, ctypes.POINTER(ctypes.POINTER(_P)),
                     ctypes.POINTER(w.DWORD), ctypes.POINTER(ctypes.POINTER(_P)), ctypes.POINTER(w.DWORD))
_current_process = _proto(_k32, "GetCurrentProcess", w.HANDLE)
_open_token = _proto(_adv, "OpenProcessToken", w.BOOL, w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE))
_token_info = _proto(_adv, "GetTokenInformation", w.BOOL, w.HANDLE, ctypes.c_int, _P, w.DWORD, ctypes.POINTER(w.DWORD))
_restrict_token = _proto(_adv, "CreateRestrictedToken", w.BOOL, w.HANDLE, w.DWORD, w.DWORD, _P, w.DWORD, _P, w.DWORD, _P,
                         ctypes.POINTER(w.HANDLE))
_copy_token = _proto(_adv, "DuplicateTokenEx", w.BOOL, w.HANDLE, w.DWORD, _P, ctypes.c_int, ctypes.c_int, ctypes.POINTER(w.HANDLE))
_wear_token = _proto(_adv, "SetThreadToken", w.BOOL, ctypes.POINTER(w.HANDLE), w.HANDLE)
_terminate = _proto(_k32, "TerminateProcess", w.BOOL, w.HANDLE, w.UINT)
_process_info = _proto(ctypes.WinDLL("ntdll"), "NtQueryInformationProcess", ctypes.c_long, w.HANDLE, ctypes.c_int, _P, w.DWORD, _P)
_read_memory = _proto(_k32, "ReadProcessMemory", w.BOOL, w.HANDLE, _P, _P, ctypes.c_size_t, _P)
_write_memory = _proto(_k32, "WriteProcessMemory", w.BOOL, w.HANDLE, _P, _P, ctypes.c_size_t, _P)
_resume = _proto(_k32, "ResumeThread", w.DWORD, w.HANDLE)
_parse_sddl = _proto(_adv, "ConvertStringSecurityDescriptorToSecurityDescriptorW", w.BOOL, w.LPCWSTR, w.DWORD,
                     ctypes.POINTER(_P), _P)
_create_station = _proto(_u32, "CreateWindowStationW", w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD, _P)
_our_station = _proto(_u32, "GetProcessWindowStation", w.HANDLE)
_use_station = _proto(_u32, "SetProcessWindowStation", w.BOOL, w.HANDLE)
_object_info = _proto(_u32, "GetUserObjectInformationW", w.BOOL, w.HANDLE, ctypes.c_int, _P, w.DWORD, _P)
_create_desktop = _proto(_u32, "CreateDesktopW", w.HANDLE, w.LPCWSTR, _P, _P, w.DWORD, w.DWORD, _P)

_USERS, _EVERYONE = "S-1-5-32-545", "S-1-1-0"
_DESKTOP = f"CharonRockyShape-{os.getpid()}"
_GENERIC_ALL = 0x10000000


def _check(ok):
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    return ok


def _container_sid():
    sid = _P()
    hr = _derive_sid(CONTAINER, ctypes.byref(sid))
    if hr != 0:
        raise OSError(f"AppContainer を使えません (0x{hr & 0xFFFFFFFF:08x})")
    return sid


def _text(sid):
    text = _P()
    _check(_sid_text(sid, ctypes.byref(text)))
    try:
        return ctypes.wstring_at(text)
    finally:
        _local_free(text)


def container_sid_text():
    sid = _container_sid()
    try:
        return _text(sid)
    finally:
        _free_sid(sid)


class _Identity:
    """隔離したプロセスに名乗らせる物一式。Rocky が動いている間、使い回す。"""

    def __init__(self):
        self._lock, self._pass = threading.Lock(), None
        # 名札は PC に登録しておかないと使えない（利用者ごと。管理者の権限は要らない）。
        sid = _P()
        hr = _create_profile(CONTAINER, "Charon Rocky", "Charon Rocky shape worker", None, 0, ctypes.byref(sid)) & 0xFFFFFFFF
        if hr == 0:
            _free_sid(sid)
        elif hr != 0x800700B7:  # もう登録してある
            raise OSError(f"AppContainer を登録できません (0x{hr:08x})")
        self.sid = _container_sid()
        if hr == 0:  # Windows が名札用に作ったフォルダの許可も外す。使わない
            _icacls(container_folder(), "/remove:g", f"*{_text(self.sid)}", "/T", "/Q")

        groups, group_count, caps, cap_count = ctypes.POINTER(_P)(), w.DWORD(), ctypes.POINTER(_P)(), w.DWORD()
        _check(_capability("registryRead", ctypes.byref(groups), ctypes.byref(group_count),
                           ctypes.byref(caps), ctypes.byref(cap_count)))
        self.capabilities = (_SID_AND_ATTRIBUTES * 1)(_SID_AND_ATTRIBUTES(caps[0], 4))  # SE_GROUP_ENABLED

        token = w.HANDLE()
        _check(_open_token(_current_process(), 0xF01FF, ctypes.byref(token)))
        try:
            user_buf, group_buf = self._info(token, 1), self._info(token, 2)
            user = ctypes.cast(user_buf, ctypes.POINTER(_SID_AND_ATTRIBUTES))[0].Sid
            count = ctypes.cast(group_buf, ctypes.POINTER(w.DWORD))[0]
            items = ctypes.cast(ctypes.byref(group_buf, ctypes.sizeof(_P)), ctypes.POINTER(_SID_AND_ATTRIBUTES))
            allowed, everything, extra = [_text(user), _text(self.sid)], [user], []
            for i in range(count):
                name = _text(items[i].Sid)
                if name.startswith("S-1-16-"):  # 整合性レベル。資格ではない
                    continue
                everything.append(items[i].Sid)
                if items[i].Attributes & 0xC0000000 == 0xC0000000:
                    allowed.append(name)  # このサインイン
                elif name not in (_USERS, _EVERYONE):
                    extra.append(items[i].Sid)
            self.token = self._without(token, everything)
            self._loading = self._without(token, extra)
        finally:
            _close(token)

        descriptor = _P()
        sddl = "D:P" + "".join(f"(A;;GA;;;{s})" for s in allowed) + "S:(ML;;NW;;;LW)"
        _check(_parse_sddl(sddl, 1, ctypes.byref(descriptor), None))
        try:
            sa = _SECURITY_ATTRIBUTES(ctypes.sizeof(_SECURITY_ATTRIBUTES), descriptor, False)
            # 名前は OS が決める（付けるには管理者の権限が要る）。デスクトップは今いる所に作られるので、少しの間だけ移る。
            self.station = _check(_create_station(None, 0, _GENERIC_ALL, ctypes.byref(sa)))
            name = ctypes.create_unicode_buffer(256)
            _check(_object_info(self.station, 2, name, ctypes.sizeof(name), None))
            home = _check(_our_station())
            _check(_use_station(self.station))
            try:
                self._desktop = _check(_create_desktop(_DESKTOP, None, None, 0, _GENERIC_ALL, ctypes.byref(sa)))
            finally:
                _check(_use_station(home))
            self.desktop = f"{name.value}\\{_DESKTOP}"
        finally:
            _local_free(descriptor)

    @staticmethod
    def _without(token, sids):
        array = (_SID_AND_ATTRIBUTES * len(sids))(*(_SID_AND_ATTRIBUTES(s, 0) for s in sids))
        made = w.HANDLE()
        _check(_restrict_token(token, 1, len(sids), array, 0, None, 0, None, ctypes.byref(made)))  # 1 = 特権も外す
        return made

    def pass_for_loading(self, launch):
        """準備の間だけ着せる資格。同じ名札の中で使える物にするため、一度プロセスを作って（動かさずに）写し取る。"""
        with self._lock:
            if self._pass is None:
                pi = launch(self._loading)
                token = w.HANDLE()
                try:
                    _check(_open_token(pi.hProcess, 0xA, ctypes.byref(token)))  # 写す、調べる
                    made = w.HANDLE()
                    _check(_copy_token(token, 0xC, None, 2, 2, ctypes.byref(made)))  # 着せるための写し
                    self._pass = made
                finally:
                    _terminate(pi.hProcess, 1)
                    _wait(pi.hProcess, 10000)
                    for h in (token, pi.hThread, pi.hProcess):
                        if h:
                            _close(h)
            return self._pass

    @staticmethod
    def _info(token, kind):
        size = w.DWORD()
        _token_info(token, kind, None, 0, ctypes.byref(size))
        buf = ctypes.create_string_buffer(size.value)
        _check(_token_info(token, kind, buf, size, ctypes.byref(size)))
        return buf


_identity, _identity_lock = None, threading.Lock()


def _who():
    global _identity
    with _identity_lock:
        if _identity is None:
            _identity = _Identity()
        return _identity


def remove():
    """PC に残した登録を消す（Rocky をもう使わないとき）。"""
    _delete_profile(CONTAINER)


def container_folder():
    """登録すると Windows が作る、名札に書き込みを許したフォルダ。制限付きトークンのため、中からは使えない。"""
    return os.path.join(os.environ["LOCALAPPDATA"], "Packages", CONTAINER.lower(), "AC")


def _icacls(*args):
    r = subprocess.run([os.path.join(os.environ["SystemRoot"], "System32", "icacls.exe"), *map(str, args)],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                       creationflags=subprocess.CREATE_NO_WINDOW, timeout=300)
    return r.returncode, r.stdout + r.stderr


def allow_read(folder):
    """隔離したプロセスに、この場所の読み取りだけを許す（下のファイルにも引き継がれる）。

    付けるのは名札への許可だけ。PC のほかの利用者には何も許さない。呼ぶ側が、プロジェクトの中に限る。
    """
    sid = container_sid_text()
    if sid in _icacls(folder)[1]:
        return
    code, text = _icacls(folder, "/grant", f"*{sid}:(OI)(CI)(RX)", "/Q")
    if code != 0:
        raise OSError(f"読み取りの許可を付けられません: {folder}: {text.strip()[-300:]}")


def forbid_read(folder):
    """allow_read で付けた許可を外す。"""
    _icacls(folder, "/remove:g", f"*{container_sid_text()}", "/Q")


class _Job:
    def __init__(self, memory_bytes):
        self.handle = _check(_create_job(None, None))
        limit = _EXTENDED_LIMIT()
        # 終了時に全部止める 0x2000、落ちたとき窓を出さない 0x400、メモリ 0x100+0x200、プロセス数 0x8
        limit.Basic.LimitFlags = 0x2000 | 0x400 | 0x200 | 0x100 | 0x8
        limit.Basic.ActiveProcessLimit = 1
        limit.ProcessMemoryLimit = limit.JobMemoryLimit = memory_bytes
        _check(_set_job(self.handle, 9, ctypes.byref(limit), ctypes.sizeof(limit)))
        ui = w.DWORD(0xFF)  # クリップボード、ほかの窓、画面設定、サインアウトなどを触らせない
        _check(_set_job(self.handle, 4, ctypes.byref(ui), ctypes.sizeof(ui)))


def _load_on_one_thread(process):
    """DLL の読み込みを 1 本のスレッドで行わせる。

    Windows は読み込みを別のスレッドにも分けるが、そちらは準備用の資格を着ておらず、何も開けない。
    公開の設定は管理者の権限が要るので、起動前の引数（RTL_USER_PROCESS_PARAMETERS.LoaderThreads）へ
    直接書く。将来この位置が変われば、起動に失敗して断る側に倒れる。
    """
    basic, params, one = (_P * 6)(), _P(), w.DWORD(1)
    if _process_info(process, 0, basic, ctypes.sizeof(basic), None) != 0:
        raise OSError("隔離したプロセスの設定を読めません")
    _check(_read_memory(process, basic[1] + 0x20, ctypes.byref(params), 8, None))
    _check(_write_memory(process, params.value + 0x40C, ctypes.byref(one), 4, None))


class Process:
    """隔離したプロセス 1 つ。stdin / stdout / stderr は親が持つパイプ。"""

    def __init__(self, argv, env, cwd, memory_bytes):
        who = _who()
        self._job = _Job(memory_bytes)
        self._handle = None
        self._lock = threading.Lock()
        ours, theirs = [], []
        attrs = None
        try:
            for child_reads in (True, False, False):
                r, wr = os.pipe()
                theirs.append(r if child_reads else wr)
                ours.append(wr if child_reads else r)
            handles = (w.HANDLE * 3)(*(msvcrt.get_osfhandle(fd) for fd in theirs))
            for h in handles:
                os.set_handle_inheritable(h, True)

            size = ctypes.c_size_t()
            _init_attrs(None, 5, 0, ctypes.byref(size))
            attrs = ctypes.create_string_buffer(size.value)
            _check(_init_attrs(attrs, 5, 0, ctypes.byref(size)))
            caps = _SECURITY_CAPABILITIES_T(who.sid, ctypes.cast(who.capabilities, _P), len(who.capabilities), 0)
            jobs = (w.HANDLE * 1)(self._job.handle)
            no_children, no_shared_grants = w.DWORD(1), w.DWORD(1)
            for key, value in ((_SECURITY_CAPABILITIES, caps), (_HANDLE_LIST, handles), (_JOB_LIST, jobs),
                               (_CHILD_PROCESS_POLICY, no_children), (_ALL_PACKAGES_POLICY, no_shared_grants)):
                _check(_set_attr(attrs, 0, key, ctypes.byref(value), ctypes.sizeof(value), None, None))

            si = _STARTUPINFOEX()
            si.StartupInfo.cb = ctypes.sizeof(si)
            si.StartupInfo.lpDesktop = who.desktop
            si.StartupInfo.dwFlags = 0x100  # STARTF_USESTDHANDLES
            si.StartupInfo.hStdInput, si.StartupInfo.hStdOutput, si.StartupInfo.hStdError = handles
            si.lpAttributeList = ctypes.cast(attrs, _P)
            block = ctypes.create_unicode_buffer("".join(f"{k}={v}\0" for k, v in sorted(env.items())) + "\0")
            line = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))

            def launch(token):
                pi = _PROCESS_INFORMATION()
                _check(_create_process(token, argv[0], line, None, None, True,
                                       _EXTENDED_STARTUPINFO | _UNICODE_ENVIRONMENT | _DETACHED | 4,  # 4 = 止めたまま作る
                                       block, str(cwd), ctypes.byref(si), ctypes.byref(pi)))
                return pi
            loading = who.pass_for_loading(launch)
            pi = launch(who.token)
            self._handle, self.pid = pi.hProcess, pi.dwProcessId
            try:
                _load_on_one_thread(pi.hProcess)
                _check(_wear_token(ctypes.byref(w.HANDLE(pi.hThread)), loading))
                if _resume(pi.hThread) == 0xFFFFFFFF:
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                _close(pi.hThread)
        except BaseException:
            for fd in ours:
                os.close(fd)
            _close(self._job.handle)
            raise
        finally:
            for fd in theirs:
                os.close(fd)
            if attrs is not None:
                _del_attrs(attrs)
        self.stdin, self.stdout, self.stderr = (os.fdopen(ours[0], "wb", 0), os.fdopen(ours[1], "rb", 0),
                                                os.fdopen(ours[2], "rb", 0))

    def running(self):
        with self._lock:
            return self._handle is not None and _wait(self._handle, 0) == 258  # WAIT_TIMEOUT

    def kill(self):
        with self._lock:
            if self._handle is None:
                return
            _kill_job(self._job.handle, 1)
            _wait(self._handle, 10000)
            _close(self._handle)
            _close(self._job.handle)
            self._handle = None
        try:
            self.stdin.close()
        except OSError:
            pass
