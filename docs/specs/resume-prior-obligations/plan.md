---
種別: 実装計画書
ID: "resume-prior-obligations"
タイトル: "最終品質ゲートの再レビューで、検査が数える「前回の義務」をどの経路でもレビュアーに渡す"
状態: "draft"
最終更新: "2026-12-12"
依存: ["requirement.md", "design.md"]
---

# 最終品質ゲートの再レビューで、検査が数える「前回の義務」をどの経路でもレビュアーに渡す — 実装計画

保証レベルは要件定義書（`requirement.md`）に書く（`standard`）。関門の既定はその保証レベルで決まる。

## 順序・依存
- ブランチ: `chemitaro/resume-prior-obligations`（基準 `main` `365fba41463f4eac1cc97c960520175c36192b0b`）。1つの単位で、PR を1つ作る。
- 外部の依存: 単位1（`~/.agents` の `chemitaro/prior-obligations-mode`）の `validate-review.py --kind prior-obligations`。単位1のマージの前は、その worktree の契約のディレクトリ `/Volumes/990p2t/workspace/worktrees/orca/.agents/prior-obligations-mode/libexec/review-contracts`（以下 `<unit1-contracts>`）を使う。マージの順は単位1が先。単位2の PR は、単位1が `~/.agents` の main に入るまでマージしない。
- S0 → S1 → … → S9 の直列。各ステップは TDD（`$tdd`。先に失敗するテストを書き、Red を確かめてから Green）。並行しない。
- 依存の理由: S1（契約の呼び出し）と S3（欄の文字列）が S4（実行への組み込み）の前提。S4 の `PriorContext` が S5（検査の写し）・S6（止める）・S7（明示のセッションID）の前提。S8（本物の契約の結合）は S4〜S7 の後。S9（文書と版）は最後。
- fake の契約（`make_fake_contracts()`）は S1 で `--kind prior-obligations` に答える形に広げる（design.md「検証の方法」）。今の fake は全モードで `{"ok": true}` を返すため、そのままでは S4 以降の quality-gate の既存のテストが「契約の形でない」（64）で落ちる。既存のテストの期待は、この要件で意図して変える箇所（quality-gate のプロンプトに欄が増える、meta に `prior_obligations` が増える）の他は変えない。
- 実の API キー・実のレビュアーは使わない。レビュアーはすべて mock。本物の契約は S0・S8 と関門の結合テストで使う。

## 実装step
1つのステップは観測できる振る舞いを1つだけ持つ。テストのコマンドは `uvx pytest -q tests`（全件）と、ステップの中では `uvx pytest -q tests -k <名前>`。テストのファイル名・関数名は実装担当が決め、下の `-k` の名前に当たるようにする。

