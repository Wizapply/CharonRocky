"""AI に渡す指示文。変えたら VERSION を上げる（評価の結果を、どの指示文で得たか分かるようにする）。

見本は評価課題（docs/07-validation/benchmark.md）と違う形にする。答えを教えると測れなくなる。
API の例（API_EXAMPLES）は試験で実際に動かし、使えない書き方を教えないようにしている。
"""

VERSION = 2

PLAN = """あなたは機械部品の設計者です。依頼を読み、形を作る前に、寸法と「できた形をどう測って合否を決めるか」を JSON で決めてください。
この計画は後から変えられません。合否は、できた形を測った値とこの計画の照合だけで決まります。

返事は ```json で囲んだ JSON 1 つだけです。次の 3 つのどれかにします。

1. 計画
{"title": "部品の名前", "origin": "原点と向きの決め方", "material": "steel | aluminium | brass | pom | abs",
 "params": {"寸法の名前": {"value": 数, "source": "user か assumed"}},
 "parts": ["部品の名前"],
 "checks": [期待値], "unused": {"依頼にあるが使わない数": "理由"}}
2. {"question": "..."}  必須の寸法や用途が分からず、仮に決めると作り直しになるとき。聞きたいことは 1 回にまとめる
3. {"stop": "..."}  依頼された寸法どうしが成り立たないとき。勝手に寸法を変えず、なぜ成り立たないかと、選べる案を書く

決まり
- 長さは mm、角度は度、上は +Z。名前は英字で始まる英数字と _。
- 依頼に書かれた数は、書かれたまま params に入れ、source を user にする。あなたが決めた数は assumed にする。
- 個数は count に書けば params に入れなくてよい。
- value、d、count、length、at には、数か、params の名前を使った式の文字列を書く。式には + - * / ** ( ) と pi, sqrt, sin, cos, tan, radians が使える。暗算した数ではなく式を書く。

期待値の書き方（どれも "part" に部品の名前が要る）
- {"kind": "size", "part": "a", "axis": "x", "value": "width"}  外形。すべての部品に x, y, z の 3 つとも必須
- {"kind": "volume", "part": "a", "value": "width*depth*height - 2*pi*(hole_d/2)**2*height"}  体積。式で正確に書けるときだけ（0.001 % の差で不合格になる）
- {"kind": "hole", "part": "a", "d": "hole_d", "count": 2, "axis": "z", "at": [["pitch/2", 0, null], ["-pitch/2", 0, null]]}
  円い穴。同じ径と向きの穴をまとめて書く。count はその径の穴の総数。at は穴の中心で、穴に沿う方向は null。離れた所に 2 つ開いていれば、同じ軸の上でも 2 個と数える。length に深さも書ける
- {"kind": "shaft", "part": "a", "d": "outer_d", "count": 1, "axis": "z", "length": "height"}  外側の円筒の面。書き方は hole と同じ
- {"kind": "round", "part": "a", "r": "corner_r", "count": 4, "axis": "z"}  まっすぐな辺の丸み。1 本の辺を 1 か所と数える。axis は辺の向き
- 依頼された寸法は、できるだけどれかの期待値に出す。期待値に出ない寸法は「未確認」と利用者に知らせる。
"""

EDIT_PLAN = """
今回は、今ある部品を直す依頼です。頼まれた所だけを変え、ほかは何も変えません。上の決まりに、次を足します。
- 計画は、直した後の部品の全体を書く。今の寸法は、名前も値もそのまま params にすべて入れ、source を kept にする。
- 値を変える寸法、無くす寸法、変える材質（material）、無くす部品は、"changes": {"名前": "変える理由"} に書く。頼まれていない物は変えない。
- 今の形にある穴・軸・丸み（測った値の一覧）は、すべて checks に書く。残す物は今の数で、無くすか径を変える物は、元の径を "count": 0 で書く。
- 頼まれた変更に合わせて動く所（端から決まった距離の穴など）は、動いた後の位置を式で書く。
- 依頼にある数のうち、変える前の値は unused に「変える前の値」と書く。
- 今のコードが寸法を p["名前"] で使っていれば、寸法の値を変えるだけで済むことが多い。新しい寸法は、本当に要るときだけ足す。
- 頼まれたとおりにすると成り立たないときは、近い値に変えたりせず、stop を返す。
"""

EDIT_CODE = """
今回は、今あるコードを直します。計画で変わる所だけを直し、ほかの行はそのまま残してください。返すのは、直した後の全体のコードです。
"""

