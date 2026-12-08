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
| S0 | `153ff494`（取り込み） | `git merge --no-ff origin/main`、`git merge-base --is-ancestor origin/main HEAD`、`uvx pytest -q tests`、`ruff check src tests` | 競合なし。U1 `8221893` が祖先。77件合格、ruff 合格。 |
| S1 | この行を追加したコミット | `uvx pytest -q tests -k 'packet_v2_rejects or packet_v2_requires or quality_gate_uses_campaign_authorities'`、`uvx pytest -q --tb=short tests`、`ruff check src tests` | Red で旧入力の通過や誤った検査理由を確認。Green は AC1〜AC3 の35件・全体91件合格、ruff 合格。packet と campaign は読み込んだものをプロンプトでも使う。 |
| S2 | この行を追加したコミット | `uvx pytest -q --tb=no tests -k document_binding_rejects_invalid_evidence`、`uvx pytest -q tests`、`ruff check src tests` | Red で6件の見逃しを確認。Green は全体100件合格、ruff 合格。実 Git の blob、内容の固定、外部実体への symlink、0バイト、重複、未起動と成果物の不変を検証。AC7 の `real_path` の記録は S6 で検証する。 |
| S3 | この行を追加したコミット | `uvx pytest -q --tb=no tests -k 'retired_spec_flags or packet_does_not_discover or release_help'`、`uvx pytest -q tests`、`ruff check src tests`、計画の廃止コードを対象にした2つの `rg` | Red で案内・help の旧挙動を確認。Green は全体107件合格、ruff 合格、検索の該当なし。廃止引数は設定より先に拒否し、モックの `spec-dock` は起動されない。 |
| S4 | この行を追加したコミット | `uvx pytest -q --tb=short tests -k delivery_preserves_inline`、`uvx pytest -q tests`、`ruff check src tests` | Red で空白・改行の欠落と非 UTF-8 の置換を確認。Green は全体111件合格、ruff 合格。モック間の切り替えで初回の入力と観点を再利用し、スナップショットの保存・未上書き・失敗時の片付けを検証。 |
| S5 | この行を追加したコミット | `uvx pytest -q --tb=short tests -k 'expected_sha_rejects or latest_only_advances'`、`uvx pytest -q tests`、`ruff check src tests` | Red で古い・無効な SHA の通過と `validated` の欠落を確認。Green は全体113件合格、ruff 合格。短縮 SHA は HEAD に解決し、未検証の実行は最新の記録を作成・更新しない。実物の digest を使うテストでは、モックの呼び出しログを fixture の `.git/info/exclude` に含めた。 |
| S6 | この行を追加したコミット | `uvx pytest -q --tb=short tests -k 'binding_meta_hashes or resume_binding_uses or failed_run_persists or document_binding_accepts or original_inputs_after'`、`uvx pytest -q tests`、`ruff check src tests` | Red で9件の記録・省略の不一致を確認。Green は対象9件・全体119件合格、ruff 合格。round・latest・failed-runs の版2記録、外部実体の `real_path`、順序によらないハッシュ、継続時だけの省略と除外文書を検証。 |
| S7 | この行を追加したコミット | `uvx pytest -q --tb=short tests -k pin_appends`、`uvx pytest -q -rs tests/test_pin.py`、`uvx pytest -q -rs tests`、`ruff check src tests` | Red で `pin` 未実装を確認。Green は対象15件、全体134件合格、skip なし、ruff 合格。packet の追記・置換・dry-run、書き込み失敗時の原本保持、3種別の `run` への連結と、実物の `validate-review.py --kind campaign` の exit 0 を検証。 |
| S8 | この行を追加したコミット | `uvx pytest -q --tb=short tests -k 'release_version or release_readme'`、`uvx pytest -q tests`、`ruff check src tests`、`uv run --project . review-run --version`、ビルド済み CLI の help、計画の `rg` | Red で旧版表示と旧入力の説明を確認。Green は全体134件合格、ruff 合格。ビルド済み CLI は `review-run 0.2.0` と表示。廃止引数はソースの拒否処理と README の移行節にだけ残る。 |

- U1 の実装で、Anthropic に渡す schema の変換、プロンプトの補強、入力の fail closed、`--no-response-note`、自動解決の停止、明示 `--spec-scope` の v2 パス解決と非推奨警告を確認した。仕様の修正が必要な食い違いはない。U1 は spec・code で非空白の文書を要求し、quality-gate は文書なしでも起動できる。0.2.0 では要件 R2・R3 と境界条件どおり、すべての kind で文書一覧を必須とし、0バイトの文書を受け付ける。
- テストは作業ツリー内の `UV_TOOL_DIR` と共有の `UV_CACHE_DIR` を指定して実行した。既定のツール保存先は sandbox で書き込み不可だった。

