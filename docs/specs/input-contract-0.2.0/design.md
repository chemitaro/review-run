---
種別: 設計書
ID: "input-contract-0.2.0"
タイトル: "review-run 0.2.0 — 仕様書入力の契約の作り替え"
状態: "draft"
最終更新: "2026-12-08"
依存: ["requirement.md"]
---

# review-run 0.2.0 — 仕様書入力の契約の作り替え — 設計

## 方針
仕様書の **選択（selection）・固定（binding）・配信（delivery）・記録（record）** を分ける。選択は呼び出し側（skill と `review-run pin`）、固定・配信・記録は `run` が受け持つ。`run` の入り口は kind ごとに1つ（spec・code は packet の `documents`、quality-gate は campaign の `authority_paths`）で、足し合わせない。

`spec_loader.py` は作り替える。今の `SpecDoc`・sha256・埋め込みとスナップショットの二通りの配信・`spec_bindings` の記録の考え方は残し、入口の解決（SpecDock・ディレクトリ・正規表現の YAML・足し合わせ）を捨て、固定を「一度だけ読んだバイト列」に結び付ける。

### 採らなかった案
| 案 | 採らない理由 |
|---|---|
| PyYAML を入れて YAML を正しく読む | 依存ゼロを崩す。packet を書くのはエージェントで、YAML の読みやすさの利点が小さい（本人の決定） |
| `--spec-dir`・`--authority` を複数回指定できる形で `run` に残す | 入り口が複数になり、足し合わせの問題が戻る。同じ使い勝手は `pin` で提供する（本人の決定） |
| すべての文書に sha256 を必須にする（ChatGPT 分析 §6.2） | campaign の既存の2通りの固定（validate-review.py がすでに検査）とずれる。Git 管理の文書は commit と作業ツリーの一致で同じ強さに固定できる（本人の決定） |
| campaign に `role` を足す | schema の版の更新が要る（`additionalProperties: false`）。quality-gate では役割の区別が要らない（本人の決定） |
| 独立した manifest ファイル（`spec-manifest.json`） | 参照先と固定の対象が増える。packet と campaign のライフサイクルを使えば足りる（ChatGPT 分析 §4.4） |
| 廃止の引数を argparse から消す（exit 2） | help の「64：Usage or input error」と合わず、移行先の案内も出せない |
| `pin --dir` で一覧を表示して対話で確認する | 呼び出し側はエージェントで、対話の確認で止まる。`--dry-run` で代える |

## 構成と責務

| ファイル | 責務 | 変更 |
|---|---|---|
| `src/review_run/spec_loader.py` | 入力（packet・campaign）の厳密な読み取り、文書の固定、配信の準備（スナップショット）、プロンプトの仕様書の節、`spec_set_sha256` | 作り替え。下の「廃止するもの」を消す |
| `src/review_run/pin.py`（新設） | `pin` の本体：パスの分類（commit の固定か内容の固定か）、`--dir` の展開、packet への書き足し・置き換え、`authority_paths` の形の出力 | 新設。固定の判定は `spec_loader.py` の関数を使う |
| `src/review_run/cli.py` | `pin` サブコマンド、`run` の廃止の引数の拒否、help・EPILOG の更新、`RunConfig` の組み立て | 変更 |
| `src/review_run/runner.py` | `execute_review` の検査の順序、一度だけ読んだ入力の使い回し、メタデータ、resume の省略、`--expected-sha`、`--no-validate`、failed-runs への記録 | 変更 |
| `src/review_run/__init__.py`・`pyproject.toml` | 版 `0.2.0`、説明文から SpecDock の連携を消す | 変更 |
| `README.md` | 新しい契約の説明（packet v2、`pin`、終了コード、廃止の引数、移行） | 変更 |
| `tests/test_review_run.py`（と必要なら新しいテストのファイル） | 新しい契約の検査。誤った契約を固定している既存の検査（`test_end_to_end_flows` の packet 無しの spec レビュー、`test_spec_dock_auto_resolution_and_hybrid_delivery`）は新しい期待に書き換える | 変更 |

