---
種別: 設計書
ID: "api-credit-recovery"
タイトル: "API クレジットの枠の失敗の判定・自動停止の確かめ直し・切り替えの表示・Claude 5 系の Pi 対応"
状態: "draft"
最終更新: "2026-12-18"
依存: ["requirement.md"]
---

# API クレジットの枠の失敗の判定・自動停止の確かめ直し・切り替えの表示・Claude 5 系の Pi 対応 — 設計

## 方針と退けた案

- 判定は「各社の API が返す、上限・残高切れの特定の文言とコード」に絞る。HTTP の状態（402・429）や汎用の語では判定しない。429 は速度の制限でも返り、402 や汎用の語はレビューの本文や警告に現れうるため。
- 自動停止は「開いた時刻 + 間隔」の `next_check_at` を持つ。間隔を過ぎたら次の実行が1回試す（半開）。退けた案: 月の切り替えで閉じる（0.7.0。月初に補充されない上限では毎回試し、補充された上限では最長1か月止まる）。失敗のたびに間隔を倍にする（作りが増え、本人が上限を上げた後の復帰が遅れる）。
- 表示は既存の `fallback`・`attempts` を残し、API クレジットを使わなかったことだけを示す `api_credit_fallback` を足す。`status` には最後の API クレジットの試行の結果を出す。退けた案: 生の応答の文を残す（0.1.x からの R14 の方針に反し、OpenAI の文の URL はキーや組織の ID を含む）。
- Pi の出力の形（R12）は、プロンプトに契約の schema の全文を入れて伝える。退けた案: 拡張の `before_provider_request` で各社の構造化出力（Anthropic の `output_config.format` の `json_schema`、OpenAI の Responses の `text.format` の strict な `json_schema`）を強制する。Pi 0.73.1 の CLI と文書に出力の schema を強制する手段はなく、拡張で入れると、道具を使う途中の各ターンの要求にも掛かり、各社の schema の制限（OpenAI の strict はすべてのプロパティの `required` と `additionalProperties: false`、Anthropic は公式 CLI の経路で変換が要った）に契約の schema を合わせる変換と、拒まれたときの扱いが provider ごとに要る。12-09〜12-11 の OpenAI の Pi の結果はプロンプトだけで多くが検証に通っており、まず provider によらないプロンプトで直し、S8 の実地で確かめる。
- Claude 5 系の thinking は、Pi の拡張の `before_provider_request` で送る直前の要求を書き換える。退けた案: Pi の版を上げる（0.73.1 が最新で対応がない）。Pi の `models.json` で `reasoning: false` にする（thinking を送らなくなり effort を指定できない）。review-run から thinking を外す（レビューの推論の深さを失う）。

## 部品と責務

### `circuit.py`

- `QUOTA_PATTERNS` を R1 の文言（小文字）に置き換える。`is_quota_exhausted_error(text)` は今までどおり小文字にして部分一致。
- `DEFAULT_RECHECK_SECONDS = 6 * 3600`。
- `trip_circuit(provider, reason, now=None, recheck_seconds=DEFAULT_RECHECK_SECONDS) -> Path`: `{"provider", "open": true, "tripped_at", "next_check_at", "reason"}` を置き換えで書く（同じディレクトリの一時ファイルに書き、`os.replace`）。時刻は UTC の ISO 8601（秒）。`reason` は今までどおり `reason_code` だけ。
- `is_circuit_open(provider, now=None, recheck_seconds=DEFAULT_RECHECK_SECONDS) -> (bool, dict)`: ファイルがない・壊れている・`open` が真でない → `(False, {})`。`next_check_at` が読めればそれ、なければ `tripped_at + recheck_seconds`（R6）、どちらも読めなければ `(False, {})`。`now < next_check_at` なら `(True, data)`（`data` に `next_check_at` を入れて返す）、過ぎていれば `(False, data)`。月の比較はしない。
- `close_circuit(provider) -> bool`: ファイルがあれば消す（`reset_circuit` の1件版。`FileNotFoundError` は無視）。
- `record_api_credit(provider, record, now=None) -> None`: `api-credit-<provider>.json` に `{"provider", "at", "outcome", "reason_code", "backend", "model"}` を置き換えで書く。書けない（`OSError`）ときは標準エラーに1行出してレビューは続ける。
- `last_api_credit(provider) -> dict | None`: 読めなければ `None`。