| ID | 振る舞い | 受け入れ条件 | seam・観測 | 検証 | 完了条件 | レビューの区切り |
|---|---|---|---|---|---|---|
| S0 | 基準と単位1の契約を確かめる（振る舞いの変更なし） | （前提、AC13 の基準） | 基準のテストの結果、`<unit1-contracts>/validate-review.py --help` | `uvx pytest -q tests && ruff check src tests && node --test tests/pi_extensions/`、`python3 <unit1-contracts>/validate-review.py --help`、`git -C /Volumes/990p2t/workspace/worktrees/orca/.agents/prior-obligations-mode log -1 --format=%H` | 基準（pytest 173件・ruff 合格・node 9件。仕様作成のときの `365fba4` での実測）と一致し、`--help` の `--kind` に `prior-obligations` があり、単位1のコミットを report.md の実装の記録に書いた。食い違い（単位1にモードがない、基準が違う）があれば止まり、依頼元に返す | いいえ |
| S1 | `fetch_prior_obligations()` が単位1のモードを呼び、0 なら一覧をそのまま返し、20・64・それ以外・壊れた出力・形の違い・スクリプトなしを `PriorObligationsError`（20 か 64）にする。fake の契約を `--kind prior-obligations` に答える形に広げる | AC5（(b)(c)(d) の分類）、AC1 の引数 | `contracts.py` の単体テスト。テストの中で書く小さな `validate-review.py` の実行ファイル（終了コードと標準出力を切り替え、引数を記録） | `uvx pytest -q tests -k fetch_prior_obligations` → `uvx pytest -q tests` | 0（4種類の一覧・`[]`）、20（`errors` の引き継ぎ。`errors` が配列でない・文字列でない要素を含む場合も）、64、2、1行でない、`valid` が偽、要素のキーが多い・少ない、`kind` が4つ以外、スクリプトなし、起動の `OSError`、標準出力に正しくない UTF-8 のバイト（`value` の中を含む）、のすべてで design の分類どおり。引数が `--kind prior-obligations --campaign --prior --expected-sha` | いいえ |
| S2 | `run_validate_review()` が quality-gate で前回のファイルがないとき `--prior` を外さず 20 を返す | AC11 | `contracts.py` の単体テスト、fake の契約の記録 | `uvx pytest -q tests -k validate_review_prior` → `uvx pytest -q tests` | 前回のパスが存在しないとき 20 で契約を呼ばない。存在するとき `--prior` が付く。spec・code は今のまま | いいえ |
| S3 | `extract_prior_summary()` が `next_obligations` を読まず、`re-review-*.md` から `next_obligations` の語を外し、`render_prior_obligations()` が固定の見出しと規則と、一覧と参照の2つの JSON のフェンスを返す | AC9、AC4（欄の文字列） | `runner.py` の単体テスト、テンプレートのファイル | `uvx pytest -q tests -k 'prior_summary or render_prior_obligations or rereview_template'` → `uvx pytest -q tests` | `next_obligations` を持つ JSON で返り値にその中身がない。テンプレートに `next_obligations` がない。`render_prior_obligations([], {})` と4種類の一覧・参照で、見出しの後の最初のフェンスと小見出しの後のフェンスを `json.loads` した値が入力と等しく、規則の文（同じ順序・`still_open` は残す・`[]`）がある。日本語・改行の値がそのまま戻る | いいえ |
| S4 | quality-gate の実行で、候補のループの前に前回の結果とキャンペーンを写して義務を1回取り、全経路のすべての試行のプロンプトに同じ欄（一覧と、前回の結果の該当の指摘・観点の参照）を入れ、meta に `prior_obligations` を書く。spec・code は入れない | AC1・AC3・AC4・AC10・AC12（fake の契約） | mock の claude・codex・pi の記録のプロンプト、fake の契約の記録、meta | `uvx pytest -q tests -k prior_obligations_route` → `uvx pytest -q tests` | 下の「経路の表」の全行で、欄の配列が fake の固定の4種類の一覧と等しく、参照が前回の結果の該当の指摘・観点のオブジェクトと等しく（どちらもない新しいセッションを含む）、1回の実行の試行どうしで欄が同じ。`prior-obligations` の呼び出しが1回でレビュアーより前。初回は呼び出しなしで欄が `[]`・参照が `{}`・meta の `prior_obligations` が `null`・検査に `--prior` なし。前回あり・義務0件は、呼び出し1回、欄が `[]`、meta の `prior_obligations` あり、検査に `--prior` あり（初回と区別する）。spec・code の `--resume`・`--with-prior` で欄も呼び出しもない。meta の `prior_obligations` が design の形 | いいえ |
| S5 | 最後の検査と、新しいセッションの引き継ぎの前回の P0・P1 の本文が、取得に使ったのと同じ写し（キャンペーン・前回の結果）を使う | AC7・AC11 | mock の claude が実行中に元の前回の結果とキャンペーンを書き換えるモード、fake の契約の記録（`--campaign`・`--prior` の内容の SHA-256） | `uvx pytest -q tests -k prior_snapshot` → `uvx pytest -q tests` | 検査の `--prior`・`--campaign` の SHA-256 が取得のときのものと等しく書き換え前の内容のもの、meta の `prior_obligations.sha256` も書き換え前。前回の結果だけ・キャンペーンだけを書き換える2つの場合を両方確かめる。再開の1試行目の中で前回の結果を書き換えてから失敗させ、2試行目（新しいセッション）のプロンプトの引き継ぎの本文が書き換え前のものであることも確かめる。写しの一時ディレクトリが実行の後に残らない（正常・失敗の両方） | いいえ |
| S6 | quality-gate で前回があるはずなのに読めない・義務を取れないとき、レビュアーを起動せずに止める | AC5 | fake の契約の切り替え（`errors` の壊れた出力を含む）、途中で切れた JSON・配列・壊れたシンボリックリンクの `latest.meta.json`、中身が `{}` の `latest.meta.json`、`output_path` のない・数値の meta、写しの作成の `OSError`（一時ディレクトリの作成を失敗させる）、消した前回のファイル、`validate-review.py` を消した契約、`--no-validate` | `uvx pytest -q tests -k prior_obligations_unavailable` → `uvx pytest -q tests` | (a)(b)(e)(f) で 20（`{}` の `latest.meta.json` は (a) で 20）、(c)(d) で 64、標準出力に `error`、mock のレビュアーの記録なし、`latest.meta.json` のバイト列が不変、`round-*`・`failed-runs` なし、写しの一時ディレクトリが残らない。`--no-validate` でも同じく止まる | いいえ |
| S7 | quality-gate の `--resume <セッションID>` で、meta が見つからない・`validation_exit_code` が整数の 0・10 でないとき exit 64 で止め、有効な回ならその回の結果から義務を取る | AC6 | `--provider anthropic --resume <ID>`、round の meta の `validation_exit_code` を 20・`null`・`false`・キーなし・0・10 にした review-dir、明示のセッションの回が最新の回と違う review-dir、`latest.meta.json` がなく round の meta だけある review-dir、同じセッション S の round 1（10、`latest.meta.json`）と round 2（S の再開で 20）がある review-dir、`latest.meta.json` が別のセッションで、S の round 1（10）と round 2（20）がある review-dir、fake の契約の記録 | `uvx pytest -q tests -k quality_gate_explicit_resume` → `uvx pytest -q tests` | 見つからない・20・`null`・`false`・キーなしで 64 と記録なし。S の round 1 が `latest.meta.json` のときは round 1 の結果で進み、`latest.meta.json` が別のセッションのときは round 2（20）が先に一致して 64（round 1 へ探し直さない）。0・10 の回で（最新の回と違っても、`latest.meta.json` がなくても）初回にせず、取得と検査の `--prior` の SHA-256 がその回の結果のもの。spec の既存の `sess-explicit-999` のテストが通る | いいえ |
| S8 | 本物の契約（単位1）との結合: プロンプトの欄だけから処置を作る mock のレビュアーで、review-run の終了コードが契約の判定と一致する | AC2・AC8 | 本物の `validate-review.py`（`REVIEW_CONTRACT_DIR=<unit1-contracts>`）、実の Git のリポジトリと `check_campaign()` を通るキャンペーン、スキーマに合う前回・今回の結果、mock の claude の「欄から処置を作る」モード | `REVIEW_CONTRACT_DIR=<unit1-contracts> REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract` → `uvx pytest -q tests` | 下の「本物の契約の表」の全行が期待の終了コード。AC2 の配列の一致。契約が対応していないとき、環境変数ありで失敗・なしで skip。Red は、`git archive` で取った S7 のコミットの一時コピーで `build_prompt()` の欄を外すと、`closed`・`still_open` の行が 20 になることで確かめる | いいえ |
| S9 | 文書・CLI の説明・版を変更に合わせる | AC13（と R7 の言葉） | README、`review-run run --help`、`review-run --version`、wheel の中身 | `uvx pytest -q tests -k 'release_version or with_prior_help'`、関門の `test_commands` の全件 | README の再レビューの節に design の内容（全経路で渡す、止める条件と終了コード、明示のセッションIDの条件、単位1を入れた契約が要ること）。`--with-prior` の help・EPILOG に `obligations` の誤った言葉がない。版が 0.3.1。wheel に `review_run/prompts/prior-obligations.md` が入る | いいえ |

