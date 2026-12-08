---
種別: 実装計画書
ID: "input-contract-0.2.0"
タイトル: "review-run 0.2.0 — 仕様書入力の契約の作り替え"
状態: "draft"
最終更新: "2026-12-08"
依存: ["requirement.md", "design.md"]
---

# review-run 0.2.0 — 仕様書入力の契約の作り替え — 実装計画

保証レベルは要件定義書（`requirement.md`）に書く（`standard`）。関門の既定はその保証レベルで決まる。

## 順序・依存
実装は3つの単位に分かれる。

| 単位 | repository | ステップ | 取り込み |
|---|---|---|---|
| A: review-run 0.2.0 | `chemitaro/review-run`（このブランチ `chemitaro/input-contract-0.2.0`） | S0〜S8 | PR。本人がマージ |
| B: 利用側の skill | `chemitaro/agents`（`~/.agents`）の作業ブランチ `chemitaro/review-run-0.2.0-consumers` | S9 | 切り替えの手順（S11）で main へ |
| C: 予備の subagent | `chemitaro/.claude`（`~/.claude`）の作業ブランチ `chemitaro/review-run-0.2.0-agents` | S10 | 切り替えの手順（S11）で main へ |

- A は S0 → S1 → … → S8 の直列。各ステップは TDD（`$tdd`、先に失敗するテストを書く）。S1・S2 が入力と固定の土台を作り、S3 以降がその上に乗るため並行しない。誤った契約を固定している既存のテスト（`test_end_to_end_flows` の packet 無しの spec レビュー、`test_spec_dock_auto_resolution_and_hybrid_delivery`、YAML の packet を使う検査）は、そのステップで新しい期待に書き換える。
- B と C は A の S8 の後に始め、A の作業ツリーのコード（`uv run --project <A の worktree> review-run`）で確かめる。B・C は A の PR のマージを待たずに準備してよいが、main への取り込みは S11 でだけ行う。
- S11（切り替え）は、A の PR を本人がマージした後に、統括（または本人）が行う。

### U1（0.1.3）との関係
- 0.1.3（U1、`docs/specs/fix-0.1.3/`）は先に main にマージされる。本仕様の作成の時点（2026-12-08）では U1 の仕様は未作成で、U1 で入るもの（渡す用の schema の変換 `to_anthropic_output_schema` 相当、プロンプトの補強、`--no-response-note`、fail closed、SpecDock の自動解決の既定停止と `--spec-scope` の警告）は修正方針の記述から想定している。
- S0 で U1 の実物と照合する。U1 の fail closed と自動解決の停止のコードは、S1〜S3 で本仕様の形に置き換える（重複して作らない）。U1 の schema の変換・プロンプト・`--no-response-note` には手を入れない。
- U1 の実物が本仕様の前提と食い違い、本仕様の要件・設計を変える必要があるとき（例: U1 が `RunConfig` や終了コードを本仕様と矛盾する形に変えた）は、実装担当は止まり、依頼元に決定の材料を返す（`specify` の 7 で仕様を直す）。

## 実装step
1つのステップは観測できる振る舞いを1つだけ持つ。テストのコマンドは `uvx pytest -q tests`（全件）と、ステップの中では `uvx pytest -q tests -k <名前>`。

