---
種別: 要件定義書
ID: "fix-0.1.3"
タイトル: "review-run 0.1.3（止血）：spec・code の schema の拒否と、仕様書の無いレビューを止める"
状態: "draft"
最終更新: "2026-12-08"
---

# review-run 0.1.3（止血） — 要件定義

## 保証レベル
- `standard`（統括の依頼書で指定。2026-12-08）。
- 理由：本人の手元とレビューの skill だけが使う CLI で、前の版（`72b89fe`、0.1.2）へ `uv tool install --force` で戻せる。ただし、レビューの合否（品質ゲートの証拠）を左右する経路を変えるので `light` にはしない。公開の契約（`~/.agents/libexec/review-contracts/`）は変えないので `strict` にはしない。
- risk factor：変換の誤りで、モデルに渡す出力の形が契約より緩くなる（合否は `validate-review.py` が契約の全体で検査し続けるので、誤った合格には直結しない）。入力の検査を厳しくした結果、今まで通っていた呼び出しが exit 64 で止まる（意図した変更）。
- 再評価の条件：契約の schema を変える必要が出たとき、または 0.2.0 の作業（packet の形の変更）を含めることになったときは、`strict` に上げて見直す。

## 目的
review-run の `--kind spec` と `--kind code` を、Anthropic の経路で再び使えるようにし、あわせて「仕様書を1件も読まずにレビューが合格し得る」状態を止める。0.2.0（仕様書の受け取り方の作り替え）までの止血の版とする。

## 背景
- 2026-12-08、退去費用プロジェクトの仕様レビューで `review-run run --kind spec` が Anthropic の経路で必ず exit 20 になった（`.workbench/explainers/review-run-bug-20261208.md`、`docs/review/20261207-field-trial-findings.md` の末尾の追記）。
  - 原因2（主因）：spec・code の契約 schema の条件の規則（最上位の `allOf`、`if`/`then`、`not`/`contains`、`$defs/finding` の中の `allOf`）が、`claude -p --json-schema` の strict の型の検査と、API の「最上位で allOf・anyOf・oneOf 不可」の制限に拒否される。型を補い、最上位の `allOf` を外すと両 kind とも通ることを実機で確かめた（同資料「3段の壁」）。
  - 原因1：`--spec-scope` が SpecDock の `specdock.cli/v2` の JSON の `data.result.scope.path` を読まない。
- 同じ調査で、書かれたファイルが無ければ黙って読み飛ばす、campaign の JSON が壊れていても無視する、仕様書が0件でもレビューを続ける、という作りが分かった。spec・code で仕様書が0件のまま合格し得る。
- 試用の所見 N1（`review-response.md` の黙った取り込み）、N2（検証結果の名前）、N4（summary に実行環境の事情が混ざる）、題名の80字超えによる無効。
- 修正の方針は `/Volumes/990p2t/workspace/tools/review-run/.workbench/explainers/review-run-fix-plan.md`（以下 fix-plan）。本人がこの推奨案を採用した（決定事項 D1）。

## 観測可能な要件

### 修正1：モデルに渡す schema を分ける
- R1：Anthropic の経路で `claude -p --json-schema` に渡す schema は、契約 schema から変換した「渡す用」の schema とする。変換の結果は次を満たす。
  - R1a：最上位に `$schema`・`$id`・`allOf`・`anyOf`・`oneOf`・`if`・`then`・`else`・`not` が無い。
  - R1b：どの位置（最上位、`$defs`、`properties` の下など、schema の位置すべて）にも `if`・`then`・`else`・`not` が無く、条件の規則だけでできていた `allOf` の要素と、空になった `allOf` が無い。
  - R1c：型専用のキーワード（文字列・配列・オブジェクト・数の各群。設計の表）を持つ schema の位置、および `enum`・`const` だけで型を持たない位置には、すべて `type` がある。
  - R1d：入れ子の `oneOf`・`anyOf`・`$ref` と、条件でない規則（`required`、`pattern`、`maxLength`、`enum` など）は残る。
- R2：変換は契約 schema のファイルを変えない（読み込んだ値の写しを変換する）。合否の判定は今までどおり `validate-review.py` が契約 schema の全体で行う。
- R3：変換しても最上位の組み合わせ（`allOf`・`anyOf`・`oneOf`）が残る、または1つの位置に複数の型の群のキーワードが混ざり型を決められないときは、レビュアーを起動せず exit 64 にする。
- R4：OpenAI（Codex）の経路の schema の扱い（schema を渡さない）は変えない。
- R5：外した条件の規則をプロンプトで伝える。
  - R5a：spec・code の初回のプロンプトに、「P0・P1 が1件でもあれば `review_status` は `fail`、`pass` なら P0・P1 は0件」「`title` は `[P0] `〜`[P3] ` で始め、`priority` と一致させ、接頭辞を含めて80字以内」を書く。code には加えて「`pass` なら `overall_correctness` は `patch is correct`、`fail` または P0・P1 があれば `patch is incorrect`」を書く。
  - R5b：すべての kind の初回のプロンプトに、「出力は構造化された結果だけで、ファイルを書く必要はない」「道具や実行環境の事情（plan mode など）を summary・理由の欄に書かない」を書く。

