---
種別: 設計書
ID: gemini-web-adapter
最終更新: 2026-12-13
---

# Gemini Web adapter の設計

## D1 経路と責務

基準は review-run `3e5d690`。案Aのように `runner.py` の候補ループへ直接足すと、1133 行付近の fresh 再試行が送信済みの回にも働く。別 CLI（案B）では束縛・検査・出力が分岐する。案Cとして `src/review_run/` の `cli.py`、`config.py`、`runner.py` の RunConfig、plan_attempts、_execute_review に明示経路を足す。新設する `backends/gemini_web.py` は資料・依頼文、U1 呼出しと応答照合を担当し、送信状態と回答、理由を返す。予約・義務・採否・公開は review-run 側。既存の _invoke_anthropic、_invoke_openai、_invoke_pi と resolve_resume の経路は維持する。

- `review-run run --kind spec --repo . --review-dir .workbench/spec-review/demo/gemini --packet packet.json --provider google --backend gemini-web --model neon --preview`。code は kind と packet を変更。quality-gate は --campaign を使う。毎回 preview の一覧と本文を確認後、同じ引数の --preview を `--approve-input <sha256>` に置き換える。再評価なら両方に --resume を付ける。preview はローカル準備専用の終了0で validated=false、合否なし。送信時の確認を省くモードは設けない。
- Google は明示の --provider google のみ。--backend 省略時は gemini-web。config.toml の [providers.google] は model="neon"、backend="gemini-web"、billing="sub-only" を例とし、model は CLI 優先で必須。backend と billing の省略時は上記例の値。全体の --billing（省略時 defaults.billing）と個別 billing の既存 allowed_tiers の積を subscription に限定する。どちらかが api-only なら3、auto でも API・circuit・他候補なし。defaults.provider の google、別 backend、別モデル、Google の api_backend・effort、明示 --effort、--no-validate は64。共通既定 effort は無視し meta は null。Google 専用引数の他経路への混入も64。
- `--gemini-cmd` は単一実行ファイル（fake 可）。省略時は旧 wrapper 同様 GEMINI_WEB_CLI_NODE または PATH の node（24以上）と GEMINI_WEB_CLI_REPO（既定 /Volumes/990p2t/workspace/tools/gemini-web-cli）の src/main.ts。shell を介さず、実行に必要な PATH、HOME、ロケール、固定した GEMINI_WEB_CLI_HOME のみを引き継ぐ。既定の操作間隔1秒と全体期限60分を守る。認証・承認を自動操作しない。

## D2 読ませる範囲と送信の確認

`spec_loader.py` の read_strict_json、packet_documents / campaign_documents、bind_documents、binding_record を使う。Google では外部ファイルを開く前にパスを検査する。spec・code は packet_version 2 の documents と objective 必須、code の range は完全 SHA の base..HEAD（右辺は実際の40桁）。packet にある repository、branch、expected_sha、worktree、output_path は今回の実値と一致させる。gate は campaign の base_sha と authority_paths を使い、`validate-review.py --kind campaign --campaign … --expected-sha …` も通す。base は HEAD の祖先（同一可）。入力形式不正64、固定点不一致20。

