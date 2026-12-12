---
種別: 設計書
ID: "resume-prior-obligations"
タイトル: "最終品質ゲートの再レビューで、検査が数える「前回の義務」をどの経路でもレビュアーに渡す"
状態: "draft"
最終更新: "2026-12-12"
依存: ["requirement.md"]
---

# 最終品質ゲートの再レビューで、検査が数える「前回の義務」をどの経路でもレビュアーに渡す — 設計

## 方針
- 「前回の義務」は、セッションの続け方（再開か新しいセッションか）と切り離す。`execute_review()` が候補のループに入る前に、quality-gate なら前回の結果とキャンペーンを1回だけ読んで一時ディレクトリに写し（スナップショット）、単位1のモード（`validate-review.py --kind prior-obligations`）で義務の一覧を取る。結果を `PriorContext` にまとめ、すべての `build_prompt()` の呼び出し（全候補・全試行）と、最後の `run_validate_review()` に同じものを渡す（R1〜R3・R9）。
- `build_prompt()` の中で、2つの責務を分ける。
  - `include_prior_handoff`（今のまま）: 白紙のセッションに前回の指摘の本文と著者回答を渡すか。セッションの種類で変わる。
  - `prior_context`（新規）: 今回の検査が要求する前回の義務。quality-gate では経路によらず必ず欄にする。spec・code では `None` で、欄を作らない（R8）。
- 義務の欄の文は quality-gate 専用のテンプレート `prompts/prior-obligations.md` に置き、一覧は review-run が値を加工せずに JSON の配列として後ろに付ける。続けて、指摘と `incomplete` の観点の義務について、固定した前回の結果の該当オブジェクトを `obligation_id` をキーにした参照の JSON として付ける。参照は一覧の各IDの説明で、一覧を作り直さない（導出は契約だけが持つ）。指摘の本文の引き継ぎがない経路でも、レビュアーが各IDの指す問題を特定できる。共有の `re-review-resume.md`・`re-review-handoff.md` には quality-gate の規則を書かない（R4・R7・R8）。
- 取れないときは `[]` で続けず、レビュアーを起動する前に返す（R5・R6）。「前回があるはず」は quality-gate では `latest.meta.json` の有無（と明示のセッションの meta）で決め、存在するのに読めないときは初回にしない（要件 D10）。止める理由は終了コードで2つに分ける（要件 D8）: `latest.meta.json` が壊れている・前回の結果が読めない・契約が前回を不正とした → 20、契約が対応していない・壊れた出力・`validate-review.py` がない・明示のセッションと前回の対応が確かめられない → 64。

### 採らなかった案
- `include_prior` の条件から `not can_resume` を外すだけ: 再開でも P0・P1 の本文は入るが、`extract_prior_summary()` は義務のIDを作れず（`next_obligations` は出力にない）、ハッシュのIDは渡らない。どちらもない新しいセッションの不整合も残る。
- `validate-review.py` を `importlib` で読み込む、導出の写しを持つ、`round-<n>.check.json` の `next_obligations` を読む: 単位1の設計の「採らなかった案」と同じ理由（import の副作用と内部への結合、検査と食い違う危険、`--no-validate` の回や手で置いた結果で欠ける）。外部の相談の2つともが退けた。
- どちらもない新しいセッションで検査の `--prior` を外す: 利用者が意図せず義務の追跡を回避できる（ChatGPT 5.6節）。要件 D5。
- 前回の結果の固定に、元のファイルの SHA-256 を取り、検査の前に読み直して比べる: 比べた後から検査が読むまでの間の変化を防げない。写しを両方に渡すほうが「同じ内容」を構造で保証する。
- 写しを `review_dir` に残す（`round-<n>.prior.json` など）: 出力のファイルの規則（`--output` の衝突の検査、`.workbench` の許された変化の一覧）を増やす。監査には meta の `prior_obligations`（元のパスと SHA-256 と ID の並び）で足りる。
- 検査が 20 のときの自動のやり直し・欠けた処置の自動の補完: 範囲外（要件のスコープ）。

## 構成と責務

