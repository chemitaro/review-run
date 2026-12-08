---
種別: 要件定義書
ID: "input-contract-0.2.0"
タイトル: "review-run 0.2.0 — 仕様書入力の契約の作り替え"
状態: "draft"
最終更新: "2026-12-08"
---

# review-run 0.2.0 — 仕様書入力の契約の作り替え — 要件定義

## 保証レベル
`standard`（統括の依頼書の指定）。

- risk factor: レビューの根拠となる仕様書を固定する公開の入力契約（packet・CLI の引数・終了コード・メタデータ）を壊す変更で、利用側の3つの skill と予備の subagent を同時に切り替える。0.1.x の packet は受け付けなくなる。
- `strict` にしない理由: 利用側はすべて本人の手元で管理しており（`~/.agents`・`~/.claude`）、切り替えは `uv tool install` で前の版に戻せる（plan.md の rollback）。外部の利用者はいない。
- 再評価の条件: 切り替えの手順を本人の手元の外（他の利用者・CI）にも適用することになった場合、または仕様レビューで P0/P1 が2回続いた場合は `strict` に上げる。

## 目的
spec・code・quality-gate のどのレビューでも、**どの仕様書のどのバイト列を根拠にレビューしたか**を review-run が機械的に保証し、記録する。仕様書を「選ぶ」のは呼び出し側、「固定して確かめて同じバイト列を渡して記録する」のは review-run という役割分担にする。

## 背景
- 0.1.2 の review-run は、仕様書を6つの入り口（`--spec-scope`・`--spec-dir`・SpecDock の自動解決・packet・campaign・`--authority`）から**足し合わせて**レビュアーに渡す。同じ packet・同じ commit でも実行環境で根拠が変わり、無いファイルや読めない packet は黙って読み飛ばされ、仕様書0件でもレビューが合格し得る（`spec_loader.py` の `resolve_spec_documents`、`.workbench/explainers/review-run-spec-input-design.md`）。
- sha256 の計算と、プロンプトへの読み込み・スナップショットへのコピーが別々に行われ（TOCTOU）、スナップショットは回をまたいで上書きされる。`--expected-sha` は HEAD と照合されず、`--no-validate` でも `latest.meta.json` が更新される（ChatGPT Strict の分析 §6.6・§6.7・§11.3、手元で確認済み）。
- 本人は 2026-12-08 に修正方針（`.workbench/explainers/review-run-fix-plan.md`）の推奨案を採用した。0.1.3（U1）で止血し、0.2.0（本仕様）で入力契約を作り替え、利用側の skill を同時に切り替える。

## 観測可能な要件

### 入力の正本
- **R1（packet は JSON の版2だけ）**: `run` の `--packet` は JSON の版2（`packet_version: 2`）だけを受け付ける。YAML・0.1.x の packet（`packet_version` が無い、または2以外）・JSON として厳密に読めないもの（重複キー、`NaN`・`Infinity`、最上位がオブジェクトでない、UTF-8 でない）は exit 64 で拒否する。
- **R2（spec・code の正本は packet の `documents`）**: `--kind spec`・`code` では `--packet` が必須で、仕様書の一覧は packet の `documents` だけから作る。`documents` は1件以上の配列で、各要素は `path`（空でない文字列）・`role`（`requirement`・`design`・`plan`・`spec`・`decision`・`authority` のどれか、必須）・任意の `sha256`（64桁の小文字16進）だけを持つ。それ以外のキー・型・値、0件、packet の `authority_paths` は exit 64。
- **R3（quality-gate の正本は campaign の `authority_paths`）**: `--kind quality-gate` では `--campaign` が必須で、仕様書の一覧は campaign の `authority_paths`（今の campaign の schema の形のまま：文字列は候補 commit にある Git 管理のファイルの相対パス、`{path, sha256}` は絶対パスと sha256）だけから作る。`authority_paths` が0件・形が不正・campaign の `repository` が `--repo` と同じ実体でない、は exit 64。quality-gate の `--packet` は任意で、渡すなら版2の JSON で、`documents`・`authority_paths` を持てば exit 64。
- **R4（他の入り口の廃止）**: review-run は `spec-dock` を一切実行せず、ディレクトリを探さず、ファイル名から役割を推し量らず、正本以外から文書を足さない。`run` の `--spec-scope`・`--spec-dir`・`--authority`・`--no-auto-spec`・`--spec-dock-cmd` は、指定されると移行先（packet の `documents`・`review-run pin`）を示すメッセージで exit 64 になり、レビュアーを起動しない。`--help` には表示しない。