| ID | 振る舞い | 受け入れ条件 | seam・観測 | 検証 | 完了条件 | レビューの区切り |
|---|---|---|---|---|---|---|
| S0 | 実装の土台が U1 を含む main になっている（振る舞いの変更なし） | （前提の確認） | `git log`、U1 の差分を読む、基準のテストの結果 | `git merge --no-ff origin/main`（このブランチへ main を取り込む。rebase はしない）→ `uvx pytest -q tests && ruff check src tests` | U1 のマージのコミットがこのブランチの祖先にあり、基準のテスト・ruff の結果を report.md の実装の記録に書いた。U1 の実物と本仕様の前提（上の「U1 との関係」）の食い違いの有無を書いた | いいえ |
| S1 | `run` が packet（版2の JSON）・campaign を一度だけ厳密に読み、kind ごとの正本から文書の参照の一覧を作り、入力の誤りを exit 64 にしてレビュアーを起動しない | AC1, AC2, AC3 | `cli.main(["run", …])`、mock の Claude の呼び出しの記録、標準出力の `error` | `uvx pytest -q tests` | `read_strict_json`・`packet_documents`・`campaign_documents` と `execute_review` の手順 3・6（64）が入り、AC1〜AC3 の検査が通る | いいえ |
| S2 | 文書を「commit の固定」と「内容の固定」で固定し、存在しない・重複は exit 64、不一致は exit 20 にして、どちらもレビュアーを起動せず、review-dir と `latest.meta.json` を変えない | AC6, AC7, AC8, AC9 | 一時の Git repository、repository の外の実体への symlink、review-dir の一覧の前後比較 | `uvx pytest -q tests` | `bind_documents` と手順 4・6（20）が入り、AC6〜AC9 の検査が通る | いいえ |
| S3 | 廃止の引数が移行先を示して exit 64 になり、review-run が `spec-dock` を一切呼ばない（SpecDock とディレクトリの解決のコードを消す） | AC4, AC5 | 記録を残す mock の `spec-dock`（PATH の先頭）、`build_parser().format_help()` | `uvx pytest -q tests && ! rg -n "SPEC_CANDIDATE|_run_spec_dock_json|resolve_spec_dock_scope_dir|resolve_active_spec_dock_dir|_collect_dir_spec_files|_extract_packet_or_campaign_paths" src && ! rg -n "auto_spec|spec_dock_cmd|spec_scope" src/review_run/runner.py src/review_run/spec_loader.py` | 設計の「廃止するもの」が消え、AC4・AC5 の検査が通る | いいえ |
| S4 | 照合したのと同じバイト列を、埋め込み（UTF-8 だけ、書き換えなし）か回ごとのスナップショットで渡し、どの試行のプロンプトも最初に読んだ packet・campaign・文書から作る | AC10, AC11, AC13 | 1回目の呼び出しで入力を書き換えて失敗する mock の Claude と2番目の候補の mock の Codex、プロンプトの全文、スナップショットのバイト列と mtime | `uvx pytest -q tests` | `prepare_delivery`・`render_spec_section`（省略なしの部分）・`build_prompt` の読み直しの除去が入り、AC10・AC11・AC13 の検査が通る | いいえ |
| S5 | `--expected-sha` が HEAD と違えば exit 20 で起動せず、`--no-validate` の run は `latest.meta.json` を更新せず `validated: false` を出す | AC12, AC16 | `cli.main`、`latest.meta.json` の有無とバイト列、要約の JSON | `uvx pytest -q tests` | 手順 1・10 が入り、AC12・AC16 の検査が通る。`test_latest_only_advances_after_accepted_validation` などの既存の検査を新しい期待に直した | いいえ |
| S6 | meta・latest・failed-runs に版2の固定の記録を書き、resume の試行でだけ前回の検証済みの記録と同じ文書を省略し、消えた文書を「現在の根拠ではない」と明記する | AC14, AC15 | meta・failed-runs の JSON、`--resume` の2回目のプロンプト、版1の meta を置いた review-dir、resume が失敗して白紙で再試行する mock | `uvx pytest -q tests` | `binding_record`・`spec_set_sha256`・resume の省略の規則が入り、AC14・AC15 の検査が通る | いいえ |
| S7 | `review-run pin` が、ファイル・ディレクトリから固定済みの一覧を作り、packet に書き足す・置き換える、または `authority_paths` の形で出し、その出力が `run` と `validate-review.py --kind campaign` を通る | AC17, AC18 | `cli.main(["pin", …])`、書かれた packet、標準出力・標準エラー、`pin` → `run` の連結、本物の validator（無ければ skip） | `uvx pytest -q tests` | `pin.py` と `pin` サブコマンドが入り、AC17・AC18 の検査が通る | いいえ |
| S8 | 版が 0.2.0 になり、README・help・`pyproject.toml` が新しい契約を説明する | AC19 | `review-run --version`、`rg`、差分を読む | `uvx pytest -q tests && ruff check src tests && uv run --project . review-run --version && ! rg -n "spec-dock active|spec-dock scope|SPEC_CANDIDATE|resolve_active_spec_dock_dir|SpecDock integration" src README.md pyproject.toml` | 版が 0.2.0、README に packet v2 の例・`pin`・終了コードの表・廃止の引数と移行先・0.1.x からの移行があり、廃止の引数の名前はその節にだけ出る。`rg -n -- "--spec-scope|--spec-dir|--no-auto-spec|--spec-dock-cmd|--authority" src` の当たりが廃止の引数を拒む箇所だけ | いいえ |
| S9 | 利用側の3つの skill が、JSON の packet・`review-run pin`・新しい終了コードを使い、仕様書の無いコードレビューを認めない（単位 B） | AC20 | 各 skill の `tests/skill-contract.test.py`、差分を読む（下の「利用側の skill の変更」） | `for s in spec-review code-review final-quality-gate; do python3 ~/.agents/skills/$s/tests/skill-contract.test.py \|\| exit 1; done` | 下の表の変更がすべて入り、テストが新しい文言を検査して通る。`rg -n "packet\.yaml\|coverage limitation" ~/.agents/skills/{spec-review,code-review,final-quality-gate}` が空 | いいえ |
| S10 | 予備の3つの subagent が JSON の packet を受け取り、仕様書の固定を確かめる（単位 C） | AC21 | 下の「予備の subagent の確認」の手順（実際の起動） | 手順の (4)〜(6) の結果を report.md に記録 | 3つの subagent がすべてのケースで期待の1行を返し、`REVIEW-WRITTEN` の結果が `validate-review.py` で exit 0 か 10。直した定義の差分がある | いいえ |
| S11 | 切り替え: 本人の手元の review-run が 0.2.0 になり、B・C が main に入り、更新した手順で spec レビューが1回通る | AC22 | 下の「切り替えの手順」 | 手順の (6) | AC22 を report.md に記録した | いいえ |

