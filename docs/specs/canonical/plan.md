# 計画
## 実装step
- S1　AC1〜3。登録した一時正本で preview、承認、結果、再評価、改変拒否を TDD で実装。uvx pytest -q tests/test_google.py で受理と拒否の両方、送信数と記録が一致すれば完了。区切りなし。
- S2　AC4。README と配布版を更新。uvx pytest -q tests/test_review_run.py -k release_version で CLI と package の一致を確認し、試行結果を記録。区切りなし。
## モデルと推論
統括の単独作業指定で仕様、全 step とゲート実行は codex gpt-6.3-astra high。仕様と最終審査は policy §2 の strict に従い合否 anthropic claude-opus-5-5 high、追加 openai gpt-6.3-astra high、別枠で google gemini-web neon（effort なし）を並行実行。

## 関門
途中のコードレビュー区切りなし。最終品質ゲートは開始点から全差分、機能、要件、テスト、互換性と入力境界。second_opinion は review-run、merge は owner（CTO）、record_paths は docs/specs/canonical/report.md。
開始点 2988a951581e0ea4e5a51e3575699706125628e6。
test_commands
- `uvx pytest -q tests`
- `REVIEW_CONTRACT_DIR="$HOME/.agents/libexec/review-contracts" REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract`
- `ruff check src tests`
- `node --test tests/pi_extensions/`
