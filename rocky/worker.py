"""形状ワーカー。標準入力から 1 行 1 件の JSON を受け、結果を 1 行で返す。

別プロセスにする理由: 形状カーネルは C++ で、落ちたり固まったりすることがある。サーバーを
道連れにせず、時間切れで止められるようにする。ここで動かすのは同梱の部品だけ（外から来た
コードを動かすための隔離ではない。docs/08-security/policy.md）。
"""

import json
import os
import sys
import traceback


def main():
    # カーネルが標準出力へ書く文が、返事に混ざらないようにする。
    reply = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
    os.dup2(2, 1)
    source = os.fdopen(os.dup(0), "r", encoding="utf-8")

    from . import shapes

    print(json.dumps({"ready": True}), file=reply, flush=True)
    for line in source:
        job = json.loads(line)
        try:
            answer = {"result": shapes.build(job["spec"], job["out"])}
        except Exception as e:  # 1 件の失敗でワーカーを止めない
            traceback.print_exc(file=sys.stderr)
            answer = {"error": f"形を作れませんでした: {e}"}
        print(json.dumps(answer, ensure_ascii=False), file=reply, flush=True)


if __name__ == "__main__":
    main()