| ファイル | 責務 |
|---|---|
| `src/review_run/contracts.py` | `PriorObligationsError` と `fetch_prior_obligations()` を足す（単位1のモードの呼び出しと出力の形の検査）。`run_validate_review()` は quality-gate で前回のパスが渡され、それがファイルでないとき、`--prior` を外さず 20 を返す |
| `src/review_run/runner.py` | `PriorContext` と `prepare_prior_context()` を足す。`execute_review()` で、quality-gate の明示のセッションIDの対応の検査（R6）、前回の結果とキャンペーンの写し、義務の取得を、候補のループの前に1回行う。`build_prompt()` に `prior_context` を渡し、両方の分岐で欄を入れる。検査に写しのパスを渡す。meta に `prior_obligations` を書く。`extract_prior_summary()` から `next_obligations` を外す |
| `src/review_run/prompts/prior-obligations.md`（新規） | quality-gate の「前回の義務」の欄の見出しと規則の文 |
| `src/review_run/prompts/re-review-resume.md`・`re-review-handoff.md` | `next_obligations` の語を外すだけにする（「前回の P0/P1 指摘」と書く）。quality-gate の規則は書かない（全種類で共有するため。規則は `prior-obligations.md` に閉じる） |
| `src/review_run/cli.py` | `--with-prior` の help と EPILOG の `findings/obligations` を、実際に渡すもの（P0/P1 の指摘。quality-gate の前回の義務は経路によらず渡す）に合わせる。引数は増やさない |
| `README.md` | 再レビューの節に、quality-gate の前回の義務の扱い（全経路で渡す、取れなければ止める、明示のセッションIDの条件、単位1を入れた契約が要ること）と終了コードを書く |
| `pyproject.toml`・`src/review_run/__init__.py` | 版を 0.3.1 にする |
| `tests/test_review_run.py`・`tests/test_pi_backend.py` | 後述の「検証の方法」。fake の契約の `validate-review.py` を `--kind prior-obligations` に答える形に広げる |

変えないもの: スキーマ、`validate-review.py`（単位1が持つ）、候補の計画（`plan_attempts()`）、`resolve_resume()`、課金のフォールバックとサーキットブレーカー、`find_session_meta()`、`render_spec_section()`、出力のファイルの規則、`--no-validate` の意味（検査をしない）。

## インターフェース

### `contracts.py`
- `class PriorObligationsError(Exception)`: 属性 `exit_code: int`（20 か 64）、`errors: list[str]`。`str()` は人が読む理由。
- `fetch_prior_obligations(contract_dir: Path, campaign_path: Path, prior_path: Path, expected_sha: str) -> list[dict[str, str]]`
  - `validate-review.py` がなければ `PriorObligationsError(64, ["validate-review.py not found at <path>"])`。初回（前回なし）は取得を呼ばず、今と同じく最後の検査の `run_validate_review()` が 20 を返す。この 64 と 20 の違いは意図したもの（取得はレビュアーの前の「契約が使えない」で、要件 D8 の 64。検査の 20 は今の挙動のまま）。
  - `[sys.executable, <script>, "--kind", "prior-obligations", "--campaign", <campaign_path>, "--prior", <prior_path>, "--expected-sha", <expected_sha>]` を `subprocess.run(capture_output=True, check=False)`（バイト列で受け取る）で1回呼ぶ。標準出力は `bytes.decode("utf-8")`（strict）で復号し、`UnicodeDecodeError` は `PriorObligationsError(64, ["prior-obligations output is not valid UTF-8"])`。置換（`errors="replace"`）は使わない（値が変わったまま一覧を受け取らないため。R4）。標準エラーは診断にだけ使い、`errors="replace"` で復号してよい。`OSError` は `PriorObligationsError(64, ["could not run validate-review.py: ..."])`。
  - 出力の `errors` を引き継ぐときは、配列の文字列の要素だけを使う（配列でない・文字列でない要素は捨てる）。
  - 標準出力を `strip()` し、ちょうど1行の JSON のオブジェクトとして読む。読めなければ `PriorObligationsError(64, ["prior-obligations output is not one JSON line: ..."])`。
  - 終了コード 0: `valid is True`、`kind == "prior-obligations"`、`prior_obligations` が配列で、各要素がちょうど `obligation_id`・`kind`・`value` の3つの文字列のキーを持ち、`kind` が `finding`・`incomplete_perspective`・`unreviewed_area`・`unresolved_item` のどれか、のすべてを満たせば、配列をそのまま（順序と値を変えずに）返す。満たさなければ `PriorObligationsError(64, ["prior-obligations output does not match the contract"])`。
  - 終了コード 20: `PriorObligationsError(20, <出力の errors。なければ ["prior-obligations rejected the prior result"]>)`。
  - それ以外（64 を含む）: `PriorObligationsError(64, ["validate-review.py does not support --kind prior-obligations or failed (exit <n>)", *<出力の errors>])`。古い契約は `--kind` の選択肢の誤りとして 64 で拒むので、ここに入る。
