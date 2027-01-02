"""依頼に付けた写真やスケッチ。画面が JPEG に縮めて送ってくる物を検査し、AI へ渡す形にする。

写真には、撮った場所や機種などの情報が入っていることがある。画面で描き直した時点で消えるが、ここでも必ず落とす。
保存はしない（メモリの中だけ）。
"""

import base64
import binascii

MAX_IMAGES = 4
MAX_BYTES = 3 * 1024 * 1024  # 1 枚
_HEAD = "data:image/jpeg;base64,"


def strip(data):
    """JPEG から、絵に要らない情報（撮影場所、コメントなど）を除く。JPEG でなければ ValueError。"""
    bad = ValueError("画像を読めません。JPEG か PNG の写真を選んでください")
    if data[:2] != b"\xff\xd8" or not data.rstrip(b"\0").endswith(b"\xff\xd9"):
        raise bad
    out, at = bytearray(data[:2]), 2
    while at + 4 <= len(data):
        if data[at] != 0xFF:
            raise bad
        kind, size = data[at + 1], int.from_bytes(data[at + 2:at + 4], "big")
        if size < 2 or at + 2 + size > len(data):
            raise bad
        if kind == 0xDA:  # ここから先は絵の中身
            return bytes(out + data[at:])
        if not (0xE1 <= kind <= 0xEF or kind == 0xFE):  # APP1〜15 とコメント
            out += data[at:at + 2 + size]
        at += 2 + size
    raise bad


def read_images(data):
    """["data:image/jpeg;base64,…"] を検査して、情報を落とした同じ形の一覧にする。だめなら ValueError。"""
    if not isinstance(data, list) or len(data) > MAX_IMAGES:
        raise ValueError(f"画像は {MAX_IMAGES} 枚までです")
    done = []
    for text in data:
        if not isinstance(text, str) or not text.startswith(_HEAD):
            raise ValueError("画像の形式が正しくありません")
        try:
            raw = base64.b64decode(text[len(_HEAD):], validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("画像の形式が正しくありません") from None
        if len(raw) > MAX_BYTES:
            raise ValueError("画像が大きすぎます")
        done.append(_HEAD + base64.b64encode(strip(raw)).decode())
    return done


def with_images(text, images):
    """messages の content。画像が無ければ、ただの文のまま（画像を知らない提供元でも動く）。"""
    return [{"type": "text", "text": text}, *({"type": "image_url", "image_url": {"url": i}} for i in images)] if images else text
