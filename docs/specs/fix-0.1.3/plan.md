---
種別: 実装計画書
ID: "fix-0.1.3"
タイトル: "review-run 0.1.3（止血）：spec・code の schema の拒否と、仕様書の無いレビューを止める"
状態: "draft"
最終更新: "2026-12-08"
依存: ["requirement.md", "design.md"]
---

# review-run 0.1.3（止血） — 実装計画

保証レベルは要件定義書（`requirement.md`）に書く（`standard`）。関門の既定はその保証レベルで決まる。

## 順序・依存
- 開始のコミット：この仕様の合格の記録のコミット（ブランチ `chemitaro/fix-0.1.3`、base `72b89fe`）。
- S1 → S2 → S3 → S4 → S5 → S6 の順に1つずつ。各ステップは TDD（`tdd`）で Red → Green とし、ステップごとにコミットする。
- S1・S2（修正1）は S3〜S5（修正2・4）と独立だが、同じ `runner.py`・同じ試験のファイルを触るので並行させない。
- S4 は S3 の `SpecInputError` を使う。S4 で既存の試験の多くが新しい動作と矛盾するので、S4 の中で既存の試験を直す（下の「既存の試験の扱い」）。

## 実装step
| ID | 振る舞い | 受け入れ条件 | seam・観測 | 検証 | 完了条件 | レビューの区切り |
|---|---|---|---|---|---|---|
| S1 | Anthropic の経路が、契約 schema を変換した「渡す用」の schema を渡し、変換できない schema では起動しない | AC1, AC2, AC3, AC4, AC5, AC6 | `to_anthropic_output_schema` の単体試験（実物の3つの契約）、`cli.main` + mock の Claude・Codex、実物の `validate-review.py` | `uvx pytest -q -rs tests && ruff check src tests` | 新しい試験が通り、実物の契約の試験が skip されず、`test_anthropic_receives_only_top_level_schema_dialect_removed` を新しい期待に直して通る | いいえ |
| S2 | spec・code・全 kind の初回のプロンプトが、外した条件の規則と出力のしかたを伝える | AC7 | mock の Claude の `prompt_full` | `uvx pytest -q -rs tests && ruff check src tests` | 3つの kind で文の存在を確かめる試験が通る | いいえ |
| S3 | 明示された入力が無い・読めない・壊れているときに exit 64 で止まり、何も作らない（sha256 の不一致は 20 のまま） | AC8, AC9, AC10, AC14 | `cli.main` + mock、review-dir の中身、`calls.jsonl` | `uvx pytest -q -rs tests && ruff check src tests` | AC8〜AC10・AC14 の試験が通る | いいえ |
| S4 | spec・code で仕様書が0件なら exit 64、SpecDock の自動解決をせず、`--spec-scope` は警告を出して v2 の JSON で解決する | AC11, AC12, AC13 | `cli.main` + mock の Claude・spec-dock、capsys | `uvx pytest -q -rs tests && ruff check src tests` | AC11〜AC13 の試験が通り、矛盾していた既存の試験を下の扱いどおりに直して全件が通る | いいえ |
| S5 | 著者回答メモを取り込んだことが標準エラーと meta で分かり、`--no-response-note` で止められる | AC15 | `cli.main` + review-dir の `review-response.md`、capsys、meta | `uvx pytest -q -rs tests && ruff check src tests` | AC15 の試験が通る | いいえ |
| S6 | version 0.1.3 と、README・`--help` の説明 | AC16, AC17 | `cli.main(["--version"])`、README の記述 | `uvx pytest -q -rs tests && ruff check src tests` | 版の試験が通り、README・EPILOG・help が R17 の内容を持ち、全件が通る | いいえ |

## 既存の試験の扱い
`tests/test_review_run.py` の既存の試験のうち、新しい動作と矛盾するものは、守りたい性質を残して入力だけを直す。期待の結果（exit code、記録の内容）を緩めて通すことはしない。

