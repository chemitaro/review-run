---
種別: 実装計画書
ID: "pi-api-backend"
タイトル: "review-run 0.3.0 — Pi による API クレジット共通バックエンドと読み取り専用 Git 拡張"
状態: "draft"
最終更新: "2026-12-09"
依存: ["requirement.md", "design.md"]
---

# review-run 0.3.0 — Pi による API クレジット共通バックエンドと読み取り専用 Git 拡張 — 実装計画

保証レベルは要件定義書（`requirement.md`）に書く（`standard`）。関門の既定はその保証レベルで決まる。

## 順序・依存
- ブランチ: `chemitaro/pi-api-backend`（基準 `main` `2417431bb9410a50ab60e6e88de1aac5d7d71494`）。1つの単位で、PR を1つ作る。
- S0 → S1 → … → S10 の直列。各ステップは TDD（`$tdd`。先に失敗するテストを書き、Red を確かめてから Green）。並行しない。
- 依存の理由: S3（拡張の core）と S4（拡張の入口・同梱）は、S5（Pi の起動）が渡す拡張のパスの前提。S5 の起動が、S6（出力の読み取り）・S7（枯渇のフォールバック）・S8（継続）・S9（digest）の前提。S10（版と文書）は最後。
- 既存のテストの期待の `attempts` の要素に `backend` が増える（S2）。既存のテストを新しい期待に直すのはそのステップの中で行い、それ以外の既存の期待は変えない。
- 実の API キーは読まない・使わない。Pi の実行は、すべて mock の `pi`（PATH の先頭の実行ファイル、または `--pi-cmd`）で確かめる。実の Pi は S0 と S10 の契約の確認（`--help`、拡張の読み込み）にだけ使う。

## 実装step
1つのステップは観測できる振る舞いを1つだけ持つ。Python のテストのコマンドは `uvx pytest -q tests`（全件）と、ステップの中では `uvx pytest -q tests -k <名前>`。拡張のテストは `node --test tests/pi_extensions/`。

