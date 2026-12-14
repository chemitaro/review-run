# Gemini Web adapter の報告

## レビュー記録

2026-12-13、standard。branch は chemitaro/gemini-web-adapter、phase_a_base は 3e5d690。主レビューは review-run run --kind spec、anthropic claude-opus-5-5 / high。課金は設定に委ねた。

|回|対象 commit|結果|exit|P0/P1/P2/P3|
|---|---|---|---|---|
|1|726d2b7a9bc497170c8cf1501cfce0d09235ac95|.workbench/spec-review/gemini-web-adapter/round-1.json|10|0/1/2/0|
|2（--resume、合格）|2df1ee5aaf4556d5d511e4ccb736bb0d16fd0779|.workbench/spec-review/gemini-web-adapter/round-2.json|0|0/0/2/0|

- 両回とも validate-review.py で再検証し、対象 SHA と終了値が一致。初回の回収不能時に系列が止まる P1 は D3/D4 と計画の修正で解消した。
- P2 は記録のみ。未追跡の packet を repo 直下に置く例は dirty になり得るため .workbench を使える。spec 再評価で差分を渡すパスの範囲は明文化されていない。
- Gemini は両回未取得。仕様3文書の外部送信について内部情報の共有に対する明示承認がないため自動承認審査が拒否し、再試行しなかった。
- 既存検証は実契約必須の pytest 286件、Node 9件、ruff、wheel ビルドと prior-obligations.md 同梱、git diff --check が成功。U1 への変更要望なし。実装・実機確認・U3 切替は未実施。

### 仕様改訂の再レビュー（2026-12-13）

- 対象 commit は e23435b425d2bee27736eccf7a530e58b0e8c642。前回と同じ review-dir で --resume を1回実行し、.workbench/spec-review/gemini-web-adapter/round-3.json が合格（exit 0、P0/P1/P2/P3 は 0/0/2/0）。validate-review.py で対象 SHA と結果を再確認した。P2 は前回と同じ2件。統括の指定により Gemini レビューは実施していない。
- `uvx pytest -q tests` は409件成功。`ruff check src tests` と `git diff --check` も成功。

## 逸脱と判断

統括の指定により specify の Opus 限定記述よりも 2026-12-12 の本人判断を反映した policy.md を優先し、仕様化は Codex GPT-6.3 Astra / high、主レビューは Opus 5.5 / high とした。

今回の仕様改訂も統括の指示で同じ選定方針を適用し、Codex で実施した。セッション設定と step の割当は変更なし。

## Phase B 実装記録

開始 4a21323。合格後の仕様差分なし。U1 78b8cab の D-01/02/07 を参照。開始時の関門1〜6は pytest 286件、実契約10件、ruff、Node 9件、wheel、差分検査が成功。uvx の一時領域への書込み制約は権限付き実行で解消。詳細は .workbench/implement/gemini-web-adapter/start.md。各行の検証は uvx pytest -q tests -k google_<名称>、ruff check src tests、git diff --check。各 SHA は次の記録で追記する。