### 廃止するもの
- `spec_loader.py`: `SPEC_CANDIDATE_FILES`、`_run_spec_dock_json`、`_extract_scope_path`、`resolve_spec_dock_scope_dir`、`resolve_active_spec_dock_dir`、`_collect_dir_spec_files`、`_extract_packet_or_campaign_paths`（正規表現の YAML を含む）、`resolve_spec_documents`、U1 で入る SpecDock の既定停止・非推奨の警告のコード。
- `RunConfig`: `spec_scope`・`spec_dir`・`authority_paths`・`auto_spec`・`spec_dock_cmd`。
- `cli.py` の `run`: `--spec-scope`・`--spec-dir`・`--authority`・`--no-auto-spec`・`--spec-dock-cmd` の働き（拒否するためだけに受け取る）。
- メタデータの `spec_scope`。
- `runner.py`: `build_prompt` と `load_active_perspectives` の中の packet・campaign の読み直し。

## インターフェース

### packet（版2、spec・code・quality-gate 共通の外形）
```json
{
  "packet_version": 2,
  "contract_dir": "/abs/contract_dir",
  "repository": "/abs/repo",
  "branch": "feature/x",
  "expected_sha": "<HEAD>",
  "worktree": "clean",
  "output_path": "/abs/.workbench/spec-review/<slug>/round-<n>.json",
  "objective": "…",
  "assurance": "standard",
  "documents": [
    {"path": "docs/specs/x/requirement.md", "role": "requirement"},
    {"path": "/abs/spec-dock/.canonical/…/plan.md", "role": "plan", "sha256": "<64桁>"}
  ]
}
```
- review-run が解釈するのは `packet_version` と `documents`（と禁止の `authority_paths`）だけ。他のキーは検査せず、読んだバイト列のままプロンプトの「レビューパケット」の節に入れる（予備の subagent に同じ packet を渡せるようにするため）。
- 厳密な読み取り: バイト列を UTF-8（strict）で読み、`json.loads(..., object_pairs_hook=重複キーを拒む, parse_constant=NaN・Infinity を拒む)`。最上位はオブジェクト。`packet_version` は整数の `2`（`true`・`2.0`・`"2"` は不可）。
- `documents` の各要素: オブジェクトで、キーは `path`・`role`・`sha256` だけ。`path` は空でない文字列（改行を含まない）、`role` は6つのどれか、`sha256` は `^[0-9a-f]{64}$`。
- kind による規則: spec・code は `--packet` 必須・`documents` 必須（1件以上）。quality-gate は `--packet` 任意で、`documents` があれば exit 64。どの kind でも `authority_paths` があれば exit 64（メッセージで `documents` の `role: decision`・`authority` を案内）。

### campaign（quality-gate、変えない）
- 厳密な読み取りは packet と同じ。`authority_paths` は1件以上の配列で、要素は (a) 文字列：campaign の schema の `relative_path`（`/` で始まらず `..` を含まない）、(b) オブジェクト：キーが `path`（`/` で始まる）と `sha256`（64桁の小文字16進）だけ。どちらも違反は exit 64。
- `repository` は `Path(repository).resolve()` が `--repo` の実体と同じでなければ exit 64。
- 役割は、文字列・オブジェクトのどちらも `authority` として扱う。(a) は commit の固定、(b) は内容の固定。
- `active_perspectives` は一度だけ読んだ campaign のオブジェクトから取る。

### `run` の引数
- 変わらないもの: `--kind`・`--repo`・`--slug`・`--review-dir`・`--packet`・`--campaign`・`--output`・`--expected-sha`・`--response-note`（と U1 の `--no-response-note`）・`--provider`・`--billing`・`--model`・`--effort`・`--resume`・`--with-prior`・`--inline-limit-kb`・`--contract-dir`・`--config`・`--env-file`・`--no-validate`・`--claude-cmd`・`--codex-cmd`・`--anthropic-key-env`・`--openai-key-env`。
- 廃止: `--spec-scope`・`--spec-dir`・`--authority`（`action="append"`）・`--no-auto-spec`・`--spec-dock-cmd` は `help=argparse.SUPPRESS` で受け取り、どれかが与えられたら `cmd_run` の最初（設定の読み込みより前）で次を出して exit 64:
  `{"ok": false, "error": "--spec-scope was removed in 0.2.0; list documents in the JSON packet (packet_version 2) or build them with `review-run pin`"}`（引数名はそれぞれ）。
- `--packet` の help は「Input review packet (JSON, packet_version 2)」。