### 経路の表（S4。fake の契約の一覧は4種類の固定値）

| 経路 | Claude | Codex | pi |
|---|---|---|---|
| `--resume`（同じ経路で再開できる） | 必須 | 必須 | 必須（`api_backend = "pi"`、セッションのファイルあり） |
| `--with-prior`（新しいセッション） | 必須 | 必須 | 必須 |
| `--resume` も `--with-prior` もない新しいセッション（`latest.meta.json` あり） | 必須 | 必須 | 必須 |
| provider の間のフォールバック（`--provider auto`。Anthropic の候補がすべて失敗して OpenAI の候補で成功する） | 必須（Claude → Codex の2候補の欄が同じ） | （左と同じテスト） | — |
| 再開に失敗して同じ候補の新しいセッションに落ちる（`resume` の試行が失敗し、同じ候補で `fresh` を再試行する2試行。両試行の欄が同じ） | 必須（`resume-stale`） | 必須 | 必須（既存の `test_pi_resume_failure_retries_once_with_fresh_handoff` と同じ組み立て。セッションのファイルはあり、`resume` の起動が失敗する） |
| pi のセッションのファイルがなく、最初から新しいセッションで起動する（1試行） | — | — | 必須 |
| 課金枠の切り替え（API の枠が `quota_exhausted` → サブスクリプション） | 必須 | 必須 | pi → 公式 CLI（Claude か Codex） |
| API の枠の `circuit_open` でサブスクリプションへ | 必須 | — | — |
| `--resume <セッションID>`（有効な回） | 必須 | — | — |
| 初回（前回なし） | 必須（欄 `[]`、呼び出しなし） | — | — |

