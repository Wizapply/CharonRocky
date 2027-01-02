"""本物の AI に評価課題を解かせて採点し、記録する。接続先・モデル・キーは、製品と同じ設定（config.json と画面の ⚙ 設定）を使う。

    python -m bench.live                 送る先と上限を表示するだけ。何も送らない
    python -m bench.live --send          部品と編集の課題を、取り置きを除いて 1 回ずつ
    python -m bench.live E01 E11 --repeat 3 --send
    python -m bench.live E15 --send      機構と組立（E15〜E21）は、番号を書いたときだけ。1 つで部品の課題の 10 倍ほど使う

費用がかかるので、--send を付けたときだけ送る。送るのは、課題の依頼文、指示文、AI 自身のコード、計測値とエラーだけ。
方式は C（エラーと計測値を返す）だけ。結果は data/bench/<日時>/ に残す（Git には入らない）。AI の返事の全文は残さない。
"""

import argparse
import json
import sys
import threading
from datetime import datetime

from rocky import __version__, prompt
from rocky.assembly import Budget as AssemblyBudget
from rocky.config import ROOT, Settings, write_json
from rocky.design import EDIT_BUDGET, Budget
from rocky.llm import LLM, LLMError
from rocky.sandbox import Sandbox, SandboxError

from .judge import summary
from .run import solve
from .tasks import BY_ID, TASKS
from .tasks import VERSION as TASKS_VERSION

MAX_TOKENS = 300_000
ERRORS = 2  # AI か隔離が続けてこの回数使えなければ、残りも同じなので止める


class Meter:
    """使った量を全課題で足し、上限に達したら次を送らせない。最後の 1 回の分だけは超えることがある。"""

    def __init__(self, llm, limit):
        self.llm, self.limit = llm, limit
        self.used, self.estimated, self.lock = 0, False, threading.Lock()  # 組立では、部品ごとに並んで呼ばれる

    def add(self, tokens, estimated):
        with self.lock:
            self.used += tokens
            self.estimated = self.estimated or estimated

    @property
    def full(self):
        return self.used >= self.limit

    def __call__(self, messages, timeout):
        if self.full:
            raise LLMError(f"トークンの上限（{self.limit}）に達しました")
        sent = sum(len(m["content"]) for m in messages)
        try:
            answer = self.llm(messages, timeout)
        except LLMError:
            self.add(sent, True)  # 返事が無くても、提供元では費用がかかっていることがある
            raise
        # 量を返さない提供元では、少なく見積もらないよう、1 字を 1 と数える
        self.add(answer["tokens"] or sent + len(answer["text"]), not answer["tokens"])
        return answer


def record(task, number, judged, result):
    """1 回分。返事の全文と、形のバイト列は入れない。"""
    steps = [{k: v for k, v in s.items() if k in ("kind", "at", "ok", "error", "text")}
             | {"bad": [r for r in s.get("checks", []) if not r["ok"]]} for s in result.steps]
    return {**judged, "number": number, "message": result.message, "assumed": result.assumed, "unchecked": result.unchecked,
            "plan": result.plan, "code": result.code, "assembly": result.assembly, "steps": steps}


