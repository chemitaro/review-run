---
種別: 仕様書（light）
ID: "provider-billing"
タイトル: "Codex の API の枠のキーの受け渡しと、provider ごとの billing の設定"
状態: "draft"
最終更新: "2026-12-07"
---

# Codex の API の枠のキーの受け渡しと、provider ごとの billing の設定

保証レベルが `light` の小さな作業で、要件・設計・計画・報告を1ファイルに書く形。合格の記録は `## 報告` の中の `### レビュー記録` だけに書き、ほかの節は合格の後に変えない。

## 要件
- 保証レベル: `light`（理由: 本人の手元だけで使う CLI で、前の版（`7b7cd2a`）へ `uv tool install --force ...@7b7cd2a` で即座に戻せる。キーを子プロセスへ渡す経路は既にあり、変えるのは環境変数の名前と、試す枠の絞り込みだけ）
- 背景（2026-12-07 の実地の確認。0.1.1 を既定の設定で実行）:
  - OpenAI の API の枠は、隔離した `CODEX_HOME` の Codex が `OPENAI_API_KEY` を読まず、401 で失敗した。`codex exec` が API キーとして読むのは `CODEX_API_KEY`。
  - `CODEX_API_KEY` で渡しても、この組織は「ChatGPT サブスクリプションの月額 API クレジットの特典に登録されているため Codex では使えない」と拒否する。アカウントの制約で、毎回約10秒の失敗と WARNING が出る。
- 決定: 本人が選択肢 B（`CODEX_API_KEY` を渡す修正と、provider ごとの billing の設定）を採用（2026-12-07、この会話）。修正の後に main へマージし、導入し直して動作を確かめる（本人、2026-12-07、この会話「修正後メインブランチにマージし、利用できる状態。…動作確認まで行ってください」）。
- 要件:
  - R1: OpenAI の API の枠の試行で、Codex の子プロセスの環境に `CODEX_API_KEY`（値は解決した OpenAI の API キー）を設定する。互換のため `OPENAI_API_KEY` も今までどおり設定する。
  - R2: OpenAI のサブスクリプションの枠の試行では、子プロセスの環境から `CODEX_API_KEY`・`OPENAI_API_KEY`・設定の `openai_key_env` の変数を除く。
  - R3: `config.toml` の `[providers.anthropic]`・`[providers.openai]` に `billing`（`"auto"`・`"api-only"`・`"sub-only"`）を書ける。書かなければ `"auto"`。それ以外の値・文字列でない値は exit 64（`status` も exit 64）。
  - R4: provider が試す枠は、全体の billing（`--billing`、なければ `[defaults].billing`、なければ `auto`）と、その provider の `billing` の両方が許す枠だけ。許されない枠の候補は作らない（全体の `--billing` で外れる枠と同じ扱いで、`attempts` に残さない）。候補が1つもなければ exit 3。
  - R5: API キーは、API の枠の候補を持つ provider についてだけ解決する（API の枠を試さない provider のキーや `.env` を読まない）。
  - R6: `--resume <SESSION_ID>` の session の枠が、その provider の `billing` で許されないときは exit 64（全体の `--billing` と食い違うときと同じ扱い）。
  - R7: `review-run status` は provider ごとに `billing` を表示する。
  - R8: README・`config.example.toml` が `billing` の設定と `CODEX_API_KEY` を説明する。version は 0.1.2。
