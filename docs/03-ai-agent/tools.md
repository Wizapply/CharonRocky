# ツール契約案

ツールは形状の細かい加工を受け持たない。穴・丸め・切削は[コード](../04-cad/kernel.md)で書く。初版の `cad.create_box`、`cad.hole`、`cad.fillet`、`part.gear` などは取り下げた。

| 分類 | 操作名の候補 |
|---|---|
| 形状 | `part.build`（コードと寸法を渡す）、`part.set_params`、`part.measure`、`part.export` |
| 標準部品 | `library.search`、`library.get`（[標準部品](../06-mechanical/standard-parts.md)） |
| 情報取得 | `scene.list`、`scene.inspect`、`view.capture` |
| 検査 | `inspect.distance`、`inspect.interference`、`inspect.clearance`、`inspect.mass_properties` |
| Coreへの受け渡し | `core.export_scene`、`core.place`（既存シーンへの配置。要承認） |
| 配置 | `scene.place`、`scene.move`、`scene.rotate`、`scene.duplicate`、`scene.delete` |
| 機構・物性 | `joint.create`、`joint.modify`、`physics.set_material` |
| 試験 | `sim.run_batch`、`sim.get_results` |

`scene.*` と `joint.*` は Rocky の設計文書を操作する。Core に届くのは `core.*` と `sim.*` だけで、[Coreとの接続](../02-architecture/core-interface.md)の手順を通る。

一度に見せるのは依頼に必要なものだけにする。`ToolRegistry` は名前、説明、入出力スキーマ、権限、使えるモード、副作用、確認要否、制限時間、実行関数を持つ。権限と確認要否はサーバーが決める。

## 例：板を作る

```json
{
  "requestId": "example-001",
  "tool": "part.build",
  "arguments": {
    "name": "plate",
    "code": "PARAMS = {...}\ndef build(p): ...",
    "expect": {
      "plate": {"solids": 1, "bboxMm": [100, 60, 10], "holes": [{"diameterMm": 6, "count": 4}]}
    }
  }
}
```

```json
{
  "success": true,
  "state": "staged",
  "requestId": "example-001",
  "result": {
    "draftId": "plate-01",
    "measured": {
      "plate": {"solids": 1, "bboxMm": [100, 60, 10], "volumeMm3": 58654.42,
                "holes": [{"diameterMm": 6, "count": 4}]}
    },
    "mismatches": []
  }
}
```

```json
{
  "success": false,
  "state": "rejected",
  "requestId": "example-002",
  "error": {"code": "BUILD_FAILED", "part": "plate", "line": 8,
            "message": "fillet radius 40.0 is too large", "recoverable": true}
}
```

`staged` は未適用。確定したときだけ `committed` と版を返す。`mismatches` が残る案は確定の候補にしない。`requestId`、版、利用者、権限はサーバーの要求管理に結び付け、AIが書いた値を認可の根拠にしない。

## 入力検証

未登録の名前、不明なキー、型違い、非有限数、単位不足、範囲外、存在しない参照を拒否する。コードの長さ、生成数、応答サイズにも上限を設ける。読み取りツールに副作用を持たせない。エラーは、LLMには行番号と数値を、利用者には日本語の要約を返す。
