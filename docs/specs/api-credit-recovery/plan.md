---
種別: 実装計画書
ID: "api-credit-recovery"
タイトル: "API クレジットの枠の失敗の判定・自動停止の確かめ直し・切り替えの表示・Claude 5 系の Pi 対応"
状態: "draft"
最終更新: "2026-12-18"
依存: ["requirement.md", "design.md"]
---

# API クレジットの枠の失敗の判定・自動停止の確かめ直し・切り替えの表示・Claude 5 系の Pi 対応 — 実装計画

保証レベルは `standard`（`requirement.md`）。方式は `sdd`（原因は残っている記録と直接の試行で確かめ済みで、残る観測は実装の後の実地の確認 AC11 だけ）。

## 順序・依存

1つの PR。実装担当の1セッションが S1 → S8 を順に行う。S1 の判定の後に S2 の自動停止、S3 の表示は S1・S2 の結果を使う。S4（拡張）は Python と独立だが、起動の引数の検査が S1 の mock を使うため後ろに置く。S5 で文書と版、S6 で実地の確認。S6 で見つかった F5 を S7 で直し、S8 で実地の確認をやり直す（S6 は記録として残す）。各ステップは先に失敗する検査を書いて Red を確かめ、最小の変更で Green にする（`tdd`）。

## 実装step

| ID | 振る舞い | 受け入れ条件 | seam・観測 | 検証 | 完了条件 | レビューの区切り |
|---|---|---|---|---|---|---|
| S1 | 上限・残高切れの文言だけを枯渇と判定し、Pi の応答の失敗を `api_error` に分け、詳細から URL を除く | AC1, AC2, AC3, AC9 | `is_quota_exhausted_error` の単体、mock の pi（spend limit の文、標準エラーだけの文言、`stopReason` の error・aborted、exit 0 以外）、要約・circuit のファイル・標準エラー | `uvx pytest -q tests -k 'quota_patterns or pi_spend_limit or pi_api_error'` → `uvx pytest -q tests` | 新しい検査が通り、既存の検査が新しい判定に合わせて通る（汎用の文言を使っていた既存の検査は、R1 の文言に置き換える） | いいえ |
| S2 | 自動停止が間隔の後に試し直し、成功で閉じ、枯渇で開き直す。間隔を設定でき、旧版のファイルを読める | AC4, AC5, AC6 | `Clock` の差し替え、`REVIEW_RUN_STATE_DIR`、一時の `config.toml`、mock の pi の呼び出しの記録、circuit のファイル | `uvx pytest -q tests -k 'circuit_recheck or recheck_hours or legacy_circuit'` → `uvx pytest -q tests` | 新しい検査が通り、月の切り替えに頼っていた既存の検査が間隔の振る舞いに置き換わって通る | いいえ |
| S3 | API クレジットを使わなかった実行の要約・meta・標準エラーに `api_credit_fallback` が出て、`status` に `last_api_credit` と `next_check_at` が出る | AC7, AC8 | 要約の JSON、meta、標準エラー、`status` の標準出力、`api-credit-<provider>.json`、mock の生の文・URL・キーの不在 | `uvx pytest -q tests -k 'api_credit_fallback or last_api_credit'` → `uvx pytest -q tests` | 新しい検査が通り、既存の要約・meta の検査が通る | いいえ |
| S4 | Pi が Claude 5 系に adaptive thinking と effort を送る | AC10 | `tests/pi_extensions/anthropic_thinking_core.test.ts`（`tests/pi_extensions/index.js` に登録する）、mock の pi が受け取る `-e` と `REVIEW_RUN_PI_EFFORT`、実の Pi の `--help` | `node --test tests/pi_extensions/` → `uvx pytest -q tests -k pi` → `pi --no-extensions -e src/review_run/pi_extensions/readonly_git.ts -e src/review_run/pi_extensions/anthropic_thinking.ts --tools read,grep,find,ls,git_readonly --help`（`PI_CODING_AGENT_DIR` は一時ディレクトリ、`PI_OFFLINE=1`） | 検査が通り、実の Pi が 0 で終わり拡張の読み込みのエラーがない | いいえ |
| S5 | README・`config.example.toml`・版 0.8.0 が新しい仕組みを説明する | AC12 | `rg`、差分を読む、`uv run --project . review-run --version` | `uvx pytest -q tests && ruff check src tests && node --test tests/pi_extensions/ && uv run --project . review-run --version && git diff f592237 -- . ':!docs/specs' \| rg -n 'sk-[A-Za-z0-9]{8,}\|/Users/\|@hotmail\|org-[A-Za-z0-9]{8,}\|key_[A-Za-z0-9]{8,}'`（最後の `rg` は何も出ないこと） | 版が 0.8.0（`pyproject.toml`・`__init__.py`）。README に R1〜R10（判定の文言、`api_error`、確かめ直しの間隔と設定、旧版のファイル、`api_credit_fallback`、`last_api_credit`、URL の除去、Claude 5 系の拡張）。設定例に `circuit_recheck_hours`。`cli.py` のヘルプの月単位の自動停止の文言が新しい動きに合う | いいえ |
| S6 | 実地: 作業ツリーの版で Anthropic の API クレジットの枠が Pi で成功する | AC11 | 本人の設定のまま、作業ツリーの版で小さな code レビュー（このブランチの1コミットの範囲）を `--provider anthropic` で1回。meta の `billing_tier`・`backend`・`attempts`、`status` の `last_api_credit` | `uv run --project <worktree> review-run run --kind code --repo <worktree> --packet <packet> --provider anthropic --review-dir <worktree>/.workbench/verify/anthropic-api-credit` の後に meta を読む | meta が `billing_tier: api_credit`、`backend: pi`、`attempts[0].outcome: succeeded`。結果のパスと meta の抜き出しを報告に書く（キー・個人のパスは書かない）。失敗したら直さずに失敗の `reason_code` と標準エラーの1行を報告して止まる | いいえ |
| S7 | Pi のプロンプトに契約の出力の schema の全文と expected_sha の指示が入る | AC13 | mock の pi が受け取る標準入力（白紙・`--resume`）、mock の claude・codex のプロンプト | `uvx pytest -q tests -k pi_prompt_schema` → `uvx pytest -q tests` | 新しい検査が通り、既存の検査が通る。README の Pi の節に R12 を書く | いいえ |
| S8 | 実地（再）: 作業ツリーの版で Anthropic の API クレジットのレビューが検証まで通る | AC11 | S6 と同じ方法で、検証まで通るまで2回まで（D5。超えるなら止まって依頼元へ）。meta の `billing_tier`・`backend`・`attempts`・`validation_exit_code`、`.check.json` | S6 と同じコマンド（`--review-dir` は新しい空のディレクトリ）の後に meta と `.check.json` を読む | meta が `billing_tier: api_credit`、`backend: pi`、`attempts[0].outcome: succeeded`、`validation_exit_code` が 0 か 10。失敗したら直さずに報告して止まる | いいえ |

