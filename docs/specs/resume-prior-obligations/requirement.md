---
種別: 要件定義書
ID: "resume-prior-obligations"
タイトル: "最終品質ゲートの再レビューで、検査が数える「前回の義務」をどの経路でもレビュアーに渡す"
状態: "draft"
最終更新: "2026-12-12"
---

# 最終品質ゲートの再レビューで、検査が数える「前回の義務」をどの経路でもレビュアーに渡す — 要件定義

## 保証レベル
- **`standard`**（統括役の提案に本人が「修正を実施してください」と応じた。2026-12-12）
- 理由: 最終品質ゲート（`--kind quality-gate`）の合否の入力を変える。失敗すると、(1) 正しいレビューが機械的に無効（exit 20）になりゲートが進まない、(2) 前回の結果を取り違え、別の義務で検査する、(3) 取れなかった義務を0件として扱い、未解決の P0・P1 を追跡から外す、が起こりうる。
- risk factor: 品質ゲートの合否の判定に入る入力、別リポジトリ（`~/.agents` の `review-contracts`）の契約への依存、Claude・Codex・pi と課金枠の切り替えの全経路。
- `strict` にしない理由: 判定そのもの（`validate-review.py` の義務の導出と処置の検査）は変えず、review-run はその入力を組み立てるだけ。誤っても検査が exit 20 で拒む方向に倒れ（緩める方向の変更をしない）、戻すのは `uv tool install --reinstall` で前の版に戻すだけで済む。
- 再評価の条件: 処置の自動の補完・自動のやり直しを足すとき、または検査の規則（`validate-review.py`）を review-run の側で持つときは `strict` に上げる。

## 目的
`review-run run --kind quality-gate` の再レビューで、レビュアーが受け取る「前回の義務」の一覧が、最後の検査（`validate-review.py --kind quality-gate --prior`）が数える一覧と、どの実行経路でも同じになるようにする。これで、レビュアーが義務のIDを知らずに `prior_obligation_dispositions: []` を返して exit 20 になる不具合をなくす。

## 背景
- 観測（`.workbench/consult/evidence/`）: 最終品質ゲートの試行1が P1 を1件出した。試行2を同じセッションの `--resume` で流すと、レビュアーは2回続けて `prior_obligation_dispositions: []` を返し、検査は `prior obligation dispositions do not cover every prior obligation`（exit 20）になった。著者が `review-response.md` に義務のIDを書くと合格した。
- 原因（review-run `365fba4` で確認した事実）:
  1. `runner.py` 941行 `include_prior = not can_resume and ...`: 再開のときは前回の要約を入れない。
  2. `build_prompt()` の再開の分岐（342〜357行）は、義務の一覧も記入の規則も入れない。
  3. 検査には、経路を問わず `prev_meta["output_path"]` を `--prior` として渡す（1056行）。`contracts.py` は quality-gate でファイルがあるときだけ `--prior` を付け、無ければ黙って外す（79〜80行）。
  4. `extract_prior_summary()` は、レビュアーの出力（`round-<n>.json`）にない `next_obligations` を読む（258行）。この欄は検査の要約（`round-<n>.check.json`）にしかなく、スキーマは `additionalProperties: false`。新しいセッションで引き継ぐときも、`incomplete` の観点・`unreviewed_areas`・`unresolved_items` の義務は渡っていない。
  5. `re-review-resume.md` と `re-review-handoff.md` も、存在しない `next_obligations` を書いている。
  6. CLI の既定は新しいセッションで、`--resume` で再開する。`--resume` も `--with-prior` もない新しいセッションでも、`latest.meta.json` があれば検査は `--prior` を付け、プロンプトには前回の情報が何も入らない。
  7. 検査が無効（20）のとき `latest.meta.json` を更新しない（1073行）。