## 利用側の skill の変更（S9 の内容）
`~/.agents/skills/` の下。`SKILL.ja.md` は今 `SKILL.md` と内容がずれている（spec-review・final-quality-gate の ja に `review-run` の段落が無い。既存の問題）。S9 では、下で変える段落について、ja を `SKILL.md` の新しい内容の日本語訳にそろえる（他の段落のずれは直さず、report.md に記録する）。

### spec-review
| 場所（`SKILL.md`） | 今の文 | 変えた後 |
|---|---|---|
| §1 の「Untracked documents」 | `record each file's sha256 in the packet` | 「`review-run pin` で packet の `documents` に書く（未追跡のファイルは実体の絶対パスと `sha256` になる）」 |
| §1 の「SpecDock documents」 | `pin them by sha256 as above` | 「`review-run pin --dir <spec-dock/.canonical の scope のディレクトリ>` で `sha256` 付きにする（`--dry-run` で一覧を確かめてから書く）」。`.canonical` に commit しない等の文は残す |
| §1 の Workbench の文 | `which holds packet.yaml, …` | `packet.json` |
| §1 に足す | — | 「Tracked documents も `review-run pin --doc <role>=<path>` で `documents` に書く（commit の固定になる）。`documents` の正本は packet だけで、`authority_paths` は書かない。採択済みの決定は `role: decision` の文書として入れる」 |
| §2 の packet の段落 | `Write packet.yaml … then run:` とコマンドの `--packet <packet.yaml>` | `packet.json`（`packet_version: 2`）と `--packet <packet.json>`。「review-run は packet の `documents` だけを根拠にし、無い・読めない・固定が合わない文書があれば起動せずに 64・20 で終わる」を1文足す |
| §2 の予備の経路の文 | `with the same YAML packet (…, documents, authority_paths)` | 「同じ `packet.json` の内容（JSON）を渡す（`…, documents`）」。`authority_paths` を消す |
| §2 の packet の例 | ```` ```yaml ```` の例（`documents: - {path…}`、`authority_paths: [...]`） | ```` ```json ```` の例（`"packet_version": 2`、`"documents": [{"path": …, "role": …}, {"path": <abs>, "role": …, "sha256": …}]`、`authority_paths` 無し） |
| §3 の Exit `20` の項 | `Exit 20, REVIEW-BINDING-FAILED, or REVIEW-INPUT-INVALID` | 「`review-run` の exit 64（入力の誤り・ファイル無し）・20（固定の不一致・HEAD の不一致）、…」とし、どちらも起動前の機械的な失敗で回に数えないことを書く |
| §5 | `the updated packet.yaml (new expected_sha or sha256 values)` | 「`review-run pin --replace` で作り直した `packet.json`」 |
| `SKILL.ja.md` | §1・§2 の該当の文、```` ```yaml ```` の例、`packet.yaml` | 上と同じ内容の日本語。§2 に `review-run` での実行の段落を足す |
| `tests/skill-contract.test.py` | — | `packet.json`・`packet_version`・`review-run pin` が SKILL.md と SKILL.ja.md にあり、`packet.yaml`・`authority_paths:` が無いことを検査する |

### code-review
| 場所（`SKILL.md`） | 今の文 | 変えた後 |
|---|---|---|
| 「Review two axes」の最後の文 | `Missing documents are a coverage limitation, not a requirement to ask or install a setup workflow.` | 「A code review needs a non-empty pinned specification set. When the accepted behavior lives only in a conversation or Issue, write it to a Workbench note and pin it as `role: requirement`; when nothing can be pinned, do not start the review and return to the caller.」（日本語は「コードレビューには固定した仕様書が1件以上要る。…固定できるものが無ければレビューを始めず、呼び出し元に返す」） |
| `review-run` のコマンド | `--packet <packet.yaml>` | `--packet <packet.json>` |
| packet の中身の文 | `Put the pinned evidence in packet.yaml: … and authority_paths.` | 「`packet.json`（`packet_version: 2`）に … と `documents`（`review-run pin` で作る）を入れる」。`authority_paths` を消す |
| 予備の経路の文 | `fall back to starting one read-only code-reviewer subagent` | 「同じ `packet.json` の内容（JSON）を渡して」を足す |
| 「Check the results」 | `Exit 20, REVIEW-BINDING-FAILED, or REVIEW-INPUT-INVALID is a mechanical failure` | `review-run` の exit 64・20 を含める |
| `SKILL.ja.md` | 27行目の段落（`packet.yaml`・`authority_paths`）、「Spec」の項の後 | 上と同じ内容の日本語。仕様書の必須の文を「Spec」の項の後に足す |
| `tests/skill-contract.test.py` | — | `packet.json`・`documents`・`review-run pin` があり、`packet.yaml`・`coverage limitation` が無いことを検査する |

### final-quality-gate
| 場所（`SKILL.md`） | 今の文 | 変えた後 |
|---|---|---|
| §1 の `authority_paths` の項 | `tracked documents as repository-relative paths; untracked … as {"path": <absolute>, "sha256": <digest>}.` | 上の文を残し、「`review-run pin --format authority-paths --doc <path> …` の出力をそのまま入れてよい。1件以上必須（空なら review-run は 64）。これがレビューの仕様書の唯一の正本」を足す |
| §3 の review lane のコマンド | `--packet <packet.yaml>` | `--packet <packet.json>`。「packet は `packet_version: 2` の JSON で、仕様書（`documents`・`authority_paths`）を書かない（書くと 64）」を足す |
| §4 の `Exit 20 or a REVIEW-BINDING-FAILED reply` | — | `review-run` の exit 64 を含める |
| `SKILL.ja.md` | §1 の `authority_paths` の項、§3 | 上と同じ内容の日本語。§3 に `review-run` での実行の文を足す |
| `tests/skill-contract.test.py` | — | `pin --format authority-paths`・`packet.json` があり、`packet.yaml` が無いことを検査する |

## 予備の subagent の確認（S10 の内容）
目的: `spec-reviewer`・`code-reviewer`・`quality-gate-reviewer`（`~/.claude/agents/`）が JSON の packet を受け取り、仕様書の固定を確かめられるかを実際に起動して確かめ、受け取れない記述を直す。

1. **定義を読んで直す**（`~/.claude` の作業ブランチ）:
   - 3つの「Inputs」の `The caller's packet (YAML in the request)` を「(JSON in the request, `packet_version: 2`)」にする。
   - `spec-reviewer`: `documents` の説明を「path・role、Git の外のファイルは `sha256`」のまま、`authority_paths` を任意の項目から消す。Binding の「every document or authority with a sha256」を「every document with a sha256 matches; every document without one is a file at `expected_sha`」にする。
   - `code-reviewer`: 必須の項目の `authority_paths` を `documents`（1件以上）に替え、Binding を spec-reviewer と同じにする。`documents` が無い・空なら `REVIEW-INPUT-INVALID: documents`。
   - `quality-gate-reviewer`: campaign の `authority_paths` の検査はそのまま。packet に `documents` があれば `REVIEW-INPUT-INVALID: documents` にする文を足す。
