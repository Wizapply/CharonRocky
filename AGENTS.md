# AI開発エージェント共通規約

ここは **Charon Rocky** のリポジトリ。下位基盤の Charon Core は別リポジトリ。接続のために Core 側の修正が必要なときは直してよいが（利用者の決定）、範囲を接続に絞り、Core の AGENTS.md と CLAUDE.md に従い、Core 側のコミットは依頼されてから行う。

## 開始

1. [README](README.md) → [引き継ぎ](docs/13-progress/status.md) → [工程表](docs/10-development/roadmap.md)の順に読み、作業IDと完了条件を一つ選ぶ。
2. 対象の設計章、[判断記録](docs/11-decisions/README.md)、[リスク](docs/09-risks/register.md)、[試験](docs/07-validation/tests.md)を確認する。
3. Core に関わる作業では、使う Core の版を確かめ、口の挙動を実物で照合する。資料と違えば根拠を記録する。

## 実装時

- 応答、説明、コメント、コミットメッセージは日本語。識別子とファイル名は英語。共著者の行は付けない（Core と同じ）。
- 提案を既存APIとして扱わない。依存追加、保存形式、外部送信、権限拡大の判断は記録する。
- 部品を足す・変えるときは、形（`shapes.py`）と期待値（`catalog.py`）を別の根拠で書き、`python -m pytest` を通す。画面を変えたらブラウザで操作して確かめる。
- 見た目は Core に合わせる。`web/core.css` と `dialog.js` は Core の写しなので直さず、Rocky だけの分は `rocky.css` に書く。
- Core の内部（C++のクラス、スレッド）に依存しない。Core の口に触れるのは `rocky/core_link.py` だけ。Core の `samples/` も含め、既存の実装を探してから新設を提案する。
- 成功時の出力、変えてはいけない状態、失敗時の復元方法を決め、検証できる単位で進める。
- AIの出力は外部入力として検査する。LLMが書いたコードは[隔離条件](docs/08-security/policy.md)を満たす環境だけで実行する。
- 顧客の設計情報、APIキー、通信ログ、メーカーCADを保存しない。Core の `ConfidentialAssets/`、`assets/confidential/`、`assets/scenes/earthquake.xml`、キー入りの `config.json` は読まない。
- 試験は模擬応答と隔離環境を優先し、実機へ出力しない。利用者が使っている Core は止めず、確認用は別ポート・別の実行フォルダで起動する。

## 終了

変更した動作と未検証事項を分けて報告し、該当章、判断記録、リスク、試験、工程表、引き継ぎを更新する。リンク、管理番号、差分を確認する。依頼なしにコミット・公開しない。