- 義務の導出の正本は `validate-review.py` の `prior_obligations()`（4種類: P0・P1の指摘 `finding:<id>`、`incomplete` の観点 `perspective:<id>`、`unreviewed_area:<sha256の16桁>`、`unresolved_item:<sha256の16桁>`）。ハッシュを含むので、レビュアーが自力で作れない。
- 単位1（`~/.agents` の `prior-obligations-mode`、spec-review 合格 `de12a77`）が、`validate-review.py --kind prior-obligations --campaign --prior --expected-sha` を足す。前回の結果を `--kind quality-gate` と同じ検査に通し、同じ `prior_obligations()` で一覧を返す。この作業（単位2）はそれを呼ぶ。マージの順は単位1が先。
- 外部の相談（`.workbench/consult/chatgpt-answer.md`（Strict、`365fba4` で照合）、`gemini-answer.md`）の推奨は一致している。

## 観測可能な要件
- **R1（義務の一覧の取得）**: `--kind quality-gate` の実行で前回の結果があるとき、review-run はレビュアーを起動する前に、単位1のモード（`validate-review.py --kind prior-obligations`）を1回だけ呼び、前回の義務の一覧を取る。review-run は義務の導出の写しを持たず、`validate-review.py` を import しない。
- **R2（前回の結果の固定）**: 義務の一覧の取得、プロンプトに入れる前回の内容（義務の欄の参照と、引き継ぎ（handoff）の前回の P0・P1 の本文）、最後の検査（`--kind quality-gate --prior`）には、実行の始めに一度だけ読んだ同じ内容の前回の結果とキャンペーンを使う。実行の途中で元のファイルが変わっても、すべてが同じ内容を見る。
- **R3（全経路での提示）**: `--kind quality-gate` では、次のすべての経路で、レビュアーのプロンプトに同じ形の「前回の義務」の欄を入れる: 再開（`--resume`、`--resume <セッションID>`）、`--with-prior` の新しいセッション、どちらもない新しいセッション、再開に失敗して新しいセッションに落ちたとき、課金枠の切り替え（API の枠 → サブスクリプションの枠）、Claude・Codex・pi のどのバックエンドでも。1回の実行の中で、どの候補・どの試行にも同じ一覧を渡す。
- **R4（欄の中身）**: 欄は、取得した一覧を、そのままの順序と値（`obligation_id`・`kind`・`value`。契約の出力のバイト列から1文字も変えない）で1つの JSON 配列として持ち、次の規則を書く: 「`prior_obligation_dispositions` に、一覧と同じ順序で1件ずつ、`obligation_id` と `kind` を変えずに書く」「`status` が `still_open` なら、その項目を今回の結果にも残す。`closed`・`disproved`・`superseded` なら残さない」「`evidence` は今回の SHA での根拠を書く」「0件なら `prior_obligation_dispositions: []`」。前回の結果がない（初回の）quality-gate でも、0件として同じ欄を入れる。
  - 欄は、一覧とは別に「前回の結果の該当項目」の参照を1つの JSON オブジェクトとして添える。キーは `kind` が `finding`・`incomplete_perspective` の義務の `obligation_id`、値は固定した前回の結果の中で `id` が `value` と等しい指摘（`findings` の要素）・観点（`perspectives` の要素）のオブジェクト全体。`unreviewed_area`・`unresolved_item` は `value` が項目の文字列そのものなので参照に入れない。0件なら `{}`。これで、指摘の本文の引き継ぎ（handoff）がない経路（どちらもない新しいセッション）でも、レビュアーは各IDが指す問題を特定できる。参照は義務の一覧を作り直すものではなく、一覧（R1）の各IDの説明だけを持つ。