- S1 route。候補生成の KeyError と不正指定の受理を確認後、19件成功。auto の順序を維持し Google の実行は S8 まで閉じる。
- S1 72cc750。S2 input。adapter 未実装と改名前の秘密名の見逃しを再現。3 kind、旧名・非テキスト・パス拒否、メモと写しの改変を含む13件成功。digest 故障注入は S7 でも実施。
- S2 e89a876。S3 prior。台帳からの復元未実装を確認後、3件成功。最新と3ファイルの欠落を拒否し、未取得後の元添字と実契約の4種類を照合。
- S3 ca6030f。S4 reserve。排他予約未実装から6件成功。別プロセスの flock 競合、未完中の別出力、台帳欠落、明示会話と位置上限を確認。
- S4 cf340b2。S5 transport。未実装と schema=true の誤受理を確認後、41件成功。Node の固定ベクトル、独立 fake の run/status/recover、終了0・2〜13、証拠の改変を照合。
- S5 caa1519。S6 answer。未実装と処分欠落の受理を再現後、3件成功。実 validator の0/10、欠落・重複・同一 blocker・添字と読取証拠を確認。gate 全義務の通し検証は S8。
- S6 588b31a。S7 publish。公開未実装、変更後の誤採用、放棄未実装を再現後、11件成功。回答・公開3点・latest・放棄の中断と再表示、衝突、digest 不明、改変を検証。
- S7 dbe8046。S8 real_contract。CLI 未接続の64から、3 kind の通常出力・--output、10 → 読取不足20 → 継続0、実 validator の処分欠落拒否、同じ承認による2プロセス競合、送信前後の中断、status と recover、放棄・遅着・新会話の引継ぎまで確認した。初回の -k google_real_contract は21件成功。追加で回収失敗後の新しい試行 ID、内容 pin と HEAD の差異、台帳だけを無視する設定、差分名とメモの衝突を Red → Green で確認。最終の実契約必須検査は既存10件と今回22件が成功。

### S8 完了時の検証

計画の test_commands を実行した。途中の全405件・実契約31件も成功。最終結果は次のとおり。

