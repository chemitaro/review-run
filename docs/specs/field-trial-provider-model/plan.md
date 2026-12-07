---
種別: 実装計画書
ID: "field-trial-provider-model"
タイトル: "実地試用の不具合（schema・provider ごとのモデル・フォールバックの可視化）の修正"
状態: "draft"
最終更新: "2026-12-07"
依存: ["requirement.md", "design.md"]
---

# 実地試用の不具合の修正 — 実装計画

保証レベルは要件定義書（`requirement.md`）に書く。関門の既定はその保証レベルで決まる。

## 順序・依存
S1 → S2 → S3 → S4 → S5 → S6 の順に直列で進める。S2 の候補の構造（`Candidate`）を S3・S4 が使い、S4 の試行の記録を S3 の失敗の分類が埋めるため、並行しない。各ステップは TDD（先に失敗するテストを書く）。試行の記録（R11 の `attempts` の要約への出力）の土台は S1 で作り、S1〜S3 の reason_code の検査は要約の `attempts` で観測する。S4 は fallback・WARNING・秘密の伏せ・failed-runs・latest の条件を足す。既存のテストは、新しい契約（モデルの設定が必要）に合わせて直してよい。

## 実装step
| ID | 振る舞い | 受け入れ条件 | seam・観測 | 検証 | 完了条件 | レビューの区切り |
|---|---|---|---|---|---|---|
| S1 | Anthropic の経路が、最上位の `$schema` を除いた schema を渡し、structured_output のない応答を失敗にする（試行の記録の土台を含む） | AC1, AC2, AC3 | `cli.main` と、`$schema` を含む schema を拒む mock の Claude（引数を記録）、要約の `attempts` | `uvx pytest -q tests` | AC1〜AC3 の検査が通り、既存の検査も通る | いいえ |
| S2 | provider ごとのモデル・effort を設定と引数から解決し、未設定を除外して exit 64・3 を区別し、status に出す | AC4, AC5, AC6, AC17, AC20（exit 64 と 3 の順、status の exit 64） | config.toml の一時ファイルと mock の Claude・Codex の引数の記録、`status` の標準出力 | `uvx pytest -q tests` | AC4〜AC6・AC17 の検査が通る。コードに固定のモデル名がない（`rg -n "claude-opus-5-5\|gpt-6" src` が空） | いいえ |
| S3 | 候補の間のフォールバックが billing にかかわらず進み、起動の失敗・Codex の出力・Codex の resume・明示の session ID を正しく扱う | AC7, AC8, AC9, AC10, AC11, AC20（resume の失敗の2件の記録） | mock の CLI の呼び出しの記録、存在しない CLI のパス、古い出力を残す mock の Codex | `uvx pytest -q tests` | AC7〜AC11 の検査が通る | いいえ |
| S4 | 試行の記録・fallback の表示・秘密の伏せ・failed-runs・latest の更新条件 | AC12, AC13, AC14, AC15 | 標準出力・標準エラーの捕捉、meta・failed-runs・circuit のファイルの中身 | `uvx pytest -q tests` | AC12〜AC15 の検査が通る | いいえ |
| S5 | 前回の P0/P1 の引き継ぎが、整数の priority と severity を拾う | AC16 | `--with-prior` の白紙の起動で mock の Claude が受け取ったプロンプト | `uvx pytest -q tests` | AC16 の検査が通る | いいえ |
| S6 | README・config.example.toml・version（0.1.1）を新しい契約に合わせる | AC19 | 差分を読む、`review-run --version` | `uvx pytest -q tests && ruff check src tests && uv run --project . review-run --version` | 文書が R3〜R5・R10〜R16・R20 を説明し、作業ツリーのコードの version が 0.1.1 | いいえ |

## 関門
- 区切り: なし（すべてのステップの後、最終品質ゲートへそのまま進む）
- 最終品質ゲートの範囲: 開始のコミット（仕様の合格の記録のコミット）から最後のステップまで。`~/.config/review-run/config.toml` の更新（リポジトリの外）は含めず、報告に記録する
- 最終品質ゲートで足す観点: `test-adequacy`、`security`（秘密の伏せ、R14）
- test_commands:
  1. `uvx pytest -q tests`
  2. `ruff check src tests`
  3. AC18 の実 CLI の試験（設計の「検証の方法」のコマンド。`uv run --project` で作業ツリーのコードを使い、使い捨てのリポジトリで、Claude のサブスクリプションの枠・haiku・low）
- record_paths: `docs/specs/field-trial-provider-model/report.md`
- second_opinion: `chatgpt`（`standard` の既定は `none` だが、本人の依頼により足す。ChatGPT Latest / Extra High、Strict）
- merge: `owner`

## モデルと推論
- 仕様化（記録）: Opus 5.5 / effort は起動した側の設定のまま（起動した側: 本人のセッション）
- 実装担当: impl codex GPT-6.2 Sol（`gpt-6.2-sol`）/ medium（理由: 方針§2 の実装担当「テストで確かめられる実装。バックエンドなど」の standard の値）
- ステップの担当: S1, S2, S3, S4, S5 → impl、S6 → same-session（README・設定例などの文書を書くステップ）
- 同じセッション: S6 だけする（文書を書くステップ）。Orca が worker を起動できないときは、すべてのステップをこのセッションで実装し、理由を報告に書く
- spec-reviewer: Opus 5.5 / medium（ChatGPT Latest / Extra High を本人の依頼で並べる）、code-reviewer: なし（区切りなし）、quality-gate-reviewer: Opus 5.5 / medium（2人目: ChatGPT Latest / Extra High）

## 検証
- 開始時の基準（c1188be の時点、2026-12-07）: `uvx pytest -q tests` は 2 passed、`ruff check src tests` は既存の9件（`runner.py:322` の F541、tests の E741 ×8）。どちらも今回触るファイルにあるため、S1〜S5 で触るときに直し、最終品質ゲートでは 0 件にする。
- 各ステップ: `uvx pytest -q tests`。
- 最終品質ゲート: test_commands のすべてを同じコミットで流す。
- 回帰: 既存の2つのテストの流れ（API の枠の隔離、resume、白紙の起動、circuit、SpecDock の解決）は、モデルを設定に足したうえで通り続ける。

## rollback
修正前の版へ戻すには `uv tool install --force git+https://github.com/chemitaro/review-run.git@c1188be` を実行する。個人設定に足した `[providers.*]` は、修正前の版では読まれないので害はない。

## exit / handoff
- 完了の条件: 最終品質ゲートの合格、PR の作成、CI の確認（このリポジトリに CI がなければ、ないことを記録する）、本人のマージ。
- 導入: マージの後、本人の了承のうえで `uv tool install --force` で再導入し、`review-run status` でモデルが出ることを確かめる。
- 残るリスク: Codex の経路の実 CLI の試験はしない（OpenAI の利用枠を使うため）。Codex の `--output-schema` は後の変更。
