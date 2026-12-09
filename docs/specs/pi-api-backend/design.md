---
種別: 設計書
ID: "pi-api-backend"
タイトル: "review-run 0.3.0 — Pi による API クレジット共通バックエンドと読み取り専用 Git 拡張"
状態: "draft"
最終更新: "2026-12-09"
依存: ["requirement.md"]
---

# review-run 0.3.0 — Pi による API クレジット共通バックエンドと読み取り専用 Git 拡張 — 設計

## 方針
- 候補（`Candidate`）に「バックエンド」を足す。バックエンドは `(provider, billing_tier)` と設定から決まる純粋な関数で決め、候補の順・枠の絞り込み・circuit・フォールバックの仕組み（`plan_attempts`・`execute_review` のループ）はそのまま使う。サブスクリプションの枠は常に公式 CLI。
- Pi の呼び出しは、`_invoke_anthropic`・`_invoke_openai` と同じ形の `_invoke_pi` を1つ足し、`InvokeResult` を返す。ループの分岐は `candidate.backend` で選ぶ。
- 読み取り専用は三段で守る: (1) Pi に渡す道具を許可リストで絞る（`--tools`）、(2) 唯一の追加の道具 `git_readonly` は、サブコマンドごとに確認済みのオプションと値だけを通す厳格な許可リストで引数を検査し、部分クローンの欠落オブジェクトの自動取得（lazy fetch）を止めたうえで、シェルを介さず読み取りのサブコマンドだけを実行する、(3) 事後に `get_worktree_digest` を比べる（既存）。加えて、Pi の設定ディレクトリと作業ディレクトリを review-run が用意した場所にし、利用者とレビュー対象の Pi の設定・拡張を読ませない。
- 拡張は、Pi に依存しない純粋なロジック（`readonly_git_core.ts`）と、Pi に登録するだけの薄い部分（`readonly_git.ts`）に分け、ロジックを Node の組み込みのテストで直接確かめる。

### 採らなかった案
| 案 | 採らなかった理由 |
|---|---|
| `api_backend` の既定を OpenAI `"pi"` にする | Pi は別の導入が要り、未導入の環境で毎回 `cli_launch_failed` の警告になる。既存の設定の利用者の挙動が黙って変わる（要件 D7） |
| Pi をレビュー対象のリポジトリを作業ディレクトリにして起動する | 作業ディレクトリの `.pi/settings.json` のパッケージの自動導入・`npmCommand` で任意のコードが動く（要件 D8） |
| `--no-builtin-tools` で組み込みを全部切り、`read` などを拡張で作り直す | 組み込みの `read`・`grep`・`find`・`ls` は読み取りだけで、作り直す利点がない。`--tools` の許可リストで十分 |
| `git_readonly` に任意の git の引数を通し、危険なものだけ拒む（拒否リストだけ） | 拒否リストだけでは新しい git の書き込みのサブコマンドを防げない |
| サブコマンドの許可リスト＋オプションの拒否リスト（S3 着手前の旧版） | 拒否リストにないオプションを通すため、Git 2.56.0 の `--remerge-diff`（`--diff-merges=remerge`・`-m` と `log.diffMerges`）が `.git/objects/` に一時のオブジェクトのディレクトリを作る（`log-tree.c`・`tmp-objdir.c`）のを防げなかった。Git が今後足すオプションも同じく通ってしまう（要件 D15） |
| 欠落オブジェクトの自動取得を止めず、部分クローンでは事後の digest に任せる | 自動取得はネットワークに出てオブジェクトの格納とパックを書き換え、作業ツリーの digest では検知できない（要件 D16） |
| Git の版が古い（2.45 未満）ときも、`GIT_NO_LAZY_FETCH` が効かないまま実行する | 部分クローンで自動取得が起こりうる。安全側に倒して `git_readonly` を使えなくし、レビュアーは `read`・`grep`・`find`・`ls` だけで続ける（要件 D16） |
| `git_readonly` で `-c core.fsmonitor=false` などを付け、リポジトリの Git の設定の外部コマンドも止める | 脅威のモデルでリポジトリの Git の設定は利用者のもの（要件「制約・前提」）。`git-lfs` などの正当なフィルタを壊す。モデルが操作できる外部コマンドの入口（`--ext-diff`・`--textconv`・`--output`・署名の検証）は、許可リストに入れないことと強制の `--no-ext-diff`・`--no-textconv` で閉じる |
| 枯渇の判定に Pi の標準出力の全体を使う（Claude・Codex と同じ） | Pi の JSON の出力はプロンプトと文書を含み、誤判定する（要件 D11） |
| circuit をバックエンドごとに分ける | クレジットは provider のアカウントで共通（要件 D13） |
| Pi の `--resume` を使う | 対話の選択画面で、非対話で使えない（要件 D10） |
| 結果を Pi の `--mode text` の標準出力で受け取る | セッション ID・失敗の理由・使用量・実際のモデルが取れない。`--mode json` は全部取れる |

