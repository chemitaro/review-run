# review-run

ベンダー非依存の統合レビュー CLI（`spec` / `code` / `quality-gate`）。

## 特徴

1. **APIクレジット優先 → 枯渇時はサブスクリプション枠へ自動フォールバック**
   - `ANTHROPIC_SUB_CREDIT_API_KEY` / `OPENAI_SUB_CREDIT_API_KEY` を隔離設定ディレクトリ（`.workbench/.../.review-home/`）で実行し、サブスクOAuth枠との混線を物理的に防ぎます。
   - 残高切れ・クォータ超過を検知すると月次サーキットブレーカーを開き、自動的に通常サブスク枠へ切り替えて続行します。
2. **2回目は同じコマンドで自動レジュメ（`--fresh` で白紙再起動も可）**
   - レビューディレクトリ内の `latest.meta.json` を自動参照し、同一プロバイダ・同一課金枠なら `claude -p --resume` / `codex exec resume` で前回レビュアーを自動継続します。
   - 途中で枠切替が起きた場合は、前回 P0/P1 と `review-response.md` を自動注入した構造化引き継ぎへフォールバックします。
3. **安全な `.workbench` 自動解決（`use-workbench ensure` 連携）**
   - `.workbench` が存在しない場合は自己無視 `.gitignore` (`*`) 付きで安全に自動作成し、`git status` を汚しません。異常なパスは確実に弾きます。
4. **JSON 正本出力 ＋ `validate-review.py` 自動検証**
   - `round-<n>.json`・`round-<n>.meta.json`・`round-<n>.check.json` を自動生成し、終了コード（`0` 合格 / `10` 指摘あり / `20` 機械失敗 / `64` 入力不備）を返します。

## 導入

```sh
uv tool install --force /Volumes/990p2t/workspace/tools/review-run
review-run --help
```
