# Gemini の入力検査の報告

## レビュー記録

2026-12-18 Phase A、standard、branch secret-pattern。基点 4d324419326e9a0b77fffb1cc73b5f552964719b、合格コミット 657579f972b6d66951d0a0ce8b275cab2bcf8a32。仕様3文書のみ変更。git diff --check と基点からの検査は成功、clean。実装と製品試験は未実施。

両回とも review-run run --kind spec、provider=anthropic、backend=pi、billing_tier=api_credit、claude-opus-5-5 / high。追加 Gemini は CTO の停止指示（2026-12-18 09:47 UTC 以降 HUMAN_VERIFICATION_REQUIRED）により未取得、予約・接続・送信なし。

- 初回 e4a00a4aacafb69fa5209ca2ca90e2e3e12424b0、.workbench/spec-review/secret-pattern/round-1.json、fail。P0 0、P1 1、P2 0、P3 1。複合区切りと接頭辞付きの引用値を保護するよう修正。Red の列挙は代表例。対応記録は同ディレクトリの review-response.md。
- 再審査（resume）.workbench/spec-review/secret-pattern/round-2.json、同名の .meta.json と .check.json。pass、validator exit 0、P0〜P3 各0。初回指摘は解消。未解決の問いなし。
- 判定は形に基づく。識別子と同形の未知の裸の値などは見逃し得る。0.8.0 を維持。実装は1 PR、1セッション。

### 合格文書の SHA-256

b8ee6014efcf499192020bdff44a527f0e7e22ce6adbf03c817f8af85a96ea75  docs/specs/secret-pattern/requirement.md
8f00e93898d16295b260866ade0fac85ffa71d3fc018896bdbe02cb3bea78150  docs/specs/secret-pattern/design.md
c002c79e9514dc9a37b62d2611fad296ab5419a0317493c2fdf595faf2da9cc3  docs/specs/secret-pattern/plan.md

## モデルと推論

統括の依頼と 2026-12-18 のモデル方針 §2 の standard 欄に従う。

- 仕様化は統括が起動した codex `gpt-6.3-astra` / high（設定の記録）。実装は行わない。
- Phase B の impl は codex `gpt-6.3-astra` / medium。テストで確かめられるバックエンド修正で、S1・S2・S3 を連続して全て担当する。Phase C の進行も同じ選定理由で codex `gpt-6.3-astra` / medium。
- spec-review の合否は anthropic `claude-opus-5-5` / high。コードレビューの区切りはなし。最終品質ゲートの合否は anthropic `claude-opus-5-5` / medium。いずれも通常の追加はなし。合否担当は作成側と別会社で、課金経路は review-run の config.toml に任せる。
- 常設の追加枠は google / gemini-web / `neon`（Gemini 4 Neon、推論指定なし）。CTO の停止指示により使用せず、未取得と記録する。2026-12-18 09:47 UTC 以降 HUMAN_VERIFICATION_REQUIRED。予約・接続・送信をしない。


## Phase B 実装

基点の test_commands は計画順にすべて成功（633件、95件、ruff、Node 13件、diff）。.workbench/implement/secret-pattern/start.md に記録。
- S1 efb4bed21575a01d199fd6ba6c858d119d402083。T1 追加時 239失敗・53成功。N01〜06 と P10 の両 code 14件を個別に再現。9access_token 等は末尾の token が独立した候補になるため境界試験の期待を訂正。T1 292成功、ruff check src tests、git diff --check、追加行の自己検査成功。D5 は PEM がハイフンで止まり、既知形式は固定長と次の英数字までの記号列、型名・空白・裸の値は次の区切りまでを定数回走査する。引用形式ごとに次の同形式の開始は直前がエスケープにならず、そこで必ず先行走査が終わる。型付きと通常の同一候補の重複は高々2回。全体 O(n)、補助領域最大 O(n)。
- S2 5ca95b2312ac8de19c7f34aa4475a599157701f8。追加12件のうち code は canonical 対象外のため試験の指定を修正。T2 初回 562成功、objective 1失敗。短い識別子 password=example を通す正常 preview へ移し、拒否試験は引用値に修正。T2 563成功、ruff check src tests、git diff --check 成功。7地点の順序・引数、例外・両出力・診断記録、fake 未呼出を確認。
- S3 は git diff --check 4d32441 と git diff 4d32441 -- README.md で T1、T2 と照合する。
- S3 53d0b5ff796d0d7cbc1526019e682a53bab4c754。T3 成功。判定境界・未検出の可能性・手動確認・非開示を README に記載。0.8.0、CLI と出力形式、仕様3文書は不変。最終 HEAD で uvx pytest -q tests 934件成功、git diff --check と git diff --check 4d32441 HEAD 成功。仕様逸脱なし。実機・Gemini・配布は未実施。Phase C の最終品質ゲートと記録反映、PR は統括へ引き継ぐ。

