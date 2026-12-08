---
種別: 設計書
ID: "fix-0.1.3"
タイトル: "review-run 0.1.3（止血）：spec・code の schema の拒否と、仕様書の無いレビューを止める"
状態: "draft"
最終更新: "2026-12-08"
依存: ["requirement.md"]
---

# review-run 0.1.3（止血） — 設計

## 方針
- 修正1：合否の正本の契約 schema はそのまま読み、`runner.py` の中で「渡す用」の schema に変換してから `claude -p --json-schema` に渡す。変換は純粋な関数（入力を変えず、新しい値を返す）にし、単体で試験できるようにする。条件の規則は `validate-review.py` が検査し続け、モデルにはプロンプトの文で伝える。
- 修正2：`spec_loader.py` の解決の中で、入力の誤りを専用の例外 `SpecInputError` で上げ、`execute_review` が exit 64 に変える。sha256 の不一致は今の `RuntimeError` のまま exit 20。件数の検査は、重複をまとめた後、スナップショットを作る前に行う。解決は今と同じく、レビュアーの起動と結果のファイルの書き込みの前にある。
- 修正4：プロンプトを組み立てる関数が、取り込んだ著者回答メモの情報を返すようにし、`execute_review` が標準エラーと meta に出す。
- 採らなかった案：
  - 契約 schema に `type` を書き足す：API の「最上位の allOf 不可」は直らず（3段の壁の段2）、契約の変更は範囲外。
  - 型を補い、最上位の `allOf` だけを外す（手元の試験で通った最小の案）：`$defs/finding` の `allOf`（`if`/`then`）が残り、strict の検査の変化に弱い。fix-plan どおり、すべての位置の条件の規則を外す。
  - 変換の結果を `json` のファイルに書き出して持つ：契約が変わったときにずれる。毎回、実物から変換する。
  - packet の YAML を本格的に読む：0.2.0 で捨てるコードに手を入れることになる（fix-plan の警告）。読めない形を検出して失敗させるだけにする。

## 構成と責務
| ファイル | 責務の変更 |
|---|---|
| `src/review_run/runner.py` | `anthropic_schema_text` を廃し、`to_anthropic_output_schema` と `SchemaConversionError` を足す（または `schema_convert.py` に分けて `runner.py` から使う。実装担当が選ぶ）。`execute_review` が変換の失敗と `SpecInputError` を exit 64 にする。`build_prompt` が著者回答メモの情報を返す。meta に `response_note` を足す。 |
| `src/review_run/spec_loader.py` | `SpecInputError` を足す。無い・読めないファイル、壊れた campaign、取り出せない packet、`--spec-scope` の解決の失敗、spec・code の0件を `SpecInputError` にする。`_extract_scope_path` が `data.result.scope`・`data.scope` の下も探す。自動解決の呼び出しを消す（`resolve_active_spec_dock_dir` は使われなくなるので消してよい）。`resolve_spec_documents` に `kind`（または `require_documents: bool`）を足す。 |
| `src/review_run/cli.py` | `--no-response-note` を足し、`--response-note` と排他にする。`--spec-scope` の非推奨の警告を標準エラーに出す（`spec_loader` で出してもよい。1回だけ出す）。`--no-auto-spec` の help を「0.1.3 から効果なし」にする。`RunConfig` に `no_response_note` を渡す。EPILOG の exit 64 の説明に「仕様書が無い」を足す。 |
| `src/review_run/prompts/common-role.md` | R5b の文を足す。 |
| `src/review_run/prompts/spec-review.md`・`code-review.md` | R5a の文を足す。 |
| `src/review_run/__init__.py`・`pyproject.toml` | version 0.1.3。 |
| `README.md` | R17 の説明。自動解決の記述（20行目）を置き換える。 |
| `tests/test_review_run.py`（または新しい試験のファイル） | 新しい試験と、矛盾する既存の試験の修正（計画の「既存の試験の扱い」）。 |

## インターフェース

### 変換の関数
```python
class SchemaConversionError(RuntimeError): ...

def to_anthropic_output_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """契約 schema の写しを、claude -p --json-schema に渡せる形に変換する。入力は変えない。"""
```
`execute_review` は `json.dumps(to_anthropic_output_schema(load_contract_schema(schema_file)))` を渡す。`SchemaConversionError` は exit 64（`{"ok": false, "error": ...}`）。

