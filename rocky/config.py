"""起動設定。順番は config.json < data/settings.json（画面で変えた分） < 引数。"""

import json
import os
import re
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
_HOST = re.compile(r"^[A-Za-z0-9.-]+$|^[0-9A-Fa-f:]+$")


def normalize_core_url(text):
    """Core の住所を "http://host:port" に揃える。使えない物は ValueError。"""
    text = str(text).strip()
    try:
        u = urlsplit(text)
        port = u.port
    except ValueError as e:
        raise ValueError("Core の接続先が正しくありません") from e
    if u.scheme != "http" or not u.hostname or u.username or u.password or u.query or u.fragment:
        raise ValueError("Core の接続先は http://127.0.0.1:8080 の形で書いてください")
    if not _HOST.match(u.hostname):
        raise ValueError("Core の接続先のホスト名が正しくありません")
    host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
    return f"http://{host}:{port or 80}"


def write_json(path, value):
    """途中で落ちても壊れたファイルを残さないように、書いてから置き換える。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(value, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class Settings:
    def __init__(self, data_dir=None, port=None, core_url=None, config_path=None):
        path = Path(config_path) if config_path else ROOT / "config.json"
        base = json.loads(path.read_text("utf-8")) if path.exists() else {}
        self.data = Path(data_dir or base.get("dataDir") or "data")
        if not self.data.is_absolute():
            self.data = ROOT / self.data
        self._file = self.data / "settings.json"
        saved = json.loads(self._file.read_text("utf-8")) if self._file.exists() else {}
        self.port = int(port if port is not None else base.get("httpPort", 8100))
        self._lock = threading.Lock()
        self._core_url = normalize_core_url(
            core_url or saved.get("coreUrl") or base.get("coreUrl", "http://127.0.0.1:8080"))

    @property
    def core_url(self):
        with self._lock:
            return self._core_url

    def set_core_url(self, text):
        url = normalize_core_url(text)
        with self._lock:
            write_json(self._file, {"coreUrl": url})
            self._core_url = url
        return url
