---
種別: 実装報告書
ID: "input-contract-0.2.0"
タイトル: "review-run 0.2.0 — 仕様書入力の契約の作り替え"
最終更新: "2026-12-08"
依存: ["plan.md"]
---

# review-run 0.2.0 — 仕様書入力の契約の作り替え — 報告

## レビュー記録
- 仕様レビュー: 合格（2026-12-08、1回目）。合格したコミット `331f13fdf1108f9742295d0846c583c4acebec82`。結果 `.workbench/spec-review/input-contract-0.2.0/round-1.json`、検証 `round-1.check.json`（`validate-review.py --kind spec` exit 0、P0 0・P1 0・P2 3・P3 0）。レビュー前後の worktree digest は同じ（`fbcc3d00…`）。
- 経路: `review-run run --kind spec` は Anthropic の経路が今の不具合（0.1.2 の schema の拒否）で失敗するため使わず、spec-review skill の予備の経路（読み取り専用の `spec-reviewer` subagent、Opus 5.5 / medium、YAML の packet）で行った（依頼書の指示）。
- P2（直さず、実装担当への申し送り）:
  1. R9「一度だけ読む」に対し、quality-gate の検証で `validate-review.py --campaign` が campaign と文書を読み直す。R9 の範囲はプロンプトの組み立て・観点・メタデータの記録で、外部の validator による合否の検査は含めないものとして実装する（契約は変えない）。
  2. S2 の完了条件の AC7 は、`real_path` の記録（S6）と配信（S4）に依る。S2 では固定（exit コードと起動しないこと）まで確かめ、AC7 の記録・配信の部分は S6 の完了時に確かめてよい。
  3. S10 の fixture の未追跡の `notes/decision.md` で worktree が dirty になる。repository の外（scratch の別のディレクトリ）に置くか、fixture の `.gitignore` で無視して、`worktree: clean` のまま確かめる。

## 実装の記録

| ステップ | コミット | 実行したコマンド | 結果 |
|---|---|---|---|

## コードレビュー

## 最終品質ゲート

## 逸脱と判断