- `run_validate_review(...)`（引数は今のまま）: `kind == "quality-gate"` で `prior_path` が `None` でなく、`prior_path.is_file()` が偽なら、`validate-review.py` を呼ばずに `(20, {"ok": False, "error": f"prior result not found at {prior_path}"}, "")` を返す。ほかは今のまま。

### `runner.py`
- `@dataclass(frozen=True) class PriorContext`:
  - `obligations: list[dict[str, str]]`（0件なら `[]`）
  - `source_path: str | None`（元の前回の結果のパス。前回がなければ `None`）
  - `sha256: str | None`（写した前回の結果のバイト列の SHA-256）
  - `prior_snapshot: Path | None`（写した前回の結果のパス。検査の `--prior` に渡す）
  - `campaign_snapshot: Path`（写したキャンペーンのパス。取得と検査の `--campaign` に渡す）
  - `details: dict[str, dict]`（参照。キーは `finding`・`incomplete_perspective` の義務の `obligation_id`、値は前回の結果の該当オブジェクト。0件なら `{}`）
  - `meta_record() -> dict | None`: 前回があれば `{"source_path", "sha256", "obligation_ids": [各 obligation_id]}`、なければ `None`。
- `prepare_prior_context(cfg, prev_meta, prior_expected: bool, campaign: LoadedInput, expected_sha: str, snapshot_dir: Path) -> PriorContext`
  - `snapshot_dir / "campaign.json"` に `campaign.raw` を書く。
  - `prior_expected` が偽（初回）: `PriorContext(obligations=[], source_path=None, sha256=None, prior_snapshot=None, campaign_snapshot=..., details={})`。単位1のモードを呼ばない。`prev_meta` の中身では決めない。
  - 写しの一時ディレクトリの作成や写しの書き込みの `OSError` は `PriorObligationsError(20, ["could not snapshot prior inputs: ..."])`（R5(f)）。
  - `prior_expected` が真: `output_path` が空でない文字列でない（`prev_meta` が `{}` を含む）、または `Path(output_path).read_bytes()` が `OSError` なら `PriorObligationsError(20, ["prior result is missing or unreadable: <path>"])`。読めたら `snapshot_dir / "prior.json"` に書き、`fetch_prior_obligations(cfg.contract_dir, campaign_snapshot, prior_snapshot, expected_sha)` を呼ぶ。続けて写したバイト列を `json.loads` し、一覧の `finding` の義務は `findings` の中で `id == value` の最初の要素、`incomplete_perspective` の義務は `perspectives` の中で `id == value` の最初の要素を `details[obligation_id]` に入れる。`findings`・`perspectives` が配列でない、要素がオブジェクトでないものは飛ばして探す。読めない・該当がない（契約が通した前回と食い違う）ときは `PriorObligationsError(64, ["prior result does not match the contract's obligations: <obligation_id>"])`。
- `PriorContext` の成立条件（不変条件）: `prior_expected` が真なら、`prior_snapshot`・`source_path`・`sha256` は `None` でなく、取得を1回呼んでいる（義務0件でも）。偽なら3つとも `None` で、取得を呼ばない。義務の一覧が空かどうかから前回の有無を逆算しない。
- `load_meta_strict(path: Path) -> dict | None`: `os.path.lexists(path)` が偽なら `None`。あるのに読めない・JSON でない・オブジェクトでないときは `PriorObligationsError(20, ["latest.meta.json is unreadable: <path>"])`。quality-gate の `latest.meta.json` の読み込みだけに使い、spec・code は今の `load_latest_meta()` のまま。
- `build_prompt(..., prior_context: PriorContext | None = None)`: `prior_context` があれば、`render_prior_obligations(prior_context.obligations, prior_context.details)` を、再開の分岐では `campaign_sections` の後ろ、新しいセッションの分岐では `campaign_sections` と更新パケット・仕様の後、引き継ぎ（handoff）の前に入れる。どちらの分岐でも同じ文字列。さらに、新しいセッションの分岐の引き継ぎ（handoff）で `extract_prior_summary()` に渡すパスは、`prior_context` があり `prior_snapshot` が `None` でなければ `prior_context.prior_snapshot`（写し）にする（R2。元のファイルを読み直さない）。
- `render_prior_obligations(obligations: list[dict[str, str]], details: dict[str, dict]) -> str`: `load_prompt_file("prior-obligations.md")` の後に、空行を挟んで ```` ```json ```` のフェンスで `json.dumps(obligations, ensure_ascii=False, indent=2)`（一覧。見出しの後の最初のフェンス）、続けて固定の小見出し `### 前回の結果の該当項目（参照）` と2つ目のフェンスで `json.dumps(details, ensure_ascii=False, indent=2)` を置く。テンプレートに `.format()` を使わない（JSON の波括弧を壊さない）。
- `extract_prior_summary(prev_result_path)`: `next_obligations` の読み取りと `"Prior obligations:"` の部分を消す。P0・P1 の抽出は今のまま。