- **R5（取れないときに止める）**: quality-gate で前回の結果があるはずなのに読めない、または義務の一覧を取れないとき、`[]` として続けず、レビュアーを起動せずに失敗として返す。「あるはず」は、`review_dir` に `latest.meta.json` が存在する（`os.path.lexists` で決め、中身や読めたかどうかでは決めない。壊れたシンボリックリンクも「存在する」）こと、または `--resume <セッションID>` でその meta を見つけたこと。「あるはず」なら、meta の中身が `{}` でも初回にしない。対応する失敗: (e) `latest.meta.json` が存在するのに読めない・JSON のオブジェクトでない（今の `load_meta()` は `{}` を返して初回と区別できないので、quality-gate では区別する）、(a) `prev_meta` に `output_path` がない・空でない文字列でない（中身が `{}` の meta を含む）、またはそのファイルが読めない、(b) 単位1のモードが 20、(c) 単位1のモードが 64・それ以外の終了コード・標準出力が正しい UTF-8 でない・1行の JSON でない・0 なのに `prior_obligations` が契約の形でない（未対応の古い契約を含む）、(d) `validate-review.py` がない・起動できない、(f) 写し（一時ディレクトリ、写しのファイル）を作れない。spec・code の `latest.meta.json` の読み方は変えない。
- **R6（明示のセッションIDと前回の結果の対応）**: `--kind quality-gate` で `--resume <セッションID>` を指定したとき、そのセッションの meta が `review_dir` に見つからない、または見つかった meta の `validation_exit_code` が整数の 0・10 でない（無効・未検査の回、真偽値を含む）なら、レビュアーを起動せずに exit 64 で返す。使う meta は `find_session_meta()` の今の探す順（`latest.meta.json`、次に round の番号の大きい順）で最初に一致した1つだけで、それ以外の回へは探し直さない。したがって: `latest.meta.json` が一致すれば、その回（`latest.meta.json` は有効な回でだけ書かれる）を使って進む（同じセッションの後の回が無効でも、無効な回は `latest.meta.json` にならないので選ばれない）。`latest.meta.json` が一致せず、最初に一致した round の meta が無効・未検査なら、それより前に同じセッションの有効な回があっても止める（安全側）。再開するセッションと検査の前回の結果が別のレビューに由来することを防ぐ。
- **R7（`next_obligations` の除去）**: `extract_prior_summary()` は `next_obligations` を読まない。引き継ぎの文脈として、前回の P0・P1 の指摘の本文だけを持つ。`re-review-resume.md` と `re-review-handoff.md` から `next_obligations` の言葉を除き、存在する欄だけを書く。
- **R8（仕様レビュー・コードレビューへの不混入）**: `--kind spec`・`--kind code` のプロンプトには「前回の義務」の欄と処置の規則を入れず、義務の取得も呼ばない。今の振る舞い（`--resume`・`--with-prior` での P0・P1 の引き継ぎ、検査、終了コード）を変えない。
- **R9（検査の `--prior` の扱い）**: quality-gate の検査は、R2 で固定した前回の結果があれば必ず `--prior` を付ける。`--prior` に渡すはずのファイルがないときに黙って `--prior` を外さない（`contracts.py` の今の挙動をやめ、exit 20 にする）。前回の結果がない初回は今と同じく `--prior` を付けない。
- **R10（記録）**: quality-gate の `round-<n>.meta.json`（と、更新するときの `latest.meta.json`）に、使った前回の結果の元のパス・SHA-256・義務のIDの並びを `prior_obligations` として残す。前回がないときと spec・code では `null`。
- **R11（既存の契約の維持）**: スキーマ、`validate-review.py` の検査、終了コード（0・3・10・20・64）、`round-<n>.json`・`.meta.json`・`.check.json`・`latest.meta.json` の規則（無効のとき `latest.meta.json` を更新しない）、`--no-validate`、`--output`、課金のフォールバックとサーキットブレーカーの振る舞いを変えない。

## スコープ
- 対象: `src/review_run/runner.py`、`src/review_run/contracts.py`、`src/review_run/prompts/`（`re-review-resume.md`・`re-review-handoff.md` と、quality-gate の義務の欄の新しいテンプレート）、`tests/`、`README.md`、`src/review_run/cli.py` の説明（`--with-prior` の help と EPILOG の `obligations` の言葉）、`pyproject.toml`・`__init__.py` の版（0.3.1）。
- 対象外（範囲外として残す）:
  - P1 の指摘を同じIDの P2 に下げると追跡から外れる問題（ChatGPT 6.5節）。severity の再評価は正当になりうるので、契約を変えるかは本人の判断が要る。
  - 検査が無効のときの自動のやり直し（同じセッションへの再質問）。外部の相談はともに「まず無効のまま返す」を推奨した。根本の修正の後に欠落が実際に起きるかを見てから決める。
  - 欠けた処置の自動の補完（`closed`・`still_open` を機械で埋める）。品質ゲートを形骸化させるので、しない。
  - `~/.agents` の側の変更（`validate-review.py` のモード、スキーマ、スキル）。単位1が持つ。
  - `--kind spec`・`--kind code` の `--resume <セッションID>` で meta が見つからないときの扱い（`prev_meta` が最新のまま残る今の挙動）。これらの検査は前回の結果を使わないので、セッションと前回の食い違いが合否に入らない。
  - `find_session_meta()` の探す順序と、spec・code の meta の絞り込み。
