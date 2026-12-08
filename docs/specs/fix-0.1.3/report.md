---
種別: 実装報告書
ID: "fix-0.1.3"
タイトル: "review-run 0.1.3（止血）：spec・code の schema の拒否と、仕様書の無いレビューを止める"
最終更新: "2026-12-08"
依存: ["plan.md"]
---

# review-run 0.1.3（止血） — 報告

## レビュー記録
- 仕様レビュー: 合格。合格したコミット `31426d09c2b2b8b5669f08373c60ef739a5c1a52`（requirement.md・design.md・plan.md）。2026-12-08、1回目で合格（P0 0、P1 0、P2 0、P3 1）。
  - 経路：`review-run run --kind spec` はこの仕様が直す不具合（Anthropic の経路での schema の拒否）で失敗するため、spec-review skill の予備の経路で、読み取り専用の `spec-reviewer` subagent（Claude Opus 5.5 / medium）に同じ packet（`.workbench/spec-review/fix-0.1.3/packet.yaml`）を渡して実行した。
  - 結果：`.workbench/spec-review/fix-0.1.3/round-1.json`、検証 `round-1.check.json`（`validate-review.py --kind spec` exit 0、valid）。レビューの前後で worktree は clean のまま。
  - P3（情報のみ、修正しない）：design.md の入力の検査が R6・R7 より広い（`--spec-dir` に候補のファイルが無いとき、campaign の `authority_paths` の型が不正なときも kind を問わず exit 64）。実装では設計に従い、この2つの exit 64 を README の意図した非互換に含めること。quality-gate の回帰の観点（plan.md「検証」）もこの2つを例外として読む。

## 実装の記録
| ステップ | コミット | 実行したコマンド | 結果 |
|---|---|---|---|
| S1 | `9f37231` | `uvx pytest -q tests -k anthropic_receives_converted`、`uvx pytest -q --tb=short tests -k 'installed_contracts_convert or unconvertible_contract'`、`uvx pytest -q -rs tests`、`ruff check src tests`、`shasum -a 256 -c .workbench/implement/fix-0.1.3/contracts.sha256` | Red で未変換の引数と未拒否を確認。Green は全体 31 件合格、skip なし、ruff と実物 schema 6 件のハッシュ照合も合格。以降の `uvx` は作業ツリー内の `UV_TOOL_DIR` を使用。 |
| S2 | `07ce019` | `uvx pytest -q --tb=short tests -k fresh_prompt_explains`、`uvx pytest -q -rs tests`、`ruff check src tests` | Red で3種別の案内欠落を確認。Green は全体34件合格、skip なし、ruff 合格。 |
| S3 | `f33570d` | `uvx pytest -q --tb=no tests -k explicit_input_path_missing` ほか入力別の絞り込み、`uvx pytest -q -rs tests`、`ruff check src tests` | Red で欠落・破損入力の見逃しを再現。Green は全体58件合格、skip なし、ruff 合格。未起動・成果物未作成・latest 維持と sha256 不一致の exit 20 を確認。 |
| S4 | `2571b19` | `uvx pytest -q --tb=short tests -k 'require_nonblank or runs_without_documents or is_not_called_automatically or scope_failure_explains or scope_v2'`、`uvx pytest -q -rs tests`、`ruff check src tests` | Red で文書不足の通過・自動解決・v2 未対応を確認。Green は全体68件合格、skip なし、ruff 合格。明示 scope の再掲省略とスナップショット配信を確認。 |
| S5 | `7c8dd82` | `uvx pytest -q --tb=short tests -k response_note`、`uvx pytest -q -rs tests`、`ruff check src tests` | Red で自動・明示メモの記録欠落と排他指定の未実装を再現。Green は全体74件合格、skip なし、ruff 合格。再開・with-prior・自動取り込み停止・原本バイト列の SHA-256 を確認。 |
| S6 | この行を追加したコミット | `uvx pytest -q --tb=short tests -k 'release_version or release_help or release_readme'`、`uvx pytest -q -rs tests`、`ruff check src tests`、`python3 -m review_run.cli --version`・`run --help`（`PYTHONPATH=src`）、`shasum -a 256 -c .workbench/implement/fix-0.1.3/contracts.sha256` | Red で旧版表示と説明の欠落を確認。Green は全体77件合格、skip なし、ruff 合格。0.1.3 の版表示とヘルプを確認し、実物 schema 6 件は開始時の SHA-256 と一致。 |

## コードレビュー
区切りなし。

## 最終品質ゲート
- 合格。合格したコミット `c22ccb42aa158c1b938918d94de3432d629593ad`（範囲 `720544f..c22ccb4`）。2026-12-08、1回目（attempt 01）で合格。
- campaign：`.workbench/final-quality-gate/fix-0.1.3/campaign.json`（schema v2、`standard`、second_opinion `none`）。観点は `functional-correctness`・`requirements-closure`・`test-adequacy`・`compatibility-regression`（plan.md の `compatibility` をこの観点として扱った）。
- レビュー：導入済みの `review-run` 0.1.2 の `run --kind quality-gate`（anthropic、Claude Opus 5.5 / medium、新しいセッション）。`attempts/01/review.json`、`validate-review.py --kind quality-gate` exit 0（pass、coverage 完了、P0 0・P1 0・P2 0・P3 0）。
- テスト：`uvx pytest -q -rs tests` exit 0（77 件合格、skip なし）、`ruff check src tests` exit 0。`attempts/01/tests/manifest.json`、`validate-review.py --kind test-lane` exit 0。
- 前後で HEAD と作業ツリー（clean）は変わっていない。

## リリース前の実機確認
2026-12-08、合格コミット `c22ccb4` の作業ツリーで実施（AC18）。成果物は scratchpad と `.workbench` に置き、Git に入れていない。
1. schema の変換：`spec-review`・`code-review`・`quality-gate` の3つで `to_anthropic_output_schema` を実行し、いずれも exit 0（1542・1674・6210 バイト）。
2. `claude -p --model haiku --effort low --output-format json --json-schema ...`：3つとも exit 0、`is_error: false`（schema の拒否なし）。
   - quality-gate は手順どおりのプロンプト（"Return any minimal object."）で `structured_output` あり。
   - spec・code は同じプロンプトでは `is_error: false`・`subtype: success` だが、haiku が「40 文字の `reviewed_sha` が分からず、値を作れない」と答えて `structured_output` を返さなかった（StructuredOutput の道具は提示されており、schema は受理されている）。schema の受理だけを見る確認のため、プロンプトに `reviewed_sha`（HEAD の完全な SHA）とダミーの値で埋める旨を足して再実行し、2つとも `is_error: false`・`structured_output` あり。
3. `uv run review-run run --kind spec --repo . --slug fix-0.1.3-release-check --spec-dir docs/specs/fix-0.1.3 --provider anthropic --billing sub-only --model claude-opus-5-5 --effort low`（`review-run 0.1.3`）：exit 0。`round-1.check.json` は `valid: true`（pass、P0 0・P1 0・P2 0・P3 1）。subscription の経路で fallback なし。requirement・design・plan などが仕様書として渡された（`spec_bindings`）。結果は `.workbench/spec-review/fix-0.1.3-release-check/`。
- 判定：合格（20・64 なし、schema の拒否なし）。

## 逸脱と判断
- AC18 の手順2で、spec・code はプロンプトを補って再実行した（上の記録）。原因はモデルが架空の SHA を作るのを拒んだことで、schema の拒否ではない。実装の修正は要らないと判断した。
- `uv run` が作った追跡外の `uv.lock` は、実機確認の後に消した（この版では lock を管理しない）。