### プロンプトの欄（`prompts/prior-obligations.md`）
見出しは機械で探せる固定の1行 `## 前回の義務（prior_obligations）` で始め、続く本文に次の規則を書く。テンプレートの後ろに JSON のフェンスが2つ付く（一覧の配列と、小見出し `### 前回の結果の該当項目（参照）` に続く参照のオブジェクト。`render_prior_obligations()` が付ける）。
- この一覧は、今回の検査（`validate-review.py --kind quality-gate --prior`）が数える前回の義務の正本。セッションの履歴や著者回答より、この一覧で義務を識別する。
- `prior_obligation_dispositions` に、一覧と同じ順序で1件ずつ、`obligation_id` と `kind` を変えずに書く。件数は一覧と同じ。
- `status` は `still_open`・`closed`・`disproved`・`superseded` のどれか。`still_open` なら、その項目（同じIDの指摘、`incomplete` の観点、同じ文字列の `unreviewed_areas`・`unresolved_items`）を今回の結果にも残す。それ以外なら今回の結果に残さない。
- `evidence` には今回の SHA での具体的な根拠を書く。著者の「直した」という主張だけで `closed` にしない。
- 一覧が空（`[]`）なら `prior_obligation_dispositions: []` を返す。
- 後ろの「前回の結果の該当項目（参照）」は、指摘と `incomplete` の観点の義務のIDが指す前回の項目の中身。処置の対象と順序は一覧だけで決める。

### meta（`round-<n>.meta.json`・`latest.meta.json`）
- 新しいキー `prior_obligations`: quality-gate では `PriorContext.meta_record()`（前回がなければ `null`）、spec・code では `null`。ほかのキーは変えない。

### 失敗の要約（標準出力の JSON、レビュアーを起動しない）
- `{"ok": false, "error": "<理由>", "errors": [...]}` と終了コード（20 か 64）。`attempts` は持たない（候補を試していない）。`round-<n>.*`・`failed-runs`・`latest.meta.json` を書かない。

## 状態と処理
`execute_review()` の流れ（変わるところに ★）:
1. `HEAD`・`--expected-sha`・スキーマ・`--output` の検査（今のまま）。
2. `latest_meta` を読み、`--resume <セッションID>` なら `find_session_meta()`（今のまま）。
   - ★ `cfg.kind == "quality-gate"` では `latest_meta` を `load_meta_strict()` で読む。`PriorObligationsError`（存在するのに壊れている）なら exit 20 で返す（レビュアーを起動しない）。`prior_expected = (結果が None でない)` を別に持ち、下流の参照（`prev_meta`・`round` の計算など）には `結果 or {}` を渡す。明示のセッションの meta を見つけたら `prior_expected` を真にし、`prev_meta` をその meta にする（今のまま）。quality-gate では、`find_session_meta()` に最初に読んだ `latest.meta.json` の中身を渡し（引数 `latest: dict | None` を足す。spec・code は今のまま自分で読む）、同じファイルを二度読まない。
   - ★ `cfg.kind == "quality-gate"` で `--resume <セッションID>`（`latest` でない）のとき: `session_meta` が空なら exit 64（`"quality-gate resume session not found in review dir; cannot bind its prior result"`）。`find_session_meta()` が返した1つの meta だけを見て（探し直さない。R6）、`session_meta.get("validation_exit_code")` が `type(code) is int and code in (0, 10)` でなければ exit 64（`"quality-gate resume session has no valid prior result"`）。今の `provider == "auto"` の 64 より先に判定する。spec・code は今のまま。