def run(llm, sandbox, tasks, repeat, folder, about, limit=MAX_TOKENS, say=print):
    """課題を順に解かせ、1 回ごとに書き残す。途中で止めても、そこまでの結果が残る。"""
    meter, records, broken, stopped = Meter(llm, limit), [], 0, ""
    folder.mkdir(parents=True)

    def save():
        total = {**about, "stopped": stopped, "tokens_used": meter.used, "tokens_estimated": meter.estimated, **summary(records)}
        write_json(folder / "summary.json", total)
        return total
    try:
        for number in range(1, repeat + 1):
            for task in tasks:
                if meter.full:
                    stopped = f"トークンの上限（{limit}）に達しました"
                elif broken >= ERRORS:
                    stopped = f"続けて {broken} 回使えませんでした: {records[-1]['message']}"
                if stopped:
                    return save()
                judged, result = solve(meter, sandbox, task)
                r = record(task, number, judged, result)
                records.append(r)
                with (folder / "records.jsonl").open("a", encoding="utf-8", newline="\n") as f:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
                broken = broken + 1 if r["status"] == "error" else 0
                mark = "エラー" if r["status"] == "error" else "合格" if r["passed"] else "黙って間違えた" if r["silent"] else "不合格"
                say(f"{task.id} {task.title}: {mark}（{r['status']}、AI {r['calls']} 回、{r['tokens']} トークン、{r['seconds']} 秒）")
                if not r["passed"]:
                    say(f"    {r['message'][:200]}")
                    for i in [i for i in r["items"] if not i["ok"]][:5]:
                        say(f"    {i['name']}: 期待 {i['want']}、実際 {i['got']}")
                save()
    except KeyboardInterrupt:
        stopped = "途中で止めました"
    return save()


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="bench.live", description="本物の AI に評価課題を解かせて採点する")
    ap.add_argument("tasks", nargs="*", help="課題の番号（E01 など）。無ければ、部品と編集の課題のうち、取り置きを除く全部")
    ap.add_argument("--repeat", type=int, default=1, help="全体を繰り返す回数（既定 1）")
    ap.add_argument("--max-tokens", type=int, default=MAX_TOKENS, help=f"入力と出力を足した、全体の上限（既定 {MAX_TOKENS}）")
    ap.add_argument("--data", help="設定のあるフォルダ（既定 data/）")
    ap.add_argument("--send", action="store_true", help="実際に AI へ送る（費用がかかる）")
    args = ap.parse_args(argv)
    if unknown := set(args.tasks) - set(BY_ID):
        ap.error("知らない課題です: " + ", ".join(sorted(unknown)))
    if args.repeat < 1 or args.max_tokens < 1:
        ap.error("--repeat と --max-tokens は 1 以上にしてください")
    tasks = [BY_ID[i] for i in dict.fromkeys(args.tasks)] or [t for t in TASKS if not t.holdout and t.kind != "machine"]
    try:
        settings = Settings(args.data)
    except (ValueError, OSError) as e:
        sys.exit(f"config error: {e}")
    config = settings.llm
    calls = args.repeat * sum((EDIT_BUDGET if t.base else AssemblyBudget() if t.kind == "machine" else Budget()).calls for t in tasks)
    print(f"接続先    {config.url}\nモデル    {config.model or '（未設定）'}\n"
          f"API キー  {({'saved': '画面で保存した物', 'config': 'config に書いた物', 'env': '環境変数', 'none': '無し'})[config.key_from]}\n"
          f"課題      {' '.join(t.id for t in tasks)}（{args.repeat} 回ずつ）\n"
          f"上限      {args.max_tokens} トークン、AI の呼び出し {calls} 回（どちらか先に達した方）", flush=True)
    if not config.ready:
        sys.exit("接続先とモデルを、config.json の llm か、画面の ⚙ 設定 →「AI との接続」で入れてください")
    if not args.send:
        print("まだ何も送っていません。この内容でよければ --send を付けてください")
        return
    now = datetime.now().astimezone()
    about = {"started": now.isoformat(timespec="seconds"), "rocky": __version__, "url": config.url, "model": config.model,
             "temperature": config.temperature, "method": "C", "prompt_version": prompt.VERSION, "tasks_version": TASKS_VERSION,
             "max_tokens": args.max_tokens, "repeat": args.repeat}
    folder = settings.data / "bench" / now.strftime("%Y%m%d-%H%M%S")
    sandbox = Sandbox(ROOT / "data" / "sandbox")
    try:
        sandbox.verify()  # 送ってから隔離が使えないと分かると、費用が無駄になる
        total = run(LLM(config), sandbox, tasks, args.repeat, folder, about, args.max_tokens, lambda s: print(s, flush=True))
    except SandboxError as e:
        sys.exit(str(e))
    finally:
        sandbox.close()
    rate = "—" if total["pass_rate"] is None else f"{total['pass_rate']:.0%}"
    print(f"\n合格率 {rate}（{total['runs']} 回）、黙って間違えた {total['silent']} 回、エラー {total['errors']} 回、"
          f"{total['tokens_used']} トークン{'（一部は見積もり）' if total['tokens_estimated'] else ''}\n記録 {folder}")
    if total["stopped"]:
        sys.exit("最後まで終わっていません: " + total["stopped"])


if __name__ == "__main__":
    main()