### `config.py`

- `UserConfig.circuit_recheck_hours: float = 6.0`。`[defaults].circuit_recheck_hours` が `int` か `float`（`bool` は除く）で、有限かつ 0 より大きいときだけ受け付け、それ以外は `RuntimeError`（既存の経路で exit 64）。

### `runner.py`

- `RunConfig.circuit_recheck_seconds: float = DEFAULT_RECHECK_SECONDS`。`plan_attempts` の `is_circuit_open(provider, recheck_seconds=cfg.circuit_recheck_seconds)`。
- `sanitize_detail`: キーを伏せた後、`https?://\S+` を `<url>` に置き換える（R9）。
- `_invoke_pi` の判定（R2・R3）:
  1. exit が 0 で、`final` があり `stopReason == "error"`: `errorMessage` だけで判定し、枯渇なら `quota_exhausted`、ほかは `api_error`。
  2. exit が 0 以外、または `final` の `stopReason == "aborted"`: 判定に使う文は、`final` があればその `errorMessage`（空なら空の文。標準エラーは使わない）、`final` がなく exit が 0 以外のときだけ標準エラー。その文で枯渇なら `quota_exhausted`、ほかは `cli_failed`。
  3. 以降（応答なし、モデル違い、JSON なし）は今までどおり。`cli_exit_code` はどの場合も Pi の exit。
- `build_pi_env`: `REVIEW_RUN_PI_EFFORT` に候補の effort を入れる。
- `_invoke_pi` の起動の引数: `-e <readonly_git.ts>` に続けて `-e <anthropic_thinking.ts>`。
- Pi のプロンプト（R12）: `_invoke_pi` に `schema_file`（`schema_path_for(cfg.contract_dir, cfg.kind)`）の内容と expected_sha を渡し、受け取ったプロンプトの末尾に「## 出力の JSON Schema」の節（指示の1〜2文と、schema の全文の ```json のブロック）を足してから Pi の標準入力へ渡す。`build_prompt` は変えない（公式 CLI の経路は今までどおり）。
- 試行のループ（`_execute_review`）:
  - API クレジットの枠の試行（`skip_reason` なし）の後に `record_api_credit`。
  - 成功したのが API クレジットの枠なら `close_circuit(provider)`。
  - 枯渇の失敗は今までどおり `trip_circuit(provider, "quota_exhausted", recheck_seconds=…)`。
- `api_credit_fallback(chosen, attempts, cfg) -> dict | None`（R7）: `chosen.billing_tier == "subscription"` で、`attempts` に `billing_tier == "api_credit"` かつ (`outcome == "failed"` または `reason_code` が `circuit_open`・`missing_api_key`) のものがあれば、`{"to": "<provider>/subscription", "attempts": [{provider, outcome, reason_code}…], "circuit": {provider: {"next_check_at": …}}}`（`circuit` は開いている provider だけ。なければ `{}`）。ほかは `None`。`route_summary` に入れ、要約と meta の両方に出る。`None` でないとき標準エラーに WARNING を1行。

### `cli.py`

- `RunConfig` に `circuit_recheck_seconds = ucfg.circuit_recheck_hours * 3600`。
- `status`: provider ごとに `is_circuit_open(provider, recheck_seconds=…)`、`circuit_info` は開いているとき `reason` を除いた `{provider, open, tripped_at, next_check_at}`、`last_api_credit` を足す。`circuit_recheck_hours` を最上位に出す。

### `pi_extensions/anthropic_thinking_core.ts`・`anthropic_thinking.ts`（新規）

