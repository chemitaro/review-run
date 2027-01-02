# review-run

固定した仕様書を使う、ベンダー非依存の統合レビュー CLI（`spec` / `code` / `quality-gate`）。
Codex と Claude Code の新規・再開レビューでは、両課金経路でローカルの自動メモリの読み込みと生成を無効にします。

## Claude Code の読み取り制限（0.8.15 以降）

新規・再開とも Claude Code 2.1.248 以上、Node.js 24 以上、Git 2.45 以上を使用します。両課金経路で `--restricted` と `--strict-mcp-config` を指定し、利用者・プロジェクトの設定や MCP サーバーを読み込みません。管理者の設定は適用されます。ファイルの読み取りと検索に加え、単独の `git diff --stat` などを使えます。Bash の入力は PreToolUse で検査し、許可した Git 操作だけを Pi と共通の引数検査・時間制限・出力制限付きで実行します。パイプや複合コマンドは使えません。

spec・code の packet の documents と quality-gate の campaign の authority_paths は、起動前に Git blob または指定の SHA-256 と照合します。審査役は本文を省略した再開でも再計算不要です。実際に不一致を見つけたら審査を中止して報告します。

## Gemini Web の専用経路

`--provider google` を明示したときだけ、Gemini Web の Task を購読枠で使います。auto、API 課金、自動再送、他候補への切替はありません。全体または Google の billing が api-only なら終了3です。モデルは `--model neon` または設定例の指定が必要です。既定の backend は gemini-web です。defaults.provider に google、Google の api_backend・effort、別モデル、別 backend、明示の --effort、--no-validate は終了64です。

### 共有予約（0.4.0 以降）

全 worktree と直接利用で同じ専用プロファイルと `GEMINI_WEB_CLI_HOME`（既定 `~/.gemini-web-cli`）を共有します。レビュー送信には必ず review-run を使います。事前予約がなくても承認時に同じキューに入ります。preview 単独は送信も予約もしません。

#### 新しい開始を保留する（0.7.0 以降）

同じホームの全チームに即時に適用します。Git の外でも実行できます。

```sh
review-run queue hold          # {"hold": true}
review-run queue status        # {"hold": true}
review-run queue release-hold  # {"hold": false}
review-run queue status        # {"hold": false}
```

各操作は何度でも実行できます。自動解除はなく、最後に成功した指定が残ります。全体操作にはオプションを付けません。予約別の `queue status --review-dir "$dir" --ticket "$ticket"` にも同じ時点の `hold` が出ます。保留と解除は上限設定を変更しません。結果が不明なら status で確認して再試行します。`invalid_queue_hold` なら受付を止め、管理者がホーム直下の印 `queue-hold` を確認します。正常な印は空の通常ファイルです。印の操作にはこの CLI だけを使います。

保留中も登録と準備はできます。取得前の予約は元の期限まで待ち、解除後は元の順序とその時点の上限に従います。期限切れや取消済みの予約は復活しません。開始前に期限を迎えると `queue gate` は終了0、`gemini=queue_timeout` です。追加担当の未着として通常担当で判定します。別プロセスの承認と直接利用は終了20で、合否担当の欠落を合格にはできません。

**保留後にもタブが開く場合があります。** 取得済みの起動・実行・借用・引継ぎは継続します。`review-run recover` は再送せず、同じ要求の確認や遅着回収でブラウザに触れ得ます。stalled・orphaned の回収は保留中も通常の同時数・開始数の範囲で枠を取り直せます。閉じたゲートは再開しません。単独の gemini-web-cli は recover でも独立した枠なら待ちます。全操作を止めるには受付を止め、既存処理を排出し、回収も控えます。

**Google の人間確認待ち（0.8.6 以降）** では、gemini-web-cli が共有ホームに置く `human-verification-<pid>` のプロセスが生きている間、回収を含む新しい枠の取得を止めます。取得済みの処理は続き、待機中の予約は順序と期限を保ちます。手動の保留とは独立しており、最後の有効な印がなくなると通常の受付条件に戻ります。

**導入時** は全チームの受付を止め、旧版の待機、実行、子プロセス、回収待ちを旧版で排出します。未解決なら移行を延期します。0.6.0 は印を無視し、開始数0は終了20で拒否します。全 worktree と直接利用の子が使う実行ファイルで `review-run --version` が 0.7.0 対応であること、共有ホームと `review-run queue status` が一致することを確認します。全て揃ってから保留を設定し、true を確認して受付を再開します。混在中は受付停止を維持します。

**切り戻し時** は受付を止め、新版で不要な待機を cancel し、実行完了を待ちます。新版で未解決分の recover、遅着確認、snapshot 回収を終えます。停止指示で回収できない間は延期します。排出後に新版で解除し、status が false になってから全利用元を旧版に揃えます。保留が必要な間は受付を再開しません。上限、所有台帳、ログを手編集しません。

#### 同時数・開始数・最小開始間隔

review-run が取得のたびに `$GEMINI_WEB_CLI_HOME/queue-limits.json` を読みます。ファイルがなければ同時数1、開始数制限なし、最小開始間隔なしです。次は形式の例で、運用推奨値は段階試験後に決めます。

```json
{"slots": 3, "starts_per_hour": 12, "start_window_seconds": 3600, "min_start_interval_seconds": 15}
```

- `slots` と `starts_per_hour` は必須です。各値は 1〜9007199254740991 の整数で、`min_start_interval_seconds` だけは 0 も指定できます。設定が壊れていると新規取得は `invalid_queue_limits` で止まります。既存の枠の解放や状態確認は続けられます。
- `slots` は取得済み・実行中の合計です。ゲートを閉じた実行中の依頼も数えます。縮小時は自然に空くまで待ち、実行中の処理を中断しません。
- `starts_per_hour` は直近の集計期間内に取得できる枠の件数です。期間は `start_window_seconds`（省略時3600秒）で指定します。期間の開始時刻ちょうどの取得は除き、時計逆行時は未来の取得も数えます。クリック時刻には適用しません。未送信で解放しても件数は戻りません。dry-run、Deep Research、回収の新規取得も数え、借用や同じ枠の引継ぎでは加算しません。
- `min_start_interval_seconds`（省略時0秒）は枠の取得から次の取得までの最小間隔です。0 なら間隔を設けません。解放済みや時計逆行で未来になった取得も含め、最新の取得時刻から指定秒数が経つまで枠を取得せずに待ちます。この時間もキューの待ち時間に含みます。
- 優先順は新規の quality-gate、新規の spec・code、直接利用・回収です。各列内で準備済みの依頼を登録順に通します。同時数と開始数の残りの小さい方を候補数とし、未準備の予約にも1件ずつ場所を残します。例えば空きが2件なら先頭2件が未準備の間は3件目を通しません。空きが3件なら3件目が先に取得できます。上位の到着が続くと下位は期限切れになり得ます。
- `queue register --kind` には `quality-gate`、`spec`、`code` を指定できます。省略時は通常レビューとして並び、preview 時に種類を確定します。登録から封印までに種類、HEAD、branch、作業状態が変わると準備できません。使わない予約は cancel します。

#### 移行と切り戻し

1. 新規受付を止め、旧版の待機・実行・未解決の送信を確認します。不要な予約を cancel し、未解決分は同じ版のまま回収します。旧 mkdir 予約を含む全処理が終了するまで切り替えません。設定の有無と旧値を控えます。
2. review-run、gemini-web-cli、agents の順に更新します。旧 CLI は応答の追加項目を無視できます。並列運用は対応版をそろえ、段階試験と運用値の承認を終えてから開始します。同じディレクトリの一時ファイルに承認済みの両値を書き、原子的に置換します。プロセスごとに枠を増やしません。
3. 戻すときも受付を止めて排出し、設定を旧値（元が未設定ならファイルなし）に戻します。版を戻す順序は agents、gemini-web-cli、review-run です。新旧版は混在させず、依頼記録・所有台帳・観測記録を保持します。

#### 報告に貼れる予約状態（0.8.8 以降）

報告・PR・連絡には次のコマンドの標準出力だけを使います。コマンドの実行履歴や制御用の応答は転記しません。

```sh
review-run queue report --ticket "$ticket"
```

同じ共有ホームの保存済みのレビュー予約を読み、匿名の `wait_id`、`kind`、`state`、`reason`、`outcome`、登録時刻 `start` と期限 `deadline`（Unix 秒）だけを返します。予約の更新、期限の判定、結果待ちはしません。未確定の値は null です。期限切れでゲートが閉じてから結果が届いても、`reason` は `queue_timeout` のまま、後の処理結果は `outcome` に出ます。report や gate の終了0はレビュー合格を意味しません。

予約が見つからない場合や読めない場合は終了20で `{"error": "report_unavailable"}` だけを返します。予約の不在から未取得を判定しません。Dot、任意の省略、登録前の失敗は対象外です。未取得行は全レーンの結果確認後に契約に従い手動で記録します。