| ID | 振る舞い | 受け入れ条件 | seam・観測 | 検証 | 完了条件 | レビューの区切り |
|---|---|---|---|---|---|---|
| S0 | 実装の土台と Pi の契約を確かめる（振る舞いの変更なし） | （前提の確認、U1） | 基準のテストの結果、`.workbench/pi/` に入れた Pi 0.73.1 の `pi --help`、Pi が依存する `openai` SDK の `APIError` の文の組み立てのソース | `uvx pytest -q tests && ruff check src tests && node --version`、`npm install --prefix .workbench/pi @mariozechner/pi-coding-agent@0.73.1 && .workbench/pi/node_modules/.bin/pi --help` | 基準のテスト・ruff の結果、`--help` に要件「制約・前提」の引数（`-p`・`--mode`・`--thinking`・`--tools`・`--no-extensions`・`-e`・`--no-skills`・`--no-prompt-templates`・`--no-themes`・`--no-context-files`・`--offline`・`--session`・`--session-dir`・`--append-system-prompt`）がすべてあること、U1 の調べの結果（`code` が文に入るか）を report.md の実装の記録に書いた。食い違いがあれば止まり、依頼元に返す | いいえ |
| S1 | `credit_balance_exhausted`（大文字・小文字を問わない）を枯渇と判定し、Claude・Codex の API の枠の失敗でも circuit を開く（**課金フォールバックの障害注入の土台**） | AC12 | `is_quota_exhausted_error`・`classify_failure` の単体、`credit_balance_exhausted` を標準エラーに出して失敗する mock の codex と成功する mock の codex（サブスクリプション） | `uvx pytest -q tests -k credit_balance` → `uvx pytest -q tests` | `QUOTA_PATTERNS` に入り、mock の codex の API の枠の失敗で `circuit-openai.json` ができ、同じ実行がサブスクリプションの枠で成功する | いいえ |
| S2 | `api_backend` を設定で選べ、候補・`attempts`・経路の欄・`status` にバックエンドが出る。不正な値は exit 64 でレビュアーを起動しない | AC1, AC3, AC18 | `load_user_config`、`cli.main(["run", …])`・`cli.main(["status", …])`、mock の claude・codex の呼び出しの記録 | `uvx pytest -q tests -k api_backend` → `uvx pytest -q tests` | `UserConfig.provider_api_backends`・`RunConfig.provider_api_backends`・`Candidate.backend`・`backend_for`・`Candidate.record` の `backend`・`route_summary` の `backend`・`status` の `api_backend` が入る。既定の設定で既存のテストが `backend` の追加だけで通る。不正な値で呼び出しの記録が空 | いいえ |
| S3 | **`git_readonly` の core がサブコマンドごとの許可リストに無い引数をすべて拒み**、許可した形だけを `GIT_NO_LAZY_FETCH=1`・Git 2.45 以上の確認・`shell: false` で上限・時間切れ付きで実行する（**セキュリティ境界のテスト**） | AC7, AC8, AC9 | `node --test` の表駆動のテスト、偽の git（`--version` に `git version 2.56.0` を返し、それ以外は受け取った argv と環境をファイルに書く実行ファイル、`--version` に古い版・読めない文を返すもの、大量に出力するもの、眠り続けるもの） | `node --test tests/pi_extensions/` | 下の「セキュリティ境界のテストの一覧」がすべて通る。拒むケースで偽の git の記録のファイルができない。`readonly_git_core.ts` が Node の組み込みだけを import し、`node --test` が型の除去でそのまま動く | いいえ |
| S4 | Pi の拡張の入口が `git_readonly` を1つだけ登録し、拡張と Pi 用のプロンプトの本文が wheel に入る | AC19（同梱の部分） | `node --test` で偽の `pi`（`registerTool` などを記録する object）を渡して入口の既定の関数を呼ぶ（`typebox` は試験用の小さな置き換えを import の解決で渡すか、入口の関数が `Type` を引数でも受け取れる形にする。実装担当が選び report.md に書く）、`uv build --wheel` の中身の一覧 | `node --test tests/pi_extensions/ && uv build --wheel --out-dir .workbench/build && python3 -c "import sys,zipfile,glob; n=zipfile.ZipFile(sorted(glob.glob('.workbench/build/*.whl'))[-1]).namelist(); sys.exit(0 if all(any(x.endswith(p) for x in n) for p in ('review_run/pi_extensions/readonly_git.ts','review_run/pi_extensions/readonly_git_core.ts','review_run/prompts/pi-readonly.md')) else 1)"` | `registerTool` の呼び出しが1回、名前が `git_readonly`、ほかの登録（`registerCommand`・`registerShortcut`・`registerFlag`・`on`）が0回。REVIEW_RUN_PI_REPO_ROOT が無いと execute がエラー。違反の引数で git が起動しない。wheel に3つのファイルがある | いいえ |
| S5 | `api_backend = "pi"` の API の枠で Pi を、隔離した設定ディレクトリ・専用の作業ディレクトリ・許可リストの道具・同梱の拡張・環境のキーだけで起動し、サブスクリプションの枠は公式 CLI を起動する | AC2, AC4, AC5, AC6 | 引数・標準入力の先頭・環境の名前の一覧・`PI_CODING_AGENT_DIR`・作業ディレクトリを記録し、成功の JSON の行を出す mock の `pi`、レビュー対象の一時リポジトリにコミットした `.pi/settings.json` | `uvx pytest -q tests -k pi_launch` → `uvx pytest -q tests` | `_invoke_pi`・`build_pi_env`・Pi のディレクトリの用意・ループの `backend` の分岐が入り、AC2・AC4〜AC6 の検査が通る。試行の後に `PI_CODING_AGENT_DIR` のパスが無い | いいえ |
| S6 | Pi の JSON の行からセッション ID・最後の応答・使用量を読み、成功を受け取り、失敗（起動できない・0以外・応答の失敗・JSON 無し・モデル違い）を理由付きで次の候補へ回し、枯渇はエラーの文と標準エラーだけで判定する | AC10, AC13, AC14, AC16 | 振る舞いを切り替えられる mock の `pi`（成功、0以外、`stopReason: "error"`、`aborted`、JSON 無し、`model` 違い、JSON でない行の混入、ユーザーのメッセージに `credit_balance_exhausted` を含む成功）、mock の codex・claude、要約・meta・`failed-runs`・標準出力の目印の文字列 | `uvx pytest -q tests -k pi_output` → `uvx pytest -q tests` | `parse_pi_events` と判定の順（設計「Pi の出力の読み取り」1〜7）が入り、各ケースの `reason_code`・circuit のファイルの有無・記録に生の出力とキーが無いことの検査が通る | いいえ |
| S7 | **障害注入**: Pi の API の枠が `credit_balance_exhausted`（HTTP 429 の文）で失敗すると、OpenAI の circuit が開き、同じ実行の中で `codex`（サブスクリプション）の結果を得て、次の実行では API の枠を `circuit_open` で飛ばす | AC11 | 1回目は `stopReason: "error"`・`errorMessage: "429 ... credit_balance_exhausted ..."` を出して 0 で終わる mock の `pi`、成功する mock の codex、`REVIEW_RUN_STATE_DIR` の一時ディレクトリ | `uvx pytest -q tests -k credit_exhausted_fallback` → `uvx pytest -q tests` | 1回目: exit 0、`fallback: true`、`fallback_reason: "quota_exhausted"`、`attempts` が `[pi/api_credit/failed/quota_exhausted, codex/subscription/succeeded]`、`circuit-openai.json` の `open: true`。2回目: mock の pi が呼ばれず、`attempts` の1件目が `skipped`・`circuit_open`。月が替われば（`now` を進めて）API の枠をまた試す | いいえ |
| S8 | Pi の結果を `--resume` で同じ Pi のセッションに継続し、バックエンドが替わった・ファイルが無いときは白紙で引き継ぐ | AC15 | セッションのヘッダの行を `--session-dir` の下に書く mock の `pi`、2回目の引数とプロンプト、0.2.0 の形の meta（`backend` 無し）を置いた review-dir | `uvx pytest -q tests -k pi_resume` → `uvx pytest -q tests` | `route_of`・`resolve_resume` のバックエンドの比較・`find_pi_session_file` が入り、2回目に `--session <絶対パス>`、`api_backend` を替えた2回目で `--session` が無く引き継ぎの節があり、0.2.0 の meta の経路の判定の検査が通る。既存の resume のテストも通る | いいえ |
| S9 | Pi の経路でも、レビュー中に作業ツリーが変わると結果を拒む | AC17 | 実行中にレビュー対象のファイルを書き換える mock の `pi`、契約の `worktree-digest.py`（既存のテストと同じ用意） | `uvx pytest -q tests -k pi_digest` → `uvx pytest -q tests` | exit 20 と `error` の検査が通り、`latest.meta.json` が進まない | いいえ |
| S10 | 版が 0.3.0 になり、README・`config.example.toml`・help が新しい設定と仕組みを説明し、実の Pi 0.73.1 が同梱の拡張をエラーなしに読み込む | AC19, R14 | `review-run --version`、`rg`、差分を読む、`.workbench/pi` の実の Pi で `--help` | `uvx pytest -q tests && ruff check src tests && node --test tests/pi_extensions/ && uv run --project . review-run --version && rg -n "api_backend" README.md config.example.toml src/review_run/cli.py && rg -n "credit_balance_exhausted" README.md && PI_CODING_AGENT_DIR="$(mktemp -d)" PI_OFFLINE=1 .workbench/pi/node_modules/.bin/pi --no-extensions -e src/review_run/pi_extensions/readonly_git.ts --tools read,grep,find,ls,git_readonly --help` | 版が 0.3.0（`pyproject.toml`・`__init__.py`）。README に、`api_backend` の表、Pi の導入（`npm install -g @mariozechner/pi-coding-agent`）と `git_readonly` に要る Git 2.45 以上、読み取り専用の三段の防御、`git_readonly` の許可リスト（許可しないものは拒む）と `GIT_NO_LAZY_FETCH`、認証の隔離、`--pi-cmd`、`backend` の記録、`credit_balance_exhausted` と circuit がある。`config.example.toml` の OpenAI が `api_backend = "pi"`。実の Pi の `--help` が 0 で終わり、標準エラーに拡張の読み込みのエラーが無い。実のキー・本人の絶対パスが差分に無い（`git diff main -- . ':!docs/specs' \| rg -n "sk-[A-Za-z0-9]{8,}\|/Users/"` が空） | いいえ |

