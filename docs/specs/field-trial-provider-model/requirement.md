---
種別: 要件定義書
ID: "field-trial-provider-model"
タイトル: "実地試用の不具合（schema・provider ごとのモデル・フォールバックの可視化）の修正"
状態: "draft"
最終更新: "2026-12-07"
---

# 実地試用の不具合の修正 — 要件定義

## 保証レベル
`standard`。

- 理由: review-run はレビューの証拠を作る道具で、不具合は誤ったモデルによるレビューや機械的な失敗につながる。ただし影響は利用者のローカル環境に限られ、修正前の版へ `uv tool install --force` ですぐ戻せる。外部へ公開する契約は CLI の引数・config.toml・meta の形で、利用者は本人だけ。
- risk factor: CLI と config.toml の契約が変わる（既存の `--model` の意味、`[providers.*]` の追加、固定の既定のモデルの撤去）。
- 再評価の条件: 本人以外の利用者が現れたとき、レビュー契約（`validate-review.py`）側の変更が必要になったとき。
- 足す関門: 本人の依頼（2026-12-07「レビューでも設計でもChatGPT活用してみてください」）により、仕様レビューと最終品質ゲートに ChatGPT（Strict）の2人目を足す。

## 目的
review-run の Anthropic の経路が実際に動き、利用者が決めたモデル以外で黙ってレビューされることがなく、どの経路で何が起きたかが結果から分かるようにする。

## 背景
`docs/review/20261207-field-trial-findings.md` の P1〜P4。加えて、修正方法を具体化する過程で、同じ経路に次の不具合が見つかった（コードと実 CLI で確認済み）。

- `codex exec resume` は `-s`・`-C` を受け付けない（codex-cli 0.174.0 で exit 2）。現行コードは `resume` の後ろにこれらを置くため、OpenAI の経路の resume は必ず失敗し、何も知らせずに白紙の session へ切り替わる。`codex exec -s read-only -C <dir> resume ...` の順なら受け付けられる。
- `billing` が `api-only`・`sub-only` のとき、クォータの枯渇以外の失敗で次の provider へ進まない（`runner.py:540-542`）。
- `--resume <SESSION_ID>` を、すべての provider・枠の候補へ同じ ID で渡す（`runner.py:507-510`）。
- CLI の実行ファイルが見つからないと、Python の例外で落ちる（`subprocess.run` の OSError を捕捉していない）。
- Codex の `-o` の出力先が最終結果のパスと同じで、試行の間で共有される。
- 前回の P0/P1 の引き継ぎ（`extract_prior_summary`）は `priority` を文字列の `"P0"`・`"P1"` と比べるが、契約では spec・code の `priority` は整数の 0〜3、quality-gate は `severity`（`"P0"`〜`"P3"`）。3種類とも引き継がれていない。
- 機械的な失敗の詳細として stderr の生の文字列を、標準出力の要約と circuit のファイルに残す。
- `latest.meta.json` を外部の検証の前に更新する。
- `structured_output` がない応答から、`result` の文字列を JSON として拾って結果にする。

