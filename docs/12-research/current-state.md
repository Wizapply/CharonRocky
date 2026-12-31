# Charon Core 現行実装の根拠

Rocky から見た口は[Coreとの接続](../02-architecture/core-interface.md)にまとめた。ここは内部実装の記録。

調査時点：2026-12-31。最新の確認は Core `125f538f60979ca12ef2f2ede801c54e9afbe656`。初回の調査は `8c4bb942` で行い、両者の差は README の5層の説明だけ。会話中の静的調査に基づく。

**その後の変更**：接続の口が入り（PR #113、`12439e50`）、`a9e8c792` で Meshy 連携と `samples/meshgen/` が削除された。Core のAIは形が要る物を仮の箱で置き、Rocky を案内する。下の表のうち、Meshy と meshgen の行は削除前の記録（`3875a71f` までの履歴で読める）。`src/autogen/` は大きく書き換わったので、行番号は使わず識別子で探す。

行番号は目安。以降の改訂では識別子で再確認する。

| 根拠（本体相対パス） | 確認した事項 |
|---|---|
| `docs/dev/ai-autogen.md:3–59`、`web/autogen.js` | AIサイドバー、選択・履歴、編集用 `ai.generate` と実行用 `ai.operate`、取消 |
| `docs/dev/ai-autogen.md:61–72` | 編集時のXML・要約、Meshy互換生成、配置補正、画像での見直し |
| `src/autogen/ScenePrompt.cpp:125–150` | 現行のAIプロンプトは box、sphere、mesh を案内。boxのsizeは半寸法。本体全体の対応形状を限定する記述ではない |
| `src/autogen/SceneGenerator.cpp:404,718–763,929` | XML検証、修正試行、文書からのXML生成 |
| `src/components/AutoGenComponent.cpp:350–371,392–402` | 編集モードを確認し `xml` または `xml.append` をキューへ。`modeEpoch` でモード変更時の取消 |
| `src/scene/SceneEdit.cpp:1835–1876` | `loadDocument` による置換、`appendDocument` による追加、AI基準の記録。適用とファイル保存は別 |
| `src/autogen/SceneGenerator.cpp:213–242`、`src/autogen/SceneOperator.cpp:536–539` | `last_chat.txt`、画像、`last_operate.txt` の記録経路 |
| `samples/meshgen/README.md`、`meshgen.py:254–388,432–475` | LLMが `build(m)` を書く → 構文検査 → 別プロセスで実行 → 誤りを返して修正。既定は修正3回、時間切れ120秒。メモリ上限（4 GB）はWindowsでは無効 |
| `samples/meshgen/cad.py:457–580` | 部品と関節（hinge、slide、ball、weld）。浮いた形、関節位置のずれ、二重の親、関節の輪を誤りとして返す。寸法の期待値との照合は見当たらない |
| `docs/dev/ai-autogen.md:134–149` | meshgen は `<mesh generate>` に未接続。部品別の .glb とシーン文書を出力。Chronoでの動きは未確認 |
| `docs/dev/ai-autogen.md:237–256` | 生成中の通信は中断できない。撮影の実機動作と、本物のLLM・Meshyへの接続は未確認と記載 |
| `docs/dev/control.md:452–469` | 頭の無いバッチ。`--set`、`--sweep`、`summary.csv`、同じ走行のCSVはバイト単位で一致 |
| `docs/dev/config.md:141` | 三角メッシュと凸包の部品の集まりを物理へ渡す経路 |
| `docs/dev/control.md:39` | 共有メモリがセンサーにもアクチュエータにもなり得る |
| `docs/dev/chrono-joints-materials.md:289–298` | 応力解析の前提、制限と `control_arm` の検算例 |
| `CLAUDE.md`、`AGENTS.md` | 物理・描画スレッド、ロック順、シーン正本、Y-up、検証手順 |
| `README.md:22–40` | Charon の5層と Rocky の定義。Core からSurfaceへ直接進むことも可能 |
| `src/streaming/HttpServer.cpp:95,443–508` | 既定は `0.0.0.0` で待ち受け。`/upload` は状態コードを返し、`/input` は常に `ok` |
| `src/app/AppConfig.h:46`、`config.json:22,96` | `httpLocalOnly` は既定 false、`idleWhenUnwatched` は true |
| `docs/dev/assets-panel.md:127–154` | 取込の置き場、409、256 MB、同名モデルは再起動まで前の中身 |
| `docs/dev/scene-document.md:107–117` | `/scene.xml` と `edit.xml`。全文置換、1 MB、エディタカメラ限定 |
| `src/document/SceneDocument.h:339`、`src/core/Versions.h:16–20` | 書式版4、製品版 1.0.0 |
| `LICENSE` | Core は MIT License |

## 既存の流れ

`web/autogen.js` → `/input` → `AutoGenComponent` → `SceneGenerator` → `EditorState::Op` → `SceneEdit` → `/scene` と `/scene.xml`。実行中の操作AIは設計編集とは別経路。再利用候補は `src/autogen/` の `AiClients`、`AiConfig`、`SceneDigest`、`SceneHistory`、`SceneLayout`、`SceneOperator`。形状生成の再利用元としていた `samples/meshgen/` は削除された。

## 未確認事項

- 確認した生成結果の投入箇所では同一編集モード内の設計版照合を見つけていない。全経路の調査と競合の再現は未実施。欠陥確定として扱わない。
- バッチ実行における外部I/Oの隔離、build123d の生成精度、Linux動作、配布条件は未検証。手元で確かめた範囲は[技術選定](technology.md)に記す。
- シーン全体のUndoは、`src/scene` の検索ではテレイン用しか見つかっていない。ブラウザ側を含む有無はP1-01で確かめる。
- 調査時に本体の通常の `git status --short` は `third_parties/chrono` のGit管理情報を解決できなかった。サブモジュール無視時は差分なし。修復やビルド可否の判断は行っていない。
