---
種別: 要件定義書
ID: "pi-api-backend"
タイトル: "review-run 0.3.0 — Pi による API クレジット共通バックエンドと読み取り専用 Git 拡張"
状態: "draft"
最終更新: "2026-12-09"
---

# review-run 0.3.0 — Pi による API クレジット共通バックエンドと読み取り専用 Git 拡張 — 要件定義

## 保証レベル
- **`standard`**
- 理由: 公開 CLI の中核（課金の経路の選択とフォールバック）に、新しい外部の実行エンジン（Pi）と、レビュアーに渡す道具（`git_readonly`）を足す。失敗すると、(1) レビュアーが作業ツリーを書き換える・任意のコマンドを実行する（読み取り専用の境界の破れ）、(2) API キーや利用者の OAuth の認証が子プロセスや記録に漏れる、(3) 枯渇の検知が外れて毎回失敗する経路を試し続ける、が起こりうる。
- risk factor: 認証情報の扱い、読み取り専用のセキュリティ境界、課金のフォールバック、公開リポジトリ（MIT）での機密の非露出。
- `strict` にしない理由: 影響はこの CLI の利用者（本人）の手元の作業とレビューの結果に閉じ、作業ツリーの事後の検証（`get_worktree_digest`）と `validate-review.py` の契約の検証という既存の二段目の防御が残る。戻すのは `uv tool install --force` で前の版に戻すだけで済む。
- 再評価の条件: 他人が使う配布物として公開の告知をするとき、または `git_readonly` に書き込みを伴うサブコマンドを足すときは `strict` に上げる。

## 目的
利用側のエージェントが `--billing` やバックエンドを意識せず通常の `review-run run` を実行するだけで、「API クレジットの枠（Pi など、プロバイダごとに設定したバックエンド）→ 枯渇したら月次のサーキットブレーカーを開き、同じ実行の中で公式 CLI のサブスクリプションの枠へ自動で切り替え」が動き、API の枠のレビュアーは物理的に読み取り専用で、Git の履歴と差分だけを安全に読める状態にする。

## 背景
- 0.2.0 の API の枠は、Anthropic が `claude -p --bare`、OpenAI が `codex exec` で動く。OpenAI の組織によっては、ChatGPT サブスクリプションの特典の API クレジットを Codex で使えず（README の「provider ごとの billing」）、`billing = "sub-only"` で API の枠を捨てるしかなかった。
- Pi（`@mariozechner/pi-coding-agent`、確認した版 0.73.1）は、OpenAI・Anthropic の API キーで動く軽量のコーディングエージェントで、組み込みの道具を許可リスト（`--tools`）で絞れ、TypeScript の拡張（`-e`）で道具を足せる。これを API の枠の共通の実行エンジンにする。
- サブスクリプションの枠は、各社の規約に沿うため公式 CLI（Anthropic → `claude -p`、OpenAI → `codex exec`）のままにする（利用者の決定）。
- OpenAI の特典クレジットの枯渇は、HTTP 429 の `credit_balance_exhausted` で返る（利用者の提示）。今の `QUOTA_PATTERNS` はこれを含まない。

