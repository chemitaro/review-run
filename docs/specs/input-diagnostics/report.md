# 入力診断の実施報告

## レビュー記録

2026-12-19 spec-review 合格 d8438abeede27b2f6e42c20ba5afa794e5641bd5。仕様3文書は同コミットで固定。合否担当 anthropic claude-opus-5-5 high は .workbench/spec-review/input-diagnostics/round-1.json、P0・P1・P2 は0、P3 は2（英数字の範囲と引用接頭辞の解釈）。追加 google gemini-web neon は同ディレクトリの gemini/spec-1.json、全優先度0、queue gate committed。両方 validate-review.py で valid、clean。snapshot gc の pending は空。

## Phase B 実装
開始点 bd37351a139fc24c9d78b3f156809ae521c40481 の clean な main で mac-resources --task test が ok。計画順に pytest 988件、real_contract 95件、ruff、Node 13件、diff --check が全て終了0。記録は .workbench/implement/input-diagnostics/start.md と base1〜5.log。sprat の実装開始時は仕様だけを追加した d8438ab。担当 gpt-6.3-astra / low。

### S1（AC1・2）
doc-quoted の diagnostic 欠落で Red。Stop、Google の拒否 JSON・stderr・stale 記録に検査名、ASCII 制限付きパス、入力元を追加。既存の拒否・非開示試験と previous、生成物、書込失敗などを確認。mac-resources test ok、uvx pytest -q tests/test_google.py は639件成功、ruff と diff --check 成功。
S1 commit d7e17def59f9b99ace3b6abfed7395f5177ee662。

### S2（AC3）
固定例の旧新 preview と単体の2件で Red。引用開始位置から終端までの長さとバイト列を照合。別パス、前後の付加、エスケープ、別引用、接頭辞、同居代入・環境変数・既知トークンの拒否を維持。mac-resources test ok、uvx pytest -q tests/test_google.py は641件成功。
S2 commit 23ebbdddc7a8f97fa0a65a95520cff2177bb1b69。

### S3（AC4）
版テストの旧表示 0.8.1 で Red。CLI とパッケージを 0.8.2 に揃え、uvx pytest -q tests/test_review_run.py -k release_version_matches_package_metadata は1件成功。README 差分で診断の出力先、各項目、伏字、対象外、固定例の限界を照合。ruff check src tests、git diff --check bd37351 HEAD 成功。仕様3文書に差分なし。実機 Gemini、レビュー、ゲート、PR、push は実施していない。
S3 commit 18dfdf50583298602fc94d4e31121e3a32ea5b5b。

## Phase C 最終品質ゲート
18dfdf50583298602fc94d4e31121e3a32ea5b5b で合格。開始点からの全差分を claude-opus-5-5 medium が6観点で確認し、P0〜P3 は各0件。計画の試験5件は全て終了0。レビューと試験記録は同じ SHA で検証済み。
追加の Gemini は preview が unsafe_input（終了20）で拒否され、未送信。予約は取り消した。統括の確認では tests/test_google.py の変更前後がともに private_key 検査に一致した。計画どおり追加レビューの未取得は合否に含めていない。