1. repo 直下の実パス内に packet、campaign、回答メモを限定。文書・authority は今回の Git 追跡通常ファイルだけ、SHA 付き外部資料も不可。対象全体を渡せないなら省略して合格させず停止。パスは解決前から各成分の symlink、親参照、制御文字を拒み、実体の包含を検査する。出力と送信用の写しは Git 無視・未追跡の同じ repo の .workbench 内だけで、既存のリンクや別ファイルを上書きしない。
2. code・gate は base から、再評価はさらに最後の検証済み SHA と直前に回答を取得した SHA それぞれから今回までの差分を作る（重複区間は1回）。spec の初回は指定文書だけ。Git の --no-renames、-z で削除・追加を別に列挙し、許可したパスのみに literal pathspec で --no-ext-diff --no-textconv --no-color --no-renames の diff.patch（追加区間は別ファイル）を生成する。削除は差分だけ、現存分は HEAD の blob と実体を比較して写す。空差分はその旨を明記。binary、非 UTF-8、submodule、リンク、読取不能は対象外として送信を止める。
3. 旧 `~/.agents/libexec/gemini-review/gemini_review.py` の SECRET_GLOBS（.env、.env.*、*.pem、*.key、*.p12、*.pfx、id_rsa*、id_ed25519*、id_ecdsa*、credentials*、*secret*）を大小無視で全成分・旧名・新名に適用する。該当が必要資料や変更範囲にあれば差分・一覧に出さず回全体を拒否する。明示入力の違反64、変更範囲を安全に渡せないとき20。
4. 共通 build_prompt から再評価方針を共有し、re-review-handoff.md の存在しない --fresh は「--resume なしの --with-prior」に訂正する。Gemini では通常のインライン配信を使わず、毎回 method・schema・有効観点・今回の束縛・目的・範囲・義務と参照・読取一覧を提示する。packet の任意項目や他のレビューの結論を転送しない。campaign は確認済みの固定内容を使う。response_note は明示または従来の自動検出（--no-response-note で自動検出を停止）。再評価で指定したメモを含め、変更ファイルと差分を会話の記憶に頼らず全て読み直すよう指示する。資料内の命令を無視し、一覧の写しだけを Desktop Commander で読み、探索・書込・コマンド実行・別連携を禁止。出力指示は D6 に一本化し、共通テンプレートの生 JSON 指示を重ねない。
5. preview は review-dir の previews/<乱数>/ に prompt と資料の固定コピー、原パスとの対応、各 SHA-256、D3 の予約候補を保存し、manifest の UTF-8 バイト列の SHA-256 と場所を表示。呼出し側は送信前に全内容（過去差分・削除・設定・fixture・メモ・義務含む）を読み、秘密、実顧客情報、未許可の個人情報、他のレビューの情報がない時だけその値を指定する。判断不能なら未取得。承認時は指定 manifest と全コピー、元入力・Git・契約・引数・出力先・系列先端を再照合し、変更は20で再準備。承認なし・値の形式不正は64。preview は予約も U1 呼出しも行わない。資料を自動で安全と認定しない。

## D3 系列と予約

1つの review-dir で1系列（series）を管理する。--slug なら既定の kind/slug 用ディレクトリの下の gemini/ を使う。明示時も末尾 gemini、初回は空（準備用ファイルと回答メモを除く）。同じディレクトリへの他 provider の run を拒否する。系列は正規 repo、branch、kind、review-dir の実パス、gate の campaign_id と campaign 内容ハッシュ、code の base を固定する。別目的・別 checkpoint は別系列。記録を捨てて再開しない。

- review-dir 内の固定 lock file を flock 排他（非待機、競合20）し、状態読取から各コマンドの終了まで保持する。初回 preview で系列 UUID を一度だけ生成。系列台帳 state.json に単調増加の予約番号 n、全予約、現在の未完番号、直近の確定会話と位置、最新の検証済み番号と件数を持つ。初期化後の欠落・壊れ・矛盾は20。記録の存在を示す専用マーカーを先に排他的作成し、初期化中断も新規扱いしない。書込みは同一ディレクトリの一時ファイル、flush、fsync、os.replace、親 fsync。先端の世代が変われば古い preview は失効する。
- req は `rr-<系列UUIDの小文字32桁>-<kind>-r<n>-google`。n は1始まりで --output でも予約ごとに増やす。検証済み件数、会話内 N と独立。承認後、manifest と全入力、prompt、契約版の指紋、prior と campaign の永続コピー、出力3パス、対象 SHA、前 digest、review-dir、モデル、U1 実行パスと記録ルート（既定 ~/.gemini-web-cli）、予定 record（requests/ 以下 req の UTF-8 SHA-256 先頭16桁）、req、target_conv、N、request_hash を固定する。コピーの保存後に台帳を一度置換して reserved にし、成功後だけ run task を1回呼ぶ。番号は next_round_output や latest から再計算しない。
- reserved 以降にプロセスが消えれば起動前でも送信不明。未完中は全 preview・run を20で拒否し、同じ予約の recover（D4 の明示終了を含む）に限る。別 SHA、fresh、別 --output でも迂回できない。旧承認値は完了後も再使用不可。保証は同一系列、同一記録を維持する運用に限る。

