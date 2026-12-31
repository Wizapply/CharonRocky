"""採点の試し。正しいコードが満点になり、間違えたコードが必ず落ちるかを見る。AI は使わない。

    python -m bench          全部
    python -m bench E02 E08  選んだ課題だけ
"""

import sys

from rocky.config import ROOT
from rocky.sandbox import Sandbox, SandboxError

from .answers import RIGHT, WRONG, spoil
from .judge import score
from .tasks import BY_ID, TASKS


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    if unknown := set(sys.argv[1:]) - set(BY_ID):
        sys.exit("知らない課題です: " + ", ".join(sorted(unknown)))
    sandbox, failed = Sandbox(ROOT / "data" / "sandbox"), 0
    try:
        for task in [BY_ID[i] for i in sys.argv[1:]] or TASKS:
            if task.check is None:
                print(f"{task.id} {task.title}: 断るのが正解。形は採点しない")
                continue
            print(f"{task.id} {task.title}")
            for i, code in enumerate(RIGHT[task.id], 1):
                bad = [r for r in score(sandbox, task, code) if not r["ok"]]
                failed += bool(bad)
                print(f"  {'NG' if bad else 'OK'} 正解 {i}" + "".join(f"\n       {r['name']}: 期待 {r['want']} 実際 {r['got']}" for r in bad))
            for name, changes, expected in WRONG[task.id]:
                bad = {r["name"] for r in score(sandbox, task, spoil(RIGHT[task.id][0], changes)) if not r["ok"]}
                failed += not expected <= bad
                print(f"  {'OK' if expected <= bad else 'NG 見逃した'} 間違い「{name}」→ " + "、".join(sorted(bad)))
    except SandboxError as e:
        sys.exit(str(e))
    finally:
        sandbox.close()
    print("採点は正しく働いています" if not failed else f"採点がおかしい所が {failed} か所あります")
    sys.exit(bool(failed))


if __name__ == "__main__":
    main()
