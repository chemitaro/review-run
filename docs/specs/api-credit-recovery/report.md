---
種別: 実装報告書
ID: "api-credit-recovery"
タイトル: "API クレジットの枠の失敗の判定・自動停止の確かめ直し・切り替えの表示・Claude 5 系の Pi 対応"
最終更新: "2026-12-18"
依存: ["plan.md"]
---

# API クレジットの枠の失敗の判定・自動停止の確かめ直し・切り替えの表示・Claude 5 系の Pi 対応 — 報告

## レビュー記録
- 仕様レビュー: 合格（2026-12-18、2回目）。合格したコミット `f771fb850df9d775ea9f12820f343a2de2548501`（`requirement.md`・`design.md`・`plan.md`）。
  - 合否担当: review-run `--kind spec`、anthropic `claude-opus-5-5` / high（課金は config.toml に任せた。meta は anthropic/subscription。API クレジットの枠は Pi の 400 で `cli_failed` → サブスクリプション）。1回目 pass（P0 0・P1 0・P2 2・P3 1、結果 `.workbench/spec-review/api-credit-recovery/round-1.json`）、2回目 pass（`--resume`、指摘 0、`round-2.json`、`round-2.check.json`）。
  - 常設の追加: google gemini-web `neon`（共有キュー）。1回目 fail（P1 1: `_invoke_pi` の判定の分岐が R2・R3 と矛盾。`gemini/spec-g1.json`）→ 設計と要件を直した（コミット `f771fb8`）。2回目 pass（指摘 0、`gemini/spec-g2.json`、`gemini/spec-g2.check.json`）。
  - 合否担当を仕様作成（Opus 5.5）と同じ会社にした理由: 統括の依頼書の「Codex の週の枠が厳しいので OpenAI の担当は最小に」（plan の「モデルと推論」）。
  - P2・P3（合否担当1回目）: P2 2件（判定の食い違い＝Gemini の P1 と同根、index.js への登録）、P3 1件（cli.py のヘルプ）。いずれも f771fb8 で直した。

- 仕様の変更（S6 の F5 を受けて。specify の7）: 合格（2026-12-18）。合格したコミット `1f9f97dc3a9b669b9d8217c2907fd2eb94b6abda`（`requirement.md`・`design.md`・`plan.md`。変更は `1ff4c86`・`1f9f97d`）。
  - 合否担当: anthropic `claude-opus-5-5` / high（同じセッションを `--resume`）。3回目 fail（P1 1: S8 の2回目の有料の実地が要件の費用の制約（1回）と矛盾。P2 1: 完了条件と R11 の範囲）→ 本人の承認（統括経由、D5）を要件に記録し、計画を直した（`1f9f97d`）。4回目 pass（指摘 0、`round-4.json`、`round-4.check.json`）。
  - 常設の追加（Gemini）: 取れなかった。3回目は前の系列の続きで preview が `unsafe_input`（前回の回答の後の実装の差分の `runner.py` の `api_key: str,` が秘密の形の検査に一致。誤検知）で、送らずに予約を取り消した。新しい系列（`change-1/gemini/`）の4回目は preview に通ったが、送る前に `USER_ACTION_REQUIRED`（`not_sent`、ブラウザで本人の操作が要る）で終わった。規則（review-execution §1 の6）により自動で再試行せず、合否担当の結果で決めた。

## 実装の記録