## コードレビュー

## 最終品質ゲート
- 合格（2026-12-08、1回目）。合格したコミット `e0674bfb4adacc30b4623a7180ffc4a488d0e306`（範囲 `8221893..e0674bf`、S0 の取り込み `153ff49` から S8 まで）。この記録は report.md だけを変える record-only コミットで追加した。
- campaign `.workbench/final-quality-gate/input-contract-0.2.0/campaign.json`（`validate-review.py --kind campaign` exit 0）。観点 functional-correctness・requirements-closure・test-adequacy、second_opinion none。closure は同じディレクトリの `closure.md`。
- レビュー: 導入済みの `review-run` 0.1.2 `--kind quality-gate`、Claude Opus 5.5 / medium（anthropic、API の枠が circuit_open のため subscription にフォールバック）、2人目なし。結果 `attempts/01/review.json`、検証 `review.check.json`（exit 0、coverage_complete、P0 0・P1 0・P2 1・P3 1）。レビュー前後の worktree digest は同じ（`fbcc3d00…`）。
- テスト: `uvx pytest -q tests` exit 0（134件合格）、`ruff check src tests` exit 0。manifest の検証（`--kind test-lane`）exit 0。
- P2（直さず、情報）: 未知の SESSION_ID を明示し provider を固定した `--resume <SID>` で、latest の記録を基準に文書本文を省略しうる（`src/review_run/runner.py:670-690`）。既定の `--resume` と provider auto では起きない。
- P3（直さず、情報）: 配信の準備の後の起動前エラー（`--output` の作成失敗・モデル未設定・枠なし）で使われないスナップショットのディレクトリが残る（`runner.py:712-743`）。
- 0.1.2 の review-run は版2の packet を読めないため、レビューの packet は 0.1.2 の YAML の形式で渡し、正本は campaign の authority_paths（requirement・design・plan と本人の決定 `review-run-fix-plan.md` の sha256 固定）にした。

## 逸脱と判断
- merge: agent。merge_permission: 本人が「今、このツールについてはあくまでもサブのツールであるため、私の承認なくあなたの方で品質ゲートクリアしているものについてはマージをしながら進めてください。」と述べた。日付 2026-12-08、出典：統括の会話（本人の指示）。対象は review-run の repository。plan.md の `merge: owner` の本文は変えず、この記録で上書きする。マージは統括が行う。

## 切り替え（S11、2026-12-08）
- 本人の了承：「実施してください。」（2026-12-08、統括の会話）。統括が実施した。
- 事前の確認：手元で動いている review-run は無かった。切り替え前の版は `review-run 0.1.2`（0.1.3 は導入していなかった）。戻し方は `uv tool install --force "review-run @ git+https://github.com/chemitaro/review-run.git@720544f"`。
- 入れ替え：`uv tool install --force "review-run @ git+https://github.com/chemitaro/review-run.git@215b50f4b5f55b415c8c13ea5f2938fb2820d2ce"`、`review-run --version` は `review-run 0.2.0`。
- 単位 B：`~/.agents`（`chemitaro/agents`）で `chemitaro/review-run-0.2.0-consumers`（`1dc6da4`）を main に `--no-ff` でマージ（`6fdbbb6`）し、push した。main で3つの skill の `tests/skill-contract.test.py` が合格。
- 単位 C：`~/.claude`（`chemitaro/.claude`）で `chemitaro/review-run-0.2.0-agents`（`16b7076`）を手元の main に `--no-ff` でマージ（`bcab358`）。main には本人の未 push のコミットが元からあるため、push はしていない。
- 確認（AC22）：`review-run pin --doc requirement=… --doc design=… --doc plan=…`（docs/specs/input-contract-0.2.0/ の3文書、Git 管理のため sha256 なし）→ `review-run run --kind spec --model claude-opus-5-5 --effort medium`。exit 0、validated true、`round-1.check.json` は valid・pass（P0 0・P1 0・P2 1）、meta に `spec_binding_version: 2` と3件の binding。API の枠が circuit_open のため subscription で実行。結果は `.workbench/spec-review/s11-switch-check/`（Git の外）。