3. 応答メモ、packet・campaign の読み込み、文書の束縛（今のまま）。
4. ★ quality-gate なら、`tempfile.TemporaryDirectory(prefix="review-run-prior-")` を作り（`execute_review()` のどの `return` でも消えるよう `ExitStack` か `try/finally` で囲む）、`prepare_prior_context(cfg, prev_meta, prior_expected, ...)` を呼ぶ。`PriorObligationsError` なら、その `exit_code` と要約を返す（レビュアーを起動しない）。`--no-validate` でも行う。
5. 出力のディレクトリ、digest、API キー、候補の計画（今のまま）。
6. 候補のループ（今のまま）。★ すべての `build_prompt()` に同じ `prior_context` を渡す（再開・再開の失敗の後の新しいセッション・次の候補・課金枠の切り替えのどれでも）。`include_prior` の式は変えない。
7. 結果と meta を書く。★ `meta_record["prior_obligations"]` を入れる。
8. ★ 検査: quality-gate なら `campaign_path=prior_context.campaign_snapshot`、`prior_path=prior_context.prior_snapshot`（前回がなければ `None`）。spec・code は今のまま（`prior_path` は使われない）。
9. `latest.meta.json` は今と同じく `cfg.validate and exit_code in (0, 10)` のときだけ更新する。

義務の取得は1回の実行で1回だけ。再開に失敗して新しいセッションに落ちても、次の候補に進んでも取り直さない。

キャンペーンを一時ディレクトリに写しても検査は変わらない: 単位1の `check_campaign()` は `campaign["repository"]` と `authority_paths`（コミットの中のパス、または絶対パスと SHA-256）だけで確かめ、キャンペーンのファイルの置き場所を使わない（単位1の worktree の `validate-review.py` 91〜119行で確認）。S8 の本物の契約の結合テストでも確かめる。

## 検証の方法

テストは mock の claude・codex・pi（既存の `make_mock_claude`・`make_mock_codex`・`make_mock_pi`。プロンプト全体を記録のファイルに書く）と、2種類の契約で確かめる。
- fake の契約（`make_fake_contracts()` を広げる）: `--kind prior-obligations` のとき、引数（`--campaign`・`--prior`・`--expected-sha`）と `--campaign`・`--prior` のファイルの SHA-256 を記録のファイルに追記し、テストが置いたファイル（なければ `[]`）の一覧を契約の形で返す。テストが置いた終了コード・壊れた出力に切り替えられる。`--kind quality-gate` のときも引数と `--campaign`・`--prior` の内容の SHA-256 を記録する。
- 本物の契約（単位1を入れた `validate-review.py`）: 契約のディレクトリは `resolve_contract_dir()`（`REVIEW_CONTRACT_DIR`）で決める。`validate-review.py --help` に `prior-obligations` がなければ skip。ただし環境変数 `REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1` のときは skip せず失敗にする（契約がないのに合格に見せない）。テスト名に `real_contract` を含める。

