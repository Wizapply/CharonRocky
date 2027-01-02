"""取り込んだ形（STEP から読んだ BREP）の置き場。図面の命令には中身の sha256 だけを書き、中身はここから隔離へ渡す。

メモリだけに置く。保存した版には import_<sha>.brep として入り、開くと、ここへ戻る（asset.py）。
"""

import hashlib
import re
import threading
from collections import OrderedDict

MAX_KEEP = 400 * 1024 * 1024  # これを超えたら、長く使っていない物から忘れる
_SHA = re.compile(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")
_kept = OrderedDict()
_lock = threading.Lock()


def put(data):
    sha = hashlib.sha256(data).hexdigest()
    with _lock:
        _kept[sha] = data
        _kept.move_to_end(sha)
        size = sum(map(len, _kept.values()))
        while size > MAX_KEEP and len(_kept) > 1:
            size -= len(_kept.popitem(last=False)[1])
    return sha


def used(text, sent=()):
    """コードか命令の文に出てくる、取り込んだ形 {sha: BREP}。sent にある物は除く。"""
    found = {}
    with _lock:
        for sha in dict.fromkeys(_SHA.findall(text)):
            if sha in _kept and sha not in sent:
                _kept.move_to_end(sha)
                found[sha] = _kept[sha]
    return found
