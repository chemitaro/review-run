---
種別: 要件定義書
ID: "api-credit-recovery"
タイトル: "API クレジットの枠の失敗の判定・自動停止の確かめ直し・切り替えの表示・Claude 5 系の Pi 対応"
状態: "draft"
最終更新: "2026-12-18"
---

# API クレジットの枠の失敗の判定・自動停止の確かめ直し・切り替えの表示・Claude 5 系の Pi 対応 — 要件定義

## 保証レベル

`standard`（統括の指定）。利用者の手元の CLI で、前の版（0.7.0）へ `uv tool install --force` で戻せる。変えるのは API クレジットの枠の失敗の扱いと記録で、サブスクリプションの枠の動き、レビューの合否、Gemini の経路は変えない。

## 目的と背景

API クレジット（API キー）の経路が使われず、レビューがすべてサブスクリプションで動いていた。原因を確かめ、失敗の判定と自動停止を正しくし、切り替えを利用者に見えるようにし、Anthropic の API クレジットの経路を実際に動かす。

### 確かめた事実（2026-12-18）

- F1（OpenAI）: 12-15 以降の OpenAI の api_credit/pi の失敗（`cli_failed`、`cli_exit_code` 0）は、Pi が実際に OpenAI へ送り、OpenAI が「Your API key has reached its configured spend limit.」を返したもの。Pi は `stopReason: "error"`・`errorMessage` にこの文を入れて exit 0 で終わる。0.7.0 の枯渇の文言にこの文がないため `cli_failed` になり、自動停止も開かず、毎回試して失敗していた。残っている Pi の session の記録では、12-09〜12-11 前半は成功、12-11 から全件この上限の失敗。12-18 に直接1回試しても同じ応答。モデル名（`gpt-6.2-sol`・`gpt-6.3-astra`）は Pi の一覧になく「custom model id」として送られるが、12-09〜12-11 はそのまま成功しており、モデル名の対応は原因ではない。出力の取り出しと schema も、応答が返る前の失敗なので原因ではない。
- F2（Anthropic、12-07）: 12-07T10:19:16Z の `quota_exhausted` は本物。残っていた隔離ホームの Claude Code の記録に、API の応答 `error: billing_error`・本文「Credit balance is too low」（入力の token 0）がある。当時の経路は `claude` CLI。使ったキーの環境変数は今と同じ `ANTHROPIC_SUB_CREDIT_API_KEY`（当時のセッション記録の設定の表示から。キーの値が同じかは未確認）。
- F3（Anthropic、Pi）: 0.7.0 の自動停止は月が替わるまで閉じない作りで、Pi の経路（12-09 に導入）は Anthropic では一度も動いていない。Pi 0.73.1 は `claude-opus-5-5` を知らず、モデル名の部分一致（Opus 4.6・4.7、Sonnet 4.6 だけ）で adaptive thinking を決めるため、Claude 5 系に `thinking.type: "enabled"`（`--thinking off` なら `"disabled"`）を送り、API が 400（`invalid_request_error`、「is not supported for this model. Use "thinking.type.adaptive" and "output_config.effort"」）で拒む。この 400 は 0.7.0 の枯渇の文言に一致せず、自動停止は開かない（`cli_failed` で次の候補へ進むだけ）。
- F4: Pi の拡張の `before_provider_request` で、送る直前の要求を `thinking: {type: "adaptive"}`・`output_config: {effort}` に書き換えると、同じキーで `claude-opus-5-5` の呼び出しが成功した（12-18、短い1回。クレジットは今は有効）。

### 本人の決定（統括経由、2026-12-18）

