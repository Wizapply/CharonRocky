"""機構と組立（E15〜E21）の採点の試し用。正しい組立と、わざと間違えた組立。AI には見せない。

形式は answers.py と同じ。組立は {"data": 組立図, "codes": {部品: コード}} で、間違いは文字の置き換えで作る。
"""

UP = "(Align.CENTER, Align.CENTER, Align.MIN)"


def unit(name, code, *places, material="steel", many=False):
    """places は (名前, at, rot)。採点は枠（box）と説明を見ないので、形だけ整える。"""
    return {"name": name, "title": name, "material": material, "spec": "採点の試し用。形はコードが正本で、この説明は使わない。", "box": [[-1, 1]] * 3, "many": many,
            "place": [{"name": n, "at": list(at), "rot": list(rot)} for n, at, rot in places]}, "def make(p):\n" + "".join(f"    {line}\n" for line in code.strip().splitlines())


def machine(param, start, low, high, loop, *units):
    return {"data": {"title": "試し", "origin": "原点", "params": {param: {"value": start, "source": "assumed"}}, "units": [u for u, _ in units], "contacts": [],
                     "motion": {"drivers": [{"param": param, "title": param, "min": low, "max": high, "loop": loop}]}}, "codes": {u["name"]: code for u, code in units}}


HOME = (0, 0, 0)

# 原点は蝶番の軸、Z は扉の下の端
def door(turn, *given):
    return machine("a", *given, False, unit("frame", """
body = Pos(200, 22, 300) * (Box(486, 20, 686) - Box(406, 60, 606))
for z in (260, 340):
    body += Pos(0, 0, z) * Cylinder(9, 36) + Pos(-8, 7, z) * Box(8, 14, 36)
return body - Pos(0, 0, 300) * Cylinder(5.2, 200)
""", ("frame", HOME, HOME)), unit("door", """
body = Pos(200, 22, 300) * Box(400, 20, 600) + Pos(0, 0, 300) * Cylinder(9, 36) + Pos(8, 7, 300) * Box(8, 14, 36)
return body - Pos(0, 0, 300) * Cylinder(5.2, 100)
""", ("door", HOME, (0, 0, turn))), unit("pin", "return Pos(0, 0, 300) * Cylinder(5, 120)", ("pin", HOME, HOME)))


E15 = door("-a", 30, 0, 110)

E16 = machine("s", 0, 0, 300, False, unit("case", """
low = (Align.MIN, Align.MIN, Align.MIN)
return Box(400, 450, 150, align=low) - Pos(10, -10, 10) * Box(380, 450, 130, align=low)
""", ("case", HOME, HOME)), unit("drawer", """
low = (Align.MIN, Align.MIN, Align.MIN)
return Box(376, 435, 120, align=low) - Pos(8, 8, 8) * Box(360, 419, 200, align=low)
""", ("drawer", (12, "-s", 10), HOME)))

WHEELS = [(f"wheel_{i}", (f"{x} + s", y, 50), (0, "degrees(s/50)", 0)) for i, (x, y) in enumerate(((-150, -120), (-150, 120), (150, -120), (150, 120)), 1)]
E17 = machine("s", 100, 0, 500, False, unit("body", """
body = Pos(0, 0, 50) * Box(400, 200, 20)
for x in (-150, 150):
    for y in (-116, 116):
        body += Pos(x, y, 50) * Rot(90, 0, 0) * Cylinder(6, 40)
return body
""", ("body", ("s", 0, 0), HOME)), unit("wheel", "return Rot(90, 0, 0) * (Cylinder(50, 20) - Cylinder(6.2, 60))", *WHEELS))

E18 = machine("a", 0, 0, 1080, True, unit("base", f"""
return Pos(40, 0, -10) * Box(140, 60, 5) + Pos(0, 0, -10) * Cylinder(5, 20, align={UP}) + Pos(80, 0, -10) * Cylinder(5, 20, align={UP})
""", ("base", HOME, HOME)), unit("small", "return SpurGear(module=2, tooth_count=20, pressure_angle=20, thickness=10) - Cylinder(5.2, 50)", ("small", HOME, (0, 0, "a"))),
    unit("big", "return SpurGear(module=2, tooth_count=60, pressure_angle=20, thickness=10) - Cylinder(5.2, 50)", ("big", (80, 0, 0), (0, 0, "3 - a/3"))))

