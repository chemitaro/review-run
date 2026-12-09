---
種別: 実装報告書
ID: "pi-api-backend"
タイトル: "review-run 0.3.0 — Pi による API クレジット共通バックエンドと読み取り専用 Git 拡張"
最終更新: "2026-12-09"
依存: ["plan.md"]
---

# review-run 0.3.0 — Pi による API クレジット共通バックエンドと読み取り専用 Git 拡張 — 報告

## レビュー記録
- 仕様レビュー: 合格（1回目、2026-12-09）。合格したコミット `02cf465d63a94d1d8e8d6ae8c44483e4904565fa`（`requirement.md`・`design.md`・`plan.md`）。`review-run 0.2.0` `--kind spec`、Opus 5.5 / medium（anthropic、subscription。API の枠は `circuit_open` で飛ばした）。結果 `.workbench/spec-review/pi-api-backend/round-1.json`、検証 `round-1.check.json`（`status: pass`、`valid: true`）、meta `round-1.meta.json`。P0 0・P1 0・P2 1・P3 0。
  - P2（実装担当への申し送り）: 明示の `--resume <SESSION_ID>` で meta が見つからない（`explicit_owner is None`、`--provider` 指定時だけ許される）とき、設計「経路の比較（resume）」の比較相手が未定義。実装では 0.2.0 の挙動（`explicit_owner is None` なら指定 ID をそのまま返す。`tests/test_review_run.py` の `sess-explicit-999` が固定）を残し、バックエンドの比較は見つけた meta があるときだけ行う。Pi の候補では、そのうえで `find_pi_session_file` が見つけられなければ白紙で起動する。
- 仕様レビュー（S3 の境界の改訂、2回目）: 合格（2026-12-09）。合格したコミット `1f0624d720871a9bbb6eaabb91c6959bed25d79c`（`requirement.md`・`design.md`・`plan.md`。要件 D15・D16）。`review-run run --kind spec --resume` で1回目と同じレビュアーのセッションを継続（Opus 5.5 / medium、anthropic、subscription。API の枠は `circuit_open` で飛ばした）。作業ツリーは停止した実装担当の未追跡ファイルを含む dirty で、digest `5ba53320f2f02ecfc8f6728078e39aa3bcd668b284ef89fd40c1211c8a35e2aa` を前後で確かめた（不変）。結果 `.workbench/spec-review/pi-api-backend/round-2.json`、検証 `round-2.check.json`（`status: pass`、`valid: true`）、meta `round-2.meta.json`。P0 0・P1 0・P2 0・P3 0。

## 実装の記録

