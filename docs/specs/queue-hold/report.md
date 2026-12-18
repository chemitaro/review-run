# 共有キューの開始保留

## レビュー記録

2026-12-18 Phase A、standard、queue-hold。spec-review 第1回合格。対象コミット 130999b4852ff2c9135d46f418fa19bace01c901、基点 0cf6f5f91e3a7b3d6d2307cc611f2f4813ad5ffe。

| docs/specs/queue-hold/ | SHA-256 |
|---|---|
| requirement.md | 951f81a9b27db8a7286e7359e923718945689cdee8943633224d37c0b0577447 |
| design.md | 92531bd7b041b8a08d68e78fe3b2d82543a19dc13dd6a3f11717a76eee3ede4d |
| plan.md | 5acd05d406564a263045cca393f171665ae370dd4744de07fabe558ec9666393 |

- 合否担当は anthropic / claude-opus-5-5 / high、backend=claude、billing_tier=subscription。設定に従い api_credit は circuit_open でスキップ。結果は `.workbench/spec-review/queue-hold/round-1.json`、同所の round-1.meta.json と round-1.check.json。終了0、再検証も valid=true、pass。P0=0、P1=0、P2=0、P3=1。余分な予約用引数の範囲が列挙されていない点は非阻害の情報として記録し未修正。
- Gemini は CTO のブラウザ操作停止指示により未取得。予約・送信なし。実際のキュー期限切れは観測していない。
- git diff --check 成功。審査前後の作業ツリーは clean、digest 一致、入力変更なし。一時ホームで 0.6.0 が印を無視し、開始数0を終了20で拒否することを確認。実装と実機試験なし。
- 計画のモデルと推論は仕様 codex gpt-6.3-astra / high、実装 S1〜S4 の1セッションと Phase C 各 codex gpt-6.3-astra / medium。途中レビューなし、最終合否 anthropic claude-opus-5-5 / medium、通常追加なし、常設 google gemini-web neon は停止中。未解決の問いなし。

## Phase B

基点 130999b の plan test_commands は順に 565件、88件、ruff、Node 9件、差分検査成功。以下の各手順は計画表の検証コマンドと ruff check src tests、git diff --cached --check を使用。
- S1 d09798f。通常取得・期限到達時の取得・パイプの余分な lease の3失敗を確認。ロック共通化、印の検証、期限再判定後は hold_admission 4件成功。未準備予約は時間上限の残り1枠も占めるので、試験で取消後の進行を確認した。
- S2 dd2cc13。保留中の回収が3600秒でも進まない失敗を確認。回収だけを選び、同じ排他で running と閉鎖を保存。hold_recovery 7件成功。実契約と fake で stalled、orphaned とも run 1回、status・recover、遅着と latest 不変を確認。
- S3 b9e4ad4。全体 status が終了64となる2失敗を確認。CLI、印の作成・削除、予約別 status 追加後に hold_control 13件成功。P3 は全体3操作で明示した queue オプション9種をすべて拒否し、--repo . も試験した。
- S4 52fb070。release_version で 0.6.0 表示の失敗を確認後、配布版と表示を 0.7.0 に更新。hold or release_version 32件成功。偽時計で gate 先行と承認先行、独立登録、取消、期限前後の解除、直接利用を照合。D5 の旧版観測と README の操作、例外、移行、切り戻しを照合。
- 52fb07004bc030f555f4a91aaf4fce87a7a9c2d2 で uvx pytest -q tests は595件成功（550.88秒）、git diff --check、同 130999b HEAD、同 0cf6f5f HEAD 成功。仕様3件の SHA-256 不変。仕様逸脱なし。実機、配布、最終品質ゲート、PR は未実施。

## Phase C 最終品質ゲート

2026-12-18、standard 第1回で合格。基点 0cf6f5f から 52fb07004bc030f555f4a91aaf4fce87a7a9c2d2 までの全差分を審査した。仕様3件のハッシュは Phase A と一致し、審査前後の HEAD と作業ツリーの digest も一致した。

- 合否担当は anthropic / claude-opus-5-5 / medium、billing_tier=subscription。終了0、全6観点の確認完了、P0〜P3 はすべて0件。修正・再審査なし。
- 通常追加なし。Gemini は CTO のブラウザ操作停止指示により予約・送信せず未取得。実機操作と配布は未実施。
- 証跡は `.workbench/final-quality-gate/queue-hold/attempts/01/` の review.json、review.meta.json、review.check.json、review.recheck.json、tests/manifest.json、tests/manifest.check.json。審査とテストの再検証は同一 SHA でともに pass。

| 検証 | 終了コード |
|---|---|
| `uvx pytest -q tests` | 0 |
| `REVIEW_CONTRACT_DIR="$HOME/.agents/libexec/review-contracts" REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract` | 0 |
| `ruff check src tests` | 0 |
| `node --test tests/pi_extensions/` | 0 |
| `git diff --check 0cf6f5f91e3a7b3d6d2307cc611f2f4813ad5ffe HEAD` | 0 |
| `git diff --check` | 0 |