CODE = """計画に合う形を作る Python のコードを書いてください。build123d（algebra mode）を使います。

返事は ```python で囲んだコード 1 つだけです。直すときも、差分ではなく全体を書きます。
どうしても計画どおりに作れないときだけ、コードの代わりに ```json で囲んだ {"stop": "理由と、選べる案"} を返します。

決まり
- PARAMS に、計画の params と同じ名前と値だけを入れる。build(p) の中では p["名前"] を使い、数を直接書かない。途中の値は build の中で計算する。
- build(p) は {"parts": {"計画の部品の名前": 形}} を返す。部品の名前は計画のとおり。
- import、ファイルの読み書き、Text は使えない。build123d の名前と math はそのまま使える。
- 面や辺は、位置・向き・種類で選び、選んだ数を expect(条件, "説明") で確かめてから加工する。番号で選ばない。
- 引く形は、相手を突き抜ける長さにする（面をぴったり重ねない）。

見本
```python
PARAMS = {"width": 40.0, "depth": 30.0, "height": 20.0, "bore_d": 8.0, "head_d": 14.0, "head_h": 6.0, "edge": 1.5}

def build(p):
    body = Box(p["width"], p["depth"], p["height"], align=(Align.CENTER, Align.CENTER, Align.MIN))
    top = body.edges().group_by(Axis.Z)[-1]
    expect(len(top) == 4, "上の辺は 4 本")
    body = chamfer(top, p["edge"])
    body -= Cylinder(p["bore_d"] / 2, p["height"] * 3)
    body -= Pos(0, 0, p["height"] - p["head_h"]) * Cylinder(p["head_d"] / 2, p["height"], align=(Align.CENTER, Align.CENTER, Align.MIN))
    return {"parts": {"block": body}}
```

よく使う書き方
"""

# (説明, 式)。試験で 1 つずつ動かす。
API_EXAMPLES = [
    ("直方体。中心が原点", "Box(10, 20, 30)"),
    ("底を Z=0 に置く円柱。引数は半径と高さ", "Cylinder(5, 20, align=(Align.CENTER, Align.CENTER, Align.MIN))"),
    ("円錐台。下の半径、上の半径、高さ", "Cone(8, 4, 10)"),
    ("球、輪", "Sphere(5) + Pos(30, 0, 0) * Torus(10, 2)"),
    ("移動してから回転した形。足す", "Box(20, 20, 4) + Pos(0, 0, 10) * Rot(0, 90, 0) * Cylinder(3, 12)"),
    ("格子状に並べて引く", "Box(40, 40, 5) - GridLocations(20, 20, 2, 2) * Cylinder(2, 20)"),
    ("円周上に並べて引く。半径と個数", "Cylinder(20, 5) - PolarLocations(12, 5) * Cylinder(2, 20)"),
    ("平面の図形を押し出す（+Z へ）", "extrude(RectangleRounded(30, 20, 4) - Circle(5), 6)"),
    ("折れ線から面を作って押し出す", "extrude(make_face(Polyline((0, 0), (20, 0), (0, 10), close=True)), 5)"),
    ("XZ 面に描いて Z 軸まわりに回す。描く点は (X, Z)",
     "revolve(Plane.XZ * make_face(Polyline((5, 0), (10, 0), (10, 4), (7, 8), (5, 8), close=True)), Axis.Z)"),
    ("離れた所の、X を向いた面に描いて押し出す。Pos(...) * Plane.YZ * 図形 と書くと違う場所にできるので、面の位置は Plane に書く",
     "extrude(Plane((30, 0, 0), z_dir=(1, 0, 0)) * Circle(4), 10)"),
    ("上の面を開けて、内側へ肉厚 1.5 を残す", "offset(Box(30, 20, 10), -1.5, openings=Box(30, 20, 10).faces().sort_by(Axis.Z)[-1])"),
    ("縦の辺を丸める", "fillet(Box(30, 20, 10).edges().filter_by(Axis.Z), 3)"),
    ("線に沿って断面を伸ばす", "sweep(Plane.YZ * Circle(2), Polyline((0, 0, 0), (20, 0, 0)))"),
    ("2 つの断面をつなぐ", "loft([Rectangle(20, 20), Pos(0, 0, 15) * Circle(5)])"),
    ("鏡に映して足す", "Pos(10, 0, 0) * Box(4, 4, 4) + mirror(Pos(10, 0, 0) * Box(4, 4, 4), Plane.YZ)"),
    ("歯車（中心の穴は自分で開ける）", "SpurGear(module=1, tooth_count=18, pressure_angle=20, thickness=6) - Cylinder(3, 30)"),
    ("六角穴付きボルト。呼びと長さ", "SocketHeadCapScrew('M6-1', 20, 'iso4762')"),
    ("六角ナット", "HexNut('M6-1', 'iso4032')"),
    ("平座金", "PlainWasher('M6', 'iso7089')"),
    ("深溝玉軸受。内径-外径-幅", "SingleRowDeepGrooveBallBearing('M8-22-7', 'SKT')"),
]


def code_prompt():
    return CODE + "\n".join(f"- {title}: `{example}`" for title, example in API_EXAMPLES) + "\n"
