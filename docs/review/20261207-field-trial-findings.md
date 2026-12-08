# 実運用での試用で見つかった問題点と良い点（2026-12-07）

- 対象: `review-run 0.1.0`（このrepositoryの `c1188be`。uv tool で導入したもの）
- 試用: 統括役のエージェント（Claude Code、Opus 5.5）が、実際の開発作業の仕様レビューと最終品質ゲートで使った。
- 状態: 観察した事実と、その評価を分けて書く。修正はまだしていない。後で担当者が直すための材料。

## 問題点

### P1. Anthropic の経路が、どの種類のレビューでも必ず失敗する（重大）

- **事実（再現した）**: `runner.py` の `_invoke_anthropic` は、契約の schema ファイル（`schemas/<kind>.schema.json`）の全文を `claude -p --json-schema` に渡す。契約の schema は先頭に `"$schema": "https://json-schema.org/draft/2020-12/schema"` を持ち、Claude Code の CLI はこれを拒んで exit 1 になる。

  ```text
  Error: --json-schema is not a valid JSON Schema: no schema with key or ref "https://json-schema.org/draft/2020-12/schema"
  ```

  `quality-gate.schema.json` で、`claude -p --model haiku --output-format json --json-schema "$(cat …)"` に小さな依頼を送って再現した。spec・code・quality-gate の3つの schema は、どれも同じ `$schema` を持つ。
- **事実（直し方を確かめた）**: 同じ schema から `$schema` の1項だけを除いて渡すと、exit 0 になり、`structured_output` に schema どおりの object が返った。
- **直す案**: `execute_review` で `schema_text` を作るとき（`runner.py` 458行付近）、JSON として読み、`$schema`（必要なら `$id` も）を除いてから渡す。試験は、契約の実物の schema を使い、渡す文字列に `$schema` がないことを確かめる形にする。
- **影響**: `provider auto` の実行は、Anthropic の経路が毎回失敗して OpenAI の経路に移る。次の P2・P3 と組み合わさり、意図しないモデルでレビューするか、機械的な失敗（exit 20）で終わる。

### P2. `--model` が provider を問わず両方の経路に同じ値で渡る

- **事実（コードを読んだ）**: `_invoke_anthropic` と `_invoke_openai` は、どちらも `model = cfg.model or <既定>` で、同じ `cfg.model` を使う。
- **事実（実運用で起きた）**: `--model claude-opus-5-5` を付けて実行すると、Anthropic の経路が P1 で失敗し、OpenAI の経路に移ったとき Codex に `claude-opus-5-5` が渡って失敗した。exit 20 になり、利用者は手作業のレビュー（サブエージェント）に切り替えた。
- **直す案**: モデルを provider ごとに分ける（例: `--anthropic-model` と `--openai-model`。config.toml にも provider ごとの既定を置く）。または、`--model` の値で provider を決め、その provider だけで実行して、ほかの provider へフォールバックしない。

### P3. OpenAI の経路の既定のモデルが固定で、利用者の方針で変えられない

- **事実（コードを読んだ）**: `--model` がないときの OpenAI の経路の既定は、コードに固定した `gpt-6.2-astra`（`runner.py` 354行）。config.toml で provider ごとの既定のモデルを指定する方法がない。
- **影響**: 利用者がそのモデルを使わない方針でも、P1 で Anthropic の経路が失敗するため、`--model` を付けない実行は、毎回このモデルにフォールバックする。結果にはモデル名が残るが、気づかなければ方針に反したレビューが合格の証拠として使われうる。
- **直す案**: provider ごとの既定のモデルを config.toml に移し、未設定なら実行を止めて（exit 64）知らせる。フォールバックで provider を替えたときは、標準エラーと結果の meta に、目立つ形で書く。

### P4. フォールバックしたことが、利用者に見えにくい

