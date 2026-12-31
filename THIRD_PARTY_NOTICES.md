# 使っているソフトウェア

## このリポジトリに含むもの

| 名前 | 版 | ライセンス | 場所 |
|---|---|---|---|
| three.js | 0.188.0 | MIT（[全文](web/vendor/three/LICENSE.txt)） | `web/vendor/three/` |
| Charon Core の画面部品 | `125f538f` の後の作業版 | MIT（[全文](LICENSE)） | `web/core.css`・`dialog.js`・`logo.png`・`favicon.ico` |

## 準備のときに pip で入るもの（含まない）

| 名前 | 版 | ライセンス |
|---|---|---|
| build123d | 0.13.0 | Apache-2.0 |
| bd_warehouse | 0.4.0 | Apache-2.0 |
| cadquery-ocp-novtk（Open CASCADE Technology） | 8.0.1.2.0 | Apache-2.0、LGPL-2.1（OCCT の例外つき） |
| NumPy | 2.6.0 | BSD-3-Clause ほか |
| SciPy | 1.18.1 | BSD-3-Clause ほか |

これらが使う間接の依存は載せていない。Python 環境ごと配布するときは、全部の一覧と、LGPL の条件（差し替えられること、全文の添付など）を確かめる。
