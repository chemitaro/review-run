# Gemini Web の資料の読み直し

## 要件

### 保証レベル
light。Google の新規 preview で生成する依頼文に閉じ、検証・送信・保存形式に変更はなく、依頼文を戻せば切り戻せる。

2026-12-15 の統括依頼と chemitaro/agents の試行報告では code の読取証拠が 2/7 だった。原因は未確定。回答後に追加送信せずに、読み落としを減らす。

- R1 / AC1　spec・code・quality-gate の初回・継続とも、今回の一覧の写しだけを順番に、一件の応答を待って次を読むよう依頼する。並列・一括取得を禁じる。
- R2 / AC2　初巡後、回答前に全 ID と両端の識別行を照合させる。未取得・不完全な資料だけ、同じ turn 内で一覧順に一度ずつ読み直させる。揃えば重複のない一覧順の reads と空の read_errors で通常審査へ進む。
- R3 / AC3　残った不足は推測で埋めず全件を read_errors に残させる。証拠不足は exit 20 (read_incomplete)。検証済み結果は進めず、確定後の recover は再表示だけ。新たな turn は別の preview と SHA 承認が必要で、同じ会話は最大3問。

## 設計

|要件|変更と観測点|
|---|---|
|R1|gemini_web.preview が組み立てる共通 PROMPT に手順を書く。CLI の preview と既存の継続テストで確認する。|
|R2|Gemini が今回の files と手元の取得結果を照合する。合成の欠落と回復後の最終回答を fake CLI と実 validator で検証する。|
|R3|google.validate と advance は維持。欠落が残る合成回答で終了値、latest、recover、送信回数を確認する。|

review-run は途中のツール応答を観測できない。直列実行や精読の保証はできない。回答後の自動再送は承認の範囲を越えるため採用しない。再確認には既存の --resume で全件を読み直す。既存 preview は固定済みの依頼文のまま。未解決の仕様判断なし。

## 計画

### 実装step
S1　AC1〜3 を一つの読取手順として実装。README に手順と限界を記載し、導入版を識別するため 0.3.2 に更新する。CLI の preview、合成回答と版表示を uvx pytest -q tests/test_google.py tests/test_review_run.py で確認し、上記双方の結果と版が一致すれば完了。コードレビューの区切りなし。

### モデルと推論
統括指定の codex gpt-6.3-astra high が仕様・S1・最終確認を単独で担当（派遣指示で再委任禁止）。仕様は light の自己点検。最終品質ゲート合否は anthropic claude-opus-5-5 low、追加は本人方針に従い google gemini-web neon（effort 指定なし）。実機は秘密のない資料に限り最大1送信、条件を満たせなければ未取得を記録。

### 関門
- merge は owner（CTO）。second_opinion は review-run。record_paths は docs/specs/serial-read/spec.md の報告部分のみ。
- 開始点 5a80456 からの全差分。functional-correctness、requirements-closure、test-adequacy、compatibility-regression。MCP の修正と他 provider の変更は対象外。
- test_commands
  - `uvx pytest -q tests`
  - `REVIEW_CONTRACT_DIR="$HOME/.agents/libexec/review-contracts" REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract`
  - `ruff check src tests`
  - `node --test tests/pi_extensions/`

## 報告

### レビュー記録

- 2026-12-15 self-check c2f5bfcfe6ed069f48519125e9e574f0ff3f851b。R1〜3 と設計・S1 の対応、共通 preview、承認済みの依頼文の固定、回答後の再送禁止を確認。

### S1

- 開始点 5a80456 で Python 424件、実契約44件、Ruff、Node 9件が成功。uvx の一時ファイル作成が制限されたため許可された環境で実行。
- uvx pytest -q 'tests/test_google.py::test_google_real_contract[False-code]' が直列指示の欠落で失敗し、変更後は成功。test_release_version_matches_package_metadata は旧表示で失敗し、両方の版更新後に成功。
- test_google_real_contract_missing_reads で最初と最後の資料が不足した想定から、読み直しで揃った場合と最後の取得に失敗した場合の最終回答を作成。2件とも期待した終了値・送信数を確認。Gemini 内の呼び出しを観測したものではない。
- uvx pytest -q tests/test_google.py tests/test_review_run.py は273件成功。ruff check src tests、git diff --check 成功。

### 最終品質ゲート

S1 の 4e4a1ab3271890a2a3a123441b7e20e3afdd2bb3 で合格。記録は .workbench/final-quality-gate/serial-read/closure.md。attempts/01/review.check.json は全4観点完了、P0〜P3 各0件。attempts/01/tests/manifest.check.json は計画の4コマンドすべて終了0。Gemini は preview まで。全8資料には試行用に限定されないソース・設定・テスト全文が含まれるため実機送信せず、追加審査は未取得。実機での効果は未確認。
