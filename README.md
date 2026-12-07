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
```

## 導入

```sh
uv tool install --force git+https://github.com/chemitaro/review-run.git
review-run --help
review-run status
```

## ライセンス

MIT License（詳細は [LICENSE](LICENSE) を参照）。