| 試験 | 矛盾の内容 | 扱い | ステップ |
|---|---|---|---|
| `test_anthropic_receives_only_top_level_schema_dialect_removed` | `$id` も除かれ、型が補われる（今は `$schema` だけを除いた値と等しいことを期待） | 名前と期待を「変換の結果と等しい」に改め、入れ子の `$schema` は残ること、契約のファイルが変わらないことの検査は残す | S1 |
| `run_mock_review`（補助）を使う spec の試験すべて（provider・billing・resume・fallback・出力先・digest・handoff など） | packet も仕様書も無い spec のレビューの成功を期待している。S4 の後は exit 64 | 補助が既定で、一時ディレクトリに `requirement.md` を書き、`--spec-dir` を渡すようにする（呼び出し側が `--packet` などを渡す試験では、それと重ならないよう補助の引数で止められるようにする）。`--no-auto-spec` は残してよい（効果なし） | S4 |
| `test_fresh_handoff_includes_only_prior_p0_p1_across_review_kinds` | spec・code で文書が0件 | 上の補助の変更で文書を持つ。quality-gate も同じ補助の文書を持ってよい | S4 |
| `test_end_to_end_flows` | packet も仕様書も無い spec のレビューの成功（rc 0）を期待している | 各 `main([...])` に、リポジトリに置いた仕様書の `--spec-dir` を渡す（仕様書は Git の外に置くか、commit してから使い、`git status` が clean の検査を保つ）。加えて、同じ試験の最初で「文書なしの spec は exit 64、mock を起動しない」ことを確かめてもよい（AC11 の試験と重複するなら不要） | S4 |
| `test_spec_dock_auto_resolution_and_hybrid_delivery` | 自動解決が前提。偽の spec-dock の `scope show` が実物と違う形（`data.result.path`）を返す | 2つに分ける：(1) 自動解決が起きないこと（AC12）。(2) `--spec-scope iss-00123` で、偽の spec-dock が実物の `specdock.cli/v2` の形（`data.result.scope.path`）を返し、警告が出て、今の再掲の省略・スナップショットの配信の検査（手順2・3）が通ること（AC13）。今の `data.result.path` の形の互換は残すので、別の小さな試験で確かめてもよい | S4 |
| `test_invalid_contract_schemas_never_launch_reviewer` | 変わらない（変換の前に 64） | そのまま。S4 の後に補助が文書を持っても 64 で止まる | — |
| `__main__` の直接実行の部分 | 呼ぶ試験の名前が変わる | 名前を直すか、`__main__` の部分を消す（pytest で流すので要らない） | S4 |

## 関門
- 区切り：なし（`standard` の既定。すべてのステップの後、最終品質ゲートへそのまま進む）。
- 最終品質ゲートの範囲：開始のコミットから S6 の最後のコミットまで。リリース前の実機確認（下）は品質ゲートの外の手順として、品質ゲートの担当（Phase C）が行い、結果を `report.md` に記録する。
- 最終品質ゲートで足す観点：`test-adequacy`（既存の試験の直しで期待を緩めていないか、実物の契約の試験が skip されていないか）、`compatibility`（CLI の引数・exit code・出力のファイル名の互換と、意図した非互換が README にあるか）。
- test_commands：
  1. `uvx pytest -q -rs tests`（出力の skip の一覧に、実物の契約を使う試験が無いことを確かめる）
  2. `ruff check src tests`
