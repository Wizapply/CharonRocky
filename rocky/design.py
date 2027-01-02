"""依頼から部品を作る、または今ある部品を直す往復。計画 → コード → 隔離して構築・計測 → 照合 → 直す。

どの AI を使うかは知らない。llm(messages, timeout) が {"text": 返事, "tokens": 使った数（分かれば）} を返し、だめなら LLMError を投げればよい。
ここから外へ送る物は、指示文、依頼、計画、AI 自身のコード、計測値とエラーだけ。
直すときは、元の部品のコード・寸法・材質も送る。
"""

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import plan as plans
from . import prompt
from .code_build import CodeError, build_code
from .config import ROOT
from .llm import LLMError
from .photo import with_images
from .pick import picks_text
from .sandbox import SandboxError

MAX_REQUEST = 4000
MAX_REPLY = 100_000
KEEP = 3  # AI に見せる、直前までの試みの数


@dataclass
class Budget:
    calls: int = 20     # AI を呼ぶ回数
    builds: int = 20    # 形を作る回数
    same: int = 2       # 同じ失敗のまま、続けて直させる回数
    seconds: float = 600
    build_seconds: float = 60


EDIT_BUDGET = Budget(calls=6, builds=6, seconds=180)  # 小さな修正


@dataclass(frozen=True)
class Base:
    """直す元の部品。params はコードの PARAMS と違う値で使っているときだけ。"""
    code: str
    params: dict = field(default_factory=dict)
    material: str = "steel"
    labels: dict = field(default_factory=dict)  # 寸法の日本語の名前
    assembly: dict | None = None    # 組立なら {"data", "codes"}（assembly.py）。code は、それをまとめた物
    edits: list = field(default_factory=list)   # 組立に、画面で手で加えた編集。組立でなければ code に入っている
    origin: object = None           # 今の図面（asset.Source）。形を変えず、編集だけを足すときに使う


@dataclass
class Design:
    """status: done 合格 / unfinished 合格しなかった（一番良い形を残す）/ question 聞きたいことがある /
    stopped AI が作れないと判断した / cancelled 取り消し / error AI か隔離が使えない。"""
    status: str = "unfinished"
    message: str = ""
    plan: dict | None = None
    raw_plan: dict | None = None    # AI が書いたままの計画（期待値が式のまま）。保存用
    code: str | None = None         # 寸法は plan["params"] を渡して動かす（コードの PARAMS は元の値のことがある）
    built: dict | None = None       # code_build の結果。best の形
    checks: list = field(default_factory=list)
    assembly: dict | None = None    # 組立なら、組立図と部品ごとのコード
    edits: list = field(default_factory=list)    # code の後に重ねる、手で加えた編集（built には入っている）
    changes: list = field(default_factory=list)  # 直したとき、測った値のうち変わった物 [{part, name, before, after}]
    steps: list = field(default_factory=list)
    calls: int = 0
    builds: int = 0
    tokens: int = 0
    seconds: float = 0

    @property
    def savable(self):
        """保存してよいか。組立は、重なりなどが残っていても、形が壊れていなければ保存できる（残った所は記録する）。"""
        return bool(self.built) and (self.status == "done" or self.assembly is not None and all(p["valid"] for p in self.built["parts"]))

    @property
    def assumed(self):
        """利用者が指定していない寸法。"""
        return [n for n, s in self.plan["sources"].items() if s == "assumed"] if self.plan else []

    @property
    def unasked(self):
        """直したとき、依頼に無い値へ変えた寸法 {名前: [前, 後]}。後が None なら無くした寸法。"""
        return {n: v for n, v in self.plan["changed"].items() if self.plan["sources"].get(n) != "user"} if self.plan else {}

    @property
    def unchecked(self):
        """どの期待値にも出てこない寸法。合っているとは言えない。"""
        return self.plan["unchecked"] if self.plan else []


class _Assembly(Exception):
    """部品が多いので、分けて作る。"""


class _Drawn(Exception):
    """形のコードを書かずに、今の図面へ編集を足して済んだ。"""