#### レビュー予約の例

0.8.9 以降は、登録・個別状態・ゲート・取消・承認・回収の応答と、新しく作る manifest の `ticket` 欄にはローカルの予約 ID を使います。秘密値は本人所有の `$GEMINI_WEB_CLI_HOME/review-owners.json`（0600）に残り、同じ台帳を読める本人だけが ID で予約を操作できます。匿名の `id`（報告の `wait_id`）は操作に使えません。旧版で発行済みの秘密値も入力として受け付けます。旧版は新しい ID を読めないため、一連の操作に使う版をそろえてください。

並行レビューでは通常担当の起動と同時に登録します。シェルの実行トレースを切り、登録結果の `ticket` をそのまま使います。準備・承認には両方とも `--queue-ticket "$ticket"` を追加します。

```sh
dir=.workbench/spec-review/demo/gemini
ticket=$(review-run queue register --kind spec --repo . --review-dir "$dir" --expected-sha "$(git rev-parse HEAD)" | jq -er '.ticket') || exit 1
# 別プロセスで preview、検査、承認を進める
review-run queue status --review-dir "$dir" --ticket "$ticket"
# 追加担当のとき、通常担当がそろった時点で残り予算を待つ
review-run queue gate --review-dir "$dir" --ticket "$ticket"
# 準備中止やゲートの早期終了時
review-run queue cancel --review-dir "$dir" --ticket "$ticket"
```

- 登録時に `REVIEW_RUN_GEMINI_WAIT_SECONDS`（正の整数、既定1800）を読みます。承認待機・gate・status は300秒以上の待機を初めて観測すると `congested` を標準エラーと履歴に通知します。0.8.3 からは gate が動いていなくても、検証後の採用直前に登録時の期限を確認します。期限ちょうどとそれ以後の回答は遅着（終了20、`late`）とし、合否や検証済み件数を更新しません。`recover` でブラウザ枠を取り直しても合否の期限は延びません。gate の JSON の gemini が queue_timeout なら未着を記録して通常担当で判定します。合否担当の不在では合格できません。Task 自体の60分期限は別です。
- 承認時に順番と両上限を満たして取得し、承認済みの写しと固定コミット、制御資料を再検証します。stale は未送信です。起動前なら取消で離脱します。登録だけで承認しないときは必ず cancel します。取り残された登録は期限で失効します。待機・取得プロセスの死亡を検出すると次に譲ります。
- CLI 起動後は gate 終了や対象の変化があっても止めません。不明時は同じ系列の recover だけを行います。遅着は終了20で `late`、`follow_up`（P0/P1の0始まり添字と重大度）が系列の state.json と失敗記録に残ります。元の回答を確認して呼び出し元にIssue候補を報告し、ゲートを開き直しません。所有台帳 review-owners.json を編集・削除しません。処理中の所有者が終了しても年齢だけで引き継ぎません。
- 観測は `review-run queue metrics --since 2026-12-16T00:00:00+09:00 --until 2026-12-16T14:54:00+09:00`。UTC時刻・匿名UUIDv4・事象だけの review-queue.jsonl を登録時刻で集計し、上限時刻は除外します。基準は42/55、取得までの秒数のP90（nearest rank）は約240秒、先着が待機中に別の予約が取得した回数は1。旧履歴の未送信は断念だけ、回答後無効は未記録です。新履歴の unsent は取消・期限切れ・死亡・stale・確定した未送信、invalid は回答後無効を含みます。`overtakes` は登録順と異なる取得の回数で、優先通過や未準備者より先の取得も含みます。履歴は所有権を証明しません。

### Gemini のモデル不一致（0.8.5 以降）

Task のモデル確認結果が `matched` または `unavailable` なら、通常の回答検査に進みます。review-run はモデル不一致を許可するオプションを渡しません。

gemini-web-cli が終了11（`MODEL_MISMATCH`）を返すと、review-run は回答を採用せず、終了20、`error=model_mismatch`、`recoverable=false`、`next_action=backup` を返して枠を解放します。呼び出し側は Neon を待たず、再送もせず、review-execution の予備担当に直ちに切り替えてください。回答原文とモデル判定は `failed-runs/` の該当試行の `answer_body` と `model_report` で確認できます。

### ブラウザの共通予約（0.5.0 以降）

対応する gemini-web-cli からは、Git 外の run、dry-run、ブラウザを使う recover も共通のキューに入ります。

- CLI は専用パイプで `review-run queue browser --kind <task|chat|deep-research> --request-id <ID>` を子プロセスとして起動します。標準出力の最初の JSON 行が `browser=1` で `lease=owned` なら、タブの後片付けを終えてから標準入力に `release` と改行を送り、正常終了を確認します。待機中の切断は取消です。取得後の異常切断では CLI が生きている間は維持し、両プロセスの終了を確認して回収します。
- review-run が起動した Task の PID と要求 ID が実行中の予約に一致した場合だけ `lease=borrowed` を返して即時終了します。元の review-run が解放します。それ以外の応答や起動失敗ではブラウザに接続しません。独自にこのコマンドを起動する必要はありません。
- `owned` と `borrowed` は登録から取得までの `wait_ms` と取得直後の自分を含む占有数 `active` を返します。レビューの run・recover 子には `GEMINI_WEB_CLI_REVIEW=1`、`QUEUE_WAIT_MS`、`QUEUE_ACTIVE` を渡します。同枠の引継ぎは待ち0と引継ぎ時の占有数です。環境変数は計測用で、借用権限には使えません。
- 直接利用の `browser_wait` はレビューの取得率に含めません。Deep Research は `deep_research_held` から解放まで取得した1枠を保持します。送信後の回答停滞で CLI が `STALLED` を返したレビューは、回答未取得のまま枠を解放し、後日の recover は直接利用と同じ列の末尾に並びます。再送しません。

### 所有者が終了した予約の回収（0.4.2 以降）

- 後続が枠を取りに来るたびに、実行中の各 review-run と、起動時に記録した CLI の PID を確認します。どちらかが生存中なら譲りません。要求の lock、active、実行中の試行に生きた PID がある場合も同様です。
- 所有者の終了を確認し、同じ要求 ID の記録が終了済みで lock も無ければ、その場で予約を `orphaned` として解放します。記録が無い、壊れている、終了を確認できない場合は起動から1,800秒経過後に同じ生存確認を行い、活動中の証拠がなければ解放します。旧台帳は登録時刻が起点です。通常の待ち期限の設定はこの上限に影響しません。
- 自動回収の対象はブラウザの枠です。元の系列と送信記録を保持し、未送信扱いや再送はしません。元のディレクトリで下記の `review-run recover` を使うと、同じ要求 ID のまま 直接利用と同じ列の末尾に回収用の予約を取り、遅着した回答の P0/P1 候補を記録します。閉じたゲートは再開しません。回収用の予約は `recovery_wait` として記録し、レビューの取得率の母数から除きます。

### 固定入力と回収（0.6.0）

spec・code・quality-gate とも、成功した preview の HEAD が判定対象です。承認を待つ間や送信後に作成者が編集、ステージ、未追跡追加、削除、commit、branch 切替をしても、元の SHA に対する結果が返ります。新しい HEAD の合否には使えません。新しい回では再 pin します。spec は documents、code は documents と `axis: both` の range、gate は campaign を使います。作業差分や spec の range は指定できません。

0.8.1 から、相対パスのどの階層でも、大小を問わず `.env` で始まるファイルやディレクトリを拒否します。`.envrc`、`.env.example`、`.environment/`、空ファイルも対象です。`x.env` はこの規則の対象外です。preview では `unsafe_path` で停止します。差分（previous、削除・改名元を含む）は blob を読む前に終了20、指定文書、packet、campaign、回答メモは終了64です。

作成前に元の対象、旧差分、削除・改名前の内容を確認します。秘密を示すファイル名の制限に加え、packet・campaign、指定文書、変更前後のファイル全体、差分、回答メモ、写しの元データ、最終 prompt を検査します。次の形があればテスト用の値でも送信前に `unsafe_input`（終了20）で止まります。エラーや診断記録に値や周辺の文は出しません。