|番号|検査|結果|
|---|---|---|
|1|`uvx pytest -q tests`|409件成功、skip なし|
|2|`REVIEW_CONTRACT_DIR="$HOME/.agents/libexec/review-contracts" REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract`|32件成功、skip なし|
|3|`ruff check src tests`|成功|
|4|`node --test tests/pi_extensions/`|9件成功|
|5|`uv build --wheel --out-dir .workbench/build`|成功。zipfile で google.py、backends/gemini_web.py、prompts/*.md 全8件のバイト一致を確認|
|6|`git diff --check`|成功。開始 SHA からの検査も成功|

run --help、recover --help、config.example.toml の load_user_config を直接確認。fake 以外での送信は行っていない。

### 判断と引継ぎ

- 申請時の引数を照合するため preview と承認値を除いた引数の指紋を記録する。
- S9 は別依頼。U1 正本 78b8cab（iss-00043）の Task v2・会話継続・必須チップ・回収に対応し、本人環境の実機確認を終えた版を使う。Node 24 以上、専用 Chrome Beta、日本語 UI、ログイン、Desktop Commander、browser status、doctor --kind task、同一 GEMINI_WEB_CLI_HOME と実行版を確認する。Google の明示指定、neon、購読枠、effort なしで無害な検証用 repo を使い、計画の初回・継続・中断回収を確認する。実機での長さや連携成立は未確認。旧入口での再送は禁止。最終品質ゲート・push・PR・移行は未実施。
- S8 の実装 commit は 298fbf28fa4a1324f09c1eac94c9cfc4523784bb。S1〜S8 の各実装 commit 直後に作業ツリーが clean であることを確認した。

### S9 実機確認（未完、送信判定で停止）

- U2 は `76426bf`、指定された U1 作業ツリーの実行版は PR #44 の `0c8a7a2`。依頼書に併記された `17e1485` は `src/main.ts` を含まない。Node 26.15.0、専用 Chrome Beta（9224）、既定の記録ルートを使用。browser status は running、doctor --kind task は logged_in、neon は available かつ選択済み。
- 架空の仕様1件だけを含む検証用 repo（`4c93be0`）で packet v2 を作成し、preview の manifest、prompt、写しを全件照合した。Google、gemini-web、neon、購読枠、effort 指定なしで初回を1回実行。U1 の送信前の履歴は質問・回答とも0件で、Desktop Commander のチップは tool=true。初回は submitted で RECOVER_AMBIGUOUS（U1 終了6、U2 終了20）。
- U1 status でも RECOVER_AMBIGUOUS、同じ review-dir の review-run recover でも SUBMISSION_UNCONFIRMED（終了20）。ともに sent=unknown のため停止した。送信試行1回、実送信数は不明、再送・継続は0回。検証済み回答は0件。会話・位置・回答・回答側の SHA・latest の照合、連携による読取、変更後の再 pin と継続、2問目の中断回収は未確認。回収用の状態を保持し、統括へ引き継ぐ。

### S9 修正版での初回回収（未完）

- 統括から、U1 側の調査で初回の実送信1回と回答完了を確認したとの連絡を受けた。U2 `9cf78d7`、U1 `6d471e2` で、初回と同じ request_id・review-dir・記録ルートを使い、`review-run recover` を1回実行した。
- 内部の status と recover はともに `SUBMISSION_UNCONFIRMED`、`sent=unknown`。U1 recover は終了6、U2 は終了20、phase は reserved、検証済み回答は0件のまま。U2 では初回の送信と回答を確定できなかったため、記録を保持して停止した。追加送信は0回。再 pin・継続・2問目の中断回収と各結果の照合は未実施。

### S9 新系列での実機確認（合格）

- 統括の指示により、旧依頼は関連処理の終了を確認し、指定理由で `recover --abandon` を実行した（終了20、abandoned、recoverable=false）。旧系列と U1 記録を保持した。同じ対象の再送を避け、同じ検証用 repo で架空仕様を変更して新系列を開始した。
- U2 `c9df0a7`、U1 `6d471e2`、Node 26.15.0、同一の既定記録ルートを使用。専用 Chrome Beta（9224）は running、Task は logged_in、neon は選択済み。両回とも packet v2 を pin し、preview の manifest、prompt、全ての写しを確認してから承認した。
- 初回 `66cc381` は検証済み fail（終了10）。表記を変更して `a1e877b` に commit・再 pin 後、差分と前回の義務を含めて `--resume` で継続した。2問目の U1 status が sent になった後に U2 だけを SIGTERM で中断した。U1 の終了0と回答保存を確認した時点で pending=2、latest=1。同じ系列で `review-run recover` を1回実行し、検証済み pass（終了0）、pending なし、latest=2 になった。
- 同一会話の位置1・2、各送信前の質問・回答数（0組、1組）、両回の Desktop Commander チップ、U1 回答の SHA-256 と result、各回の対象 commit と reviewed_sha、latest.meta.json と各確定時の meta の一致を確認した。新系列の U1 run は各1回、計2送信。中断後は status と recover のみで再送なし。統括確認済みの旧系列1回を含めて計3送信。
- 継続時の prompt には白紙セッションへの引き継ぎを前提とする説明が含まれていた。実際は同じ会話の2問目で resumed=true。今回の実機確認では文面を変更していない。Phase C は未実施。

### Phase C 最終品質ゲート（合格）

- S9 で見つかった継続時の説明を d9a657c で修正した。初回の fake 回答後の preview で継続時だけ白紙セッションの案内が残る失敗を再現し、修正後は継続・新規とも合格した。
- 3e5d690 からの全差分を openai gpt-6.3-astra / medium で確認した。第1回は d9a657c で検査6件合格、レビュー P1 7件。7e63f2b で新規回収と保存済み再生の区別、未送信の矛盾と中断時の扱い、公開中の拒否からの復旧、契約依存ファイルの固定、既存 provider の slug 互換性を修正した。
- D4 のモデル要件を維持した。U1（chemitaro/gemini-web-cli#44、95c8467）が送信前のモデル選択を保存し、新規回収時にも返すことをソースで確認した。fbf0380 で fake と利用説明を更新。選択証拠のない旧記録で selected=null となる回答は採用しない。S9 は保存済み回答の再生を実機確認した。新規回収は fake で確認し、Phase C では実送信していない。
- 第2回の合格 commit は `fbf0380f26229c81c2153b9a945a507c89825683`。同じ会話を継続し全7観点を評価、前回7件解消、P0〜P3 は各0件。全テスト424件、実契約44件（skip なし）、ruff、Node 9件、wheel ビルドと adapter・prompts の内容照合、git diff --check が同一 commit で成功した。記録は `.workbench/final-quality-gate/gemini-web-adapter/closure.md` に保存する。