- 受け入れ条件:
  - AC1（R1・R2）: mock の Codex が受け取る環境で、API の枠では `CODEX_API_KEY` と `OPENAI_API_KEY` がキーの値、サブスクリプションの枠では `CODEX_API_KEY`・`OPENAI_API_KEY` がない（親の環境に `CODEX_API_KEY` があっても）。
  - AC2（R3）: `[providers.openai] billing = "monthly"` や `billing = 1` で `run` と `status` が exit 64、子プロセスを起動しない。
  - AC3（R4）: `[providers.openai] billing = "sub-only"` で、全体が auto・両方のキーあり・両方の provider がサブスクリプションまで失敗する mock のとき、`attempts` の順は anthropic/api_credit → anthropic/subscription → openai/subscription で、openai/api_credit を含まず、mock の Codex は API キーなしで1回だけ呼ばれる。
  - AC4（R4）: `--provider openai --billing api-only` かつ `[providers.openai] billing = "sub-only"` で exit 3、子プロセスを起動しない。
  - AC5（R5）: `[providers.openai] billing = "sub-only"`・`--provider openai` で、`.env` が読めない（ディレクトリを指す）ときも例外で落ちず、サブスクリプションの枠で exit 0。
  - AC6（R6）: openai/api_credit の session を `--resume <ID> --provider openai` で指定し、`[providers.openai] billing = "sub-only"` なら exit 64。
  - AC7（R7）: `status` の出力の `openai.billing` が設定の値、未設定の provider は `"auto"`。
  - AC8（R8）: 導入した版で `review-run --version` が 0.1.2。本人の設定（`[providers.openai] billing = "sub-only"` を足したもの）の既定の実行で、`attempts` に openai/api_credit がなく、exit 0 か 10。
- 対象外: Codex の `--output-schema`。設定値の前後の空白の扱い（前回の残りの P2）。Anthropic の API の枠の復帰（クレジットの補充の後に本人が `reset-circuit` する）。

## 設計
- 方針と変更するファイル:
  - `src/review_run/config.py`: `UserConfig.provider_billing: dict[str, str]`。`[providers.<p>].billing` を `("auto", "api-only", "sub-only")` で検査し、外れれば RuntimeError（既存の経路で exit 64）。
  - `src/review_run/runner.py`:
    - `RunConfig.provider_billing` を足す。
    - `allowed_tiers(global_billing, provider_billing) -> list[str]` を足す: 各 billing が許す枠（`auto` は両方、`api-only` は api_credit、`sub-only` は subscription）の共通部分を、api_credit → subscription の順で返す。
    - `plan_attempts` は枠ごと・provider ごとに `allowed_tiers` に含まれる組み合わせだけ候補にする（順は今までどおり枠が外、provider が内）。
    - `execute_review` は、候補を作る前に API の枠を持つ provider だけキーを解決する（ほかは空文字）。モデルの判定（許された provider のどれにもモデルがなければ exit 64）は、枠で絞る前の provider の一覧で行い、その後で、候補が空か全候補が skip なら exit 3。
    - 明示の resume の所有者の検査に、その provider の `billing` が枠を許すかを足す。
    - `_invoke_openai`: api_credit で `env["CODEX_API_KEY"] = api_key` を足す。subscription で `CODEX_API_KEY` も除く。
  - `src/review_run/cli.py`: `RunConfig` に `provider_billing` を渡す。`status` に `billing` を出す。
  - README・`config.example.toml`・version（`pyproject.toml`・`__init__.py`）。
- exit の順: スキーマ・出力先・resume の検査（64）→ 許された provider のどれにもモデルがない（64）→ 候補が空、または全候補が skip（3）。
- 検証の方法（seam・観測）: `cli.main` と mock の Claude・Codex（既存の `make_mock_codex` を、`CODEX_API_KEY` の有無も記録するよう広げる）、要約の `attempts`、`status` の標準出力。実地は導入した版で本人の設定の既定の実行。

| 要件 | 設計 | 受け入れ条件 |
|---|---|---|
| R1, R2 | `_invoke_openai` の環境 | AC1 |
| R3 | `config.py` の検査 | AC2 |
| R4 | `allowed_tiers`・`plan_attempts`・exit 3 | AC3, AC4 |
| R5 | `execute_review` のキーの解決 | AC5 |
| R6 | 明示の resume の所有者の検査 | AC6 |
| R7 | `cmd_status` | AC7 |
| R8 | 文書・version、導入と実地の確認 | AC8 |

## 計画

| ID | 振る舞い | 受け入れ条件 | seam・観測 | 検証 | 完了条件 | レビューの区切り |
|---|---|---|---|---|---|---|
| S1 | Codex の API の枠が `CODEX_API_KEY` を受け取り、サブスクリプションの枠では Codex の API キーの変数が消える | AC1 | mock の Codex が記録する環境 | `uvx pytest -q tests` | AC1 の検査が通り、既存の検査も通る | いいえ |
| S2 | provider ごとの billing を読み、試す枠を絞り、キーの解決・resume・status に反映し、文書と version を更新する | AC2〜AC7、AC8 の文書・version | config.toml の一時ファイル、要約の `attempts`、mock の呼び出しの記録、`status` の標準出力 | `uvx pytest -q tests && ruff check src tests` | AC2〜AC7 の検査が通り、README・設定例・version（0.1.2）が更新されている | いいえ |