- D1: OpenAI と Anthropic のキーの使用上限は、本人が各社の側で意図して設定している。review-run の側に上限や費用を制御する仕組みは作らない。上限・残高切れの応答を正しく判定し、確かめ直しの間隔つきで自動停止し、切り替えを表示する、までにとどめる。
- D2: OpenAI の API クレジットの実地の確認（やること5の OpenAI 側）は行わない。上限に達している間は api_credit にならないのが正しい。
- D3: Anthropic の Pi の拡張の直しと、api_credit の実地の確認は進める。
- F5（S6 の実地、12-18）: 拡張を入れた作業ツリーの版で、Anthropic の api_credit/pi の試行は成功した（`billing_tier: api_credit`）が、Opus 5.5 の応答の JSON に `reviewed_sha` がなく、契約の検証が exit 20 になった。Pi の経路は出力の schema を強制する手段がなく、プロンプトには schema のファイルのパスしか書いていない。12-09〜12-11 の OpenAI の Pi の結果は、多くが検証に通っていた（exit 0・10）。
- D5（本人、統括経由、12-18）: 直した後の確認のための小さいレビューは、検証まで通るまで2回まで使ってよい。超えるなら先に知らせる。本人はレビューでクレジットを使うことを望み、Anthropic の側で使用上限をかけている。
- D4（進行担当、12-18）: F5 をこの作業に含める。直さないと、Anthropic のレビューが「サブスクリプションへ切り替わって成功」から「API クレジットで流れて exit 20」に悪くなるため。

## 観測可能な要件

- R1（判定）: API クレジットの枠の試行で、次の応答を枯渇（`quota_exhausted`）と判定する。大文字・小文字を問わない。
  - OpenAI: `reached its configured spend limit`、`insufficient_quota`、`exceeded your current quota`、`billing_hard_limit_reached`、`billing hard limit`、`credit_balance_exhausted`
  - Anthropic: `credit balance is too low`、`reached your specified api usage limits`、`reached your specified workspace api usage limits`
- R2（誤検知を減らす）: 上の R1 の文言だけで判定する。0.7.0 の汎用の文言（`quota exceeded`、`out of credits`、`payment required`、`status 402`、`http 402`）は判定に使わない。Pi の経路では、最後の応答があるときはその `errorMessage` だけで判定し、Pi の標準エラー（警告の行など）は使わない。最後の応答がなく exit が 0 以外のときだけ標準エラーで判定する。
- R3（Pi の応答の失敗の区別）: Pi が exit 0 で最後の応答が `stopReason: "error"` のとき、枯渇でなければ `reason_code` を `api_error` にする（`cli_failed` にしない）。exit が 0 以外、または `stopReason: "aborted"` は今までどおり `cli_failed`。
- R4（自動停止の確かめ直し）: 枯渇の判定で開いた provider の自動停止は、開いた時刻から確かめ直しの間隔（既定 6 時間）が過ぎるまで、その provider の API クレジットの枠を `skipped`・`circuit_open` にする。間隔が過ぎた後の実行では、その枠をまた試す。また枯渇なら、その時刻から開き直す。成功したら閉じる（ファイルを消す）。枯渇でない失敗では閉じも開きもしない。月が替わったことでは閉じない。
- R5（間隔の設定）: `config.toml` の `[defaults].circuit_recheck_hours`（正の数。整数か小数）で間隔を変えられる。真偽値、0 以下、数でない値は exit 64（`status` も exit 64）。
- R6（旧版のファイル）: 0.7.0 以前が書いた自動停止のファイル（`next_check_at` がない）は、`tripped_at` に間隔を足した時刻まで開いているとみなす。`tripped_at` が読めない、または JSON として壊れているファイルは閉じているとみなす（今までどおり）。
- R7（切り替えの表示：実行）: 結果がサブスクリプションの枠で、同じ実行の中で API クレジットの枠の候補が失敗、または `circuit_open`・`missing_api_key` で飛ばされたとき、標準出力の要約と meta に `api_credit_fallback` を出す。中身は、選んだ経路（`<provider>/subscription`）と、API クレジットの枠の候補ごとの `{provider, outcome, reason_code}`、自動停止が開いている provider はその `next_check_at`。それ以外（API クレジットで成功、API クレジットの枠を許さない設定、すべて失敗）では `null`（すべて失敗の exit 20 では出さない）。標準エラーにも `review-run: WARNING: API credit not used: <provider>/api_credit <reason_code>[, ...]; ran on <provider>/subscription` を1行出す。
- R8（切り替えの表示：status）: API クレジットの枠を試すたび（飛ばしたときを除く）に、provider ごとに最後の結果（時刻、`outcome`、`reason_code`、`backend`、`model`）を状態のディレクトリに残す。`review-run status` は provider ごとに `last_api_credit`（なければ `null`）と、自動停止が開いていれば `circuit_info` に `tripped_at`・`next_check_at` を出す。生の応答の文、キーは残さない・出さない。
- R9（生の文の扱い）: 標準エラーに出す失敗の詳細（1行・200 文字）から、既知のキーに加えて URL を除く（OpenAI の上限の文の URL はキーや組織の ID を含む）。要約・meta・状態のファイルには、今までどおり生の文を残さない。
- R10（Claude 5 系の Pi 対応）: Pi の API クレジットの枠で Anthropic の Claude 5 系以降のモデル（`claude-<名前>-<主版>` の主版が 5 以上）を使うとき、送る要求の `thinking` を `{type: "adaptive"}` にし、`output_config.effort` に review-run の effort を渡す（`off`・`minimal` は `low`）。Pi が既に `adaptive` を送るとき、Claude 4 系以前、Anthropic 以外の要求は変えない。
- R12（Pi の出力の形）: Pi の経路のプロンプト（白紙と継続の両方）の末尾に、その kind の契約の出力の JSON Schema の全文（契約のファイルの内容そのまま）を、「最後の応答はこの schema に合う JSON の object だけにする。`reviewed_sha` には実行対象の expected_sha を入れる」という指示とともに加える。公式 CLI（`claude`・`codex`）の経路のプロンプトは変えない。
- R11（文書と版）: README・`config.example.toml`・`cli.py` のヘルプが R1〜R10 と R12 を説明する（月単位の自動停止の説明を残さない）。版は 0.8.0。