- 秘密鍵の PEM 開始行と、キー名がなくても判定できる既知の形式を拒否します。`sk-`、`ghp_`、`github_pat_`、`glpat-`、`AIza`、`xoxa-`、`xoxb-`、`xoxp-`、`xoxr-` は本体が ASCII 英数字・下線・ハイフンの16文字以上で英数字を含む場合、`AKIA` は大文字・数字の本体がちょうど16文字の場合です。接頭辞の大小を区別し、直前が ASCII 英数字・下線なら対象外です。`AKIA` は本体直後にも同じ境界が必要です。
- API キー、token、password、passwd、secret などの後に `:`、`=`、`=>`、`:=` があると、右辺の値を調べます。単純な型注釈を挟む代入も対象です。`api_key: str` や `token = get_token()`、環境変数の参照だけならこの検査を通ります。
- 同じ行で閉じた単引用・二重引用・三重引用・バッククォート内の非空の値は、短い値や空白だけでも拒否します。バッククォート以外では `b`、`rb`、`r`、`@` など所定の接頭辞が引用符に直結する場合も対象です。空文字、`<TOKEN>` や `${TOKEN}` のように名前1個を囲んだ置換記号、星印だけの3文字以上は除きます。補間式や引用した説明も値と同じ形なら止まります。
- 引用符のない値は ASCII 英数字で始まり、英字と数字を含む16文字以上の英数字・下線・ハイフン・`/`・`+` の列が対象です。末尾の `=` は2個まで許し、長さに数えません。この長さによる検査では識別子や数値と同じ形なら通します。PEM と既知の形式の検査は独立して働きます。
- 0.8.1 からは通常のパスでも、行頭の環境変数名（`[A-Z_][A-Z0-9_]*`）が `KEY`、`TOKEN`、`SECRET`、`PASSWORD`、`PASSWD` のいずれかを含み、直後に `=` が続く行を別に検査します。右辺の両端の空白とタブを除き、空、`''`、`""` 以外は数値・参照・マスクも拒否します。合成例では `DB_PASSWORD=hunter2` は止まり、`api_key: str`、`password=example`、`connect(password=example)` は通ります。
  LF・CRLF・CR を改行とし、先頭の差分記号1個（`+`、`-`、空白）、BOM、字下げ、小文字の `export` とその後の空白・タブも扱います。packet・campaign は JSON のエスケープを展開した文字列値も、配列や入れ子を含めてこの規則で調べます。

0.8.2 では、文書例の `"file:〈専用ディレクトリ〉/client-key"` と引用符を含めて完全に一致する値だけを、代入値検査の例外に追加しました。引用接頭辞、別の引用形式、実パス、文字の追加やエスケープは許可しません。環境変数、同じ入力の別の代入、既知の形式は引き続き検査します。

**入力拒否の診断（0.8.2）**　preview と承認時に `unsafe_input`、`unsafe_path`、`untracked_input` で止まったら、標準出力 JSON の `diagnostic` を確認してください。同じオブジェクトを標準エラーに1行の JSON で出し、既存の stale 失敗記録にも加えます。標準エラーに書けなくても拒否します。入力契約の不備やブラウザ障害は対象外です。

- `check` は最初に失敗した検査です。`utf8`、`env_assignment`、`private_key`、`known_token`、`secret_assignment`、`nul`、`unsafe_path`、`untracked_input` のいずれかです。
  試験ファイル（`tests`・`test`・`__tests__`・`e2e` 配下、または `test_*.py`・`*_test.py`・`conftest.py`・`*.test.*`・`*.spec.*`）では、引用符付きの `secret_assignment` は最初の文字列が16文字以上で英字と数字を両方含む場合に限ります。
  0.8.23 以降、試験ファイルの `private_key` は各 PEM 見出し直後の4096バイト内に `[A-Za-z0-9+/]` が32文字以上連続すると拒否します。終了行を越えて探します。
  試験ファイルの `known_token` は本体全体が同じ1文字の繰り返し、または `0123456789abcdefghijklmnopqrstuvwxyz` の先頭からの連続（大小不問、最大36文字）の場合だけ通します。
  差分では区画ごとに判定し、パス不明、試験外、依頼文、packet、campaign にはこの2例外を適用しません。環境変数や引用符のない値など、他の検査は続けます。
  試験ファイルでは、32文字未満に分割した鍵本体や探索範囲外の本体を見逃すことがあります。
- `source` の `before` は変更前（削除を含む）、`after` は変更後です。ほかに `packet`、`campaign`、`document`（authority を含む）、`patch`、`note`、`copy`、`prompt`、名前の検査を示す `path` があります。
- `path` はリポジトリまたは登録済みカタログからの相対パスか生成物名です。所在不明、危険な名前、ASCII 英数字と `._-` 以外を含む要素、英数字32文字以上の連続、全体が256文字を超える場合などは `[redacted]` になります。通常の名前にも非公開情報が含まれ得るので、保存する場合は標準出力・標準エラーとも非公開で扱ってください。

**更新前の preview は承認せず、0.8.3 で作り直してください。** 承認時に制御ファイルのパスは再検査しますが、旧版の写しの内容には新しい検査が及びません。

**検査を通っても、未知の接頭辞、通常パスで環境変数行の条件を外れる短い裸の値や変数名と同形の値、複数行の文字列、言語固有のエスケープや間接的に組み立てた値を見逃すことがあります。** 実データの有無や同一利用者の操作を機械的に保証できません。隔離が必要な資料は扱いません。承認前には manifest、prompt、全写しを全文確認します。Desktop Commander の読み先は `previews/<id>/input/` の files にある path だけです。source や repository は識別用です。元の repo、固定コミット、Git 管理外の review-dir、正本 catalog、packet、campaign、回答メモ、契約、記録先は維持します。

配布は識別行などを含め1組16 MiB、単一4 MiB、一覧512件、変更パス延べ1,536件までです（0.8.19 までは256件と512件）。変更パスは、起点・最後の判定・最後の回答からの最大3つの差分を足して数えます。系列4組、共有ホーム32組、同時作成は全体で4件までです。1組20 MiB を確保し同一ボリュームに1 GiB を残します。snapshot_busy や snapshot_space なら list と gc で確認し、snapshot_limit なら対象範囲を見直します。snapshot_io なら書き込み先を確認します。未承認分は予約取消・失効、世代更新、または24時間で回収対象になります。確認中に失効した場合は再準備します。

0.8.11 からは、本文が200,000文字を超える資料を行の境目で複数の写しに分け、一覧に `part`・`parts`・`start_line`（元の資料での開始行）を載せます。512件と16 MiB は分けた後の写しで数え、単一4 MiB は分ける前の資料で数えます。1行だけで200,000文字を超える資料は分けず、送信前に `snapshot_limit`（`diagnostic` の `check` は `line_length`）で止まります。

0.8.16 からは、Gemini の読む回数を減らすため、一覧で隣り合う小さい写しを1つの束のファイルにまとめます。束の上限は分割と同じ200,000文字で、識別行なども含めて数えます。1件だけのファイルの形は変わりません。

- 束の中の各資料は、`id`・`source`（分割した資料は `part`・`parts`・`start_line` も）を書いた1行、先頭の識別行、本文、末尾の識別行の順に並びます。一覧では同じ束の資料が同じ `path` と `sha256`（束全体の値）を持ち、`first_line`・`last_line` が束の中の両端の識別行の行番号を示します。
- 読了の証明（`reads` の `id`・`first`・`last`）は、束の中でも資料ごとに必要です。1件でも欠ければ `read_incomplete`（終了20）です。
- 0.8.25 からは、識別行の置換・欠け・余分が合計2文字までなら、審査全体で正しい識別行だけがその範囲に入る場合に限り、一致とみなします。隣り合う2文字の入れ替わりは置換2回と数えます。写し間違いを受け入れた場合は、meta・check・標準出力の `warnings` に `accepted_read_mark_typo` と、資料の `id`・`first`/`last` の別を記録します（値は出しません）。別の識別行との完全一致や、正しい識別行に直すのに3回以上の編集が必要な値は無効です。
- 指摘の位置は、束の中の行番号から `first_line` を引いた、元の資料の行番号で報告させます。分割した資料では `start_line - 1` も足します。
- Gemini は1回の依頼で約120回までしかツールを呼べません（実測で113回と116回で停止）。0.8.19 からは、束ねた後のファイルが90件を超える審査も断らず、同じ会話の複数の依頼に分けます（下記）。0.8.16〜0.8.18 の `read_limit` はなくなりました。

**依頼の分割（0.8.19 以降）**　1回の依頼で読むファイルを90件までとし、ほぼ均等に分けます。最大3回です。0.8.20 からは、1回の一覧も256件までとし、小さい資料が多い審査も分けます。まれに4回以上必要なら、送信前に `snapshot_limit` で止まります。90件以下の審査は依頼文も動きも変わりません。

