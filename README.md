# Charon Rocky

仮想空間で実験を行うための**アセットを生成・設計・配置する**システム。寸法の正しい機械部品を作り、[Charon Core](https://github.com/Wizapply/CharonCore) のシーンに置いて物理で動かす。

**現在地：最初の動く版（0.1.0）。** 部品 8 種を寸法から作り、保存し、Core へ配置できる。言葉で頼んで設計する機能（AI）と、部品どうしをつなぐ機構の設計はまだない。

## Charon プロジェクトについて

Charon プロジェクトでは、技術基盤からユーザーが作る最終成果物までを、天体の中心から表層へと広がる 5 つの層にたとえています。

**Core → Rocky → Mantle → Crust → Surface**

| 名称 | 意味 | 概要 |
|---|---|---|
| [Charon Core](https://github.com/Wizapply/CharonCore) | 核 | 仮想空間システムを支える技術基盤およびLLMを用いたシーン設計 |
| **Charon Rocky** | 岩石層 | 仮想空間で実験を行うためのアセットの生成・設計・配置を行うシステム |
| Charon Mantle | マントル | 仮想空間の実行に必要な装置およびクラウドサービスの計算資源 |
| Charon Crust | 地殻 | 専門分野に特化した実験・学習・最適化を行うツールおよびアプリケーション |
| Charon Surface | 表層 | Charonを用いて制作されたアプリケーションやサービス |

このリポジトリの **Charon Rocky** は、実験に使うアセットの生成・設計・配置を担います。技術基盤である Core（核）のすぐ外側で、仮想空間に置く物を形づくる層であることから、Rocky（岩石層）と名付けました。
これらは全てを通す必要はなく、CoreからSurfaceだけも可能です。

Rocky は Core を下位基盤として使う独立した製品です。Core のソースは取り込まず、HTTP とファイルだけでつなぎます。資料中の「本体」は Charon Core を指します。

## 使い方

### 準備（初回だけ）

Python 3.12 以上が必要。Windows（PowerShell）：

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
```

Linux：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
```

### 起動

Windows は `start.bat`、Linux は `sh start.sh`。ブラウザで <http://127.0.0.1:8100/> を開く。

1. 下の Assets で部品をダブルクリックする。
2. インスペクターで寸法と材質を変える。形と検査の結果がその場で変わる。
3. 「💾 保存」で新しい版になる。前の版は残り、Versions から戻せる。
4. 「📥 Core へ配置」で、Core で開いているシーンに置く。

Core は別に起動しておく（既定 <http://127.0.0.1:8080/>。エディタモードにする）。Core の画面の「⚙ Rocky」からも行き来できる。Core の AI が仮の箱を置いたときは、会話の「⚙ Rocky で作る」から依頼の寸法で始められ、配置すると箱と入れ替わる。Core が無くても、設計・保存・STEP の書き出しはできる。

| 変えたいもの | 方法 |
|---|---|
| Rocky のポート | `start.bat --port 8200`。Core 側の `config.json` の `rocky.url` も合わせる |
| Core の接続先 | 画面の ⚙ 設定、または `--core http://127.0.0.1:8081` |
| 保存先 | `--data <フォルダ>`（既定 `data/`。Git には入らない） |

Rocky の画面は同じ PC の中からだけ開ける。

### 試験

```powershell
.venv\Scripts\python -m pytest
```

Core は不要。全部品・全サイズの寸法、保存の競合、Core が断ったときの扱い、書かれたコードが隔離から出られないことなどを確かめる（約 14 分。`-k "not sandbox and not design and not bench and not edit"` なら約 20 秒）。

### 書かれたコードの隔離

AI が書いたコードを動かすための隔離が、この PC で効くかを確かめる。まだ画面からは使わないので、普段は不要。

```powershell
.venv\Scripts\python -m rocky --check-sandbox
.venv\Scripts\python -m rocky --remove-sandbox
```

2 行目は、隔離のために PC へ付けた許可と写しを消す（[残す物の一覧](docs/08-security/policy.md)）。許可を付けるのは Rocky のフォルダの中だけで、`.venv` もこのフォルダの中に要る。Linux では `bubblewrap` と、Landlock が有効なカーネル（5.13 以降）が要る（`sudo apt install bubblewrap` など。動作は未確認）。

## 構成

| 場所 | 役割 |
|---|---|
| `rocky/catalog.py` | 部品の一覧、寸法の範囲、照合に使う期待値 |
| `rocky/shapes.py`・`worker.py` | 形を作る（build123d / bd_warehouse）。別プロセスで動く |
| `rocky/kernel.py` | ワーカーの起動・時間切れ・作り置き |
| `rocky/design.py`・`plan.py`・`prompt.py` | AI に計画とコードを書かせ、測って直させる往復（新しく作る、今ある部品を直す）、期待値との照合、指示文（画面には未接続） |
| `rocky/code_build.py`・`code_worker.py`・`wire.py` | 書かれたコードを隔離の中で動かし、測り、結果を検査する |
| `rocky/sandbox.py`・`sandbox_win.py` | 隔離したプロセスの用意と、効いているかの確認 |
| `bench/` | AI の設計力を測る課題と採点（開発用）。`python -m bench` で採点の正しさを確かめる |
| `rocky/store.py` | 設計と版の保存 |
| `rocky/request.py` | Core の AI の依頼文から部品と寸法を読み取る（LLM は使わない） |
| `rocky/core_link.py` | Core との接続（Core の口に触れるのはここだけ） |
| `rocky/server.py`・`web/` | 画面と API |

部品を足すときは、`catalog.py` に寸法と期待値、`shapes.py` に形を書く。`web/core.css`・`dialog.js`・`logo.png`・`favicon.ico` は Core の `web/` の写しなので、ここでは直さない。

## 方針

- AI に形を作らせるときは、build123d の**コード**を書かせる。正本はソリッドで、メッシュは派生物。
- ボルトや軸受などの標準部品は、AIに形を書かせず検査済みのものを呼び出す。
- 合否は計測で決める。検査に通らない形は保存できない。
- 狙いは汎用CADではなく「動く機構の設計」。

## 資料の読み方

| 用途 | 資料 |
|---|---|
| 作業を始める | [作業規約](AGENTS.md)・[引き継ぎ](docs/13-progress/status.md)・[工程表](docs/10-development/roadmap.md) |
| 目的を知る | [目的と受け入れ例](docs/01-concept/vision.md)・[操作体験の要件](docs/01-concept/experience.md) |
| 構成とCoreとの接続 | [全体構成](docs/02-architecture/overview.md)・[Coreとの接続](docs/02-architecture/core-interface.md)・[差分編集と復元](docs/02-architecture/transactions.md) |
| AIの動き | [エージェント](docs/03-ai-agent/agent.md)・[ツール仕様](docs/03-ai-agent/tools.md) |
| 部品の設計 | [形状生成](docs/04-cad/kernel.md)・[部品アセット](docs/04-cad/document.md)・[機械要素](docs/06-mechanical/parts.md)・[標準部品](docs/06-mechanical/standard-parts.md) |
| 物理への変換 | [物理・描画連携](docs/05-physics/bridge.md) |
| 出来の確認 | [評価課題](docs/07-validation/benchmark.md)・[試験表](docs/07-validation/tests.md)・[検証と最適化](docs/07-validation/evaluation.md) |
| 失敗への備え | [権限と隔離](docs/08-security/policy.md)・[リスク台帳](docs/09-risks/register.md) |
| 判断の根拠 | [設計判断](docs/11-decisions/README.md)・[Coreの現行実装](docs/12-research/current-state.md)・[技術選定](docs/12-research/technology.md) |

資料では、**現行**（根拠のある事実）と**提案**（実装前の案）を分ける。型名、ツール名、設定値は、現行と明記したもの以外すべて提案。

## ライセンス

[MIT License](LICENSE)。使っているソフトウェアは [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) を参照。