# 台の軸は (0, 0) と (100, 0)。クランク 30、連結棒 90、揺れ腕 70。向きは余弦定理
S, C = "sin(radians(a))", "cos(radians(a))"
FF, LEAN = f"(10900 - 6000*{C})", f"degrees(atan(30*{S}/(100 - 30*{C})))"
BAR = "extrude(Pos({0}/2, 0, {1}) * SlotCenterToCenter({0}, 12), 4)"
E19 = machine("a", 40, 0, 360, True, unit("base", f"""
return Pos(50, 0, -5) * Box(140, 30, 8) + Pos(0, 0, -2) * Cylinder(3, 7.5, align={UP}) + Pos(100, 0, -2) * Cylinder(3, 7.5, align={UP})
""", ("base", HOME, HOME)), unit("crank", f"return {BAR.format(30, 1)} - Cylinder(3.2, 50) + Pos(30, 0, 2) * Cylinder(3, 9, align={UP})", ("crank", HOME, (0, 0, "a"))),
    unit("rod", f"return {BAR.format(90, 6)} - Cylinder(3.2, 50) - Pos(90, 0, 0) * Cylinder(3.2, 50)", ("rod", (f"30*{C}", f"30*{S}", 0), (0, 0, f"degrees(acos(({FF} + 3200)/(180*sqrt({FF})))) - {LEAN}"))),
    unit("rocker", f"return {BAR.format(70, 1)} - Cylinder(3.2, 50) + Pos(70, 0, 2) * Cylinder(3, 9, align={UP})", ("rocker", (100, 0, 0), (0, 0, f"180 - {LEAN} - degrees(acos(({FF} - 3200)/(140*sqrt({FF}))))"))))

# 外側の下の軸 (sqrt(300² - s²), s) から、車体側の上の軸 (80, 200) を見た長さと向き
OUT = "sqrt(90000 - s**2)"
GG, TILT = f"(({OUT} - 80)**2 + (200 - s)**2)", f"degrees(atan((200 - s)/({OUT} - 80)))"
LEAN_K = f"90 - {TILT} - degrees(acos(({GG} + 400)/(2*sqrt(40400)*sqrt({GG})))) - degrees(atan(0.1))"
ARM = "Pos(-10, {0}/2, 0) * (Box(10, {0}, 24) + Pos(0, -{0}/2, 0) * Rot(0, 90, 0) * Cylinder(12, 10) + Pos(0, {0}/2, 0) * Rot(0, 90, 0) * Cylinder(12, 10)) - Rot(0, 90, 0) * Cylinder(6.2, 90) - Pos(0, {0}, 0) * Rot(0, 90, 0) * Cylinder(6.2, 90)"
E20 = machine("s", 10, -50, 50, False, unit("base", """
body = Pos(-25, 40, 100) * Box(10, 110, 230)
for y, z in ((0, 0), (80, 200)):
    body += Pos(-14, y, z) * Rot(0, 90, 0) * Cylinder(6, 20)
return body
""", ("base", HOME, HOME)), unit("lower", "return " + ARM.format(300), ("lower", HOME, ("degrees(asin(s/300))", 0, 0))),
    unit("upper", "return " + ARM.format(200), ("upper", (0, 80, 200), (f"degrees(acos(({GG} - 400)/(400*sqrt({GG})))) - {TILT}", 0, 0))), unit("knuckle", """
body = Pos(5, -10, 100) * Rot(degrees(atan(0.1)), 0, 0) * Box(10, 20, 220) + Pos(5, 12, 100) * Box(10, 36, 20)
for y, z in ((0, 0), (-20, 200)):
    body += Pos(-5, y, z) * Rot(0, 90, 0) * Cylinder(6, 20)
return body
""".replace("degrees(atan(0.1))", "math.degrees(math.atan(0.1))"), ("knuckle", (0, OUT, "s"), (LEAN_K, 0, 0))),
    unit("wheel", "return Pos(0, 80, 100) * Rot(90, 0, 0) * Cylinder(200, 100)", ("wheel", (0, OUT, "s"), (LEAN_K, 0, 0)), material="rubber"))

