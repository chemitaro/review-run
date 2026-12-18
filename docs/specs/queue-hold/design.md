# Gemini 共有キューの開始保留 — 設計

## D1 方式とインターフェース

共有ホーム直下の空の通常ファイル `queue-hold` を保留の印にする。期限なし、ホームにつき1つ、参照カウントなし。最後に成功した指定が有効。上限と独立させ、設定の退避、書き戻し、同時編集の上書きを不要にする。`starts_per_hour=0` は旧版で全取得が失敗し、回収にも影響するので採用しない。所有台帳に制御用の擬似予約も入れない。

| 操作 | 終了0の標準出力（JSON 1件） |
|---|---|
| `review-run queue hold` | `{"hold":true}` |
| `review-run queue status` | 現在の `{"hold":true}` または `{"hold":false}` |
| `review-run queue release-hold` | `{"hold":false}` |
| `review-run queue status --review-dir "$dir" --ticket "$ticket"` | 既存の予約情報に同じ時点の真偽値 `hold` を追加 |

`src/review_run/cli.py` の choices と help を更新。`review_queue.command` で全体操作を review-dir 検証より前に処理し、Git 外でも同じ `home()` を使う。全体 status は ticket と review-dir が両方省略のときだけ。片方のみや空値は従来の引数エラー。hold と release-hold に予約用引数を添えた場合は変更前に終了64。予約別 status は既存の系列照合を保つ。gate や browser の JSON、匿名ログの形式は変えない。

## D2 排他と障害

`Queue.edit` から既存の `review-owners.lock` の取得・解放を共通化し、非ブロッキング指定も維持する。全体操作はこの排他だけで行い、台帳を開かず、掃除も発火させない。予約別 status は edit 内で状態と印を一緒に読む。ロックを二重に取らない。待機、子の完了待ち、系列ロック取得を排他内に持ち込まない。

- 印は `lstat` で確認し、不在だけを解除とする。保留は `O_CREAT|O_EXCL|O_WRONLY|O_NOFOLLOW`、mode 0600 で空ファイルを作り閉じる。解除は確認した印を unlink。作成と削除そのものが切替点で、内容の追記や一時的な解除はない。同じ状態への操作は確認だけで成功。プロセス終了後も状態を保持する。電源断への永続性保証は加えない。
- シンボリックリンク、複数のハードリンクを持つファイル、特殊ファイル、非空など想定外の印は辿らず、消さず、制御・表示と新規取得を `invalid_queue_hold`（終了20）にする。その他の入出力失敗は `queue_unavailable`（20）。成功か不明なら status で実状態を確認して同じ操作を再試行する。異常な印は受付停止後に管理者が確認する。既存の解放、gate、取消、既存枠の回収は印の読取りに依存させない。ホームは既存と同じ専用領域で、印への書込みはこの CLI に限定する。
- 両操作は `queue-limits.json` を作成・変更・削除しない。解除後はその時点の設定を使う。保留中に別途承認された上限変更があっても巻き戻さない。

## D3 取得と期限

`Queue.claim` の排他内で従来の期限・死亡の整理、所有者照合、ready、300秒の混雑通知、孤児回収と `limits` の検証を維持する。その都度印を読み、保留中は通常の待ち手に False を返す。`acquired`、`acquired_at`、`held`、送信処理には進まない。先に取得が確定したものは D4。解除で全員を起こす機構は不要。既存の約1秒の再試行で全候補を再評価し、登録時刻、順序、既消費の予算を保つ。解除の前後とも期限以上の候補を取得させない。掃除から時間が進んだ場合も取得判定時に再確認する。

`register` 時の deadline（`REVIEW_RUN_GEMINI_WAIT_SECONDS`、既定1800秒）を使い切る。未準備の登録だけでも `Queue.gate` の status が期限を観測する。通常は `edit` の掃除が `end(..., "queue_timeout")` で waiting → done にし、`gave_up` を1回記録する。gate の期限再確認による close と競合しても終端は不変。期限前の解除と期限到達が競えば、期限以上では開始できない。各プロセスの見え方を分ける。