### 変換の規則
1. 入力を深く写す（`copy.deepcopy`）。以後は写しだけを変える。
2. 最上位から `$schema`・`$id` を除く。入れ子の `$schema` は今の試験どおり残す。
3. **schema の位置** だけをたどる。schema の位置とは、最上位と、次の値の中の schema：`properties`・`patternProperties`・`$defs`・`definitions` の各値、`items`・`contains`・`additionalProperties`・`propertyNames`・`unevaluatedItems`・`unevaluatedProperties` の値（オブジェクトのとき）、`prefixItems`・`allOf`・`anyOf`・`oneOf` の各要素、`if`・`then`・`else`・`not` の値。`enum`・`const`・`default`・`examples` の値と、`properties` などのキー名はたどらない（性質の名前が `if` でも消さない）。
4. 各位置で、子から先に処理したうえで：
   - `if`・`then`・`else`・`not` を除く。
   - `allOf` の各要素からも同じく除き、空のオブジェクトになった要素を除く。`allOf` が空になればキーを除く。
5. 型を補う（`type` がある位置は変えない。`$ref` だけの位置、空の schema には足さない）。
   | 群 | キーワード | 補う `type` |
   |---|---|---|
   | 文字列 | `pattern`・`minLength`・`maxLength`・`format` | `string` |
   | 配列 | `items`・`prefixItems`・`contains`・`minItems`・`maxItems`・`uniqueItems`・`minContains`・`maxContains` | `array` |
   | オブジェクト | `properties`・`required`・`additionalProperties`・`patternProperties`・`propertyNames`・`minProperties`・`maxProperties` | `object` |
   | 数 | `minimum`・`maximum`・`exclusiveMinimum`・`exclusiveMaximum`・`multipleOf` | `number` |
   - 2つ以上の群のキーワードがある位置は `SchemaConversionError`。
   - どの群のキーワードも無く、`enum` か `const` がある位置は、値の型から補う：`bool` → `boolean`、`int`（`bool` を除く）→ `integer`、`float` → `number`、`str` → `string`、`None` → `null`、`list` → `array`、`dict` → `object`。`int` と `float` が混ざれば `number` にまとめる。複数の型が残れば、その名前を辞書順に並べた配列にする。
6. 最上位に `allOf`・`anyOf`・`oneOf` が残れば `SchemaConversionError`。

### 入力の検査（`spec_loader.py`）
```python
class SpecInputError(RuntimeError): ...   # execute_review で exit 64

def resolve_spec_documents(..., kind: str, ...) -> tuple[list[SpecDoc], str | None]
```
- 削る引数：なし（`auto_spec` は受け取って使わない、または消して `cli.py` から渡さない。実装担当が選ぶ）。
- `--spec-scope`：`_run_spec_dock_json` が失敗の理由（実行したコマンド、終了コード、標準エラーの先頭、JSON の解析の失敗）を返せるようにし、`SpecInputError(f"could not resolve SpecDock scope '{id}': `{cmd} scope show {id} --json` exit {rc}; searched data.path, data.result.path, data.result.scope.path, data.scope.path ...")` にする。`_extract_scope_path` の探す位置に `data.result.scope` と `data.scope` を足す（今の3か所は残す）。
- `--spec-dir`：ディレクトリでなければ `SpecInputError`。中に候補のファイル（`SPEC_CANDIDATE_FILES`）が1つも無ければ `SpecInputError`。
- `--packet`・`--campaign`：パスを渡したのにファイルでなければ `SpecInputError`。`--response-note` も同じ（`execute_review` の最初、解決より前で調べる）。
- campaign：`json.loads` の失敗、最上位がオブジェクトでない、`authority_paths` が配列でない、要素が文字列でも `path` を持つオブジェクトでもない、のどれも `SpecInputError`。
- packet の読み取り：下の節。
- 各文書：`is_file()` でない、または読み取り・sha256 の計算で `OSError` なら `SpecInputError`（パスを書く）。sha256 の不一致は `RuntimeError`（exit 20）のまま。
- 件数：重複をまとめた後に、`kind in ("spec", "code")` で、文書が0件、または全件の内容が空白だけ（UTF-8 として読み、`strip()` が空。読めない文書は空でないと数える）なら `SpecInputError("no specification documents ...")`。スナップショットはこの後で作る。