### セキュリティ境界のテストの一覧（S3。`readonly_git_core.ts` の許可リストと取得の制御）
表駆動。拒むケースはすべて `GitArgError`（版の区分は `GitVersionError`）で、偽の git の記録のファイルができないことも確かめる。許可リスト（設計「拡張（`readonly_git_core.ts`）」の表）の各完全一致・各パターンについて、少なくとも1つの許可の例をテストに入れる（表とテストの食い違いを防ぐ）。

| 区分 | 入力（`args`） | 期待 |
|---|---|---|
| 許可 | `["status"]`、`["status","--short"]`、`["diff","--stat","main...HEAD"]`、`["diff","--cached"]`、`["show","HEAD:README.md"]`、`["log","--oneline","-n","5"]`、`["log","-p","--","src"]`、`["rev-parse","HEAD"]`、`["ls-files"]`、`["merge-base","main","HEAD"]`、`["branch","--show-current"]`、`["diff","--no-ext-diff"]`、`["status","--porcelain=v2","-uno"]`、`["diff","-U10","--diff-filter=AM","HEAD~1.."]`、`["show","--diff-merges=first-parent","HEAD"]`、`["log","--format=%H %s","--since=2026-01-01","-20"]`、`["rev-parse","--abbrev-ref","HEAD"]`、`["ls-files","--others","--exclude-standard"]`、`["merge-base","--is-ancestor","main","HEAD"]` | 起動。argv の先頭が `--no-pager --no-optional-locks <sub>`、diff・show・log は続けて `--no-ext-diff --no-textconv` |
| サブコマンド | `["commit","-m","x"]`、`["push"]`、`["config","x","y"]`、`["checkout","main"]`、`["reset","--hard"]`、`["clean","-fd"]`、`["stash"]`、`["gc"]`、`["fetch"]`、`["apply"]`、`["grep","x"]`、`["format-patch","HEAD~1"]` | 拒否 |
| branch の形 | `["branch"]`、`["branch","-D","x"]`、`["branch","--show-current","x"]`、`["branch","new"]` | 拒否 |
| 設定・場所 | `["log","-c","core.pager=sh"]`、`["log","-cfoo"]`、`["log","-C","/tmp"]`、`["log","-C/tmp"]`、`["diff","--config-env=x=y"]`、`["status","--git-dir=/tmp/x"]`、`["status","--git-dir","/tmp/x"]`、`["status","--work-tree=/tmp"]`、`["log","--namespace=x"]`、`["log","--exec-path=/tmp"]`、`["log","--super-prefix=x"]`、`["diff","--attr-source=HEAD"]` | 拒否 |
| 外部コマンド・書き込み | `["diff","--ext-diff"]`、`["diff","--textconv"]`、`["show","--output=/tmp/x"]`、`["log","--output","/tmp/x"]`、`["diff","--no-index","/etc/passwd","x"]`、`["log","--paginate"]`、`["diff","--open-files-in-pager"]` | 拒否 |
| 省略形 | `["diff","--out=/tmp/x"]`、`["diff","--ext"]`、`["diff","--text"]`、`["status","--git"]`、`["status","--work"]`、`["log","--o"]`、`["log","--rem"]`、`["log","--sta"]` | 拒否 |
| 再マージ差分（`.git/objects/` に書く） | `["log","--remerge-diff"]`、`["show","--remerge-diff","HEAD"]`、`["log","-p","--diff-merges=remerge"]`、`["show","--diff-merges=r"]`、`["log","--diff-merges=on"]`、`["log","-m","-p"]`、`["diff","--remerge-diff"]` | 拒否 |
| 未確認のオプション | `["log","--frobnicate"]`、`["diff","--color"]`、`["log","--show-signature"]`、`["log","--format=%G?"]`、`["log","--pretty=%GG"]`、`["status","-sb"]`、`["diff","-pw"]`、`["rev-parse","--git-path","x"]`、`["ls-files","--with-tree=HEAD"]`、`["merge-base","--fork-point","main"]`、`["log","-"]` | 拒否 |
| 許可した値の外 | `["status","--porcelain=v3"]`、`["status","--untracked-files=yes"]`、`["log","-n","abc"]`、`["log","-n"]`、`["diff","-Ufoo"]`、`["log","--date=format:%c"]`、`["diff","--diff-filter=Z"]` | 拒否 |
| リポジトリの外の位置引数 | `["diff","/etc/passwd","x"]`、`["show","../x"]`、`["log","--","a/../../x"]` | 拒否 |
| `--` の後 | `["diff","--","--output=/tmp/x"]` | 拒否（安全側） |
| 形の上限 | `[]`、65 個の引数、4097 文字の引数、`["log","a\u0000b"]`、文字列でない要素 | 拒否 |
| シェルを介さない | `["log","--format=%H; touch /tmp/pwned"]`、`["show","$(touch x)"]` | 起動し、偽の git がその文字列をそのまま1つの引数として受け取る。ファイルはできない |
| 上限 | 70 KiB を出す偽の git | 出力が 64 KiB で切られ、`truncated: true`、`formatGitResult` に印 |
| 時間切れ | 眠り続ける偽の git、`timeoutMs: 200` | `timedOut: true`、子が終わっている |
| 環境 | `gitChildEnv({GIT_DIR:"x", GIT_WORK_TREE:"y", GIT_EXTERNAL_DIFF:"z", GIT_CONFIG_COUNT:"1", GIT_NO_LAZY_FETCH:"0", OPENAI_API_KEY:"k", ANTHROPIC_API_KEY:"k", PATH:"/bin"})` | `GIT_*`（入れる `GIT_PAGER`・`GIT_TERMINAL_PROMPT`・`GIT_OPTIONAL_LOCKS`・`GIT_NO_LAZY_FETCH` を除く）と `*_API_KEY` が無く、`PATH` が残り、`GIT_PAGER=cat`、`GIT_NO_LAZY_FETCH=1`（`base` の `0` を上書き） |
| 取得の制御（実行） | 許可の `["status"]` を偽の git で実行 | 偽の git が受け取った環境に `GIT_NO_LAZY_FETCH=1` |
| Git の版 | `--version` に `git version 2.44.2` を返す偽の git、`not git` を返す偽の git、`--version` で exit 1 の偽の git。`parseGitVersion` に `git version 2.56.0`・`git version 2.54.0 (Apple Git-157)`・`git version 2.45`・空文字 | 前の3つは `GitVersionError` で、本体の呼び出しの記録のファイルができない。`parseGitVersion` は `[2,56,0]`・`[2,54,0]`・`[2,45,0]`・`null` |
| 場所 | `runGitReadonly("relative/path", ["status"])`、存在しないディレクトリ | 拒否 |