| 呼出元 | 開始前の期限切れ |
|---|---|
| `queue gate` | 終了0、phase=done、gemini と outcome は queue_timeout、error なし。追加担当の未着として通常担当で判定する。 |
| 別途動く Google の `run --approve-input` | 未取得を表す既存の終了20を保つ。`Queue.wait` の Stop を `google.queued_approval` が処理し、done の queue_timeout を stale で上書きしない。検証済み合格を発行せず、ゲートの終了コードにも転用しない。 |
| 直接利用の `queue browser` | パイプの既存契約どおり終了20、error=queue_timeout、lease なし。親の切断や独自期限が先なら従来どおり。 |

## D4 すでに開始した要求と回収

| 経路 | 保留中の扱いとブラウザへの影響 |
|---|---|
| 取得済み held、running | 取消・既存期限・所有者確認を維持。取得後の launch、子プロセス起動、ブラウザ操作、完了と解放を許す。保留後にタブが開くこともある。 |
| `browser_lease` の borrowed、`Queue.takeover` | 対応する実行中の枠で従来の所有者・要求の照合を通したものだけ継続。ブラウザ利用可。取得数を増やさない。 |
| `review-run recover` | 保存済み結果の表示や状態確認だけならブラウザ不要。未解決の sent/unknown は同じ要求の status と必要な recover でブラウザに触れ得る。再送しない。 |
| stalled / orphaned の回収 | 下記の回収専用経路で枠を取り直す。新しい依頼を送る権限はない。 |
| 独立した task、chat、deep-research | run、dry-run、単独の gemini-web-cli recover は同じ `queue browser` の kind と要求 ID だけでは目的を識別できない。借用以外はすべて待つ。ID の自己申告だけで例外にしない。 |

`google.recover_command` が系列ロック下で pending、元の ticket、系列、要求 ID、stalled/orphaned を確認して `reserve_recovery` に渡す経路だけが回収用の新しい枠を使える。通常時は従来どおり。保留中の取得判定では次を満たす。

1. 内部の回収待ちに元の要求 ID と閉鎖理由を渡す。各再試行のロック内で印を読み直す。保留中は候補集合を `recovery=True` の waiting に絞ってから既存の並べ替えと空き数の切出しを行う。通常予約が先頭でも回収を遮らない。同時数と直近3600秒の開始数は**全件**から従来どおり計算し、満杯なら回収用の登録時に決めた期限まで待つ。
2. 保留中の回収が選ばれたら、同じ排他内で waiting → running に直接移し、取得時刻・active・要求 ID・launched・閉鎖理由を保存し、acquired と gate_closed を各1回記録する。held は作らない。通常時に held を取った場合だけ既存の launch と close を使う。取得結果の phase で分岐し、後から印を読み直して二重に起動しない。
3. 既存の系列保存、保存失敗時の枠の後始末、`backends/gemini_web.invoke` の所有確認、`advance` の遅着判定を保つ。閉鎖済みなら late・follow_up を保存し、元の判定と latest を動かさない。保留中にもブラウザ操作を一切許せない運用では回収の実行も別途控える。

## D5 互換性と導入

新しい CLI を識別できるよう `pyproject.toml` と `src/review_run/__init__.py` を 0.7.0 に揃え、版の試験と README を更新する。基点 `0cf6f5f` の 0.6.0 を隔離した一時ホームで確認した。空の印があっても設定なしと slots=2・starts_per_hour=3 はともに claim 成功で held、slots=1・starts_per_hour=0 は invalid_queue_limits、終了コード20。旧版は印の存在では失敗しないが保留を守れない。

運用者は全チームの新規受付を止め、旧版の待機、実行、子、回収待ちを同版で排出し、未解決なら移行を止める。全 worktree と直接利用の子が解決する実行ファイルを `review-run --version`、共有ホームと `queue status` で照合する。全て 0.7.0 対応と確認後に限り保留を有効化し、status を確認して受付を再開する。混在時は保留を当てにせず受付停止を維持する。切り戻しは計画の手順による。

## 要件との対応と検証方法

| 要件 | 設計 | 判定箇所 |
|---|---|---|
| R1、R5 / AC1、AC2 | D1、D2 | CLI の JSON、別プロセスのロック順序、印と上限ファイルの実体 |
| R2、R3 / AC3〜5 | D3 | 偽時計、台帳、gate の終了値、匿名イベント、fake の起動数 |
| R4 / AC6 | D4 | 実パイプ、回収の要求 ID、送信履歴、閉鎖結果、遅着記録 |
| R5 / AC7 | D5 | 旧版観測との照合、版表示と配布設定、README |