### 修正2：仕様書が無いときは失敗させる
- R6：明示された入力（`--packet`、`--campaign`、`--response-note` のファイル、`--spec-dir` のディレクトリ、`--authority` のファイル、packet の `documents`・`authority_paths`、campaign の `authority_paths` に書かれたファイル）が無い・ファイルでない・読めないときは、exit 64 にし、どのパスかをエラーに書く。
- R7：campaign の JSON を解析できない、または最上位がオブジェクトでないときは exit 64。
- R8：spec・code で packet を渡したとき、packet から文書（`documents` と `authority_paths`）を1件も取り出せない、または書かれた文書の一部を取り出せない（設計の「packet の読み取り」の判定）ときは exit 64 にし、「packet の形式を読めない（1行の `{path: ..., role: ...}` か JSON を使う）」と表示する。
- R9：spec・code で、すべての経路（`--spec-scope`、`--spec-dir`、`--authority`、packet、campaign）を合わせて解決した文書が0件、または全件が空白だけのときは exit 64 にする。quality-gate はこの検査をしない（0.1.3 の範囲外）。
- R10：SpecDock の自動解決（`spec-dock active show --json`）を行わない。`--no-auto-spec` は互換のため受け付けるが、効果は無い。
- R11：`--spec-scope` を指定すると、標準エラーに非推奨の警告（0.2.0 で廃止、代わりに `--spec-dir` か packet の `documents`）を出す。`--spec-scope` は `specdock.cli/v2` の `data.result.scope.path` を読んで解決できる。解決できないときは exit 64 にし、実行したコマンド、終了コード、探した key をエラーに書く。
- R12：R6〜R11 の失敗では、レビュアーを起動せず、`round-<n>.json`・`.meta.json`・`.check.json`・`spec-snapshot/` を作らず、`latest.meta.json` を変えない。
- R13：packet・campaign に書かれた `sha256` と実物の不一致は、今までどおり exit 20。

### 修正4：運用の改善
- R14：著者回答メモ（`--response-note` で明示したもの、または review-dir の `review-response.md` を自動で見つけたもの）をプロンプトに入れたときは、標準エラーにそのパスと由来（`explicit`・`auto`）を1行出し、`round-<n>.meta.json` に `response_note`（`{"path", "source", "sha256"}`、入れなかったときは `null`）を記録する。
- R15：`--no-response-note` を指定すると、`review-response.md` を自動で取り込まない。`--response-note` と同時には指定できない（argparse の使い方の誤り）。
- R16：検証結果のファイル名は `round-<n>.check.json`（`--output` のときは `<output>.check.json`）のまま変えない。README に、出力される3つのファイル（結果、`.meta.json`、`.check.json`）の名前を書く。

### 版と文書
- R17：version は 0.1.3（`pyproject.toml`、`src/review_run/__init__.py`）。README と `--help` は、R1・R6〜R11・R14〜R16 の動作（自動解決が無いこと、`--spec-scope` の非推奨、仕様書が必須なこと、exit 64 の場合）を説明する。

## スコープ
- 対象：`src/review_run/`（`runner.py`、`spec_loader.py`、`cli.py`、`prompts/*.md`、`__init__.py`）、`tests/`、`README.md`、`pyproject.toml`、`docs/specs/fix-0.1.3/`。
- 対象外（0.2.0、別の作業単位 U2 が `/Volumes/990p2t/workspace/worktrees/orca/review-run/input-contract-0.2.0/docs/specs/input-contract-0.2.0/` で仕様化する）：JSON の packet への統一と `packet_version`、`review-run pin`、`--spec-dir`・`--authority`・`--spec-scope` の廃止、Git の commit による固定、sha256 の計算と配信のバイト列の一致、回ごとのスナップショット、`--expected-sha` と HEAD の照合、`--no-validate` での `latest` の扱い、`spec_set_sha256`、利用側の skill の切り替え、quality-gate での仕様書の必須化。
- 対象外（このリポジトリの外）：契約（`~/.agents/libexec/review-contracts/`）の変更、`~/.agents/` の skill の変更（N2 の利用側の手順の修正を含む）。
- 維持する境界：exit code の意味（0・10・20・3・64）、結果・メタデータ・検証のファイルの名前と置き場所、`--resume` の動作、未変更の仕様書の再掲の省略、120KB を超えたときのスナップショットでの配信、OpenAI の経路。

