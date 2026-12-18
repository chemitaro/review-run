# Gemini 共有キューの開始保留 — 実装計画

## 順序・依存

review-run の1 PR。仕様担当は実装しない。Phase B は1セッションで S1 → S2 → S3 → S4 を順に実施する。方式の判断には現行ソースと旧版の隔離観測で足りるため sdd。全経路が同じロックと選考処理を使い、既存の fake と実パイプで一緒に検証できる。全手順が完了するまで配布しない。

## 実装step

各手順で対象の失敗を先に確認し、最小変更で通して整理する。表の `-k` は新規テストの命名に使う。関連する既存例を残し、結果とコミットを記録する。

| ID | 振る舞い | 受け入れ条件 | 観測 | 検証 | 完了条件 | レビューの区切り |
|---|---|---|---|---|---|---|
| S1 | 保留中は新規枠を渡さず、解除で選考を再開する | AC2、3、5、7 | D2〜3 の印、Queue、パイプ | `uvx pytest -q tests/test_review_queue.py tests/test_browser_queue.py -k hold_admission` | 競合の両順序で境界が守られ、解除後に元の列で進む | なし |
| S2 | 保留中も同じ要求を回収できる | AC6 | D4 の系列、実 validator と fake、借用 | `uvx pytest -q tests/test_google.py tests/test_browser_queue.py tests/test_review_queue.py -k hold_recovery` | 再送・ゲート再開なし、既存枠の継続と回収枠の計数が一致 | なし |
| S3 | 共有状態を1行で操作・照会できる | AC1、2、7 | D1〜2 の公開 CLI と実ファイル | `uvx pytest -q tests/test_review_queue.py tests/test_browser_queue.py -k hold_control` | 冪等、原子的、設定不変、異常時の拒否を確認 | なし |
| S4 | 運用者が対応版でゲートの未着を正常に扱える | AC3〜7 | D3〜5 の CLI 結合、版、README | `uvx pytest -q tests/test_google.py tests/test_review_queue.py tests/test_browser_queue.py tests/test_review_run.py -k 'hold or release_version'` | 保留から期限切れと解除から進行の両経路、版と移行手順の照合が完了 | なし |

## 関門

- コードレビューの区切りはなし。最終品質ゲートは基点 `0cf6f5f91e3a7b3d6d2307cc611f2f4813ad5ffe` から S4 完了までの全差分。functional-correctness、requirements-closure に test-adequacy、reliability-recovery、compatibility-regression、integration-boundaries を加える。
- test_commands は次の順。全て同じ候補 SHA で終了0を要する。
  1. `uvx pytest -q tests`
  2. `REVIEW_CONTRACT_DIR="$HOME/.agents/libexec/review-contracts" REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract`
  3. `ruff check src tests`
  4. `node --test tests/pi_extensions/`
  5. `git diff --check 0cf6f5f91e3a7b3d6d2307cc611f2f4813ad5ffe HEAD`
- record_paths は `docs/specs/queue-hold/report.md` のみ。レビュー実行規則 §7 に従い `.workbench/review-records/queue-hold/report.md` に蓄積し、各引継ぎで絶対パス、SHA-256、仕様合格コミットを照合する。全審査と試験の後に記録のみを一度反映する。
- second_opinion は `none`、merge は `owner`。standard 既定。実装担当はマージしない。

## モデルと推論

依頼書とモデル方針 §2 の standard に基づく。

- 仕様化の実績は統括が起動した codex `gpt-6.3-astra` / high。
- 実装担当 impl は codex `gpt-6.3-astra` / medium。S1〜S4 を全て担当する。Python の排他と CLI を自動試験で検証できる。Phase C 担当も同じ選定基準で codex `gpt-6.3-astra` / medium。
- spec-review 合否は anthropic `claude-opus-5-5` / high。コードレビューなし。最終品質ゲート合否は anthropic `claude-opus-5-5` / medium。仕様・実装と逆の会社を選ぶ。通常追加はいずれもなし。課金経路は config.toml に委ねる。
- 常設追加は各回 google / gemini-web / neon（Gemini 4 Neon、effort 指定なし）。今回の仕様レビューでは CTO のブラウザ操作停止指示に従い、予約・起動せず未取得と記録する。以降も停止中は同様。再開許可後の新しい審査では共有キュー経由のみ。追加枠の未取得は合否を妨げず、取得した P0/P1 は修正または根拠付きで反証する。

## 検証

実データ・実ブラウザ・外部送信は使わない。各試験で一時ホームを明示し、CLI 子にも継承させる。Google 結合は既存の `tests/fake_gemini.py` と実契約を使い、新規の実契約例の名前に `real_contract` も含める。

1. **S1** 同一ホームの別プロセスを同期し、印の切替と claim の各先行順を作る。印は最初は内部操作で切り替え、S3 で公開 CLI からも試す。保留前に並ぶ未準備・準備済みと保留後の各種予約、直接利用3種を空き複数で試す。取得イベント、時刻、パイプへの lease がないこと、切断取消、解除後の優先順と未準備枠、満杯、3600秒境界、保留再設定を検証する。
2. **S2** 取得直後と子起動後に保留し、解放、正常借用と不正な借用の拒否、引継ぎ、死亡判定を確認。stalled と orphaned の各例で上位の待機が残る間に回収する。空きなしから解放、時間上限到達から失効、待機中の保留切替、系列保存失敗を含む。取得回数と active、同一 ID の run 1回と status・recover、遅着の follow_up、latest 不変、元の gate の再照会を照合する。
3. **S3** 別 cwd、別ホーム、予約別 status、引数不足、再実行、同時操作、作成・削除前後のプロセス中断と再照会、権限エラー、リンク、非空の印を試す。上限なしと書式を含む既存の上限ファイルで、操作前・中・後の有無とバイト列を比較する。異常な印でも既存枠を解放できることを確かめる。
4. **S4** 異なる時刻で登録した複数の gate と承認を別々に動かす。偽時計で300秒通知一度、各期限の直前・一致・超過、gate と承認のどちらが先に期限を観測する場合も D3 の終了値・台帳・ログを確認する。登録のみ、事前予約なし、取消、期限直前の解除、期限後の解除を含める。保留中に待ち切った場合は fake 呼出し0、解除後に取得なら送信1回。保留なしの既存試験と 0 の拒否を保ち、D5 の観測値と新版を対照し、README に操作例・回収の例外・旧版排出・切り戻しを記す。

## rollback

導入は D5 の排出・版照合後に限る。運用上の解除だけなら `review-run queue release-hold` と `review-run queue status` で false を確認する。版を戻す場合は全受付を止め、新版のまま不要な待機を cancel、実行中の完了を待ち、同版で未解決分を recover して遅着確認と snapshot の回収を終える。停止指示により回収できない場合は切り戻しを延期する。排出後に新版で解除を確認し、全利用元を旧版に揃える。保留が必要な間は旧版で受付を再開しない。上限、所有台帳、ログを手編集しない。

## exit / handoff

Phase B は各手順の差分、Red → Green の証拠、仕様との差、未解決事項を統括へ返す。Phase C は同一 SHA の審査と全試験、記録の反映、1本の PR まで。実機の停止解除と配布は別判断。旧版が残る環境での保留は保証できない。