| ステップ | コミット | 実行したコマンド | 結果 |
|---|---|---|---|
| 基準 | `f592237`（`git archive` で `.workbench/implement/api-credit-recovery/base-tree` に展開） | `uvx pytest -q tests`、`real_contract`、`ruff check src tests`、`node --test tests/pi_extensions/` | 595 passed、95 passed、合格、9 pass（既存の失敗なし。`.workbench/implement/api-credit-recovery/start.md`） |
| S1 | `ca33098` | Red: `uvx pytest -q tests -k 'quota_patterns or pi_spend_limit or pi_api_error or ...'`（14 failed）→ Green: `uvx pytest -q tests -k 'quota_patterns or pi_spend_limit or pi_api_error'` 19 passed、`uvx pytest -q tests` 615 passed、`ruff check src tests` 合格 | 合格 |
| S2 | `f26a108` | Red: `-k 'circuit_recheck or recheck_hours or legacy_circuit'`（11 failed）→ Green: 同 14 passed、`uvx pytest -q tests` 626 passed（ステップの状態の写しで実行）、ruff 合格 | 合格。既存の `test_pi_credit_exhausted_fallback_and_monthly_retry` を間隔の検査に置き換え、`test_status_resolves_settings_without_legacy_circuit_reason` の旧版ファイルに `tripped_at` を足した（R6 で `tripped_at` なしは閉） |
| S3 | `a6a4e29` | Red: `-k 'api_credit_fallback or last_api_credit'`（2 failed）→ Green: 3 passed、`uvx pytest -q tests` 629 passed（写しで実行）、ruff 合格 | 合格。既存の `test_quota_fallback_is_visible_in_stdout_stderr_and_meta` の WARNING の行の期待に R7 の行を足した |
| S4 | `d0aba19` | Red: `node --test tests/pi_extensions/`（モジュールなしで 1 fail）、`-k 'pi_launch or pi_receives'`（3 failed）→ Green: `node --test tests/pi_extensions/` 13 pass、`uvx pytest -q tests -k pi` 124 passed、実の Pi 0.73.1 の `pi --no-extensions -e readonly_git.ts -e anthropic_thinking.ts --tools ... --help`（`PI_CODING_AGENT_DIR` は一時、`PI_OFFLINE=1`）exit 0・エラーなし、ruff 合格 | 合格。ただし対照として、存在しないモジュールを import する拡張でも `--help` は exit 0 でエラーを出さなかった。`--help` は拡張の読み込みの誤りを示さないので、読み込みの証拠は S6 の実地で補う |
| S5 | `2a54add` | 先に `test_release_help_explains_pi_api_backend` に R1〜R10 の文言・0.8.0 の検査を足し、`uvx pytest -q tests -k 'release or version'` 31 passed。検証: `uvx pytest -q tests` 630 passed、`ruff check src tests` 合格、`node --test tests/pi_extensions/` 13 pass、`uv run --project . review-run --version` → `review-run 0.8.0`、`git diff f592237 -- . ':!docs/specs' \| rg ...` は1回目にテストのダミーの ID `org-fixture0000` に一致したため `org-fixture` に縮め、再実行で出力なし（exit 1）。関連の検査 `-k 'spend_limit or last_api_credit or api_credit_fallback'` 4 passed | 合格。`uv run` が作った `uv.lock`（追跡外）は消した |
| S6 | `2a54add`（実地、コミットなし） | `uv run --project <worktree> review-run run --kind code --repo <worktree> --packet <worktree>/.workbench/verify/packet.json --provider anthropic --review-dir <worktree>/.workbench/verify/anthropic-api-credit`（`--billing`・`--model`・`--effort` なし、1回だけ。範囲 `f771fb8..ca33098`）、その後 `review-run status` | AC11 の条件は満たした: meta `billing_tier: api_credit`、`backend: pi`、`attempts[0]`: anthropic/pi/api_credit/fresh/`succeeded`/exit 0（model `claude-opus-5-5`、effort `medium`、cost_usd 約 0.32）。`status` の anthropic の `last_api_credit` は `succeeded`・`pi`・`claude-opus-5-5`、自動停止は閉。ただし実行全体は exit 20: `validate-review.py` が `$: missing required property 'reviewed_sha'`（Pi の応答の JSON に `reviewed_sha` がない。review_status は pass・指摘 0）。直さずに報告する |
| S7 | `d0a094c` | Red: `uvx pytest -q tests -k pi_prompt_schema`（1 failed、節がない）→ Green: 同 1 passed、`-k 'pi_prompt_schema or pi_'` 64 passed、`-k 'release or pi_prompt_schema'` 17 passed。検証: `uvx pytest -q tests` 631 passed、ruff 合格、node 13 pass、秘密の rg は出力なし、`git diff --check f592237` exit 0 | 合格。README の Pi の節・`cli.py` のヘルプ・設定例に R12 を書き、release の検査に足した |
| S8 | `d0a094c`（実地、コミットなし） | S6 と同じコマンドを `--review-dir <worktree>/.workbench/verify/anthropic-api-credit-2` で1回（D5 の2回のうち1回目で通った） | AC11 合格: `billing_tier: api_credit`、`backend: pi`、`attempts[0]` anthropic/pi/api_credit/fresh/`succeeded`/exit 0、`validation_exit_code: 0`、check `status: pass`・`valid: true`・P0〜P3 0・`reviewed_sha` = `d0a094c`。全体 exit 0、標準エラーは空、cost_usd 約 0.50 |

## コードレビュー
区切りなし。

## 最終品質ゲート

キャンペーン `api-credit-recovery`（schema 3、standard、`second_opinion: none`、範囲 `f592237..HEAD`、観点 functional-correctness・requirements-closure・test-adequacy・security-baseline・compatibility-regression・reliability-recovery）。合否担当は openai `gpt-6.3-astra` / medium（review-run、課金は config.toml に任せた）。

| attempt | 候補 | 合否担当 | テスト | Gemini（neon） |
|---|---|---|---|---|
| 01 | `d0a094c` | exit 10（P1 2件・P2 1件、coverage 完全）。meta: provider openai、billing_tier subscription（attempts: openai/pi/api_credit `cli_failed` → openai/codex/subscription 成功。実行した review-run は導入済みの 0.7.0 で、OpenAI のキーは上限に達したまま。D2 のとおり） | 5件すべて exit 0（pytest 631 passed） | 取れず: preview が `unsafe_input`（未送信。入力は変えず、予約を取り消した） |
| 02 | `22eefe1` | exit 0（P0〜P3 0、前回の P1 2件 closed、`--resume`・`--prior`）。meta: provider openai、billing_tier subscription（attempts は 01 と同じ形、継続で成功） | 5件すべて exit 0（pytest 633 passed、real_contract 95 passed） | 取れず: 同じく `unsafe_input` |

