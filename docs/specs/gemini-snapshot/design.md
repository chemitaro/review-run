---
種別: 設計書
ID: gemini-snapshot
タイトル: 承認する写しと回答の固定
最終更新: 2026-12-18
依存: [requirement.md]
---

# 承認する写しと回答の固定

## D1　固定点と入力

基点 5dd8d25 の src/review_run/backends/gemini_web.py の collect、preview、PROMPT を使い、一覧のファイルだけを固定する。detached worktree 全体の checkout は無関係な追跡ファイル・リンク・Git 管理情報を露出し、フィルタや登録解除も伴う。原本照合を単に外すと承認した範囲を証明できない。

1. queue register は従来の fingerprint で clean、branch、HEAD、digest と expected_sha を検査する。preview でも収集前と封印直前に同じ検査を行い一致を要求する。指定 ticket は同じ review-dir、通常レビュー、waiting、期限内、同じ head と kind（未指定は既存 bind_review の規則で確定）を照合する。登録後から封印までの変更は従来どおり拒否する。
2. HEAD を H とし、Git の置換参照、外部 diff、textconv、遅延取得を使わない。文書ごとに H の通常 blob（100644/100755）と実体の一致を確認し、内容は blob から取る。パスをリテラルとして処理し、別名の重複・生成名との衝突は拒否。spec は documents、code は documents と axis=both の祖先..H、gate は検証済み campaign の authority_paths と base_sha..H。再評価は latest と answered_sha の各異なる祖先から H までの比較も含める。spec の任意の作業差分や未対応の範囲指定を黙って捨てない。dirty、作業差分指定は未取得。
3. 変更列は rename を削除と追加に分け、両側の全パス・モード・本文を検査する。範囲ごとに全変更の patch、存在する新本文を含め、削除は patch に旧文を残す。空の比較は明示する。旧側だけの秘密名、親参照、リンク経由、gitlink、非 UTF-8、NUL、binary 表示も拒否。local、SECRET、text_only の規則を弱めない。全対象をプレビュー前にも機械検査し、秘密値らしい代入や鍵本文を検出したら値を出さず停止。機械判定だけでは実データを排除できない。承認者は作成前に元の対象と旧差分を確認し、承認前にも prompt、manifest、全写しの全文を確認する。疑いがあれば承認せず破棄。技術的な隔離を要する資料は扱わない。
4. 同じ clone の main 配下の spec-dock/.canonical のみ Canonical.registered と document を通す。共通 Git dir、登録・実ルート、branch spec-dock/canonical、追跡 marker .spec-dock-canonical.json の format 整数1、隠し要素なし、絶対実パス、requirement/design/plan/spec の md/cue、通常 blob と SHA-256 の一致を必須とする。spec の documents と gate の authority_paths のみ。canonical_head、git_blob、sha256 を固定する。spec の compare_canonical は承認対象の新旧だけを比較する。
5. 制御資料は通常の Git 入力と分ける。packet、campaign、明示または自動の回答メモは repo 内かつ catalog 外の安全な通常ファイルに限定。未追跡ファイルを探索・転送しない。既存契約で明示的に渡す制御情報（目的、検証済み campaign、同じ担当の義務・回答メモ等）だけを承認対象に含める。メモは従来どおり識別行付きで一覧に含める。別担当の結果は混ぜない。

## D2　封印と照合

review-dir は既存 checked_review_dir を満たす Git 管理外の .workbench 配下の gemini/。Desktop Commander が既に使う previews/<ランダム128bit>/ の下に input/ を置く。衝突時は排他的作成に失敗した側だけ再採番。系列 lock の内側で非公開の作成中ディレクトリに書き、最終絶対パスで prompt と manifest を組み立て、fsync、同一親への上書きなしの rename と親の同期後にだけ token を返す。

- input/ 以下は read-N.txt（両端に毎回独立な乱数行）、prompt.md、manifest.json、検証用の campaign.json・prior.json（該当時）だけ。ファイル0400、input/ は0500、親は0700。書込みを許す ACL があれば拒否。作成・照合・削除とも親からディレクトリ記述子基準で link を辿らず、所有者、型、モード、単一リンク、想定集合を確認する。ハードリンクで原本と共有しない。Desktop Commander には files の path だけを順に読むよう指示し、repo や source 等は報告用の識別子と明記する。従来の逐次読み・不足分だけ1回再読を維持する。同一利用者による意図的な権限変更や読み先逸脱を OS で隔離する保証はない。
- manifest に形式番号、系列 UUID、固定 fingerprint、kind、repo、branch、H、base、ranges、文書と比較の由来・hash、各写しの id・source・role・path・hash、prompt と検証資料の hash、制御資料・契約の hash、candidate を入れる。candidate は現行 prepare の引数 digest（ticket 込み）、出力先、系列世代、次の n/req、会話・turn、prior、target、runtime、課金とモデルを含む。token は manifest 全バイトの SHA-256。封印済み token と場所を系列ごとの索引に原子的に記録する。索引は state の世代 digest に含めず、同じ世代で複数 preview を許しても最初の予約保存で他は失効。未登録、重複、一度消費した token は拒否する。
- google.py の prepare を「新規収集」と「承認済み入力のロード」に分ける。queued_approval は待機前に後者で token を解決し、ticket の head を H と照合する。ticket なしなら H で通常登録。明示 expected_sha、kind・引数、実行経路、系列 identity・世代、次の位置、出力未使用、放棄済み target、prior の実ファイルと義務を再検査。取得後も同じ検査をし、従来の reserved 行に manifest、token、検証資料 hash、ticket、request_hash を永続化してから launch する。登録済み ticket の誤りは他系列を閉じず、自系列の未送信予約を解放する。直接承認の失敗でも枠を残さない。
- guard は下表に従い、取得後・起動直前・通信後（例外時も）・recover・公開前で照合する。時間のかかる検査では共有 queue lock を持たない。invoke 内の所有者・req・期限・閉鎖とプロセス起動の直列化、publish と gate の排他は維持する。