## Phase C 最終品質ゲート

2026-12-18、standard。4d324419326e9a0b77fffb1cc73b5f552964719b から 53d0b5ff796d0d7cbc1526019e682a53bab4c754 までの全差分が初回で合格。仕様3文書は合格時から変更なし。審査前後で HEAD と clean 状態、作業ツリーの digest は一致した。

- review-run quality-gate は anthropic / pi / claude-opus-5-5 / medium / api_credit。6観点を確認し、coverage_complete は true、P0〜P3 は各0件。修正と再審査は不要。
- 通常の追加担当は計画なし。Gemini は CTO の停止指示により未取得（2026-12-18 09:47 UTC 以降 HUMAN_VERIFICATION_REQUIRED）。予約・接続・送信なし。
- 審査と試験の validator はともに終了0。証跡は .workbench/final-quality-gate/secret-pattern/attempts/01/ の review.json、review.meta.json、review.check.json、tests/manifest.json、tests/manifest.check.json。
- 計画の検証結果は以下のとおり。追加の git diff --check も終了0。
  - `uvx pytest -q tests` は終了0。
  - `REVIEW_CONTRACT_DIR="$HOME/.agents/libexec/review-contracts" REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract` は終了0。
  - `ruff check src tests` は終了0。
  - `node --test tests/pi_extensions/` は終了0。
  - `git diff --check 4d32441 HEAD` は終了0。

0.8.0 を維持。短い裸の値などを見逃すため送信前の全文確認が必要。実機検証・配布・マージは実施していない。

## レビュー記録（2026-12-18 CTO 差し戻し対応）

standard。統括が起動した codex gpt-6.3-astra / high が仕様3文書を改訂。PR #27 の追加 S4〜S6 は同一の実装担当1セッション、設定変更なし。実装は未着手。未決事項なし。

合格コミット 7d8a1e8ec344986188b88d3a06da2daa8e8c461d。review-run run --kind spec の初回で pass。provider=anthropic、backend=pi、billing_tier=api_credit、claude-opus-5-5 / high。結果は .workbench/spec-review/secret-pattern-revision/round-1.json、同名の .meta.json と .check.json。validator 終了0、前後の HEAD・clean・digest 一致、git diff --check 成功。Gemini 追加枠は CTO 停止指示 HUMAN_VERIFICATION_REQUIRED により未取得。予約・接続・送信なし。

P0・P1 各0件。以下は情報指摘で合格文書に変更なし。

- P2 1件。README や記録で合成例を独立行にすると D6 に一致し得る。文中なら回避できる。
- P3 1件。旧版の写し本体は再検査されないが、制御ファイル名には承認時にも check_controls が local を適用する（終了20）。

### 合格文書の SHA-256

4dc00655b05b1f74cde0d345a50c32bee779e7f9fb1ea3160a0264afdcd3e904  docs/specs/secret-pattern/requirement.md
b96b98b9a57b842fbfdc2a02893908eec8775916248e56ac9dd81dca8755df3c  docs/specs/secret-pattern/design.md
ae5b37781b27adf98a8fe02bb0518ae14304a17575217bb38cb881435376aefc  docs/specs/secret-pattern/plan.md