## 構成と責務
| ファイル | 変更 | 責務 |
|---|---|---|
| `src/review_run/config.py` | 変更 | `[providers.<p>].api_backend` を読み、値を検査して `UserConfig.provider_api_backends` に入れる。不正なら `RuntimeError`（CLI が exit 64） |
| `src/review_run/circuit.py` | 変更 | `QUOTA_PATTERNS` に `"credit_balance_exhausted"` を足す |
| `src/review_run/runner.py` | 変更 | `RunConfig` に `provider_api_backends`・`pi_cmd`。`Candidate.backend`、`backend_for`、`_invoke_pi`、`parse_pi_events`、`find_pi_session_file`、`build_pi_env`、resume の経路の比較にバックエンドを足す、`attempts` と経路の欄に `backend` |
| `src/review_run/cli.py` | 変更 | `run` に `--pi-cmd`（既定 `pi`）、`RunConfig` に設定を渡す。`status` に `api_backend`。help の文 |
| `src/review_run/prompts/pi-readonly.md` | 新規 | Pi の `--append-system-prompt` に渡す本文（読み取り専用、リポジトリの絶対パス、`git_readonly` の使い方、出力は JSON だけ）。`{repo_root}` を埋める |
| `src/review_run/pi_extensions/readonly_git_core.ts` | 新規 | 引数の検査（`buildGitArgv`）、git の子プロセスの環境（`gitChildEnv`）、実行（`runGitReadonly`、上限・時間切れ）、結果の文（`formatGitResult`）。Node の組み込みだけ |
| `src/review_run/pi_extensions/readonly_git.ts` | 新規 | Pi の拡張の入口。`git_readonly` を `pi.registerTool` で1つだけ登録し、core を呼ぶ |
| `tests/test_review_run.py`（または新しい `tests/test_pi_backend.py`） | 変更・新規 | mock の `pi` を使う Python のテスト |
| `tests/pi_extensions/readonly_git_core.test.ts` | 新規 | `node --test` で core を確かめる |
| `README.md`・`config.example.toml`・`pyproject.toml`・`src/review_run/__init__.py` | 変更 | 版 0.3.0 と説明 |

## インターフェース

### 設定（`config.toml`）
```toml
[providers.openai]
model = "gpt-6.2-sol"
effort = "high"
api_backend = "pi"      # codex（既定）| pi。API の枠だけに効く

[providers.anthropic]
model = "claude-opus-5-5"
effort = "medium"
# api_backend = "pi"    # claude（既定）| pi
```
- 許す値: `API_BACKEND_CHOICES = {"anthropic": ("claude", "pi"), "openai": ("codex", "pi")}`。既定 `DEFAULT_API_BACKEND = {"anthropic": "claude", "openai": "codex"}`。
- 値が文字列でない、または許す値にない: `RuntimeError("providers.<p>.api_backend must be one of <choices>")` → exit 64（`load_user_config` の既存の扱い）。
- `effort` は Pi では `--thinking` にそのまま渡す（`off|minimal|low|medium|high|xhigh` 以外は Pi のエラーで `cli_failed`。0.2.0 の「渡された値をそのまま」の方針と同じ）。

### CLI
- `review-run run --pi-cmd <path>`（既定 `pi`）。`--claude-cmd`・`--codex-cmd` と同じ扱い。
- `review-run status` の provider ごとの object に `"api_backend": "<値>"`。

### バックエンドの決定（`runner.py`）
```python
def backend_for(cfg: RunConfig, provider: str, tier: str) -> str:
    if tier == "subscription":
        return {"anthropic": "claude", "openai": "codex"}[provider]
    return cfg.provider_api_backends.get(provider, DEFAULT_API_BACKEND[provider])
```
`Candidate` に `backend: str` を足し（`skip_reason` の前、既定なしの位置引数）、`plan_attempts` が設定する。`Candidate.record` は `"backend"` を含める（`provider` の次）。