|対象|封印後の判定|
|---|---|
|作成者の HEAD、branch、index、dirty、digest、H の原本文書と差分|再収集しない。固定 H と base 等のコミットが同じ repo に存在すること、封印した内容と hash を確認。branch は固定値を使う。review-dir の安全性は引き続き必須。|
|絶対パスで指定された repo 内の追跡 authority|準備時に blob と hash を照合した上で、実 validator 用の campaign だけ当該項目を H 相対の文字列へ等価変換。元 campaign の hash・identity と変換対応を保持し、他の欄は不変。check_campaign の絶対パス再読を避ける。|
|catalog、制御資料、契約|catalog の登録・head・指定実体と hash、比較元の条件を維持。packet/campaign、回答メモ（自動の有無を含む）、契約、prior 証跡の変更は拒否。通常資料のパスを制御用に兼用しない。|
|写しと結果|token、全内容と権限、保存済み行、req・会話・回答 hash、reads の順序・両端・不足なし、義務の処分、実 validator の kind・H・判定を検査。state 遷移後は保存した予約行に対して照合し、予約前の世代や出力未使用を再要求しない。|

不正な引数は64、入力不一致・容量超過・未取得は20。取得前後の失効は stale と詳細理由を返す。起動後の不一致は拒否を永続化し公開禁止。未確定送信の status/recover は req と記録先の安全が確認できれば回収専用で続け、壊れた写しで採用しない。0/10 のみ結果・meta・check・latest の reviewed_sha が H で一致する。親は元の試行にだけ紐付け、新 HEAD の gate は新規に検査する。

## D3　寿命と復旧

配布用 input/ と公開用の領域を分ける。directory(row) の親依存を分離し、commit_result の stage、evidence.json、rollback_publication の対象を input/ の外の同じ preview 親に置く。結果の hardlink・latest と中断復帰を維持する。state に manifest と token、各 hash、回答・follow_up を保持。snapshot_path は配布時の履歴パスと明記し、削除後の参照を要求しない。読了証拠は evidence_path に残す。compare_canonical が後で要する承認済み正本本文だけは回答確定前に別の非公開証拠として保存し、manifest 内の hash と照合して読む。latest と最後に回答した回（invalid や遅着も含む）の両方を保護し、置換後に不要な本文を破棄。欠落・不一致は比較を省略せず停止する。

|状態・境界|保持と後始末|
|---|---|
|作成途中、未承認|例外時は自分の一時物を破棄。ticket 取消・期限切れ、世代失効、または未予約のまま封印から24時間で回収対象。確認中に期限切れなら再 preview。|
|waiting、held、reserved|系列 lock 保持中は削除禁止。起動しなかったことが確定すれば not_sent を保存し解放・削除。予約保存直後の中断は queue と照合し running でなければ既存 recover の未送信確定手順。|
|running、sent/unknown、STALLED、owner 終了、answered、publishing|pending がある限り時間で消さない。枠の回収は写しの解放ではない。元の req のみ status/recover。orphaned/stalled は reserve_recovery の閉じた予約で回収。公開途中は自分のファイルだけ再開または巻戻し、他人の衝突は保留。|
|閉鎖後・遅着|再送も gate 再開もしない。回答と hash、late、follow_up を保存し、元回答と候補の照合が終わるまで保持。候補なしでも確認を記録。|
|committed、not_sent、invalid、abandoned|系列と queue の終端を永続化し、必要な証拠保存後、遅着確認待ちを除き直ちに input/ を削除。明示放棄は本人の終了確認と既存の status 二重照合を要し、同じ対象を再送しない。再表示に写しは不要。|