### packet の読み取り（spec・code のときに失敗とする条件）
- JSON として読めたとき：`documents`・`authority_paths` の要素のうち、`path` を文字列で持たない要素（`authority_paths` では文字列でも `path` を持つオブジェクトでもない要素）があれば失敗。取り出した文書が0件なら失敗。
- JSON でないとき（YAML の行として読む）：
  - 今の正規表現で `{... path: ... }` の流れの形を取り出す。
  - `authority_paths:` の行が1行の流れの形（`authority_paths: [a, b]`、空の `[]` を含む）なら、`[` と `]` の間をカンマで分け、前後の空白と引用符を除いた空でない各要素を `authority` の文書として取り出す。`authority_paths:` があってこの形でない（値が空でその下にブロックの要素がある、など）なら失敗。
  - `#` で始まる行（前の空白を除いて）を除いた本文で、`(?<![\w-])path\s*:` に一致する数が、取り出した流れの形の数より多ければ失敗（複数行の `- path: x` を検出する）。
  - 取り出した文書が0件なら失敗。
- 失敗のときのメッセージ：`packet format could not be read: <理由>. Use one-line {path: ..., role: ...} entries or a JSON packet.`
- quality-gate のときは、今までどおり読めた分だけ使う（ただし、取り出したパスのファイルが無ければ R6 で失敗する）。

### CLI
| 引数 | 0.1.3 |
|---|---|
| `--spec-scope ID` | 非推奨。標準エラーに `review-run: warning: --spec-scope is deprecated and will be removed in 0.2.0; use --spec-dir or packet documents` を1回出す。解決できなければ exit 64。 |
| `--no-auto-spec` | 受け付けるが効果なし。help に「0.1.3 から自動解決は行わない」。 |
| `--spec-dock-cmd` | `--spec-scope` のときだけ使う。 |
| `--no-response-note`（新） | `review-response.md` を自動で取り込まない。`--response-note` と排他（argparse の mutually exclusive group。同時指定は exit 2）。 |

### 著者回答メモの記録
- `build_prompt` は `(prompt, response_note_info)` を返す。`response_note_info` は、メモの本文をプロンプトに入れたときだけ `{"path": <絶対パス>, "source": "explicit" | "auto", "sha256": <64桁>}`、入れなかったときは `None`。今の条件（`--resume` で再開するとき、または `--with-prior` の初回で前回の meta があるとき）は変えない。
- 入れたとき、`execute_review` は標準エラーに `review-run: response note included (<source>): <path>` を1行出す（レビュアーの起動の前）。
- `round-<n>.meta.json` と `latest.meta.json` に `"response_note": <response_note_info>` を書く。失敗した実行の記録（`save_failed_run`）は変えない。
- `--no-response-note` のときは自動の検出をしない。

### プロンプトの追加（文の趣旨。言い回しは実装担当が整える）
- `common-role.md` の「厳守事項」に：「出力は指定の構造化された結果（JSON）だけを返す。結果のファイルは review-run が書くので、ファイルを書く必要はない」「道具や実行環境の事情（plan mode、ファイルを書けないことなど）を summary・理由・説明の欄に書かない」。
- `spec-review.md`・`code-review.md` に「出力の整合（検査で無効になる条件）」の節：P0・P1 と `review_status` の整合、`title` の接頭辞と `priority` の一致と80字以内。`code-review.md` には `overall_correctness` の整合も。

## 状態と処理
`execute_review` の順序（変更点に★）：
1. `expected_sha` の決定（無ければ 64）。
2. 契約 schema の読み込み → ★変換（失敗は 64）。
3. 出力先の検査（64）、resume の所有者の検査（64）、round の番号の決定（ファイルは作らない）。
4. ★`--response-note` のファイルの存在の検査（64）。
5. worktree の digest（前）。
6. ★仕様書の解決（`SpecInputError` は 64、sha256 の不一致は 20）。`--spec-scope` の警告はここまでに出る。
7. キーの解決、候補の計画（64・3）。
8. プロンプトの組み立て ★メモの情報を受け取り、入れたなら標準エラーへ。
9. レビュアーの起動、結果・meta（★`response_note`）の書き込み、digest（後）、検証、`latest` の更新（今のまま）。

