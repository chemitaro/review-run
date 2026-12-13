---
種別: 実装計画書
ID: gemini-web-adapter
最終更新: 2026-12-13
依存: [requirement.md, design.md]
---

# Gemini Web adapter の実装計画

## 順序・依存

phase_a_base は `3e5d69095974871e42a46b9bedab9998fbf2c30d`。仕様合格の記録後に Phase B を開始する。S1〜S9 を直列で進める。U1 正本 78b8cab に固定した fake で S8 まで進め、実際の U1 との接続は U1 の Task 継続・回収・チップの実機報告確認後。差異は統括へ戻す。S7 までは Google の本送信を CLI に開放しない。

## 実装step

S1〜S8 の変更は TDD で失敗を先に観測し、最小実装後に同じテストを通す。表の -k に一致するテストを作り、各段階で ruff と git diff --check も通す。実行結果と commit を report.md に残す。

|ID|振る舞い|受け入れ条件|seam・観測|検証|完了条件|レビューの区切り|
|---|---|---|---|---|---|---|
|S1|購読経路を明示選択する|AC1|設定読込と候補表|uvx pytest -q tests -k google_route|D1 の選択・拒否と旧経路の順序が一致|なし|
|S2|送信可能な資料を固定する|AC5、8|一時 Git と manifest|uvx pytest -q tests -k google_input|D2 の3種の対象、禁止例、digest 不明、承認後変更を識別|なし|
|S3|前回結果から義務を固定する|AC4|台帳 fixture と実 validator|uvx pytest -q tests -k google_prior|D5 の3種で初回・検証済み・未取得後・欠損が区別できる|なし|
|S4|会話と回を排他的に予約する|AC2、3|複数プロセス、実 FS、argv 記録|uvx pytest -q tests -k google_reserve|D3、D5 の先端だけが一度予約でき、古い確認で進めない|なし|
|S5|U1 の当該回答だけを識別する|AC2、3、8|fake 実行ファイルと記録領域|uvx pytest -q tests -k google_transport|D4 全行で hash、会話、送信状態、回収可否が一致|なし|
|S6|証拠と義務の処分を検査する|AC4、6|回答 fixture と validator|uvx pytest -q tests -k google_answer|D5、D6 の正負例を区別し従来 schema に通る result だけを返す|なし|
|S7|読取専用を確認して一度だけ公開する|AC3、5、7|故障注入、実ファイル比較|uvx pytest -q tests -k google_publish|D7 の中断各点から整合して復帰し、不正結果の latest 更新なし|なし|
|S8|CLI から3種の依頼と回収が完結する|AC1〜10|CLI、fake U1、実契約、README と config.example.toml、help|uvx pytest -q tests -k google_real_contract と関門全件|下表を満たし、初回・継続・回収・移行条件と制限を利用者が辿れる|なし|
|S9|本人環境での対応範囲を確定する|AC9、10|専用環境、U1 記録と meta|下記の手動確認|初回・継続・回収の裏付けがあり限界を報告。未成立は未完で統括へ|なし|

## 検証

自動テストでは実ブラウザー・外部 API を呼ばない。fake は実際の argv と prompt から独立に hash を計算し、呼出しと送信の件数を別に記録する。成功だけを返す stub で検査を代用しない。