## 失敗・境界条件
- 契約 schema のファイルが無い・壊れている：今までどおり exit 64（変換の前に止まる）。
- 変換で最上位の組み合わせが残る、型を決められない：exit 64（R3）。
- `properties`・`$defs` の下のキー名が `if`・`not` などと同じ名前のとき：キー名は性質の名前であってキーワードではないので消さない（設計の「schema の位置」）。
- `enum` の値が複数の型にまたがるとき：型の配列を補う（設計）。
- packet が YAML で、`documents` を複数行の形（`- path: x` の下に `role:`）で書いたとき：取り出せた数が `path:` の数より少ないので exit 64（R8）。
- packet の `authority_paths` が1行の流れの形（`[a, b]`）以外：exit 64（R8）。
- 同じ実体のファイルが複数の経路で書かれたとき：今までどおり1件にまとめる（件数の検査はまとめた後で行う）。
- 文書が空のファイル：件数には数えない（R9）が、他に文書があれば今までどおり渡す。
- `--spec-scope` と `--spec-dir` の同時指定：今までどおり `--spec-scope` を優先する（0.1.3 では変えない）。
- `--resume` で再レビューするとき：R6〜R9 の検査は初回と同じに行う。

## 受け入れ条件
- AC1（R1a・R1b・R1d）：実物の3つの契約 schema（spec・code・quality-gate）を変換した結果の最上位に `$schema`・`$id`・`allOf`・`anyOf`・`oneOf`・`if`・`then`・`else`・`not` が無く、schema の位置のどこにも `if`・`then`・`else`・`not` が無い。quality-gate の入れ子の `oneOf` と、spec・code の `$ref` は残る。
- AC2（R1c）：変換の結果の、型専用のキーワードを持つ位置と、`enum`・`const` だけの位置のすべてに `type` がある（試験の中の再帰の検査器で確かめる）。
- AC3（R2）：変換と、mock の Claude を使った1回のレビューの前後で、3つの契約 schema のファイルの sha256 が変わらない。
- AC4（R1・R4）：Anthropic の mock が受け取った `--json-schema` の値が、契約 schema を変換した結果と一致する。OpenAI の mock の引数に schema が無い（既存の動作）。
- AC5（R3）：最上位に `anyOf` を持つ（条件でない）契約 schema、または `pattern` と `items` が同じ位置にある schema で exit 64、mock を起動しない。
- AC6（R2）：実物の `validate-review.py` が、`review_status: pass` で P1 の指摘を持つ spec の結果を無効（exit 20）にする。
- AC7（R5）：spec・code の初回のプロンプトに R5a の文、3つの kind の初回のプロンプトに R5b の文がある。
- AC8（R6・R12）：packet の `documents`、campaign の `authority_paths`、`--authority` のどれかに無いファイルがあるとき、`--spec-dir` が無いディレクトリのとき、`--packet`・`--campaign`・`--response-note` のファイルが無いとき、それぞれ exit 64、エラーにそのパスがあり、mock を起動せず、review-dir に `round-*` と `spec-snapshot/` が無く、`latest.meta.json` が変わらない。
- AC9（R7）：campaign が壊れた JSON、または JSON の配列のとき exit 64、mock を起動しない。
- AC10（R8）：spec・code で、文書を取り出せない YAML の packet、複数行の `documents` を持つ YAML の packet、ブロックの形の `authority_paths` を持つ YAML の packet、`documents` が空の JSON の packet で、それぞれ exit 64、エラーに「packet の形式を読めない」旨がある。1行の `{path: ..., role: ...}` の YAML と、`authority_paths: [a, b]` は従来どおり読める。
- AC11（R9）：spec・code で文書が0件、または全件が空白だけのとき exit 64、mock を起動しない。quality-gate で文書が0件でも、今までどおり起動する。
- AC12（R10）：`spec-dock/` があるリポジトリで、`--spec-scope`・`--spec-dir`・packet なしに spec を実行すると、mock の spec-dock が呼ばれず、exit 64（AC11 による）。
- AC13（R11）：`--spec-scope` で、標準エラーに非推奨の警告が出る。mock の spec-dock が実物の `specdock.cli/v2` の形（`data.result.scope.path`）を返すと解決できて exit 0。`scope show` が失敗する mock では exit 64、エラーにコマンドと終了コードがある。
- AC14（R13）：packet の `sha256` が実物と違うとき、今までどおり exit 20。
- AC15（R14・R15）：`review-response.md` がある review-dir で `--with-prior` の初回、または `--resume` のとき、標準エラーに `auto` とそのパスの行が出て、meta の `response_note.source` が `auto`。`--no-response-note` ではプロンプトにメモの本文が無く、meta の `response_note` が `null`。`--response-note` と `--no-response-note` の同時指定で exit 2。
- AC16（R16・R17）：`review-run --version` が 0.1.3。README に、自動解決が無いこと、`--spec-scope` の非推奨、spec・code で仕様書が必須なこと、`.check.json` の名前がある。
- AC17（回帰）：`uvx pytest -q -rs tests` が全件合格し、実物の契約を使う試験が skip されていない。`ruff check src tests` が0件。
- AC18（実機）：リリースの前に、3つの kind の変換した schema で `claude -p --json-schema` が `is_error: false` と `structured_output` を返し、`review-run run --kind spec`（Anthropic の経路）がこの仕様書一式に対して exit 0 か 10 で終わる。結果を `report.md` に記録する。

