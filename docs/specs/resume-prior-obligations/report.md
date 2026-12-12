---
種別: 実装報告書
ID: "resume-prior-obligations"
タイトル: "最終品質ゲートの再レビューで、検査が数える「前回の義務」をどの経路でもレビュアーに渡す"
最終更新: "2026-12-12"
依存: ["plan.md"]
---

# 最終品質ゲートの再レビューで、検査が数える「前回の義務」をどの経路でもレビュアーに渡す — 報告

## レビュー記録
- 仕様レビュー: 合格（2026-12-12）。合格したコミット `5b39937f1aef04ff08ab3290ebc4cc605230001e`（`requirement.md`・`design.md`・`plan.md`。決定の文書として単位1の `design.md`（sha256 `9951b03b68f7f5818c4180298e2ebd642759448dccc36589fe2e3db809d4346c`）を固定）。`review-run 0.3.0` `--kind spec`、openai GPT-6.2 Astra（`gpt-6.2-astra`）/ high（Codex、subscription。API の枠は使用上限で失敗）。round-1 から round-4 まで同じレビュアーのセッション（round-2 以降は `--resume`）。結果 `.workbench/spec-review/resume-prior-obligations/round-4.json`、検証 `round-4.check.json`（`status: pass`、`valid: true`）、meta `round-4.meta.json`。P0 0・P1 0・P2 1・P3 0。
  - 経過: round-1（`4ea5bd3`）fail P1 2・P2 3、round-2（`96736ad`）fail P1 1・P2 1・P3 1。第1の系列が収束せず convergence-escalation（`escalation/external-analysis.md`、`dossier.md`、ChatGPT Strict の回答 `escalation/chatgpt/answer.out`）→ 統括役が第2の系列を承認 → round-3（`45f343d`）fail P1 2・P2 1、round-4（`5b39937`）pass。各回の回答は `review-response.md`。
  - モデルの置き換え: 方針§2 の `spec-reviewer` は GPT-6.3 Astra / high だが、`gpt-6.3-astra` は Codex の ChatGPT アカウントで not supported（2026-12-12）。方針§1 の規則5で GPT-6.2 Astra / high にした（plan.md に記録）。最初の試行は機械的な失敗で、回数に数えない（`failed-runs/`）。
  - P2（実装担当・統括役への申し送り）: マージの後の手順4は、レビュアーの起動の後でも最後の検査の前に終わる 20（全候補の失敗で `failed_run_path` を返す、作業ツリーの digest の変化）では `round-<n>.check.json` ができない。そのときは要約の JSON（`failed_run_path`・`error`）と `round-<n>.meta.json`（あれば）を添える。

## 外部の相談
- ChatGPT Strict（統括役の事前の相談）: `.workbench/consult/chatgpt-answer.md`（`365fba4` で照合）。採った: 単位1のモードを呼ぶ（案1）、取得と検査に同じ前回を使う、全経路で欄を入れる、取れないときに止める、`next_obligations` を外す、どちらもない新しいセッションでも `--prior` を外さない（5.6節）、5.6節の明示のセッションIDの食い違い（R6）。採らなかった: 自動のやり直し・自動の補完（範囲外）、P1 → P2 の扱い（本人の判断。範囲外）。
- Gemini Task（統括役の事前の相談）: `.workbench/consult/gemini-answer.md`。上と同じ推奨で一致。テストの設計（4種類・0件・各経路・本物の契約）を plan に採った。
- ChatGPT Strict（収束しないときの分析、`96736ad`）: `.workbench/spec-review/resume-prior-obligations/escalation/chatgpt/answer.out`。根本原因は仕様の矛盾（第1回の修正の不変条件が設計に伝わっていない）。採った: `prior_expected`、handoff を写しから読む、`validation_exit_code` の整数の判定、`latest.meta.json` を二度読まない、写しの作成失敗で止める、`PriorContext` の不変条件、実地確認の成立条件（案 B）、2つのフェンスの解析。採否の表は `escalation/external-analysis.md`。
- Gemini Task（統括役の指示 msg_d552bf48e7d1 による相談、`96736ad`）: 依頼 `.workbench/consult/gemini-route/request.md`、回答 `answer.md`。5.6節の疑いを事実と判定（`runner.py` 838〜857・738〜751・1056行、`find_session_meta()` は無効・未検査の回も返す）、経路ごとの表を作成。採った: 上の ChatGPT と同じ P1 2件、共有テンプレートの記述の矛盾、`fetch_prior_obligations` の文字コード・`OSError`・`errors` の正規化、テストの表の不足（provider の間のフォールバック、pi の通常の新しいセッション、S6 の (e)、S8 の通常の新しいセッション）。`validate-review.py` がないときの 64 と 20 の違いは意図した差として design に明記した。
- `deep-research-use`: 使っていない（公開の情報が判断を変える論点がなかったため）。

