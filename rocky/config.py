"""起動設定。順番は config.json < config.local.json < data/settings.json（画面で変えた分） < 引数。"""

import ipaddress
import json
import math
import os
import re
import tempfile
import threading
from dataclasses import dataclass, field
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


def _is_local(host):
    """この PC か、同じ LAN の中か。"""
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return host == "localhost" or "." not in host or host.endswith((".local", ".lan", ".internal"))


def normalize_llm_url(text):
    """AI の住所を揃える。(url, 接続先, 手元か)。キーを平文で外へ流さないよう、外部は https だけ。"""
    text = str(text).strip().rstrip("/").removesuffix("/chat/completions")
    try:
        u = urlsplit(text)
        port = u.port
    except ValueError as e:
        raise ValueError("AI の接続先が正しくありません") from e
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password or u.query or u.fragment or not _HOST.match(u.hostname) \
            or not re.fullmatch(r"[A-Za-z0-9._~/-]*", u.path):
        raise ValueError("AI の接続先は https://api.openai.com/v1 の形で書いてください")
    local = _is_local(u.hostname)
    if u.scheme == "http" and not local:
        raise ValueError("外部の AI には https:// で始まる接続先を使ってください（http では API キーが読まれるおそれがあります）")
    host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
    origin = f"{u.scheme}://{host}:{port or (443 if u.scheme == 'https' else 80)}"
    return f"{u.scheme}://{host}{f':{port}' if port else ''}{u.path}", origin, local


@dataclass(frozen=True)
class LLMConfig:
    url: str
    model: str = ""
    key: str = field(default="", repr=False)  # 記録やエラーに出さない
    key_from: str = "none"                    # saved 画面で保存 / config / env 環境変数 / none 無し
    stored: bool = False                      # 保存したキーがある（別の接続先の物で、使っていないときも）
    local: bool = False
    temperature: float | None = None          # None なら送らない（受け付けないモデルがある）
    timeout: float = 600

    @property
    def ready(self):
        """キーの要らない手元のモデルもあるので、キーの有無は問わない。"""
        return bool(self.url and self.model)

    def public(self):
        """画面へ渡す分。キーは渡さない。"""
        return {"url": self.url, "model": self.model, "key": self.key_from, "stored": self.stored, "local": self.local, "ready": self.ready}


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


CONFIG = ROOT / "config.json"


def _read_config(path):
    """config.json と config.local.json（Git に入らない）。書式は同じ。"""
    try:
        value = json.loads(path.read_text("utf-8-sig")) if path.exists() else {}  # 手で直すと BOM が付くことがある
    except ValueError:
        raise ValueError(f"{path.name} が JSON として読めません") from None
    if not isinstance(value, dict) or not isinstance(value.get("llm", {}), dict):
        raise ValueError(f'{path.name} の llm は {{"url": "…", "model": "…"}} の形で書いてください')
    return {**value, "llm": value.get("llm", {})}


def _key_text(key):
    key = key.strip() if isinstance(key, str) else "\n"
    if not re.fullmatch(r"[!-~]{0,2000}", key):
        raise ValueError("API キーに使えない文字が入っています。前後を含めて写し直してください")
    return key


def _model_name(text):
    if not isinstance(text, str) or len(text.strip()) > 200 or not text.strip().isprintable():
        raise ValueError("モデル名が正しくありません")
    return text.strip()


class Settings:
    def __init__(self, data_dir=None, port=None, core_url=None, config_path=None):
        path = Path(config_path) if config_path else CONFIG
        shared, own = _read_config(path), _read_config(path.with_name("config.local.json"))
        base = {**shared, **own, "llm": {**shared["llm"], **own["llm"]}}
        self.key_in_git = bool(shared["llm"].get("apiKey"))  # config.json は Git に入るので、起動時に知らせる
        self.data = Path(data_dir or base.get("dataDir") or "data")
        if not self.data.is_absolute():
            self.data = ROOT / self.data
        self._file = self.data / "settings.json"
        self._saved = saved = json.loads(self._file.read_text("utf-8")) if self._file.exists() else {}
        self.port = int(port if port is not None else base.get("httpPort", 8100))
        self._lock = threading.Lock()
        self._core_url = normalize_core_url(
            core_url or saved.get("coreUrl") or base.get("coreUrl", "http://127.0.0.1:8080"))
        from .secret import KeyFile
        self._keys = KeyFile(self.data / "llm-key.json")
        llm = base["llm"]
        self._config_key = _key_text(llm.pop("apiKey", ""))
        if unknown := set(llm) - {"url", "model", "temperature", "timeoutSec"}:  # 値は出さない（キーかもしれない）
            raise ValueError("config.json の llm に使えない名前があります: " + ", ".join(sorted(unknown)))
        self._llm_base = {"url": "https://api.openai.com/v1", "model": "", **llm}
        self._llm_base.update(url=normalize_llm_url(self._llm_base["url"])[0], model=_model_name(self._llm_base["model"]))
        self._llm = {**self._llm_base, **saved.get("llm", {})}
        for key, low, high in (("temperature", 0, 2), ("timeoutSec", 1, 3600)):
            v = self._llm.get(key)
            if v is not None and not (type(v) in (int, float) and math.isfinite(v) and low <= v <= high):
                raise ValueError(f"llm.{key} は {low}〜{high} の数にしてください")
        normalize_llm_url(self._llm["url"])

    @property
    def core_url(self):
        with self._lock:
            return self._core_url

    def set_core_url(self, text):
        url = normalize_core_url(text)
        with self._lock:
            self._save({"coreUrl": url})
            self._core_url = url
        return url

    def _save(self, change):
        saved = {**self._saved, **change}
        write_json(self._file, saved)
        self._saved = saved

    @property
    def llm(self):
        """AI の設定。キーは、画面で保存した物、config の apiKey（config に書いた接続先へだけ）、
        ROCKY_LLM_API_KEY、OPENAI_API_KEY（OpenAI へつなぐときだけ）の順。"""
        with self._lock:
            url, origin, local = normalize_llm_url(self._llm["url"])
            saved = self._keys.load(origin)
            shared = os.environ.get("OPENAI_API_KEY", "") if origin == "https://api.openai.com:443" else ""
            written = self._config_key if origin == normalize_llm_url(self._llm_base["url"])[1] else ""
            key = saved or written or (os.environ.get("ROCKY_LLM_API_KEY") or shared).strip()
            return LLMConfig(url, self._llm["model"], key, "saved" if saved else "config" if written else "env" if key else "none",
                             self._keys.path.exists(), local,
                             self._llm.get("temperature"), self._llm.get("timeoutSec") or 600)

    def set_llm(self, url, model, key=None):
        """key は None なら今のまま、空なら消す。

        接続先とモデルは、config.json と違う分だけを残す。キーだけを保存した後も、config.json を直せば効くように。
        """
        url, origin, _ = normalize_llm_url(url)
        model = _model_name(model)
        if key is not None:
            key = _key_text(key)
        with self._lock:
            if key:
                self._keys.save(origin, key)
            elif key == "":
                self._keys.clear()
            change = {k: v for k, v in (("url", url), ("model", model)) if v != self._llm_base[k]}
            self._save({"llm": change})
            self._llm = {**self._llm_base, **change}
        return self.llm
