"""課題の入れ物と、比べ方。部品（tasks.py）と機構（machines.py）の両方で使う。"""

from dataclasses import dataclass, field

LENGTH = 0.01    # mm。寸法、径、位置、区間の端
VOLUME = 1e-5    # 割合
ANGLE = 0.01     # 度
TOOTH = 0.05     # mm。歯の厚さ。歯の面は曲線で近似されるため


@dataclass(frozen=True)
class Task:
    id: str
    kind: str                       # part 新しく作る / edit 今ある部品を直す / machine 動く機械と組立
    title: str
    request: str
    check: object = None            # 計測 → [(項目, 合否, 期待, 実際)]。None なら、断るのが正解
    probes: dict = field(default_factory=dict)
    base: str | None = None         # 直す元の課題
    holdout: bool = False           # 指示文を直すときには見ない
    count: int = 1                  # 部品の数
    many: int = 0                   # 離れた立体の集まりでもよい部品の数（玉軸受）
    look: object = None             # 機構だけ。Machine → {名前: (部品, 線か円)}。線と円は組立の座標


def show(value):
    if isinstance(value, (list, tuple)):
        return "(" + ", ".join(map(show, value)) + ")"
    return f"{value:.6g}" if isinstance(value, float) else str(value)


def close(want, got, tolerance):
    if isinstance(want, (list, tuple)):
        return isinstance(got, (list, tuple)) and len(want) == len(got) and all(close(a, b, tolerance) for a, b in zip(want, got))
    return abs(want - got) <= tolerance


def same(name, want, got, tolerance=LENGTH):
    return name, close(want, got, tolerance), show(want), show(got)