- 維持する境界: review-run と契約の境界は今と同じサブプロセス（`contracts.py`）。義務の導出と処置の検査の正本は `validate-review.py` だけ。

## 失敗・境界条件
- 前回の結果が P2・P3 だけ・`pass`・網羅完了: 義務は0件。欄は空の配列と「`[]` を返す」の規則を持ち、続ける。
- 初回（`latest.meta.json` が存在せず、明示のセッションIDもない）: 単位1のモードを呼ばない。欄は0件で入れ、検査に `--prior` を付けない。
- `latest.meta.json` が存在するのに壊れている（書き込みの中断で JSON が欠けたなど）: R5(e)。exit 20、レビュアーを起動しない。初回として扱わない。
- `latest.meta.json` の中身が `{}`、`output_path` がない・文字列でない・ファイルが読めない: R5(a)。exit 20、レビュアーを起動しない。
- 単位1のモードが 20（前回の結果やキャンペーンが不正）: R5(b)。exit 20、`errors` を添える。
- 単位1を入れる前の古い `validate-review.py`（`--kind prior-obligations` を argparse が 64 で拒む）・壊れた出力: R5(c)。exit 64 で「契約が対応していない、または壊れた出力」と返す。
- 再開に失敗して同じ候補の新しいセッションに落ちる・次の候補へ進む・課金枠が替わる: 同じ一覧の欄を入れ直す（取り直さない）。
- `--resume <セッションID>` で meta が見つからず `--provider` を明示した: quality-gate では R6 で exit 64。spec・code は今のまま。
- `--resume <セッションID>` の meta が無効（20）や `--no-validate`（`null`）の回: quality-gate では R6 で exit 64。
- `--no-validate`: 義務の取得と欄は quality-gate なら同じく行う（取れなければ止める）。最後の検査はしない（今と同じ）。
- 実行の途中で前回の結果・キャンペーンのファイルが書き換わる: R2 の固定した内容を使い続ける。
- 検査が 20: 今と同じく `latest.meta.json` を更新しない。次の再レビューは直前の有効な前回の結果から義務を取る。
- 義務の値に日本語・空白・改行がある: 単位1が返した値をそのまま JSON で渡す（review-run は値を加工しない）。

