# review-run

ベンダー非依存の統合レビュー CLI（`spec` / `code` / `quality-gate`）。

## 特徴

1. **APIクレジット優先 → 枯渇時はサブスクリプション枠へ自動フォールバック**
   - 設定ファイル（`~/.config/review-run/config.toml`）および `.env`（`~/.config/review-run/.env`）でAPIキーの環境変数名・値を管理し、隔離設定ディレクトリ（`.workbench/.../.review-home/`）で実行することでサブスクOAuth枠との混線を物理的に防ぎます。
   - 残高切れ・クォータ超過を検知すると月次サーキットブレーカーを開き、自動的に通常サブスク枠へ切り替えて続行します。
2. **既定は常にフレッシュ起動、`--resume [SESSION_ID]` で明示的に継続**
   - 引数なしで実行すると常に新しい白紙レビュアーで起動します（別のレビューへ誤って前回セッションを引き継ぐ事故を防止）。
   - `--resume` を付けるとレビューディレクトリ内の `latest.meta.json` の最新セッションを継続し、`--resume <session_id>` で特定のセッションIDからの継続も指定できます。
   - 途中で枠切替（API→サブスク）が起きた場合は、前回 P0/P1 と `review-response.md` を自動注入した構造化引き継ぎへフォールバックします。
3. **安全な `.workbench` 自動解決（`use-workbench ensure` 連携）**
   - `.workbench` が存在しない場合は自己無視 `.gitignore` (`*`) 付きで安全に自動作成し、`git status` を汚しません。異常なパスは確実に弾きます。
4. **JSON 正本出力 ＋ `validate-review.py` 自動検証**
   - `round-<n>.json`・`round-<n>.meta.json`・`round-<n>.check.json` を自動生成し、終了コード（`0` 合格 / `10` 指摘あり / `20` 機械失敗 / `64` 入力不備）を返します。

5. **SpecDock 仕様書の自動取り込み＋`sha256` 自動封印（120KB閾値ハイブリッド）**
   - `spec-dock work start` でスコープがアクティブな worktree では、`--spec-scope` や `--spec-dir` を省略しても内部で `spec-dock active show --json` を実行して `requirement.{cue,md}` / `design.{cue,md}` / `plan.{cue,md}` を自動解決します（`spec-dock/active/` シンボリックリンクは直接読みません）。
   - 通常サイズ（合計 ≦ 120KB）は本文をプロンプトへ直接インライン展開し、120KB 超の大型仕様書は `.workbench/.../spec-snapshot/` へ物理コピーして渡します（サンドボックス越えの読取失敗ゼロ）。
   - `sha256` は自動計算して `round-<n>.meta.json` の `spec_bindings` へ自動記録し、`--resume` 時は未変更の仕様書の本文再送を省略します。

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
