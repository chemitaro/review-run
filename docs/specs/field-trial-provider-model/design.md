---
種別: 設計書
ID: "field-trial-provider-model"
タイトル: "実地試用の不具合（schema・provider ごとのモデル・フォールバックの可視化）の修正"
状態: "draft"
最終更新: "2026-12-07"
依存: ["requirement.md"]
---

# 実地試用の不具合の修正 — 設計

## 方針
モデルと effort の解決を、実行の前に1回だけ、候補ごとに済ませる。候補（provider・枠・モデル・effort）を組み立てるときに、外すものも `skipped` の試行として記録する。各 invoke 関数は、確定した候補を受け取って CLI を1回呼び、分類済みの結果を返す。実行のループは試行の記録を積み、最後に要約・meta・failed-runs に書く。

採らなかった案:
- `--model` の名前から provider を推定する案: 本人の決定により採らない。名前の体系の変化にも弱い。
- `--anthropic-model`・`--openai-model` の CLI の引数: 本人の決定（`--model` をそのまま渡す、provider ごとの既定は設定ファイル）で足りるので足さない。
- モデル未設定のとき CLI の既定に任せる案: 実際に使ったモデルが結果から分からなくなる。
- schema の汎用の変換（`$id` の削除、`oneOf` の置き換えなど）: 再現した問題は `$schema` だけで、ほかは根拠がない。
- Codex への `--output-schema`: 契約の schema が通るか未確認で、動いている経路を壊しうる。別の変更にする。
- provider の抽象クラスなどの導入: invoke 関数が2つだけなので過剰。

## 構成と責務
- `config.py`: `UserConfig` に `provider_models: dict[str, str]`、`provider_efforts: dict[str, str]` を足す。`[providers.anthropic]`・`[providers.openai]` を読み、不正な型・空文字は `RuntimeError`（cli で exit 64）。
- `runner.py`:
  - `load_contract_schema(path) -> dict` と `anthropic_schema_text(schema) -> str`（最上位の `$schema` だけ除く）。
  - `RunConfig` の `model`・`effort` を「CLI の明示の値（None 可）」にし、`provider_models`・`provider_efforts`・`default_effort` を足す。
  - `Candidate`（provider、billing_tier、model、effort）と `plan_attempts(cfg, prev_meta) -> (candidates, skipped_records, error)`。
  - `_invoke_anthropic` / `_invoke_openai` は `Candidate` を受け取り、`InvokeResult`（ok、payload、session_id、usage、home_dir、reason_code、cli_exit_code、detail）を返す。`detail` は生の詳細で、標準エラーに出すときにだけ使う。
  - `classify_failure(text) -> reason_code`、`sanitize_detail(text, secrets) -> str`。
  - `resolve_resume(cfg, prev_meta, candidate) -> session_id | None` と、明示の ID の所属を review-dir の `round-*.meta.json` から探す関数。
  - `extract_prior_summary` を整数の `priority` と `severity` に対応させる。
- `circuit.py`: `trip_circuit` に渡す理由を `reason_code` にする（関数自体は変えず、呼ぶ側で `"quota_exhausted"` を渡す）。
- `cli.py`: `--model`・`--effort` を `RunConfig` にそのまま渡す。設定の解決の誤りは exit 64。`status` に `model`・`effort` を足し、`circuit_info` から `reason` を除く（旧版のファイルの生の理由も出さない）。`status` でも設定の誤りを捕捉して exit 64。
- `tests/test_review_run.py`: mock の Codex を足し、mock の Claude に `$schema` を拒む動作と、モードの切り替え（stderr に秘密を出して失敗、structured_output なし、など）を足す。
- `config.example.toml`、`README.md`、`pyproject.toml`、`__init__.py`: 文書と version。

## インターフェース
config.toml:

```toml
[defaults]
effort = "medium"          # provider ごとの effort がないときに使う

[providers.anthropic]
model = "claude-opus-5-5"
effort = "medium"

[providers.openai]
model = "gpt-6.2-sol"
effort = "high"
```

CLI: `--model`・`--effort` は、付けたとき実行するすべての provider へそのまま渡す（help に書く）。ほかの引数は変えない。

要約（標準出力、既存の項目に足す）:

```json
{
  "model": "claude-opus-5-5", "effort": "medium",
  "fallback": true, "fallback_reason": "quota_exhausted",
  "attempts": [
    {"provider": "anthropic", "billing_tier": "api_credit", "model": "claude-opus-5-5", "effort": "medium",
     "mode": "fresh", "outcome": "failed", "reason_code": "quota_exhausted", "cli_exit_code": 1},
    {"provider": "anthropic", "billing_tier": "subscription", "model": "claude-opus-5-5", "effort": "medium",
     "mode": "fresh", "outcome": "succeeded", "reason_code": null, "cli_exit_code": 0}
  ]
}
```

exit 20 の要約: `{"ok": false, "exit_code": 20, "error": "review execution failed: all candidates failed", "attempts": [...], "failed_run_path": "..."}`。

`round-N.meta.json`: 既存の項目に `attempts`・`fallback`・`fallback_reason`・`validated` を足す。`effort` は解決した値にする。

reason_code: `missing_model`、`missing_api_key`、`circuit_open`、`quota_exhausted`、`schema_rejected`（stderr に `json-schema` を含む）、`cli_launch_failed`、`cli_failed`、`invalid_output`、`missing_structured_output`、（resume の失敗は、本当の原因の reason_code を `mode: resume` の試行に付ける）。