2. **fixture を作る**: 使い捨ての Git repository（`.workbench` の下ではなく scratch の場所）に `docs/specs/demo/requirement.md`・`design.md`・`plan.md` を commit し、未追跡の `notes/decision.md` を置く。`uv run --project <A の worktree> review-run pin` で `packet.json` を作り（commit の固定3件と内容の固定1件）、quality-gate 用に `--format authority-paths` で campaign の `authority_paths` を作る。campaign は `templates/quality-gate-campaign.json` から作り、`validate-review.py --kind campaign` が exit 0 になることを確かめる。
3. **モデル**: 起動は `claude-model-effort` で選び、明示する（確認だけなので Opus 5.5 / low。結果の質ではなく入力の受け取りを見るため）。
4. **正常**: 3つの subagent それぞれに、packet の JSON（`output_path` は新しい絶対パス）を依頼の本文として渡して起動する。期待: 最後の1行が `REVIEW-WRITTEN: <output_path>`、`validate-review.py --kind <kind> …` が exit 0 か 10。
5. **固定の不一致**: 内容の固定の `sha256` の1文字を変えた packet で spec-reviewer と code-reviewer を起動する。quality-gate-reviewer は campaign の `{path, sha256}` の値を変えた packet で起動する。期待: `REVIEW-BINDING-FAILED: …` の1行で、ファイルを書かない。
6. **入力の誤り**: code-reviewer に `documents` の無い packet を渡す。期待: `REVIEW-INPUT-INVALID: documents`。
7. 結果（各起動の最後の1行、validate の exit、直した定義の差分）を report.md の実装の記録に書く。期待と違えば定義を直して (4)〜(6) をやり直す。2回直しても通らなければ止まり、依頼元に返す。