### 経路の比較（resume）
- `route_of(meta) -> (provider, billing_tier, backend)`。meta に `backend` が無ければ（0.2.0 の meta）、`backend_for` のサブスクリプションと同じ公式 CLI の値（Anthropic `claude`、OpenAI `codex`）とする（0.2.0 では両方の枠とも公式 CLI だったため）。
- `resolve_resume` は `(candidate.provider, candidate.billing_tier, candidate.backend)` と `route_of(prev_meta)`（明示の SESSION_ID のときは見つけた meta）を比べ、違えば `None`（継続しない）。`explicit_owner` の互換性の検査（provider・枠と `--provider`・`--billing` の組み合わせ → exit 64）は今のまま、バックエンドの違いは exit 64 にしない。
- Pi の候補では、`resolve_resume` が返したセッション ID から `find_pi_session_file(session_dir, session_id)` でファイルを探す。見つからなければ、その試行は継続せずに白紙で起動する（`can_resume = False` として `include_prior` の白紙のプロンプトを作る。試行の記録は増やさない）。見つかれば `--session <絶対パス>`。

### Pi の起動（`_invoke_pi`）
```python
def _invoke_pi(cfg, candidate, api_key, prompt, resume_session_id) -> InvokeResult
```
- ディレクトリ（`home = cfg.review_dir / ".review-home" / f"pi-{provider}"`）:
  - `home / "workspace"`: Pi の作業ディレクトリ。無ければ作る。中に何かがあれば（`.pi` を含む）起動せず `InvokeResult(reason_code="unsafe_pi_workspace")`。review-run が作った空のディレクトリで、セッションの記録の `cwd` として継続のたびに同じものを使う。
  - `home / "sessions"`: `--session-dir`。
  - 設定ディレクトリ: `tempfile.TemporaryDirectory(prefix="review-run-pi-agent-")`。`PI_CODING_AGENT_DIR` に渡し、試行の後に消す（`with` の外に出たら存在しない）。
- 起動の引数（順はこのとおり。テストは集合と並びの両方で確かめる）:
  ```
  <pi_cmd> -p --mode json
    --provider <provider> --model <model> --thinking <effort>
    --tools read,grep,find,ls,git_readonly
    --no-extensions -e <PI_EXTENSION_PATH>
    --no-skills --no-prompt-templates --no-themes --no-context-files
    --offline
    --session-dir <home/sessions>
    --append-system-prompt <pi-readonly.md を repo_root で埋めた本文>
    [--session <セッションのファイルの絶対パス>]
  ```
  `PI_EXTENSION_PATH = Path(__file__).resolve().parent / "pi_extensions" / "readonly_git.ts"`。プロンプトは標準入力（`input=prompt`）。`--api-key` は使わない。
- 環境（`build_pi_env(cfg, provider, api_key, agent_dir) -> dict[str, str]`）:
  1. `os.environ` の写しから、`ANTHROPIC_API_KEY`・`OPENAI_API_KEY`・`CODEX_API_KEY`・`cfg.anthropic_key_env`・`cfg.openai_key_env`、および名前が `PI_` で始まる変数をすべて除く。
  2. `PI_CODING_AGENT_DIR=<agent_dir>`、`PI_OFFLINE=1`、`PI_SKIP_VERSION_CHECK=1`、`PI_TELEMETRY=0`、`REVIEW_RUN_PI_REPO_ROOT=<cfg.repo_root の絶対パス>`。
  3. provider のキーの変数だけ: OpenAI → `OPENAI_API_KEY=<api_key>`、Anthropic → `ANTHROPIC_API_KEY=<api_key>`。
- `subprocess.run(cmd, input=prompt, cwd=<workspace>, env=env, capture_output=True, encoding="utf-8", errors="replace", check=False)`。`OSError` → `cli_launch_failed`（既存と同じ）。

### Pi の出力の読み取り（`parse_pi_events`）
```python
@dataclass
class PiRun:
    session_id: str | None
    final: dict[str, Any] | None   # 最後の assistant のメッセージ
    usage: dict[str, Any]

def parse_pi_events(stdout: str) -> PiRun
```
- 1行ずつ `json.loads`。失敗した行・dict でない行は飛ばす。
- `type == "session"` の最初の行の `id`（文字列）をセッション ID にする。
- `type == "message_end"` で `message.role == "assistant"` のものを順に見て、最後のものを `final` にする。`type == "agent_end"` の `messages` に assistant があれば、その最後のもので上書きする。
- 使用量: assistant の `message_end` の `usage` の数値を足す（`input`→`input_tokens`、`output`→`output_tokens`、`cacheRead`→`cache_read_tokens`、`cacheWrite`→`cache_write_tokens`、`cost.total`→`cost_usd`）。無い項目は出さない。
- 判定（`_invoke_pi` の中、この順）:
  1. `final` の `errorMessage`（文字列なら）を `error_text` にする。
  2. 終了コードが 0 以外: `reason = "quota_exhausted" if is_quota_exhausted_error(stderr + "\n" + error_text) else "cli_failed"`、`detail = error_text or stderr`。
  3. `final is None`: `invalid_output`。
  4. `final.stopReason in ("error", "aborted")`: 2 と同じ式で `quota_exhausted` か `cli_failed`。
  5. `final.model`（文字列なら）が `candidate.model` と違う、または `final.provider`（文字列なら）が provider と違う: `model_mismatch`（`detail` に要求と実際のモデル名）。
  6. `final.content` の `type == "text"` の `text` を改行でつなぎ、`_extract_json_object` で dict を取る。取れなければ `invalid_output`。
  7. 成功: `InvokeResult(payload, session_id, usage, home_dir=str(home), cli_exit_code=0)`。