SPOTS = [(x, y) for x in (-30, 30) for y in (-20, 20)]
E21 = machine("a", 0, 0, 360, True, unit("lower", "return Box(80, 60, 10) - GridLocations(60, 40, 2, 2) * Cylinder(3.3, 50) - Cylinder(6, 50)", ("lower", (0, 0, 5), HOME)),
              unit("upper", f"return Box(80, 60, 10) - GridLocations(60, 40, 2, 2) * Cylinder(3.3, 50) - Cylinder(6, 50) - Pos(0, 0, -2) * Cylinder(11, 50, align={UP})", ("upper", (0, 0, 15), HOME)),
              unit("bearing", "return SingleRowDeepGrooveBallBearing('M8-22-7', 'SKT')", ("bearing", (0, 0, 13), HOME), many=True),
              unit("shaft", "return Cylinder(4, 60)", ("shaft", (0, 0, 20), (0, 0, "a"))),
              unit("bolt", "return SocketHeadCapScrew('M6-1', 30, 'iso4762')", *((f"bolt_{i}", (x, y, 20), HOME) for i, (x, y) in enumerate(SPOTS, 1))),
              unit("nut", "return HexNut('M6-1', 'iso4032')", *((f"nut_{i}", (x, y, -5.2), HOME) for i, (x, y) in enumerate(SPOTS, 1))))


def put_elsewhere(made, x, y, z):
    """全体を別の場所に置いた、同じ機械。"""
    places = [{**u, "place": [{**p, "at": [f"{a} + {d}" for a, d in zip(p["at"], (x, y, z))]} for p in u["place"]]} for u in made["data"]["units"]]
    return {"data": {**made["data"], "units": places}, "codes": made["codes"]}


RIGHT = {"E15": [E15, put_elsewhere(door("a", -30, -110, 0), 70, -30, 15)], "E16": [E16, put_elsewhere(E16, -200, -225, 0)], "E17": [E17, put_elsewhere(E17, 5, 6, 7)], "E18": [E18, put_elsewhere(E18, -40, 9, 5)],
         "E19": [E19, put_elsewhere(E19, 11, 12, 13)], "E20": [E20, put_elsewhere(E20, 3, 400, 150)], "E21": [E21, put_elsewhere(E21, 40, 30, 10)]}