class _End(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


# ---- 外へ出す文から、この PC の事を消す ---------------------------------------------------
_HOME = Path.home()
_PLACES = sorted({str(p) for p in (ROOT, _HOME)}, key=len, reverse=True)
_PATH = re.compile(r"(?:[A-Za-z]:|\\\\)[\\/][^\s'\"<>|,)]*|/(?:home|Users|root|tmp|usr|opt)/[^\s'\"<>,)]*")


def scrub(text):
    """フォルダの場所と、利用者の名前を消す。"""
    text = str(text)
    for escaped in (False, True):
        for place in _PLACES:
            place = place.replace("\\", "\\\\") if escaped else place
            text = re.sub(re.escape(place) + r"[^\s'\"<>|,)]*", "<path>", text, flags=re.IGNORECASE)
    text = _PATH.sub("<path>", text)
    if len(_HOME.name) >= 3:
        text = re.sub(re.escape(_HOME.name), "<user>", text, flags=re.IGNORECASE)
    return text


# ---- 返事を読む ----------------------------------------------------------------
def block(text, *kinds):
    """```で囲まれた最後の塊。考えを先に書く AI があるので、最後を採る。"""
    found = re.findall(r"```[ \t]*([A-Za-z0-9]*)[ \t]*\r?\n(.*?)\r?\n?[ \t]*```", text, re.DOTALL)
    return next((body for kind, body in reversed(found) if kind.lower() in kinds), None)


def _no_constant(text):
    raise ValueError(text)


def to_json(text):
    body = block(text, "json", "")
    if body is None and text.strip().startswith("{"):
        body = text
    if body is None:
        return None
    try:
        return json.loads(body, parse_constant=_no_constant)
    except (ValueError, RecursionError):
        return None


def said(data, key):
    """{"question": "..."} などの、計画でもコードでもない返事。"""
    if isinstance(data, dict) and isinstance(data.get(key), str) and data[key].strip():
        return data[key].strip()[:2000]
    return None


# ---- AI に返す文 ----------------------------------------------------------------
def _measures(built):
    lines = []
    for part in built["parts"]:
        size = " × ".join(f"{v:.6g}" for v in part["size"])
        low = ", ".join(f"{v:.6g}" for v in part["min"])
        lines.append(f"部品 {part['name']}: 外形 {size} mm、最小の角 ({low})、体積 {part['volume']:.8g} mm³、立体 {part['solids']} 個")
        for c in part["cylinders"][:20]:
            # 照合（plan.py）と同じ分け方で呼ぶ。丸みを円筒と書くと、AI が shaft の期待値も書き、決して合格しない計画になる。
            kind = f"丸み（round）R{c['d'] / 2:.6g}" if c["turn"] < plans.ROUND else f"{'穴（hole）' if c['hole'] else '軸（shaft）'}φ{c['d']:.6g}"
            lines.append(f"  {kind}、長さ {c['length']:.6g}、中心 ({', '.join(f'{v:.6g}' for v in c['at'])})、"
                         f"軸 ({', '.join(f'{v:.4g}' for v in c['axis'])})" + ("" if c["turn"] > 0.999 else f"、一周の {c['turn']:.0%}"))
        if len(part["cylinders"]) > 20:
            lines.append(f"  円筒はほかに {len(part['cylinders']) - 20} 個")
    return "\n".join(lines)


def blocks_text(built):
    """今あるブロックの一覧。AI に渡す。"""
    rows = [f"- {n}: 基点 ({', '.join(f'{v:.6g}' for v in b['at'])})、配置 " + ("、".join(f"{g}（{'・'.join(v['parts'])}）" for g, v in built["groups"].items() if v["block"] == n) or "なし")
            for n, b in built["blocks"].items()]
    return "\n\n今あるブロック\n" + "\n".join(rows) if rows else ""


def _feedback(built, bad):
    rows = "\n".join(f"- {(r['part'] + ' の ') if r['part'] else ''}{r['name']}: 期待 {r['want']}、実際 {r['got']}" for r in bad[:30])
    return scrub(f"形はできましたが、計画と合いません。\n{rows}\n\n測った値\n{_measures(built)}\n\n原因を直した全体のコードを返してください。")


def _lay(sandbox, result, edits):
    """直した組立に、手で加えた編集を重ね直す。相手の部品が変わって当てられなければ、外して知らせる。"""
    from .assembly import hand_clashes
    from .drawing import compose
    try:
        result.built = build_code(sandbox, compose(result.code, edits), {}, "steel", 400, clashes=True)
        result.edits = edits
        known = {c["name"] for c in result.checks}
        if more := [c for c in hand_clashes(result.assembly, result.built) if c["name"] not in known]:
            result.checks = [c for c in result.checks if not c["name"].startswith("部品どうしが")] + more
            result.status = "unfinished"
            result.message += f"。手で加えた編集を重ねると、重なる所が {len(more)} か所あります"
    except CodeError as e:
        result.message += f"。手で加えた編集 {len(edits)} 個は、当てはまらなくなったので外しました（{scrub(e)}）"


# ---- 往復 --------------------------------------------------------------------
def design(llm, sandbox, request, budget=None, cancelled=lambda: False, on_step=lambda step: None, base=None,
           asked="", on_built=lambda built: None, picks=(), images=()):
    """Design を返す。AI や隔離が使えなかったときも、例外ではなく status と message で知らせる。

    base（Base）を渡すと、その部品を依頼のとおりに直す。
    asked は、前に AI が聞いたこと（断った理由）。依頼の最後の行がその答えのときに渡す。
    on_built には、合否によらず、形ができるたびに渡す（途中の形を見せるため）。
    picks（pick.read_picks）は、利用者が画面で指した所。images（photo.read_images）は、依頼に付けた写真やスケッチ。
    """
    budget, result, started = budget or (EDIT_BUDGET if base else Budget()), Design(), time.monotonic()

    def left():
        return budget.seconds - (time.monotonic() - started)

    def guard():
        if cancelled():
            raise _End("cancelled", "取り消しました")
        if left() <= 0:
            raise _End("unfinished", f"時間の上限（{budget.seconds:g} 秒）に達しました")

    def note(kind, **what):
        step = {"kind": kind, "at": round(time.monotonic() - started, 2), **what}
        result.steps.append(step)
        on_step(step)

    def ask(messages):
        guard()
        if result.calls >= budget.calls:
            raise _End("unfinished", f"AI を呼ぶ回数の上限（{budget.calls} 回）に達しました")
        result.calls += 1
        answer = llm(messages, left())
        text, tokens = answer["text"], answer.get("tokens") or 0
        result.tokens += tokens
        guard()  # 待っている間に取り消されたら、届いた返事は使わない
        if not isinstance(text, str) or len(text) > MAX_REPLY:
            raise _End("error", "AI の返事が長すぎるか、文章ではありません")
        return text

    class Repeats:
        """同じ失敗が続いた数。続けて budget.same 回直しても変わらなければ終える。"""
        last, count = None, 0

        def hit(self, failure):
            self.count = self.count + 1 if failure == self.last else 0
            self.last = failure
            if self.count >= budget.same:
                raise _End("unfinished", f"同じ失敗が {self.count + 1} 回続いたため止めました: {failure}"[:600])

    def measure_base():
        """元の部品を作り直して測る。AI の試みではないので、回数には数えない。"""
        guard()
        try:
            built = build_code(sandbox, base.code, base.params, base.material, max(1, min(budget.build_seconds, left())), clashes=True)
        except CodeError as e:
            raise _End("error", f"元の部品を作れません: {scrub(e)}") from e
        note("base", ok=True)
        return {**built, "material": base.material, "labels": base.labels}

    def current(before):
        params = json.dumps(before["params"], ensure_ascii=False)
        return f"今の部品\n材質 {before['material']}\n寸法 {params}\n{scrub(_measures(before))}{blocks_text(before)}\n\n今のコード\n```python\n{base.code}\n```"

    def draw(data, before):
        """AI が返した編集を、今の図面へ足す。できたら _Drawn で終わる。だめなら PlanError（理由を返して直させる）。"""
        from .assembly import differences
        from .drawing import compose
        from .solid import TITLES, WHOLE, EditError, check_edits
        source, accept = base.origin, data.get("accept")
        why = None
        try:
            if set(data) - {"edits", "accept"} or accept is not None and not (isinstance(accept, str) and accept.strip()):
                raise plans.PlanError('{"edits": [命令]} だけを返してください（意図した重なりがあるときは "accept": "理由" も）')
            try:
                new = check_edits(data["edits"])
            except EditError as e:
                raise plans.PlanError(f"{'' if e.index is None else f'{e.index + 1} 番目の命令: '}{e}") from e
            if not new or any(e["op"] not in WHOLE | {"place"} for e in new):
                raise plans.PlanError("edits に使えるのは、説明に書いた命令だけです（1 つ以上）")
            if cancelled():
                raise _End("cancelled", "取り消しました")
            result.builds += 1
            edits = [*source.edits, *new]
            try:
                built = build_code(sandbox, compose(source.code, edits), source.params, source.material, 400, clashes=True)
            except CodeError as e:
                raise plans.PlanError(scrub(e) + (f"（番号は、前からある編集 {len(source.edits)} 個も数えています）" if source.edits else "")) from e
            if broken := [p["name"] for p in built["parts"] if not p["valid"]]:
                raise plans.PlanError("形が壊れました: " + "、".join(broken))
            old = {frozenset(c[:2]): c[2] for c in before["clashes"]}
            home = {n: g for g, v in built["groups"].items() for n in v["parts"]}
            hits = [c for c in built["clashes"] if c[2] > old.get(frozenset(c[:2]), 0) + 1 and (c[0] not in home or home[c[0]] != home.get(c[1]))]
            if hits and not accept:
                raise plans.PlanError("もとは無かった重なりができます。離すか、意図した重なりなら accept に理由を書いてください: " + "、".join(
                    f"{a} と {b}（{v:.4g} mm³、大きさ {' × '.join(f'{x:.3g}' for x in size)}）" for a, b, v, _, size in hits[:20]))
        except plans.PlanError as e:
            why = str(e)
            raise
        finally:
            if why:
                note("draw", ok=False, error=why)
        note("draw", ok=True, count=len(new))
        result.code, result.edits, result.built, result.assembly, result.raw_plan = source.code, edits, built, base.assembly, source.raw_plan
        result.plan = {"title": source.title, "material": source.material, "params": built["params"], "sources": dict.fromkeys(built["params"], "kept"),
                       "labels": source.labels, "unchecked": source.unchecked, "changed": {}}
        result.checks = [{"part": p["name"], "name": "形が壊れていない", "ok": True, "want": "正常", "got": "正常"} for p in built["parts"]] + [
            {"part": "", "name": "新しい重なりがない", "ok": True, "want": "なし", "got": f"{len(hits)} か所（{accept.strip()[:200]}）" if hits else "なし"}]
        result.changes = differences(before, built)
        count = {op: sum(e["op"] == op for e in new) for op in dict.fromkeys(e["op"] for e in new)}
        result.status, result.message = "done", "今の図面に編集を加えました: " + "、".join(f"{TITLES[op]} {n}" for op, n in count.items()) + (
            f"。重なりを許した所: {len(hits)} か所（{accept.strip()[:200]}）" if hits else "")
        on_built(built)
        raise _Drawn

    def make_plan(before):
        system, user = prompt.PLAN, request
        if before:
            system, user = system + prompt.EDIT_PLAN + (prompt.DRAW if base.origin else ""), f"依頼\n{request}\n\n{current(before)}"
        if asked:  # 依頼とは分ける。混ぜると、AI が書いた数まで「依頼にある数」になる
            user += f"\n\n前にあなたが返したこと（依頼の最後の行は、これへの返事）\n{scrub(asked)}"
        opening = [{"role": "system", "content": system + (prompt.PHOTO if images else "")}, {"role": "user", "content": with_images(user + picks_text(picks), images)}]
        tail, repeats = [], Repeats()
        while True:
            text = ask(opening + tail)
            data = to_json(text)
            if words := said(data, "question"):
                raise _End("question", words)
            if words := said(data, "stop"):
                raise _End("stopped", words)
            if not before and said(data, "assembly"):
                raise _Assembly
            try:
                if data is None:
                    raise plans.PlanError("```json で囲んだ、正しい JSON を 1 つ返してください")
                if before and base.origin and isinstance(data, dict) and "edits" in data:
                    draw(data, before)
                plan = plans.read(data, request, before)
            except plans.PlanError as e:
                if not (isinstance(data, dict) and "edits" in data):
                    note("plan", ok=False, error=str(e))
                repeats.hit(str(e))
                tail = [{"role": "assistant", "content": text},
                        {"role": "user", "content": f"受け取れません: {e}\n直した全体を返してください。"}]
                continue
            note("plan", ok=True, plan=plan)
            return plan, data

    def make_part(plan, data, before):
        shown = json.dumps(data, ensure_ascii=False, indent=1)
        system, user = prompt.code_prompt(), f"依頼\n{request}\n\n計画\n{shown}"
        tries, repeats, best = [], Repeats(), -1.0

        def attempt(code):
            """作って照合する。合格なら None、だめなら（同じ失敗かを見分ける文, AI に返す文）。"""
            nonlocal best
            if result.builds >= budget.builds:
                raise _End("unfinished", f"形を作る回数の上限（{budget.builds} 回）に達しました")
            result.builds += 1
            try:
                built = build_code(sandbox, code, plan["params"], plan["material"], max(1, min(budget.build_seconds, left())))
            except CodeError as e:
                failure = f"{e.line} 行目: {e}" if e.line else str(e)
                note("build", ok=False, code=code, error=scrub(failure), attempts=e.attempts)
                if result.code is None:  # 形が 1 つもできなかったときに見られるように
                    result.code = code
                guard()
                return scrub(e), f"コードを動かせませんでした。\n{scrub(failure)}\n\n直した全体のコードを返してください。"
            on_built(built)
            rows = plans.judge(plan, built) + (plans.judge_edit(plan, before, built) if before else [])
            bad = [r for r in rows if not r["ok"]]
            note("build", ok=not bad, code=code, checks=rows, attempts=built["attempts"])
            score = 1 - len(bad) / len(rows)
            if score > best:
                best, result.code, result.built, result.checks = score, code, built, rows
                result.changes = plans.differences(before, built) if before else []
            guard()
            if not bad:
                return None
            return "、".join(f"{r['part']} {r['name']}（実際 {r['got']}）".strip() for r in bad), _feedback(built, bad)

        if before:
            system, user = system + prompt.EDIT_CODE, f"{user}\n\n{current(before)}"
            # 寸法や材質の値だけの変更なら、今のコードがそのまま使える。AI に書き直させない。
            if set(plan["params"]) == set(before["params"]) and (plan["changed"] or plan["material"] != before["material"]):
                failed = attempt(base.code)
                if failed is None:
                    return
                user += f"\n\n今のコードを、計画の寸法で動かした結果\n{failed[1]}"
        opening = [{"role": "system", "content": system}, {"role": "user", "content": with_images(user + picks_text(picks), images)}]
        while True:
            text = ask(opening + [m for pair in tries[-KEEP:] for m in pair])
            code = block(text, "python", "py")
            if code is None:
                if words := said(to_json(text), "stop"):
                    raise _End("stopped", words)
                note("code", ok=False, error="コードがない")
                repeats.hit("コードがない")
                tries.append(({"role": "assistant", "content": text[:4000]},
                              {"role": "user", "content": "```python で囲んだコードを 1 つ返してください。"}))
                continue
            failed = attempt(code)
            if failed is None:
                return
            repeats.hit(failed[0])
            tries.append(({"role": "assistant", "content": f"```python\n{code}\n```"}, {"role": "user", "content": failed[1]}))

    try:
        if not isinstance(request, str) or not request.strip() or len(request) > MAX_REQUEST:
            raise _End("error", f"依頼は 1〜{MAX_REQUEST} 字で書いてください")
        if base and base.assembly:
            raise _Assembly
        before = measure_base() if base else None
        result.plan, result.raw_plan = make_plan(before)
        make_part(result.plan, result.raw_plan, before)
        if before:
            result.plan["labels"] = {**base.labels, **result.plan["labels"]}
        result.status, result.message = "done", "すべての照合に合格しました"
        if result.unasked:
            result.message += "。依頼に無い値へ変えた寸法があります: " + "、".join(
                f"{n} {a:g} → {'無し' if b is None else f'{b:g}'}" for n, (a, b) in result.unasked.items())
    except _Assembly:
        from .assembly import design_assembly
        if not base:
            note("text", ok=True, text="部品の多い機械なので、部品に分けて設計します（組立図ができるまで数分かかります）")
        try:
            design_assembly(llm, sandbox, request, result, None, cancelled, on_step, {**base.assembly, "edits": base.edits} if base else None, asked, on_built,
                            draw if base and base.origin else None, picks, images)
            if base and base.edits and result.built:
                _lay(sandbox, result, base.edits)
                on_built(result.built)
        except _Drawn:
            pass
        except _End as e:
            result.status, result.message = e.status, str(e)
    except _Drawn:
        pass
    except _End as e:
        result.status, result.message = e.status, str(e)
    except (LLMError, SandboxError) as e:
        result.status, result.message = ("cancelled", "取り消しました") if cancelled() else ("error", scrub(e))
    result.seconds = time.monotonic() - started
    return result
