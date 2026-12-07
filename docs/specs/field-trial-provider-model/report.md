---
種別: 実装報告書
ID: "field-trial-provider-model"
タイトル: "実地試用の不具合（schema・provider ごとのモデル・フォールバックの可視化）の修正"
最終更新: "2026-12-07"
依存: ["plan.md"]
---

# 実地試用の不具合の修正 — 報告

## レビュー記録
- 仕様レビュー: 合格。コミット `358d362f4c7bd6ba77a43f49078aa96293d92d3f`、2026-12-07、2回目で合格。
  - Claude spec-reviewer（Opus 5.5 / medium。導入済みの review-run は P1 で Anthropic の経路が動かないため、spec-review の手順のフォールバックでサブエージェントを直接起動）: round-1 pass（P2×3, P3×3）、round-2 pass（P3×3）。結果: `.workbench/spec-review/field-trial-provider-model/round-{1,2}.json`、検証: `round-{1,2}.check.json`（valid, exit 0）。
  - ChatGPT Strict（Latest / Extra High、session `required-strict-github-connector-verificati-1707`）: round-1 fail（P1×2, P2×4）→ 修正、round-2 pass（P2×1）。回答は Markdown のエスケープ付きで返ったため、エスケープを外して JSON に正規化した（`chatgpt/round-{1,2}.json`）。round-2 は followup のためモデルの選択の証拠は `status=skipped`（保存済みの設定の継承）、推論レベルは Extra High を確認。
  - 回答: `.workbench/spec-review/field-trial-provider-model/review-response.md`。P2・P3 の残り: Claude P3×3、ChatGPT P2×1（実装の解釈として扱う）。

## 実装の記録
| ステップ | コミット | 実行したコマンド | 結果 |
|---|---|---|---|
| 開始時の基準 | `b10815d55987e2f161524c59c9a368269951ce73` | `uvx pytest -q tests`、`ruff check src tests` | pytest 2 passed（exit 0）、ruff 既存9件（F541 ×1、E741 ×8、exit 1）。pytest の初回は既定の uv tool dir への書き込み制限で exit 2。書き込み可能な `UV_TOOL_DIR` と `UV_CACHE_DIR` を指定して再実行した。 |
| S1 | `0c3834e10c9e6409ec5509329db0e49374e9caed` | `uvx pytest -q tests -k top_level_schema`、`uvx pytest -q tests -k 'structured_output or invalid_contract'`、`uvx pytest -q tests`、`ruff check src tests` | Red で mock の schema 拒否と構造化出力なしの誤受理を再現。Green は pytest 5 passed（exit 0）、ruff 0件（exit 0）。 |
| S2 | `f3079b6f9b17a3523c7b29b19e989e0ea6a16a53` | `uvx pytest -q tests -k provider_model_and_effort`、`uvx pytest -q tests`、`ruff check src tests`、固定モデル名を `rg` で検索 | Red で設定モデルが無視されることを確認。Green は pytest 8 passed（exit 0）、ruff 0件（exit 0）、固定モデル名なし（rg exit 1）。 |
| S3 | `de111a80381f757faef8fc3f526699b499a589b3` | `uvx pytest -q tests -k launch_failure_reaches`、`uvx pytest -q tests -k codex_resume_command`、`uvx pytest -q tests -k explicit_resume_uses`、`uvx pytest -q tests`、`ruff check src tests` | Red で起動例外、古い出力の誤受理、所有経路以外での resume を再現。Green は pytest 12 passed（exit 0）、ruff 0件（exit 0）。 |
| S4 | `a2cda10792a250c267204cc2b8e0e3e9d3ebe9ab` | `uvx pytest -q tests -k 'quota_fallback_is_visible or test_resume_launch_failure'`、`uvx pytest -q tests -k failed_run_persists`、`uvx pytest -q tests -k 'latest_only_advances or explicit_output_collision'`、`uvx pytest -q tests`、`ruff check src tests` | Red で fallback・failed-runs・検証コードの欠落と出力の上書きを再現。Green は pytest 17 passed（exit 0）、ruff 0件（exit 0）。 |
| S5 | `a29de460b0f5cfe4ba8803b81abbbf1101932438` | `uvx pytest -q tests -k fresh_handoff`、`uvx pytest -q tests`、`uvx --python /opt/homebrew/bin/python3.11 pytest -q tests`、`ruff check src tests` | Red で整数の priority が欠落することを確認。Green は通常実行・Python 3.11 とも pytest 18 passed（各 exit 0）、ruff 0件（exit 0）。 |
| S6 | `9487281` | `uvx pytest -q tests`、`ruff check src tests`、`uv run --project . review-run --version` | pytest 18 passed（exit 0）、ruff 0件（exit 0）、`review-run 0.1.1`。README・config.example.toml・version を更新（same-session、Opus 5.5）。`uv run` が作った `uv.lock` は範囲外のため削除。 |
| AC18（実 CLI） | `9487281` | 使い捨てのリポジトリで `uv run --project <repo> review-run run --kind quality-gate --provider anthropic --billing sub-only --model haiku --effort low --no-validate --no-auto-spec`（契約の実物の `~/.agents/libexec/review-contracts`、API キーの環境変数は未設定） | exit 0。attempts は anthropic/subscription/haiku/low の fresh・succeeded の1件、`fallback: false`、round-1.json と meta ができた（`structured_output` を取得）。 |
| 最終品質ゲート第1回の指摘修正 | この行を追加したコミット | `uvx pytest -q tests -k 'latest_meta_output_collision or latest_named_output or invalid_contract_schemas'`、`uvx pytest -q tests`、`ruff check src tests` | 回帰テスト3件で修正前の失敗を確認（exit 1）。修正後は対象3件と全20件が成功（各 exit 0）、ruff 0件（exit 0）。 |