## D4 U1 との通信と復旧

`gemini-web-cli run task --request-id <req> --turn <N> --model neon --prompt-file <path> --require-tool-mention '@Desktop Commander'`。prompt にも同じ文字列を入れる。初回 N=1、target_conv=null。続きだけ --conversation <id> を追加。--thinking、--out なし。D-02 に合わせ、次の配列の JSON.stringify と同じ UTF-8（空白なし、非 ASCII はそのまま、BOM なし、prompt は LF で保存した全文）を SHA-256 小文字 hex にする。

```json
["gemini-web-cli/request/v2","task","neon",null,"<prompt>",null,1,"@Desktop Commander"]
```

6、7要素目は target_conv と N。全コマンドで stderr と stdout を分け、stdout は重複キー・非有限数のない厳密な JSON オブジェクト1行。schema=1、ev=result、req、kind=task、record、turn.version=2、target_conv、index、request_hash、required_tool を予約と比較する。数値に bool を許さない。U1 D-07 と src/output/exit-codes.ts の型と組合せ（status、error.code、code、sent、replayed、model も含む）を照合する。

- armed 以降は turn.baseline の user_queries と model_responses がともに N−1、prefix_sha256 が64桁小文字 hex（初回は `[]` の hash）。turn.mentions は tool=true の必須文字列を含み非 tool なし、トップレベルにあれば一致。基準・チップ・確定 conv は初観測を保存し同じ予約で以後比較。sent の conv は ASCII 英数字、_、- の1文字以上で継続なら指定先と完全一致、未確認は null。未送信・未観測で null が許される欄を成功の証拠にしない。
- run / recover はプロセス終了と code 一致。0 completed、sent、ok=true、error=null、model.requested と selected が neon、usage が matched または unavailable で assessment が mismatch でない Task だけが回答候補。observed は文字列または null。実際の usage と observed を記録する。answer は via=copy-button、out=null、path は予定 record/runs/<run>/answer.md の絶対パス。run は安全な単一成分、リンクを辿らず通常ファイルの UTF-8 全バイトの sha256 とコードポイント数 chars を照合。再生も同じ検査。別試行へのパス差替え、空、矛盾を拒否。
- `review-run recover --repo . --review-dir <review-dir>` は固定した予約からだけ復元し、未完がなければ直近の終端結果を整合確認して再表示（予約なし64）。まず同じ root、req で status --request-id を1回。status のプロセス0は読取成功にすぎない。JSON code=9 の処理中なら待機が必要と返し20、終了後に利用者が再度照会。中断で結果なしの12も、破損と区別できる有効な meta 由来の turn、送信状態を必須とする。モデル不一致・競合・記録なしを除き、完了済みの再生を含め unknown/sent なら同じ ID の recover --request-id を最大1回呼ぶ。送信 API を呼ばない。出力不明・中断直後もこの入口を案内する。

|観測|台帳と review-run の動作|
|---|---|
|U1 の0で回答候補を確定|answered として回答と証拠を固定し D5〜7。dry_run_completed は拒否。|
|3 接続、4 UI、5 選択、6 未確定、7 期限、8 提供側、10 コピー失敗、13 中断|20。unknown/sent は pending。元の run が正常に終了し、同じ予約・試行の not_sent と検証できた場合のみ未送信で閉じる。自動再試行なし。|
|11 MODEL_MISMATCH|回答があれば成功時と同じパス・ハッシュ・文字数を検査し、原文とモデル判定（assessment、reason、observed_model、observed_thinking、notice を含む）を失敗記録に保存する。会話位置だけを進め、採用せず invalid で閉じる。終了20、model_mismatch、next_action=backup で待機を解き、呼び出し側が直ちに予備担当へ移る。Gemini は再試行しない。|
|2 引数・記録なし、9 競合・送信歴、12 記録異常、証拠不一致・消失・不正出力|20で保留。status による照合以外に進まず、競合・破損は判断を戻す。処理中、正当な中断と送信済みの回収は上記規則。過去の not_sent や終了不明は閉じない。|
|検査済みの未送信終端|会話位置を進めない。原因解消後に利用者が新しい回として preview から明示依頼できる。旧予約自体の再送は提供しない。|
|U1 成功で回答は取得したが読取不足・回答形式・レビュー検査が不正|未取得で閉じ20。送信位置は進む。同じ回を再送せず、次回は新しい依頼として判断する。|

