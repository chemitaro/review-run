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