### 課金フォールバックの障害注入のテストの一覧（S1・S6・S7）
| ステップ | 注入 | 期待 |
|---|---|---|
| S1 | mock の codex（API の枠）が標準エラーに `Error: 429 {"code":"credit_balance_exhausted"}` を出して exit 1 | `quota_exhausted`、`circuit-openai.json`、サブスクリプションの枠で成功 |
| S1 | 同じく `CREDIT_BALANCE_EXHAUSTED` の大文字 | 同上 |
| S6 | mock の pi のユーザーのメッセージ・道具の結果に `credit_balance_exhausted`、最後の応答は成功 | 成功、circuit のファイル無し |
| S6 | mock の pi が `stopReason: "error"`、`errorMessage: "500 internal error"` | `cli_failed`、circuit のファイル無し、次の候補へ |
| S7 | mock の pi が `stopReason: "error"`、`errorMessage: "429 You have exhausted your credit balance (credit_balance_exhausted)"`、exit 0 | 上の表の S7 の完了条件 |
| S7 | 同じく、mock の pi が exit 1 で標準エラーにだけ `credit_balance_exhausted` | `quota_exhausted` と circuit |

## 関門
- 区切り: なし（`standard` の既定。S10 の後、最終品質ゲートへそのまま進む。セキュリティ境界は S3 の表駆動のテストと、最終品質ゲートの `security-baseline` の観点で確かめる）
- 最終品質ゲートの範囲: 開始のコミット（S0 の時点の `HEAD`。仕様書の合格の記録のコミット）から S10 まで。`docs/specs/pi-api-backend/` は根拠として含め、変更の対象としては扱わない
- 最終品質ゲートで足す観点: `test-adequacy`（障害注入と拒否のテストの十分さ）、`security-baseline`（読み取り専用の境界、認証の隔離、機密の非露出）、`compatibility-regression`（既定の設定での 0.2.0 の挙動と meta の互換）
- test_commands:
  1. `uvx pytest -q tests`
  2. `ruff check src tests`
  3. `node --test tests/pi_extensions/`
  4. `uv build --wheel --out-dir .workbench/build`（S4 の wheel の中身の検査を含めて流す）