- preview は全回の依頼文を固定し、`prompts` に並べます。承認前に全部を確認します。承認は1回で全回分です。
- 途中の回は読取りと気づきの記録（`notes`）だけを求め、最後の回で範囲全体の判定を1つ返させます。読了の証明は回ごとに検査し、最後に全資料分を合わせてもう一度検査します。途中で1件でも欠ければ次を送らず `read_incomplete`（終了20）です。
- 全回を1つの予約と1つの枠で続けます。2回目以降の送信も `starts_per_hour` と `min_start_interval_seconds` に数え、空くまで待ちます。登録から採用までの期限は、分割の回数が決まった時点（予約済みなら preview、予約なしなら承認）で既定の1800秒×回数に自動で延びます。登録時に `REVIEW_RUN_GEMINI_WAIT_SECONDS` を指定した予約は、その値のままです。枠を待つ時間もこの期限に含みます。
- 回の間に期限切れや取消になれば `queue_timeout`・`cancelled`、2回目以降が失敗すれば Gemini 側の理由で終了20（未取得）です。結果の `split` が止まった回（`number`）と総数（`total`）を示します。成功時は `requests` に各回の依頼 ID と通番を残します。
- `recover` は止まった回の回答を回収するだけで、次の回を送りません。最後の回なら、枠を手放していない限り（停滞や所有者の終了の後は従来どおり遅着）判定まで進みます。途中の回なら `split_interrupted` で終えるので、新しく preview・承認します。
- 分割した各回も会話の最大3問に数えます。`--resume` で3問を超える場合は、preview が `invalid_resume`（終了64、`diagnostic` の `check` は `conversation_turns`）で止まります。`--resume` を外せば新しい会話で審査でき、前回の義務も引き継ぎます。
- 分割した審査の回収が終わるまで、旧版へ戻さないでください。

```sh
review-run snapshot list
review-run snapshot gc --repo . --review-dir "$review_dir"
# 未送信・未予約を確認して取り下げる場合のみ
review-run snapshot gc --repo . --review-dir "$review_dir" --discard "$token"
# 遅着した元回答と follow_up を照合し、候補がない場合も確認後に実行
review-run snapshot gc --repo . --review-dir "$review_dir" --ack-late "$request_id"
```

run と recover の開始・終了時にも回収します。取消後や系列撤去前には gc を実行し、removed と pending を確認します。残件ゼロは0、保留・異常は20、使い方の誤りは64です。処理中や送信不明なら削除せず、元の要求を recover します。リンクや未知の項目、権限異常は統括へ返します。回収後の snapshot_path は配布時の履歴です。evidence_path、結果、正本の再比較に必要な本文は別に保存します。

切替前に全 worktree と直接利用の受付を止め、旧版で予約・実行・未確定を排出します。旧版の pending は同じ版・同じホームで recover します。未解決なら移行を止めます。旧版の series と新版の snapshot-series は相互利用できません。台帳・要求・ログは移動も編集もせず、review-run、gemini-web-cli #58 互換確認、agents の順に揃えて新しい review-dir で開始します。切り戻しも受付停止・排出・遅着確認後、list と各 gc で残件ゼロを確認し、agents、review-run の順に戻します。

導入前後の UTC 各24時間を `queue metrics --since <ISO> --until <ISO>` で比較します。attempts、acquired、wait_p90、stale、invalid、worktree_changed と運用担当の通信側 stats を並べ、未完件数、並列設定、種別を添えます。stale の詳細は系列の failed-runs、起動後の理由は state と照合します。snapshot_enabled は新形式の登録数、worktree_unknown は旧形式などの欠測数です。worktree_changed は新形式のみで、同一予約・同一理由を1回数えます。旧ログの欠測はゼロとみなさず、要求単位で補います。作成者の変更だけによる失効の目標は0件です。

### 準備と送信

本人の PC で gemini-web-cli の iss-00043 対応版（PR #44 の 95c8467 以降、turn v2、チップ・回答ハッシュ・送信前のモデル選択記録に対応）を使います。旧記録に選択の証拠がない場合、新規回収で selected が null の回答は採用できません。専用 Chrome Beta、日本語 UI、同じアカウントで browser status、doctor --kind task、ログインと Desktop Commander 連携を確認します。認証や承認は本人が行い、処理中は他の操作をしません。既定は PATH の Node 24 以上と `/Volumes/990p2t/workspace/tools/gemini-web-cli/src/main.ts` です。GEMINI_WEB_CLI_NODE、GEMINI_WEB_CLI_REPO または単一実行ファイルの --gemini-cmd で指定できます。GEMINI_WEB_CLI_HOME（既定 ~/.gemini-web-cli）と対応版は回収完了まで維持します。既定の操作間隔1秒、Task の期限60分を使います。

清浄な Git repo の直下で、Git が無視する .workbench を用意します。キュー登録と preview の清浄性検査では、並行レビューの出力を含むルート直下の .workbench/ 内の未追跡ファイルを除外します。追跡済みファイルの変更や、入力に指定した packet・campaign・回答メモの変更は引き続き検査します。packet・campaign・回答メモは repo 内、文書と authority は原則として HEAD の通常ファイルに限ります。下記の SpecDock 正本だけ例外があります。spec と code は packet_version 2、documents、objective が必要です。code の range は祖先と今回の HEAD をともに40桁で記した `base..head`、quality-gate は campaign の base_sha と authority_paths を使います。この例外以外の外部資料、親参照、リンク、秘密名、binary、非 UTF-8 を含むと依頼できません。改名元や削除も対象です。

spec と code の packet では、`repository` に Git 作業ツリーのルートの絶対パス、`worktree` に状態 `"clean"` を指定します（0.4.1 以降）。従来の `worktree` 省略とルートの絶対パス指定も使えます。preview 時に作業ツリーに変更がある場合や、指定された状態やパスが一致しない場合は準備できません。

```sh
review_dir=.workbench/spec-review/demo/gemini
review-run run --repo . --kind spec --review-dir "$review_dir" --packet .workbench/packet.json \
  --provider google --backend gemini-web --model neon --preview
```

code は --kind code と専用の packet、quality-gate は --kind quality-gate と --packet の代わりに --campaign .workbench/campaign.json を使います。目的・checkpoint ごとに独立した末尾 gemini の空のディレクトリを指定します。--slug の場合は通常のディレクトリの下に gemini/ が付きます。--output には同じ review-dir 直下の未使用の .json を指定できます。

1. preview の終了0は準備完了（validated=false）です。表示された manifest、prompt、写しを全件読みます。差分、削除、過去の義務、設定、fixture、メモも含め、秘密、顧客情報、許可のない個人情報、他のレビューの情報がないことを確認します。判断できなければ停止します。
2. 同じコマンドの --preview だけを `--approve-input <表示されたsha256>` に置き換えます。制御資料や引数を変える場合は再準備します。結果は0が合格、10が検証済み不合格、20が未取得です。最新の検証済み結果は latest.meta.json に対応します。途中の単独ファイルは使いません。
3. 再評価は変更を commit し、再 pin 後、準備と承認の両方に --resume を付けます。任意の明示 ID は使えず、直近の回答の会話だけを最大3問まで継続できます。review-response.md を review-dir に置くか --response-note で指定します。自動検出は --no-response-note で止まります。新しい会話に移る場合は --resume を外します。読取不備で20でも回答済みの位置は進み、最後の0/10の義務は新会話にも引き継ぎます。通常2回と回復判断の管理は呼出し側が担います。

### SpecDock の正本を含める（0.3.3 以降、code は 0.8.17 以降）

Google の spec・code の `documents` と quality-gate の `authority_paths` では、対象と同じ clone の main checkout にある `spec-dock/.canonical` も使えます。開発用の linked worktree からも指定できます。回答メモ、packet、campaign の置き場所には例外がありません。code の審査対象は正本を渡しても変わらず、対象 repo の清浄な HEAD と `range` の差分に固定します。

1. `spec-dock canonical status --offline --json` で catalog の登録先と head を確認します。review-run 自体は Git の worktree 登録、ブランチ `spec-dock/canonical`、共通 Git ディレクトリ、追跡済みの `.spec-dock-canonical.json`（format 1）を照合します。
2. 下の例で scope を実際の正本ディレクトリに置き換えます。対象は requirement、design、plan、spec の .md と .cue だけです。各文書には実体の絶対パスと SHA-256 が必須です。リンク、隠しディレクトリ、秘密名、バイナリ、非 UTF-8、未追跡、正本 HEAD の通常 blob と異なる内容は送れません。SpecDock の保存が終わってから固定してください。
3. 通常どおり preview で manifest の `canonical_head`、`git_blob`、`sha256`、prompt と全写しを確認し、秘密、実データ、他の審査担当の結果がない場合だけ承認します。確認中や回収時に別文書の保存で正本 HEAD が進んでも、入力文書の現在の Git blob と作業ファイルが preview の内容に一致すれば続行します。送信後の中断時は recover の手順を守ります。

```sh
scope=/path/to/main/spec-dock/.canonical/00000-00999/iss-00001
# objective を含む既存の packet に追加する前に一覧を確認
review-run pin --repo . --dir "$scope" --packet .workbench/packet.json --dry-run
review-run pin --repo . --dir "$scope" --packet .workbench/packet.json
# gate では次の出力を campaign の authority_paths に設定
review-run pin --repo . --dir "$scope" --format authority-paths
```

