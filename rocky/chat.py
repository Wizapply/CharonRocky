"""画面の AI 欄からの依頼を、1 件ずつ裏で進める。

依頼 1 件が Job 1 つ。画面は進み具合を取りに来る。続きの依頼（after）は、前の Job に形があればその部品を直し、
無ければ（質問された、作れなかった）前の依頼文に足して続ける。

ここにある物はメモリの中だけで、Rocky を終わらせると消える。残すには pack() で設計として保存する。保存した設計
からも続けられる（saved）。
"""

import hashlib
import secrets
import sys
import threading
import time
import traceback

from .assembly import titles
from .asset import of_result, pack
from .config import ROOT
from .design import MAX_REQUEST, Design, design
from .kernel import versions
from .llm import LLM
from .motion import public as motion_of
from .photo import MAX_IMAGES, read_images
from .pick import MAX_PICKS, read_picks, title as pick_title
from .sandbox import Sandbox
from .store import Conflict

KEEP = 30  # 覚えておく依頼の数


class Job:
    def __init__(self, text, before, base, base_title, asked, home, picks=(), images=()):
        self.id = secrets.token_hex(6)
        self.text = text                # 今回、利用者が書いた文
        self.before = before            # 続きのとき、それより前の依頼文
        self.base, self.base_title = base, base_title
        self.asked = asked              # 続きのとき、AI の質問や断った理由
        self.home = home                # 直している、保存した設計の名前。まだ無ければ空
        self.picks = list(picks)        # 画面で指した所（pick.py）
        self.images = list(images)      # 付けた写真やスケッチ（photo.py）
        self.motion = None              # 動く機械なら、画面が動かすのに要る物（motion.py）
        self.saved = 0                  # この形を保存した版
        self.model = ""
        self.stop = threading.Event()
        self.started, self.seconds = time.monotonic(), None
        self.phase, self.steps = "準備しています", []
        self.result = None              # 終わったら Design
        self.built, self.shape = None, 0  # 見せる形と、その番号（変わるたびに増える）
        self.thread = None

    @property
    def request(self):
        return f"{self.before}\n{self.text}" if self.before else self.text

    def show(self, built):
        if built is not None and built is not self.built:
            for p in built["parts"]:
                if "sha" not in p:  # 画面が、同じ形を何度も取りに来ないように
                    p["sha"] = hashlib.sha256(p["glb"]).hexdigest()
            self.built = built
            self.shape += 1

    def public(self):
        r, built = self.result, self.built
        out = {"id": self.id, "text": self.text, "picks": [pick_title(p) for p in self.picks], "images": len(self.images), "editing": self.base_title, "status": r.status if r else "running",
               "home": self.home, "saved": self.saved, "phase": self.phase, "steps": list(self.steps), "shape": self.shape,
               "seconds": round(self.seconds if self.seconds is not None else time.monotonic() - self.started, 1),
               "parts": [{k: p[k] for k in ("name", "material", "size", "min", "volume", "mass", "solids", "matrix", "sha") if k in p} for p in built["parts"]] if built else [],
               "blocks": built.get("blocks", {}) if built else {}, "groups": built.get("groups", {}) if built else {}}
        if r:
            plan = r.plan or {}
            out |= {"message": r.message, "title": plan.get("title", ""), "material": plan.get("material", ""),
                    "params": [{"name": n, "title": plan.get("labels", {}).get(n, ""), "value": v, "source": plan["sources"][n]} for n, v in plan.get("params", {}).items()],
                    "edits": r.edits, "savable": r.savable, "assembly": r.assembly is not None, "motion": self.motion, "titles": titles(r.assembly),
                    "unchecked": r.unchecked, "checks": r.checks, "changes": r.changes, "code": r.code or "",
                    "calls": r.calls, "tokens": r.tokens}
        return out


def _step_text(step):
    """進み具合の 1 行。"""
    if step["kind"] == "text":
        return step["text"]
    if step["kind"] == "base":
        return "今の部品を測りました"
    if step["kind"] == "plan":
        return f"寸法 {len(step['plan']['params'])} 個と、検査 {len(step['plan']['checks'])} 項目を決めました" if step["ok"] else f"計画を直させます: {step['error']}"
    if step["kind"] == "draw":
        return f"今の図面に、編集 {step['count']} 個を加えました" if step["ok"] else f"編集を直させます: {step['error']}"
    if step["kind"] == "code":
        return "コードが返らなかったので、もう一度頼みます"
    if step["ok"]:
        return "形ができ、検査に合格しました"
    if "error" in step:
        return f"コードが動かないので、直させます: {step['error']}"
    bad = [r for r in step["checks"] if not r["ok"]]
    return f"形はできましたが、検査 {len(bad)} 件が合わないので直させます: " + "、".join(r["name"] for r in bad[:4])


