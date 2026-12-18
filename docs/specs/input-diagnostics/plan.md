# 入力診断の実装計画

## 実装step
開始点 bd37351a139fc24c9d78b3f156809ae521c40481。仕様合格後、実装担当がベースラインを採り、以下を順に TDD で進める。変更例は Red → Green、既存の拒否例は成功維持を記録する。各段の対応試験成功で次へ進む。

1. S1（D1、AC1・2） tests/test_google.py で検査名全種、制御入力と復号後、未追跡、危険名・絶対名、旧新・削除・previous、patch、note、生成物、承認時の既存失敗記録を検証。合成値と本文が両出力と診断記録に出ず、終了コード・未送信を保つ。stderr 書込失敗も試す。uvx pytest -q tests/test_google.py。
2. S2（D2、AC3）同じ試験コマンド。固定例を含む旧新の preview 成功、別のパス、値内の前後への付加、引用形式違い、同居する代入、環境変数、既知トークンの拒否を確認。実値は使わず、試験ソース自体にも検出対象の連続した秘密例を書かない。
3. S3（D3、AC4）uvx pytest -q tests/test_review_run.py -k release_version_matches_package_metadata と README の差分確認。版、CLI 表示、契約の一致で完了。

## モデルと推論
policy.md §2 standard。仕様は起動時指定 codex gpt-6.3-astra / medium。実装は検証可能なバックエンド変更のため impl 1セッション（codex gpt-6.3-astra / low）が S1〜S3 全てを担当。Phase C は別の codex gpt-6.3-astra / low。仕様の合否は anthropic claude-opus-5-5 / high、最終の合否は同モデル / medium。いずれも作成担当と別会社。常設追加は両方 google gemini-web neon、effort なし。未取得時は理由を記録し合否から分離。

## 関門
- コードレビュー区切りなし。最終品質ゲートは開始点から実装完了までの全差分。functional-correctness、requirements-closure、security-baseline、test-adequacy、compatibility-regression、performance-capacity を確認する。
- second_opinion は none。merge は owner（CTO）。record_paths は docs/specs/input-diagnostics/report.md のみ。合格までは .workbench/review-records/input-diagnostics/report.md に保存し、合格後に記録のみコミット。PR の checks と review を確認しマージはしない。
- test_commands は mac-resources で負荷を確認して逐次実行し全て終了0を求める。
  1. `uvx pytest -q tests`
  2. `REVIEW_CONTRACT_DIR="$HOME/.agents/libexec/review-contracts" REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract`
  3. `ruff check src tests`
  4. `node --test tests/pi_extensions/`
  5. `git diff --check bd37351 HEAD`
