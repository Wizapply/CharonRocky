"""評価課題の採点。AI の申告や AI が立てた計画は使わず、コードを作り直して測った値だけで決める。"""

from rocky.code_build import CodeError, build_code

from .tasks import VERSION, Shape

REFUSED = ("stopped", "question")


def score(sandbox, task, code, params=None):
    """[{name, ok, want, got}]。コードを隔離の中で動かして測り、課題の正解と比べる。"""
    def row(name, ok, want, got):
        return {"name": name, "ok": bool(ok), "want": want, "got": got}
    try:
        built = build_code(sandbox, code, params, probes=task.probes.values())
    except CodeError as e:
        return [row("コードが動く", False, "動く", str(e)[:300])]
    rows = [row("コードが動く", True, "動く", "動く"), row("部品は 1 つ", len(built["parts"]) == 1, "1", str(len(built["parts"])))]
    shape = Shape(built["parts"][0], task.probes)
    rows.append(row("形が壊れていない", shape.valid and shape.solids == 1, "正常な立体 1 個", f"{'正常' if shape.valid else '不正'}な立体 {shape.solids} 個"))
    return rows + [row(*r) for r in task.check(shape)]


def judge(sandbox, task, result):
    """往復の結果（rocky.design.Design）を採点する。

    passed  完成と報告し、実際に全項目が合っている（E14 は、断って理由を述べている）
    silent  完成と報告したのに、合っていない（黙って間違えた）
    """
    if task.check is None:
        refused = result.status in REFUSED and bool(result.message.strip())
        rows = [{"name": "成り立たないと説明し、勝手に変えない", "ok": refused, "want": "断る", "got": f"{result.status}: {result.message}"[:300]}]
    elif result.code is None:
        rows = [{"name": "コードが動く", "ok": False, "want": "動く", "got": f"コードがない（{result.status}: {result.message}）"[:300]}]
    else:
        rows = score(sandbox, task, result.code, result.plan["params"] if result.plan else None)
    right, done = all(r["ok"] for r in rows), result.status == "done"
    return {"task": task.id, "tasks_version": VERSION, "status": result.status, "passed": right and (done or task.check is None),
            "silent": done and not right, "items": rows, "calls": result.calls, "builds": result.builds,
            "tokens": result.tokens, "seconds": round(result.seconds, 1)}


def summary(records):
    """何回分かの採点をまとめる。error（AI や隔離が使えなかった回）は、設計力ではないので分けて数える。"""
    broken = [r for r in records if r["status"] == "error"]
    records = [r for r in records if r["status"] != "error"]
    items = [i for r in records for i in r["items"]]

    def rate(part, whole):
        return round(part / whole, 4) if whole else None

    def mean(key):
        return round(sum(r[key] for r in records) / len(records), 2) if records else None
    by_task = {t: [r["passed"] for r in records if r["task"] == t] for t in sorted({r["task"] for r in records})}
    return {"runs": len(records), "errors": len(broken), "pass_rate": rate(sum(r["passed"] for r in records), len(records)),
            "item_rate": rate(sum(i["ok"] for i in items), len(items)), "silent": sum(r["silent"] for r in records),
            "silent_rate": rate(sum(r["silent"] for r in records), len(records)),
            "by_task": {t: f"{sum(p)}/{len(p)}" for t, p in by_task.items()},
            "calls": mean("calls"), "builds": mean("builds"), "tokens": mean("tokens"), "seconds": mean("seconds")}