## 実装の記録

- 実装担当: claude Opus 5.5（`claude-opus-5-5`）/ medium（plan.md `## モデルと推論` のとおり。S0〜S9 を1つのセッションで担当）。開始のコミット `1859a63ab5f7f4d6f3b175850742c9dc09e28af6`。
- 基準: 仕様作成のときの実測（`365fba4`）があったが、最初の実装担当として開始のコミットで `test_commands` の 1・3・4 を流し直して記録した（`.workbench/implement/resume-prior-obligations/start.md`）。既存の失敗なし。
- 単位1: `/Volumes/990p2t/workspace/worktrees/orca/.agents/prior-obligations-mode` の `33a8d4dba617ea475d88a61402af260d8f63e9c6`（`feat(review-contracts): 前回の品質ゲート結果から義務一覧を取得`）。`validate-review.py --help` の `--kind` に `prior-obligations` がある。古い `~/.agents` の契約は `--kind prior-obligations` を exit 64・1行の JSON で拒むことを手元で確かめた。

| ステップ | コミット | 実行したコマンド | 結果 |
|---|---|---|---|
| S0 | `78e0194`（記録のみ。S1 と同じコミット） | `uvx pytest -q tests`、`ruff check src tests`、`node --test tests/pi_extensions/`、`python3 <unit1-contracts>/validate-review.py --help`、`git -C <unit1> log -1` | 173 passed、ruff 合格、node 9 pass。基準と一致。`--kind` に `prior-obligations` あり |
| S1 | `78e0194` | Red: `uvx pytest -q tests -k fetch_prior_obligations`（`PriorObligationsError` の ImportError）。Green: 同（24 passed）、`uvx pytest -q tests`（197 passed）、`ruff check src tests`（合格） | fake の契約（`FAKE_VALIDATE_REVIEW`）を `--kind prior-obligations` に答え、呼び出しを `validate-calls.jsonl` に記録する形に広げた。0・20・64・2・複数行・`valid` 偽・キーの過不足・`kind` の外・UTF-8 でないバイト・スクリプトなし・`OSError` を design の分類どおりに確認 |
| S2 | `6bb98bf` | Red: `uvx pytest -q tests -k validate_review_prior`（前回のファイルがないとき 0 が返り 1 failed）。Green: 同（4 passed）、`uvx pytest -q tests`（201 passed）、`ruff check src tests`（合格） | quality-gate で前回のパスが渡されファイルでないとき、契約を呼ばず 20。あれば `--prior` が付く。spec・code は前回のパスを無視（今のまま）。呼び出し元は `runner.py` の1箇所だけ |
| S3 | `1e07d3d` | Red: `uvx pytest -q tests -k 'prior_summary or render_prior_obligations or rereview_template'`（`render_prior_obligations` の ImportError で収集の失敗。加えて `git archive HEAD` の写しに新しいテストを置き、`prior_summary`・`rereview_template` の3件が失敗することを確認）。Green: 同（5 passed）、`uvx pytest -q tests`（206 passed）、`ruff check src tests`（合格） | `prompts/prior-obligations.md` を新設。`render_prior_obligations()` は見出し・規則・一覧のフェンス・参照の小見出し・参照のフェンスを返し、`.format()` を使わない。`extract_prior_summary()` は P0・P1 の本文だけ。`re-review-*.md` から `next_obligations` を除いた。欄の取り出しの補助関数 `prior_section()` をテストに置いた |
| S4 | `3510a31` | Red: `uvx pytest -q tests -k prior_obligations_route`（公式 CLI の経路の20件が欄なし・meta のキーなしで失敗。pi の6件は Green の後に足したため、`git archive` で取った S3 のコミットの写しに置いて6件の失敗を確認）。Green: 同（26 passed）、`uvx pytest -q tests`（232 passed）、`ruff check src tests`（合格） | `PriorContext`・`prepare_prior_context()`・`prior_details()` を足し、`execute_review()` を `ExitStack` で囲んで写しの一時ディレクトリを必ず消す。quality-gate では候補のループの前に1回だけ写して取得し、全試行の `build_prompt()` に同じ欄を渡す。meta に `prior_obligations`。経路の表の全行（Claude・Codex・pi の再開・`--with-prior`・どちらもない、provider の間のフォールバック、再開の失敗からの新しいセッション、pi のセッションなし、課金枠の切り替え3種、`circuit_open`、明示のセッションID、初回、前回あり・義務0件、spec・code）をテストにした。検査の写しの使用（S5）、`latest.meta.json` の厳密な読み込み（S6）、明示のセッションの検査（S7）はこのステップに入れていない |
| S5 | `7133547` | Red: `uvx pytest -q tests -k prior_snapshot`（前回の結果・キャンペーンの書き換え、再開の失敗の後の引き継ぎの3件が失敗）。Green: 同（4 passed）、`uvx pytest -q tests`（236 passed）、`ruff check src tests`（合格） | 検査の `--campaign`・`--prior` と、新しいセッションの引き継ぎの `extract_prior_summary()` を写しに替えた。mock の claude に、実行中に元のファイルを書き換える `mutate`・`mutate-resume-stale` のモードを足した。全候補の失敗（20）の後も写しのディレクトリが残らないことを確認 |
| S6 | `23fae6b` | Red: `uvx pytest -q tests -k prior_obligations_unavailable`（(e) の途中で切れた JSON・配列・壊れたシンボリックリンクの6件が、理由 `latest.meta.json is unreadable` を返さず失敗。ほかの (a)(b)(c)(d)(f) の20件は S4 の `prepare_prior_context()`・`fetch_prior_obligations()` で既に成立していた）。Green: 同（26 passed）、`uvx pytest -q tests`（262 passed）、`ruff check src tests`（合格） | `load_meta_strict()` を足し、quality-gate の `latest.meta.json` は `os.path.lexists` で「前回があるはず」を決め、壊れていればレビュアーの前に 20。`find_session_meta()` に `latest` の引数を足し、quality-gate では最初に読んだ中身を渡して二度読まない。各場合で終了コード・`error`・`errors`・レビュアーの記録なし・`latest.meta.json` のバイト列（壊れたシンボリックリンクはリンク先）不変・`round-2*` と `failed-runs` なし・写しの一時ディレクトリなしを、`--no-validate` の有無の両方で確認 |
| S7 | `cf7128f` | Red: `uvx pytest -q tests -k quality_gate_explicit_resume`（見つからない・20・`null`・`false`・キーなし・1・文字列の "0"・探し直さないの8件が失敗）。Green: 同と `-k explicit`（23 passed）、`uvx pytest -q tests`（275 passed）、`ruff check src tests`（合格） | quality-gate の `--resume <ID>` で、`find_session_meta()` が最初に返した meta だけを見て、空なら 64（`not found`）、`validation_exit_code` が整数の 0・10 でなければ 64（`has no valid prior result`）。今の `provider == "auto"` の 64 より先に判定。0・10 の回は、最新の回と違っても `latest.meta.json` がなくてもその回の結果で取得と検査。同じセッションの round 1 が `latest.meta.json` なら round 1 で進み、`latest.meta.json` が別のセッションなら round 2（20）で 64。spec の既存の `sess-explicit-999` のテストが通る |
| S8 | `57b94eb` | Green: `REVIEW_CONTRACT_DIR=<unit1-contracts> REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract`（10 passed、skip 0）。Red: `git archive cf7128f`（S7）の写しで `build_prompt()` の欄を空にすると、`closed`（`--with-prior`・`--resume`・どちらもない）と `still_open` の行が 20 になる（5 failed）。切り替え: `REVIEW_CONTRACT_DIR=~/.agents/libexec/review-contracts`（単位1の前の契約）で環境変数なしは 10 skipped、`REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1` で 10 errors。`uvx pytest -q tests`（275 passed、10 skipped）、`ruff check src tests`（合格） | 新しいテストのファイル `tests/test_prior_obligations_real_contract.py`。実の Git のリポジトリ（repo の外にログを置き、実の `worktree-digest.py` を通す）、`check_campaign()` を通る v2 のキャンペーン、スキーマに合う前回の結果（P1・P2・P3、`incomplete` と `complete` の観点、日本語・空白・改行の値）。mock の claude は欄（一覧と参照）とプロンプトのキャンペーンだけから処置を作る。本物の契約の表の全行が期待の終了コード、20 のとき `latest.meta.json` 不変。欄の配列が、同じ前回を本物の `--kind prior-obligations` に通した一覧と一致し、P2・P3・`complete` の観点を含まず、参照が前回の該当オブジェクトと一致（`--resume` とどちらもない新しいセッション）。単位1の worktree には `PYTHONDONTWRITEBYTECODE=1` で書き込まず、`git status` が空のまま |
| S9 | `1be1ff1` | Red: `uvx pytest -q tests -k 'release_version or with_prior_help'`（版 0.3.0 と、help・README の言葉で2件が失敗）。Green: 同（2 passed）。続けて関門の `test_commands` の全件（下） | 版を 0.3.1（`pyproject.toml`・`__init__.py`）。`--with-prior` の help と EPILOG から `findings/obligations` を外し、渡すもの（前回の P0/P1 の指摘と著者回答メモ。quality-gate の前回の義務は経路によらず渡す）に合わせた。README に「quality-gate の前回の義務」の節（取得と写し、全経路で同じ欄、止める条件と終了コード、明示のセッションIDの条件、単位1を入れた契約が要ること、検査の `--prior`、meta の記録）と、組み込みプロンプトの一覧に `prior-obligations.md` を足した |