## 観測可能な要件
- **R1（バックエンドの設定）**: `config.toml` の `[providers.<provider>]` に `api_backend` を書ける。Anthropic は `"claude"`・`"pi"`、OpenAI は `"codex"`・`"pi"` を受け付け、既定は今の挙動と同じ（Anthropic `"claude"`、OpenAI `"codex"`）。それ以外の値・型は exit 64。`api_backend` は API の枠にだけ効き、サブスクリプションの枠は常に公式 CLI。
- **R2（自動の経路）**: 利用側が `--billing`・バックエンドを指定しない通常の `review-run run` で、候補は今と同じ順（API の枠 → サブスクリプションの枠、各枠の中で provider の順）に試され、API の枠の候補は `api_backend` のバックエンドで実行される。
- **R3（Pi の読み取り専用）**: Pi で実行するとき、Pi が使える道具は `read`・`grep`・`find`・`ls`・`git_readonly` だけで、組み込みの `bash`・`write`・`edit` は渡さない。Pi の拡張・skill・プロンプトのテンプレート・テーマ・文脈のファイル（`AGENTS.md`・`CLAUDE.md`）の自動の探索を止め、review-run が同梱する拡張だけを明示して読み込む。
- **R4（`git_readonly`）**: review-run のパッケージは TypeScript の Pi 拡張を同梱し、Pi に道具 `git_readonly` を1つだけ登録する。`git_readonly` は、シェルを介さず `git --no-pager` を実行し、許すのは `status`・`diff`・`show`・`log`・`rev-parse`・`ls-files`・`merge-base`・`branch --show-current` だけ。オプションはサブコマンドごとに、読み取りだけで外部のコマンドを起動しないと確かめたもの（とその値）だけを許可リストで通し、それ以外（`--remerge-diff` のような `.git/` の下に書くもの、`-c`、`--config-env`、`--ext-diff`、`--textconv`、`--output`、`--git-dir`、`--work-tree`、省略形、未確認のオプションすべて。全体は設計書）は実行せずに拒む。git の子プロセスには `GIT_NO_LAZY_FETCH=1` を渡し、部分クローンでの欠落オブジェクトの自動取得（ネットワークとオブジェクトの格納への書き込み）をさせない。これを保証できない git（2.45 未満）では `git_readonly` を実行せずにエラーにする。出力は 64 KiB で切り詰め、15 秒で打ち切る。
- **R5（二段の防御の維持）**: どのバックエンドでも、レビューの前後の `get_worktree_digest` の比較を続け、変化があれば結果を拒む（exit 20、今と同じ）。
- **R6（認証の隔離）**: Pi の設定ディレクトリ（`PI_CODING_AGENT_DIR`）は実行ごとの一時ディレクトリにし、終わったら消す。利用者の `~/.pi/agent`（OAuth の `auth.json`、全体の設定・拡張）を読まない。API キーは環境変数（OpenAI は `OPENAI_API_KEY`、Anthropic は `ANTHROPIC_API_KEY`）でだけ渡し、コマンドラインの引数・記録・標準出力に出さない。Pi の子プロセスには、使わない provider の API キーと、review-run の API キーの変数（`auth.*_key_env`）を渡さない。
- **R7（レビュー対象の設定を読まない）**: Pi は、レビュー対象のリポジトリにある Pi の設定（`.pi/settings.json`・`.pi/extensions`・`.pi/SYSTEM.md` など）を読まず、そこに書かれたパッケージの導入やコマンドを実行しない。
- **R8（セッションの継続）**: Pi で得た結果の meta に Pi のセッション ID を残し、`--resume`（または `--resume <SESSION_ID>`）で、同じ provider・枠・バックエンドの経路なら同じ Pi のセッションを継続する。継続できないとき（セッションが見つからない、バックエンドが替わった）は、今と同じく前回の P0/P1 と著者回答メモを引き継いだ白紙のセッションで続ける。
- **R9（枯渇の検知とフォールバック）**: `QUOTA_PATTERNS` に `credit_balance_exhausted` を足す。API の枠の試行が枯渇で失敗したら（バックエンドを問わず）、その provider の月次のサーキットブレーカーを開き、同じ実行の中で次の候補（サブスクリプションの枠の公式 CLI を含む）へ進む。開いている間、その provider の API の枠は `circuit_open` で飛ばす（今と同じ）。
- **R10（Pi の失敗の扱い）**: Pi が起動できない（未導入など）、0 以外で終わる、最後の応答が失敗・中断、結果の JSON が無い、要求と違うモデルで応答した、のどれでも、その試行を失敗として記録し、次の候補へ進む。枯渇の判定は、Pi の最後の応答のエラーの文と標準エラーだけから行い、プロンプトやレビュー対象の文書の文字列では判定しない。
- **R11（記録）**: 要約・`round-<n>.meta.json`・`latest.meta.json`・`failed-runs` の `attempts` の各要素と、要約・meta の経路の欄に、使ったバックエンド（`backend`: `"claude"`・`"codex"`・`"pi"`）を出す。既存の欄（`provider`・`billing_tier`・`model`・`effort`・`mode`・`outcome`・`reason_code`・`cli_exit_code`、`fallback`・`fallback_reason`）の意味は変えない。
- **R12（既存の契約の維持）**: `validate-review.py` による結果の検証、`round-<n>.json`・`.meta.json`・`.check.json`・`latest.meta.json` の規則、`re-review-handoff.md` の引き継ぎ、終了コード（0・3・10・20・64）、packet 版2・`pin` の契約は変えない。
- **R13（状態の表示）**: `review-run status` が、provider ごとに解決した `api_backend` を表示する。
- **R14（版と文書）**: 版を 0.3.0 にし、README・`config.example.toml`・`--help` に、`api_backend`、Pi の導入と読み取り専用の仕組み、`--pi-cmd`、`backend` の記録、`credit_balance_exhausted` を説明する。公開リポジトリに、実の API キー・個人のパス・内部の機密を書かない。