標準エラー: 失敗した試行ごとに `review-run: attempt <provider>/<tier> failed (<reason_code>): <伏せた詳細>`、フォールバックで成功したら `review-run: WARNING: fallback <最初の候補> -> <採用した候補> (<fallback_reason>)`。

## 状態と処理
1. expected_sha の解決 → schema を読む（失敗で exit 64）→ `--output` が既にあるファイルなら exit 64 → 明示の resume の ID の所属を探す（未知・auto なら exit 64。見つかればその meta を prev_meta にする）→ 仕様書の解決（今のまま）。入力の誤り（64）は枠の不足（3）より先に判定する。
2. `plan_attempts`:
   - providers: `auto` なら今の順（resume のときは前回の provider を先に）、ほかは1つ。明示の ID の所属が分かっていれば、その (provider, 枠) を全体の先頭に置く。
   - 各 provider のモデル = `cfg.model` か `provider_models[p]`。ない provider は `skipped/missing_model`。effort = `cfg.effort` か `provider_efforts[p]` か `default_effort`。
   - モデルのある provider がなければ exit 64。
   - API の枠（`billing` が auto・api-only）: キーがなければ `skipped/missing_api_key`、circuit が開いていれば `skipped/circuit_open`、ほかは候補。
   - サブスクリプションの枠（auto・sub-only）: 候補。
   - 候補がなければ exit 3（今と同じ）。
   - 明示の resume の ID の判定は処理1で済ませる。
3. ループ: 候補ごとに resume の ID を決め、invoke。resume の失敗（クォータ以外）は `mode: resume` の失敗の試行（原因の reason_code）として記録し、同じ候補で白紙と引き継ぎで再試行し、別の試行として記録する。成功したら抜ける。API の枠のクォータの枯渇は `trip_circuit(provider, "quota_exhausted")`。失敗したら、`billing` にかかわらず次へ。
4. 全部失敗: failed-runs に attempts を書き、exit 20。
5. 成功: round-N.json と meta を書く → digest を確かめる（変わったら exit 20、latest は更新しない）→ 検証 → meta に `validation_exit_code` を書き直す → exit 0・10 か `--no-validate` なら `latest.meta.json` を更新。
6. fallback: 「最優先の経路」は、モデルのある provider の中で、`billing` が許す最初の (provider, 枠)。`skipped`（キーなし・circuit）を含めて先頭を取る。採用した候補がそれと違う、または採用した試行の前に同じ候補の `mode: resume` の失敗があれば true。`fallback_reason` は、採用した試行より前の最初の失敗・除外の `reason_code`（`missing_model` は除く）。

Codex の呼び出し:
- 白紙: `codex exec -m M -c model_reasoning_effort=E -s read-only -C REPO -o TMP -`
- resume: `codex exec -m M -c model_reasoning_effort=E -s read-only -C REPO resume ID -o TMP -`
- TMP は `tempfile.TemporaryDirectory()` の中の新しいパス。exit 0 でも TMP がなければ、stdout から拾う（今と同じ）。stdout にも JSON がなければ `invalid_output`。

秘密の伏せ方: `resolve_secret_value` で解決した Anthropic・OpenAI のキーの値（空でないもの）を `***` に置き換え、ANSI のエスケープと制御文字を除き、最初の空でない行を200文字で切る。

## 検証の方法
- seam は `review_run.cli.main([...])` と mock の CLI（引数・環境・stdin を JSONL に記録）。標準出力・標準エラーは `contextlib.redirect_stdout`・`redirect_stderr` で取る。
- AC1〜AC17: `tests/test_review_run.py` に、AC ごとに1つ以上の検査を書く（下の表）。
- AC18: 実 CLI の試験。作業ツリーのコードを `uv run --project /Volumes/990p2t/workspace/tools/review-run review-run run --kind quality-gate --provider anthropic --billing sub-only --model haiku --effort low --no-validate` を、使い捨ての Git リポジトリと契約の実物の dir で実行し、exit 0 と round-1.json ができることを見る（内容の合否は問わない）。
- AC19: 差分を読んで確かめる。

## 要件との対応
| 要件 | AC | 設計の節 |
|---|---|---|
| R1 | AC1, AC2, AC18 | 構成（runner の schema の関数）、処理1 |
| R2 | AC3 | インターフェース（reason_code）|
| R3 | AC4 | 構成（config.py）、インターフェース（config.toml）|
| R4 | AC5 | 処理2 |
| R5 | AC6 | 処理2 |
| R6 | AC7 | 処理3 |
| R7 | AC8 | 構成（invoke）、reason_code |
| R8, R9 | AC9, AC10 | Codex の呼び出し |
| R10 | AC11 | 構成（resolve_resume）、処理2・3 |
| R11〜R13 | AC12 | インターフェース（要約・標準エラー）、処理6 |
| R14 | AC13 | 秘密の伏せ方、circuit.py |
| R15 | AC14 | 処理4 |
| R16 | AC15 | 処理1・5 |
| R20 | AC20 | 処理1、構成（cli.py）|
| R17 | AC16 | 構成（extract_prior_summary）|
| R18 | AC17 | 構成（cli.py）|
| R19 | AC19 | 構成（文書と version）|
