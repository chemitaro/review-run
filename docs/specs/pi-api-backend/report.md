---
種別: 実装報告書
ID: "pi-api-backend"
タイトル: "review-run 0.3.0 — Pi による API クレジット共通バックエンドと読み取り専用 Git 拡張"
最終更新: "2026-12-09"
依存: ["plan.md"]
---

# review-run 0.3.0 — Pi による API クレジット共通バックエンドと読み取り専用 Git 拡張 — 報告

## レビュー記録
- 仕様レビュー: 合格（1回目、2026-12-09）。合格したコミット `02cf465d63a94d1d8e8d6ae8c44483e4904565fa`（`requirement.md`・`design.md`・`plan.md`）。`review-run 0.2.0` `--kind spec`、Opus 5.5 / medium（anthropic、subscription。API の枠は `circuit_open` で飛ばした）。結果 `.workbench/spec-review/pi-api-backend/round-1.json`、検証 `round-1.check.json`（`status: pass`、`valid: true`）、meta `round-1.meta.json`。P0 0・P1 0・P2 1・P3 0。
  - P2（実装担当への申し送り）: 明示の `--resume <SESSION_ID>` で meta が見つからない（`explicit_owner is None`、`--provider` 指定時だけ許される）とき、設計「経路の比較（resume）」の比較相手が未定義。実装では 0.2.0 の挙動（`explicit_owner is None` なら指定 ID をそのまま返す。`tests/test_review_run.py` の `sess-explicit-999` が固定）を残し、バックエンドの比較は見つけた meta があるときだけ行う。Pi の候補では、そのうえで `find_pi_session_file` が見つけられなければ白紙で起動する。

## 実装の記録

| ステップ | コミット | 実行したコマンド | 結果 |
|---|---|---|---|
| S0 | `acbdf03cf4a3f052324e56046bccb87b4d3ef6a1` | `uvx pytest -q tests`、`ruff check src tests`、`node --version`、`node --test tests/pi_extensions/`、`uv build --wheel --out-dir .workbench/build`、隔離した `npm install --prefix .workbench/pi --ignore-scripts --no-audit @mariozechner/pi-coding-agent@0.73.1`、Pi の `--version`・`--help`、合成 HTTP 429 による SDK の `APIError.generate` の確認 | 基準 `ff721c314dd3fb028eb8a72e9b6fd98057818acc` で pytest 134 件合格、ruff 合格、Node v24.14.0。Node の拡張テストは対象ディレクトリが未作成のため exit 1。0.2.0 の wheel はビルド成功。Pi 0.73.1 の `--help` は exit 0 で、S0 指定の全オプションと `--provider`・`--model` を確認。U1 の結果は下記。 |
| S1 | 本行を追加したコミット | `uvx pytest -q --tb=short tests -k credit_balance`、`uvx pytest -q tests`、`ruff check src tests` | Red は Claude・Codex と大文字・小文字の全4ケースが `cli_failed`。Green は全4ケースで `quota_exhausted`、provider の circuit が開き、公式 CLI のサブスクリプションに切り替わった。全138件合格、ruff 合格。 |

- U1。Pi 0.73.1 のインストールで解決した `openai` SDK 6.26.0 の `APIError.makeMessage` は、ネストされた `error.message` があればその文に HTTP ステータスを付け、`error.code` は `APIError.code` に別途保持する。Pi の `@mariozechner/pi-ai` 0.73.1 の `openai-responses.js` は、SDK の例外から `error.message` を `output.errorMessage` に格納する。
- 合成 HTTP 429 で、`error.code` のみに `credit_balance_exhausted` を置くと、SDK は `APIError.code` にコードを保持し、`APIError.message` は `429 You have exhausted your credit balance` になった。この合成の文は 0.2.0 の枯渇パターンにも一致しなかった。本文にコードを含めた場合と、本文がなくエラーオブジェクト全体が文字列化された場合は、出力の文にコードが現れた。実際のクレジット枯渇時に OpenAI が返す本文は未確認。

## コードレビュー

## 最終品質ゲート

## 逸脱と判断

- U1 は統括が案 (a) を承認し、承認済み仕様で S1〜S10 を進める。Pi のエラー文と標準エラーのどちらにも枯渇パターンが現れない場合は、同じ実行で公式 CLI を含む次の候補に進むが、月次 circuit は開かない。U2 で実 API の文面を確認した後、必要に応じて 0.3.1 で検知パターンを追加する。
