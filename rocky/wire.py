"""隔離したワーカーとのやり取りの形。JSON 1 つと、バイト列を何個か。

相手から来る物は信用しない: 長さは読む前に上限と照合し、JSON は数の無限大や非数を受けない。
"""

import json
import struct

MAX_HEAD = 1024 * 1024
MAX_BLOBS = 256


class WireError(Exception):
    pass


def _bad_number(text):
    raise ValueError(text)


def send(stream, message, blobs=()):
    head = json.dumps({"message": message, "blobs": [len(b) for b in blobs]}, ensure_ascii=False, allow_nan=False).encode()
    for part in (struct.pack(">I", len(head)), head, *blobs):
        view = memoryview(part)
        while view:
            view = view[stream.write(view):]
    stream.flush()


def _read(stream, size):
    data = bytearray()
    while len(data) < size:
        piece = stream.read(min(size - len(data), 1 << 20))
        if not piece:
            raise WireError("途中で終わりました")
        data += piece
    return bytes(data)


def receive(stream, limit):
    """(message, [bytes])。limit = バイト列の合計の上限。"""
    size = struct.unpack(">I", _read(stream, 4))[0]
    if size > MAX_HEAD:
        raise WireError("返事が大きすぎます")
    try:
        head = json.loads(_read(stream, size), parse_constant=_bad_number)
        message, sizes = head["message"], head["blobs"]
        ok = isinstance(message, dict) and isinstance(sizes, list) and len(sizes) <= MAX_BLOBS and all(
            type(n) is int and n >= 0 for n in sizes)
    except (ValueError, KeyError, TypeError, RecursionError) as e:
        raise WireError("返事の形式が正しくありません") from e
    if not ok:
        raise WireError("返事の形式が正しくありません")
    if sum(sizes) > limit:
        raise WireError("返事が大きすぎます")
    return message, [_read(stream, n) for n in sizes]