### 最後の `test_commands`（S9 の後、`<contracts>` = `<unit1-contracts>`、単位1 `33a8d4d`）

| # | コマンド | 結果 |
|---|---|---|
| 1 | `uvx pytest -q tests` | 276 passed、10 skipped（skip は既定の契約のディレクトリ `~/.agents/libexec/review-contracts` に `prior-obligations` がないための本物の契約のテスト。2 で流す） |
| 2 | `REVIEW_CONTRACT_DIR=<unit1-contracts> REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract` | 10 passed、skip 0 |
| 3 | `ruff check src tests` | All checks passed |
| 4 | `node --test tests/pi_extensions/` | 9 pass、0 fail（基準と同じ） |
| 5 | `uv build --wheel --out-dir .workbench/build` と `zipfile` の確認 | `review_run-0.3.1-py3-none-any.whl` に `review_run/prompts/prior-obligations.md` がある |

- AC13: 基準 173件に対して、既存のテストで期待を変えたのは版の2箇所（0.3.0 → 0.3.1）だけ。既存のテストのファイルへの他の変更は、fake の契約の拡張（`FAKE_VALIDATE_REVIEW`・`validate_calls()`）と mock の claude の `mutate` のモードの追加（既存のモードの振る舞いは不変）。

## コードレビュー