## スコープ
- 対象: `src/review_run/`（`config.py`・`circuit.py`・`runner.py`・`cli.py`・新しい `pi_extensions/`・新しいプロンプトのファイル）、`tests/`、`README.md`、`config.example.toml`、`pyproject.toml`（版）。
- 対象外: サブスクリプションの枠の公式 CLI の呼び出しの方法（`claude -p --permission-mode plan`、`codex exec -s read-only`）、Anthropic・OpenAI 以外の provider、Pi の対話モード・RPC モード、Pi を使う GUI、review-contracts（`validate-review.py`・schema）の変更、利用側の skill（`~/.agents`）の変更、Pi 自体の導入の自動化（README で手順を示すだけ）。
- 維持する境界: 終了コードの意味、packet・campaign の入力の契約、`latest.meta.json` を進める条件、子プロセスの生の出力を記録に残さない規則、API キーを伏せる規則。

## 失敗・境界条件
- Pi が未導入（`pi` が PATH に無い）: API の枠の試行は `cli_launch_failed` で失敗し、サブスクリプションの枠へ進む。circuit は開かない。
- Pi の JSON の行に JSON でない行が混ざる、出力が空、セッションのヘッダが無い: 読めない行は飛ばす。最後の assistant の応答が無ければ `invalid_output`。
- Pi の最後の応答の `stopReason` が `error`・`aborted`: エラーの文と標準エラーが枯渇の文字列を含めば `quota_exhausted`、そうでなければ `cli_failed`。Pi は `--mode json` では失敗でも 0 で終わりうるので、終了コードだけで成否を決めない。
- Pi が要求と違うモデル（あいまいな一致の置き換え）で応答した: `model_mismatch` で失敗にする。circuit は開かない。
- `--resume <SESSION_ID>` の Pi のセッションのファイルが review-dir に無い: 継続をやめ、白紙で引き継ぐ（今の resume の失敗と同じ）。
- `api_backend` と `--resume` のセッションの経路のバックエンドが違う（設定を途中で替えた）: そのセッションは継続しない（白紙で引き継ぐ）。exit 64 にはしない。
- `git_readonly` に、許可されないサブコマンド・許可リストに無い引数（危険な引数を含む）・NUL を含む引数・多すぎる引数・リポジトリの外を指す位置引数（`/` で始まる、`..` の部分を含む）が渡された: git を起動せず、道具のエラーとしてレビュアーに返す。
- `git_readonly` の git が 2.45 未満、または版が読めない: 本体の git を起動せず、版の不足を道具のエラーとしてレビュアーに返す（レビュアーは `read`・`grep`・`find`・`ls` で続ける。レビューの試行自体は失敗にしない）。
- 部分クローンで、読もうとしたオブジェクトが手元に無い: git は取得せずに失敗し、その終了コードと標準エラーを道具の結果として返す。
- `git_readonly` の git が 15 秒を超える: 強制終了し、時間切れを道具のエラーとして返す。出力が 64 KiB を超える: 切り詰め、切り詰めた旨を付けて返す。
- `git_readonly` のリポジトリの位置（環境変数）が無い・ディレクトリでない: git を起動せずにエラー。
- `credit_balance_exhausted` の文字列が Pi のエラーの文に現れない形で返る可能性（下の未決事項 U1）: そのときは既存の英語の文言（`insufficient_quota`・`exceeded your current quota` など）でだけ検知され、検知できなければ `cli_failed` として次の候補へ進む（同じ実行は完了するが、circuit は開かない）。