## スコープと境界条件

- 対象: `src/review_run/circuit.py`、`runner.py`、`config.py`、`cli.py`、`pi_extensions/`（新しい拡張）、`tests/`、`README.md`、`config.example.toml`、`pyproject.toml`、`src/review_run/__init__.py`。
- 対象外: 上限や費用の設定・監視の仕組み（D1）。キーの使用上限の変更（本人の操作）。OpenAI の実地の api_credit の確認（D2）。サブスクリプションの枠と Gemini の経路。公式 CLI（`claude`・`codex`）の API クレジットの枠の判定の入力（標準出力と標準エラー）は変えない（文言の絞り込みだけ及ぶ）。Pi の版の更新。
- 境界: 同時に動く複数の実行が、間隔が過ぎた直後にそろって API クレジットの枠を試すことは許す（各実行は自分の結果で開き直すか閉じる）。状態のファイルは途中の内容が読まれないよう、置き換えで書く。

## 受け入れ条件

| ID | 観測する結果 | 要件 |
|---|---|---|
| AC1 | mock の Pi が `stopReason: "error"`・`errorMessage` に「Your API key has reached its configured spend limit. Update your limit at https://…」を出して exit 0 で終わると、`attempts` の1件目が `pi/api_credit/failed/quota_exhausted`、`circuit-openai.json` が開き、同じ実行がサブスクリプションで成功する。R1 の各文言（大文字を混ぜたもの）も `quota_exhausted`。 | R1 |
| AC2 | `quota exceeded`・`payment required`・`status 402`・`http 402`・`out of credits` だけを含む失敗は `quota_exhausted` にならない。Pi が成功せず、標準エラーにだけ R1 の文言を出し、`errorMessage` は別の文で `stopReason: "error"` のとき、`api_error` で自動停止は開かない。 | R2, R3 |
| AC3 | mock の Pi の `stopReason: "error"`（枯渇でない）は `api_error`、exit 0 以外と `aborted` は `cli_failed`。 | R3 |
| AC4 | 開いた直後の実行は Pi を呼ばず `skipped/circuit_open`。時刻を間隔の直前まで進めても同じ。間隔を過ぎると Pi を呼び、枯渇ならファイルの `tripped_at`・`next_check_at` が新しい時刻になる。成功ならファイルが消える。`api_error` ではファイルが変わらない。月をまたいでも間隔の前は開いたまま。 | R4 |
| AC5 | `circuit_recheck_hours = 0.5` で 30 分後に試し直す。`true`・`0`・`-1`・`"6"` で `run` と `status` が exit 64、子プロセスを起動しない。 | R5 |
| AC6 | `next_check_at` のない旧版のファイル（`tripped_at` あり）は `tripped_at + 間隔` まで開き、その後は試す。`tripped_at` のないもの・壊れた JSON は閉じている。 | R6 |
| AC7 | Pi の API クレジットが枯渇で失敗しサブスクリプションで成功した実行の要約と meta の `api_credit_fallback` が `{"to": "openai/subscription", "attempts": [{"provider": "openai", "outcome": "failed", "reason_code": "quota_exhausted"}], "circuit": {"openai": {"next_check_at": …}}}` の形で、標準エラーに WARNING の1行が出る。`circuit_open` で飛ばした実行でも出る。API クレジットで成功した実行と `--billing sub-only` の実行では `null`。 | R7 |
| AC8 | API クレジットの試行の後、`status` の `last_api_credit` に時刻・`outcome`・`reason_code`・`backend`・`model` が出る。開いている自動停止の `circuit_info` に `next_check_at` が出る。`status`・要約・meta・状態のファイルに、mock が出した生の文、URL、キーがない。 | R8, R9 |
| AC9 | 標準エラーの失敗の詳細に URL とキーがない。 | R9 |
| AC10 | 拡張の書き換えの関数が、`claude-opus-5-5`・`claude-fable-5-2` の `enabled`・`disabled` の要求を `adaptive` と effort（`medium`→`medium`、`off`→`low`、`xhigh`→`xhigh`）に変え、`budget_tokens` を除く。`claude-opus-4-5`、`adaptive` 済み、OpenAI の要求は同じものを返す。実の Pi 0.73.1 が2つの拡張をエラーなしに読み込む（`--help`）。review-run が Pi に effort を渡す。 | R10 |
| AC11 | 導入前の作業ツリーの版（`uv run --project .`）で、本人の設定のまま `--provider anthropic` の小さなレビューを1回流し、meta の `billing_tier` が `api_credit`、`backend` が `pi`、`attempts` の1件目が `succeeded`、`validation_exit_code` が 0 か 10。 | R10, R12, D3 |
| AC13 | mock の pi が標準入力で受け取るプロンプトに、契約の schema の全文（`required` に `reviewed_sha` を含む）と expected_sha の指示がある（白紙と `--resume` の継続の両方）。mock の claude・codex が受け取るプロンプトには schema の全文が加わらない。 | R12 |
| AC12 | README・`config.example.toml` に R1〜R10 と R12 の説明があり、版が 0.8.0。差分に実のキー・個人の絶対パス・メールがない。 | R11 |

## 制約

- API キーの値を読まない・表示しない。ログ、PR、チャット、記録に出さない。実地の確認では、キーは環境変数のまま子プロセスへ渡す。
- 公開されうる repository なので、個人のパス、メール、キー・組織の ID を commit に入れない。
- 実地の確認のクレジットの消費は本人が承認済み。S6 の Anthropic の小さいレビュー1回（統括の依頼書、12-18）と、F5 を直した後の確認の小さいレビューを検証まで通るまで2回まで（D5）。それを超えるときは先に統括へ知らせて承認を得る。それ以外の費用の操作はしない。

## 未解決

- U1: Anthropic の「usage limits」の文（R1 の2つ）は公開の文書で知られた形で、このキーの実の応答では未確認（推定）。外れていれば `api_error` で次の候補へ進むだけで、自動停止が開かない。
- U2: 12-07 のキーの値と今のキーの値が同じかは未確認（値を読まないため）。