- 標準出力の全体を `classify_failure` に渡さない。`detail` に標準出力の生の文字列を入れない（2〜5 は `error_text`・`stderr`・モデル名だけ、6 は `"no JSON object in final assistant text"`）。

### セッションのファイルの検索（`find_pi_session_file`）
```python
def find_pi_session_file(session_dir: Path, session_id: str) -> Path | None
```
`session_dir` の下の `*.jsonl` を再帰で探し、1行目を JSON として読んで `type == "session"` かつ `id == session_id`（完全一致）の最初のもの（パスの辞書順）を返す。無い・読めないなら `None`。シンボリックリンクはたどらない（`is_symlink()` を飛ばす）。

### 拡張（`readonly_git_core.ts`）
```ts
export const ALLOWED_SUBCOMMANDS = ["status", "diff", "show", "log", "rev-parse", "ls-files", "merge-base", "branch"] as const;
export type Subcommand = typeof ALLOWED_SUBCOMMANDS[number];
// サブコマンドごとの確認済みのオプション。トークン全体の完全一致（FLAGS）か、正規表現の全体一致（PATTERNS）だけを通す。
export const OPTION_FLAGS: Record<Subcommand, readonly string[]>;     // 下の表
export const OPTION_PATTERNS: Record<Subcommand, readonly RegExp[]>;  // 下の表
export const VALUE_OPTIONS: Record<Subcommand, Record<string, RegExp>>; // 次のトークンを値に取るもの: log・show の "-n" → /^\d{1,6}$/ だけ
export const MIN_GIT_VERSION = [2, 45] as const;   // GIT_NO_LAZY_FETCH が入った版
export const MAX_OUTPUT_BYTES = 64 * 1024;
export const MAX_STDERR_BYTES = 8 * 1024;
export const TIMEOUT_MS = 15_000;
export const MAX_ARGS = 64;
export const MAX_ARG_LENGTH = 4096;

export class GitArgError extends Error {}
export class GitVersionError extends Error {}
export function buildGitArgv(args: string[]): string[];          // 検査して git に渡す argv（"git" を含まない）を返す。違反は GitArgError
export function gitChildEnv(base: Record<string, string | undefined>): Record<string, string>;
export function parseGitVersion(stdout: string): [number, number, number] | null;   // "git version 2.56.0" → [2,56,0]。"2.54.0 (Apple Git-157)" も読む
export function ensureGitVersion(gitCmd: string, env: Record<string, string>): Promise<void>;  // gitCmd ごとに結果を覚える。満たさなければ GitVersionError
export interface GitRunResult { exitCode: number | null; stdout: string; stderr: string; truncated: boolean; timedOut: boolean }
export function runGitReadonly(repoRoot: string, args: string[],
  opts?: { gitCmd?: string; timeoutMs?: number; maxOutputBytes?: number; signal?: AbortSignal }): Promise<GitRunResult>;
export function formatGitResult(r: GitRunResult): string;
```

#### 許可するオプション（確認済みのものだけ。表に無いトークンはすべて拒む）
表の「完全一致」はトークン全体の一致、「パターン」は `^…$` の全体一致（表の中の `\|` は正規表現の `|`）。git の長い引数の省略形（例 `--rem`・`--out`・`--stat` 以外の `--sta`）は完全一致しないので、すべて拒まれる。

