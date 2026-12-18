---
種別: 実装計画書
ID: secret-pattern
タイトル: Gemini の入力検査の誤検知を減らす
最終更新: 2026-12-18
依存: ["requirement.md", "design.md"]
---

# Gemini の入力検査の誤検知を減らす実装計画

## 順序・依存

PR #27 の同じ `secret-pattern` ブランチで続ける。全体の基点は `4d324419326e9a0b77fffb1cc73b5f552964719b`。旧仕様 `657579f` の S1 → S2 → S3 は `c3351f4` までに完了した。下表の S1〜S3 と T1〜T3 は当時の範囲を示す。改訂版の合格コミット・3文書と引き継いだ報告の SHA-256 を照合し、追加分は Phase B の1セッションで S4 → S5 → S6 の順に進める。既存の `test_snapshot_input_deleted_secret` は入力も検証も変えない。各段階で関連する試験を先に追加し、振る舞いを変える例で Red を確認して最小変更で Green にする。現状維持の例は先に成功を記録し、失敗を作るために製品を壊さない。

## 実装step

|ID|振る舞い|受け入れ条件|観測方法|検証|完了条件|レビューの区切り|
|---|---|---|---|---|---|---|
|S1|秘密の形だけを拒否する|AC1・AC2 の単体、AC4|text_only に対する値表と長大入力|T1|全行と境界、既存3件、末尾一致が通り、D5 を説明できる|なし|
|S2|同じ範囲を送信前に検査し、値を漏らさずに止める|AC1〜AC3|一時 Git、preview、fake、検査の呼び出し記録|T2|N01 の差分は成功し、7地点を確認、拒否時は非開示・未送信|なし|
|S3|利用者が送信前に保護の限界を確認できる|AC1〜AC4|README の記述と値表・CLI の結果を突き合わせる|T3|対応付けや接頭辞付き引用値の判定境界、非開示、未知の接頭辞などの見逃しと手動確認が明記され、版と出力は不変|なし|
|S4|通常パスでも環境変数行を止め、型と小文字の代入・引数を通す|AC1〜AC5|text_only、差分と制御 JSON の preview、fake|T4|P28 と N01 の対、全表、JSON、長大入力と非開示を確認|なし|
|S5|名前で .env* の内容を遮断する|AC3・AC6|一時 Git の変更名、指定文書と制御ファイル、fake|T5|削除・改名元を含む各入口で期待した理由・code で拒否し未送信|なし|
|S6|利用者が修正版と手動確認の範囲を識別できる|AC7|版試験、README と D6〜D8 の照合|T6|0.8.1 の一致と説明を確認し、報告に版を記録|なし|

## 検証

- T1　`uvx pytest -q tests/test_google.py -k 'sensitive or snapshot_input_deleted_secret'`。新規単体試験名には sensitive を含める。要件表の全 ID を pytest でパラメータ化し、code 20・64 の両方を通す。N01〜06 の既存誤検知と P10 の既存見逃しを Red にする。入力は合成値のみ。新しい一致例は構成要素を実行時に組み合わせ、ソース自体が検査例に一致しないようにする。
  - D1 の大小・公開鍵、D2 の全区切りと引用値・裸の値・参照の組合せ（P21〜22、N25〜26 を含む）、全別名・前後境界・CRLF とタブ・改行 JSON・比較・型付き代入、D3 の全接頭辞・引用形式で非空と空、直後が引用でない参照、置換記号（P23〜27、N27〜29 を含む）、未閉じ引用・偶数奇数のエスケープ・置換記号の部分一致・裸の15/16文字・末尾パディング・数値・属性と添字、D4 の全接頭辞で本体15/16/17文字・大小・左境界・記号のみ・識別子との優先順を追加する。通過候補の後の一致も各規則で確認する。
  - 別プロセス内で空白列、単一行の未閉じ引用とエスケープ列、区切りのないキー代入の反復、接頭辞の反復（本体条件を満たさないもの）、PEM 修飾部だけの長い行をそれぞれ 64 KiB と 1 MiB で生成。たとえば接頭辞は `ghp_` の直後に下線列を続け、空白で区切って反復する。各不一致と、改行を挟み P01 を末尾に置いた一致を検査する。入力の生成も子で行い、1種類・1サイズあたり両判定を合わせて timeout 10秒、超過・異常終了・誤判定は失敗。時間は暴走防止の上限で、線形性は D5 と実装の区間ごとの走査回数の照合でも確認する。
- T2　`uvx pytest -q tests/test_google.py`。同ファイルの repo、fake、cli を使い、正常な spec・code・quality-gate の preview で設計の表を照合する。複数範囲、追加・修正・削除、空差分、canonical、明示・自動 note、seal の再検査を含む。通常の型注釈だけを含む差分は終了0。秘密の形を指定文書、制御入力、変更前だけ、変更後だけ、削除だけ、note に個別に置いた場合は終了20、error は unsafe_input、fake の calls・sends なし。エラー検証は固有の合成値部分だけでも漏れを検出する。既存 cli は stdout だけを JSON にして stderr を捨てるため、非開示試験では同じ fake 設定で main の両出力を直接捕捉し、例外文字列・生成された診断記録も照合する（自分で置いた入力を除く）。不正 UTF-8 と秘密が共存なら引数 code、秘密と NUL なら20、NUL 単独なら引数 code を直接試す。
- T3　`git diff --check 4d32441` と `git diff 4d32441 -- README.md`。説明と表を照合し、実在する値、公開ホスト名、メールアドレスを追加しない。実機接続、実送信、配布作業は行わない。

