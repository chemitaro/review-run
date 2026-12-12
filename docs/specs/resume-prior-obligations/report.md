---
種別: 実装報告書
ID: "resume-prior-obligations"
タイトル: "最終品質ゲートの再レビューで、検査が数える「前回の義務」をどの経路でもレビュアーに渡す"
最終更新: "2026-12-12"
依存: ["plan.md"]
---

# 最終品質ゲートの再レビューで、検査が数える「前回の義務」をどの経路でもレビュアーに渡す — 報告

## レビュー記録
- 仕様レビュー: 合格（2026-12-12）。合格したコミット `5b39937f1aef04ff08ab3290ebc4cc605230001e`（`requirement.md`・`design.md`・`plan.md`。決定の文書として単位1の `design.md`（sha256 `9951b03b68f7f5818c4180298e2ebd642759448dccc36589fe2e3db809d4346c`）を固定）。`review-run 0.3.0` `--kind spec`、openai GPT-6.2 Astra（`gpt-6.2-astra`）/ high（Codex、subscription。API の枠は使用上限で失敗）。round-1 から round-4 まで同じレビュアーのセッション（round-2 以降は `--resume`）。結果 `.workbench/spec-review/resume-prior-obligations/round-4.json`、検証 `round-4.check.json`（`status: pass`、`valid: true`）、meta `round-4.meta.json`。P0 0・P1 0・P2 1・P3 0。
  - 経過: round-1（`4ea5bd3`）fail P1 2・P2 3、round-2（`96736ad`）fail P1 1・P2 1・P3 1。第1の系列が収束せず convergence-escalation（`escalation/external-analysis.md`、`dossier.md`、ChatGPT Strict の回答 `escalation/chatgpt/answer.out`）→ 統括役が第2の系列を承認 → round-3（`45f343d`）fail P1 2・P2 1、round-4（`5b39937`）pass。各回の回答は `review-response.md`。
  - モデルの置き換え: 方針§2 の `spec-reviewer` は GPT-6.3 Astra / high だが、`gpt-6.3-astra` は Codex の ChatGPT アカウントで not supported（2026-12-12）。方針§1 の規則5で GPT-6.2 Astra / high にした（plan.md に記録）。最初の試行は機械的な失敗で、回数に数えない（`failed-runs/`）。
  - P2（実装担当・統括役への申し送り）: マージの後の手順4は、レビュアーの起動の後でも最後の検査の前に終わる 20（全候補の失敗で `failed_run_path` を返す、作業ツリーの digest の変化）では `round-<n>.check.json` ができない。そのときは要約の JSON（`failed_run_path`・`error`）と `round-<n>.meta.json`（あれば）を添える。

## 外部の相談
- ChatGPT Strict（統括役の事前の相談）: `.workbench/consult/chatgpt-answer.md`（`365fba4` で照合）。採った: 単位1のモードを呼ぶ（案1）、取得と検査に同じ前回を使う、全経路で欄を入れる、取れないときに止める、`next_obligations` を外す、どちらもない新しいセッションでも `--prior` を外さない（5.6節）、5.6節の明示のセッションIDの食い違い（R6）。採らなかった: 自動のやり直し・自動の補完（範囲外）、P1 → P2 の扱い（本人の判断。範囲外）。
- Gemini Task（統括役の事前の相談）: `.workbench/consult/gemini-answer.md`。上と同じ推奨で一致。テストの設計（4種類・0件・各経路・本物の契約）を plan に採った。
- ChatGPT Strict（収束しないときの分析、`96736ad`）: `.workbench/spec-review/resume-prior-obligations/escalation/chatgpt/answer.out`。根本原因は仕様の矛盾（第1回の修正の不変条件が設計に伝わっていない）。採った: `prior_expected`、handoff を写しから読む、`validation_exit_code` の整数の判定、`latest.meta.json` を二度読まない、写しの作成失敗で止める、`PriorContext` の不変条件、実地確認の成立条件（案 B）、2つのフェンスの解析。採否の表は `escalation/external-analysis.md`。
- Gemini Task（統括役の指示 msg_d552bf48e7d1 による相談、`96736ad`）: 依頼 `.workbench/consult/gemini-route/request.md`、回答 `answer.md`。5.6節の疑いを事実と判定（`runner.py` 838〜857・738〜751・1056行、`find_session_meta()` は無効・未検査の回も返す）、経路ごとの表を作成。採った: 上の ChatGPT と同じ P1 2件、共有テンプレートの記述の矛盾、`fetch_prior_obligations` の文字コード・`OSError`・`errors` の正規化、テストの表の不足（provider の間のフォールバック、pi の通常の新しいセッション、S6 の (e)、S8 の通常の新しいセッション）。`validate-review.py` がないときの 64 と 20 の違いは意図した差として design に明記した。
- `deep-research-use`: 使っていない（公開の情報が判断を変える論点がなかったため）。

## 実装の記録

| ステップ | コミット | 実行したコマンド | 結果 |
|---|---|---|---|

## コードレビュー

## 最終品質ゲート

## 逸脱と判断
