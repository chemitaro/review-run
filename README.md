# review-run

ベンダー非依存の統合レビュー CLI（`spec` / `code` / `quality-gate`）。

## 特徴

1. **APIクレジット優先 → 枯渇時はサブスクリプション枠へ自動フォールバック**
   - 設定ファイル（`~/.config/review-run/config.toml`）および `.env`（`~/.config/review-run/.env`）でAPIキーの環境変数名・値を管理し、隔離設定ディレクトリ（`.workbench/.../.review-home/`）で実行することでサブスクOAuth枠との混線を物理的に防ぎます。
   - 残高切れ・クォータ超過を検知すると月次サーキットブレーカーを開き、自動的に通常サブスク枠へ切り替えて続行します。
2. **既定は常にフレッシュ起動、`--resume [SESSION_ID]` で明示的に継続**
   - 引数なしで実行すると常に新しい白紙レビュアーで起動します（別のレビューへ誤って前回セッションを引き継ぐ事故を防止）。
   - `--resume` を付けるとレビューディレクトリ内の `latest.meta.json` の最新セッションを継続し、`--resume <session_id>` で特定のセッションIDからの継続も指定できます。
   - 継続中に枠が切り替わると、前回の P0/P1 と著者回答メモを引き継いだ新しいセッションに切り替えます。
3. **安全な `.workbench` 自動解決（`use-workbench ensure` 連携）**
   - `.workbench` が存在しない場合は自己無視 `.gitignore` (`*`) 付きで安全に自動作成し、`git status` を汚しません。異常なパスは確実に弾きます。
4. **JSON 正本出力 ＋ `validate-review.py` 自動検証**
   - 結果 `round-<n>.json`、メタデータ `round-<n>.meta.json`、検証結果 `round-<n>.check.json` を生成します。たとえば `--output result.json` の場合は `result.json`、`result.meta.json`、`result.check.json` です。`--no-validate` のときは検証結果を作りません。
   - Anthropic には、契約 schema のコピーから最上位の `$schema`・`$id` と各階層の条件キーワードを除き、必要な型を補ったものを渡します。結果の合否は `validate-review.py` が元の契約で判定します。変換できない schema はレビュアーを起動する前に exit 64 になります。

## 仕様書の入力

- `spec` と `code` には仕様書が必須です。`--spec-dir`、`--authority`、packet の `documents`・`authority_paths`、campaign の `authority_paths` などで指定してください。解決した文書が0件か、すべて空白だけの場合は exit 64 になります。`--resume` でも同じ検査を行い、`quality-gate` は文書0件でも実行できます。
- 0.1.3 から SpecDock の自動解決は行いません。`--no-auto-spec` は互換フラグです。`--spec-scope` は非推奨で、0.2.0 で廃止します。代わりに `--spec-dir` か packet の `documents` を使用してください。`--spec-scope` を使うと警告が出て、`spec-dock scope show` の `specdock.cli/v2` 応答からパスを解決します。解決できなければ exit 64 になります。
- 明示した入力が無い、読めない、`--spec-dir` に候補ファイルが無い、campaign が不正な JSON やオブジェクト以外、または `authority_paths` の型が不正な場合は、種別を問わずレビュアーを起動せず exit 64 になります。
- `spec` と `code` では、packet に書いた文書の全部または一部を取り出せない場合も exit 64 になります。JSON、または YAML の1行形式 `{path: ..., role: ...}` と `authority_paths: [a, b]` を使ってください。指定した `sha256` と実物が一致しない場合は exit 20 です。
- 合計120KBまでは本文をプロンプトに含め、120KBを超える場合は `.workbench/.../spec-snapshot/` にコピーします。`sha256` は `round-<n>.meta.json` の `spec_bindings` に記録し、`--resume` で未変更の文書の再掲を省きます。

## 著者回答メモ

`--resume` で継続するときや、前回のメタデータがある状態で `--with-prior` を使うときは、レビュー出力先の `review-response.md` を自動で取り込みます。ファイルを指定するには `--response-note`、自動取り込みを止めるには `--no-response-note` を使います。2つのオプションは排他です。

取り込んだ場合はパスと由来（`auto` または `explicit`）を標準エラーに出し、`round-<n>.meta.json` の `response_note` に `path`・`source`・`sha256` を記録します。取り込まなかった場合は `null` です。最新結果を更新した場合は `latest.meta.json` にも同じ値を記録します。

## 組み込みプロンプト（Markdown で直接メンテナンス可能）

プロンプト本文は Python コードへハードコードせず、`src/review_run/prompts/` に Markdown として同梱しています。

- `src/review_run/prompts/common-role.md`: 全レビュー種別共通の規約（独立性・読み取り専用・証拠境界・P0〜P3基準・JSON出力）
- `src/review_run/prompts/spec-review.md`: 仕様レビュー固有の観点
- `src/review_run/prompts/code-review.md`: コードレビュー固有の観点（`axis: both`）
- `src/review_run/prompts/quality-gate.md`: 最終品質ゲート固有の観点
- `src/review_run/prompts/re-review-resume.md`: 2回目自動レジュメ時のフォーカス指示
- `src/review_run/prompts/re-review-handoff.md`: 枠切替等で白紙フォールバックした際の構造化引き継ぎ指示

