"""画面と API を配る HTTP サーバー。同じ PC の中からだけつながる。"""

import json
import math
import re
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

from . import API_VERSION, __version__, catalog
from .config import ROOT
from .core_link import CoreError, CoreLink
from .kernel import BuildError
from .request import suggest
from .store import Conflict

WEB = ROOT / "web"
MAX_BODY = 64 * 1024
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".png": "image/png", ".ico": "image/x-icon", ".glb": "model/gltf-binary", ".step": "model/step"}


class HttpError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class RockyServer(ThreadingHTTPServer):
    daemon_threads = True
    # Windows の SO_REUSEADDR は、使用中のポートに重ねて待ち受けできてしまう。
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, settings, kernel, store):
        super().__init__(("127.0.0.1", settings.port), Handler)
        self.settings, self.kernel, self.store = settings, kernel, store
        port = self.server_address[1]
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}


class Handler(BaseHTTPRequestHandler):
    server_version = "CharonRocky"
    protocol_version = "HTTP/1.1"
    timeout = 30

    def log_message(self, fmt, *args):
        pass

    # ---- 入口 ----------------------------------------------------------
    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def _handle(self, method):
        try:
            self._guard(method)
            body = self._read_json() if method == "POST" else None
            path = unquote(urlsplit(self.path).path)
            if path.startswith("/api/"):
                self._api(method, path[5:], body)
            elif method == "GET":
                self._static(path)
            else:
                raise HttpError(404, "ありません")
        except HttpError as e:
            self._error(e.status, str(e))
        except Conflict as e:
            self._error(409, str(e))
        except ValueError as e:
            self._error(400, str(e))
        except KeyError:
            self._error(404, "見つかりません")
        except BuildError as e:
            self._error(422, str(e))
        except CoreError as e:
            self._error(502, str(e))
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Exception:
            traceback.print_exc()
            self._error(500, "Rocky の内部で失敗しました。起動した画面の記録を確かめてください")

    def _guard(self, method):
        """よそのサイトを開いたブラウザから操作されないようにする。"""
        if self.headers.get("Host", "").lower() not in self.server.hosts:
            raise HttpError(403, "この住所では使えません")
        if method == "POST":
            origin = self.headers.get("Origin")
            if origin is not None and urlsplit(origin).netloc.lower() not in self.server.hosts:
                raise HttpError(403, "ほかのサイトからは操作できません")
            if self.headers.get_content_type() != "application/json":
                raise HttpError(415, "JSON で送ってください")

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            raise HttpError(411, "長さがありません") from None
        if not 0 <= length <= MAX_BODY:
            raise HttpError(413, "大きすぎます")
        try:
            value = json.loads(self.rfile.read(length))
        except ValueError:
            raise HttpError(400, "JSON が読めません") from None
        if not isinstance(value, dict):
            raise HttpError(400, "JSON の形式が正しくありません")
        return value

    # ---- 返事 ----------------------------------------------------------
    def _send(self, status, body, kind, extra=()):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, value, status=200):
        self._send(status, json.dumps(value, ensure_ascii=False).encode(), "application/json")

    def _error(self, status, message):
        # 本文を読み切らずに断ることがあるので、つなぎ直してもらう。
        self.close_connection = True
        try:
            self._send(status, json.dumps({"error": message}, ensure_ascii=False).encode(), "application/json",
                       [("Connection", "close")])
        except OSError:
            pass

    def _file(self, path, download=None):
        extra = [("Content-Disposition", f'attachment; filename="{download}"')] if download else []
        self._send(200, path.read_bytes(), TYPES[path.suffix], extra)

    def _static(self, path):
        target = (WEB / ("index.html" if path == "/" else path.lstrip("/"))).resolve()
        if not target.is_relative_to(WEB) or target.suffix not in TYPES or not target.is_file():
            raise HttpError(404, "ありません")
        self._file(target)

    # ---- API -----------------------------------------------------------
    def _api(self, method, path, body):
        s = self.server
        core = CoreLink(s.settings.core_url)
        if method == "GET":
            if path == "link":
                return self._json({"app": "CharonRocky", "api": API_VERSION, "version": __version__})
            if path == "catalog":
                return self._json({**catalog.public(), "version": __version__, "versions": s.kernel.versions})
            if path == "status":
                return self._json({"kernelReady": s.kernel.ready, "core": core.status()})
            if path == "designs":
                return self._json({"designs": s.store.list()})
            if m := re.fullmatch(r"designs/([^/]+)", path):
                return self._json(s.store.get(m[1]))
            if m := re.fullmatch(r"designs/([^/]+)/v(\d{1,6})", path):
                return self._json(s.store.version(m[1], m[2]))
            if m := re.fullmatch(r"designs/([^/]+)/v(\d{1,6})/part\.(glb|step)", path):
                return self._file(s.store.folder(m[1], m[2]) / f"part.{m[3]}", f"{m[1]}_v{int(m[2])}.{m[3]}")
            if m := re.fullmatch(r"builds/([0-9a-f]+)/part\.glb", path):
                return self._file(s.kernel.folder(m[1]) / "part.glb")
        elif path == "build":
            return self._json(s.kernel.build(body))
        elif path == "suggest":
            return self._json(suggest(body.get("text")))
        elif path == "settings":
            return self._json({"coreUrl": s.settings.set_core_url(body.get("coreUrl", ""))})
        elif m := re.fullmatch(r"designs/([^/]+)/versions", path):
            base = body.get("base")
            if not isinstance(base, int) or isinstance(base, bool):
                raise ValueError("もとにした版がありません")
            build = s.kernel.load(body.get("key"))
            return self._json(s.store.save(m[1], base, build, s.kernel.folder(build["key"]), body.get("note", "")))
        elif m := re.fullmatch(r"designs/([^/]+)/v(\d{1,6})/(place|export)", path):
            name, version = m[1], int(m[2])
            build = s.store.version(name, version)
            glb = (s.store.folder(name, version) / "part.glb").read_bytes()
            if m[3] == "export":
                return self._json(core.export_scene(name, version, build, glb))
            pos = body.get("position", [0, 0, 0])
            if not (isinstance(pos, list) and len(pos) == 3 and all(
                    isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and abs(v) <= 1000 for v in pos)):
                raise ValueError("位置は X・Y・Z を ±1000 m の数で入れてください")
            replace = body.get("replace", [])
            if not (isinstance(replace, list) and len(replace) <= 64 and all(
                    isinstance(n, str) and 0 < len(n) <= 200 for n in replace)):
                raise ValueError("入れ替える箱の名前が正しくありません")
            return self._json(core.place(name, version, build, glb, pos, body.get("fixed") is True, replace))
        raise HttpError(404, "ありません")