### `pin` の引数
```
review-run pin --repo <repo>
               [--doc ROLE=PATH ...] [--dir DIR ...]
               [--format packet|authority-paths]   # 既定 packet
               [--packet FILE] [--replace] [--dry-run]
```
- `--doc` と `--dir` は合わせて1つ以上必須（無ければ exit 64）。
- `--format packet`: `--packet` 必須。`--doc` は `ROLE=PATH`（最初の `=` の前が6つの役割のどれかでなければ exit 64）。`--packet` のファイルがあれば厳密に読み（`packet_version` があって2以外なら exit 64、`documents` の形が不正なら exit 64）、`packet_version: 2` を付け、他のキーとその順序を保ち、`documents` に書き足す（`--replace` なら置き換える）。無ければ `{"packet_version": 2, "documents": [...]}` を作る。書き込みは同じディレクトリの一時ファイルから `os.replace`。`--dry-run` は書かずに結果の packet を標準出力に出す。
- `--format authority-paths`: `--packet`・`--replace` を与えると exit 64。`--doc` は `ROLE=PATH`（役割は検査して捨てる）か `PATH`（最初の `=` の前が役割でないとき、値全体をパス）。結果の JSON 配列を標準出力に出し、ファイルは書かない。
- 一覧の順序: `--doc` を与えた順、続いて `--dir` を与えた順に、各ディレクトリの中は役割の順（requirement・design・plan・spec）、同じ役割では名前の順（`.cue` が `.md` より先）。
- `--dir DIR`: `--repo` 基準または絶対のディレクトリ（symlink はたどる）。直下の通常のファイル（symlink の先が通常のファイルでもよい）で、名前が `{requirement,design,plan,spec}.{md,cue}` のものを、その名前の役割で加える。それ以外の直下のファイルは `review-run pin: skipped <path>` を標準エラーに1行ずつ出す。ディレクトリでない・1件も加わらないと exit 64。
- 分類（`classify(path)`）:
  1. `PATH` を `--repo` 基準（絶対ならそのまま）で解決し、存在して通常のファイルでなければ exit 64。
  2. `--repo` が Git の worktree で、HEAD があり、`PATH` が `--repo` の中の相対の書き方に直せて、途中に symlink が無く（`(repo_real / rel).resolve() == 実体`）、`git ls-tree -z HEAD -- <rel>` の mode が `100644` か `100755`、HEAD の blob のバイト列と作業ツリーのバイト列が一致 → commit の固定（`{"path": rel, "role": …}`、authority-paths では文字列 `rel`）。
  3. それ以外 → 内容の固定（`{"path": 実体の絶対パス, "role": …, "sha256": …}`、authority-paths では `{"path": 実体の絶対パス, "sha256": …}`）。
- 重複: 新しく加える文書どうし、または書き足し先の既存の `documents` と同じ実体なら exit 64（既存の文書の実体は run と同じ規則で解決し、無いものは比べない）。
- 標準出力（`--dry-run` でないとき）: `{"ok": true, "packet": <path>, "documents": [...追加した要素...]}`。失敗: `{"ok": false, "error": "…"}` と exit 64。`pin` は exit 20 を使わない。

### 内部の型（`spec_loader.py`）
```python
class InputError(Exception): ...    # → exit 64
class BindingError(Exception): ...  # → exit 20

@dataclass(frozen=True)
class DocumentRef:          # 入力に書かれた1件
    role: str
    path: str               # 書かれたまま（表示・記録に使う）
    sha256: str | None      # None なら commit の固定

@dataclass(frozen=True)
class LoadedInput:          # 一度だけ読んだ packet・campaign
    type: str               # "packet" | "campaign"
    path: Path
    raw: bytes
    text: str
    obj: dict
    sha256: str

@dataclass
class BoundDoc:
    ref: DocumentRef
    real_path: Path
    pin: str                # "commit" | "sha256"
    data: bytes             # 照合したバイト列（これだけを配信する）
    sha256: str
    git_blob: str | None
    text: str | None        # UTF-8 strict で読めたときだけ
    delivery: str = "inline"            # "inline" | "snapshot"
    snapshot_path: Path | None = None

def read_strict_json(path: Path, what: str) -> LoadedInput
def packet_documents(packet: LoadedInput | None, kind: str) -> list[DocumentRef]
def campaign_documents(campaign: LoadedInput, repo_root: Path) -> list[DocumentRef]
def bind_documents(refs, repo_root: Path, expected_sha: str) -> list[BoundDoc]
def prepare_delivery(docs, review_dir: Path, round_num: int, run_id: str, inline_limit_bytes: int) -> None
def spec_set_sha256(docs) -> str
def binding_record(source: LoadedInput, docs) -> dict      # メタデータの4項目
def render_spec_section(docs, prev_meta: dict, is_resuming: bool) -> str
```