## 観測可能な要件
- R1: Anthropic の経路は、契約の schema から最上位の `$schema` だけを除いたものを `--json-schema` に渡す。ほかの項目（`$id` を含む）と、契約の schema のファイルは変えない。schema が読めない・JSON でない・object でないときは、CLI を起動せず exit 64。
- R2: Anthropic の応答に `structured_output`（object）がなければ、その試行は失敗とする。
- R3: config.toml の `[providers.anthropic]`・`[providers.openai]` に、それぞれ `model` と `effort` を書ける。provider の effort が書かれていなければ `[defaults].effort`、それもなければ `medium` を使う。値が文字列でない・空のときは exit 64。
- R4: `--model`・`--effort` を付けたときは、その値を推定や変換をせずに、実行するすべての provider へそのまま渡す。付けないときは、provider ごとの設定の値を使う。コードに固定した既定のモデルはない。
- R5: モデルが決まらない provider は候補から外し、外した理由を記録する。許可された provider のどれにもモデルがなければ exit 64。モデルはあるが `api-only` で使える API の枠がなければ、今と同じく exit 3。
- R6: 候補の順序は今のまま（API の枠 → サブスクリプションの枠、各枠の中で provider の順）。ある候補が機械的に失敗したら、`billing` の値にかかわらず次の候補へ進む。
- R7: CLI の起動の失敗（OSError）は、その試行の失敗として記録し、次の候補へ進む。
- R8: Codex の出力は試行ごとの一時ファイルへ書き、その試行が書いたものだけを読む。
- R9: Codex の resume は `codex exec -m … -c … -s read-only -C <repo> resume <ID> -o … -` の形で呼ぶ。
- R10: `--resume <SESSION_ID>` の ID を、review-dir の `round-*.meta.json` と `latest.meta.json` から探す。見つかれば、その (provider, 枠) の候補を先頭に置いて、その候補でだけ resume し、再レビューのプロンプトの比較の基準（前回の SHA・spec_bindings・前回の結果）にもその meta を使う。見つからず、provider が1つに固定されていれば、その provider の候補で resume する（比較の基準は今と同じく `latest.meta.json`）。見つからず、provider が `auto` なら exit 64。`--resume`（latest）は今と同じく、provider と枠が一致する候補でだけ resume する。
- R11: 試行ごとに `{provider, billing_tier, model, effort, mode, outcome, reason_code, cli_exit_code}` を記録する（mode は `fresh`・`resume`・`null`。outcome は `skipped`・`failed`・`succeeded`）。候補から外したものも `skipped` として記録する。resume の試行が失敗して同じ候補で白紙の試行をするときは、`mode: resume` の失敗（reason_code はその失敗の本当の原因）と `mode: fresh` の試行の2件として記録する。
- R12: 標準出力の要約と `round-N.meta.json` に、`attempts`・`fallback`・`fallback_reason`・`model`・`effort` を出す。`fallback` は、最優先の経路（設定と引数が許す候補の先頭。API キーがない・circuit が開いているために外した候補も含む）以外で結果を得たとき、または resume の失敗の後に白紙で結果を得たときに true。
- R13: フォールバックしたときは、標準エラーに `review-run: WARNING: fallback <provider>/<tier> -> <provider>/<tier> (<reason_code>)` の1行を出す。標準出力は JSON だけのまま。
- R14: 標準出力・meta・failed-runs・circuit のファイルには、レビュアーの CLI（claude・codex）の stdout・stderr の生の文字列を残さない。理由は決まった `reason_code` で残す。生の詳細は、既知の秘密の値（解決した API キー）を伏せ、制御文字を除き、1行・200文字以内にして、標準エラーにだけ出す。`status` は circuit のファイルの `reason` を表示しない（旧版が保存した生の理由も表示しない）。use-workbench・spec-dock・validate-review.py の出力の扱いは対象外（今のまま）。
- R15: すべての候補が失敗したとき（exit 20）は、要約に `attempts` を出し、`<review-dir>/failed-runs/<UTC時刻>-<短いID>.json` に attempts を保存する。round の番号と `latest.meta.json` は進めない。
- R16: `latest.meta.json` は、外部の検証が exit 0 か 10 のとき、または `--no-validate` のときだけ更新する。meta には `validation_exit_code`（検証の終了コード。`--no-validate` のときは null）を書く。`--output` に既にあるファイルを指定したときは、CLI を起動せず exit 64（前の結果を上書きしない）。
- R20: 入力の誤り（exit 64）の判定は、枠の不足（exit 3）の判定より先に行う。不正な設定で `review-run status` を実行したときも exit 64 と JSON の誤りを返し、Python の例外で終わらない。
- R17: 前回の P0/P1 の引き継ぎは、`priority` が整数の 0・1、文字列の `"P0"`・`"P1"`、`severity` が `"P0"`・`"P1"` の指摘を拾う。
- R18: `review-run status` は、provider ごとに解決したモデルと effort（設定ファイルの値）を表示する。circuit の情報は、生の理由の文字列を表示しない。
- R19: `config.example.toml` と README に、provider ごとの設定、`--model` の意味、フォールバックの記録を書く。version を 0.1.1 にする。

## スコープ
- 対象: `src/review_run/runner.py`、`config.py`、`cli.py`、`circuit.py`、`tests/test_review_run.py`、`config.example.toml`、`README.md`、`pyproject.toml`、`src/review_run/__init__.py`。
- 対象外: Codex の `--output-schema` の導入（別の変更にする）。レビュー契約（`~/.agents/libexec/review-contracts`）の変更。test-lane の検証など、記録の「review-run の外」の項目。`contracts.py` の `raw` の保持（検証の結果のファイルで、責務が別）。
- 維持する境界: 終了コードの契約（0・10・20・3・64）、合否を外部の `validate-review.py` が決めること、既定の白紙の起動、API の枠の隔離（`.review-home`）。

## 失敗・境界条件
- config.toml の `[providers]` がない既存の設定: `--model` を付けなければ exit 64（R5）。付ければ動く。
- `--model` が provider に合わない: その CLI がエラーを返し、試行は `failed`（`cli_failed`）として記録され、次の候補へ進む。
- 一部の provider だけモデルがない: その provider は `skipped`（`missing_model`）で、ほかの provider だけで動く。
- 生の stderr に API キーが含まれる: 標準エラーの1行では伏せられ、ほかには残らない。