## 切り替えの手順（S11 の内容）
前提: A の PR が final quality gate に合格し、本人がマージした。B・C の作業ブランチが S9・S10 を終えている。

1. **レビューが走っていないことを確かめる**: 統括は、手元で `review-run` を使う作業（他の worker の spec・code・quality-gate のレビュー）が無い時を選ぶ。走っているものがあれば、その完了を待つ。切り替えの間は新しいレビューを始めない。
2. **前の版を控える**: `review-run --version`（0.1.3 のはず）と、その版の main のコミット（U1 のマージのコミット）を report.md に書く（戻し方に使う）。
3. **review-run を入れ替える**: `uv tool install --force "review-run @ git+https://github.com/chemitaro/review-run.git@<A のマージのコミット>"`。`review-run --version` が `0.2.0`。
4. **skill を取り込む**: `~/.agents` で、B の作業ブランチを main にマージし（`--no-ff`、push は通常の push）、3つの skill の `tests/skill-contract.test.py` を流す。
5. **subagent を取り込む**: `~/.claude` で、C の作業ブランチを main にマージする（同上）。
6. **確かめる**: 本仕様の文書を対象に、更新した spec-review の手順で `review-run pin`（`docs/specs/input-contract-0.2.0/` の3文書）→ `review-run run --kind spec`（`--model`・`--effort` は spec-reviewer の値）を1回行い、exit 0 か 10 で終わり、meta に `spec_binding_version: 2` があることを確かめる（AC22）。
7. 結果を report.md に記録する。

- 順序の理由: skill が `review-run pin` と `packet.json` を前提にするので、review-run 0.2.0 を先に入れる。0.2.0 は 0.1.x の packet を拒むので、入れ替えから skill の取り込みまでの間はレビューを始めない（手順 1）。
- 手順 3〜5 の途中で失敗したら、下の rollback で 0.1.3 に戻す。