### 固定の規則（`bind_documents`）
各 `DocumentRef` について、書かれた順に:
1. **パスの解決**: `sha256` なし → `path` が絶対、空の要素・`.`・`..` を含む → exit 64。`candidate = repo_root / path`。`sha256` あり → 絶対ならそのまま、相対なら `repo_root / path`。
2. **実体**: `candidate` が存在しない・通常のファイルでない（symlink の先を含めて）→ exit 64。`real = candidate.resolve(strict=True)`。
3. **重複**: `real` が既に出ていれば exit 64。
4. **一度だけ読む**: `data = real.read_bytes()`（このあと元のファイルは読まない）。`sha256 = hashlib.sha256(data).hexdigest()`。
5. **照合**:
   - `sha256` あり: 書かれた値と違えば exit 20。
   - `sha256` なし: `repo_real / path` が `real` と違う（途中に symlink がある、または symlink のファイル）→ exit 20。`git ls-tree -z <expected_sha> -- <path>` の結果が無い・`blob` でない・mode が `100644`・`100755` でない → exit 20（「not a regular file at <sha>; pin it by sha256」）。`git cat-file blob <oid>` のバイト列が `data` と違えば exit 20（「working tree differs from <sha>」）。`git_blob = oid`。
6. **文字列化**: `text = data.decode("utf-8")`（strict）。失敗したら `None`。

`campaign_documents` が作る `DocumentRef` は、文字列なら `sha256=None`、オブジェクトなら `sha256=<値>`、`role="authority"`。

### 配信（`prepare_delivery`）
- `sum(len(d.data)) > inline_limit_bytes` なら全文書を、そうでなければ `text is None` の文書だけを、スナップショットにする。
- スナップショットがあるとき: `snap_dir = review_dir / "spec-snapshot" / f"round-{round_num}-{run_id}"`（`run_id = uuid4().hex[:12]`）を `mkdir(parents=True, exist_ok=False)` し、各文書を `f"{idx:02d}-{role}-{real.name}"` に `open("xb")` で `data` を書く。`OSError` なら `snap_dir` を消して `BindingError`（exit 20）。
- 埋め込みの描画: 内容は `text` そのもの（置換・strip をしない）。囲みは、`text` の中の最も長い連続した「`」より1つ長い（最低3つ）「`」の列。見出し: `### [<role>] \`<path>\` (sha256: \`<64桁>\`, <pin>)`。
- スナップショットの描画: `- \`<path>\` (<role>, <bytes> bytes, sha256=\`<64桁>\`): ローカルのスナップショット \`<snapshot_path の絶対パス>\` を Read で読む（元のファイルではなく、このファイルが根拠）`。

### プロンプトの組み立て
- `build_prompt(cfg, expected_sha, prev_meta, is_resuming, include_prior_handoff, inputs, spec_docs)`: `inputs` は一度だけ読んだ `LoadedInput`（packet・campaign、無いものは `None`）。packet の節は `inputs.packet.text`、campaign の節は `inputs.campaign.text`、観点は `inputs.campaign.obj["active_perspectives"]` を使う。ファイルを読み直さない。
- 仕様書の節の見出しは「## 参照仕様書（正本・固定済み）」。0件の場合は起こらない（入力の検査で exit 64）。

### メタデータ（`binding_record`）
```json
{
  "spec_binding_version": 2,
  "spec_binding_source": {"type": "packet", "path": "/abs/packet.json", "sha256": "<packet のバイト列の sha256>"},
  "spec_set_sha256": "<下の規則>",
  "spec_bindings": [
    {
      "role": "plan",
      "path": "<書かれたままの path>",
      "real_path": "<実体の絶対パス>",
      "pin": "sha256",
      "sha256": "<実測。sha256 の固定では書かれた値と同じ>",
      "git_blob": null,
      "bytes": 4096,
      "encoding": "utf-8",
      "delivery": "snapshot",
      "snapshot_path": "<絶対パス、または null>"
    }
  ]
}
```
- `type` は spec・code で `packet`、quality-gate で `campaign`。
- `encoding` は `text` があれば `"utf-8"`、無ければ `"binary"`。
- `spec_set_sha256 = sha256(("\n".join(sorted(set(d.sha256 for d in docs))) + "\n").encode("ascii"))`。役割と path を含めないので、文書の順序・書き方・kind が違っても、同じ内容の集合なら同じ値になる。
- `round-<n>.meta.json` と `latest.meta.json` の `meta_record` にこの4項目を入れ、`spec_scope` を消す。`failed-runs/<…>.json` には `{"attempts": …, **binding_record}` を書く。