### 関門
- 区切り: なし（すべてのステップの後、最終品質ゲートへそのまま進む）
- 最終品質ゲートの範囲: 開始のコミットから最後のステップまで。`~/.config/review-run/config.toml` の更新（リポジトリの外）と導入は含めず、報告に記録する
- 最終品質ゲートで足す観点: `security`（API キーの子プロセスへの受け渡し）
- test_commands:
  1. `uvx pytest -q tests`
  2. `ruff check src tests`
- record_paths: `docs/specs/provider-billing/spec.md`
- second_opinion: `none`（`light` の既定）
- merge: `agent`（`light` の既定）。このリポジトリには CI がなく、merge.md の CI の条件は満たせないが、本人が「修正後メインブランチにマージし」と明示した（2026-12-07、この会話）ため、本人の指示としてマージする
- merge_permission: 「修正後メインブランチにマージし、利用できる状態。このツールを問題なく利用できる状態にしてください。動作確認まで行ってください」（本人、2026-12-07、この会話）

### モデルと推論
- 仕様化（記録）: Opus 5.5 / effort はセッションの設定のまま（起動した側: 本人のセッション）
- 実装担当: same-session（Claude Opus 5.5）
- ステップの担当: S1, S2 → same-session
- 同じセッション: する（実装のステップが2つ）
- レビュアー: spec-reviewer なし（`light` は任意。要件との自己照合）、code-reviewer なし（区切りなし）、quality-gate-reviewer: 導入済みの review-run（Anthropic のサブスクリプションの枠、`claude-opus-5-5` / medium、設定の既定）。動かなければ quality-gate-reviewer のサブエージェント（Opus 5.5 / medium）

### rollback
`uv tool install --force git+https://github.com/chemitaro/review-run.git@7b7cd2a`。0.1.1 は `[providers.*].billing` を読まないので、足した設定は害がない（openai の API の枠を試して失敗するだけ）。

## 報告

### レビュー記録
- 仕様レビュー: `light` のため独立のレビューはしない。要件との自己照合（R1〜R8 が設計の表と AC1〜AC8 に対応し、各ステップが6つの欄を持つ）で合格とする。

### 実装の記録
| ステップ | コミット | 実行したコマンド | 結果 |
|---|---|---|---|
| S1 | `67c9631` | `uvx pytest -q tests -k codex_api_credit`、`uvx pytest -q tests`、`ruff check src tests` | Red で `CODEX_API_KEY` が渡らないことを確認。Green は 21 passed、ruff 0件。 |
| S2 | `daabdcc` | `uvx pytest -q tests`、`ruff check src tests` | Red で新しい5件の失敗を確認。Green は 26 passed、ruff 0件。キーの解決を絞った結果、使わない provider のキーが伏せの対象から外れる退行が既存の検査で見つかり、親の環境にあるキーは読み続けて伏せるよう直した（`.env` は読まない）。 |

- 逸脱と判断: AC3 は「両方の provider がサブスクリプションまで失敗する」mock の代わりに、Anthropic が両方の枠で失敗し OpenAI のサブスクリプションが成功する mock で、同じ順序と Codex の呼び出し（1回、キーなし）を確かめた。AC5 の「読めない `.env`」は、ディレクトリでは既存の `is_file()` で読まれないため、権限のないファイル（`chmod 0`）で確かめた。

### 最終品質ゲート
- 合格したコミット: `daabdcce73662c211c026266097689fcc0027611`（1回目で合格）。closure: `.workbench/final-quality-gate/fqg-provider-billing/closure.md`。
- レビューのレーン: 導入済みの review-run 0.1.1（anthropic/subscription、claude-opus-5-5 / medium）pass、P0/P1 0、P3×2（exit 3 の文言、config.example.toml の CODEX_API_KEY の記載）。
- テストのレーン: `uvx pytest -q tests` exit 0（26 passed）、`ruff check src tests` exit 0。
