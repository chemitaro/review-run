---
種別: 実装計画書
ID: secret-pattern
タイトル: Gemini の入力検査の誤検知を減らす
最終更新: 2026-12-18
依存: ["requirement.md", "design.md"]
---

# Gemini の入力検査の誤検知を減らす実装計画

## 順序・依存

1 PR、Phase B は1セッション。基点は `4d324419326e9a0b77fffb1cc73b5f552964719b`。合格した仕様3文書と引き継いだ報告の SHA-256 を照合してから S1 → S2 → S3 の順に進む。既存の `test_snapshot_input_deleted_secret` は入力も検証も変えない。各段階で関連する試験を先に追加し、振る舞いを変える例で Red を確認して最小変更で Green にする。現状維持の例は先に成功を記録し、失敗を作るために製品を壊さない。

## 実装step

|ID|振る舞い|受け入れ条件|観測方法|検証|完了条件|レビューの区切り|
|---|---|---|---|---|---|---|
|S1|秘密の形だけを拒否する|AC1・AC2 の単体、AC4|text_only に対する値表と長大入力|T1|全行と境界、既存3件、末尾一致が通り、D5 を説明できる|なし|
|S2|同じ範囲を送信前に検査し、値を漏らさずに止める|AC1〜AC3|一時 Git、preview、fake、検査の呼び出し記録|T2|N01 の差分は成功し、7地点を確認、拒否時は非開示・未送信|なし|
|S3|利用者が送信前に保護の限界を確認できる|AC1〜AC4|README の記述と値表・CLI の結果を突き合わせる|T3|対応付けや接頭辞付き引用値の判定境界、非開示、未知の接頭辞などの見逃しと手動確認が明記され、版と出力は不変|なし|

## 検証

- T1　`uvx pytest -q tests/test_google.py -k 'sensitive or snapshot_input_deleted_secret'`。新規単体試験名には sensitive を含める。要件表の全 ID を pytest でパラメータ化し、code 20・64 の両方を通す。N01〜06 の既存誤検知と P10 の既存見逃しを Red にする。入力は合成値のみ。新しい一致例は構成要素を実行時に組み合わせ、ソース自体が検査例に一致しないようにする。
  - D1 の大小・公開鍵、D2 の全区切りと引用値・裸の値・参照の組合せ（P21〜22、N25〜26 を含む）、全別名・前後境界・CRLF とタブ・改行 JSON・比較・型付き代入、D3 の全接頭辞・引用形式で非空と空、直後が引用でない参照、置換記号（P23〜27、N27〜29 を含む）、未閉じ引用・偶数奇数のエスケープ・置換記号の部分一致・裸の15/16文字・末尾パディング・数値・属性と添字、D4 の全接頭辞で本体15/16/17文字・大小・左境界・記号のみ・識別子との優先順を追加する。通過候補の後の一致も各規則で確認する。
  - 別プロセス内で空白列、単一行の未閉じ引用とエスケープ列、区切りのないキー代入の反復、接頭辞の反復（本体条件を満たさないもの）、PEM 修飾部だけの長い行をそれぞれ 64 KiB と 1 MiB で生成。たとえば接頭辞は `ghp_` の直後に下線列を続け、空白で区切って反復する。各不一致と、改行を挟み P01 を末尾に置いた一致を検査する。入力の生成も子で行い、1種類・1サイズあたり両判定を合わせて timeout 10秒、超過・異常終了・誤判定は失敗。時間は暴走防止の上限で、線形性は D5 と実装の区間ごとの走査回数の照合でも確認する。
- T2　`uvx pytest -q tests/test_google.py`。同ファイルの repo、fake、cli を使い、正常な spec・code・quality-gate の preview で設計の表を照合する。複数範囲、追加・修正・削除、空差分、canonical、明示・自動 note、seal の再検査を含む。通常の型注釈だけを含む差分は終了0。秘密の形を指定文書、制御入力、変更前だけ、変更後だけ、削除だけ、note に個別に置いた場合は終了20、error は unsafe_input、fake の calls・sends なし。エラー検証は固有の合成値部分だけでも漏れを検出する。既存 cli は stdout だけを JSON にして stderr を捨てるため、非開示試験では同じ fake 設定で main の両出力を直接捕捉し、例外文字列・生成された診断記録も照合する（自分で置いた入力を除く）。不正 UTF-8 と秘密が共存なら引数 code、秘密と NUL なら20、NUL 単独なら引数 code を直接試す。
- T3　`git diff --check 4d32441` と `git diff 4d32441 -- README.md`。説明と表を照合し、実在する値、公開ホスト名、メールアドレスを追加しない。実機接続、実送信、配布作業は行わない。

## 関門

- 区切りはなし。最終品質ゲートは基点から S3 の最終コミットまでの全差分。
- functional-correctness、requirements-closure に test-adequacy、security-baseline、performance-capacity、compatibility-regression を加える。検査範囲、値の非開示、走査量、従来の終了コードを確認する。
- test_commands は同一 SHA で順に実行し、すべて終了0を求める。
  1. `uvx pytest -q tests`
  2. `REVIEW_CONTRACT_DIR="$HOME/.agents/libexec/review-contracts" REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract`
  3. `ruff check src tests`
  4. `node --test tests/pi_extensions/`
  5. `git diff --check 4d32441 HEAD`
- record_paths は `docs/specs/secret-pattern/report.md` のみ。レビュー実行規則 §7 に従い、全レビュー・試験合格まで `.workbench/review-records/secret-pattern/report.md` に追記し、その後に記録だけを一度コミットする。
- second_opinion は `none`。merge は `owner`。いずれも standard の既定。

## モデルと推論

統括の依頼と 2026-12-18 のモデル方針 §2 の standard 欄に従う。

- 仕様化は統括が起動した codex `gpt-6.3-astra` / high（設定の記録）。実装は行わない。
- Phase B の impl は codex `gpt-6.3-astra` / medium。テストで確かめられるバックエンド修正で、S1・S2・S3 を連続して全て担当する。Phase C の進行も同じ選定理由で codex `gpt-6.3-astra` / medium。
- spec-review の合否は anthropic `claude-opus-5-5` / high。コードレビューの区切りはなし。最終品質ゲートの合否は anthropic `claude-opus-5-5` / medium。いずれも通常の追加はなし。合否担当は作成側と別会社で、課金経路は review-run の config.toml に任せる。
- 常設の追加枠は google / gemini-web / `neon`（Gemini 4 Neon、推論指定なし）。CTO の停止指示により使用せず、未取得と記録する。2026-12-18 09:47 UTC 以降 HUMAN_VERIFICATION_REQUIRED。予約・接続・送信をしない。

## rollback と引き継ぎ

見逃しが判明したら対象の送信を止め、値を残さず統括に報告する。必要なら本 PR だけを revert し、従来の誤検知が戻ることを明記する。外部への開示は revert で取り消せない。Phase B は検証結果・各コミット・残る制約と報告のパスおよびハッシュを渡す。Phase C は全件とレビューの合格後に記録を反映し、PR 1本をマージ担当へ引き継ぐ。