### resume の省略（`render_spec_section`）
- 省略してよいのは、`is_resuming` が真で、`prev_meta.get("spec_binding_version") == 2` かつ `prev_meta.get("validation_exit_code") in (0, 10)` で、`spec_bindings` が配列のときだけ。それ以外は全文。
- `prev = {(b.role, b.path): b.sha256}`。今回の各文書は `prev.get((role, path)) == sha256` なら「前回から変更なし（sha256=<64桁>、本文を省略）」の1行、そうでなければ全文（またはスナップショットの行）。
- `prev` にあって今回の `(role, path)` に無いものは、「### 現在の根拠ではない文書」の節に列挙し、「前回のレビューで渡したが、今回の一覧には無い。根拠にしない」と書く。
- `is_resuming` が偽（白紙の起動、provider の切り替え、resume の失敗の後の再試行）は全文。今の `execute_review` の試行のループは、試行ごとに `build_prompt` を呼び `can_resume` を渡すので、この条件はそのまま効く。

## 状態と処理

### `execute_review` の順序
1. **HEAD と `--expected-sha`**: `head = git_head(repo)`。空なら exit 64（今のまま）。`cfg.expected_sha` があれば `git rev-parse --verify <値>^{commit}` で解決し、解決できない・`head` と違う → exit 20（`"--expected-sha <値> does not match HEAD <head>"`）。以後 `expected_sha = head`。
2. **schema の準備**（U1 のまま）、**`--output` の衝突の検査**、**前回の meta・resume の相手・回の番号**（今のまま）。
3. **入力を一度だけ読む**: kind に応じて必須を確かめ（spec・code で `--packet` 無し、quality-gate で `--campaign` 無し → exit 64）、`read_strict_json` で packet・campaign を読み、`packet_documents`・`campaign_documents` で `DocumentRef` の一覧を作る（1件以上）。
4. **固定**: `bind_documents`。
5. **配信の準備**: `prepare_delivery(docs, review_dir, round_num, run_id, inline_limit_bytes)`。
6. **ここまでの `InputError` → exit 64、`BindingError` → exit 20**。どちらも `{"ok": false, "error": …}` を返し、レビュアーを起動せず、何も書かない（5 の失敗では作りかけのスナップショットを消す）。
7. `digest_before` を取り（今のまま）、候補の計画と試行のループ（今のまま。プロンプトは毎回 `inputs`・`docs` から組み立てる）。
8. すべての候補が失敗 → `save_failed_run(review_dir, attempts, binding_record)` と exit 20（今のまま、記録を広げる）。
9. 結果と meta を書く（`binding_record` を含む）。digest の変化 → exit 20（今のまま）。
10. 検証: `cfg.validate` なら今のまま `validate-review.py` を走らせ、exit 0・10 のときだけ `latest.meta.json` を書く。`cfg.validate` が偽なら `latest.meta.json` を書かず、exit 0、要約に `validated: false`（真のときは `validated: true`）。

### `pin` の処理
1. 引数の検査（`--doc`・`--dir` の有無、`--format` と `--packet`・`--replace` の組）。
2. `--doc` を順に分類、`--dir` を順に展開して分類。重複の検査。
3. `--format authority-paths` → 配列を出して exit 0。
4. `--format packet` → 既存の packet を厳密に読み（あれば）、`documents` を書き足しまたは置き換え、`packet_version: 2` を付ける（既存のキーの位置は保ち、無ければ先頭に足す）。`--dry-run` なら出力して終わり、そうでなければ一時ファイルと `os.replace` で書く。

### 失敗時
- 入力・固定の失敗は、どれも 1〜6 の中で起こり、外から見える副作用（review-dir の新しいファイル、`latest.meta.json`、レビュアーの起動、circuit）が無い。`ensure_review_dir` によるディレクトリの作成は今のまま（回でも結果でもない）。
- `pin` の失敗は、`--packet` のファイルを変えない（一時ファイルは消す）。

## 検証の方法
すべて `tests/` の pytest で、今の mock の Claude・Codex（引数とプロンプトの全文を記録するスクリプト）と、一時ディレクトリの Git の repository を使う。