### 本物の契約の表（S8）

| 前回の義務 | mock のレビュアーの出力 | review-run の終了コード |
|---|---|---|
| 4種類（P2・P3 の指摘と `complete` の観点も混ぜる） | 欄のとおり全件 `closed`、項目を今回から外し、ブロッカーなし | 0 |
| 4種類 | 欄のとおり全件 `still_open`、項目を今回に残す | 10 |
| 4種類 | 処置が空 | 20（`latest.meta.json` 不変） |
| 4種類 | 1件欠ける | 20（同上） |
| 4種類 | 順序の入れ替え | 20（同上） |
| 0件（前回が `pass`、P2・P3 だけ） | `[]` | 0 |
| 1件以上、再開の経路（Claude の `--resume`） | 欄のとおり全件 `closed` | 0 |
| 1件以上、`--resume` も `--with-prior` もない新しいセッション | 欄（一覧と参照）のとおり全件 `closed` | 0 |

## 関門
- 保証レベル: `standard`
- 区切り: なし（`standard` の既定。S9 の後、最終品質ゲートへそのまま進む）
- 最終品質ゲートの範囲: 開始のコミット（S0 の時点の `HEAD`。仕様書の合格の記録のコミット）から S9 まで。`docs/specs/resume-prior-obligations/` は根拠として含め、変更の対象としては扱わない
- 最終品質ゲートで足す観点: `test-adequacy`（経路の表と本物の契約の表の網羅、mock が検査を素通りさせていないこと）、`compatibility-regression`（spec・code の再レビュー、終了コード、meta、`--no-validate`・`--output` の互換）
- test_commands（順に。`<contracts>` は、単位1のマージの前は `<unit1-contracts>`、マージの後は `~/.agents/libexec/review-contracts`（`~/.agents` の main を単位1の入ったコミットにしてから））:
  1. `uvx pytest -q tests`
  2. `REVIEW_CONTRACT_DIR=<contracts> REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract`（本物の契約の結合テスト。skip が0件であること）
  3. `ruff check src tests`
  4. `node --test tests/pi_extensions/`
  5. `uv build --wheel --out-dir .workbench/build`（wheel に `review_run/prompts/prior-obligations.md` が入ることを Python の `zipfile` で確かめる）