手順 1〜7 の失敗では、レビュアーを起動せず、`round-*` のファイルを書かず、`latest.meta.json` を変えない（今の作りのまま。スナップショットは手順6の件数の検査の後でしか作らない）。

## 検証の方法
| AC | seam | 観測 |
|---|---|---|
| AC1・AC2 | `to_anthropic_output_schema` を直接呼ぶ単体試験。入力は `resolve_contract_dir(None)` の `schemas/{spec-review,code-review,quality-gate}.schema.json`（実物）。実物が無い環境では理由を付けて skip する | 最上位のキーの集合。schema の位置をたどる試験側の検査器（設計の「変換の規則」3 と同じ位置の定義）で、禁止のキーワードが無いこと、型専用キーワード・`enum`/`const` だけの位置に `type` があること。quality-gate の `oneOf` と spec・code の `$ref` が残ること |
| AC3 | 同上と、`cli.main` + mock の Claude（契約の場所は実物を `--contract-dir` で渡す。検証は `--no-validate`） | 変換・実行の前後の3ファイルの sha256 |
| AC4 | `cli.main` + mock の Claude・Codex | mock が記録した `--json-schema` の値 = `to_anthropic_output_schema(元の schema)`。Codex の引数に schema が無い |
| AC5 | `cli.main` + 偽の契約（最上位に `anyOf`、または `pattern` と `items` の混在） | exit 64、`calls.jsonl` が無い |
| AC6 | 実物の `validate-review.py` を subprocess で実行 | `review_status: pass` と `priority: 1` の指摘を持つ結果で exit 20 |
| AC7 | mock の Claude が記録した `prompt_full` | R5a・R5b の文の存在（試験は節の見出しなど安定した文字列で確かめる） |
| AC8〜AC11・AC14 | `cli.main` + mock（`run_mock_review` か、文書を明示した新しい補助） | exit code、標準出力の JSON の `error`、`calls.jsonl` の有無、review-dir の `round-*`・`spec-snapshot` の有無、`latest.meta.json` の内容 |
| AC12・AC13 | `cli.main` + mock の spec-dock（呼ばれたら記録を残す。`scope show` は実物の `specdock.cli/v2` の形を返す、または exit 1） | mock の spec-dock の記録の有無、capsys の標準エラーの警告、exit code、エラーの文 |
| AC15 | `cli.main` + review-dir の `review-response.md` | capsys の標準エラー、meta の `response_note`、`prompt_full` の本文の有無、同時指定の exit 2（`SystemExit`） |
| AC16 | `cli.main(["--version"])`、README | 出力の版、README の該当の記述 |
| AC17 | `uvx pytest -q -rs tests`、`ruff check src tests` | 全件合格、skip の一覧に実物の契約の試験が無い |
| AC18 | 実機（計画の「リリース前の実機確認」） | `claude -p` の `is_error`・`structured_output`、`review-run` の exit code |

## 要件との対応
| 要件 | 設計の節 | AC |
|---|---|---|
| R1（R1a〜R1d） | 変換の関数、変換の規則 | AC1, AC2, AC4 |
| R2 | 変換の規則 1、方針 | AC3, AC6 |
| R3 | 変換の規則 5・6 | AC5 |
| R4 | 方針（OpenAI の経路は変えない） | AC4 |
| R5 | プロンプトの追加 | AC7 |
| R6 | 入力の検査 | AC8 |
| R7 | 入力の検査（campaign） | AC9 |
| R8 | packet の読み取り | AC10 |
| R9 | 入力の検査（件数） | AC11 |
| R10 | 構成と責務（自動解決の呼び出しを消す）、CLI | AC12 |
| R11 | 入力の検査（`--spec-scope`）、CLI | AC13 |
| R12 | 状態と処理 | AC8〜AC11 |
| R13 | 入力の検査（sha256 の不一致は 20） | AC14 |
| R14・R15 | 著者回答メモの記録、CLI | AC15 |
| R16・R17 | 構成と責務（README・version・help） | AC16 |