## 受け入れ条件
- AC1: `api_backend` を書かない設定では、API の枠の Anthropic は `claude`、OpenAI は `codex` を起動し、0.2.0 の既存のテストが（`backend` の欄の追加を除き）そのまま通る。
- AC2: `[providers.openai] api_backend = "pi"` のとき、通常の `review-run run`（`--billing` なし）の OpenAI の API の枠は Pi を起動し、サブスクリプションの枠は `codex` を起動する。Anthropic でも同様に `"pi"` で Pi、サブスクリプションで `claude`。
- AC3: `api_backend` の不正な値（例: Anthropic に `"codex"`、文字列でない）は exit 64 で、どのレビュアーも起動しない。
- AC4: Pi の起動の引数は `-p`・`--mode json`・`--provider <provider>`・`--model <model>`・`--thinking <effort>`・`--tools read,grep,find,ls,git_readonly`・`--no-extensions`・`-e <同梱の拡張の絶対パス>`・`--no-skills`・`--no-prompt-templates`・`--no-themes`・`--no-context-files`・`--offline`・`--session-dir <review-dir の下>`・`--append-system-prompt <本文>` を含み、`bash`・`write`・`edit` を含まず、API キーを含まない。プロンプトは標準入力で渡る。
- AC5: Pi の子プロセスの環境で、`PI_CODING_AGENT_DIR` は実行ごとの一時ディレクトリ（試行の後に存在しない）、使う provider のキーの変数だけがキーを持ち、もう一方の provider のキー・`CODEX_API_KEY`・`auth.*_key_env` の変数は無い。作業ディレクトリはレビュー対象のリポジトリではなく、review-dir の下の Pi 専用の空のディレクトリで、`REVIEW_RUN_PI_REPO_ROOT` がレビュー対象のリポジトリの絶対パス。
- AC6: レビュー対象のリポジトリに `.pi/settings.json`（パッケージ・`npmCommand` を含む）を置いても、Pi の作業ディレクトリにも設定ディレクトリにも `.pi` が入らず、起動の引数が AC4 のとおり（設定の探索の場所が対象のリポジトリにならない）。
- AC7: `git_readonly` は、許可した8つの形（`branch` は `branch --show-current` だけ）で git を `shell: false` で起動し、`--no-pager` と `--no-optional-locks` を付け、`diff`・`show`・`log` には `--no-ext-diff` と `--no-textconv` を付ける。
- AC8: `git_readonly` は、許可しないサブコマンド（`commit`・`push`・`config`・`checkout`・`branch -D` など）、サブコマンドごとの許可リストに無い引数（例: `--remerge-diff`、`--diff-merges=remerge`、`--diff-merges=r`、`--diff-merges=on`、`-m`、`--show-signature`、`--format=%G?`、`--output=x`、`--out`、`--rem`、`--ext-diff`、`--textconv`、`-c`、`-cfoo`、`-C`、`--git-dir=…`、`--work-tree`、`--config-env`、`--exec-path`、`--no-index`、`--namespace`、`--color`、`-sb`、許可リストに無い未知のオプション `--frobnicate`）、許可した値の外の値（`--porcelain=v3`、`-n abc`）、`/` で始まる位置引数と `..` の部分を含む位置引数、NUL を含む引数、64 個を超える引数、4096 文字を超える引数を、git を起動せずに拒む。
- AC9: `git_readonly` の出力は UTF-8 で 64 KiB を超えると切り詰められ、切り詰めた印が付く。15 秒を超える git は強制終了され、時間切れのエラーになる。git の子プロセスの環境に、`GIT_DIR`・`GIT_WORK_TREE`・`GIT_EXTERNAL_DIFF`・`GIT_CONFIG*`・`*_API_KEY` が無く、`GIT_NO_LAZY_FETCH=1` がある。`git --version` が 2.45 未満・読めない git では、本体の git を起動せずにエラーになる。
- AC10: Pi の JSON の行から、セッション ID（ヘッダの `id`）、最後の assistant の応答の文、使用量を読み、文の JSON をレビューの結果として受け取る。`validate-review.py` の検証、`round-<n>.*`、`latest.meta.json` の規則は今と同じに働く。
- AC11: OpenAI の API の枠（Pi）の最後の応答のエラーの文に `credit_balance_exhausted`（または既存の枯渇の文字列）が含まれるとき、その試行は `quota_exhausted`、OpenAI の circuit が開き、同じ実行の中で `codex`（サブスクリプションの枠）で結果を得て、`fallback: true`、`fallback_reason: "quota_exhausted"`。次の実行では OpenAI の API の枠が `circuit_open` で `skipped` になる。
- AC12: `classify_failure`（と `is_quota_exhausted_error`）が `credit_balance_exhausted` を大文字・小文字を問わず枯渇と判定する。Claude・Codex の経路の API の枠で同じ文字列が出ても枯渇として circuit が開く。
- AC13: Pi の標準出力にプロンプト・文書・道具の出力として `credit_balance_exhausted` が現れても、最後の応答が成功なら枯渇と判定しない（成功として受け取る）。
- AC14: Pi が未導入（起動できない）のとき、API の枠は `cli_launch_failed`、circuit は開かず、サブスクリプションの枠で結果を得る。Pi が 0 以外で終わる・最後の応答が失敗（枯渇以外）・JSON が無い・モデルが違う、のときは、それぞれ `cli_failed`・`cli_failed`・`invalid_output`・`model_mismatch` で次の候補へ進む。
- AC15: Pi で得た結果の meta に `backend: "pi"` と Pi のセッション ID が残り、次の `--resume` で Pi に `--session <review-dir の下のセッションのファイルの絶対パス>` が渡る。meta の `backend` と今の `api_backend` が違えば `--session` を渡さず、前回の P0/P1 を引き継いだ白紙のプロンプトで起動する。0.2.0 の meta（`backend` 無し）は、API の枠なら Anthropic `claude`・OpenAI `codex` の経路として扱う。
- AC16: 要約・meta・`latest.meta.json`・`failed-runs` の `attempts` の各要素と経路の欄に `backend` が出る。標準出力・meta・circuit のファイル・`failed-runs` に、API キーの値と Pi の標準出力の生の文字列が出ない。
- AC17: 作業ツリーの digest が前後で変われば、Pi の経路でも exit 20 で結果を拒む。
- AC18: `review-run status` が provider ごとに `api_backend` を出す。
- AC19: 版が 0.3.0。README・`config.example.toml`・`--help` に R14 の内容があり、wheel に `review_run/pi_extensions/readonly_git.ts`（と分けたロジックのファイル）が入る。