- record_paths: `docs/specs/resume-prior-obligations/report.md`
- second_opinion: `none`
- gemini_share: `none`（理由: 依頼書が `none` を指定した。加えて、この作業の検証は別のリポジトリ（`~/.agents`）の未マージの worktree の契約を読み、その全体と履歴に秘密・個人情報がないことを確かめていないため、`specify` の手順4の条件(1)を満たすと言えない）
- merge: `owner`（`standard` の既定。依頼書の受け入れ条件。`merge_permission` は書かない。本人の review-run の PR のマージの許可（2026-12-08）があっても、この単位は依頼書が `owner` を指定した）

## モデルと推論
方針（`~/.agents/libexec/model-effort/policy.md`、2026-12-12 に確認。§2 の GPT の行は同日 GPT-6.3 Astra に更新済み）で選ぶ。既定値は使わない。
- 仕様化（記録）: Opus 5.5（`claude-opus-5-5`）/ 推論レベルは起動した側が起動のときに指定した値（このセッションからは見えない。方針§2 の `standard` の仕様作成は medium）。起動した側: 統括役（依頼書 task_938610b57275、Phase A）
- 実装担当: impl claude Opus 5.5（`claude-opus-5-5`）/ medium（理由: 依頼書が「実装担当を1つのセッションにまとめ、値は policy.md §3 から選ぶ」と指定した。§3「仕様が決まった通常の実装・修正」の行。Python の小さな修正と mock のテストで、ロジック・数学の中心のステップはない）
- ステップの担当: S0〜S9 → impl（1つのセッション。仕様化のセッションは実装しない）
- spec-reviewer: openai GPT-6.2 Astra（`gpt-6.2-astra`）/ high（方針§2 の `standard` の `spec-reviewer` の行は GPT-6.3 Astra / high。2026-12-12 に `gpt-6.3-astra` が Codex の ChatGPT アカウントで「not supported」と拒まれ、API の枠も使用上限で失敗したため、方針§1 の規則5で同じ役割の1つ前の世代の値に置き換えた。`standard` なので2人目なし。Gemini のレーンは `gemini_share: none` のため送らない）、code-reviewer: なし（区切りなし）、quality-gate-reviewer: anthropic Opus 5.5 / medium（方針§2 の `standard` の行。2人目: なし）

## 検証
- 開始時の基準: S0 で関門の 1・3・4 を流し、仕様作成のときの実測（`365fba4` で pytest 173件合格、ruff 合格、node 9件合格）と比べて report.md に書く。
- 各ステップ: そのステップの `-k` のテストで Red → Green の後、`uvx pytest -q tests` 全件と `ruff check src tests`。
- mock の claude・codex・pi は今のまま、プロンプト全体（`prompt_full`）を記録する。欄の取り出しは、見出し `## 前回の義務（prior_obligations）` の後の最初の ```` ```json ```` のフェンス（一覧）と、小見出し `### 前回の結果の該当項目（参照）` の後のフェンス（参照）をそれぞれ `json.loads` して返す補助関数を1つテストに置き、S3・S4・S8 で使う。
- レビュアーが起動されないことは、mock の記録のファイルがない（または行が増えない）ことで確かめる。
- 回帰: provider・billing・フォールバック・circuit・resume・`--output` の衝突・digest・packet 版2・`pin`・Pi の既存のテストが、quality-gate のプロンプトの欄と meta の `prior_obligations` の追加の他は変わらずに通る。

