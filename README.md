# Charon Rocky

仮想空間で実験を行うための**アセットを生成・設計・配置する**システム。寸法の正しい機械部品を作り、[Charon Core](https://github.com/Wizapply/CharonCore) のシーンに置いて物理で動かす。

**現在地：最初の動く版（0.1.0）。** 言葉で頼んで AI に部品や、エンジンのような部品の多い機械を作らせ、3D で見て、AI でも手（AutoCAD 風の簡易ソリッド編集）でも直し、保存して Core へ配置できる。標準部品 8 種は寸法から作れ、STEP も取り込める。クランクや歯車のような動く機械は、Rocky の画面で動かして見られ、Core でも関節とモーターで動く。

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

何もない図面から始まる（「✨ 新規」でも同じ）。作り方は 4 通りで、混ぜて使える。

1. 右上の「🤖 AI」に、作りたい物を言葉で書く（下の「言葉で頼んで作る」）。
2. 上のリボンかコマンド行（BOX、CYL、SU、F など）で、自分で描く（下の「手で描く・直す」）。
3. 下の「ブロック」を開き、標準部品か、自分でまとめたブロックを押して置く。
4. ほかの CAD で作った **STEP** を、3D に落とすか「📂 取り込み」で選ぶ。部品に分かれて入り、そのまま手でも AI でも直せる。形そのものは AI へ送らない。

**ブロック**は、いくつかの部品をまとめて名前を付けた物。部品を選んで「🧩 ブロック化」を押すと下の欄に入り、押すたびに同じ物をいくつでも置ける。置いた物は 1 つのまとまりとして動かせ、「💥 分解」でばらに戻る。「この 3 つをブロックにして、横に 4 つ並べて」と AI に頼んでもよい。

**見え方**は、3D の上のボタンで変える。

- **透視／平行**：目で見たような絵と、遠くても大きさが変わらない図面のような絵を切り替える。
- **半透明**：全部を透かして、中の部品を見る。透け具合はつまみで変わる。1 つだけ透かすなら、インスペクターの部品の ● を押す。
- **断面**：X・Y・Z のどれかの向きに切り、つまみ、数値、Shift+ホイールで 1 枚ずつめくる。▶ で端から端まで自動で動く。「切り口だけ」にすると MRI の画像のように、「正面から」で図面のように見える。「半透明」と重ねると、切り口が全体のどこかが分かる。
- **分解表示**：部品を離して、組み立て方を見せる。つまみか ▶ で戻る。図面は変わらず、作図を始めると元の位置に戻る。
- **部品表**：番号、名前、材質、数、外形、質量の一覧。3D にも同じ番号が付き、行を押すとその部品が選ばれる。CSV で保存できる。

「💾 保存」で新しい版になる。前の版は残り、Versions から戻せる。「📥 Core へ配置」で、Core で開いているシーンに置く。

Core は別に起動しておく（既定 <http://127.0.0.1:8080/>。エディタモードにする）。Core の画面の「⚙ Rocky」からも行き来できる。Core の AI が仮の箱を置いたときは、会話の「⚙ Rocky で作る」から依頼の寸法で始められ、配置すると箱と入れ替わる。Core が無くても、設計・保存・STEP の書き出しはできる。

| 変えたいもの | 方法 |
|---|---|
| Rocky のポート | `start.bat --port 8200`。Core 側の `config.json` の `rocky.url` も合わせる |
| Core の接続先 | 画面の ⚙ 設定、または `--core http://127.0.0.1:8081` |
| AI の接続先・モデル | `config.json` の `"llm"`、または画面の ⚙ 設定（下の「AI との接続」） |
| AI の API キー | 画面の ⚙ 設定、`config.local.json`、環境変数 `ROCKY_LLM_API_KEY`（先に書いた物が優先） |
| 保存先 | `--data <フォルダ>`（既定 `data/`。Git には入らない） |

Rocky の画面は同じ PC の中からだけ開ける。

### 言葉で頼んで作る

先に下の「AI との接続」を済ませる。画面右上の「🤖 AI」を開き、作ってほしい部品を書いて Enter（改行は Shift+Enter）。

- AI が寸法と検査を決め、形のコードを書く。Rocky がそれを隔離の中で動かして測り、合わなければ直させる。途中の形も 3D に出る。
- できた後に続けて書くと、その部品を直す。前の形は「👁 表示」で戻せる。別の部品は「＋ 新しく作る」から。
- **「AI が決めた寸法」と「確かめていない寸法」は、必ず見る。** 「完成」は、AI が先に決めた検査に合ったという意味で、強度や使い勝手は確かめていない。
- 「💾 保存」で名前を付けて残す。コード・寸法・検査の結果・.glb・STEP が `data/designs/<名前>/v<版>/` に入り、いつでも開いて続きを直せる。前の版を開いて保存すると、その形に戻せる。
- 保存すると「📥 Core へ配置」を押せる。Core へ渡すのは .glb。Core でその部品を選んで「⚙ 3D設計」を押すと、元の設計が開く。
- 部品が複数ある設計は、設計どおりの並びで置く。部品どうしはつながっていないので、はじめは「固定する」にしてある。仮の箱との入れ替えは、部品 1 個の設計だけ。
- **指して頼む**：「📌 指す」を押して、直してほしい面・辺・部品を 3D でクリックすると ① ② … と印が付く。「①を 5 mm 厚く、②の穴を 1 つ減らして」のように書ける。12 か所まで。
- **写真やスケッチから作る**：「📷 写真」で選ぶか、AI 欄へ貼り付けるか落とす（4 枚まで）。写真だけでは大きさが分からないので、長さの分かる所に線を引いて mm を入れる。寸法が書いてある図なら「寸法は図に書いてある」を選ぶ。写真は AI へ送る。Rocky には保存しない。画像を読めるモデルが要る。
- **動く機械を Core で動かす**：配置の画面の「動かす」を入れたまま置く（はじめから入っている）か、「📤 シーン」で専用のシーンにする。Core でシミュレートを始めると回り出し、速さや位置は Core の「🎛 制御盤」のスライダーで変える。動く部品は、ほかの物に当たらずすり抜ける。摩擦・ガスの力・歯の当たりは入っていない。精度は専用のシーンのほうが良い（[実測](docs/05-physics/bridge.md#動く機械)）。
- **動く機械**：「クランクを回すとピストンが往復する模型」のように頼むと、3D の上に動かすつまみが出て、全体が連動する。「ぶつからないか調べる」で途中の重なりを測り、「この姿勢にする」で図面の位置にできる。動きは形の計算だけで、力・摩擦・強度は見ていない。
- **部品の多い機械**（「車のエンジン。直列4気筒で…」など）は、AI が部品に分け、並べて作り、組み立てて重なりを測る。5 分ほどかかり、できた部品から 3D に出る。直すときは、変わる部品だけを作り直す。
- 部品の多い機械で確かめるのは、形が壊れていないか・枠に収まるか・重ならないか（動く機械なら、動かした途中も）だけ。**実物として動くか、強度が足りるかは見ていない。**
- 保存していない形と会話は、Rocky を終わらせると消える。
- 書いた文、付けた写真、指した所、作る部品の寸法とコードが、設定した AI へ送られ、使った分の料金がかかる。1 件の上限は、AI の呼び出し 20 回・10 分（直すときは 6 回・3 分）。部品の多い機械は 150 回・40 分で、試した 2 件は 26 回・約 11.8 万トークン（エンジン）と 22 回・約 9.5 万トークン（減速機）だった。

### 手で描く・直す

上のリボンを押すか、コマンド行に命令を打ち、聞かれた点や数を順に答える。AI が作った形にも、そのまま使える。

- 例：`BOX` → `0,0` → `80,50` → `30` で 80 × 50 × 30 の箱。`CYL` → `40,25` → `d10` → `30` で φ10 の円柱。`SU` → 箱を押して Enter → 円柱を押して Enter で穴。`F` → 辺を押して Enter → `5` で R5。
- 2 点目からは前の点からの差。`#40,25` と打つと図面の座標になる。
- 「編集の履歴」を押すと、後から値を直せる。元に戻すは Ctrl+Z。AI の結果も戻せる。
- 手で直した後に AI へ続きを頼んでも、手の編集は残る。
- 命令の一覧と、できないこと（2D の図面、DWG など）は[手での作図](docs/04-cad/solid.md)。

### AI との接続

OpenAI 互換の Chat Completions につなぐ。画面の ⚙ 設定で接続先・モデル・API キーを入れ、「保存してつながるか確かめる」を押す。モデルを空のまま押すと、使えるモデルの一覧だけを取る。

- 接続先は `https://api.openai.com/v1` のような URL。手元のモデル（Ollama なら `http://127.0.0.1:11434/v1`）はキーが無くてもよい。外部へは https だけ。
- 画面で保存したキーは `data/llm-key.json` に残る。Windows では、この PC の今の利用者だけが読める形に暗号化する。ほかの OS では、本人だけが読めるファイルにそのまま書く。
- 保存せずに、環境変数 `ROCKY_LLM_API_KEY` でも渡せる。OpenAI へつなぐときは `OPENAI_API_KEY` も使う。画面で保存したキー、config のキー、環境変数の順に使う。
- 画面で保存したキーは、保存したときの接続先にだけ送る。`ROCKY_LLM_API_KEY` は、設定中の接続先へ送る。
- 接続先とモデルは `config.json` でも指定できる。書き換えたら Rocky を起動し直す。

  ```json
  "llm": { "url": "https://api.openai.com/v1", "model": "使うモデルの名前" }
  ```

  画面で違う値を保存すると、そちらが先になる（`data/settings.json`）。画面で `config.json` と同じ値に戻せば、また `config.json` に従う。
- 必要なら同じ `"llm"` に `temperature`（既定は送らない）と `timeoutSec`（1 回の待ち時間、既定 600）も書ける。
- キーも `"llm"` の `"apiKey"` に書ける。**`config.json` は Git に入るので、`config.json` の隣に `config.local.json` を作って書く**（Git に入らない。`config.json` と同じ書式で、書いた分だけが優先される）。`config.json` に書いても動くが、起動時に注意を出す。どちらも暗号化されない。送るのは、そこに書いた接続先へだけ。

  ```json
  { "llm": { "apiKey": "sk-..." } }
  ```

### 試験

```powershell
.venv\Scripts\python -m pytest
```

Core は不要（動く機械を本物の Core で確かめる試験だけは、確認用の Core の実行フォルダを環境変数 `ROCKY_CORE_RUN` で渡したときに走る）。全部品・全サイズの寸法、保存の競合、Core が断ったときの扱い、書かれたコードが隔離から出られないことなどを確かめる（約 20 分。`-k "not sandbox and not design and not bench and not edit and not chat and not live and not llm and not solid and not assembly and not asset"` なら約 20 秒）。

### 書かれたコードの隔離

AI が書いたコードを動かすための隔離が、この PC で効くかを確かめる。最初に AI へ頼んだときにも自動で確かめるので、うまく動かないときだけ使う。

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
| `rocky/design.py`・`plan.py`・`prompt.py` | AI に計画とコードを書かせ、測って直させる往復（新しく作る、今ある部品を直す）、期待値との照合、指示文 |
| `rocky/assembly.py` | 部品の多い機械を、組立図を先に決めて部品ごとに AI に作らせ、組んで重なりを測る |
| `rocky/solid.py`・`drawing.py`・`web/cad.js`・`web/guess.js` | 手での作図。命令と、もとの形への当て方、画面の操作、計算を待たずに見せる形 |
| `rocky/chat.py`・`web/chat.js` | 画面の AI 欄。依頼を裏で進め、途中の形と結果を見せる |
| `rocky/asset.py`・`rocky/hull.py` | AI の部品を、保存と Core への配置に使う形にまとめる |
| `rocky/motion.py`・`machine.py` | 動く機械の式とつながり、Core の関節・モーターへの割り当て |
| `rocky/llm.py`・`secret.py` | AI との通信（OpenAI 互換）と、API キーの保存 |
| `rocky/code_build.py`・`code_worker.py`・`wire.py` | 書かれたコードを隔離の中で動かし、測り、結果を検査する |
| `rocky/sandbox.py`・`sandbox_win.py` | 隔離したプロセスの用意と、効いているかの確認 |
| `bench/` | AI の設計力を測る課題と採点（開発用）。`python -m bench` で採点の正しさを確かめる。`python -m bench.live` で[本物の AI に解かせる](docs/07-validation/benchmark.md) |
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
| 部品の設計 | [形状生成](docs/04-cad/kernel.md)・[部品アセット](docs/04-cad/document.md)・[手での作図](docs/04-cad/solid.md)・[機械要素](docs/06-mechanical/parts.md)・[標準部品](docs/06-mechanical/standard-parts.md) |
| 物理への変換 | [物理・描画連携](docs/05-physics/bridge.md) |
| 出来の確認 | [評価課題](docs/07-validation/benchmark.md)・[試験表](docs/07-validation/tests.md)・[検証と最適化](docs/07-validation/evaluation.md) |
| 失敗への備え | [権限と隔離](docs/08-security/policy.md)・[リスク台帳](docs/09-risks/register.md) |
| 判断の根拠 | [設計判断](docs/11-decisions/README.md)・[Coreの現行実装](docs/12-research/current-state.md)・[技術選定](docs/12-research/technology.md) |

資料では、**現行**（根拠のある事実）と**提案**（実装前の案）を分ける。型名、ツール名、設定値は、現行と明記したもの以外すべて提案。

## ライセンス

[MIT License](LICENSE)。使っているソフトウェアは [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) を参照。