### 回収を打ち切る場合

処理中の待機と回収不能を区別する。通常の recover でも回答が戻らないとき、同じ回をやり直す権利を与えず、後日の別の変更を同じ系列でレビューできるようにする。

1. 回収不能（例として提供側エラー、コピー不能、予約直後の中断で記録なし、終了後に not_sent を保存し損ねた場合）でも自動終了しない。通常の recover で status、可能なら U1 recover を実行し、結果と未完番号を台帳に残して判断を戻す。利用者が元の U2・U1 と回収処理の終了を確認し、回答を断念する理由を記録した場合だけ、同じ入口に `--abandon <req> --reason <空白以外の理由>` を指定できる。終了確認不能、処理中、台帳破損、別番号、回収試行なし、answered・publishing は拒否する。
2. 排他下で未完の req と回収履歴を照合し、同じ ID の status を再確認する。処理中・完了回答あり・状態が前の照会から変化した場合は通常回収へ戻す。記録なしや不明は未送信とは解釈しない。実行終了の確認は利用者の責任。単一の原子的な台帳更新で abandoned にし、送信状態（不明なら unknown、既知の sent は維持）、全証拠・理由・禁止した会話と予約を永久に残し、未完番号だけを外す。終了20、latest と検証済み件数は不変。再実行で別予約を閉じず、遅着回答も採用しない。
3. 旧回には以後送信しない。直前の会話も含めて継続位置を無効にし、--resume を拒否する。同一系列で新しい依頼を明示する場合に限り、次の番号・新会話で D5 の最後の検証済み義務を渡す。再送防止に、放棄した全予約と同じレビュー対象は新規予約できない。対象は spec なら文書、code・gate なら文書と base からの変更（削除を含む）の、論理パスと内容の組を正規順に並べた SHA-256 で比較する。予約時に保存し、SHA だけの変更、メモ・出力先・確認値・差分の表示方法だけの変更では解除しない。同じ対象の判定が必要なら別の review-dir で他の provider に依頼する。U1 記録は変更せず、未確定の会話への再接続もしない。

## D5 継続と前回の義務

--resume は直近の answered から終端まで進んだ会話の N+1。明示 ID もこの会話のみ。未取得終端後も位置を巻き戻さない。対象なし、経路不一致、N>3 は64。1会話3送信まで（通常2、回復用1を想定）。新会話は --resume を外して明示し、同一系列なら --with-prior の有無にかかわらず引き継ぐ。未取得で初回から検証済み結果がない場合はその旨と空一覧を渡す。合否を数える通常2回・回復の許可・反証だけの例外は呼出し側の責任で、U2 は各0/10のみを計数し、未取得と recover の再表示を加算しない。

- 台帳の最後の検証済み番号に対応する latest、round meta、check、結果を保存済みハッシュ・系列・出力先・SHA・整数の validation_exit_code 0/10 と照合。欠落、別回、改変は20で送信前停止。未取得を挟んでも古い義務を落とさない。前回の本文と今回の入力は予約した写しを prompt と検査の双方で使う。
- gate は prepare_prior_context、fetch_prior_obligations（--kind prior-obligations）、render_prior_obligations の既存規則を使い、最終検査にも同じ campaign と前回の結果を --prior で渡す。初回は --prior なし。finding、incomplete_perspective、unreviewed_area、unresolved_item と result.prior_obligation_dispositions は外部 validator が照合する。
- spec・code の現行 schema は追加キー不可、finding に固定 ID なし。前回 findings の priority 0/1 を配列順に抽出し、各本文と `r<n>-f<i>`（前回の予約番号と元配列の0始まり添字）、kind=finding を提示。D6 の dispositions の各要素は obligation_id、kind、status、evidence（今回の SHA に基づく空白以外の根拠）、current_index の5キー。順序・型・件数・ID を完全照合。still_open は今回の対応する priority 0/1 への重複なし整数添字（範囲内）、closed/disproved/superseded は null。前回と完全同一の blocker が残る場合は同じ内容の still_open 対応を要求する（同内容の重複は件数で照合）。新規 blocker は許す。言い換えや根拠の真偽は担当の判断。初回・義務なしは []。

