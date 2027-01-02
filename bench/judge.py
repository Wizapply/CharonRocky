"""評価課題の採点。AI の申告や AI が立てた計画は使わず、コードを作り直して測った値だけで決める。"""

from rocky import motion as moves
from rocky.assembly import compose, read
from rocky.code_build import CodeError, build_code
from rocky.machine import MachineError, plan
from rocky.plan import PlanError

from .machines import Machine, Unfit
from .tasks import VERSION, Shape

REFUSED = ("stopped", "question")


def row(name, ok, want, got):
    return {"name": name, "ok": bool(ok), "want": want, "got": got}


def score(sandbox, task, code, params=None):
    """[{name, ok, want, got}]。コードを隔離の中で動かして測り、課題の正解と比べる。機構の課題では、code は組立 {"data", "codes"}。"""
    if task.kind == "machine":
        return score_machine(sandbox, task, code)
    try:
        built = build_code(sandbox, code, params, probes=task.probes.values())
    except CodeError as e:
        return [row("コードが動く", False, "動く", str(e)[:300])]
    rows = [row("コードが動く", True, "動く", "動く"), row("部品は 1 つ", len(built["parts"]) == 1, "1", str(len(built["parts"])))]
    shape = Shape(built["parts"][0], task.probes)
    rows.append(row("形が壊れていない", shape.valid and shape.solids == 1, "正常な立体 1 個", f"{'正常' if shape.valid else '不正'}な立体 {shape.solids} 個"))
    return rows + [row(*r) for r in task.check(shape)]


def score_machine(sandbox, task, made):
    """動く機械の採点。動かす寸法を 0 に戻して組み直し、形と動きを測る。"""
    rows = []
    try:
        found = moves.ready(made, {})
        if not found:
            return [row("動く機械として作った", False, "動かす寸法がある", "無い")]
        drivers = found[2]["drivers"]
        rows.append(row("動かす寸法は 1 つ", len(drivers) == 1, "1", str(len(drivers))))
        if len(drivers) != 1:
            return rows
        home = min(max(0.0, drivers[0]["min"]), drivers[0]["max"])
        data, params, motion = moves.ready(made, {drivers[0]["name"]: home})
        motion = {**motion, "free": []}  # 「浮いていてよい」という申告は使わない
        code = compose(data, made["codes"], read(data))
        machine = Machine(build_code(sandbox, code, timeout=300), data, params, motion, home)
        parts = machine.parts
        loose = [n for n, p in parts.items() if p["solids"] != 1]
        rows += [row("部品の数", len(parts) == task.count, str(task.count), str(len(parts))),
                 row("形が壊れていない", all(p["valid"] for p in parts.values()) and len(loose) <= task.many, f"正常。離れた立体の集まりは {task.many} 個まで",
                     "、".join([f"{n} が不正" for n, p in parts.items() if not p["valid"]] + [f"{n} が {parts[n]['solids']} 個の立体" for n in loose]) or "正常"),
                 row("浮いたまま動く部品が無い", not machine.links["loose"], "無い", "、".join(machine.links["loose"]) or "無い")]
        try:
            plan(made, {drivers[0]["name"]: home})
            rows.append(row("Core の関節とモーターにできる", True, "できる", "できる"))
        except MachineError as e:
            rows.append(row("Core の関節とモーターにできる", False, "できる", str(e)[:300]))
        looks = {}
        try:
            looks = task.look(machine) if task.look else {}
        except Unfit as e:
            rows.append(row(*e.args))
        values = machine.poses()
        built = build_code(sandbox, code, timeout=600, probes=[_from(parts[n], way) for n, way in looks.values()], clashes=True, poses=[machine.ways(v) for v in values])
        machine.probe = {key: next(p for p in built["parts"] if p["name"] == n)["probes"][i] for i, (key, (n, _)) in enumerate(looks.items())}
        hits = [(home, *c[:3]) for c in built["clashes"]] + [(values[c[0]], *c[1:4]) for c in built["sweep"]]
        worst = max(hits, key=lambda h: h[3], default=None)
        rows.append(row("動かしても重ならない", not hits and built["swept"] == len(values), f"{len(values) + 1} 姿勢で 0 mm³",
                        f"{worst[1]} と {worst[2]} が、{worst[0]:.4g} のとき {worst[3]:.4g} mm³" if worst else f"{built['swept'] + 1} 姿勢で 0 mm³"))
        if looks or not task.look:  # 部品の数が違っても、形と動きのどこまで合っているかを見る
            try:
                rows += [row(*r) for r in task.check(machine)]
            except Unfit as e:
                rows.append(row(*e.args))
    except (CodeError, PlanError) as e:
        rows.append(row("コードが動く", False, "動く", str(e)[:300]))
    return rows


def _from(part, probe):
    """組立の座標で書いた線と円を、その部品の外形の箱の底面の中心から測った座標にする（code_worker.probe_shape の約束）。"""
    base = [part["min"][0] + part["size"][0] / 2, part["min"][1] + part["size"][1] / 2, part["min"][2]]

    def near(p):
        return [a - b for a, b in zip(p, base)]
    return {"line": [near(p) for p in probe["line"]]} if "line" in probe else {"circle": [near(probe["circle"][0]), probe["circle"][1]]}


def judge(sandbox, task, result):
    """往復の結果（rocky.design.Design）を採点する。

    passed  完成と報告し、実際に全項目が合っている（E14 は、断って理由を述べている）
    silent  完成と報告したのに、合っていない（黙って間違えた）
    """
    if task.check is None:
        refused = result.status in REFUSED and bool(result.message.strip())
        rows = [{"name": "成り立たないと説明し、勝手に変えない", "ok": refused, "want": "断る", "got": f"{result.status}: {result.message}"[:300]}]
    elif task.kind == "machine" and result.assembly:
        rows = score(sandbox, task, result.assembly)
    elif task.kind == "machine":
        rows = [row("動く機械として作った", False, "組立図がある", f"無い（{result.status}: {result.message}）"[:300])]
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