### 改訂時の検証

- T4　T1・T2 のコマンドを使う。`tests/test_google.py` の sensitive_examples に P28〜32・N30〜35 を追加し、両 code で **`DB_PASSWORD=hunter2` は止まり、`api_key: str` は通る** ことを対で検証する。P28 の見逃しを Red にし、N01・N08 と小文字の正常系を保つ。既存の表・検査順・非開示試験を残す。
  - 各対象語の先頭・中間・末尾一致、差分の追加・削除・文脈、字下げ、export とタブ、BOM、各改行と終端、空白だけの右辺、空の両引用、引用内空白、マスク、比較と同形の値、対象語なし・小文字混在・名前直後の空白・行途中、後続行の一致を含める。T1 の長大入力条件で長い大文字名の不一致と末尾 P28 も試す。
  - 通常パスの差分（新・旧のみ・削除）、packet と campaign の objective（単独・JSON でエスケープされた改行の後）、入れ子の文字列値を個別に検証する。P28 は unsafe_input 20、正常な差分と objective では N01・N30・N31 が通る。入れ子は collect の制御入力検査で確認する。拒否時は T2 と同じく両出力・例外・診断と fake の calls・sends を確認する。
- T5　`uvx pytest -q tests/test_google.py`。D7 の全入口で、本文には単独なら通る N34 を使い（制御ファイルは有効な JSON の objective に置く）、`.envrc` の素通しを Red にする。`.env`、`dir/.ENV.dev`、`.env.example`、`.envlocal`、`.environment/file`、空ファイル、対照の `x.env` を含める。差分では追加・修正・削除・通常名への改名と previous のみに残る場合を作る。パス検査で対象 blob の読み出し前に止まること、documents・authority_paths、packet・campaign 自体と note でも D7 の理由・code になること、T2 の非開示・未送信を確認する。入力自体は診断記録から除く。新規の .env* は一時 repo 内だけで扱う。
- T6　`uvx pytest -q tests/test_review_run.py -k release_version_matches_package_metadata`。期待値を先に更新し旧版での失敗を確認。D8 の2か所を更新し、表示と project.version、定数を照合する。`git diff --check c3351f4` と `git diff c3351f4 -- README.md` で D8 と照合する。T3 の禁止事項を継続する。

## 関門

- 区切りはなし。最終品質ゲートは全体の基点から S6 の最終コミットまでの全差分。改訂前の合格を流用せず、同一 SHA で再審査する。
- functional-correctness、requirements-closure に test-adequacy、security-baseline、performance-capacity、compatibility-regression を加える。検査範囲、値の非開示、走査量、従来の終了コードを確認する。
- test_commands は同一 SHA で順に実行し、すべて終了0を求める。
  1. `uvx pytest -q tests`
  2. `REVIEW_CONTRACT_DIR="$HOME/.agents/libexec/review-contracts" REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract`
  3. `ruff check src tests`
  4. `node --test tests/pi_extensions/`
  5. `git diff --check 4d32441 HEAD`
- record_paths は `docs/specs/secret-pattern/report.md` のみ。レビュー実行規則 §7 に従い、改訂分は `.workbench/review-records/secret-pattern-revision/report.md` に蓄積する。全レビュー・試験合格後に過去の記録を保って改訂分だけを追記し、記録だけを一度コミットする。
- second_opinion は `none`。merge は `owner`。いずれも standard の既定。

## モデルと推論

統括の依頼と 2026-12-18 のモデル方針 §2 の standard 欄に従う。

- 仕様化は初回・改訂とも統括が起動した codex `gpt-6.3-astra` / high（設定の記録）。実装は行わない。
- Phase B の impl は codex `gpt-6.3-astra` / medium。テストで確かめられるバックエンド修正で、旧 S1〜S3 の割当は変更せず、追加 S4〜S6 は同じ設定の改訂担当1セッションが連続して全て担当する。Phase C の進行も同じ選定理由で codex `gpt-6.3-astra` / medium。
- spec-review の合否は anthropic `claude-opus-5-5` / high。コードレビューの区切りはなし。最終品質ゲートの合否は anthropic `claude-opus-5-5` / medium。いずれも通常の追加はなし。合否担当は作成側と別会社で、課金経路は review-run の config.toml に任せる。
- 常設の追加枠は google / gemini-web / `neon`（Gemini 4 Neon、推論指定なし）。CTO の停止指示により使用せず、未取得と記録する。2026-12-18 09:47 UTC 以降 HUMAN_VERIFICATION_REQUIRED。予約・接続・送信をしない。

## rollback と引き継ぎ

見逃しが判明したら対象の送信を止め、値を残さず統括に報告する。必要なら本 PR だけを revert し、従来の誤検知が戻ることを明記する。外部への開示は revert で取り消せない。Phase B は検証結果・各コミット・残る制約と報告のパスおよびハッシュを渡す。Phase C は全件とレビューの合格後に記録を反映し、PR #27 をマージ担当へ引き継ぐ。