## 関門
- 区切り: なし（`standard` の既定。単位 A のすべてのステップの後、最終品質ゲートへそのまま進む）
- 最終品質ゲートの範囲: 単位 A。開始のコミット（S0 の main の取り込みのコミット）から S8 まで。単位 B・C（別の repository）は含めず、S9・S10 の検証（skill のテスト、subagent の実起動）と、S11 の確認で確かめる。B・C の main への取り込みは本人の確認の後に統括が行う（下の merge）
- 最終品質ゲートで足す観点: `test-adequacy`（入力の検査・固定・起動しないことをテストで確かめるため）
- test_commands:
  1. `uvx pytest -q tests`
  2. `ruff check src tests`
- record_paths: `docs/specs/input-contract-0.2.0/report.md`
- second_opinion: `none`
- merge: `owner`（本人のマージの許可は出ていない。単位 A の PR は本人がマージする。単位 B・C の main への取り込みも、S11 の前に本人の了承を得る）

## モデルと推論
- 仕様化（記録）: Opus 5.5 / medium（起動した側: 統括役。依頼書の「policy.md の仕様作成の行、standard の列」）
- 実装担当: impl codex GPT-6.2 Sol（`gpt-6.2-sol`）/ medium（理由: 方針§2 の実装担当「テストで確かめられる実装。バックエンドなど」の standard の値）
- 実装担当（例外）: impl-docs claude Opus 5.5 / medium（理由: S9・S10 は skill と subagent の定義、S11 は切り替えの運用で、方針§2 は「指示・skill・方針などの文書を書くステップは仕様作成の Opus 5.5 セッションがそのまま書く」とするが、依頼書が本セッションに合格後すぐの終了を求めており、S9〜S11 は単位 A のマージの後でないと完了できないため、仕様作成と同じ値の別のセッションに割り当てる。統括がこのセッションを使える場合はそれでもよい）
- ステップの担当: S0〜S8 → impl、S9〜S11 → impl-docs
- 同じセッション: しない（理由は上の例外のとおり。単位 A の実装は8ステップ以上で、実装担当が Codex になるため）
- spec-reviewer: Opus 5.5 / medium、code-reviewer: なし（区切りなし）、quality-gate-reviewer: Opus 5.5 / medium（2人目: なし）
- S10 の subagent の確認の起動: Opus 5.5 / low（上の手順の 3）

## 検証
- 開始時の基準: S0 で `uvx pytest -q tests` と `ruff check src tests` の結果（U1 を含む main）を記録する。
- 各ステップ: `uvx pytest -q tests`（全件）。テストのファイル名・テスト名は実装担当が決める。
- 不正な入力でレビュアーが一度も起動されないことを、mock の呼び出しの記録（ファイル）が空であることで確かめる（ChatGPT 分析 §14 の要点）。
- 最終品質ゲート: test_commands のすべてを同じコミットで流す。
- 回帰: provider・billing・フォールバック・circuit・resume のセッションの選び方・`--output` の衝突・digest の検査の既存のテストは、packet を版2の JSON（文書1件以上）に直したうえで通り続ける。

## rollback
- 単位 A のマージの前: ブランチを捨てるだけ。
- 切り替えの後に問題が出たとき: (1) `uv tool install --force "review-run @ git+https://github.com/chemitaro/review-run.git@<手順 2 で控えた 0.1.3 のコミット>"`、(2) `~/.agents` と `~/.claude` で B・C のマージのコミットを `git revert -m 1`（履歴を書き換えない）、(3) 3つの skill のテストを流す。0.2.0 で作った `.workbench` の packet.json・meta は 0.1.3 では使わない（0.1.3 の手順で packet を作り直す）。
- 前へ進めて直す場合: review-run の修正の PR（0.2.1）を出し、同じ手順 3 で入れ替える。

## exit / handoff
- 単位 A の完了: S0〜S8 のコミット、最終品質ゲートの合格、PR。本人のマージを待つ。
- 単位 B・C の完了: S9・S10 の作業ブランチのコミットと記録。main への取り込みは S11。
- 全体の完了: S11 の手順 6 の確認が通り、report.md に記録された。
- 残るリスク: U1 の実物と本仕様の前提のずれ（S0 で確認）。予備の subagent の挙動はモデルの解釈に依るため、S10 の確認は代表の入力だけで、すべての誤りの形を保証しない。
