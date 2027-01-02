"""画面と API を配る HTTP サーバー。同じ PC の中からだけつながる。"""

import base64
import json
import math
import re
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

from . import API_VERSION, __version__, catalog
from .assembly import titles
from .asset import KIND, Source, of_folder, pack, part_file, parts_of, steps_zip
from .chat import Jobs
from .code_build import CodeError, build_code, read_step
from .config import ROOT
from .core_link import CoreError, CoreLink
from .drawing import Drawings, compose
from .kernel import BuildError, versions
from .llm import LLM, LLMError
from .machine import MachineError, plan
from .motion import public as motion_of
from .request import suggest
from .sandbox import SandboxError
from .solid import TITLES, EditError, check_edits
from .store import Conflict

WEB = ROOT / "web"
MAX_BODY = 1024 * 1024  # 手で加えた編集の一覧が入る
LARGE = {"/api/ai": 20 * 1024 * 1024, "/api/import": 60 * 1024 * 1024}  # 写真と、STEP（base64）
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".png": "image/png", ".ico": "image/x-icon", ".glb": "model/gltf-binary", ".step": "model/step",
         ".zip": "application/zip"}


class HttpError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class RockyServer(ThreadingHTTPServer):
    daemon_threads = True
    # Windows の SO_REUSEADDR は、使用中のポートに重ねて待ち受けできてしまう。
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, settings, kernel, store, jobs=None):
        super().__init__(("127.0.0.1", settings.port), Handler)
        self.settings, self.kernel, self.store = settings, kernel, store
        self.jobs = jobs or Jobs(settings)
        self.drawings = Drawings(self.jobs.get_sandbox)
        port = self.server_address[1]
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    def close(self):
        """隔離したプロセスを終わらせる。"""
        self.drawings.close()
        self.jobs.close()

    def handle_error(self, request, client_address):
        if not isinstance(sys.exception(), ConnectionError):  # ブラウザが接続を切っただけなら、失敗ではない
            super().handle_error(request, client_address)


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
        except (BuildError, CodeError, EditError) as e:
            self._error(422, str(e))
        except (CoreError, LLMError, SandboxError) as e:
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
        if not 0 <= length <= LARGE.get(urlsplit(self.path).path, MAX_BODY):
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
            if path == "llm":
                return self._json(s.settings.llm.public())
            if path == "ai":
                return self._json({"jobs": s.jobs.list()})
            if m := re.fullmatch(r"ai/([0-9a-f]{12})", path):
                return self._json(s.jobs.get(m[1]).public())
            if m := re.fullmatch(r"ai/([0-9a-f]{12})/(\d{1,4})/(\d{1,3})\.(glb|step)", path):
                name, data = s.jobs.file(m[1], int(m[2]), int(m[3]), m[4])
                name = re.sub(r"[^A-Za-z0-9_-]", "_", name)
                return self._send(200, data, TYPES["." + m[4]], [("Content-Disposition", f'attachment; filename="{name}.{m[4]}"')])
            if m := re.fullmatch(r"solid/([0-9a-f]{64})\.glb", path):
                return self._send(200, s.drawings.file(m[1]), TYPES[".glb"])
            if path == "designs":
                return self._json({"designs": s.store.list()})
            if m := re.fullmatch(r"designs/([^/]+)", path):
                return self._json(s.store.get(m[1]))
            if m := re.fullmatch(r"designs/([^/]+)/v(\d{1,6})", path):
                build = s.store.version(m[1], m[2])
                if build["spec"]["part"] == KIND:
                    source = of_folder(s.store.folder(m[1], m[2]), build, m[1])
                    build |= {"edits": source.edits, "titles": titles(source.assembly), "motion": motion_of(source.assembly, source.params, source.edits)}
                return self._json(build)
            if m := re.fullmatch(r"designs/([^/]+)/v(\d{1,6})/part(\d{0,3})\.(glb|step)", path):
                file = s.store.folder(m[1], m[2]) / f"part{m[3]}.{m[4]}"
                if not file.is_file():
                    raise KeyError(path)
                return self._file(file, f"{m[1]}_v{int(m[2])}{'_' + m[3] if m[3] else ''}.{m[4]}")
            if m := re.fullmatch(r"designs/([^/]+)/v(\d{1,6})/steps\.zip", path):
                folder, parts = s.store.folder(m[1], m[2]), parts_of(s.store.version(m[1], m[2]))
                data = steps_zip([((p["name"] or m[1]) + ".step", (folder / part_file(i, "step")).read_bytes()) for i, p in enumerate(parts)])
                return self._send(200, data, TYPES[".zip"], [("Content-Disposition", f'attachment; filename="{m[1]}_v{int(m[2])}_step.zip"')])
            if m := re.fullmatch(r"builds/([0-9a-f]+)/part\.glb", path):
                return self._file(s.kernel.folder(m[1]) / "part.glb")
        elif path in ("solid", "solid/clashes"):
            source, _ = self._drawing(body)
            given = source.code, source.params, source.material, source.edits
            if path == "solid":
                return self._json({**s.drawings.build(*given), "motion": motion_of(source.assembly, source.params, source.edits)})
            return self._json({"clashes": [{"a": a, "b": b, "volume": v, "at": at, "size": size} for a, b, v, at, size in s.drawings.clashes(*given)]})
        elif path == "build":
            return self._json(s.kernel.build(body))
        elif path == "import":
            try:
                data = base64.b64decode(body.get("data", ""), validate=True)
            except (ValueError, TypeError):
                raise HttpError(400, "ファイルの形式が正しくありません") from None
            return self._json(read_step(s.jobs.get_sandbox(), data))
        elif path == "suggest":
            return self._json(suggest(body.get("text")))
        elif path == "settings":
            return self._json({"coreUrl": s.settings.set_core_url(body.get("coreUrl", ""))})
        elif path == "llm":
            return self._json(s.settings.set_llm(body.get("url", ""), body.get("model", ""), body.get("key")).public())
        elif path == "llm/check":
            return self._json(LLM(s.settings.llm).check())
        elif path == "ai":
            saved = None
            if "solid" in body:
                source, _ = self._drawing(body["solid"])
                base = source.base()
                saved = base and (source.home, source.title, base)
            picks, images = body.get("picks", []), body.get("images", [])
            if not isinstance(picks, list) or not isinstance(images, list):
                raise ValueError("指した所か画像の形式が正しくありません")
            return self._json(s.jobs.start(body.get("text"), body.get("after"), saved, picks, images).public())
        elif m := re.fullmatch(r"ai/([0-9a-f]{12})/stop", path):
            return self._json(s.jobs.cancel(m[1]).public())
        elif m := re.fullmatch(r"designs/([^/]+)/versions", path):
            base = body.get("base")
            if not isinstance(base, int) or isinstance(base, bool):
                raise ValueError("もとにした版がありません")
            if "restore" in body:
                version = body["restore"]
                if not isinstance(version, int) or isinstance(version, bool):
                    raise ValueError("戻す版が正しくありません")
                return self._json(s.store.restore(m[1], base, version))
            if "ai" in body:
                job = s.jobs.get(str(body["ai"]))
                build, files = s.jobs.pack(job.id)
                saved = s.store.save(m[1], base, build, files, job.text)
                job.home, job.saved = m[1], len(saved["versions"])
                return self._json(saved)
            if "solid" in body:
                source, note = self._drawing(body["solid"])
                title = body.get("title")
                if isinstance(title, str) and title.strip():
                    source.title = title.strip()[:80]
                built = build_code(s.jobs.get_sandbox(), compose(source.code, source.edits) or "", source.params, source.material, 400)
                source.checks = [{"part": p["name"], "name": "形が壊れていない", "ok": p["valid"], "want": "正常", "got": "正常" if p["valid"] else "不正"}
                                 for p in built["parts"]]
                if not all(p["valid"] for p in built["parts"]):
                    raise ValueError("形が壊れている部品があるので保存できません: " + "、".join(p["name"] for p in built["parts"] if not p["valid"]))
                return self._json(s.store.save(m[1], base, *pack(source, built, versions()), note))
            build = s.kernel.load(body.get("key"))
            return self._json(s.store.save(m[1], base, build, s.kernel.folder(build["key"]), body.get("note", "")))
        elif m := re.fullmatch(r"designs/([^/]+)/v(\d{1,6})/(place|export)", path):
            name, version = m[1], int(m[2])
            build = s.store.version(name, version)
            folder = s.store.folder(name, version)
            glbs = [(folder / part_file(i, "glb")).read_bytes() for i in range(len(parts_of(build)))]
            machine = note = None
            if body.get("move") is True:
                try:
                    machine = self._machine(folder, build, name)
                except MachineError as e:
                    if m[3] != "export":
                        raise ValueError(f"{e}。「動かす」を外すと、今の姿勢で固定して置けます") from e
                    note = f"{e}。今の姿勢で固定したシーンにしました"
            if m[3] == "export":
                return self._json({**core.export_scene(name, version, build, glbs, machine), "moves": bool(machine), "note": note})
            pos = body.get("position", [0, 0, 0])
            if not (isinstance(pos, list) and len(pos) == 3 and all(
                    isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and abs(v) <= 1000 for v in pos)):
                raise ValueError("位置は X・Y・Z を ±1000 m の数で入れてください")
            replace = body.get("replace", [])
            if not (isinstance(replace, list) and len(replace) <= 64 and all(
                    isinstance(n, str) and 0 < len(n) <= 200 for n in replace)):
                raise ValueError("入れ替える箱の名前が正しくありません")
            return self._json(core.place(name, version, build, glbs, pos, body.get("fixed") is True, replace, machine))
        raise HttpError(404, "ありません")

    def _machine(self, folder, build, name):
        """保存した版の、関節とモーターの計画。動く機械でなければ断る。"""
        if build["spec"].get("part") == KIND:
            source = of_folder(folder, build, name)
            if machine := plan(source.assembly, source.params, source.edits):
                return machine
        raise ValueError("この設計には、動かす寸法がありません")

    def _drawing(self, given):
        """画面の図面 {"base", "params", "edits"} を (Source, 版のメモ) にする。edits を省くと、保存した編集のまま。base は {"design", "version"} か {"job"} か null。"""
        base = given.get("base") if isinstance(given, dict) else 0
        if base is None:
            source = Source()
        elif isinstance(base, dict) and isinstance(base.get("job"), str):
            source = self.server.jobs.source(base["job"])
        elif isinstance(base, dict) and isinstance(base.get("version"), int):
            store = self.server.store
            name, version = base.get("design"), base["version"]
            build = store.version(name, version)
            if build["spec"]["part"] != KIND:
                raise ValueError("この部品は、そのままでは編集できません。「ソリッドとして編集」を使ってください")
            source = of_folder(store.folder(name, version), build, name)
        else:
            raise ValueError("もとの設計が正しくありません")
        params, edits = given.get("params") or {}, check_edits(given["edits"]) if "edits" in given else source.edits
        if not isinstance(params, dict) or not all(n in source.params and type(v) in (int, float) and math.isfinite(v) and abs(v) < 1e6 for n, v in params.items()):
            raise ValueError("寸法は、今ある名前と数の組にしてください")
        moved = [n for n, v in params.items() if source.params[n] != v]
        note = [f"{source.labels.get(n) or n} {source.params[n]:g} → {params[n]:g}" for n in moved[:3]]
        fresh = [e for e in edits if e not in source.edits]
        note += list(dict.fromkeys(TITLES[e["op"]] for e in fresh))[:6]
        gone = len(source.edits) - len(edits)
        note += [f"編集を {gone} 個取り消し"] if gone > 0 else []
        source.params = {**source.params, **params}
        source.sources = {**source.sources, **{n: "user" for n in moved}}
        source.edits = edits
        return source, "手で編集: " + "、".join(note) if note else ""