## 制約・前提
- Python ≥ 3.11、依存のパッケージを足さない（標準ライブラリだけ）。
- 拡張は Pi 0.73.1 の拡張の API（`pi.registerTool`、`typebox` の `Type`）に従う。拡張のロジックの部分は Node の組み込み（`node:child_process` など）だけを使い、Node 24 の型の除去（type stripping）でそのまま実行・テストできる TypeScript（enum・namespace・引数のプロパティを使わない）にする。
- Pi の CLI の契約（確認した事実、0.73.1 の README・`docs/usage.md`・`dist/cli/args.js`・`dist/main.js`・`dist/modes/print-mode.js`・`dist/core/settings-manager.js` を読んだ。2026-12-09）:
  - 非対話は `-p`、JSON の行の出力は `--mode json`。1行目はセッションのヘッダ `{"type":"session","id":…,"cwd":…}`、以降はイベント（`message_end`・`agent_end` など）。
  - `--mode json` では、最後の応答が失敗でも終了コードは 0 になりうる（終了コードを 1 にするのは text モードだけ）。
  - 思考のレベルは `--thinking off|minimal|low|medium|high|xhigh`。モデルは `--provider <name> --model <id>`。`--provider` を付けた未知の id は「custom model id」として使われるが、その前にあいまいな一致を試す。
  - `--tools` は組み込み・拡張・独自の道具すべてに効く許可リスト。拡張の道具も名前を並べないと使えない（依頼書の `--tools read,grep,find,ls` に `git_readonly` を足す必要がある）。
  - セッションの継続は `--session <path|id>`。`--resume`（`-r`）は対話で選ぶ画面で、非対話には使えない。`--session` の ID の一致が他のプロジェクトにあると確認の入力を求めるため、ファイルの絶対パスで渡す。セッションは作成時の作業ディレクトリを記録し、継続時にそのディレクトリが無いと非対話では失敗する。
  - 設定ディレクトリは `PI_CODING_AGENT_DIR`（既定 `~/.pi/agent`、`auth.json`・`settings.json`・拡張を含む）。作業ディレクトリの `.pi/settings.json` を読み、そこに書かれたパッケージを起動時に自動で導入し、`npmCommand` を実行しうる。
  - API キーの変数は OpenAI `OPENAI_API_KEY`、Anthropic `ANTHROPIC_API_KEY`。
  - 起動時のネットワーク（更新の確認・テレメトリ）は `--offline`（`PI_OFFLINE=1`）で止まる。
  - 一時的なエラー（429 を含む）は Pi が既定で最大3回まで再試行する（2・4・8 秒）。