### 固定（binding）
- **R5（2通りの固定）**: 各文書は次のどちらかで固定する。
  - `sha256` なし（commit の固定）: `path` は `--repo` を基準にした相対パスで、`..` で外に出ない。`expected_sha` の commit にその path の通常のファイル（symlink でない blob）があり、作業ツリーのそのファイルのバイト列が blob と一致する。
  - `sha256` あり（内容の固定）: `path` は相対（`--repo` 基準）でも絶対でもよい。symlink は実体までたどる。実体のバイト列の sha256 が一致する。
- **R6（重複の拒否）**: 一覧の中で同じ実体（実体の絶対パス）が2回以上現れたら exit 64。
- **R7（存在と不一致の区別）**: 作業ツリーにファイルが無い・通常のファイルでない・読めない、は exit 64。sha256 の不一致、commit にファイルが無い（または symlink）、作業ツリーと blob の不一致、は exit 20。

### run の処理の順序
- **R8（検査の順序と失敗時の不変条件）**: `run` は、(1) `--expected-sha` と HEAD の照合、(2) packet・campaign を一度だけ読んで厳密に検査、(3) 各文書の実体をたどる、(4) 生のバイト列を一度だけ読んでその場で固定と照合、(5) 同じバイト列をプロンプトへの埋め込みか回ごとのスナップショットで渡す、の順に行い、(1)〜(5) のどこで失敗しても、レビュアーを起動せず、`round-<n>.json`・`.meta.json` を書かず（回数に数えない）、`latest.meta.json` を更新しない。失敗の理由は標準出力の JSON の `error` に出す。
- **R9（一度だけ読む）**: packet・campaign・各文書のファイルは、1回の `run` の中でそれぞれ一度だけ読む。プロンプトの組み立て（provider のフォールバックや resume から白紙への切り替えを含むすべての試行）、有効な観点の読み込み、メタデータの記録は、その読んだ内容を使う。
- **R10（同じバイト列を渡す）**: レビュアーが受け取る文書の内容は、(4) で照合したバイト列と同一である。埋め込みは UTF-8 として厳密に読めた文書だけで、内容を書き換えない（置換・前後の空白の除去をしない）。UTF-8 として読めない文書と、合計が `--inline-limit-kb` を超えたときの全文書は、スナップショットのファイルとして渡す。
- **R11（回ごとのスナップショット）**: スナップショットは実行ごとに別のディレクトリ（`<review-dir>/spec-snapshot/round-<n>-<run_id>/`）に新しく作り、既存のファイルを上書きしない。前の回のスナップショットは変わらない。

### 記録
- **R12（メタデータ）**: `round-<n>.meta.json`（と、それを写した `latest.meta.json`）と `failed-runs/` の記録に、`spec_binding_version: 2`、`spec_binding_source`（`type`: `packet`・`campaign`、`path`、読んだバイト列の `sha256`）、`spec_set_sha256`（文書の内容の sha256 の集合から決まる値）、広げた `spec_bindings`（各文書の `role`・`path`・`real_path`・`pin`・`sha256`・`bytes`・`encoding`・`delivery`・`snapshot_path`、commit の固定なら `git_blob`）を書く。`spec_scope` は書かない。