spec と code の再審査では再固定し、前回の検証済み回と直近の回答済み回から変更・追加・除外した正本の旧新本文も確認します。比較用の写しも送信対象です。旧版を送れないときは承認しません。gate の campaign は固定です。authority の変更には別の campaign と未解決事項の引き継ぎが必要です。

### 資料の読み落とし

0.3.2 以降の新しい preview では、Gemini に各資料の応答を待ってから次を読み、回答前に全 ID と両端の識別行を照合するよう依頼します。不足した資料だけを同じ turn で順に各1回読み直すよう指示します。途中のツール呼び出しは review-run から確認できません。旧版で作った preview にはこの指示がないため、送信前なら新しく preview してその SHA を承認してください。

最終回答の証拠に不足が残れば終了20（read_incomplete）です。確定後の recover は結果を再表示するだけです。同じ会話で再確認する場合は、残りの質問枠があるときに限り、上記の --resume で再度 preview・承認し、次の turn で全資料を確認します。

### 全体の確信度の欠落（0.8.12 以降）

spec と code で Gemini の回答に `overall_confidence_score` だけがないときは、結果を捨てません。この値は合否に使わないため、他の項目をすべて契約どおりに検査し、判定に応じて終了0または10にします。結果の JSON には値を補わず欠けたまま残し、meta と check と標準出力の `warnings` に `missing_overall_confidence_score` を記録します。`null` や範囲外の値、他の項目の欠落は、これまでどおり終了20（validation_failed）です。

契約の `validate-review.py` も、この項目だけの欠落を警告として扱います。対応前の古い契約の写しでは終了20になります。

### 再審査の指摘の種類（0.8.13 以降）

0.8.18 からは、spec と code の合格で指摘が0件のとき、`review_status_reason` が `null` でも結果を捨てません。合否・指摘・読了の証明は変えず、この欄にだけ review-run が補ったと分かる固定の文を入れ、`warnings` に `corrected_null_review_status_reason` を記録します。不合格、指摘がある回答、説明に「未確認」などの語がある回答、欄の欠落や空文字は、これまでどおり終了20です。

**指摘の優先度（0.8.24 以降）**　Gemini の `findings[].priority` が文字列の場合、前後の空白と大文字・小文字の違いを除いて `P0`〜`P3` または `0`〜`3` に完全に一致するものだけを整数に直します。元の回答は保持し、`warnings` の `corrected_priority` に欄の位置（`field`）、元の文字列（`from`）、整数（`to`）を記録します。合否は数値で返された場合と同じ基準で判定します。

**見本と欄の名前（0.8.21 以降）**　依頼文に、指摘1件（quality-gate は観点1件も）の完全な見本を、契約と同じ欄の名前と仮の値で載せます。見本の値が残る回答は終了20（validation_failed）です。欄の名前だけが違う次の回答は、契約の名前に直し、`warnings` に `corrected_field_name` と、場所（`field`）・元の名前（`from`）・直した名前（`to`）を記録します。値、合否、重大度、行番号は変えず、直した後に契約のすべての検査を行います。

- code の `code_location` で、`repository_relative_path` の代わりに `absolute_file_path` があり、値が一覧にある資料の相対パスと一致するとき（差分と回答メモは除く）
- quality-gate の `perspectives` で、`id` の代わりに `perspective` か `name` があり、値がキャンペーンの同じ順番の観点と一致するとき

どちらも、その場所で欠けた必須の欄が1つ、契約にない欄が1つのときだけです。

**判定時の必須欄と観点の完了状態（0.8.26 以降）**　判定を求める回だけ、資料一覧の後に契約の schema から取り出した `result` の必須欄と配列の記入例を載せます。quality-gate の `perspectives[].status` は `complete` または `incomplete` です。

同じ観点に `"status": "pass"` と契約外の `"coverage": "complete"` がそろう場合だけ、`coverage` の値を `status` に移し、`coverage` を削除してから上記の観点名を確認します。移動は `corrected_field_name` に記録します。出し直しの比較でも元の回答に同じ補正を行います。補正後も必須欄が欠けていれば、次の条件で出し直しを求めます。

**形式だけの出し直し（0.8.22 以降）**　全資料の読了が証明され、誤りが契約の形だけの回答は、同じ会話で1回だけ、誤りの欄と種類を示して `result` と `dispositions` を出し直させます。資料は読み直させません。

- 対象は、必須の欄の欠け、契約にない欄、型、値の書式、JSON のコードブロックの形です。読み残し、SHA の不一致、契約にない値や範囲外の値、合否・重大度と指摘の矛盾、見本の写し、未確認の範囲の申告がある回答と、JSON として読めない回答は頼まず、これまでどおり終了20です。
- 出し直しは元の回答と欄ごとに比べます。合否、指摘の数と順序、重大度、題名、本文、場所、前の義務の処分など、元にあった値が1つでも違えば `repair_changed`（終了20）です。認めるのは、`"1"` と `1` のような型、改行、題名の `[P1]` の付け足し、リポジトリの絶対パスと相対パスの違いだけです。
- 元になかった必須の欄は新しい値を受け入れます。合否を決める欄も、契約の検査で元のほかの欄と矛盾しないときだけ受け入れます。同じ場所に契約にない欄があった場合、合否・重大度・場所などの新しい値は、その欄の値と一致する必要があります。
- 採用すると `warnings` に `repaired_format` と誤りの欄・種類を記録し、`requests` に2つの依頼、証跡（`evidence_path`）の `repair` に元の回答と出し直しの全文を残します。不採用のときは両方とも `state.json` に残ります。
- 出し直しも会話の最大3問に1問と数えます。分割や `--resume` で3問を使い切っていれば頼みません。1回の審査の後に頼むと残りは1問、2問目の後なら残りは0問で、次は `--resume` を外して新しい会話で審査します。
- 予約と枠はそのままで、送信は開始回数と間隔の制限に数えます。期限は既定なら送信の前に1800秒延ばします。`REVIEW_RUN_GEMINI_WAIT_SECONDS` を指定した予約は延ばしません。頼む前に取消や期限切れになっていれば送りません。
- 出し直しの依頼文（`previews/<id>/repair.md`）は承認後に作るため、preview には出ません。固定の文、契約の欄名と誤りの種類、見本、契約の schema だけで、資料や回答の値は入りません。
- `recover` は送信済みの出し直しを回収して判定まで進みますが、出し直しを新しく頼むことはありません。出し直しの回収が終わるまで、旧版へ戻さないでください。

**無効の診断（0.8.18 以降）**　次の2つの終了20では、標準出力と失敗記録の `diagnostic` に理由を載せます。回答の本文と識別行の値は出しません。

- `validation_failed`：`check` は `validation`、`errors` は誤りのあった欄（`field`）と種類（`problem`）です。種類は `missing`、`unexpected`（契約にない欄。名前は出さず、親の位置だけ）、`type`、`value`、`range`、`length`、`format`、`mismatch`、`contradiction`、`invalid`、`example`（依頼文の見本の値が残っている。0.8.21 以降）です。
- `read_incomplete`：`check` は `reads`、`total` は全件数、`mismatched` は合わなかった件数、`items` は資料の `id` と種類です。種類は `missing`（欠け）、`duplicate`（重複）、`order`（順序違い）、`read_error`（Gemini が未読と申告）と、`first`・`last`（先頭・末尾の識別行の違い）です。識別行の違いは `other_mark`（別の識別行）、`ambiguous`（正しい識別行と別の識別行のどちらにも2回以内の編集で直せる）、`unknown`（その他）に分けます。一覧にない id があれば `unexpected` に件数を出します。

spec と code の再審査で `dispositions` の `kind` が別の文字列なら、他の検査に通った場合に限り、保存する証跡では前の指摘の `"finding"` に戻します。補正が複数件でも meta と check と標準出力の `warnings` に `corrected_disposition_kind` を1つ記録します。`kind` の欠落や文字列以外の値は引き続き無効です。

### 中断と復帰

```sh
review-run recover --repo . --review-dir "$review_dir"
```

中断・出力不明なら同じ review-dir でこのコマンドだけを実行します。未完なら保存した ID で status を照会し、可能な場合に recover を1回行います。処理中は終了を待って再照会します。確定後は再表示のみです。20 の理由は出力と failed-runs/ を確認します。worktree_changed なら git status と git diff を確認して統括へ報告します。比較不能や変更で拒否された回答は採用できません。確認済み not_sent の終端は原因解消後、新しい回として準備できます。

通常回収で回答を取得できず、本人が元の review-run、gemini-web-cli、回収処理の全終了を確認し、回答を断念するときだけ次を実行します。

```sh
review-run recover --repo . --review-dir "$review_dir" --abandon "$request_id" --reason "終了確認済み。回答を回収できないため"
```

放棄は終了20です。遅着回答は採用せず、同じ対象、メモや SHA だけの変更、旧会話への再送はできません。別の変更を新会話で依頼するか、独立した別 provider を使います。review-dir・U1 記録を消去、複製しないでください。問題時は新規依頼を停止し、同一版で回収を続けます。旧入口での二重送信は禁止です。