| サブコマンド | 完全一致（`OPTION_FLAGS`） | パターン（`OPTION_PATTERNS`） |
|---|---|---|
| `status` | `-s` `--short` `-b` `--branch` `--long` `--porcelain` `--porcelain=v1` `--porcelain=v2` `-z` `--ignored` `--no-renames` `--renames` `--ahead-behind` `--no-ahead-behind` | `--untracked-files=(no\|normal\|all)`、`-u(no\|normal\|all)` |
| `diff` | 下の「差分の共通」、`--cached` `--staged` `--merge-base` `-R` `--check` | 下の「差分の共通のパターン」 |
| `show` | 「差分の共通」「履歴の共通」、`-s` `--no-patch` `--cc` | 「差分の共通のパターン」「履歴の共通のパターン」、`--diff-merges=(off\|none\|first-parent\|1\|separate\|combined\|c\|dense-combined\|cc)` |
| `log` | 「差分の共通」「履歴の共通」、`--follow` `--graph` `--reverse` `--all` `--merges` `--no-merges` `--first-parent` `--date-order` `--topo-order` `--left-right` `--cc` | 「差分の共通のパターン」「履歴の共通のパターン」、`-\d{1,6}`、`--max-count=\d{1,6}`、`--skip=\d{1,6}`、`--(since\|until\|after\|before)=[0-9A-Za-z:._ +-]{1,64}`、`--(author\|committer\|grep)=.{1,256}`、`-S.{1,256}`、`-G.{1,256}`、`--diff-merges=(off\|none\|first-parent\|1\|separate\|combined\|c\|dense-combined\|cc)` |
| `rev-parse` | `--verify` `-q` `--quiet` `--short` `--abbrev-ref` `--symbolic-full-name` `--show-toplevel` `--show-prefix` `--is-inside-work-tree` | `--short=\d{1,2}` |
| `ls-files` | `-c` `--cached` `-m` `--modified` `-d` `--deleted` `-o` `--others` `--exclude-standard` `-s` `--stage` `-z` `--full-name` `--error-unmatch` | なし |
| `merge-base` | `--is-ancestor` `--all` `--octopus` | なし |
| `branch` | `--show-current`（`args` 全体が `["branch", "--show-current"]` のときだけ） | なし |

- 差分の共通（完全一致）: `-p` `--patch` `--stat` `--numstat` `--shortstat` `--summary` `--name-only` `--name-status` `--raw` `--no-color` `--word-diff` `-w` `--ignore-all-space` `-b` `--ignore-space-change` `--ignore-blank-lines` `-M` `--find-renames` `--no-renames` `--full-index` `--no-ext-diff` `--no-textconv`
- 差分の共通のパターン: `-U\d{1,4}`、`--unified=\d{1,4}`、`--diff-filter=[ACDMRTUXBacdmrtuxb*]{1,16}`、`--word-diff=(plain|porcelain|none)`、`-M\d{1,3}%?`
- 履歴の共通（完全一致）: `--oneline` `--abbrev-commit` `--no-abbrev-commit` `--decorate` `--no-decorate`
- 履歴の共通のパターン: `--(format|pretty)=…`（値は `%G` を含まない 512 文字以下。`%G?`・`%GG` などは署名の検証で gpg を起動するため）、`--date=(relative|local|iso|iso-strict|rfc|short|raw|unix|default)`、`--decorate=(short|full|no)`
- 許可リストに入れないことで拒む主なもの（テストで固定する。表に無いので拒まれる、の例）: `--remerge-diff`・`--diff-merges=remerge`・`--diff-merges=r`・`--diff-merges=on`・`-m`（`log.diffMerges` の設定で再マージ差分になりうる）、`--output`、`--ext-diff`、`--textconv`、`--no-index`、`--show-signature`、`--git-dir`・`--work-tree`・`--namespace`・`--exec-path`・`--config-env`・`--super-prefix`・`--attr-source`・`--paginate`・`--open-files-in-pager`、`-c`・`-C`、`--color`・`--color=…`、短い引数の束ね（`-sb`・`-pw`）、表に無い値（`--porcelain=v3`・`--date=format:…`）。
- 表を広げるときは、そのオプションが `.git/` の下・作業ツリー・ネットワークに書かない・外部のコマンドを起動しないことを Git のソースで確かめ、拒否と許可の両方のテストを足す（要件 D15）。

#### `buildGitArgv` の規則（どれか1つでも違反すれば `GitArgError`、git は起動しない）
1. `args` は文字列の配列で、長さ 1〜`MAX_ARGS`。各要素は `MAX_ARG_LENGTH` 文字以下で `\0` を含まない。
2. `args[0]` は `ALLOWED_SUBCOMMANDS` のどれか。`branch` は `args` 全体が `["branch", "--show-current"]` のときだけ。
3. `args[1..]` を左から順に見る。`--` を見るまでの各トークン `t`:
   - `t === "--"`: 以降はパスの位置に入る（次の 4）。
   - `t` が `VALUE_OPTIONS[sub]` の名前と完全一致: 次のトークンが無い、またはその正規表現に全体一致しなければ拒む。一致すれば2つとも許し、2つ先へ進む。
   - `t` が `-` で始まる（`-` だけのトークンを含む）: `OPTION_FLAGS[sub]` に完全一致するか、`OPTION_PATTERNS[sub]` のどれかに全体一致すれば許す。それ以外は拒む。
   - それ以外（リビジョン・パス）: 5 の位置引数の規則。
