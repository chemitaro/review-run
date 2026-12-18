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