両端の読取証拠は精読を保証しません。モデルは選択までの確認です。Desktop Commander の権限隔離、比較の間に戻った変更、固定外の無視ファイル、repo 外の操作は保証範囲外です。実機の長さ・チップ・継続・回収は S9 で確認します。旧経路の切替は U1/U2 対応版の配備、実機確認、旧安全策の移植、全関門を U3 が確認してからです。旧形式の未回収分は旧手順で整理します。

## 従来経路の特徴（Anthropic / OpenAI）

1. **APIクレジット優先 → 枯渇時はサブスクリプション枠へ自動フォールバック**
   - 設定ファイルと `.env` で API クレジット枠のキーを設定できます。API の枠は `api_backend` で公式 CLI または Pi を選び、サブスクリプション枠では公式 CLI を使います。
   - 各社の上限・残高切れの応答を検知すると provider ごとの自動停止を開き、自動的に通常サブスク枠へ切り替えて続行します。確かめ直しの間隔（既定6時間）が過ぎると API クレジットの枠をまた試します。
2. **既定は常にフレッシュ起動、`--resume [SESSION_ID]` で明示的に継続**
   - 引数なしで実行すると常に新しい白紙レビュアーで起動します（別のレビューへ誤って前回セッションを引き継ぐ事故を防止）。
   - `--resume` を付けるとレビューディレクトリ内の `latest.meta.json` の最新セッションを継続し、`--resume <session_id>` で特定のセッションIDからの継続も指定できます。
   - Claude・Codex・Pi で作業ツリーの変更により回答を退けたセッションは、同じレビュー先の `failed-runs/` の記録から判別します。`--resume` はその会話を再利用せず、最後の有効な結果をもとに新しい会話で再開します。退けたIDを明示すると起動前に終了64になります。旧版の記録に却下理由が残っていない場合は判別できません。
   - 枠やバックエンドが切り替わった場合や通常の継続ができない場合は、前回の P0/P1 と著者回答メモを新しいセッションに引き継ぎます。
3. **安全な `.workbench` 自動解決（`use-workbench ensure` 連携）**
   - `.workbench` が存在しない場合は自己無視 `.gitignore` (`*`) 付きで安全に自動作成し、`git status` を汚しません。異常なパスは確実に弾きます。
4. **JSON 正本出力 ＋ `validate-review.py` 自動検証**
   - 結果 `round-<n>.json`、メタデータ `round-<n>.meta.json`、検証結果 `round-<n>.check.json` を生成します。たとえば `--output result.json` の場合は `result.json`、`result.meta.json`、`result.check.json` です。`--no-validate` のときは検証結果を作りません。
   - Claude・Codex・Pi の実行中に作業ツリーの digest が変わると、終了20で回答を退けます。結果と meta は出力せず、`latest.meta.json` は更新しません。`--no-validate` の場合も却下理由を `.check.json` の `errors` に記録します（`valid: false`）。自動採番では次の番号に進みます。標準出力の `failed_run_path` は `failed-runs/` 内の実行記録を指します。
   - Anthropic には、契約 schema のコピーから最上位の `$schema`・`$id` と各階層の条件キーワードを除き、必要な型を補ったものを渡します。結果の合否は `validate-review.py` が元の契約で判定します。変換できない schema はレビュアーを起動する前に exit 64 になります。

## 仕様書の入力

すべてのレビューに固定済みの仕様書が1件以上必要です。`--resume` でも同じ入力検査を行います。

- `spec` と `code` は `--packet` で版2の JSON を渡し、`documents` に文書を列挙します。役割は `requirement`、`design`、`plan`、`spec`、`decision`、`authority` です。
- `quality-gate` は `--campaign` で campaign JSON を渡し、`authority_paths` に文書を列挙します。campaign の `repository` は `--repo` と同じ実体を指す必要があります。補足情報として `--packet` を渡す場合は、`documents` や `authority_paths` を含めないでください。

`spec`・`code` 用の packet の例です。

```json
{
  "packet_version": 2,
  "objective": "仕様と実装の整合を確認する",
  "documents": [
    {"path": "docs/specs/demo/requirement.md", "role": "requirement"}
  ]
}
```

`sha256` を省略した相対パスは、HEAD の通常のファイルと作業ツリーのバイト列が一致することを照合します。`sha256` を指定した文書は実体をたどり、バイト列を照合します。campaign の `authority_paths` では前者を相対パスの文字列、後者を `{ "path": "絶対パス", "sha256": "64桁の小文字16進" }` で指定します。`--expected-sha` を指定した場合はレビュアーを起動する前に HEAD と照合します。

照合した UTF-8 文書を元の書式で埋め込みます。合計が `--inline-limit-kb`（既定120 KiB）を超えた場合は全件、UTF-8 として読めない文書はサイズにかかわらず、実行ごとの `spec-snapshot/round-<n>-<run_id>/` にコピーします。固定元と文書の SHA-256 は `spec_binding_source` と `spec_bindings` に記録します。検証済みの版2の記録から同じセッションを継続する場合は、役割・パス・ハッシュが同じ文書の再掲を省き、外した文書を明示します。

### `review-run pin` で一覧を作る

```sh
review-run pin --repo . --dir docs/specs/demo --packet packet.json --dry-run
review-run pin --repo . --dir docs/specs/demo --packet packet.json
review-run run --kind spec --repo . --slug demo --packet packet.json
```

`--dir` は直下の `requirement`、`design`、`plan`、`spec` の `.cue`・`.md` を列挙します。対象外のファイルは標準エラーに表示します。文書を個別に指定するときは `--doc decision=notes/decision.md` のように役割を付けます。既存の JSON packet には `documents` を追記し、`--replace` を指定すると一覧を置き換えます。`--dry-run` は書き込む予定の JSON を標準出力に出します。

`--replace` は既存の `expected_sha` を HEAD に更新します。`worktree` が `clean`・`dirty` の場合は、契約の `worktree-digest.py` で状態を取り直し、変更があれば `worktree_digest` を設定し、なければ削除します。契約の場所は `REVIEW_CONTRACT_DIR` で指定できます。packet 自身の書き込みで状態が変わらないよう、状態を記録する packet は Git が無視する `.workbench/` か作業ツリー外に置いてください。旧形式の `worktree` の絶対パスは保ちます。

既存の `output_path` が `round-<n>.json` の場合、`--replace` は同じディレクトリで次に使う番号に更新します。Claude・Codex・Pi は結果と check の最大番号の次、Gemini は台帳の次の番号です。独自のファイル名はそのまま残し、出力先を省略した packet には追加しません。`run` の保存先は `--output` が優先し、省略時はレビュー先で自動採番します。Gemini は packet に `output_path` があると保存先との一致も確認します。

quality-gate では次の出力を campaign の `authority_paths` に設定し、`review-run run --kind quality-gate --repo . --slug demo --campaign campaign.json` を実行します。

```sh
review-run pin --repo . --format authority-paths --doc docs/specs/demo/requirement.md
```

## 0.1.x からの移行

YAML や旧版の packet は版2の JSON で作り直します。旧 packet の `authority_paths` に指定していたファイルは、`spec`・`code` では `documents` に `decision` または `authority` として登録し、`quality-gate` では campaign の `authority_paths` に移します。

| 廃止した `run` の引数 | 移行先 |
|---|---|
| `--spec-scope`・`--spec-dir` | 呼び出し側で文書の場所を選び、`review-run pin --dir DIR` で固定する |
| `--authority` | `review-run pin --doc authority=PATH` で packet に加える。quality-gate 用は `--format authority-paths` を使う |
| `--no-auto-spec`・`--spec-dock-cmd` | 引数を外し、版2の packet または campaign で文書を指定する |

廃止引数を指定すると標準出力の JSON に移行先を表示し、exit 64 で終了します。

## 終了コード

| コード | 意味 |
|---|---|
| `0` | 検証に合格、または `--no-validate` で結果が作成された。`pin` は一覧の作成に成功 |
| `3` | API の枠を使えず、サブスクリプションの枠でも実行できない |
| `10` | 検証済みのレビュー結果に P0 または P1 がある |
| `20` | HEAD や文書の固定が不一致、レビュアーの実行に失敗、またはレビュー結果が無効 |
| `64` | 入力形式の誤り、文書がない・読めない、廃止引数などの入力エラー |

## 著者回答メモ

`--resume` で継続するときや、前回のメタデータがある状態で `--with-prior` を使うときは、レビュー出力先の `review-response.md` を自動で取り込みます。ファイルを指定するには `--response-note`、自動取り込みを止めるには `--no-response-note` を使います。2つのオプションは排他です。

取り込んだ場合はパスと由来（`auto` または `explicit`）を標準エラーに出し、`round-<n>.meta.json` の `response_note` に `path`・`source`・`sha256` を記録します。取り込まなかった場合は `null` です。最新結果を更新した場合は `latest.meta.json` にも同じ値を記録します。