4. `--` の後の各トークン: `-` で始まれば拒む（安全側）。それ以外は 5 の位置引数の規則。
5. 位置引数の規則: `/` で始まる、または `/` で区切った部分のどれかがちょうど `..` なら拒む（`git diff` は作業ツリーの外のパスを渡されると暗黙に `--no-index` で動き、リポジトリの外のファイルを読む）。それ以外は許す（`main...HEAD`・`HEAD:README.md`・`HEAD~1..` は通る）。
6. 返す argv: `["--no-pager", "--no-optional-locks", args[0], ...(diff|show|log なら ["--no-ext-diff", "--no-textconv"] : []), ...args.slice(1)]`。

#### 環境と実行
- `gitChildEnv`: `base` の写しから、`GIT_` で始まる変数と、名前が `_API_KEY` で終わる変数を除き、`GIT_PAGER=cat`、`PAGER=cat`、`GIT_TERMINAL_PROMPT=0`、`GIT_OPTIONAL_LOCKS=0`、`GIT_NO_LAZY_FETCH=1` を入れる。`GIT_NO_LAZY_FETCH=1` は、部分クローン（promisor remote）で欠落オブジェクトを読むときの自動取得を止める（Git 2.45.0 から。欠落していれば git は取得せずにエラーで終わり、その結果をそのままレビュアーに返す）。
- `parseGitVersion`: 標準出力の `git version (\d+)\.(\d+)(?:\.(\d+))?` を読む（3つめが無ければ 0）。読めなければ `null`。
- `ensureGitVersion`: `spawn(gitCmd, ["--version"], { env, shell: false })` を `TIMEOUT_MS` で1回だけ実行し、`gitCmd` ごとに結果（成功・`GitVersionError`）を覚える。終了コードが 0 でない・読めない・`MIN_GIT_VERSION` 未満なら `GitVersionError("git_readonly requires git >= 2.45 (GIT_NO_LAZY_FETCH); found <版|unknown>")`。古い git では `GIT_NO_LAZY_FETCH` が黙って無視され自動取得を止められないため、安全側に倒して使えなくする。
- `runGitReadonly` の順: (1) `buildGitArgv(args)`（違反は `GitArgError`、何も起動しない）、(2) `repoRoot` が絶対パスの既存のディレクトリでなければ `GitArgError`、(3) `env = gitChildEnv(process.env)`、`ensureGitVersion(gitCmd ?? "git", env)`、(4) `spawn(gitCmd ?? "git", argv, { cwd: repoRoot, env, shell: false, stdio: ["ignore", "pipe", "pipe"] })`。標準出力は `maxOutputBytes` まで貯め、超えたら `truncated = true` にして子を `SIGKILL`。標準エラーは `MAX_STDERR_BYTES` まで。`timeoutMs` で `SIGKILL` し `timedOut = true`。`signal` の abort でも `SIGKILL`。バイト列は UTF-8 として（壊れた並びは置換文字で）文字にする。
- `formatGitResult`: `exit_code: <n|null>` の1行、標準出力、切り詰めたら `[git_readonly: output truncated at 65536 bytes]`、時間切れなら `[git_readonly: timed out after 15000 ms]`、標準エラーがあれば `stderr:` の節。
- 拒否・版の不足・場所の誤りは、入口（`readonly_git.ts`）の `execute` から例外として投げ、Pi が道具のエラーとしてレビュアーに返す。レビュアーは `read`・`grep`・`find`・`ls` で続けられる。

### 拡張（`readonly_git.ts`）
```ts
import type { ExtensionAPI } from "@mariozechner/pi-coding-agent";
import { Type } from "typebox";
import { buildGitArgv, runGitReadonly, formatGitResult, GitArgError } from "./readonly_git_core.ts";

export default function (pi: ExtensionAPI) {
  pi.registerTool({
    name: "git_readonly",
    label: "git (read-only)",
    description: "Run a read-only git command in the repository under review. args is the argv after `git`, e.g. [\"diff\", \"--stat\", \"main...HEAD\"]. Allowed: status, diff, show, log, rev-parse, ls-files, merge-base, branch --show-current.",
    parameters: Type.Object({ args: Type.Array(Type.String(), { minItems: 1, maxItems: 64 }) }),
    async execute(_id, params, signal) {
      const repo = process.env.REVIEW_RUN_PI_REPO_ROOT;   // 無ければ Error
      buildGitArgv(params.args);                          // 違反は throw（Pi が道具のエラーとして返す）
      const r = await runGitReadonly(repo, params.args, { signal });
      return { content: [{ type: "text", text: formatGitResult(r) }], details: {} };
    },
  });
}
```
- `pi.registerTool` は1回だけ。コマンド・ショートカット・フラグ・イベントの購読は登録しない。
- core の import は `.ts` の拡張子付き（Pi の jiti と Node の型の除去の両方で解決できる形）。