- **評価**: P1〜P3 の組み合わせで、利用者は「Claude でレビューした」つもりのまま、別の provider の結果を受け取りうる。provider・billing の段（api_credit か subscription か）・モデルは meta に残るが、標準出力の要約の先頭に、フォールバックしたことと理由を出したほうがよい。
- **直す案**: 試した候補ごとの結果（provider、段、exit、失敗の理由の1行）を、要約と meta の両方に出す。

## 良い点

- `review-run status` を1回実行するだけで、API キーがあるか（値は出さない）と、使いすぎによる遮断の状態が分かる。
- 失敗は exit 20（機械的な失敗）として出て、レビューが不合格だった exit 10 と区別される。利用者はこれをレビューの回数に数えず、別の経路に安全に切り替えられた。
- 合否の判定（schema の検証、SHA の照合）は契約の側（`validate-review.py`）にあり、review-run の外にある。そのため、review-run を使えずに別の経路でレビューしても、合否の基準は同じに保たれた。
- `--resume` を付けないと新しい session で始まる、という既定は分かりやすい。

## review-run の外で同時に見つかったこと（参考）

ここは review-run の不具合ではない。同じ試用で、周りの道具に見つかったもの。

- **レビュー契約の test-lane の検証**: test-lane の manifest の command に余分な項目（例: 再実行の理由の `note`）があると、exit 20 で拒む。環境の準備の漏れで1本だけ同じ SHA で再実行したとき、それを正式に記録する欄がなく、初回の manifest を別のファイルに退避し、手で差し替えて検証を通した。再実行の履歴（`attempts` の配列など）を許す形が要る。
- **統括の定期記録の daemon（pulse）**: 統括の session が替わると、動いている作業者がいても daemon は止まったままになり、自動では起き直らない。
- **PR の CI の監視の道具**: skipped の workflow がある PR で、起動から数秒で「観測できない（exit 2）」として終わる。

## 追記：0.1.2 での再試用（2026-12-07 夜）

- 対象: `review-run 0.1.2`。同じ利用者が、最終品質ゲートの主のレビューを `--kind quality-gate --provider anthropic --billing sub-only --model claude-opus-5-5 --effort high` で1回流した。
- **結果（事実）**: exit 0、約330秒。meta は provider anthropic、billing_tier subscription、指定どおりの model・effort、fallback false。P1〜P4 にあたる問題は起きなかった。API の枠が遮断中（`status` の circuit_open）でも、`--billing sub-only` で避けられた。

### 新しく気づいた点

- **N1. `review-response.md` の自動の取り込みが、レビューの独立性とぶつかりうる。** review-dir の `review-response.md` を response note として自動で渡す。利用者がそのファイルに、同じ回の別のレビュアー（2人目）の結果も書いていたため、主のレビュアーに2人目の結果が見えてしまう恐れがあった。利用者は、該当の節を除いた写しを `--response-note` で明示して避けた。自動で取り込んだときは標準エラーにそのパスを出す、または `--no-response-note` のような無効化の手段があるとよい。
- **N2.** 検証の結果は `review.check.json` に出るが、利用者の手順が別の名（`review.validate.json`）を求めていたため、手で写した。名前を選べる（または規約に合わせる）とよい。

### 良かった点（追加）

- 1つのコマンドで、SHA と worktree の clean の確かめ、レビュー、検証が揃い、subagent を組み立てる手間が減った。
- 最後の要約に provider・billing・model・effort・fallback が出るので、意図どおりのモデルで流れたかをすぐ確かめられた（初回の P4 は改善された）。
- `--output` で結果の置き場を指定でき、利用者の置き場の型に合わせられた。
- subagent の手作業の経路で起きていた、出力 JSON の escape の漏れが起きなかった。

## 追記：0.1.2 での3回目の試用（2026-12-08、軽い文書と設定の変更）