## quality-gate の前回の義務

`--kind quality-gate` の検査（`validate-review.py --kind quality-gate --prior`）は、前回の結果の P0・P1 の指摘、`incomplete` の観点、`unreviewed_areas`、`unresolved_items` を「前回の義務」として数え、今回の結果の `prior_obligation_dispositions` が同じ件数・順序・ID で処置を書いているかを確かめます。review-run は、どの経路でも、この一覧をレビュアーに渡します。

- **取得**: レビュアーを起動する前に、前回の結果とキャンペーンを一時ディレクトリに1回だけ写し、契約の `validate-review.py --kind prior-obligations` を1回呼んで一覧を取ります。一覧の導出は契約だけが持ち、review-run は値を加工しません。最後の検査の `--campaign`・`--prior` と、白紙のセッションへの引き継ぎの前回の P0/P1 の本文にも同じ写しを使います。実行の途中で元のファイルが書き換わっても、取得と検査は同じ内容を見ます。
- **全経路で同じ欄**: `--resume`（再開）、`--resume <session_id>`、`--with-prior`、どちらもない新しいセッション、再開に失敗した後の新しいセッション、provider や課金枠の切り替え、Claude・Codex・Pi のどれでも、プロンプトに同じ「前回の義務（prior_obligations）」の欄を入れます。欄は一覧の JSON 配列と、指摘・観点の義務が指す前回の項目の参照（JSON オブジェクト）を持ちます。前回がない初回や義務が0件のときは、空の配列と `prior_obligation_dispositions: []` を返す規則を入れます。`spec`・`code` には入れません。
- **前回があるはず**: `latest.meta.json` が存在する（壊れたシンボリックリンクを含む）か、`--resume <session_id>` でその回の meta が見つかったときです。このとき前回の結果を読めない、または一覧を取れないなら、空の一覧で続けずにレビュアーを起動せずに終わります（`round-<n>.*`・`failed-runs`・`latest.meta.json` は書きません）。`--no-validate` でも同じです。

| 状況 | 終了コード |
|---|---|
| `latest.meta.json` が壊れている・JSON のオブジェクトでない、`output_path` がない・読めない、写しを作れない、契約が前回を不正とした（契約の 20） | `20` |
| 契約が `--kind prior-obligations` に対応していない（古い契約の 64 を含む）・出力が壊れている、`validate-review.py` がない | `64` |
| `--resume <session_id>` の meta が見つからない、または最初に見つかった meta の `validation_exit_code` が整数の `0`・`10` でない（無効・未検査の回） | `64` |

- **契約**: `--kind prior-obligations` を持つ `review-contracts`（`~/.agents` の `libexec/review-contracts`）が必要です。古い契約では quality-gate の再レビューが exit 64 で止まります。
- **検査の `--prior`**: 前回の結果を固定したときは必ず `--prior` を付けます。渡すはずのファイルがないときに黙って外さず、exit 20 にします。
- **記録**: quality-gate の `round-<n>.meta.json`（と更新するときの `latest.meta.json`）に、`prior_obligations` として元のパス（`source_path`）・SHA-256（`sha256`）・義務の ID の並び（`obligation_ids`）を残します。前回がないときと `spec`・`code` では `null` です。

## 組み込みプロンプト（Markdown で直接メンテナンス可能）

プロンプト本文は Python コードへハードコードせず、`src/review_run/prompts/` に Markdown として同梱しています。

- `src/review_run/prompts/common-role.md`: 全レビュー種別共通の規約（独立性・読み取り専用・証拠境界・P0〜P3基準・JSON出力）
- `src/review_run/prompts/spec-review.md`: 仕様レビュー固有の観点
- `src/review_run/prompts/code-review.md`: コードレビュー固有の観点（`axis: both`）
- `src/review_run/prompts/quality-gate.md`: 最終品質ゲート固有の観点
- `src/review_run/prompts/re-review-resume.md`: 2回目自動レジュメ時のフォーカス指示
- `src/review_run/prompts/re-review-handoff.md`: 枠切替等で白紙フォールバックした際の構造化引き継ぎ指示
- `src/review_run/prompts/prior-obligations.md`: quality-gate の「前回の義務」の欄の見出しと処置の規則（一覧の JSON は実行時に付ける）
- `src/review_run/prompts/pi-readonly.md`: Pi に渡す読み取り専用の指示

実行時には上記 Markdown に加え、`--contract-dir`（既定 `~/.agents/libexec/review-contracts/`）にある詳細メソッド・JSON Schema・`quality-gate` の `active_perspectives` 観点本文を自動で合成します。プロンプトを修正した場合は Markdown を編集して `uv tool install --force` で再導入するだけで反映されます。

## 設定ファイル（`~/.config/review-run/config.toml` / `.env`）

`config.example.toml` を `~/.config/review-run/config.toml` へコピーして利用します。

```toml
[auth]
anthropic_key_env = "REVIEW_RUN_ANTHROPIC_API_KEY"
openai_key_env = "REVIEW_RUN_OPENAI_API_KEY"
# 必要に応じて .env ファイルを指定（既定: ~/.config/review-run/.env が存在すれば自動読込）
# env_file = "~/.config/review-run/.env"

[defaults]
effort = "medium"   # provider ごとの effort がないときに使う

[providers.anthropic]
model = "claude-opus-5-5"
effort = "medium"

[providers.openai]
model = "gpt-6.2-sol"
effort = "high"
api_backend = "pi"
```

## モデルと推論レベル（effort）

- 既定のモデルと effort は、`[providers.anthropic]`・`[providers.openai]` で provider ごとに決めます。コードに固定した既定のモデルはありません。provider の `effort` がなければ `[defaults].effort`（それもなければ `medium`）を使います。
- `model` のない provider は候補から外れ、そこへはフォールバックしません。許可された provider のどれにもモデルがなければ exit 64 です。値が文字列でない・空のときも exit 64 です。
- `--model`・`--effort` を付けると、その値を推定や変換をせずに、試すすべての provider へそのまま渡します。provider に合わない値なら、その CLI のエラーとして試行が失敗し、`attempts` に残ります。
- `review-run status` は、provider ごとに設定ファイルから解決したモデル・effort・billing・`api_backend` を表示します。

## provider ごとの billing

- `[providers.<provider>].billing`（`auto`・`api-only`・`sub-only`、既定は `auto`）で、その provider が試す枠を絞れます。試すのは、全体の billing（`--billing`、なければ `[defaults].billing`）とこの設定の両方が許す枠だけです。許されない枠は候補にせず、`attempts` にも残しません。候補が1つもなければ exit 3、値が正しくなければ exit 64 です。
- API の枠を試さない provider の API キーは解決しません（`.env` も読みません）。
- `--resume <SESSION_ID>` の session の枠がこの設定で許されないときは exit 64 です。
- OpenAI の API の枠で `codex` を選んだ場合は、`CODEX_API_KEY` と互換用の `OPENAI_API_KEY` でキーを渡します。サブスクリプションの枠では、どちらも子プロセスの環境から除きます。
- 例: API クレジットを Codex に使えない OpenAI の組織（ChatGPT サブスクリプションの月額 API クレジットの特典に登録されたもの）では、`[providers.openai] billing = "sub-only"` にすると、失敗が決まっている試行を省けます。

## API クレジット枠のバックエンド

`[providers.<provider>].api_backend` で API クレジット枠の実行先を選びます。未指定時の既定は公式 CLI です。サブスクリプション枠は設定値にかかわらず公式 CLI で実行します。

| Provider | 既定 | 指定できる値 |
|---|---|---|
| Anthropic | `claude` | `claude`、`pi` |
| OpenAI | `codex` | `codex`、`pi` |

Pi を使う場合は `npm install -g @mariozechner/pi-coding-agent` で導入します。動作を確認した版は Pi 0.73.1 です。既定の実行ファイル名は `pi` で、`review-run run --pi-cmd <path>` で指定できます。

1. Pi には `read`・`grep`・`find`・`ls`・`git_readonly` を渡します。同梱の拡張だけを明示的に読み込み、拡張・skill・プロンプトテンプレート・テーマ・文脈ファイルの自動探索を止めます。
   同梱の拡張は `readonly_git.ts`（`git_readonly` の道具）と `anthropic_thinking.ts` の2つです。`anthropic_thinking.ts` は、Anthropic の Claude 5 系以降のモデル（`claude-<名前>-<主版>` の主版が5以上）への要求で、Pi 0.73.1 が送る `thinking.type: "enabled"`（`--thinking off` では `"disabled"`）を `{type: "adaptive"}` に書き換え、`output_config.effort` に review-run の effort を入れます（`off`・`minimal` は `low`）。Claude 5 系はこの2つを 400 で拒むためです。Pi が既に `adaptive` を送る要求、Claude 4 系以前、Anthropic 以外の要求は変えません。effort は環境変数 `REVIEW_RUN_PI_EFFORT` で拡張に渡します。