## 関門

- 区切り: なし（すべてのステップの後、最終品質ゲートへそのまま進む）。
- 最終品質ゲートの範囲: 開始のコミット `f592237` から最後のステップまで。S6 の実地の記録（`.workbench`）と本人の環境（`~/.config`、`~/.local/state`）は含めず、報告に記録する。
- 最終品質ゲートで足す観点: `test-adequacy`、`security-baseline`（キーと ID を記録や出力に出さない）、`compatibility-regression`（旧版の circuit のファイル、既存の要約・meta の利用者）、`reliability-recovery`（自動停止の状態の遷移）。
- test_commands:
  1. `uvx pytest -q tests`
  2. `REVIEW_CONTRACT_DIR="$HOME/.agents/libexec/review-contracts" REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract`
  3. `ruff check src tests`
  4. `node --test tests/pi_extensions/`
  5. `git diff --check f592237 HEAD`
- record_paths: `docs/specs/api-credit-recovery/report.md`。レビュー実行規則 §7 に従い `.workbench/review-records/api-credit-recovery/report.md` に積み、すべてのレビューとテストの後に記録だけのコミットで一度写す。
- second_opinion: `none`（`standard` の既定）。
- merge: `owner`（`standard` の既定。マージは CTO が行う、統括の依頼書）。

## モデルと推論

方針（`~/.agents/libexec/model-effort/policy.md`、表の最終確認 2026-12-18）と統括の依頼書（12-18）で選ぶ。

- 仕様化（記録）: Claude Opus 5.5 / high（起動した側: 統括。この作業単位の進行担当として。Orca の設定 `model=claude-opus-5-5 effort=high`）。
- 実装担当: impl claude Opus 5.5 / medium。方針 §2 の standard の実装担当（テストで確かめられる実装）は GPT-6.3 Astra / medium だが、統括の依頼書の「Codex の週の枠が厳しいので、OpenAI の担当を使う場面は最小にしてよい（理由を記録）」により、同じ役割の Claude の値（方針 §2 の文書の実装担当の行と同じ Opus 5.5 / medium）に置き換える（方針 §1 の5）。
- 最終品質ゲート担当（Phase C）: claude Opus 5.5 / medium（実装担当と同じ選択基準。方針 §2 の standard の「ホスト側実行時は Opus 5.5 / medium 可」）。
- ステップの担当: S1, S2, S3, S4, S5, S6, S7, S8 → impl。
- 実装の会社: Anthropic（全ステップが Opus 5.5）。
- レビュアー:
  - 仕様レビュー 合否: anthropic `claude-opus-5-5` / high（review-run）。方針では仕様作成（Opus 5.5）と逆の GPT-6.3 Astra / high だが、上の Codex の週の枠の理由で Opus 5.5 / high に置き換える。同じ会社のレビューになる弱さは、常設の Gemini の追加と、最終品質ゲートの合否を OpenAI にすることで補う。追加: なし（通常の追加）。
  - コードレビュー: なし（区切りなし）。
  - 最終品質ゲート 合否: openai `gpt-6.3-astra` / medium（review-run。実装と逆）。OpenAI の担当はこの1か所だけにする。追加: なし（`second_opinion: none`）。
  - 常設の追加（全レビュー共通）: google / gemini-web / `neon`（Gemini 4 Neon、effort の指定なし）。共有キューで予約する。結果が取れないときは理由を記録し、ほかの担当で決める。
- 課金の経路は review-run の `config.toml` に任せ、レビューで `--billing` を指定しない（S6 の実地の確認も指定しない）。

## 検証

- 受け入れ条件は各ステップの検査と S8 の実地で確かめる（S6 の実地は F5 の発見の記録として残す）。
- 回帰: 既存の全検査（595件、12-18 の開始のコミットで exit 0、約7分）、`real_contract`、ruff、拡張の node の検査が通り続ける。

## rollback

`uv tool install --force git+https://github.com/chemitaro/review-run.git@f592237`（0.7.0）。0.7.0 は新しい形の circuit のファイル（`month` がない）を「月が違う」として閉じているとみなすので、戻しても API クレジットの枠を試す（害はない）。`api-credit-<provider>.json` と `circuit_recheck_hours` は 0.7.0 が読まないので害はない。

## exit / handoff

- 完了: S1〜S8 が終わり、最終品質ゲートに合格し、PR のチェックが緑で、CTO がマージできる状態。
- 残るリスク: U1（Anthropic の usage limits の文は未確認）。OpenAI の API クレジットは、本人の上限の間は使われない（正しい動き）。