- Pi の API キーのエラーの文は、OpenAI・Anthropic の SDK の `error.message`（例: `429 <サーバーの message>`）で、エラーのコード（`code`）が文に含まれない可能性がある（pi-ai 0.73.1 の `providers/openai-responses.js`・`anthropic.js` を読んだ。SDK 側の文の組み立ては未確認）。
- Git の版: `git_readonly` は Git 2.45.0 以上を要する（欠落オブジェクトの自動取得を止める `GIT_NO_LAZY_FETCH` が入った版。2026-12-09 の手元は Homebrew の 2.56.0、Apple Git 2.54.0）。それより古い git では `git_readonly` だけが使えず、Pi のレビュアーは `read`・`grep`・`find`・`ls` で続ける。README の Pi の導入の節に書く。
- Git 2.56.0 の確認した事実（S3 着手前、実装担当の報告。`log-tree.c`・`tmp-objdir.c`・部分クローンの文書）: `--remerge-diff`（`--diff-merges=remerge`）は再マージの結果を一時のオブジェクトのディレクトリ（`.git/objects/` の下）に書く。部分クローンでは通常のオブジェクトの読み出しが欠落オブジェクトを自動で取得し、Git の状態を更新しうる。`--no-optional-locks` と外部の差分の禁止だけでは R4 を満たせない。
- 脅威のモデル: 信頼しないのはレビュアー（モデル。レビュー対象の文書によるプロンプトの注入を受けうる）が作る道具の引数。利用者のリポジトリの Git の設定（`.git/config`）は、利用者自身が `git status` を打つのと同じ扱い（信頼する）。レビュー対象のリポジトリにコミットされた Pi の設定（`.pi/`）は信頼しない（R7）。
- 公開リポジトリ: 文書・テスト・例に、実の API キー、本人の環境の絶対パス、内部の機密を書かない。

