## レビュー記録
仕様審査合格 95b540a0a2c21568858105837556efc810050f3c。.workbench/spec-review/canonical の round-2.json、secondary/round-2.json、gemini/spec-2.json を検証。P2 計2、P3 計1。初回の追加 P1 は修正済み。全回 subscription、Gemini は各回確定後に予約解放。

## S1
実装前（開始点から仕様3件だけ変更）は pytest 426、実契約46、Ruff、Node 9 成功。Red は untracked_input と正本変更時の Empty diff。Green は tests/test_google.py 全167件。合成 Git の spec・gate の承認、実 validator、再回収、正本変更・除外、過去の写しの改変、linked checkout、送信前と回収時の検査を確認。

実機試行は独立した合成 repo の登録正本 d4cc318b886478b056bffb8de56c60de27178112 で1回。preview 3b0fed0d3799f878e402bf789666beaa1504ddf7a5f2988976dd6158e9c23168 を承認。Gemini Neon の回答は exit 0、両端1/1、read_errors 空、再送なし。結果 .workbench/canonical-trial/.workbench/gemini/round-1.json、予約解放済み。

## S2
版テストで 0.3.2 の不一致を確認後、配布版と表示を 0.3.3 に統一して成功。README に例外と比較、再審査の制約を記載し pin --format authority-paths の出力を確認。

初回の仕様審査は .workbench/spec-review/canonical 配下の round-1.json、secondary/round-1.json、gemini/spec-1.json。

記録の基点は .workbench/final-quality-gate/canonical/ です。

## 最終品質ゲート
開始点 2988a951581e0ea4e5a51e3575699706125628e6、合格 c2f0d438e103ecb3e20cd44d39447c7ee21868fc。
初回の試行記録に関する P1 は保管規則と証拠を提示し解消。正本領域を回答メモ等で参照できる P1 は3経路の失敗を再現して修正し、関連5件の成功後に全件を再検証。再審査の全担当で指摘なし。

- anthropic (subscription) fail attempts/01/review.json / review.check.json
  - P1 AC4 が求める実機試行の結果または未取得理由の記録がない
- openai (subscription) fail attempts/01/review-secondary.json / review-secondary.check.json
  - P1 main checkout では回答メモ経由で対象外の正本文書を送信できる
  - P2 検証済み回と回答済み回が異なる場合の正本比較を試験で検出できない
- google (subscription) pass gemini/attempt-01.json / attempt-01.check.json
- attempts/01/tests/manifest.json / tests/check.json
  - exit 0 uvx pytest -q tests
  - exit 0 REVIEW_CONTRACT_DIR="$HOME/.agents/libexec/review-contracts" REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract
  - exit 0 ruff check src tests
  - exit 0 node --test tests/pi_extensions/
- anthropic (subscription) pass attempts/02/review.json / review.check.json
- openai (subscription) pass attempts/02/review-secondary.json / review-secondary.check.json
- google (subscription) pass gemini/attempt-02.json / attempt-02.check.json
- attempts/02/tests/manifest.json / tests/check.json
  - exit 0 uvx pytest -q tests
  - exit 0 REVIEW_CONTRACT_DIR="$HOME/.agents/libexec/review-contracts" REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract
  - exit 0 ruff check src tests
  - exit 0 node --test tests/pi_extensions/