## 最終品質ゲート
- 結果: 合格（2026-12-12、試行1）。合格のコミット `9b74ca410577e46dc8bef029dc99b61d605053ca`（base_sha `1859a63ab5f7f4d6f3b175850742c9dc09e28af6`）。この記録はその後の記録だけのコミット（`record_paths` の中だけ）。
- closure: `/Volumes/990p2t/workspace/worktrees/orca/review-run/resume-prior-obligations/.workbench/final-quality-gate/resume-prior-obligations/closure.md`
- レビュー: `review-run 0.3.0`（入れてある直す前の版）`--kind quality-gate`、anthropic Opus 5.5（`claude-opus-5-5`）/ medium、billing_tier subscription（api_credit が circuit_open のため review-run がフォールバック）。観点 functional-correctness・requirements-closure・test-adequacy・compatibility-regression。`attempts/01/review.check.json`: status pass、P0 0・P1 0・P2 0・P3 0、coverage_complete true。2人目の意見なし（`second_opinion: none`）、Gemini は送っていない（`gemini_share: none`）。試行1で合格したため、外部の相談・収束しないときの分析は使っていない。
- P2・P3: なし。
- 使った `<contracts>`: 単位1（chemitaro/agents PR #21）は開始時点で OPEN のため、単位1の worktree の契約 `/Volumes/990p2t/workspace/worktrees/orca/.agents/prior-obligations-mode/libexec/review-contracts`（HEAD `d2da0ff`。合格のコミット `33a8d4d` との差分は記録だけ）。