新設する `review-run snapshot gc --repo . --review-dir <dir>` は当該系列だけを対象に、run/recover の開始・終端と同じ回収処理を行う。遅着確認後は同コマンドの `--ack-late <req>` で該当終端行だけ確認済みにする。通常の取消後と系列終了時にも実行する。系列 lock → queue 照合の順で非ブロック取得し、使用中は保留を返す。commit 済みで queue.end 前に落ちた場合は同一要求・所有者終了・結果一式を検証し、既存 takeover で終端を補ってから削除する。逆に起動の有無が曖昧なら recover へ。新規起動や追加予約を GC が代行しない。

作成前に親の所有印（形式・系列 UUID・乱数・作成時刻）と割当を記録。次の掃除で照合し、未登録の作成途中や削除途中も再開する。削除時は対象 input/ だけを隔離名へ rename し、ディレクトリに所有者の書込みを戻して既知のファイルだけ unlink、空なら rmdir、同期後に割当解除。索引と台帳が矛盾、未知の項目、リンク、権限異常なら自動削除せず理由と対象 ID を報告。削除失敗は判定を変えず再掃除対象を残す。常駐処理は置かず、再利用しない系列も撤去前に統括が gc の残件ゼロを確認する。

## D4　資源予算（設計値、未実測）

- 1 preview の入力一式は識別行・制御用コピー・manifest 込みで16 MiB、単一ファイル4 MiB、一覧256件、変更パス延べ512件まで（等号可）。作成中を含め系列あたり4組、共有ホーム全体で32組まで。共有ホームの専用割当ファイルを短い排他で更新し、系列・乱数・場所と結び付ける。割当側から系列 lock を取りに行かない。台帳とは独立。1組20 MiB（管理分込み）を先取りし最大640 MiB、同一ボリュームの未消化予約を差し引いても1 GiB の空きを残す。上限は配布と作成用。恒久的な結果・ログは既存の記録管理対象。追加の正本証拠は1回16 MiB 以内、通常2回分、交代中3回分までを系列ごとに別計上。
- blob サイズを先に照会し、Git のパス列・patch・制御資料・JSON 展開前後にも逐次上限を設ける。超過時は子を終了・回収し、切り詰めず snapshot_limit。書込み不能は snapshot_io。作成用バッファの合計上限は1件64 MiB（64 KiB 単位で読み、再利用し、全件の decoded 文字列を保持しない）。同時作成は割当内で最大4件、超過は未送信 snapshot_busy。増分バッファ最大256 MiB。Python・Git 本体や既存 digest の RSS は別に測る。
- 10万追跡ファイル、変更100件、配布10 MiB なら、仮に clean 検査2回各2秒、Git 呼出し600回各5 ms、書込み同期100回各2 ms、計30 MiB の処理100 MiB/s として約7.5秒。作成時間は全 checkout のサイズより status と変更件数に依存する。時間保証ではない。既定の待ち予算を延ばさない。

## D5　観測・対応表

review_queue.py の匿名ログ（UTC、匿名 id、event）を維持する。queue.metrics に登録 cohort ごとの stale と worktree_changed の件数を追加。前者は既存 stale、後者は起動後に当該理由を確定した時だけ同名イベントを元の通常予約 id で記録し、各理由を id ごとに重複排除。invalid や unsent を二重加算しない。回収用予約を分母に含めない。新形式の登録には識別用イベント snapshot_enabled を添える。旧登録の後者は欠測とし、新形式の対象数を併記。ログ欠落時は台帳・failed-runs と照合する。

|要件|設計|観測点|
|---|---|---|
|R1/AC1|D1、D2|fake の読み先、送信回数、結果一式の H|
|R2/AC2|D1|preview、Git blob、patch、拒否時の呼出しゼロ|
|R3/AC3|D2|実 FS、token、実 validator、latest|
|R4/AC4|D3|障害注入、state、queue、gc、再比較|
|R5/AC5|D4|割当・高水位・経過時間・空き境界|
|R6/AC6|D5、計画の移行手順|混在ログ、排出記録、前後の集計|

## D6　版の境界と掃除の運用

新規系列の state に snapshot_version=1 を必須とする。旧版の Series.check が未知フィールドを無視するため、系列印も新しい名前に変える。旧版が非空の新系列を初期化できないこと、新版が旧 series 印を検出して変更せず終了20とすることを確認する。旧 token を取り込まない。共有キューの項目形式、CLI との通信、既存の出力先を変えない。混用を防ぐ運用は計画に従う。

共有割当は先に確保し、作成完了時に作成枠だけ返す。割当保存直後で親がまだ無い場合も、系列 lock 下で系列と割当が一致し pending と該当ファイルが無ければ返却できる。系列ごとの gc は保留 ID・理由・回収数を返す（残件なし0、残件または異常20、使い方64）。別途 `review-run snapshot list` で共有割当の repo、review-dir、作成時刻、状態を所有者だけに列挙し、各系列の gc に渡す。共有領域から得たパスを無検査で削除しない。無関係な系列を走査・変更しない。割当上限時は list と gc を案内する。確認済み未送信で人が preview を取り下げる場合は `gc --discard <token>` に限り、予約中・消費済みは拒否する。確認待ちや既存の公開証拠は一括消去しない。