### 再レビュー
- **R13（resume の省略の条件）**: 同じレビュアーのセッションを続ける（resume）試行でだけ、前回の検証済みのメタデータ（`spec_binding_version: 2`）の `spec_bindings` と `role`・`path`・`sha256` がすべて同じ文書の本文を省略できる。前回の記録が版2でない・読めない、白紙の起動（provider の切り替え・resume の失敗後の再試行を含む）では全文を渡す。前回にあって今回に無い文書は「現在の根拠ではない」とプロンプトに明記する。

### 周辺の安全性
- **R14（`--expected-sha` の照合）**: `--expected-sha` を渡したとき、作業ツリーの HEAD と一致しなければ exit 20 でレビュアーを起動しない。
- **R15（`--no-validate`）**: `--no-validate` の実行は `latest.meta.json` を更新しない。標準出力の要約に `validated: false` を出す。

### 補助のコマンド
- **R16（`review-run pin`）**: `review-run pin` は、ファイル（`--doc ROLE=PATH`、繰り返し可）とディレクトリ（`--dir DIR`）から固定済みの文書の一覧を作る。
  - Git 管理で、HEAD の blob と作業ツリーのバイト列が一致し、symlink でない `--repo` の中のファイルは、`sha256` なしの相対パスで書く。それ以外は、実体の絶対パスと `sha256` で書く。
  - `--packet FILE` で packet の `documents` に書き足し（`--replace` なら置き換え）、`packet_version: 2` を付け、他のキーは保つ。`--format authority-paths` では campaign の `authority_paths` の形（文字列または `{path, sha256}`）の JSON 配列を標準出力に出し、ファイルは書かない。`--dry-run` は書かずに結果を標準出力に出す。
  - `--dir` は pin のときに一度だけ展開し、`requirement`・`design`・`plan`・`spec` という名前（拡張子 `.md`・`.cue`）の直下のファイルだけを、その名前の役割で加える。加えなかったファイルは標準エラーに列挙する。1件も加わらなければ exit 64。
  - 入力の誤り（ファイルが無い・不明な役割・重複・packet が読めない）は exit 64。

### 版・文書
- **R17（版と文書）**: パッケージの版は `0.2.0`。`--help`・README・`pyproject.toml` の説明は新しい契約（JSON の packet、`pin`、終了コード、廃止した引数）を説明し、SpecDock の連携をうたわない。

### 利用側
- **R18（利用側の skill の切り替え）**: `~/.agents/skills` の `spec-review`・`code-review`・`final-quality-gate`（`SKILL.md`・`SKILL.ja.md`・`tests/skill-contract.test.py`）を、JSON の packet（`packet.json`）・`review-run pin`・新しい終了コードに合わせて変える。code-review は仕様書の無いレビューを認めない（全 kind で非空の仕様書が必須）。final-quality-gate は campaign の `authority_paths` を正本とし、packet に仕様書を書かない。
- **R19（予備の subagent）**: `~/.claude/agents` の `spec-reviewer`・`code-reviewer`・`quality-gate-reviewer` が JSON の packet を受け取り、`documents`（code-reviewer は `authority_paths` の代わり）の固定を確かめられることを、実際に起動して確かめる。受け取れない記述があれば直す。
- **R20（切り替えの手順）**: review-run 0.2.0 の取り込み、`uv tool` での入れ替え、skill と subagent の変更の取り込みを、決まった順序で、レビューが走っていない間に一度に行い、戻し方を持つ。

## スコープ
- 対象（review-run の repository）: `src/review_run/spec_loader.py`（作り替え）、`cli.py`（`pin` の新設、廃止の引数）、`runner.py`（検査の順序・メタデータ・resume・`--expected-sha`・`--no-validate`）、`contracts.py`（必要なら）、`tests/`、README、`pyproject.toml`、`src/review_run/__init__.py`。
- 対象（別の repository、別の実装の単位）: `~/.agents/skills/{spec-review,code-review,final-quality-gate}/`（SKILL.md・SKILL.ja.md・tests）、`~/.claude/agents/{spec-reviewer,code-reviewer,quality-gate-reviewer}.md`。
- 対象外:
  - U1（0.1.3）で入るもの: 渡す用の schema の変換、プロンプトの補強、`--no-response-note` と `review-response.md` の取り込みの表示・記録、0.1.3 の fail closed、自動解決の既定停止。0.2.0 はこれらが入った main を土台にし、仕様化し直さない（fail closed と自動解決の停止は、0.2.0 で読み込みを作り替える際にこの要件の形へ置き換わる）。
  - review-contracts（`~/.agents/libexec/review-contracts/`）の変更。campaign の schema は変えず、`role` を足さない。
  - `review-response.md` を packet に明示したときだけ取り込む形（修正方針で「検討」とされたもの。未決事項）。
  - SpecDock そのものの変更、外部ファイルの許可リスト（未決事項）。
  - 出力先（`.workbench`）・`.check.json` の名前の変更。