| # | コマンド | 終了コード |
|---|---|---|
| 1 | `uvx pytest -q tests` | 0（276 passed、10 skipped。skip は 2 で流す本物の契約のテスト） |
| 2 | `REVIEW_CONTRACT_DIR=<unit1-contracts> REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract` | 0（10 passed、skip 0） |
| 3 | `ruff check src tests` | 0 |
| 4 | `node --test tests/pi_extensions/` | 0（9 pass） |
| 5 | `uv build --wheel --out-dir .workbench/build` と `zipfile` で `review_run/prompts/prior-obligations.md` の確認 | 0 |

## 逸脱と判断
- テストのファイル: design の構成の表は `tests/test_review_run.py`・`tests/test_pi_backend.py` を挙げるが、plan の「テストのファイル名・関数名は実装担当が決め」に従い、新しいテストは `tests/test_prior_obligations.py`（S1〜S7）と `tests/test_prior_obligations_real_contract.py`（S8）に置いた。共有の fake の契約と mock の claude は `tests/test_review_run.py` で広げ、pi の経路は `tests/test_pi_backend.py` の `prepare_pi()` を使う。
- S6 の Red: (e) の6件だけが Red だった。(a)(b)(c)(d)(f) は S4 で design の `prepare_prior_context()`・`fetch_prior_obligations()` を入れた時点で成立していた（S4 は design のインターフェースをそのまま実装したため）。S6 のテストは、その成立を全場合・`--no-validate` の両方で固定するものとして残した。
- S4 の pi の6件・S3 の2種のテストは Green の後に足したため、`git archive` で取った直前のコミットの写しに置いて Red を確かめた（S3・S4 の行）。
- `fetch_prior_obligations()` は、終了コードの判定より先に「UTF-8 か」「1行の JSON のオブジェクトか」を確かめる（design の箇条の順）。したがって契約が 20 で終わっても出力が壊れていれば 64 になる。
- 申し送り（仕様レビュー round-4 の P2）: 起動の後でも検査の前に終わる 20（全候補の失敗で `failed_run_path` を返す、作業ツリーの digest の変化）では `round-<n>.check.json` ができない。この実装はその経路を変えていない（R11）。plan の「マージの後の手順」4で統括役が証拠を添えるときは、要約の JSON（`failed_run_path`・`error`）と `round-<n>.meta.json`（あれば）を使う。plan は変えていない。
- 外部の相談: 実装の途中で原因の分からない失敗や設計の解釈の迷いがなかったため、`chatgpt-use`・`gemini-task-use` は使っていない。
