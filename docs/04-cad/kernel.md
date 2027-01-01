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
- 標準部品は、bd_warehouse の `SpurGear`・`SocketHeadCapScrew`・`HexNut`・`PlainWasher`・`SingleRowDeepGrooveBallBearing` をそのまま呼べる。
- 文字の形（`Text`）は使えない。隔離の中から PC のフォントを読ませないため。
- 部品・基準・寸法の名前は、文字で始まる 40 字まで（英数字・日本語・`_`・`-`）。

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

同梱の部品は、別プロセスで作り、計測・照合して .glb と STEP を書き出す（`rocky/shapes.py`・`worker.py`・`kernel.py`）。

LLMが書くコードには別の実行口がある。`rocky/code_build.py` の `build_code(sandbox, code, params, material)` が、上の 1〜3 と 5 の一部を行い、部品ごとの計測値・.glb・STEP を返す。失敗は `CodeError` で、行番号と理由が付く。画面の AI 欄が、往復を通して使う。円筒の面は、軸と径が同じでつながった物をまとめ、穴か外側か、径、位置、長さ、一周のうちの割合を返す。期待値との照合と、直させる往復は `rocky/plan.py`・`design.py` が行う（[流れ](../03-ai-agent/agent.md)）。溝や肉厚は、形に線や円を通して中身のある区間を測れる（`probes`。いま使うのは評価課題の採点だけ）。足りないのは、慣性・干渉の計測、版の保存、関節の書き出し。

手元の Windows での実測：初回だけ隔離の用意と確認に約 10 秒、そのあとは 1 件約 5 秒（ほとんどがプロセスの起動と build123d の読み込み。次の分を先に起こして縮めている）。待たせている分は、10 分使わなければ終わらせる。

Core にあった試作 `samples/meshgen/`（manifold3d）は削除された。使わない理由は [ADR-022](../11-decisions/2026-12-31-geometry-code.md)。

## C++ の OCCT 直接統合

当面行わない。再検討するのは、ワーカーの往復が操作の妨げになると計測で分かった場合、または Python を同梱できない配布先が決まった場合。