## 受け入れ条件
- AC1: quality-gate で前回の結果があるとき、単位1のモードがレビュアーの起動の前に1回だけ、固定したキャンペーン・前回の結果・候補の SHA で呼ばれる（R1・R2）。
- AC2: 4種類の義務（P0・P1 の指摘、`incomplete` の観点、`unreviewed_areas`、`unresolved_items`）を持つ前回について、プロンプトの「前回の義務」の欄から取り出した JSON 配列が、単位1のモードが返した `prior_obligations` と完全に一致する（R3・R4）。P2・P3 の指摘と `complete` の観点は入らない（本物の契約の結合テストで確かめる）。参照の JSON のキーが `finding`・`incomplete_perspective` の義務の `obligation_id` の集合と等しく、各値が前回の結果の該当の指摘・観点のオブジェクトと等しい。どちらもない新しいセッションでも同じ参照が入る。
- AC3: AC2 が、再開（Claude・Codex・pi）、`--with-prior`、どちらもない新しいセッション、再開の失敗からの新しいセッション、課金枠の切り替え（Claude・Codex の API の枠 → サブスクリプション、pi の API の枠 → 公式 CLI）、`--resume <セッションID>` のすべてで成り立ち、1回の実行の中の試行どうしで欄が同じ（R3）。
- AC4: 前回が義務0件のとき、および初回のとき、欄は空の配列・空の参照 `{}`・「`[]` を返す」の規則を持つ（R4）。
- AC5: R5 の (a)〜(f) のそれぞれ（(a) は中身が `{}` の `latest.meta.json` と、`output_path` が文字列でない meta を含む。(e) は途中で切れた JSON・配列・壊れたシンボリックリンク）で、レビュアーが起動されず（mock の呼び出しの記録がない）、決めた終了コード（(a)(b)(e)(f) は 20、(c)(d) は 64）と理由が返り、`latest.meta.json` が変わらない。
- AC6: quality-gate の `--resume <セッションID>` で、meta が見つからない（`--provider` 明示）・無効の回・未検査の回・`validation_exit_code` が真偽値の回のとき、レビュアーを起動せず exit 64（R6）。有効な回なら、その回の結果から義務を取り、その結果を `--prior` に渡す。
- AC7: 取得と検査が同じ内容を使う: 取得の後、検査の前に元の前回の結果とキャンペーンを書き換えても、検査に渡る `--prior`・`--campaign` の内容、meta の `prior_obligations.sha256`、再開の失敗の後の新しいセッションのプロンプトの引き継ぎ（前回の P0・P1 の本文）は取得のときのもの（R2・R10）。
- AC8: 本物の契約（単位1を入れた `validate-review.py`）との結合: プロンプトの欄だけから処置を作る mock のレビュアーで、全件 `closed`（項目を今回の結果から外す）なら exit 0、`still_open`（項目を残す）なら exit 10。処置が空・1件欠ける・順序が違うなら exit 20 で `latest.meta.json` が変わらない。前回が0件で `[]` なら exit 0（R1〜R4・R11）。
- AC9: `extract_prior_summary()` が `next_obligations` を読まず、`re-review-resume.md`・`re-review-handoff.md` に `next_obligations` の語がない（R7）。
- AC10: spec・code の `--resume`・`--with-prior` で、プロンプトに「前回の義務」の欄と処置の規則がなく、単位1のモードが呼ばれず、既存の P0・P1 の引き継ぎのテストがそのまま通る（R8）。
- AC11: quality-gate の検査で、固定した前回の結果があれば `--prior` が付き、`contracts.py` に渡した前回のファイルがないときは `--prior` を外さず 20 を返す（R9）。
- AC12: quality-gate の meta に `prior_obligations`（`source_path`・`sha256`・`obligation_ids`）が、前回がないときと spec・code では `null` が残る（R10）。
- AC13: 既存のテスト（`uvx pytest -q tests` の基準 173件）・`ruff check src tests`・`node --test tests/pi_extensions/`（基準 9件）が、この要件で意図して変えた期待の他は変わらずに通る（R11）。

## 制約・前提
- 単位1（`validate-review.py --kind prior-obligations`）の契約は、単位1の設計書「## 単位2（review-run）が呼ぶ契約」（`/Volumes/990p2t/workspace/worktrees/orca/.agents/prior-obligations-mode/docs/specs/prior-obligations-mode/design.md`、spec-review 合格 `de12a77`）に従う。出力は1行の JSON、終了コード 0（取れた）・20（不正）・64（引数の誤り。古い契約の未対応を含む）。
- 単位1は実装中で、マージは単位1が先。単位2の実装と結合テストは、単位1の worktree の `libexec/review-contracts` を `--contract-dir`（テストでは `REVIEW_CONTRACT_DIR`）に渡して確かめる。
- review-run は Python 3.11 以上、依存なし（`dependencies = []`）を保つ。
- 実の API キー・実のレビュアーはテストで使わない。mock の claude・codex・pi で確かめる。本物の契約で再開の再レビューを流す実地の確認は、マージの後に plan.md の「マージの後の手順」に従って行う（成立の条件は同じセッションの再開。白紙のセッションに切り替わった実行は成立に数えず、再開の実行は最大2回）。
- `config.toml` の課金の経路に任せ、`--billing` を付けない（テストの中で経路を作るときを除く）。