## 受け入れ条件
- AC1: 最上位に `$schema`・`$id`・`$defs`・局所の `$ref` を持つ schema で、Claude に渡した `--json-schema` に最上位の `$schema` がなく、ほかが保たれ、schema のファイルが変わらない。（R1）
- AC2: 壊れた schema・object でない schema で exit 64 になり、CLI が起動されない。（R1）
- AC3: `structured_output` がない応答は試行の失敗（`missing_structured_output`）になる。（R2）
- AC4: `[providers.*]` の model と effort が、それぞれの CLI に渡る。provider の effort がなければ `[defaults].effort` が渡る。不正な型・空文字は exit 64。（R3）
- AC5: `--model X --effort Y` を付けると、Claude にも Codex にも `X`・`Y` がそのまま渡る。（R4）
- AC6: 片方のモデルだけ未設定なら、その provider は `skipped`/`missing_model` で起動されない。両方未設定なら exit 64。モデルはあるが `api-only` で API キーがなければ exit 3。（R5）
- AC7: `sub-only`（または `api-only`）で先の provider が失敗すると、次の provider が試される。（R6）
- AC8: 存在しない CLI のパスを渡しても例外で落ちず、`cli_launch_failed` として記録されて次の候補へ進む。（R7）
- AC9: 前の試行が出力先に古い JSON を残しても、出力を書かずに exit 0 で終わる Codex の試行は失敗になる。（R8）
- AC10: Codex の resume の引数で、`-s`・`-C` が `resume` より前にある。（R9）
- AC11: 既知の session ID は所属の provider・枠の候補を先頭にしてその候補でだけ resume し、プロンプトの前回の SHA がその meta の値になる。未知の ID は provider 固定ならその provider で resume、auto なら exit 64。（R10）
- AC12: Anthropic の API の枠がクォータで失敗し、別の経路で成功すると、要約と meta に `fallback: true`・`fallback_reason: "quota_exhausted"` と全試行の `attempts` が出て、標準エラーに WARNING の1行が出て、標準出力は1つの JSON として読める。最初の候補で成功すると `fallback: false`。（R11〜R13）
- AC13: mock の CLI が API キーと複数行の文字列を stderr に出して失敗しても、標準出力・meta・failed-runs・circuit のファイルにそのキーと生の文字列がない。（R14）
- AC14: すべての候補が失敗すると exit 20 で、要約に `attempts` があり、`failed-runs/` に1件増え、`latest.meta.json` と round の番号は変わらない。（R15）
- AC15: 外部の検証が exit 20 のとき `latest.meta.json` は更新されない。exit 10 のときは更新される。`--no-validate` のときは更新され `validation_exit_code: null`。既にあるファイルを `--output` に指定すると exit 64 で、そのファイルは変わらない。（R16）
- AC20: 未知の ID・auto と、api-only・キーなしが重なると exit 64。`[providers.anthropic] model = 1` の設定で `status` が exit 64。resume の試行が `cli_launch_failed` で失敗して白紙で成功すると、attempts に `mode: resume`/`cli_launch_failed` と `mode: fresh`/`succeeded` の2件があり `fallback: true`。（R11、R20）
- AC16: spec・code（整数の `priority`）と quality-gate（`severity`）の P0/P1 が、白紙の起動の引き継ぎに入る。（R17）
- AC17: `status` に provider ごとのモデルと effort が出て、circuit の生の理由が出ない。（R18）
- AC18: 実際の `claude` CLI（haiku、サブスクリプションの枠）で、契約の実物の quality-gate の schema を使った、作業ツリーのコード（`uv run --project <repo> review-run`。導入済みの版ではない）の実行が、CLI の段階で成功する（`structured_output` を得る）。（R1、実 CLI）
- AC19: README・`config.example.toml`・version が更新されている。（R19）

## 制約・前提
- Python 3.11 以上の標準ライブラリだけを使う。依存は足さない。
- テストは `tests/test_review_run.py` の mock の CLI の方式に合わせる。

## 決定事項
- `--model`・`--effort` は推定せず、入力の値をそのまま使う。合わなければエラーになってよい。既定のモデルと既定の effort は、設定ファイルで provider ごとに定義する。（本人、2026-12-07、この会話の質問への回答）
- 既定のモデルは両方の provider で設定する。OpenAI の既定は GPT-6.2 Sol（`gpt-6.2-sol`）。（本人、2026-12-07、この会話。ID は `~/.codex/models_cache.json` で確認）
- `~/.config/review-run/config.toml` に `[providers.*]` を追記してよい。（本人、2026-12-07、この会話）
- 個人設定に入れる値: anthropic `claude-opus-5-5` / `medium`、openai `gpt-6.2-sol` / `high`。effort は方針（`~/.agents/libexec/model-effort/policy.md` §2、spec-reviewer の standard が Opus 5.5 / medium、review-run 経由の OpenAI は high）から担当が選んだ。（担当、2026-12-07）
- Codex の `--output-schema` は今回入れない。モデル未設定のときに CLI の既定に任せる案は採らない。（担当、2026-12-07。ChatGPT Strict の助言を参考にした）

## 未決事項
なし。