class Jobs:
    def __init__(self, settings, sandbox=None, connect=LLM):
        self.settings, self.sandbox, self.connect = settings, sandbox, connect
        self._jobs = {}
        self._lock = threading.Lock()
        self._closed = False

    def get_sandbox(self):
        """隔離は 1 組だけ用意し、手での編集（drawing.py）とも共有する。"""
        with self._lock:
            if self._closed:
                raise Conflict("終了処理中です")
            if self.sandbox is None:
                self.sandbox = Sandbox(ROOT / "data" / "sandbox")
            return self.sandbox

    def list(self):
        with self._lock:
            return [j.public() for j in self._jobs.values()]

    def get(self, job_id):
        with self._lock:
            return self._jobs[job_id]

    def start(self, text, after=None, saved=None, picks=(), images=()):
        """after は、続きにする Job の番号。saved は、保存した設計を直すときの (設計の名前, 題名, Base)。どちらも無ければ新しく作る。

        picks と images は、画面で指した所と、付けた写真（検査する前の物）。
        """
        picks, images = read_picks(list(picks)), read_images(list(images))
        if not isinstance(text, str) or not text.strip():
            raise ValueError("作ってほしい物を書いてください")
        if not isinstance(after, str | None):
            raise ValueError("続きにする依頼が正しくありません")
        config = self.settings.llm
        self.get_sandbox()
        if not config.ready:
            raise ValueError("AI の接続先とモデルを、⚙ 設定で入れてください")
        with self._lock:
            if self._closed:
                raise Conflict("終了処理中です")
            if any(j.result is None for j in self._jobs.values()):
                raise Conflict("前の依頼を作っている途中です。終わるのを待つか、■ で止めてください")
            if after and after not in self._jobs:
                raise ValueError("続きにする依頼が、もうありません（Rocky を起動し直すと消えます）。「新しく作る」から始めてください")
            job = Job(text.strip(), "", saved[2], saved[1], "", saved[0]) if saved else self._follow(text.strip(), self._jobs[after] if after else None)
            job.picks, job.images = (job.picks + picks)[-MAX_PICKS:], (job.images + images)[-MAX_IMAGES:]
            if job.picks and not job.base:
                raise ValueError("指した所は、今ある図面を直すときだけ使えます。「新しく作る」では外してください")
            job.model = config.model
            if len(job.request) > MAX_REQUEST:
                raise ValueError(f"依頼が長すぎます（続きを含めて {MAX_REQUEST} 字まで）。短くするか、「新しく作る」から始めてください")
            self._jobs[job.id] = job
            while len(self._jobs) > KEEP:
                del self._jobs[next(iter(self._jobs))]
        job.thread = threading.Thread(target=self._run, args=(job, config), daemon=True)
        job.thread.start()
        return job

    @staticmethod
    def _follow(text, last):
        if last is None:
            return Job(text, "", None, "", "", "")
        r = last.result
        if last.built and (r.code or r.edits) and r.plan:  # 形がある → その部品を直す
            return Job(text, "", of_result(r, "", "").base(), r.plan["title"], "", last.home)
        if r.status in ("error", "cancelled"):  # 前の文は無かったことにして、同じ所からやり直す
            return Job(text, last.before, last.base, last.base_title, last.asked, last.home)  # 指した所と写真は、画面がもう一度送る
        return Job(text, last.request, last.base, last.base_title, r.message if r.status in ("question", "stopped") else "", last.home, last.picks, last.images)

    def _run(self, job, config):
        planned = False

        def on_step(step):
            nonlocal planned
            planned = planned or step["ok"] and (step["kind"] == "plan" or "に分けました" in step.get("text", "") or "直す部品" in step.get("text", ""))
            job.steps.append({"ok": step["ok"], "text": _step_text(step)[:400]})

        def ask(messages, timeout):
            job.phase = "AI が形のコードを書いています" if planned else "AI が寸法と作り方を決めています"
            answer = llm(messages, timeout)
            job.phase = "形を作って測っています" if planned else "計画を確かめています"
            return answer
        try:
            llm = self.connect(config, job.stop.is_set)
            job.phase = "隔離を確かめています"  # 先に確かめる。送った後で動かせないと分かると、費用が無駄になる
            self.sandbox.ensure_verified()
            job.phase = "今の部品を測っています" if job.base else "AI に頼んでいます"
            result = design(ask, self.sandbox, job.request, cancelled=job.stop.is_set, on_step=on_step, base=job.base,
                            asked=job.asked, on_built=job.show, picks=job.picks, images=job.images)
        except Exception as e:
            from .sandbox import SandboxError
            if not isinstance(e, SandboxError):
                traceback.print_exc(file=sys.stderr)
            result = Design(status="error", message=str(e) if isinstance(e, SandboxError) else "Rocky の内部で失敗しました。起動した画面の記録を確かめてください")
        job.motion = motion_of(result.assembly, result.plan["params"], result.edits) if result.built and result.assembly else None
        job.show(result.built)  # 最後に試した形ではなく、一番良い形を見せる
        job.seconds = time.monotonic() - job.started
        job.result = result     # 最後に入れる。これで「終わった」と見える

    def cancel(self, job_id):
        job = self.get(job_id)
        if job.result is None:
            job.stop.set()
            job.phase = "止めています"
        return job

    def file(self, job_id, shape, index, kind):
        """(部品の名前, バイト列)。作り直して番号が変わっていたら KeyError。"""
        job = self.get(job_id)
        built = job.built
        if built is None or job.shape != shape or index >= len(built["parts"]):
            raise KeyError(shape)
        return built["parts"][index]["name"], built["parts"][index][kind]

    def pack(self, job_id):
        """保存する中身。(build.json の中身, {ファイル名: バイト列})。"""
        job = self.get(job_id)
        if job.result is None:
            raise ValueError("まだ作っている途中です")
        if not job.result.savable:
            raise ValueError("検査に通っていない形は保存できません")
        return pack(self.source(job_id), job.result.built, versions())

    def source(self, job_id):
        job = self.get(job_id)
        if job.result is None or not job.result.built or not job.result.plan:
            raise ValueError("この依頼には、形がありません")
        source = of_result(job.result, job.request, job.model)
        source.home = job.home
        return source

    def close(self):
        with self._lock:
            self._closed = True
            jobs, sandbox = list(self._jobs.values()), self.sandbox
        for job in jobs:
            job.stop.set()
        if sandbox:
            sandbox.close()