- `core`: `export function rewriteAnthropicThinking(payload: unknown, effort: string | undefined): unknown`。payload が object で、`model` が `/^claude-[a-z]+-(\d+)(?:[-.]|$)/` に一致し主版が 5 以上、`thinking.type` が `"enabled"` か `"disabled"` のときだけ、`thinking` を `{type: "adaptive", display: thinking.display ?? "summarized"}` にし（`budget_tokens` を落とす）、`output_config` に `effort` を入れた新しい object を返す。effort の対応: `off`・`minimal`・`low` → `low`、`medium`・`high`・`xhigh`・`max` → そのまま、未指定・ほかの値 → `high`（Pi の既定の対応と同じ）。それ以外の payload は同じ参照を返す。
- `anthropic_thinking.ts`: `pi.on("before_provider_request", event => { const next = rewrite(event.payload, process.env.REVIEW_RUN_PI_EFFORT); return next === event.payload ? undefined : next; })`。

## 状態と処理

自動停止のファイル（`circuit-<provider>.json`）の状態:

| 状態 | 条件 | 実行での扱い |
|---|---|---|
| 閉 | ファイルなし・壊れ・`open` が偽・時刻が読めない | API クレジットを試す |
| 開 | `now < next_check_at` | `skipped/circuit_open` |
| 試し直し | `now >= next_check_at` | 試す。枯渇 → 開き直す。成功 → 消す。ほかの失敗 → そのまま（次の実行も試す） |

最後の API クレジットの試行（`api-credit-<provider>.json`）は、試すたびに置き換える。`reset-circuit` は自動停止のファイルだけを消す（最後の試行の記録は残す）。

## 各受け入れ条件の観測（seam）

- AC1〜AC4・AC6〜AC9: `cli.main` と、振る舞いを切り替えられる既存の mock の `pi`（`tests/test_pi_backend.py`）・mock の codex・claude、`REVIEW_RUN_STATE_DIR` の一時ディレクトリ、`circuit.datetime` の差し替え（既存の `Clock`）、要約の JSON・meta・状態のファイル・標準エラー。
- AC2 の汎用の文言、R1 の各文言: `is_quota_exhausted_error` の単体。
- AC5: 一時の `config.toml` と `cli.main` の `run`・`status`、mock の呼び出しの記録。
- AC10: `node --test tests/pi_extensions/` の core の単体、`build_pi_env` と mock の pi が受け取る引数・環境（`-e` が2つ、`REVIEW_RUN_PI_EFFORT`）、実の Pi の `--help`。
- AC11: 実地。作業ツリーで `uv run --project <worktree> review-run run --kind code ...` を本人の設定のまま `--provider anthropic` で1回。meta と `.check.json` を読む。
- AC13: mock の pi・claude・codex が標準入力（または引数）で受け取ったプロンプトの記録。
- AC12: `rg` と差分を読む。

## 要件と設計の対応

| 要件 | 設計 | 受け入れ条件 |
|---|---|---|
| R1 | `QUOTA_PATTERNS` | AC1 |
| R2 | `QUOTA_PATTERNS`、`_invoke_pi` の判定 1・2 | AC2 |
| R3 | `_invoke_pi` の判定 1・2 | AC2, AC3 |
| R4 | `trip_circuit`・`is_circuit_open`・`close_circuit`、試行のループ | AC4 |
| R5 | `config.py`、`cli.py` | AC5 |
| R6 | `is_circuit_open` の旧版の扱い | AC6 |
| R7 | `api_credit_fallback`、WARNING | AC7 |
| R8 | `record_api_credit`・`last_api_credit`、`status` | AC8 |
| R9 | `sanitize_detail` | AC8, AC9 |
| R10 | 新しい拡張、`build_pi_env`、起動の引数 | AC10, AC11 |
| R11 | README・設定例・版 | AC12 |
| R12 | Pi のプロンプトの schema の節 | AC11, AC13 |
