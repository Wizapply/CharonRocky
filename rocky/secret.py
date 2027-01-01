"""API キーの保存。設計のフォルダを人に渡しても、キーは読まれないようにする。

Windows は、この PC の今の利用者だけが戻せる形（DPAPI）で書く。ほかの OS では、本人だけが読めるファイルに
そのまま書く。どの接続先のキーかも一緒に残し、違う接続先には渡さない。
"""

import base64
import json
import os

from .config import write_json


def _dpapi(name, data):
    import ctypes
    from ctypes import wintypes as w

    class Blob(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("data", ctypes.c_void_p)]
    call = getattr(ctypes.WinDLL("crypt32", use_last_error=True), name)
    call.argtypes = [ctypes.POINTER(Blob), *[ctypes.c_void_p] * 4, w.DWORD, ctypes.POINTER(Blob)]
    free = ctypes.WinDLL("kernel32").LocalFree
    free.argtypes = [ctypes.c_void_p]
    buf, out = ctypes.create_string_buffer(data, len(data)), Blob()
    if not call(ctypes.byref(Blob(len(data), ctypes.addressof(buf))), None, None, None, None, 1, ctypes.byref(out)):  # 1 = 画面を出さない
        raise OSError("API キーを保存・読み取りできません")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        free(out.data)


class KeyFile:
    def __init__(self, path):
        self.path = path

    def save(self, origin, key):
        data = key.encode()
        if os.name == "nt":
            data = _dpapi("CryptProtectData", data)
        write_json(self.path, {"origin": origin, "key": base64.b64encode(data).decode(), "protected": os.name == "nt"})

    def load(self, origin):
        """この接続先のために保存したキー。無い、違う接続先の物、別の PC から写した物なら空。"""
        try:
            saved = json.loads(self.path.read_text("utf-8"))
            if saved["origin"] != origin:
                return ""
            data = base64.b64decode(saved["key"])
            return (_dpapi("CryptUnprotectData", data) if saved["protected"] else data).decode()
        except (OSError, ValueError, KeyError, TypeError):
            return ""

    def clear(self):
        self.path.unlink(missing_ok=True)