- FQG-001（P1、compatibility-regression）: 判定の文言の表を課金の枠で共有していたため、サブスクリプションで 0.7.0 の汎用の文言（`quota exceeded` など）だけの失敗が `quota_exhausted` から `cli_failed` に変わり、継続の失敗の後に白紙の再試行が増えていた。`classify_failure` に課金の枠を渡し、サブスクリプションは 0.7.0 の表（`SUBSCRIPTION_QUOTA_PATTERNS`）のまま、API クレジットの枠だけ R1 の表で判定するように直した（`22eefe1`）。
- FQG-002（P1、reliability-recovery）: 成功後に自動停止のファイルを消せない（`PermissionError` など）と例外が伝わり、API クレジットで得たレビューの結果が保存されなかった。`close_circuit` は `OSError` を標準エラーに1行出して続けるように直した（`22eefe1`）。
- Red → Green: `test_generic_quota_words_keep_the_subscription_classification`（修正前はサブスクリプションが `cli_failed`）、`test_pi_success_is_kept_when_the_circuit_cannot_be_closed`（修正前は `PermissionError`）。README の判定と自動停止の説明を合わせた。
- P2（記録のみ）: FQG-003 `circuit_recheck_hours` に極端に大きな有限の値（例 100000000）を入れると日時の計算が溢れ（`OverflowError`）、`status` や枯渇の後の切り替えが異常終了する。
- Gemini: 両 attempt とも preview が `unsafe_input`。差分の型注釈（`api_key: str` など）や鍵の環境変数名が秘密の形の検査に一致した誤検知と推定（CLI は該当箇所を示さない）。入力を削らず、送らず、合否は合否担当とテストで決めた。
- 合格のコミット: `22eefe1`。作業ツリーにあった追跡外の `uv.lock`（`uv run --project .` の生成物）は、clean の判定のためゲートの記録の場所へ退避した。

## 実地の確認

- S6（AC11、2026-12-18T09:38Z）: 作業ツリーの版 0.8.0（`2a54add`）、本人の設定のまま `--provider anthropic`。結果 `.workbench/verify/anthropic-api-credit/round-1.json`・`.meta.json`・`.check.json`、要約 `.workbench/verify/s6-summary.json`、標準エラーは空。
- meta の抜き出し: `billing_tier: api_credit`、`backend: pi`、`attempts: [{provider: anthropic, backend: pi, billing_tier: api_credit, model: claude-opus-5-5, effort: medium, mode: fresh, outcome: succeeded, reason_code: null, cli_exit_code: 0}]`、`validation_exit_code: 20`。
- 見つけたこと（この計画の範囲外。直していない）: Pi の経路は出力の schema を強制せず、プロンプトは schema のパスを示すだけなので、応答の JSON に `reviewed_sha` がなく検証が exit 20 になった。公式 CLI（`--json-schema` など）では起きない。Pi の経路で合格の結果を得るには、プロンプトに必須の項目（`reviewed_sha` = expected_sha）を明示するなどの別の作業が要る。
- 状態のディレクトリ: `api-credit-anthropic.json` が新しくできた（review-run が書く記録）。自動停止のファイルは作っても消してもいない。`uv run` が作った `uv.lock` は消した。

- S8（AC11、2026-12-18）: 版 0.8.0（`d0a094c`）、本人の設定のまま `--provider anthropic`、1回目で通過。結果 `.workbench/verify/anthropic-api-credit-2/round-1.json`・`.meta.json`・`.check.json`、要約 `.workbench/verify/s8-1-summary.json`。meta: `billing_tier: api_credit`、`backend: pi`、`attempts: [{provider: anthropic, backend: pi, billing_tier: api_credit, model: claude-opus-5-5, effort: medium, mode: fresh, outcome: succeeded, reason_code: null, cli_exit_code: 0}]`、`validation_exit_code: 0`、`api_credit_fallback: null`。check: `status: pass`、`valid: true`。

## 逸脱と判断

- HEAD `d0a094c` の test_commands: 1 `uvx pytest -q tests` 631 passed、2 `real_contract` 95 passed、3 ruff 合格、4 node 13 pass、5 `git diff --check f592237` exit 0。

- HEAD `2a54add` の test_commands: 1 `uvx pytest -q tests` 630 passed（S5 の検証、`org-fixture` への縮めの前。縮めの後は関連 4 passed）、2 `real_contract` 95 passed、3 ruff 合格、4 node 13 pass、5 `git diff --check f592237 HEAD` 出力なし exit 0。

- 基準の取り方: 最初に作業ツリーで基準を流したが、編集と並行になり子プロセス経由で新しいコードを読みうるため止めて破棄し、`f592237` の写しで取り直した。
- 各ステップの全件の検査は、マシンの負荷（load 約40）で1回 8〜9 分かかるため、ステップの状態の写し（`.workbench/implement/api-credit-recovery/snap-s2`・`snap-s3`）で流し、その間に次のステップを作業ツリーで進めた。コミットした内容は写しと同じ（`cmp` で確認）。
- S4 のコミット `d0aba19` の本文に、git-autocommit が生成した語「toegevoegd」が混ざった。履歴を書き換えないため、そのままにした。