## 決定事項
- D1: 保証レベル `standard`、2つの作業に分け、`~/.agents` の側（単位1）を先にマージする。統括役の提案に本人が「修正を実施してください /coding-task /coordinate」と応じた（2026-12-12、依頼書 task_938610b57275）。
- D2: 義務の一覧は単位1のモードをサブプロセスで呼んで取る。写し・import・`round-<n>.check.json` の `next_obligations` の再利用は採らない。外部の相談の一致した推奨（ChatGPT 4〜5節、Gemini 2節）と依頼書。
- D3: 実行の始めに前回の結果を1回だけ固定し、取得と検査に同じ内容を渡す。依頼書の「外部の相談が一致した推奨」。
- D4: quality-gate では全経路で同じ欄を入れる。取れないときに `[]` で続けず、前回があるはずなのに無いときも止める。依頼書。
- D5: `--resume` も `--with-prior` もない新しいセッションでも、検査の `--prior` を外さず、義務の欄を入れる（外部の相談 ChatGPT 5.6節「`--prior` を外す修正は推奨しない。利用者が意図せず義務の追跡を回避できる」）。前回の指摘の本文の引き継ぎ（handoff。著者回答を含む）は今と同じく `--resume`・`--with-prior` のときだけ。各IDが指す問題は、全経路で入る義務の欄の参照（R4）で渡す。仕様作成のセッションの判断（依頼の範囲の中。仕様レビュー1回目の P1 を受けて参照を足した）。
- D6: ChatGPT 5.6節の指摘は事実（後述の確認）。quality-gate の `--resume <セッションID>` で対応を確かめられないときは止める（R6）。依頼書の「事実なら、この作業に入れる」。
  - 確認（review-run `365fba4`）: `runner.py` 838〜857行。`find_session_meta()` が空を返し `cfg.provider != "auto"` のとき、`prev_meta` は `latest_meta` のまま、`explicit_owner` は `None` のまま進む。`resolve_resume()`（738〜751行）は `explicit_owner is None` なら `cfg.resume_target`（指定のセッションID）を返す。検査は 1056行で `prev_meta["output_path"]`（最新の回）を `--prior` に渡す。再開するセッションと前回の結果は別の回に由来しうる。あわせて `find_session_meta()`（696〜706行）は `validation_exit_code` で絞らず、無効（20）や未検査の回の meta も返す。
- D7: 処置の欄の規則は quality-gate 専用のテンプレートに置き、`re-review-resume.md`・`re-review-handoff.md`（全種類で共有）には quality-gate の規則を書かない（R8）。外部の相談 ChatGPT 5.5節。
- D8: 終了コードの割り当て: 前回の結果が読めない・単位1のモードが 20 → exit 20（既存の「不正な入力・束縛」の 20 と同じ扱い）。契約が未対応・壊れた出力・`validate-review.py` がない・`--resume <セッションID>` の対応が確かめられない → exit 64（既存の「使い方・入力の誤り」、`resume session owner is incompatible` と同じ扱い）。仕様作成のセッションの判断。
- D10: quality-gate では `latest.meta.json` の有無で「前回があるはず」を決め、存在するのに読めないときは止める（R5(e)）。仕様レビュー1回目の P1。仕様作成のセッションの判断。
- D11: 収束しないときの外部の分析（ChatGPT Strict `96736ad` と Gemini Task）の一致した指摘を採った: 引き継ぎの本文も写しから読む（R2）、`{}`・文字列でない `output_path`・壊れたシンボリックリンク・写しの作成失敗を止める（R5）、`validation_exit_code` は整数だけを有効とする（R6、`spec_loader.py` の `_previous_bindings()` と同じ判定）。仕様作成のセッションの判断。記録は `.workbench/spec-review/resume-prior-obligations/escalation/external-analysis.md`。
- D9: 版を 0.3.1 に上げる（振る舞いの修正。CLI の引数は増えない）。仕様作成のセッションの判断。

## 未決事項
- なし（範囲外の項目は「スコープ」の対象外に、判断の持ち主とともに書いた。P1 → P2 の扱いは本人、自動のやり直しは観測の後に統括役が起票する）。