| ステップ | コミット | 実行したコマンド | 結果 |
|---|---|---|---|
| S0 | `acbdf03cf4a3f052324e56046bccb87b4d3ef6a1` | `uvx pytest -q tests`、`ruff check src tests`、`node --version`、`node --test tests/pi_extensions/`、`uv build --wheel --out-dir .workbench/build`、隔離した `npm install --prefix .workbench/pi --ignore-scripts --no-audit @mariozechner/pi-coding-agent@0.73.1`、Pi の `--version`・`--help`、合成 HTTP 429 による SDK の `APIError.generate` の確認 | 基準 `ff721c314dd3fb028eb8a72e9b6fd98057818acc` で pytest 134 件合格、ruff 合格、Node v24.14.0。Node の拡張テストは対象ディレクトリが未作成のため exit 1。0.2.0 の wheel はビルド成功。Pi 0.73.1 の `--help` は exit 0 で、S0 指定の全オプションと `--provider`・`--model` を確認。U1 の結果は下記。 |
| S1 | `bd2b0a62d3c5aca7cd9fbab4b26fb22702669faa` | `uvx pytest -q --tb=short tests -k credit_balance`、`uvx pytest -q tests`、`ruff check src tests` | Red は Claude・Codex と大文字・小文字の全4ケースが `cli_failed`。Green は全4ケースで `quota_exhausted`、provider の circuit が開き、公式 CLI のサブスクリプションに切り替わった。全138件合格、ruff 合格。 |
| S2 | 本行を追加したコミット | `uvx pytest -q --tb=short tests -k 'api_backend or anthropic_requires_structured_output'`、`uvx pytest -q tests`、`ruff check src tests` | `status`、不正設定、経路の記録で Red を確認。Green は対象9件、全146件、ruff が合格。S5 で Pi 起動が入るまでは、指定された Pi の候補を起動失敗として扱い、公式 CLI を Pi として記録することを避ける。 |
| S3 | 本行を追加したコミット | `node --test tests/pi_extensions/`、`uvx pytest -q tests`、`ruff check src tests` | Red で引数検査と Git 起動の未実装を確認。Green は Node 8件、pytest 146件、ruff が合格。Git 2.45 未満と版不明を拒み、欠落オブジェクトの自動取得を無効にした。 |
| S4 | 本行を追加したコミット | `node --test tests/pi_extensions/`、`uvx pytest -q tests`、`ruff check src tests`、`uv build --wheel --out-dir .workbench/build`、Python `zipfile` による wheel の検査 | 入口未実装で Red。Green は Node 9件、pytest 146件、ruff が合格。Node の import フックでテスト中だけ `typebox` を置き換えて入口を検証した。wheel に拡張の入口、core、Pi 用プロンプトの3ファイルが入った。 |
| S5 | 本行を追加したコミット | `uvx pytest -q tests -k pi_launch`、`uvx pytest -q tests`、`ruff check src tests` | `--pi-cmd` 未定義で Red。Green は対象3件、全149件、ruff が合格。両 provider で Pi の作業場所、道具、認証を隔離し、一時設定を試行後に削除した。作業場所にファイルがある場合は Pi を起動せず、公式 CLI へ切り替えた。 |
| S6 | 本行を追加したコミット | `uvx pytest -q tests -k pi_output`、`uvx pytest -q tests`、`ruff check src tests` | Red で最終応答の見落としと失敗・不一致の誤受理を確認。Green は対象10件、全159件、ruff が合格。最終応答・使用量・セッション ID を取得し、枯渇判定は失敗時の最終エラー文と標準エラーに限定した。保存記録に生の出力とキー値が出ないことも確認した。 |
| S7 | 本行を追加したコミット | `git archive 6b818f7` の一時コピーと現行コードで `uvx pytest -q tests -k credit_exhausted_fallback`、`uvx pytest -q tests`、`ruff check src tests` | S5 のコードで対象3件の Red、S6 の枯渇判定と既存の circuit の組み合わせで3件の Green を確認。最終エラー文と標準エラーの両経路で公式 CLI に切り替え、同月に Pi を飛ばし、翌月に再試行した。コードが文に含まれない場合は回路が開かない。全162件、ruff が合格。 |
| S8 | 本行を追加したコミット | `uvx pytest -q tests -k pi_resume`、`uvx pytest -q tests`、`ruff check src tests` | Red で継続ファイルの未指定と白紙への切り替え漏れを確認。Green は対象9件、全171件、ruff が合格。経路一致時の継続、旧 meta の既定経路、ファイル未発見・経路変更・継続失敗時の引き継ぎを確認した。 |
| S9 | 本行を追加したコミット | `uvx pytest -q tests -k pi_digest`、`uvx pytest -q tests`、`ruff check src tests` | 一時コピーで既存の digest 比較を外すと追跡ファイルの変更が exit 0 になる Red を確認。現行コードの Green では Pi の実行中の変更が exit 20 になり、`latest.meta.json` は直前の合格結果を保持した。全172件と ruff が合格。 |
| S10 | 本行を追加したコミット | `uvx pytest -q tests -k 'pi_launch_isolates or release_version or release_help_explains_pi'`、`uvx pytest -q tests`、`ruff check src tests`、`node --test tests/pi_extensions/`、`uv build --wheel --out-dir .workbench/build`、`uv run --project . review-run --version`、Pi 0.73.1 の `--help` と拡張ローダー、`git diff main` の機密パターン検査 | 版・ヘルプ・継承 OAuth 変数の隔離で Red。Green は対象4件、pytest 173件、ruff、Node 9件が合格。CLI と wheel は 0.3.0、wheel の3ファイルを確認。Pi の `--help` は exit 0、拡張ローダーでエラー0件と `git_readonly` の登録を直接確認。差分と Pi のログにキー値・個人絶対パスの検査パターンは一致しなかった。 |

- S3 の実装判断（統括承認）。R4 の署名検証の遮断を満たすため、`%G` に加え、改行・空白修飾子付きの署名プレースホルダーも拒否し、テストで固定した。
- S8 の実装判断（統括承認）。Pi 0.73.1 がセッションヘッダの `cwd` を使って設定を探すため、R7 に従い、`cwd` が provider の専用 workspace の絶対パスと完全一致する場合だけ継続する。欠落・不一致はファイル未発見として白紙で引き継ぐ。
- S10 の実装判断。Pi 0.73.1 は `ANTHROPIC_OAUTH_TOKEN` を `ANTHROPIC_API_KEY` より優先する。R6 の認証の隔離を満たすため、Pi の子プロセスからこの OAuth 変数も除き、合成値で検査した。

