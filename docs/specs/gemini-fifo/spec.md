# Gemini レビューの共有予約（item 98）

## 要件

- AC1　同じ専用ブラウザを使う全 worktree と直接の Google 承認を登録順に1件ずつ実行する。先頭の取消・プロセス離脱で次に譲る。CLI 起動後は死亡や経過時間で解放しない。元の系列を照合した後任だけが回収する。
- AC2　通常担当の起動と同時に予約できる。300秒で混雑を標準エラーと匿名ログに1回ずつ通知。登録から既定1,800秒の待ち予算は設定可能。取得後に対象、HEAD、差分、承認した資料を再照合し、不一致は stale で未送信。
- AC3　通常担当は待たず進む。追加の担当は通常担当がそろってから残り予算だけ待つ。未着なら gemini: queue_timeout で判定し未起動分を取り消す。CLI起動後はゲートが閉じても、対象が変わっても送信不明として再送せず回収する。遅着したP0/P1は呼出元の追跡候補に残し、判定はやり直さない。
- AC4　取得率、取得待ちP90、追い越し、未送信、回答後無効を匿名集計する。12月16日の基準55件中42件取得と比較できる。
- AC5　gemini-web-cli と通常レーンは変更対象外。新しい review-run を先に導入し、agents の3スキルは別PRで移行する。

## 設計

専用の GEMINI_WEB_CLI_HOME に登録順、系列、所有者と状態を保存し、短い更新を flock と原子的な置換で直列化する。匿名イベントとは別の ticket を用いる。登録のみの時間も期限に含め、承認プロセスが現れるまで取消または期限で離脱する。承認待ち・取得中の終了は PID 消失で検出する。起動前に系列台帳と予約を結合し、起動と取消、結果公開と締切を排他する。起動の有無が不確実なら保守的に回収に回す。元の系列の排他と request ID により回収者を制限する。遅着は検証済み結果を更新せず、元の回答と候補の位置を系列に保存する。合否担当の欠落は従来どおり合格不可。

## 計画

### 実装step
1. FIFO、所有者交代、期限、匿名集計を pytest の実プロセスと固定時計で検証（AC1、2、4）。
2. 直接の承認、スキル用の予約とゲート、送信前後の変更・中断を既存の偽CLIと実Gitで検証（AC1〜3）。
3. 版と運用手順の整合を確認（AC5）。

### モデルと推論
統括の単独作業指定により全工程は codex gpt-6.3-astra high。standard の最終審査は anthropic claude-opus-5-5 medium、並行追加は google gemini-web neon（effort 指定なし）。

### 関門
開始 3fad704d7ce95a2811658ad1c3f014d5b7ac96ba から全差分。途中区切りなし。機能・要件・テストを検証。second_opinion は none、merge は owner、record_paths は docs/specs/gemini-fifo/report.md。
test_commands
- `uvx pytest -q tests`
- `REVIEW_CONTRACT_DIR="$HOME/.agents/libexec/review-contracts" REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract`
- `ruff check src tests`
- `node --test tests/pi_extensions/`
- `git diff --check 3fad704d7ce95a2811658ad1c3f014d5b7ac96ba HEAD`