## 制約・前提
- 依存を足さない（`dependencies = []` のまま。PyYAML を入れない）。
- 契約のファイル（`~/.agents/libexec/review-contracts/`）を変えない。試験は実物を読むだけ。
- 0.1.3 の packet の読み取りは正規表現のまま。YAML の本格的な読み取りは入れず、「読めなかったら失敗する」ことだけを保証する（fix-plan の警告の節）。
- 前提（確かめた事実）：quality-gate の契約 schema は最上位に組み合わせを持たず、今の経路で通っている。spec・code の schema の条件の規則は、最上位の `allOf` と `$defs/finding` の `allOf`（`if`/`then`）にある（2026-12-08、手元で `schemas/*.json` を読んで確認）。`validate-review.py` は schema の違反を exit 20 で返す。
- 前提（仮定）：Claude Code の strict の型の検査と API の制限は、2026-12-08 の実機確認から変わっていない。AC18 で確かめる。

## 決定事項
- D1：推奨案（fix-plan）の採用。0.1.3 は修正1・修正2・修正4と、SpecDock の自動解決の既定の停止。決めた人：本人。日付：2026-12-08。根拠：統括の依頼書（本人の発言「推奨案を採用します。/coordinate で修正してください。」）。
- D2：仕様書の無いコードレビューは認めない（spec・code・quality-gate のすべてで非空の仕様書が必須）。0.1.3 では spec・code で0件なら exit 64 までを入れる。決めた人：本人。日付：2026-12-08。根拠：統括の依頼書。
- D3：0.2.0 の内容（JSON の packet、`pin`、固定と記録、周辺の安全性、skill の切り替え）には手を出さない。決めた人：統括。日付：2026-12-08。根拠：依頼書。
- D4：保証レベル `standard`、merge は `owner`（本人のマージの許可は出ていない）。決めた人：統括。日付：2026-12-08。根拠：依頼書。
- D5：自動解決は「既定で止める」を、0.1.3 では「行わない（有効にする手段も足さない）」と具体化する。0.2.0 で SpecDock への依存ごと消すので、有効にする新しい引数を足すと、足してすぐ消すことになるため。決めた人：仕様担当（統括の委任の範囲）。日付：2026-12-08。
- D6：`--spec-scope` は非推奨の警告を出したうえで、`data.result.scope.path` を読めるように直す（原因1の直し方）。理由：警告を出す引数が必ず失敗するのでは、移行の期間に使えるものが無く、直しは探す位置を1つ足すだけで済む。解決できないときの終了コードは 64（入力の誤り。fix-plan の終了コードの判断と同じ考え方）。決めた人：仕様担当（統括の委任の範囲）。日付：2026-12-08。
- D7：R5b（出力のしかた）は、kind ごとのプロンプトではなく、全 kind の共通の `common-role.md` に書く。理由：N4 は quality-gate の試用で起きた。決めた人：仕様担当。日付：2026-12-08。
- D8：R8 の packet の検査、R9 の件数の検査は spec・code だけに適用する。quality-gate の文書は campaign の `authority_paths` が正本で、packet に文書を書かない使い方が正しいため。決めた人：仕様担当。日付：2026-12-08。
- D9：`--response-note` で明示したファイルが無いときは exit 64（R6）。今は黙って無視している。決めた人：仕様担当（fix-plan の「明示された文書が無いなら失敗」の適用）。日付：2026-12-08。

## 未決事項
- U1：N2（`review.validate.json` を求めた利用側の手順の修正）は `~/.agents/` の skill の変更で、この作業の範囲外。持ち主：統括（本人）。扱い：0.2.0 の skill の切り替え（U2）か、別の作業で直す。
- U2：quality-gate での仕様書の必須化（D2 の残り）。持ち主：統括。扱い：0.2.0（U2）で入れる。
- U3：D5・D6・D9 は仕様担当の判断。統括が異なる判断をするときは、仕様を直して再レビューする。