実行時には上記 Markdown に加え、`--contract-dir`（既定 `~/.agents/libexec/review-contracts/`）にある詳細メソッド・JSON Schema・`quality-gate` の `active_perspectives` 観点本文を自動で合成します。プロンプトを修正した場合は Markdown を編集して `uv tool install --force` で再導入するだけで反映されます。

## 設定ファイル（`~/.config/review-run/config.toml` / `.env`）

`config.example.toml` を `~/.config/review-run/config.toml` へコピーして利用します。

```toml
[auth]
anthropic_key_env = "REVIEW_RUN_ANTHROPIC_API_KEY"
openai_key_env = "REVIEW_RUN_OPENAI_API_KEY"
# 必要に応じて .env ファイルを指定（既定: ~/.config/review-run/.env が存在すれば自動読込）
# env_file = "~/.config/review-run/.env"

[defaults]
effort = "medium"   # provider ごとの effort がないときに使う

[providers.anthropic]
model = "claude-opus-5-5"
effort = "medium"

[providers.openai]
model = "gpt-6.2-sol"
effort = "high"
billing = "sub-only" # この provider は API の枠を試さない（既定は auto）
```

## モデルと推論レベル（effort）

- 既定のモデルと effort は、`[providers.anthropic]`・`[providers.openai]` で provider ごとに決めます。コードに固定した既定のモデルはありません。provider の `effort` がなければ `[defaults].effort`（それもなければ `medium`）を使います。
- `model` のない provider は候補から外れ、そこへはフォールバックしません。許可された provider のどれにもモデルがなければ exit 64 です。値が文字列でない・空のときも exit 64 です。
- `--model`・`--effort` を付けると、その値を推定や変換をせずに、試すすべての provider へそのまま渡します。provider に合わない値なら、その CLI のエラーとして試行が失敗し、`attempts` に残ります。
- `review-run status` は、provider ごとに設定ファイルから解決したモデル・effort・billing を表示します。

## provider ごとの billing

- `[providers.<provider>].billing`（`auto`・`api-only`・`sub-only`、既定は `auto`）で、その provider が試す枠を絞れます。試すのは、全体の billing（`--billing`、なければ `[defaults].billing`）とこの設定の両方が許す枠だけです。許されない枠は候補にせず、`attempts` にも残しません。候補が1つもなければ exit 3、値が正しくなければ exit 64 です。
- API の枠を試さない provider の API キーは解決しません（`.env` も読みません）。
- `--resume <SESSION_ID>` の session の枠がこの設定で許されないときは exit 64 です。
- OpenAI の API の枠では、Codex に `CODEX_API_KEY`（と互換のための `OPENAI_API_KEY`）でキーを渡します。サブスクリプションの枠では、どちらも子プロセスの環境から除きます。
- 例: API クレジットを Codex に使えない OpenAI の組織（ChatGPT サブスクリプションの月額 API クレジットの特典に登録されたもの）では、`[providers.openai] billing = "sub-only"` にすると、失敗が決まっている試行を省けます。

## フォールバックの記録

候補は「API クレジットの枠 → サブスクリプションの枠」の順で、各枠の中では provider の順（`auto` は anthropic → openai）に試します。機械的に失敗した候補は、`--billing` の値にかかわらず次の候補へ進みます。

- 標準出力の要約と `round-<n>.meta.json` に、`model`・`effort`・`fallback`・`fallback_reason`・`attempts` を出します。`attempts` は候補ごとの `{provider, billing_tier, model, effort, mode, outcome, reason_code, cli_exit_code}` で、候補から外したもの（`missing_model`・`missing_api_key`・`circuit_open`）も `skipped` として残ります。
- 最優先の経路以外で結果を得たとき（resume に失敗して白紙で得たときを含む）は `fallback: true` になり、標準エラーに `review-run: WARNING: fallback <provider>/<tier> -> <provider>/<tier> (<reason_code>)` を1行出します。標準出力は JSON だけです。
- 子プロセス（claude・codex）の stdout・stderr の生の文字列は、要約・meta・circuit のファイルに残しません。失敗の詳細は、API キーを伏せて1行に縮め、標準エラーにだけ出します。
- すべての候補が失敗したとき（exit 20）は、`attempts` を要約と `<review-dir>/failed-runs/` に残し、round の番号と `latest.meta.json` は進めません。
- `latest.meta.json` は、`validate-review.py` が exit 0 か 10 のとき（または `--no-validate` のとき）だけ更新します。meta の `validation_exit_code` に検証の終了コードを残します。
- `--output` に既にあるファイル（または付随する `.meta.json`・`.check.json`）を指定すると、上書きせず exit 64 です。
- `--resume <SESSION_ID>` は、review-dir の meta からその session の provider と枠を探し、その経路で resume します。見つからず `--provider auto` なら exit 64 です。

## 導入

```sh
uv tool install --force git+https://github.com/chemitaro/review-run.git
review-run --help
review-run status
```

## ライセンス

MIT License（詳細は [LICENSE](LICENSE) を参照）。