| AC | seam | 観測 |
|---|---|---|
| AC1・AC2・AC3 | `cli.main(["run", …])` | 戻り値 64、標準出力の `error`、mock の呼び出しの記録が空 |
| AC4 | `cli.main` と、呼ばれたら記録を残す mock の `spec-dock`（PATH の先頭）、`build_parser().format_help()` | 戻り値 64、移行先の文言、mock の記録が空、help に引数名が無い |
| AC5 | `spec-dock/` と mock の `spec-dock` のある repository での `run --kind spec` | mock の Claude のプロンプトの文書が packet と一致、`spec-dock` の記録が空 |
| AC6・AC8・AC12 | 一時 repository での `run` | 戻り値 20・64、mock の記録が空 |
| AC7 | repository の外の実体への symlink を `sha256` 付きで渡す | meta の `real_path` が外の実体、プロンプトに内容 |
| AC9 | 失敗の各ケースの前後の review-dir の一覧と `latest.meta.json` のバイト列 | 差が無い |
| AC10 | 1回目の呼び出しで packet・campaign・文書を書き換えてから失敗（quota など）する mock の Claude と、2番目の候補の mock の Codex | 2回目のプロンプトの各節が最初の内容、meta の sha256 が最初の内容のもの |
| AC11 | 前後に空白・改行と「```」を含む文書、UTF-8 でない文書 | プロンプトから取り出した内容が元と一致、スナップショットのバイト列が元と一致 |
| AC13 | 同じ review-dir で2回 run | 1回目のスナップショットの内容・mtime が同じ、2回目のディレクトリが別 |
| AC14 | meta の JSON、順序を入れ替えた packet で2回 | キーの有無と `spec_set_sha256` の一致 |
| AC15 | `--resume` の2回目（文書の1つを変え、1つを消し、1つを足す）、版1の meta を置いた review-dir、resume が失敗して白紙で再試行する mock | プロンプトの省略の行・全文・「現在の根拠ではない」の節 |
| AC16 | `--no-validate` の run | 戻り値 0、`latest.meta.json` が無い、要約の `validated` |
| AC17 | `cli.main(["pin", …])` と一時 repository | 書かれた packet の JSON、標準出力・標準エラー、戻り値 |
| AC18 | `pin` → `run` の連結。fake の契約の `validate-review.py --kind campaign` の代わりに、本物の `~/.agents/libexec/review-contracts/validate-review.py --kind campaign` を（あれば）呼ぶ検査 | 戻り値 0・10、本物の validator が無い環境では skip を表示 |
| AC19 | `review-run --version`、`rg` | 版と、当たりが拒否の箇所だけ |
| AC20 | `~/.agents` の各 skill の `tests/skill-contract.test.py`（新しい文言の検査を足す） | `python3 <test>` が exit 0 |
| AC21 | plan.md の「予備の subagent の確認」の手順（実際の起動） | 各 subagent の最後の1行と `validate-review.py` の exit |
| AC22 | 切り替えの手順の最後の確認 | `review-run --version`、spec レビュー1回の exit |

## 要件との対応
| 要件 | 設計の節 | AC |
|---|---|---|
| R1 | インターフェース／packet（厳密な読み取り） | AC1 |
| R2 | packet（kind による規則、要素） | AC2 |
| R3 | campaign | AC3, AC18 |
| R4 | `run` の引数（廃止）、廃止するもの | AC4, AC5, AC19 |
| R5 | 固定の規則 | AC6, AC7 |
| R6 | 固定の規則 3 | AC8 |
| R7 | 固定の規則 2・5 | AC6 |
| R8 | `execute_review` の順序 1〜6、失敗時 | AC9, AC12 |
| R9 | 固定の規則 4、プロンプトの組み立て | AC10 |
| R10 | 配信 | AC10, AC11 |
| R11 | 配信（スナップショット） | AC13 |
| R12 | メタデータ | AC14 |
| R13 | resume の省略 | AC15 |
| R14 | `execute_review` の順序 1 | AC12 |
| R15 | `execute_review` の順序 10 | AC16 |
| R16 | `pin` の引数・処理 | AC17, AC18 |
| R17 | 構成と責務（README・版） | AC19 |
| R18 | plan.md の利用側の skill の変更 | AC20, AC22 |
| R19 | plan.md の予備の subagent の確認 | AC21 |
| R20 | plan.md の切り替えの手順 | AC22 |