## マージの後の手順
単位2の PR を本人がマージした後に、統括役（または統括役が指名した担当）が行う。
1. `~/.agents` の main に単位1が入っていることを確かめる（`python3 ~/.agents/libexec/review-contracts/validate-review.py --help` の `--kind` に `prior-obligations`）。
2. `uv tool install --reinstall git+https://github.com/chemitaro/review-run.git` で入れ直し、`review-run --version` が 0.3.1 であることを確かめる。
3. 本物の契約で再開の再レビューを流す。流す前に、その review-dir の `latest.meta.json` の `output_path` と、その結果を `validate-review.py --kind prior-obligations` に通した一覧を記録する（成功すると `latest.meta.json` が更新されるので、比べる相手は流す前の回）: この単位の Phase C の最終品質ゲートの review-dir（前回の結果と `latest.meta.json` があるもの）で、同じキャンペーンと `--resume` で `review-run run --kind quality-gate` を流す（`--billing` を付けない）。確かめること: 要約と meta の `resumed` が `true`（同じセッションの再開。白紙のセッションに切り替わった実行は成立に数えず、その結果と `fallback_reason` を記録し、再開できる状態で1回だけ流し直す。流し直す前に、その時点の `latest.meta.json` で上の記録を取り直す。再開の実行は最大2回。2回とも白紙なら統括役に返す）、exit が 20 でない（0 か 10）、`round-<n>.meta.json` の `prior_obligations.source_path` が流す前に記録した `output_path`、`obligation_ids` が流す前に記録した一覧の ID と等しい、`round-<n>.check.json` が `valid: true`。結果のパスと終了コードを report.md の記録に書く（record-only のコミット、または統括役の記録）。
   - Phase C の前回の結果の義務が0件（合格の回）だと、この確認は元の障害（義務の残る同じセッションの再開）を観測しない。そのときは、義務0件での再開の確認として記録し、義務の残る再開は S8 の本物の契約の結合テスト（「1件以上、再開の経路」の行）で確かめたことを併記する。加えて、マージの後に最初に起きる「義務が1件以上の前回からの `--resume` の最終品質ゲート」で、統括役が `resumed: true`・`obligation_ids` の一致・exit が 20 でないことを確かめて記録する（実地の確認を閉じる条件）。義務を作るために結果を手で作ったり書き換えたりしない。
4. 3 で 20 になったら、統括役に返す（自動のやり直しはしない）。添える証拠: レビュアーが起動した後の 20 なら `round-<n>.check.json` の `errors`（と `round-<n>.meta.json`）、起動の前に止まった 20・64（R5・R6。round のファイルを作らない）なら review-run の標準出力の JSON（`error`・`errors`）と終了コード。

## rollback
- マージの前: ブランチを捨てるだけ。
- マージの後に問題が出たとき: `uv tool install --reinstall "review-run @ git+https://github.com/chemitaro/review-run.git@365fba41463f4eac1cc97c960520175c36192b0b"` で 0.3.0 に戻す。0.3.1 の meta の `prior_obligations` の欄は 0.3.0 では読まれず無害。単位1の契約は 0.3.0 からは呼ばれないので戻す必要はない。
- 前へ進めて直す場合: 0.3.2 の PR を出す。

## exit / handoff
- 完了: S0〜S9 のコミット、最終品質ゲートの合格（関門の test_commands の 2 は skip 0件）、PR。マージは本人（`owner`）。マージの後の手順は統括役。
- 残るリスク: 単位1のモードの出力の形が、単位1の実装で設計から変わると、S1 の形の検査が 64 で止める（緩い方へは倒れない）。その場合は単位1の設計（契約の節）に合わせるか、仕様の変更を依頼元に返す。範囲外として残した P1 → P2 の扱い・自動のやり直しは、要件のスコープのとおり。
