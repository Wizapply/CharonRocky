"""AI が作った部品を、保存と Core への配置に使う形にまとめる（ADR-006、docs/04-cad/document.md）。

版のフォルダの中身。正本は part.py と plan.json で、ほかはそこから作った物。
  part.py         形のコード。手で加えた編集も入り、これだけで形を作れる（動かすのは隔離の中だけ）
  edits.json、base.py  手で加えた編集の一覧と、その前のコード（編集があるときだけ）
  import_<印>.brep  STEP から取り込んだ形。part.py は、印（中身の sha256）でこれを指す
  plan.json       AI が先に決めた寸法と期待値（式のまま）
  assembly.json   組立図と、部品ごとのコード（部品の多い機械だけ）
  build.json      今の寸法、計測値、検査の結果、依頼文
  part.glb / .step、part2.glb / .step …  部品ごと。.glb の原点は凸包の重心で、もとの位置は build.json の origin
"""

import copy
import hashlib
import io
import json
import struct
import zipfile
from dataclasses import dataclass, field

from . import imports
from .design import Base
from .drawing import compose

KIND = "ai"  # build["spec"]["part"]。同梱の部品（catalog.py）と区別する


def part_file(index, kind):
    return f"part{index + 1 if index else ''}.{kind}"


def parts_of(build):
    """Core へ渡す物の一覧。同梱の部品は 1 個で、位置のずれは無い。"""
    return build["parts"] if build.get("spec", {}).get("part") == KIND else [{"name": "", "origin": [0, 0, 0], **build}]


def recenter(data):
    """(原点を凸包の重心へ移した .glb, {"origin", "bottom", "radius"})。単位は m、Y が上。

    data は隔離の中で作られた物なので、数と範囲を確かめてから使う。
    """
    import numpy as np  # 読み込みに時間がかかるので、保存するときだけ

    from .hull import hull_center
    try:
        size = struct.unpack_from("<I", data, 12)[0]
        doc, start = json.loads(data[20:20 + size]), 20 + size + 8
        accessor = doc["accessors"][0]
        count, offset = accessor["count"], start + doc["bufferViews"][0]["byteOffset"]
        if type(count) is not int or type(offset) is not int or count < 4 or offset < start:
            raise ValueError("count")
        points = np.frombuffer(data, "<f4", count * 3, offset).reshape(-1, 3).astype(float)
        if not np.isfinite(points).all():
            raise ValueError("nan")
        origin = hull_center(points)
    except Exception as e:  # scipy は、平らな形などで独自の例外を出す
        raise ValueError("この形は保存できません（立体として扱えません）") from e
    moved = (points - origin).astype("<f4")
    low, high = moved.min(axis=0), moved.max(axis=0)
    accessor["min"], accessor["max"] = low.tolist(), high.tolist()
    head = json.dumps(doc, separators=(",", ":")).encode()
    head += b" " * (-len(head) % 4)
    rest = bytearray(data[start - 8:])
    rest[offset - start + 8:offset - start + 8 + moved.nbytes] = moved.tobytes()
    out = struct.pack("<4sII", b"glTF", 2, 20 + len(head) + len(rest)) + struct.pack("<I4s", len(head), b"JSON") + head + rest
    return bytes(out), {"origin": [float(v) for v in origin], "bottom": float(-low[1]), "radius": float((high - low).max() / 2)}


def halve(data, origin, at, axis):
    """.glb を、at を通り axis に垂直な面で 2 つに分ける。[(.glb, recenter と同じ物と "share"（表面積の割合）)]。下（axis の手前）が先。

    Core で伸び縮みするばねに使う。切り口はふさがない。at は図面の座標 (m、Y が上)、origin は data の原点の、図面での位置。
    """
    import numpy as np

    size = struct.unpack_from("<I", data, 12)[0]
    doc, start = json.loads(data[20:20 + size]), 20 + size + 8
    points, normals, index = (np.frombuffer(data, kind, count * doc["accessors"][k]["count"], start + doc["bufferViews"][k]["byteOffset"]).reshape(-1, 3)
                              for k, (kind, count) in enumerate((("<f4", 3), ("<f4", 3), ("<u4", 1))))
    corners = points[index].astype(float) + origin
    upper, areas = (corners.mean(axis=1) - at) @ axis > 0, np.linalg.norm(np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]), axis=1)
    out = []
    for side in (~upper, upper):
        used, fresh = np.unique(index[side], return_inverse=True)
        blobs = [(points[used] + origin).astype("<f4").tobytes(), normals[used].tobytes(), fresh.astype("<u4").tobytes()]
        new, offset = json.loads(json.dumps(doc)), 0
        for k, (blob, count) in enumerate(zip(blobs, (len(used), len(used), fresh.size))):
            new["bufferViews"][k] |= {"byteOffset": offset, "byteLength": len(blob)}
            new["accessors"][k]["count"] = count
            offset += len(blob)
        new["buffers"][0]["byteLength"] = offset
        head = json.dumps(new, separators=(",", ":")).encode()
        head += b" " * (-len(head) % 4)
        glb = struct.pack("<4sII", b"glTF", 2, 28 + len(head) + offset) + struct.pack("<I4s", len(head), b"JSON") + head + struct.pack("<I4s", offset, b"BIN\0") + b"".join(blobs)
        moved, place = recenter(glb)
        out.append((moved, {**place, "share": float(areas[side].sum() / areas.sum())}))
    return out