| 受け入れ条件 | seam | 観測 |
|---|---|---|
| AC1 | fake の契約の記録、mock のレビュアーの記録 | `prior-obligations` の呼び出しが1回、レビュアーの最初の呼び出しより前（記録の順序）、`--campaign`・`--prior` が写しのパス、`--expected-sha` が `HEAD` |
| AC2 | 本物の契約。4種類と P2・P3・`complete` の観点、日本語・空白・改行の値を持つ前回の結果。プロンプトの見出し `## 前回の義務（prior_obligations）` の後の最初の JSON のフェンス（一覧）と、小見出し `### 前回の結果の該当項目（参照）` の後のフェンス（参照）を読む | 一覧が、同じ写しを本物の `--kind prior-obligations` に通した `prior_obligations` と等しい。P2・P3・`complete` の観点のIDがない。参照のキーが指摘・観点の義務のIDの集合で、値が前回の結果の該当オブジェクト。どちらもない新しいセッションでも同じ |
| AC3 | fake の契約（一覧は4種類の固定値）、mock の claude・codex・pi、既存の resume・fallback・circuit のテストの組み立て | 各経路の各試行の記録のプロンプトから取り出した配列が固定値と等しく、1回の実行の試行どうしで欄の文字列が同じ。経路の一覧は plan.md の S4 の表 |
| AC4 | fake の契約が `[]`、初回（`latest.meta.json` なし） | 欄があり配列が `[]`、参照が `{}`、規則の「`[]` を返す」の文がある。初回は `prior-obligations` の呼び出しがない |
| AC5 | fake の契約の終了コード・出力の切り替え（`errors` が配列でない・文字列でない要素を含む壊れた出力を含む）、中身が `{}`・`output_path` のない・`output_path` が数値の meta、消した前回のファイル、`validate-review.py` を消した契約、途中で切れた JSON・配列・壊れたシンボリックリンクの `latest.meta.json` | 終了コード（(a)(b)(e)(f) 20、(c)(d) 64）、標準出力の `error`、mock のレビュアーの記録がない、`latest.meta.json` のバイト列が変わらない、`round-*` がない |
| AC6 | `--provider anthropic --resume <ID>` で meta なし、`validation_exit_code` 20・`null`・`false` の round の meta、0 の round の meta | 前の4つで exit 64 と記録なし。最後は fake の記録の `--prior` の SHA-256 がその回の結果と等しい |
| AC7 | mock のレビュアーが、実行中に元の前回の結果とキャンペーンを書き換える（mock の claude の中で、テストが渡したパスへ書く）。再開の1試行目で書き換えてから失敗させ、同じ候補の新しいセッションの2試行目を起こす場合も | fake の記録の `--kind quality-gate` の `--prior`・`--campaign` の内容の SHA-256 が、`--kind prior-obligations` に渡ったものと等しく、書き換え前の内容のもの。meta の `prior_obligations.sha256` も書き換え前。2試行目のプロンプトの引き継ぎの P0・P1 の本文が書き換え前の内容 |
| AC8 | 本物の契約。mock のレビュアーが、プロンプトの欄だけから処置を作るモード（全件 `closed` と項目を外した結果、全件 `still_open` と項目を残した結果、空・1件欠け・順序の入れ替え、0件で `[]`） | `review-run` の終了コード 0・10・20・20・20・0、20 のとき `latest.meta.json` が変わらない |
| AC9 | `extract_prior_summary()` の単体テスト（`next_obligations` を持つ JSON を渡す）、テンプレートのファイル | 返り値に `next_obligations` の中身がない。`re-review-*.md` に `next_obligations` がない |
| AC10 | spec・code の `--resume`・`--with-prior` の実行、fake の契約の記録 | プロンプトに見出し `## 前回の義務` がなく、`prior-obligations` の呼び出しがない。既存の `test_fresh_handoff_includes_only_prior_p0_p1_across_review_kinds` が通る |
| AC11 | `run_validate_review()` の単体テスト、fake の契約の記録 | 前回のパスが存在しないとき 20 で契約を呼ばない。存在するとき `--prior` が付く |
| AC12 | meta のファイル | quality-gate で前回ありなら `source_path`・`sha256`・`obligation_ids`、なしなら `null`、spec・code で `null` |
| AC13 | 計画の `test_commands` | 基準（pytest 173件・ruff・node 9件）に対し、意図して変えた期待の他は通る |

## 要件との対応

| 要件 | 受け入れ条件 | 設計の節 |
|---|---|---|
| R1 | AC1・AC2 | 方針、インターフェース（`fetch_prior_obligations`・`prepare_prior_context`）、状態と処理の4 |
| R2 | AC1・AC7 | 方針、`PriorContext`、状態と処理の4・8 |
| R3 | AC2・AC3 | 方針、`build_prompt`、状態と処理の6 |
| R4 | AC2・AC4 | プロンプトの欄、`render_prior_obligations` |
| R5 | AC5 | 方針、`fetch_prior_obligations`・`prepare_prior_context`・`load_meta_strict`、状態と処理の2・4、失敗の要約 |
| R6 | AC6 | 状態と処理の2 |
| R7 | AC9 | 構成と責務、`extract_prior_summary` |
| R8 | AC10 | 方針、`build_prompt`（`prior_context` は quality-gate だけ） |
| R9 | AC11 | `run_validate_review`、状態と処理の8 |
| R10 | AC7・AC12 | meta |
| R11 | AC8・AC13 | 構成と責務の「変えないもの」、状態と処理の9 |