## 決定事項
| ID | 決定 | 決めた人・日付 | 根拠 |
|---|---|---|---|
| D1 | API の枠の実行エンジンに Pi を使えるようにし、`[providers.<provider>] api_backend` でプロバイダごとに切り替える。OpenAI は `"pi"` が本命、Anthropic は `"pi"` か `"claude"` を選べる | 本人（統括の依頼書で伝達）、2026-12-09 | 依頼書 task_4b8044ab449a「背景と確定要件」1 |
| D2 | サブスクリプションの枠は公式 CLI（`claude -p`・`codex exec`）のまま | 本人（同上） | 同 1 |
| D3 | 利用側は `--billing`・バックエンドを指定せず、自動で API の枠 → 枯渇時の circuit → サブスクリプションの枠 | 本人（同上） | 同 1 |
| D4 | Pi は `read,grep,find,ls` と同梱の `git_readonly` だけ。`git_readonly` は `shell: false`、8つの形の許可リスト、危険な引数の拒否（D15 でオプションの許可リストに改めた）、64 KiB・15 秒 | 本人（同上） | 同 2 |
| D5 | Pi の設定ディレクトリを一時ディレクトリに隔離し、キーは環境変数だけ | 本人（同上） | 同 3 |
| D6 | `credit_balance_exhausted` を `QUOTA_PATTERNS` に足し、枯渇で circuit を開いて同じ実行の中でサブスクリプションの枠へ | 本人（同上） | 同 3 |
| D7 | `api_backend` の既定は 0.2.0 と同じ（Anthropic `claude`、OpenAI `codex`）。`config.example.toml` では OpenAI を `"pi"` にして推奨を示す | 仕様担当（Opus 5.5）、2026-12-09。統括へ報告 | 既存の利用者の設定を書き換えずに 0.3.0 へ上げられる。Pi は別に導入が要り、未導入の環境で既定を Pi にすると毎回 `cli_launch_failed` の警告が出る |
| D8 | Pi の作業ディレクトリをレビュー対象のリポジトリにせず、review-dir の下の Pi 専用の空のディレクトリにする。ファイルは絶対パスで読ませる | 仕様担当、2026-12-09 | Pi は作業ディレクトリの `.pi/settings.json` からパッケージを自動で導入し `npmCommand` を実行しうる（上の「制約・前提」）。レビュー対象に置かれた設定でコードが実行されると読み取り専用の境界が破れる |
| D9 | `--tools` に `git_readonly` を含める | 仕様担当、2026-12-09 | Pi の `--tools` は拡張の道具にも効く（確認した事実）。含めないと D4 の道具が使えない |
| D10 | 継続は `--resume` ではなく `--session <ファイルの絶対パス>` | 仕様担当、2026-12-09 | Pi の `--resume` は対話の選択画面（確認した事実）。依頼書の「`--resume`」はこの意図と解する |
| D11 | 枯渇の判定は Pi の最後の応答のエラーの文と標準エラーだけで行う | 仕様担当、2026-12-09 | Pi の JSON の標準出力はプロンプトと文書を含み、この仕様のように枯渇の文字列を含む文書のレビューで誤判定する |
| D12 | 要求と違うモデルで応答したら `model_mismatch` で失敗にする | 仕様担当、2026-12-09 | Pi の `--model` はあいまいな一致で別のモデルを選びうる。現場の試用（`docs/review/20261207-field-trial-findings.md` P3）の「意図しないモデルでのレビューが合格の証拠になる」を避ける |
| D13 | circuit は provider 単位のまま（バックエンドで分けない）、月次のまま | 仕様担当、2026-12-09 | クレジットは provider のアカウントの残高で、バックエンドを替えても同じく枯れている。依頼書は「月次（または設定可能な）」で、月次で足りる |
| D14 | 計画の `merge` は `agent` | 本人、2026-12-08 | 本人の発言「私の承認なくあなたの方で品質ゲートクリアしているものについてはマージをしながら進めてください」（review-run の作業での記録。plan.md の関門） |
| D15 | `git_readonly` の引数の検査を、拒否リストからサブコマンドごとの確認済みのオプション・値だけの厳格な許可リストに改める。8つのサブコマンドの形と既存の許可の例は保つ | 統括（推奨案の採用）、2026-12-09 | 拒否リストにないオプション `--remerge-diff` が `.git/objects/` に書く（上の「制約・前提」）。未知・将来のオプションを既定で拒むため |
| D16 | git の子プロセスに `GIT_NO_LAZY_FETCH=1` を渡し、Git 2.45 未満・版が読めないときは `git_readonly` を実行しない | 統括（推奨案の採用）、2026-12-09 | 部分クローンの自動取得はネットワークに出てオブジェクトの格納を書き換え、事後の作業ツリーの digest で検知できない。古い git は変数を黙って無視する |

## 未決事項
| ID | 内容 | 持ち主 | 扱い |
|---|---|---|---|
| U1 | OpenAI の特典クレジットの枯渇が、Pi を通したときにエラーの文へ `credit_balance_exhausted` の文字列として現れるか（SDK がサーバーの `code` を文に入れない可能性） | 実装担当が確認、判断は統括 | 実装の S0 で、Pi が使う `openai` SDK の `APIError` の文の組み立てを読み、結果を report.md に書く。文に `code` が入らないと分かれば、統括に返す（候補: (a) 既存の英語の文言の検知で足りるとして進める、(b) Pi の拡張でエラーを読み替える仕組みを別の作業で作る）。この仕様の受け入れ条件（AC11〜AC13）は、文字列が文に現れる前提の障害注入で確かめる |
| U2 | 実の API キーを使った Pi の実地の1回（実際のモデルでの JSON の出力の形の確認） | 本人 | 実装の担当は実の API キーを読まない。PR の後、本人の環境で `review-run run` を1回行い、結果を report.md に追記するかを本人が決める |