- record_paths: `docs/specs/pi-api-backend/report.md`
- second_opinion: `none`
- merge: `agent`
- merge_permission: 本人の発言「私の承認なくあなたの方で品質ゲートクリアしているものについてはマージをしながら進めてください」（2026-12-08。review-run の作業の会話の記録。統括のメモリ `review-run-merge-permission` に保存）。review-run（`chemitaro/review-run`）の PR に限る。このリポジトリに CI は無く、`coding-task` の merge の CI の条件は本人の明示の許可として扱う

## モデルと推論
- 仕様化（記録）: Opus 5.5（`claude-opus-5-5`）/ medium（起動した側: 統括役。依頼書 task_4b8044ab449a の「policy.md §2 仕様作成（specify）の standard の行」）
- 実装担当: impl codex GPT-6.2 Sol（`gpt-6.2-sol`）/ medium（理由: 方針§2 の実装担当「テストで確かめられる実装。バックエンドなど」の standard の値。Python と、Node のテストで確かめる小さな TypeScript で、フロントエンドの設計を含まない。依頼書の推奨と同じ）
- ステップの担当: S0〜S10 → impl
- 同じセッション: しない（理由: 実装のステップが11で2を超え、実装担当が Codex で仕様化のセッション（Opus）と違い、ステップは指示・skill・方針の文書ではない。依頼書が `same_session: true` を禁じている）
- spec-reviewer: Opus 5.5 / medium、code-reviewer: なし（区切りなし）、quality-gate-reviewer: Opus 5.5 / medium（2人目: なし）