### Pi のシステムプロンプトの追記（`prompts/pi-readonly.md`）
内容の要点（英語で書く。`{repo_root}` を埋める）: 読み取り専用のレビュアーであること、レビュー対象のリポジトリは `{repo_root}` で、`read`・`grep`・`find`・`ls` にはその下の絶対パスを渡すこと、Git の情報は `git_readonly`（`args` は `git` の後の argv）で得ること、ファイルを変えようとしないこと、最後の応答はレビューの結果の JSON の object だけにすること。

### 記録の形
- `attempts` の各要素: `{provider, backend, billing_tier, model, effort, mode, outcome, reason_code, cli_exit_code}`。
- 要約と meta の経路の欄（`route_summary`）: `backend` を `provider` の次に足す。
- 新しい `reason_code`: `model_mismatch`、`unsafe_pi_workspace`（どちらも circuit を開かない）。
- meta の `home_dir`: Pi のときは `<review-dir>/.review-home/pi-<provider>`。`session_id` は Pi のセッション ID。
- meta の `usage`: Pi のときは上の「使用量」の形。

## 状態と処理
1. `cmd_run` が `load_user_config` で `api_backend` を検査する（不正なら exit 64、レビュアーを起動しない）。
2. `plan_attempts` が候補ごとに `backend_for` で `backend` を決める。`skip_reason`（`missing_model`・`missing_api_key`・`circuit_open`）の決め方は今のまま（Pi でも API キーと circuit は同じ）。
3. ループは `candidate.backend` で `_invoke_anthropic`（`claude`）・`_invoke_openai`（`codex`）・`_invoke_pi`（`pi`）を選ぶ。
4. 結果が `quota_exhausted` かつ API の枠: `trip_circuit(provider, ...)` して次の候補へ（既存）。Pi でも同じ。
5. resume で継続した試行が失敗し、`quota_exhausted` でなければ、白紙で1回やり直す（既存の while の規則）。Pi のセッションのファイルが無いときは、はじめから白紙で起動する。
6. 結果の書き込み・digest の比較・検証・`latest.meta.json` の更新は今のまま。

```mermaid
flowchart TD
  A[review-run run] --> B[load_user_config: api_backend 検査]
  B -->|不正| X64[exit 64]
  B --> C[plan_attempts: API枠→サブスク枠, backend 付き]
  C --> D{candidate.backend}
  D -->|pi| P[_invoke_pi: 隔離した agent dir, 専用 workspace, --tools 許可リスト, -e readonly_git.ts]
  D -->|claude| CL[_invoke_anthropic]
  D -->|codex| CO[_invoke_openai]
  P --> E{結果}
  CL --> E
  CO --> E
  E -->|quota_exhausted かつ API枠| T[trip_circuit] --> N[次の候補]
  E -->|その他の失敗| N
  E -->|成功| W[round-n 書き込み → digest 比較 → validate-review.py]
```

