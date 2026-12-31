"""課題 1 つを AI に解かせて採点する。どの AI かは知らない（rocky.design と同じ llm を渡す）。"""

from rocky.design import Base, design

from .judge import judge

# 編集の課題で渡す、元の部品。E01、E04、E06 の依頼どおりにできている物。
BASES = {
    "E01": Base("""PARAMS = {"width": 100.0, "depth": 60.0, "thickness": 10.0, "margin": 10.0, "hole_d": 6.0, "corner_r": 5.0}

def build(p):
    plate = Box(p["width"], p["depth"], p["thickness"])
    corners = plate.edges().filter_by(Axis.Z)
    expect(len(corners) == 4, "縦の辺は 4 本")
    plate = fillet(corners, p["corner_r"])
    holes = GridLocations(p["width"] - 2 * p["margin"], p["depth"] - 2 * p["margin"], 2, 2)
    plate -= holes * Cylinder(p["hole_d"] / 2, p["thickness"] * 3)
    return {"parts": {"plate": plate}}
""", material="aluminium"),
    "E04": Base("""PARAMS = {"outer_d": 120.0, "thickness": 12.0, "bore_d": 40.0, "pitch_d": 90.0, "bolt_d": 9.0, "bolt_count": 6}

def build(p):
    flange = Cylinder(p["outer_d"] / 2, p["thickness"]) - Cylinder(p["bore_d"] / 2, p["thickness"] * 3)
    flange -= PolarLocations(p["pitch_d"] / 2, int(p["bolt_count"])) * Cylinder(p["bolt_d"] / 2, p["thickness"] * 3)
    return {"parts": {"flange": flange}}
"""),
    "E06": Base("""PARAMS = {"width": 80.0, "depth": 60.0, "height": 40.0, "wall": 2.0}

def build(p):
    up = (Align.CENTER, Align.CENTER, Align.MIN)
    inside = Box(p["width"] - 2 * p["wall"], p["depth"] - 2 * p["wall"], p["height"], align=up)
    return {"parts": {"box": Box(p["width"], p["depth"], p["height"], align=up) - Pos(0, 0, p["wall"]) * inside}}
""", material="abs"),
}


def solve(llm, sandbox, task, budget=None):
    """(採点, 往復の結果)。"""
    result = design(llm, sandbox, task.request, budget, base=BASES[task.base] if task.base else None)
    return judge(sandbox, task, result), result