- リリース前の実機確認（AC18。品質ゲートの合格の後、マージの依頼の前に1回）：
  1. 3つの kind で、変換した schema を作る：`uv run python -c 'import json,sys; sys.path.insert(0,"src"); from review_run.runner import to_anthropic_output_schema as f; print(json.dumps(f(json.load(open(sys.argv[1])))))' ~/.agents/libexec/review-contracts/schemas/<kind>.schema.json > <scratch>/<kind>.json`（関数を別のモジュールに置いたときは import を合わせる）。
  2. 各 kind で `claude -p --model haiku --effort low --output-format json --json-schema "$(cat <scratch>/<kind>.json)" "Return any minimal object."` を実行し、出力の JSON の `is_error` が `false`、`structured_output` があることを確かめる。
  3. `review-run run --kind spec --repo . --slug fix-0.1.3-release-check --spec-dir docs/specs/fix-0.1.3 --provider anthropic --billing sub-only --model claude-opus-5-5 --effort low` を導入前の作業ツリーから（`uv run review-run ...`）実行し、exit 0 か 10 であること（20・64 でないこと）、`round-1.check.json` の `valid` が `true` であることを確かめる。結果は `.workbench` に残り、Git に入れない。
  4. 失敗したら、品質ゲートの合格を取り消さずに、原因を `report.md` に書いて統括へ返す（実装の修正が要るなら仕様の変更の依頼として扱う）。
- record_paths：`docs/specs/fix-0.1.3/report.md`
- second_opinion：`none`（`standard` の既定）
- merge：`owner`（`standard` の既定。本人のマージの許可は出ていない）

## モデルと推論
- 仕様化（記録）：Claude Opus 5.5 / medium（起動した側：統括。依頼書の指定、方針 §2 の「仕様作成」`standard`）。
- 実装担当：impl `codex` GPT-6.2 Sol / medium（理由：テストで確かめられるバックエンドの実装で、方針 §2 の「実装担当（テストで確かめられる実装）」`standard`。依頼書も同じ値を基本とする。起動するときに統括が `claude-model-effort` で確かめる）。
- 実装担当（例外）：なし。プロンプトのファイル（S2）と README（S6）は製品の一部の文言で、指示・skill・方針の文書ではないので、同じ実装担当が書く。
- ステップの担当：S1, S2, S3, S4, S5, S6 → impl。
- 同じセッション：しない（`same_session: false`）。実装のステップが6つあり、実装担当は Codex で、仕様化のセッション（Opus）と異なるため。
- spec-reviewer：Claude Opus 5.5 / medium（`standard`）。この仕様のレビューは、`review-run run --kind spec` がこの不具合で失敗するため、spec-review の予備の経路（読み取り専用の `spec-reviewer` subagent に同じ packet を渡す）で行う。
- code-reviewer：なし（区切りなし）。
- quality-gate-reviewer：Claude Opus 5.5 / medium（`standard`）。2人目：なし。

## 検証
- ステップごと：表の検証のコマンド。
- 最終：test_commands の全件と、リリース前の実機確認。
- 回帰の観点：resume・fallback・provider・billing・出力先・digest の既存の試験が、入力（文書の追加）以外を変えずに通ること。quality-gate の動作（文書0件でも起動、campaign の `authority_paths` の扱い）が変わらないこと（壊れた campaign と無いファイルを除く）。

## rollback
- 導入した 0.1.3 に問題があれば、`uv tool install --force git+https://github.com/chemitaro/review-run@720544f`（main の 0.1.2）で戻す。0.1.2 では spec・code が Anthropic の経路で動かないので、その間は spec-review・code-review の skill の予備の経路（subagent）を使う。
- 契約と skill を変えないので、戻すのは review-run だけでよい。

## exit / handoff
- 完了の条件：S1〜S6 のコミット、最終品質ゲートの合格、リリース前の実機確認の合格、`report.md` の記録、PR の作成。マージは本人（`owner`）。
- 残るリスク：Claude Code の strict の検査・API の制限が今後変わる（実機確認の手順で検出）。YAML の packet の読み取りは正規表現のまま（読めない形は失敗にするが、1行の形の中の特殊な書き方は読み違える余地がある。0.2.0 で JSON に統一して解消）。
- 引き継ぎ：0.2.0（U2）は、この版の `SpecInputError`・exit 64 の規則、`to_anthropic_output_schema` を前提にできる。`--spec-scope`・`--no-auto-spec`・`--spec-dock-cmd` は 0.2.0 で消す。N2 の利用側の手順の修正と、quality-gate での仕様書の必須化は U2 か統括へ。