## コードレビュー
区切りなし。

## 最終品質ゲート
- 合格したコミット: `d7bad6a79883e42b38240bbcf0ea2e4c6263761a`（2回目の試行で合格。上限は2回）。開始のコミット: `b10815d`。
- closure: `.workbench/final-quality-gate/fqg-field-trial-provider-model/closure.md`
- レビューのレーン（Claude quality-gate-reviewer、Opus 5.5 / medium。導入済みの review-run 0.1.0 は直す対象の P1 を持つため、サブエージェントを直接起動）: 1回目 pass（P3×1）、2回目 pass（指摘 0）。
- 2人目（ChatGPT Strict のコードレビュー、Latest / Extra High、モデルの選択の証拠は verified）: 1回目 fail（P1×1 = 大文字小文字を区別しない FS で latest.meta.json の保護を迂回できる、P2×2 = NaN を含む schema、review-dir の外の latest.json まで拒む）。3件とも手元で確かめて `d7bad6a` で修正。2回目 pass（P2×2）。
- テストのレーン（2回目、`d7bad6a`）: `uvx pytest -q tests` exit 0（20 passed）、`ruff check src tests` exit 0、AC18 の実 CLI の試験（`ac18.sh`、`uvx --no-cache --from <repo>` で作業ツリーのコード、haiku、サブスクリプションの枠、契約の実物の schema）exit 0。
- 残る P2（情報。今回は直さない）: (1) `--billing sub-only` でも両方の API キーを解決するため、読めない `.env` があると例外で落ちる（runner.py:626-630、config.parse_dotenv）。(2) `[defaults].effort` などの設定値の前後の空白を除かなくなった（config.py:102-103）。

## 逸脱と判断
- AC18 の試験の起動は、計画の `uv run --project` ではなく `uvx --no-cache --from <repo>` にした（`uv run` が範囲外の `uv.lock` をリポジトリに作るため。作業ツリーのコードを使う点は同じ）。判断: タスク担当、2026-12-07。
- 仕様レビューと最終品質ゲートの Claude のレビュアーは、導入済みの review-run（0.1.0）が P1 で Anthropic の経路を使えないため、手順のフォールバックでサブエージェントを直接起動した。判断: タスク担当、2026-12-07。
- S2 の候補計画は除外理由も保持した順序付きのリストとした。実行対象が除外された場合も経路の順序を後続ステップで参照できる。
- S3 の明示 ID は R10 に従い `round-*.meta.json` と `latest.meta.json` を検索する。所属が provider または billing の指定で許可されない場合は exit 64 とした。
- S3 の AC20 は `unittest.mock` で resume の呼び出しだけに `OSError` を起こし、白紙の試行が成功する場合を確認した。
- S4 の meta は R16 に従い `validation_exit_code` を使用する。検証なしでは `null` とする。
- S4 では、既存の出力本体と同名の `.meta.json`・`.check.json` の上書きを拒否し、stem が `latest` のパスも一律に拒否していた。
- 最終品質ゲート第1回の指摘を受け、stem による一律拒否を、出力本体・meta・check のいずれかが review-dir と同じディレクトリにあり、ファイル名が大文字小文字を無視して `latest.meta.json` に一致するときに exit 64 とする規則に変更した。review-dir の外の `latest.json` は出力先として使える。
- S6 の文書・version 更新と AC18 の実 CLI 試験はタスクオーナーが完了した。結果は「実装の記録」に記載した。
