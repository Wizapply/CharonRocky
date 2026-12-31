# 形状生成の設計案

LLMが build123d のコードを書き、隔離した別プロセスが実行・計測する。判断の経緯は [ADR-003・005・007](../11-decisions/2026-12-31-geometry-code.md)。初版の「C++の ICadKernel に個別操作を並べる」案は取り下げた。

**正本はソリッド（B-Rep）を作るコード。** 描画、衝突、STL・3MFのメッシュは派生物とする（ADR-017）。背景や小物、有機形状、スキャンはメッシュのまま扱ってよい。

## 役割分担

| 担当 | 仕事 |
|---|---|
| LLM | コードと寸法パラメータを書く。エラーと計測値を見て直す |
| 形状ワーカー（Python、別プロセス） | 構文検査、実行、計測、書き出し |
| Rocky のサーバー | ワーカーの起動・停止・取消、結果の検査、版の保存 |
| Charon Core | 書き出された .glb とシーンを読み、動かす |

Charon Core は build123d や OCCT の型を知らない。受け取るのはファイルと計測値のJSONだけにする。

## コードの約束

`build(p)` を1つ定義する。APIは実行側が名前空間へ入れるので import は書かない。長さはmm、角度は度、Z-up。

```python
PARAMS = {"width": 100.0, "depth": 60.0, "thickness": 10.0,
          "margin": 10.0, "hole_d": 6.0, "corner_r": 5.0}

def build(p):
    plate = Box(p["width"], p["depth"], p["thickness"])
    corners = plate.edges().filter_by(Axis.Z)
    expect(len(corners) == 4, "vertical edges")
    plate = fillet(corners, radius=p["corner_r"])
    holes = GridLocations(p["width"] - 2 * p["margin"],
                          p["depth"] - 2 * p["margin"], 2, 2)
    plate -= holes * Cylinder(p["hole_d"] / 2, p["thickness"])
    return {"parts": {"plate": plate},
            "frames": {"mount_center": {"at": (0, 0, 0), "axis": (0, 0, 1)}}}
```

- 寸法は `PARAMS` に集め、本文に数値を直書きしない。寸法変更は LLM を呼ばずに再実行できる。
- 面や辺は位置・向き・種類で選び、選んだ個数を `expect` で確かめてから加工する。通し番号で選ばない。
- `expect` と戻り値の形（`parts`、`frames`）は当方の提案で、build123d の機能ではない。
- ファイルの書き出しは実行側だけが行う。

この例は 2026-12-31 に build123d 0.13.0 と 0.15.0 で実行して確認した。結果は[技術選定](../12-research/technology.md)を参照。

## 1回の構築

1. 構文検査。使ってよい名前だけを許可する（補助的な防御。主な防御は[隔離条件](../08-security/policy.md)）。
2. 時間・メモリの上限つきで実行する。
3. 計測する：部品ごとのソリッド数、妥当性、体積、外形、重心、慣性、円筒面の径と位置、部品間の干渉と隙間。
4. LLMが事前に宣言した期待値と、依頼から決まる必須寸法を照合する。
5. 合格したら STEP、.glb、衝突用形状、計測値を同じ版として書き出す。3MFとSTLは要求時に作る。
6. 不合格なら、行番号・エラー・計測値と期待値の差を返す。直前の正常版は残す。

エラーが出なくても形が違うことがある（ブーリアン演算で部品が消えるなど）。「例外なし」や「妥当なソリッド」だけで合格にしない。画像は計測を補う確認に使う。

## 今ある実装との関係

0.1.0 には、同梱の部品を別プロセスで作り、計測・照合して .glb と STEP を書き出す仕組みがある（`rocky/shapes.py`・`worker.py`・`kernel.py`）。LLMが書いたコードの実行はここに足す。足りないのは、構文検査、OSによる隔離、エラーと計測値を返して直させる往復、部品と関節の書き出し。

Core にあった試作 `samples/meshgen/`（manifold3d）は削除された。使わない理由は [ADR-022](../11-decisions/2026-12-31-geometry-code.md)。

## C++ の OCCT 直接統合

当面行わない。再検討するのは、ワーカーの往復が操作の妨げになると計測で分かった場合、または Python を同梱できない配布先が決まった場合。