## 検証の方法
| AC | seam | 観測 |
|---|---|---|
| AC1 | 既存のテスト一式、mock の claude・codex | 期待の `attempts` に `backend` を足しただけで通る。設定に `api_backend` が無いとき起動されたのが claude・codex |
| AC2 | `cli.main(["run", …])`、PATH の先頭の mock の `pi`・`codex`・`claude`（呼び出しを記録するファイル）、`config.toml` | API の枠で mock の pi が、サブスクリプションの枠で mock の codex（claude）が呼ばれた記録 |
| AC3 | `cli.main`、不正な `api_backend` の `config.toml` | exit 64、標準出力の `error`、mock の呼び出しの記録が空 |
| AC4 | mock の `pi` が `sys.argv` と標準入力の先頭を記録 | 引数の並び、`bash`・`write`・`edit`・キーの値が無いこと、標準入力にプロンプト |
| AC5 | mock の `pi` が環境の名前の一覧・`PI_CODING_AGENT_DIR` の値・`os.getcwd()` を記録 | 試行の後に `PI_CODING_AGENT_DIR` のパスが無い、キーの変数の有無、作業ディレクトリが `.review-home/pi-<provider>/workspace`、`REVIEW_RUN_PI_REPO_ROOT` |
| AC6 | レビュー対象の一時リポジトリに `.pi/settings.json` をコミットしておく | mock の pi が記録した作業ディレクトリ・設定ディレクトリに `.pi` が無い、引数が AC4 のとおり |
| AC7 | `node --test` で `buildGitArgv` と、偽の git（`--version` には `git version 2.56.0` を返し、それ以外は受け取った argv と環境をファイルに書く実行ファイル）を `gitCmd` に渡した `runGitReadonly` | 許可リストの各形が通ること、返る argv の先頭・強制の引数、偽の git が受け取った argv、`shell` を使わないこと（引数にシェルの記号を入れても文字どおり渡る） |
| AC8 | `node --test` の表駆動のテスト | 各危険な入力（`--remerge-diff` 系、表に無いオプション、省略形、位置引数の規則の違反を含む）で `GitArgError`、偽の git が呼ばれていない（記録のファイルが無い） |
| AC9 | `node --test`、大量に出力する偽の git・眠り続ける偽の git（`timeoutMs` を短く渡す）、`gitChildEnv`、偽の git が受け取った環境、`--version` に古い版・読めない文を返す偽の git、`parseGitVersion` | 切り詰めの印と長さ、`timedOut`、環境の名前と `GIT_NO_LAZY_FETCH=1`、古い版で `GitVersionError` かつ本体の git が起動されていない |
| AC10 | mock の `pi` が JSON の行（ヘッダ、`message_end`、`agent_end`）を出す | `round-1.json` が結果、meta の `session_id`・`usage`・`backend`、`validate-review.py`（契約の実物、無ければ既存のテストと同じく偽の validator） |
| AC11 | mock の `pi` が `stopReason: "error"`、`errorMessage: "429 ... credit_balance_exhausted ..."` を出し 0 で終わる、mock の codex は成功 | `attempts` の1件目が `quota_exhausted`、circuit のファイル、`fallback_reason`、2回目の実行で `circuit_open` の `skipped` |
| AC12 | `classify_failure`・`is_quota_exhausted_error` の単体、mock の claude・codex の失敗 | 判定と circuit のファイル |
| AC13 | mock の `pi` が、ユーザーのメッセージ・道具の結果に `credit_balance_exhausted` を含み、最後の応答は成功 | 成功として受け取り、circuit のファイルが無い |
| AC14 | `--pi-cmd` に存在しないパス、0 以外で終わる mock、JSON の無い応答、`model` が違う応答 | 各 `reason_code`、circuit のファイルが無い、サブスクリプションの枠の結果 |
| AC15 | 1回目に mock の pi がセッションのファイルを `--session-dir` に書く、2回目 `--resume` | 2回目の引数の `--session <絶対パス>`。`api_backend` を替えた2回目では `--session` が無く、プロンプトに引き継ぎの節。0.2.0 の meta（`backend` 無し）を置いた review-dir での経路の判定 |
| AC16 | 要約・meta・`latest.meta.json`・`failed-runs` の JSON、標準出力 | `backend` の欄、キーの値と mock の pi の標準出力にだけ出した目印の文字列が無い |
| AC17 | mock の `pi` が実行中にレビュー対象のファイルを書き換える | exit 20 と `error` |
| AC18 | `cli.main(["status", …])` | `api_backend` の値 |
| AC19 | `review-run --version`、`rg`、`uv build --wheel` の中身の一覧 | 0.3.0、README・例・help の語、wheel の `.ts` の2ファイル |

## 要件との対応
| 要件 | AC | 設計の節 |
|---|---|---|
| R1 | AC1, AC3 | インターフェース「設定」、`backend_for` |
| R2 | AC2 | 状態と処理 2〜4 |
| R3 | AC4 | 「Pi の起動」 |
| R4 | AC7, AC8, AC9 | 「拡張（core）」「拡張（入口）」 |
| R5 | AC17 | 状態と処理 6 |
| R6 | AC4, AC5, AC16 | 「Pi の起動」の環境 |
| R7 | AC6 | 「Pi の起動」のディレクトリ |
| R8 | AC15 | 「経路の比較（resume）」「セッションのファイルの検索」 |
| R9 | AC11, AC12 | `circuit.py`、状態と処理 4 |
| R10 | AC13, AC14 | 「Pi の出力の読み取り」 |
| R11 | AC16 | 「記録の形」 |
| R12 | AC1, AC10 | 状態と処理 6 |
| R13 | AC18 | インターフェース「CLI」 |
| R14 | AC19 | 構成と責務（README など） |