@dataclass
class Source:
    """設計の正本。code が空なら、何もない所から edits だけで作った物。"""
    title: str = "新しい図面"
    code: str = ""                  # もとの形のコード（手で加えた編集を含まない）
    params: dict = field(default_factory=dict)
    material: str = "steel"
    edits: list = field(default_factory=list)   # その後に重ねる、画面での編集（solid.py）
    sources: dict = field(default_factory=dict)
    labels: dict = field(default_factory=dict)
    unchecked: list = field(default_factory=list)
    checks: list = field(default_factory=list)
    raw_plan: dict | None = None
    assembly: dict | None = None
    request: str = ""
    model: str = ""
    home: str = ""                  # もとにした、保存した設計の名前

    def base(self):
        """AI に直させるときに渡す物。何もなければ None。"""
        if self.assembly:
            data = copy.deepcopy(self.assembly["data"])
            for name, value in self.params.items():
                data["params"][name]["value"] = value
            return Base(self.code, self.params, self.material, self.labels, {"data": data, "codes": self.assembly["codes"]}, self.edits, self)
        code = compose(self.code, self.edits)
        return Base(code, self.params, self.material, self.labels, origin=self) if code else None


def of_result(result, request, model):
    """往復の結果（design.Design）から。"""
    plan = result.plan
    return Source(plan["title"], result.code, plan["params"], plan["material"], result.edits, plan["sources"], plan.get("labels", {}),
                  plan["unchecked"], result.checks, result.raw_plan, result.assembly, request, model)


def of_folder(folder, build, name):
    """保存した版から。"""
    def read(file):
        path = folder / file
        return path.read_text("utf-8") if path.is_file() else None
    for path in folder.glob("import_*.brep"):
        imports.put(path.read_bytes())
    edits, assembly, plan = (json.loads(t) if (t := read(f)) else None for f in ("edits.json", "assembly.json", "plan.json"))
    code = read("base.py")
    return Source(build["title"], read("part.py") if code is None else code, build["spec"]["params"], build["spec"]["material"], edits or [],
                  build["sources"], build.get("labels", {}), build["unchecked"], build["checks"], plan, assembly, build["request"], build["model"], name)


def pack(source, built, versions):
    """(build.json の中身, {ファイル名: バイト列})。built は、source を作って測った物。"""
    files, parts = {}, []
    for i, p in enumerate(built["parts"]):
        glb, place = recenter(p["glb"])
        files[part_file(i, "glb")], files[part_file(i, "step")] = glb, p["step"]
        parts.append({"name": p["name"], "material": p["material"], "size": p["size"], "min": p["min"], "volume": p["volume"], "mass": p["mass"],
                      "triangles": p["triangles"], "solids": p["solids"], "sha": hashlib.sha256(glb).hexdigest(), **place})
    whole = compose(source.code, source.edits)
    files["part.py"] = whole.encode()
    files |= {f"import_{sha}.brep": data for sha, data in imports.used(whole).items()}
    if source.edits:
        files["edits.json"] = json.dumps(source.edits, ensure_ascii=False, indent=1).encode()
        files["base.py"] = source.code.encode()
    for name, value in (("plan.json", source.raw_plan), ("assembly.json", source.assembly)):
        if value:
            files[name] = json.dumps(value, ensure_ascii=False, indent=2).encode()
    key = json.dumps([whole, source.params, source.material, versions], sort_keys=True)
    return {"key": hashlib.sha256(key.encode()).hexdigest()[:24],
            "sha": parts[0]["sha"] if len(parts) == 1 else hashlib.sha256("".join(p["sha"] for p in parts).encode()).hexdigest(),
            "spec": {"part": KIND, "material": source.material, "params": source.params}, "title": source.title, "labels": source.labels,
            "sources": source.sources, "unchecked": source.unchecked, "request": source.request, "model": source.model, "versions": versions,
            "parts": parts, "blocks": built["blocks"], "groups": built["groups"], "checks": source.checks, "ok": True}, files


def steps_zip(named):
    """[(名前, STEP)] を 1 つの ZIP に。"""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in named:
            z.writestr(name, data)
    return out.getvalue()