## 改訂実装（Phase B）

引き継ぎ時の報告 SHA-256 は f88444b757cf0ab69c7a1a01650987c3cd566c3404036914a95c6c281664b3e0。統括確認済み。基点 7d8a1e8 の計画 test_commands 1〜5 は全成功（934件、実契約95件、ruff、Node 13件、差分検査）。記録は .workbench/implement/secret-pattern-revision/start.md。

### S4 0d445e0

uvx pytest -q tests/test_google.py -k sensitive_examples は P28〜32 の両 code 計10件が拒否されず失敗し、修正後134件成功。制御 JSON の packet・campaign 各3件も拒否されず失敗後、展開済み文字列値の検査を追加。T4 の -k 'sensitive or snapshot_input_deleted_secret' は341件、同ファイル全600件成功。ruff check src tests、git diff --check 成功。行頭に固定し名前に固定5語を照合、JSON は値だけ一度ずつ走査。P2 対応で空値の例も分割後、値表134件と追加差分の自己検査成功。基点の tests/test_google.py 1762〜1763 は既に自己検知するため指示どおり変更なし。

### S5 7b1b5dd

uvx pytest -q tests/test_google.py -k env_previous_only は改訂前に .envrc の旧 blob を読んで失敗、改訂後1件成功。-k 'test_env_ or sensitive_no_disclosure' 33件、-k env_approval 2件、T5 全617件成功。差分・previous は読み出し前に20、通常文書・canonical・制御入力は64。P3 の承認時の制御パス再検査は20。ruff check src tests、git diff --check と追加差分の自己検査成功。

### S6 37f2e6c

uvx pytest -q tests/test_review_run.py -k release_version_matches_package_metadata は旧版表示 0.8.0 で1件失敗後、project.version・__version__ を 0.8.1 に更新し1件成功。cli.py は定数を使用。git diff c3351f4 -- README.md を D6〜D8 に照合し、README 全体と改訂差分の自己検査、ruff check src tests、git diff --check c3351f4 成功。更新前の preview は作り直し、通常パスで行の条件を外れる短い値は手動確認が必要。

最終 HEAD 37f2e6cce4495f5d1a06d0776cff37ccbe900c8f で uvx pytest -q tests は988件成功（301.13秒）。git diff --check、git diff --check 4d32441 HEAD、git diff --exit-code 7d8a1e8 HEAD -- docs/specs は終了0。仕様逸脱・残ステップなし。実機操作、実送信、PR 操作なし。Phase C で同一 SHA の全差分を独立再審査する。

## 改訂後の最終品質ゲート（Phase C）

4d32441 から 37f2e6cce4495f5d1a06d0776cff37ccbe900c8f までの S1〜S6 と仕様・前回記録を含む全差分が standard の初回で合格。anthropic / claude-opus-5-5 / medium / api_credit。全観点を確認し P0〜P3 は各0件。修正・再審査なし。Gemini は HUMAN_VERIFICATION_REQUIRED による CTO の操作停止指示で未取得。通常の追加枠なし。

同一 SHA で次の全コマンドが終了0。レビューと試験の検証も終了0。前後の HEAD、clean、digest とキャンペーン外の Workbench 一覧は一致。

- `uvx pytest -q tests`（終了0）
- `REVIEW_CONTRACT_DIR="$HOME/.agents/libexec/review-contracts" REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract`（終了0）
- `ruff check src tests`（終了0）
- `node --test tests/pi_extensions/`（終了0）
- `git diff --check 4d32441 HEAD`（終了0）

証跡は .workbench/final-quality-gate/secret-pattern-revision/ の closure.md、attempts/01/review.check.json、attempts/01/review.meta.json、attempts/01/tests/manifest.json。旧 preview は再作成し、承認前に内容を確認する。