## 検証
- 開始時の基準: S0 で `uvx pytest -q tests`・`ruff check src tests` の結果を記録する。
- 各ステップ: そのステップの `-k` のテストで Red → Green の後、`uvx pytest -q tests` 全件（S3・S4 は `node --test tests/pi_extensions/` も）。テストのファイル名・テスト名は実装担当が決める（上の `-k` の名前に当たるようにする）。
- mock の `pi` は既存の mock の claude・codex と同じく、テストの中で書く Python の実行ファイルにし、振る舞いをファイルで切り替え、引数・環境の名前・作業ディレクトリ・標準入力の先頭を記録のファイルに書く。キーは偽の値（`sk-test-…`）を使い、記録や要約に値が出ないことを確かめる。
- レビュアーが起動されないこと（AC3、S3 の拒否）は、mock・偽の git の記録のファイルが無いことで確かめる。
- 回帰: provider・billing・フォールバック・circuit・resume・`--output` の衝突・digest・packet 版2・`pin` の既存のテストが、`attempts` の `backend` の追加の他は変わらずに通る。

## rollback
- マージの前: ブランチを捨てるだけ。
- マージの後に問題が出たとき: 利用者は `uv tool install --force "review-run @ git+https://github.com/chemitaro/review-run.git@2417431bb9410a50ab60e6e88de1aac5d7d71494"` で 0.2.0 に戻す。0.3.0 の meta の `backend` の欄は 0.2.0 では読まれず無害。または `config.toml` から `api_backend` を消せば、0.3.0 のまま 0.2.0 と同じ経路に戻る（既定が公式 CLI のため）。
- 前へ進めて直す場合: 0.3.1 の PR を出す。

## exit / handoff
- 完了: S0〜S10 のコミット、最終品質ゲートの合格、PR、merge（`agent`）。
- 残るリスク: U1（Pi を通した `credit_balance_exhausted` の文の形）と U2（実のキーでの Pi の実地の確認）は、要件の未決事項のとおり統括・本人に返す。Pi の CLI の契約は 0.73.1 で確かめた。Pi の版が上がって引数が変わると API の枠が `cli_failed` になり、サブスクリプションの枠へ落ちる（レビューは完了する）。