- 維持する境界: provider・billing・フォールバック・circuit・resume のセッションの選び方、`validate-review.py` との連携、worktree digest の検査、`--output` の衝突の検査、`status`・`reset-circuit`。

## 失敗・境界条件
- packet にある `documents` の path がディレクトリ → exit 64。
- 相対パスに `..` が含まれ `--repo` の外に出る commit の固定 → exit 64（外のファイルは `sha256` の形で書く）。
- 同じ内容（同じ sha256）の別の実体 → 別の文書として扱う。
- `sha256` が大文字 → exit 64（schema と同じく小文字だけ）。
- 文書が空のファイル（0バイト）→ 受け付ける（中身の妥当性はレビュアーが判断する）。
- Git の外の `--repo` → 0.1.2 と同じく expected_sha が決まらず exit 64。
- `--expected-sha` を渡さない → HEAD を使う（照合は不要）。
- quality-gate の campaign が `schema_version: 1`（v1）でも `authority_paths` の形は同じなので同じ規則で読む。
- スナップショットの書き出しに失敗 → 途中のディレクトリを消し、exit 20、レビュアーを起動しない。
- レビュー中に元の文書が変わっても、渡した内容は固定したバイト列のまま（記録と一致）。

## 受け入れ条件
- AC1: YAML の packet・`packet_version` の無い JSON・重複キー・`NaN` を含む JSON の packet で `run --kind spec` すると exit 64 で、mock のレビュアーが一度も呼ばれない。
- AC2: spec・code で `--packet` 無し、`documents` が空・欠落、不明な `role`・`role` の欠落・未知のキー・不正な `sha256`、packet の `authority_paths`、のそれぞれが exit 64 でレビュアーを起動しない。
- AC3: quality-gate で `--campaign` 無し、`authority_paths` が空、campaign の `repository` が `--repo` と違う、packet に `documents` がある、のそれぞれが exit 64 でレビュアーを起動しない。
- AC4: `--spec-scope`・`--spec-dir`・`--authority`・`--no-auto-spec`・`--spec-dock-cmd` のそれぞれが exit 64 で移行先を示し、`spec-dock` の mock が一度も呼ばれない。`run --help` にこれらが出ない。
- AC5: `spec-dock/` ディレクトリと active な mock の `spec-dock` がある repository でも、渡す文書は packet の `documents` と完全に一致し、`spec-dock` は呼ばれない。
- AC6: commit の固定の文書について、commit に無い・symlink・作業ツリーが blob と違う、のそれぞれで exit 20、作業ツリーに無いと exit 64。内容の固定の文書について、sha256 の不一致で exit 20、ファイルが無いと exit 64。どれもレビュアーを起動しない。
- AC7: SpecDock の canonical を模した repository の外の実体を指す symlink を、`sha256` 付きで渡すと固定・配信され、`real_path` に実体が記録される。
- AC8: 同じ実体を2回（別の書き方の path を含む）書くと exit 64。
- AC9: 入力の検査の失敗（AC1〜AC8・AC12 の失敗の場合）の後、review-dir に `round-*.json`・`round-*.meta.json`・`spec-snapshot/` の新しいファイルが無く、`latest.meta.json` が変わらない。
- AC10: packet・campaign・文書のファイルを、照合の後（1回目のレビュアーの呼び出しの中）に書き換えても、同じ run の2回目の試行（フォールバック）のプロンプトの packet・campaign・文書の内容は最初に読んだものと同じで、`spec_bindings` の sha256 と渡した内容が一致する。
- AC11: 埋め込みで渡した文書の内容が元のバイト列を UTF-8 で読んだ文字列と完全に一致する（前後の空白・改行を保ち、内容に ``` を含んでも囲みが壊れない）。UTF-8 でない文書はスナップショットで渡され、スナップショットのバイト列が元と一致する。
- AC12: `--expected-sha` が HEAD と違うと exit 20 でレビュアーを起動しない。
- AC13: 2回 run すると、1回目のスナップショットのファイルの内容と mtime が変わらず、2回目は別のディレクトリにある。
- AC14: `round-<n>.meta.json` に `spec_binding_version`・`spec_binding_source`・`spec_set_sha256`・R12 の各項目を持つ `spec_bindings` があり、`spec_scope` が無い。文書の順序を入れ替えた packet と元の packet で `spec_set_sha256` が同じ。
- AC15: resume の試行では、前回と同じ文書は本文が省略され、変わった・増えた文書は全文が渡され、削除した文書は「現在の根拠ではない」と明記される。前回の meta が版2でない、または resume が失敗して白紙で再試行した試行では、全文書の本文が渡される。
- AC16: `--no-validate` の run は exit 0 で `latest.meta.json` を作らない・変えない。要約に `validated: false` がある。
- AC17: `review-run pin` が、Git 管理で変更の無いファイルを `sha256` なしの相対パスで、未追跡・変更あり・repository の外・symlink を実体の絶対パスと `sha256` で書き、既存の packet の他のキーを保って `documents` に書き足す。`--replace`・`--dry-run`・`--format authority-paths`・`--dir` が R16 のとおりに動き、ファイルが無い・不明な役割・重複で exit 64。
- AC18: `pin` で作った packet をそのまま `run` に渡すと、固定の検査を通ってレビューが実行される（spec・code）。`--format authority-paths` の出力を campaign に入れると、`validate-review.py --kind campaign` と `run --kind quality-gate` の両方が通る。
- AC19: `review-run --version` が `0.2.0`。README・`--help` が R17 のとおりで、`rg -n "spec-dock active|spec-dock scope|SPEC_CANDIDATE|resolve_active_spec_dock_dir|SpecDock integration" src README.md pyproject.toml` が空。README で廃止の引数の名前が出るのは、廃止と移行先を説明する節だけ。
- AC20: 3つの skill の `SKILL.md`・`SKILL.ja.md` が `packet.json`・`packet_version: 2`・`review-run pin` を使い、`packet.yaml` と「Missing documents are a coverage limitation」を含まない。各 `tests/skill-contract.test.py` が通る。
- AC21: 3つの subagent に JSON の packet（仕様書を含む fixture）を渡して起動すると、正しい固定で `REVIEW-WRITTEN` と `validate-review.py` が通る結果を返し、sha256 を1つ違えた packet では `REVIEW-BINDING-FAILED` を返す（手順は plan.md）。
- AC22: 切り替えの後、本人の手元の `review-run --version` が `0.2.0` で、更新した skill の手順のとおりの spec レビュー1回（`pin` → `run --kind spec`）が exit 0 か 10 で終わる。

## 制約・前提
- 依存のパッケージを増やさない（`dependencies = []` を保つ。JSON・hashlib・subprocess の標準ライブラリだけ）。
- U1（0.1.3）が main にマージされた後の main を土台に実装する。U1 の仕様（`docs/specs/fix-0.1.3/`）は本仕様の作成の時点（2026-12-08）では未作成で、U1 の変更の名前・形は修正方針（`review-run-fix-plan.md` の修正1・2・4）から想定している。実装の開始時に U1 の実物と照合する（plan.md の S0）。
- review-contracts の契約のファイルは変えない。campaign の `authority_paths` の形（`additionalProperties: false`）はそのまま。
- 予備の subagent の定義は `~/.claude` の repository（`chemitaro/.claude`）にあり、skill は `~/.agents` の repository（`chemitaro/agents`）にある。review-run とは別の repository で、別に取り込む。
- 本人のマージの許可は出ていない（merge: owner）。

## 決定事項
| 決定 | 決めた人 | 日付 | 根拠 |
|---|---|---|---|
| 修正方針の推奨案を採用し、0.1.3（止血）と 0.2.0（作り替え）の2段階で出す | 本人 | 2026-12-08 | 「推奨案を採用します。/coordinate で修正してください。」（依頼書）、`review-run-fix-plan.md` |
| packet は JSON に統一（`packet_version: 2`）。0.1.x の packet は受け付けない | 本人（推奨案） | 2026-12-08 | 同上 |
| spec・code の正本は packet の `documents`、quality-gate の正本は campaign の `authority_paths`（schema を変えない） | 本人（推奨案） | 2026-12-08 | 同上 |
| 固定は「Git 管理は commit、管理外は sha256」 | 本人（推奨案） | 2026-12-08 | 同上 |
| `run` から `--spec-scope`・`--spec-dir`・`--authority`・`--no-auto-spec`・`--spec-dock-cmd` を廃止し、`review-run pin` を新設 | 本人（推奨案） | 2026-12-08 | 同上 |
| 終了コードは既存の help の定義（64＝入力の誤り・ファイル無し、20＝固定の不一致） | 本人（推奨案） | 2026-12-08 | 同上 |
| 仕様書の無いコードレビューは認めない（全 kind で非空の仕様書が必須） | 本人 | 2026-12-08 | 依頼書「本人の決定」 |
| 0.2.0 は利用側の3つの skill と予備の経路を同時に切り替える | 本人 | 2026-12-08 | 依頼書「本人の決定」 |
| 廃止した引数は argparse の既定（exit 2）でなく、移行先を示して exit 64 にする | 仕様作成（委譲の範囲） | 2026-12-08 | help の「64：Usage or input error」との一致と、移行の案内のため |
| 同じ実体の重複は、役割・固定が同じでも exit 64（修正方針より厳しく） | 仕様作成（委譲の範囲） | 2026-12-08 | `pin` が重複を作らないので困らず、検査が単純になる |
| スナップショットのディレクトリは `round-<n>-<run_id>`（修正方針の `round-<n>` に一意の値を足す） | 仕様作成（委譲の範囲） | 2026-12-08 | 起動に失敗した run と同じ番号の再実行、`--output` の回の番号の重なりでも上書きしないため（ChatGPT 分析 §6.7） |
| `spec_set_sha256` は文書の内容の sha256 の集合から計算する（役割・パスを含めない） | 仕様作成（委譲の範囲） | 2026-12-08 | quality-gate には役割が無く、path の書き方（相対・絶対）も kind で違うため、内容の集合でないと kind の間で比べられない |
| commit の固定で symlink の blob は exit 20（`sha256` の形を使わせる） | 仕様作成（委譲の範囲） | 2026-12-08 | blob の中身（リンク先の文字列）と作業ツリーで読む実体が食い違うため |
| `pin` のディレクトリの展開は、確認の対話の代わりに `--dry-run` と標準エラーの列挙で行う | 仕様作成（委譲の範囲） | 2026-12-08 | 呼び出すのはエージェントで、対話の確認で止まらないため |

## 未決事項
| 事項 | 持ち主 | 扱い |
|---|---|---|
| `review-response.md` を packet に明示したときだけ取り込む形にするか | 本人 | 0.2.0 では扱わない（U1 の挙動のまま）。必要になったら別の Issue |
| repository の外のファイルの許可リスト（信頼されない入力から packet を作る場合） | 本人 | 今の利用者は本人の手元のエージェントだけなので扱わない（ChatGPT 分析 §12.3） |
| スナップショットの保持期間 | 本人 | 0.2.0 では消さない（`.workbench` の掃除に任せる） |