|対象|必須ケースと判定|
|---|---|
|S1〜2|auto、個別と全体の課金の全組合せ、モデルなし、effort、無検査、別 backend。外部・親参照・symlink・秘密名への rename と削除・binary・未追跡・別 SHA・古い preview・差分とメモ改変では送信0件。|
|S3〜4|同じ承認で同時開始、未完中の別引数、予約保存前後の停止、承認の再使用。未完中に新 ID なし。明示 ID、別系列、N=1〜3と4拒否、新規への引継ぎを確認。|
|S5|U1 D-07 の0と2〜13、status 終了0で code 9/12、v1、複数行、不正型、req・turn 各欄・conv・chip・model・record・run・本文・長さ・hash 違い、dry run と replay。日本語・引用符・改行を含む固定 hash ベクトルも照合。unknown/sent と resume 失敗で追加 run なし。|
|S6|ブロック0/2/未閉鎖、別 SHA、読取エラー、前回の両端値、欠落・重複・順序違い、不正な処分・空根拠・添字違反。gate の4種、spec/code の各処分、義務0件と新規指摘。誤りは20、完全な pass/fail は0/10。|
|S7|digest 非0・空・不正 JSON・前後不一致、異常終了と同時の変更、回収時の改変、公開先衝突、回答保存・各ファイル公開・latest 置換直後の停止。復帰の再実行で送信数と確定数が増えない。回収不能時の明示終了を更新前後で中断し、未完か放棄済みの一方だけが残り、遅着・二重終了で先端が変わらない。|
|S8|全 kind で通常と --output、10 → 読取失敗20 → --resume で0、送信後中断 → status → recover → 再表示。さらに10の後の U1 8/10 で回収不能、予約直後の記録なし、終了後の not_sent 保存前中断を再現する。処理中・誤った req の放棄を拒否し、明示終了後は同一対象・メモのみ変更・旧会話で送信0件、対象変更後の新会話で10の義務を全件照合。実 validator で prior の一致と処分欠落拒否、failed-runs、最新・回数・会話番号を確認。既存 Claude/Codex/Pi の成功と fallback も回帰。|

### 実機確認（S9、反復する自動テストから除外）

本人の PC の専用 Chrome Beta だけを使う。U1 の browser status、doctor --kind task、ログイン、同じ記録ルートを確認。無害な短い架空の仕様だけを commit した検証用 repo で、目的を「青と赤の表記が一致するか確認してください」とした packet v2 を作る。D1 の preview で送信内容を全件確認し初回を1回、表記を変えて commit・再 pin 後に --resume で1回。2問目の sent 後に U2 を中断し、U1 処理の終了を待って D4 の recover を行う。会話・位置・回答・chip・今回の SHA・latest・送信数を照合する。中断が間に合わなければ同じ依頼を送り直さず、確定済みの再表示と U1 実機回収の証拠を区別し、未確認事項を統括に返す。旧入口との二重送信禁止。承認・認証・曖昧さで停止。内容・会話 ID は報告に転載しない。

## 関門

- 保証レベルは standard。区切りはなし。最終品質ゲートは phase_a_base から S9 完了までの全差分。
- functional-correctness、requirements-closure に test-adequacy、reliability-recovery、security-baseline、compatibility-regression、integration-boundaries を加える。
- test_commands は順に以下の全件。
  1. `uvx pytest -q tests`
  2. `REVIEW_CONTRACT_DIR="$HOME/.agents/libexec/review-contracts" REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract`（新旧とも skip なし）
  3. `ruff check src tests`
  4. `node --test tests/pi_extensions/`
  5. `uv build --wheel --out-dir .workbench/build`（zipfile で adapter と prompts の同梱確認）
  6. `git diff --check`
- record_paths は `docs/specs/gemini-web-adapter/report.md` のみ。
- second_opinion: none
- merge: owner

## モデルと推論

2026-12-13 の ~/.agents/libexec/model-effort/policy.md §2、§3 と統括の依頼書に従う。

- 仕様化は統括が起動した codex gpt-6.3-astra / high（Orca の launch.effective で確認）。実装は担当しない。
- Phase B の impl は codex gpt-6.3-astra / medium。S1〜S9 を全て担当する。CLI の状態遷移をテストで確認でき、利用説明も同じ契約の一部であるため。
- spec-reviewer は anthropic claude-opus-5-5 / high。code-reviewer は区切りなし。quality-gate-reviewer は openai gpt-6.3-astra / medium。追加の第二レビュアーなし。Gemini によるレビューは google neon（Task に effort なし）、取得できなければ理由を記録する。

## rollback と引継ぎ

不具合時は新規 Google 依頼を止め、系列と U1 記録を保存して未完分は同一版で照会・回収する。旧入口で同じ依頼を再送しない。他 provider は別の review-dir で運用できる。

U2 完了時は明示した CLI から3種を使える。U3 は U1 と U2 の対応版配備、実機確認、旧安全策の移植と全関門を確認後、毎回の送信確認、系列ごとに固定した review-dir、回収、最後の検証済み義務の継承、20 の理由別対応と通常2回・回復判断をスキルと方針に反映する。外部 authority 等を渡せない回は未取得として別の review-dir で他の provider に委ねる。旧形式の未回収依頼は旧手順で整理し、旧スキル廃止は切替後に行う。