- U1。Pi 0.73.1 のインストールで解決した `openai` SDK 6.26.0 の `APIError.makeMessage` は、ネストされた `error.message` があればその文に HTTP ステータスを付け、`error.code` は `APIError.code` に別途保持する。Pi の `@mariozechner/pi-ai` 0.73.1 の `openai-responses.js` は、SDK の例外から `error.message` を `output.errorMessage` に格納する。
- 合成 HTTP 429 で、`error.code` のみに `credit_balance_exhausted` を置くと、SDK は `APIError.code` にコードを保持し、`APIError.message` は `429 You have exhausted your credit balance` になった。この合成の文は 0.2.0 の枯渇パターンにも一致しなかった。本文にコードを含めた場合と、本文がなくエラーオブジェクト全体が文字列化された場合は、出力の文にコードが現れた。実際のクレジット枯渇時に OpenAI が返す本文は未確認。
- S10 で README に U1 を記載した。OpenAI SDK 6.26.0 がコードをエラー文に含めず、Pi の最終エラー文と標準エラーが既存パターンに一致しない場合、同じ実行で公式 CLI を含む次の候補へ進む。月次 circuit は開かない。
- 実 Pi の確認は認証情報を渡さずに `--help` と拡張の読み込み・登録を検査した。証拠は `.workbench/implement/pi-api-backend/s10/pi-help.log` と `pi-loader.log`。実 API の確認（U2）は未実施。

## コードレビュー

## 最終品質ゲート
- 合格（attempt 1、2026-12-09）。合格したコミット `4b4bf657cc2f9c3898d007b71b4cd3a5af3dcf44`（範囲 `a6c6d550a591c782267a99a8e7a2f7655b030616..4b4bf657`）。`review-run 0.2.0` `--kind quality-gate`、Opus 5.5 / medium（anthropic、subscription。API の枠は `circuit_open` で飛ばした）。観点は functional-correctness・requirements-closure・test-adequacy・security-baseline・compatibility-regression。結果 `.workbench/final-quality-gate/pi-api-backend/attempts/01/review.json`、検証 `review.check.json`（`status: pass`、`valid: true`、網羅完了）、meta `review.meta.json`。P0 0・P1 0・P2 0・P3 0。
- 全テスト（同コミット）: `uvx pytest -q tests` 173件合格、`ruff check src tests` 合格、`node --test tests/pi_extensions/` 9件合格、`uv build --wheel --out-dir .workbench/build` 成功（拡張の入口・core・Pi 用プロンプトの同梱を確認）。manifest `.workbench/final-quality-gate/pi-api-backend/attempts/01/tests/manifest.json`、closure `.workbench/final-quality-gate/pi-api-backend/closure.md`。

## 逸脱と判断

- U1 は統括が案 (a) を承認し、承認済み仕様で S1〜S10 を実施した。U2 で実 API の文面を確認した後、必要に応じて 0.3.1 で検知パターンを追加する。
- S3 着手前に、旧設計の「それ以外は許す」規則では Git の再マージ差分を許し、Git オブジェクトディレクトリに一時領域を作成することが分かった。部分クローンの欠落オブジェクトも通常の読み出しで取得されうるため、読み取り専用を維持する引数・取得制御を統括に相談した。
- S3 の判断（統括、2026-12-09）: 推奨案を採用し、仕様を改訂した（要件 D15・D16）。`git_readonly` の引数の検査をサブコマンドごとの確認済みのオプション・値だけの厳格な許可リストに改め（`--remerge-diff`・`--diff-merges=remerge|r|on`・`-m`・未確認のオプションはすべて拒む）、git の子プロセスに `GIT_NO_LAZY_FETCH=1` を渡し、Git 2.45 未満・版が読めないときは `git_readonly` を実行しない。plan.md の S3 のテストの一覧に、再マージ差分・未確認のオプション・値・位置引数・環境・版の区分を足した。根拠は [Git のログ処理](https://github.com/git/git/blob/v2.56.0/log-tree.c#L959-L980)、[一時オブジェクト領域](https://github.com/git/git/blob/v2.56.0/tmp-objdir.c#L127-L164)、[部分クローンの仕様](https://git-scm.com/docs/partial-clone#_fetching_missing_objects)。