- **結果（事実）**: `--kind quality-gate`、provider anthropic、subscription、effort medium。約52秒で pass（P0〜P3 0、coverage complete）。軽い変更でも、campaign の review_questions に沿った証拠付きの結果が1分弱で得られた。
- **N3. `--spec-scope` の解決に失敗して exit 20。** `--spec-scope <ID>` で SpecDock の `scope show --json` を解決できず、機械的な失敗（exit 20）になった。利用者は `--spec-dir` に仕様の directory を明示して再実行し、通った。SpecDock が canonical モード（仕様は Git の外の symlink の先）のとき、または CLI の出力の形が想定と違うときに起きる可能性がある。失敗の理由（実行したコマンドと終了コード、読めなかった key）を標準エラーに出すとよい。
- **N4. reviewer の summary に、実行の環境についての文が混ざる。** reviewer が「plan mode のため出力ファイルを自分で書かない」という旨を summary に書いた。結果の JSON は review-run が書くので実害はないが、レビューの要約に道具の事情が混ざる。prompt で「出力は標準出力の構造化された結果だけで、ファイルの書き込みは要らない」と明示するとよい。

## 追記：spec・code の種類が必ず失敗する原因の分析（2026-12-08）

`--kind quality-gate` は通るのに、`--kind spec` は2つの経路とも失敗した。原因は2つの独立した不具合で、2つ目は3段に重なっている。

### R1. `--spec-scope` が SpecDock の Scope を解決できない（review-run の不具合）

- **事実（確かめた）**: `spec-dock scope show <ID> --json` は成功し（0.3秒）、ディレクトリは `data.result.scope.path` にある。`spec_loader.py` の `_extract_scope_path` は `data`、`data.result`、`data.scope` の直下の `path` だけを探し、`data.result.scope` の下を見ない。そのため `None` になり、「Could not resolve SpecDock scope」で exit 20。
- **直す案**: `data.result.scope` も探す。SpecDock の JSON の形（`specdock.cli/v2`）を使った試験を足す。`resolve_active_spec_dock_dir` も同じ関数を使うので、自動の解決も同じ理由で失敗している可能性が高い。

### R2. spec と code の契約の schema が、Claude Code の `--json-schema` に通らない（schema と review-run の境目の不具合）

Anthropic の経路は、契約の schema を（`$schema` だけを除いて）そのまま `claude -p --json-schema` に渡す。spec と code の schema は、quality-gate に無い条件付きの規則（最上位の `allOf` と `if`/`then`、`not`/`contains`）を持ち、次の3段で拒まれる。`claude -p --model haiku` で段ごとに再現した。

1. **型の無い `contains`**: `strict mode: missing type "array" for keyword "contains"`（`#/allOf/0/then/properties/findings/not`）。Claude Code の schema の検査は strictTypes で、`not` や `contains` の内側では親の型を引き継がない。
2. 1 を直すと、`contains` の中の `properties`/`required` に型が無い（`missing type "object"`）、`$defs/finding` の `then` の `title` の `pattern` に型が無い（`missing type "string"`）、と続く。
3. 型を全部補うと strict の検査は通るが、今度は API が拒む：`API Error: 400 tools.9.custom.input_schema: input_schema does not support oneOf, allOf, or anyOf at the top level`。最上位の `allOf` は、構造化出力の schema としてそもそも使えない。

- **影響**: `--kind spec` と `--kind code` は Anthropic の経路で毎回失敗する（quality-gate だけが通るのは、最上位に `allOf` が無く、型も揃っているため）。OpenAI の経路が同じ schema を受け付けるかは未確認。
- **直す案**: 契約の schema（合否の正本）と、モデルに渡す出力の形の schema を分ける。review-run は、最上位の `allOf`/`if`/`then`/`not` の条件の規則を外し、各所に `type` を補った「渡す用」の schema を作って渡し、受け取った結果を従来どおり `validate-review.py` で契約の schema の全体に照らして検査する。条件の規則は検査の側で保たれるので、合否の基準は変わらない。試験は、3つの kind の実物の schema を変換したものが、Claude Code の strict 検査と API の制限（最上位の組み合わせの禁止）を満たすことを確かめる形にする。