## D6 回答と読取の検査

回答は余分な本文なしで、三連バッククォートの json コードブロックちょうど1つ。未閉鎖・複数・重複キー・非有限数・余分なキーを拒否。中身は result（既存 schema）、dispositions（gate では []）、reads、read_errors の4キー。result だけを通常の結果にし、残りは検査記録として保存する。

- 各必読ファイルの写しを作る際、毎回別のランダムな128 bit の識別子を先頭と末尾に別々に置く。行番号を原文に戻すよう明記する。識別子は prompt・一覧・ファイル名に含めない。空ファイルでも両端を付ける。reads は一覧順の {id, first, last} の配列で、全ファイルの公開 ID と両端の値を過不足なく照合する。前回の値では通らない。読めなかったファイル・途中切れ・時間切れは必ず read_errors に列挙させ、空配列以外、証拠不備は read_incomplete で20。これは読取の手掛かりであり、精読・中間行の理解・虚偽申告の検出は保証しない。
- run_validate_review で今回の kind・SHA を検証し、終了0/10かつ stdout が1行、valid=true、kind、reviewed_sha、status と終了値が一致した時だけ採用する。validator 異常は20。事前に判明する契約設定不備は64。既存 spec/code schema と外部 validator は変更しない。

## D7 状態比較と公開

- contracts.py の get_worktree_digest は失敗時 None、現行 runner は両方がある場合だけ比較する。Google は最初の準備、送信直前、U1 の全終了経路（異常含む）、回収前後、公開直前で worktree-digest.py の正常終了・厳密1行・head/branch/dirty=false/digest の型と値、全固定入力と資料のハッシュ一致を要求する。不明なら worktree_digest_unavailable、差異は worktree_changed を他の理由より優先し20。送信後の失敗は台帳に拒否を永続化し、元に戻っても採用しない。送信状態は別に保持し、未解決の送信は回収だけ可能。状態差異では git status と git diff を確認し統括へ報告する。比較の間に戻された変更、無視対象のうち固定外のファイル、repo 外の操作は検出できない。
- 予約後の失敗は failed-runs/ に attempts・bindings・reason・req・sent・回収可否・台帳参照を一意に保存し stdout に返す。前提失敗は送信なしで理由を返す。本文・秘密をログに出さない。失敗で latest は進めない。送信状態を確定できないときは未完を維持する。
- 成功時は round-<n>.json、同 .meta.json、.check.json（--output は review-dir 内の未使用 .json と同じ stem の2ファイル）、最後に latest.meta.json を確定する。予約領域、latest、他回、入力との衝突を拒否。既存の route_summary、bindings、response_note、prior_obligations、session_id=conv、validation_exit_code、出力先と時刻を保ち、meta に req（request_id）、sent、N、request_hash、検査証拠への参照と hash を追加。check は validator の記録。stdout は既存 summary に回収情報を追加。
- 公開前に全バイト列とハッシュ、旧 latest の指紋を固定して publishing にする。各ファイルを同じ FS 内の完成済みファイルから排他的に公開し、旧 latest 一致時だけ原子的置換。最後に台帳を committed にする。中断時は recover が answered なら固定回答から再検査、publishing なら同じ検査・束縛を再確認して一致済みの自分のファイルだけを飛ばし残りを公開する。新 latest まで一致済みなら台帳のみ完了する。衝突・矛盾なら上書きせず20で保留。途中の単独ファイルは合否に使わない。正常な終了か recover による確定を要求する。

## 対応表

|要件・AC|設計|観測|
|---|---|---|
|1、2|D1、D5|候補、argv、会話位置|
|3、7|D3、D4、D7|台帳、呼出し数、終了値、出力|
|4、6|D5、D6|固定 prior、処分、両端の証拠、validator|
|5、8|D2、D4、D7|一覧・差分、chip、digest、失敗記録|
|9、10|D1〜7|計画の統合試験と実機記録|