2. `git_readonly` は `status`・`diff`・`show`・`log`・`rev-parse`・`ls-files`・`merge-base`・`branch --show-current` とサブコマンドごとの許可リスト内の引数だけを実行します。シェルを介さず、出力は 64 KiB、実行は 15 秒までです。`GIT_NO_LAZY_FETCH=1` で部分クローンの自動取得を止めるため、Git 2.45 以上が必要です。古い Git では他の読み取り道具を使えます。
3. 実行前後で作業ツリーの digest を照合します。変化した場合は exit 20 で結果を拒みます。
4. Pi には出力の schema を強制する手段がないため、Pi へ渡すプロンプト（白紙と `--resume` の継続の両方）の末尾に「## 出力の JSON Schema」の節を足し、その kind の契約の出力の JSON Schema の全文と、最後の応答をこの schema に合う JSON の object だけにし `reviewed_sha` に実行対象の expected_sha を入れる指示を書きます。公式 CLI（`claude`・`codex`）の経路のプロンプトは変えません。

Pi の作業ディレクトリは review-dir 配下の専用ディレクトリです。`PI_CODING_AGENT_DIR` は試行ごとの一時ディレクトリに設定し、試行後に削除します。Pi に渡す認証は選んだプロバイダーの `OPENAI_API_KEY` または `ANTHROPIC_API_KEY` です。レビュー対象の `.pi/` や利用者の Pi の OAuth 設定は読み込みません。

`--resume` は同じ provider・課金枠・バックエンドで、専用作業ディレクトリに対応する保存済みセッションを継続します。継続できない場合は、前回の P0/P1 と著者回答メモを引き継いで新しく起動します。

## フォールバックの記録

候補は「API クレジットの枠 → サブスクリプションの枠」の順で、各枠の中では provider の順（`auto` は anthropic → openai）に試します。機械的に失敗した候補は、`--billing` の値にかかわらず次の候補へ進みます。

- 標準出力の要約と meta には、選んだ経路の `backend`（`claude`・`codex`・`pi`）、`model`・`effort`・`fallback`・`fallback_reason`・`attempts` を記録します。`attempts` は候補ごとの `{provider, backend, billing_tier, model, effort, mode, outcome, reason_code, cli_exit_code}` で、候補から外したもの（`missing_model`・`missing_api_key`・`circuit_open`）も `skipped` として残ります。
- 最優先の経路以外で結果を得たとき（resume に失敗して白紙で得たときを含む）は `fallback: true` になり、標準エラーに `review-run: WARNING: fallback <provider>/<tier> -> <provider>/<tier> (<reason_code>)` を1行出します。標準出力は JSON だけです。
- 結果がサブスクリプションの枠で、同じ実行の API クレジットの枠の候補が失敗したか `circuit_open`・`missing_api_key` で飛ばされたときは、要約と meta に `api_credit_fallback` を出します。形は `{"to": "<provider>/subscription", "attempts": [{provider, outcome, reason_code}], "circuit": {<provider>: {"next_check_at": ...}}}` で、`circuit` には自動停止が開いている provider だけが入ります。API クレジットで成功した実行、API クレジットの枠を許さない設定（`--billing sub-only` など）では `null` です。すべての候補が失敗した exit 20 では出しません。標準エラーにも `review-run: WARNING: API credit not used: <provider>/api_credit <reason_code>[, ...]; ran on <provider>/subscription` を1行出します。
- 子プロセスの stdout・stderr の生の文字列は、要約・meta・状態のファイル（circuit・最後の API クレジットの試行）に残しません。失敗の詳細は、API キーを伏せ、URL を `<url>` に置き換え（OpenAI の上限の文の URL はキーや組織の ID を含むため）、1行・200 文字に縮めて標準エラーにだけ出します。
- すべての候補が失敗したとき（exit 20）は、`attempts` を要約と `<review-dir>/failed-runs/` に残し、round の番号と `latest.meta.json` は進めません。
- `latest.meta.json` は、`validate-review.py` が exit 0 か 10 のときだけ更新します。meta の `validation_exit_code` に検証の終了コードを残します。`--no-validate` の実行では最新の記録を更新せず、要約に `validated: false` を出します。
- `--output` に既にあるファイル（または付随する `.meta.json`・`.check.json`）を指定すると、上書きせず exit 64 です。
- `--resume <SESSION_ID>` は、review-dir の meta からその session の provider と枠を探し、その経路で resume します。見つからず `--provider auto` なら exit 64 です。

## API クレジットの枠の失敗と自動停止（0.8.0）

API クレジットの枠の試行の失敗は、次の文言（大文字・小文字を問わない）を含むときだけ枯渇（`quota_exhausted`）と判定します。

| 提供元 | 文言 |
|---|---|
| OpenAI | `reached its configured spend limit`、`insufficient_quota`、`exceeded your current quota`、`billing_hard_limit_reached`、`billing hard limit`、`credit_balance_exhausted` |
| Anthropic | `credit balance is too low`、`reached your specified api usage limits`、`reached your specified workspace api usage limits` |

0.7.0 までの汎用の文言（`quota exceeded`、`out of credits`、`payment required`、`status 402`、`http 402`）は、警告やレビューの本文にも現れうるので API クレジットの枠では使いません。サブスクリプションの枠の判定は 0.7.0 のまま（汎用の文言を含む）で、`quota_exhausted` のときは継続の失敗の後に白紙で試し直しません。HTTP の 429 は速度の制限でも返るので、状態だけでは判定しません。

Pi の経路の判定:

- Pi が exit 0 で、最後の応答が `stopReason: "error"` のときは、その `errorMessage` だけで判定します。枯渇の文言がなければ `api_error` です（Pi の標準エラーの警告などは使いません）。
- exit が 0 以外、または `stopReason: "aborted"` のときは `cli_failed` です。最後の応答があればその `errorMessage`、なければ標準エラーで枯渇を判定します。

自動停止（`circuit-<provider>.json`、状態のディレクトリ `~/.local/state/review-run`、`REVIEW_RUN_STATE_DIR` で変更可）:

- 枯渇と判定すると、その provider の自動停止を開き、`tripped_at` と `next_check_at`（開いた時刻 + 確かめ直しの間隔）を書きます。同じ実行内では次の候補へ進みます。
- `next_check_at` までは、その provider の API クレジットの枠を `skipped`・`circuit_open` にします。過ぎた後の実行はその枠をまた試し、また枯渇ならその時刻から開き直し、成功したら閉じます（ファイルを消します。消せないときは標準エラーに1行出し、レビューの結果はそのまま保存します）。枯渇でない失敗（`api_error`・`cli_failed` など）では閉じも開きもしません。月が替わったことでは閉じません。
- 間隔は `config.toml` の `[defaults].circuit_recheck_hours`（正の数。整数か小数、既定 6）で変えられます。真偽値、0 以下、数でない値は `run`・`status` とも exit 64 です。
- 0.7.0 以前が書いたファイル（`next_check_at` がないもの）は、`tripped_at` に間隔を足した時刻まで開いているとみなします。`tripped_at` が読めないもの、JSON として壊れたものは閉じているとみなします。
- 同時に動く複数の実行が、間隔が過ぎた直後にそろって API クレジットの枠を試すことがあります。各実行は自分の結果で開き直すか閉じます。状態のファイルは置き換えで書きます。
- `review-run reset-circuit [--provider <provider>]` は自動停止のファイルだけを消します。

API クレジットの枠を試すたび（飛ばしたときを除く）、provider ごとに最後の結果を `api-credit-<provider>.json` に残します。`review-run status` は provider ごとに次を出します。

- `last_api_credit`: 最後の試行の `{provider, at, outcome, reason_code, backend, model}`（なければ `null`）
- `circuit_info`: 自動停止が開いていれば `{provider, open, tripped_at, next_check_at}`（閉じていれば `null`）
- 最上位の `circuit_recheck_hours`: 確かめ直しの間隔

生の応答の文、URL、キーは状態のファイルにも `status` にも残しません。各社の側の使用上限や残高は review-run では制御しません。上限に達している間は API クレジットの枠が使われず、`api_credit_fallback` と WARNING でそれが分かります。

Pi 0.73.1 が使う OpenAI SDK 6.26.0 では、`error.code` にだけ `credit_balance_exhausted` があり本文にコードがない場合、Pi に渡るエラー文にコードが現れません。この場合は `api_error` となり、自動停止は開かず、同じ実行で公式 CLI を含む次の候補へ進みます。

## 導入

```sh
uv tool install --force git+https://github.com/chemitaro/review-run.git
review-run --help
review-run status
```

## ライセンス

MIT License（詳細は [LICENSE](LICENSE) を参照）。