MESH, OPEN = "動かしても重ならない", "開く向きと角度（手前へ 110 度まで）"
WRONG = {
    "E15": [("奥へ開く", {'"-a"': '"a"'}, {OPEN, MESH}),
            ("90 度までしか開かない", {'"max": 110': '"max": 90'}, {OPEN}),
            ("枠とのすき間が 1 mm", {"Box(406, 60, 606)": "Box(402, 60, 602)"}, {"枠の幅と、左右のすき間", "枠の高さと、上下のすき間"}),
            ("軸の中心が扉の面から 10 mm", {"Pos(200, 22, 300)": "Pos(200, 20, 300)"}, {"扉の厚さと、軸の位置（Y）"}),
            ("軸と違う所を中心に回る", {'"name": "door", "at": [0, 0, 0]': '"name": "door", "at": ["-10*sin(radians(a))", "10 - 10*cos(radians(a))", 0]'}, {"軸が穴に通っている"}),
            ("蝶番の軸が無い", {"Cylinder(5, 120)": "Box(3, 3, 120)"}, {"軸が穴に通っている"}),
            ("動かない", {"Cylinder(5, 120)": "Cylindr(5, 120)"}, {"コードが動く"})],
    "E16": [("奥へ動く", {'"-s"': '"s"'}, {"行程と向き（手前へ 300 mm まで）", MESH}),
            ("行程が 250", {'"max": 300': '"max": 250'}, {"行程と向き（手前へ 300 mm まで）"}),
            ("幅がすき間なしより広い", {"Box(376, 435": "Box(384, 435"}, {"引き出しの外形", MESH}),
            ("引き出しの中が詰まっている", {" - Pos(8, 8, 8) * Box(360, 419, 200, align=low)": ""}, {"引き出しの肉厚（左右、前後、底だけ）"}),
            ("少し斜めに出る", {'[12, "-s", 10]': '[12, "-s", "10 + s/100"]'}, {"行程と向き（手前へ 300 mm まで）"})],
    "E17": [("直径で割って転がした", {"degrees(s/50)": "degrees(s/100)"}, {"滑らずに転がる（向きと回転の量）"}),
            ("逆に回る", {"degrees(s/50)": "-degrees(s/50)"}, {"滑らずに転がる（向きと回転の量）"}),
            ("車輪の 1 つが浮いている", {'["150 + s", 120, 50]': '["150 + s", 120, 50.2]'}, {"4 輪とも地面に着いている"}),
            ("車輪が車体に付いて回らない", {'"degrees(s/50)"': "0"}, {"滑らずに転がる（向きと回転の量）"}),
            ("左右の間が内側どうしで 240", {", 120, 50]": ", 130, 50]", ", -120, 50]": ", -130, 50]"}, {"軸間 300 と左右の間 240"})],
    "E18": [("同じ向きに回る", {"3 - a/3": "3 + a/3"}, {"速度比 3:1 で逆向きに回る", MESH}),
            ("山と山が当たる", {"3 - a/3": "0 - a/3"}, {MESH}),
            ("歯数が 1 枚少ない", {"tooth_count=60": "tooth_count=59"}, {"歯数（小、大）"}),
            ("軸間が 81 mm", {"80, 0": "81, 0"}, {"軸間"}),
            ("大歯車が回らない", {'"3 - a/3"': "3"}, {"動くのは、Z の軸で回る 2 つの歯車だけ"})],
    "E19": [("半分しか回らない", {'"max": 360, "loop": true': '"max": 180, "loop": false'}, {"クランクが 1 回転する", "揺れ腕の振れ幅"}),
            ("連結棒の向きの式が違う", {f"{FF} + 3200": f"{FF} + 3000"}, {"4 つの軸で閉じた輪になる"}),
            ("連結棒の穴が片方だけ 2 mm ずれた", {"- Pos(90, 0, 0) * Cylinder(3.2, 50)": "- Pos(88, 0, 0) * Cylinder(3.2, 50)"}, {"連結棒と揺れ腕の軸が穴に通っている", MESH}),
            ("連結棒がクランクと同じ高さ", {"extrude(Pos(90/2, 0, 6)": "extrude(Pos(90/2, 0, 2)"}, {MESH}),
            ("台の軸の間が 101", {"[100, 0, 0]": "[101, 0, 0]"}, {"4 つの軸で閉じた輪になる"})],
    "E20": [("車輪が傾かない", {f'"rot": ["{LEAN_K}", 0, 0]': '"rot": [0, 0, 0]'}, {"4 つの軸で閉じた輪になる"}),
            ("行程が上下 40", {'"min": -50, "max": 50': '"min": -40, "max": 40'}, {"行程（上下 50 mm）"}),
            ("平行リンクにして、傾きが変わらない", {"(80, 200)": "(-20, 200)", ARM.format(200): ARM.format(300), "[0, 80, 200]": "[0, -20, 200]", f"degrees(acos(({GG} - 400)/(400*sqrt({GG})))) - {TILT}": "degrees(asin(s/300))", LEAN_K: "0"},
             {"軸の位置（Y、Z）", "キャンバーの変化（-50、-25、25、50 mm）"}),
            ("車輪が 10 mm 外", {"Pos(0, 80, 100) * Rot": "Pos(0, 90, 100) * Rot"}, {"車輪の幅と位置"}),
            ("穴が小さく、軸が食い込む", {"Cylinder(6.2, 90)": "Cylinder(5.8, 90)"}, {MESH, "下アームの外側の軸が穴に通っている"})],
    "E21": [("ボルトが 25 で、ナットから出ない", {"'M6-1', 30": "'M6-1', 25"}, {"ボルトの頭の高さ 6 と、首下の長さ 30"}),
            ("ボルト穴が φ6", {"Cylinder(3.3, 50)": "Cylinder(3, 50)"}, {"ボルト穴 φ6.6（両方の板、各辺から 10）"}),
            ("座が 0.5 mm 浅い", {"Pos(0, 0, -2) * Cylinder(11": "Pos(0, 0, -1.5) * Cylinder(11"}, {"座（φ22、上の面から深さ 7）", MESH}),
            ("軸受も一緒に回る", {'"name": "bearing", "at": [0, 0, 13], "rot": [0, 0, 0]': '"name": "bearing", "at": [0, 0, 13], "rot": [0, 0, "a"]'}, {"回るのは軸だけ"}),
            ("軸受が 6000（内径 10）", {"'M8-22-7'": "'M10-26-8'"}, {"外径 22 の軸受は 1 個"}),
            ("軸受の穴を 8.2 に広げた", {"return SingleRowDeepGrooveBallBearing('M8-22-7', 'SKT')": f"return Cylinder(11, 7, align={UP}) - Cylinder(4.1, 50)"}, {"軸受の内径（608 は 8）"}),
            ("ナットが M5", {"HexNut('M6-1'": "HexNut('M5-0.8'"}, {"ナットの高さ（M6 は 4.9〜5.2）と、板の下に着くこと", "ナットの二面幅（M6 は 10）"}),
            ("ナットが 1 個足りない", {', {"name": "nut_4", "at": [30, 20, -5.2], "rot": [0, 0, 0]}': ""}, {"部品の数"})],
}
