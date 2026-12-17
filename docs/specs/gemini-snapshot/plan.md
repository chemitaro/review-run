---
種別: 実装計画書
ID: gemini-snapshot
タイトル: Gemini の固定入力の導入
最終更新: 2026-12-18
依存: [requirement.md, design.md]
---

# Gemini の固定入力の導入

## 順序・依存

sdd を選ぶ。既存の preview と実契約試験から、入力を狭く保ったまま固定できる。実機で変わり得るのは読み取り可否と導入判断であり、作成時の範囲や回収規則は変わらない。Phase A では実装・実機試験を行わない。

1. review-run の1単位・1 PR で S1〜S6 を統合する。基点 5dd8d25589852f494c0517d08b75160e1f4c3335。承認と復旧が同じ台帳を使い、片側だけのリリースは成立しない。テスト可能な変更を1担当で検証できる。中間状態は配布しない。
2. gemini-web-cli は #58 の既存 Task、記録、stats を利用し変更なし。続く agents の1単位・1 PR で S7。review-execution §1 の現 HEAD 再照合、変更時の再準備・遅着、許可する Workbench 差分と回収の手順が変わる。独立した配布先なので計2 PR。別 repo への着手は統括が対応する checkout と基点を指定してから。review-run の PR は後続の完了まで運用に切り替えない。統括が双方の導入と効果判定を担当する。

## 実装step

各行で失敗する例を先に固定し、最小変更後に同じ検証を通す。-k の名前は追加する試験の識別子。0件・必要な実契約の skip は未完。自動試験は一時 clone、専用の一時ホーム、fake_gemini.py を使い、既存の送信・回収記録に触れない。

|ID|振る舞い|受け入れ条件|seam・観測|検証|完了条件|区切り|
|---|---|---|---|---|---|---|
|S1|許可済みの範囲だけを封印する|AC2,3|D1・D2 の manifest と FS|`uvx pytest -q tests -k snapshot_input`|3種の正例、旧側の危険名、リンク、binary、別 clone、収集中変更、重複、dirty の正負が一致|なし|
|S2|容量内でだけ作成を完了する|AC5|D4 の割当と計測|`uvx pytest -q tests -k snapshot_limit`|各境界の直前・一致・超過、並行競合、途中 ENOSPC で部分送信なし|なし|
|S3|固定 H のまま承認・公開する|AC1,3|D2 の実 CLI、fake、実 validator|`uvx pytest -q tests -k snapshot_pin`|下記の変更行列で正しい H だけを1回採用、すり替えの公開ゼロ|なし|
|S4|中断・遅着を元の要求で解決する|AC1,4|D3 の状態遷移と証拠|`uvx pytest -q tests -k snapshot_recover`|中断位置ごとに再送ゼロ、旧義務と正本比較を保持|なし|
|S5|不要になった写しだけを回収する|AC3,4,5|D3・D6 の list、gc、実プロセス|`uvx pytest -q tests -k snapshot_gc`|二重掃除は無害、未確定・別系列には変更なし、完了後の残件ゼロ|なし|
|S6|互換性と導入効果を判別する|AC1〜6|D5・D6、旧系列 fixture、README、help|`uvx pytest -q tests/test_google.py tests/test_review_queue.py tests/test_browser_queue.py`|旧版との相互拒否、混在ログ、3種の一連の実行、運用例を確認|なし|
|S7|呼出者が固定点と後始末を守る|AC1,4,6|agents の review-execution と参照する3 skill の指示・試験|`git diff --check` と下記の手順照合|英日両方で3種とも元 SHA の扱い、再 pin、回収、排出が一致|なし|

## モデルと推論

方針 libexec/model-effort/policy.md §2 の standard を適用する。

- 仕様化の実績は統括が起動した codex gpt-6.3-astra / high。Phase B は担当しない。
- S1〜S6 は impl（codex gpt-6.3-astra / medium）。Python と CLI の動作を自動試験で検証できる。S7 は impl-agents（claude claude-opus-5-5 / medium）。指示文書と skill の変更を担当する。各担当は別セッション。
- 仕様レビューの合否は anthropic claude-opus-5-5 / high、通常追加なし。途中のコードレビューなし。最終品質ゲートの合否は各 repo の実装と逆の会社を選び、review-run は anthropic claude-opus-5-5 / medium、agents は openai gpt-6.3-astra / medium。通常追加なし。
- 全レビュー各回の常設追加は google gemini-web neon（Gemini 4 Neon、effort 指定なし）。review-run の共有キューのみ。通常追加とは別枠で、未取得理由を記録し、取得した P0/P1 は修正または根拠付き反証。課金は config.toml に委ねる。

## 関門

- コードレビューの区切りはなし。各 repo で最終品質ゲートを行う。review-run は Phase A 基点から S6 までの全差分、agents は統括指定の着手前 SHA から S7 までの全差分。functional-correctness、requirements-closure に test-adequacy、security-baseline、reliability-recovery、compatibility-regression、integration-boundaries、performance-capacity を加える。
- review-run の test_commands は順に以下。全件成功と同一候補 SHA の検証済み合格を要する。
  1. `uvx pytest -q tests`
  2. `REVIEW_CONTRACT_DIR="$HOME/.agents/libexec/review-contracts" REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract`（追加統合例にも real_contract を付ける）
  3. `ruff check src tests`
  4. `node --test tests/pi_extensions/`
  5. `git diff --check 5dd8d25589852f494c0517d08b75160e1f4c3335 HEAD`
- record_paths は review-run の `docs/specs/gemini-snapshot/report.md` のみ。§7 に従い .workbench/review-records/gemini-snapshot/report.md に蓄積し、全検証後の記録コミットで1回だけ反映する。agents の record_paths は同 repo の `docs/specs/gemini-snapshot/report.md` のみ。両方とも second_opinion は none、merge は owner。

- agents の test_commands は `for t in libexec/review-contracts/tests/*.test.py skills/spec-review/tests/*.test.py skills/code-review/tests/*.test.py skills/final-quality-gate/tests/*.test.py; do python3 "$t" || exit 1; done` と `git diff --check <着手前SHA> HEAD`（campaign 作成時に実 SHA に置換）。review-lanes.test.py に新しい固定点と削除規則の英日両方の検査を足す。手順の正本は review-execution.md と日本語訳に保ち、各 skill には参照だけを置く。

## 検証

- S3 では3種 × 予約有無を通し、preview 後の commit・branch 切替、待機中の編集・削除・ステージ、送信中の未追跡追加、公開中断後の編集を注入する。元の識別行と hash、送信件数、0/10、結果一式を照合。元の期待が反転する test_direct_approval_joins_fifo_and_rechecks_after_wait と test_google_real_contract_reject_publishing 等は、無害な変更の成功と写し改変時の拒否・巻戻しに分け、衝突・契約・catalog の既存拒否例を保つ。明示 SHA、ticket、kind、出力、メモ、prior、契約、権限、内容、読了、義務を1つずつ違え、別の回で転用できないことを確かめる。
- S4〜S5 は2プロセス以上で同一 token と異なる系列を試す。割当・封印・reserved・起動・回答保存・各公開・latest 置換・終端保存・削除の前後で停止。gate 閉鎖、STALLED、孤児、status 不明、確認済み放棄、遅着確認の前後、リンク差替え、未知ファイル、削除失敗を含める。10 → 未取得 → 再レビューの義務と正本比較、再表示と再掃除を確認する。
- S2 で D4 の大規模合成 repo を用意し、実 Git で preview を3回計測する。各経過時間、配布バイト、割当、バッファ高水位、プロセス別 peak RSS を報告。推定との差を説明し、上限違反なら導入しない。
- S7 では3種それぞれで承認直前の HEAD 移動、正本更新、閉鎖後の回収、次回の資料固定を紙上追跡。新たな許可差分は当該 preview と所有印・索引・回収記録だけ。以前の結果や入力の任意変更を許さない。親が新 SHA へ進んだ場合は旧 SHA の結果を新しい合否に数えない。

## 移行と rollback

1. 統括が全 worktree と直接利用の新規受付を止める。各系列の ticket を queue status で照合し、未送信は cancel、実行中は終了を待つ。旧版の pending は同版・同一ホームで recover のみ。未決は移行停止。系列・campaign を旧規則で完了させ、予約、実行プロセス、回収待ちがゼロと確認する。台帳、要求、観測ログを編集・移動しない。
2. 旧版と新版の識別は配布コミットと snapshot list の有無。review-run、既存 #58 の互換確認、agents の順に揃え、新しい review-dir で開始。古い記録は保存する。逆戻りも受付停止、同じ排出、遅着確認、list と gc で配布残件ゼロを確認後、agents、review-run の逆順。異常時は再送・強制解放せず統括へ返す。
3. 実機は Phase B 以降、統括の事前許可、専用環境の経路・ログイン・接続確認、段階試験時間外でのみ行う。無害な色名1行の合成仕様を検証用 repo に commit、H の spec packet を pin。共有 queue register --kind spec、preview の全件確認後、色名を変え commit してから同じ ticket と token で1回だけ承認。gate と結果で旧色の読了証拠・H・送信1回・終了後の削除を照合する。回答に旧色の記載を求める。実機での読了は両端値と回答による確認に限る。失敗・不明なら再送せず recover、未解決は保全して統括へ。権限拡大をしない。
4. 導入前後の同じ長さの24時間を UTC で区切り、`review-run queue metrics --since <ISO> --until <ISO>` の登録数、取得数、待ち P90、stale、invalid、worktree_changed と運用担当が取得した gemini-web-cli stats の直近・前24時間の理由別件数を並べる。stats は通信側の対照で、review-run 内の失効数を直接表さない。旧版の stale は匿名イベント、回答後の理由は同一要求の state・failed-runs を重複排除して補う。欠測は不明。境界をまたぐ未完、並列設定、対象種別を併記し、作業ツリーだけが原因の失効0件を目標にする。違反は元の入力に照らして調査する。

## exit / handoff

各単位の検証結果、合格 SHA、実機の実施可否、未回収の系列と次の担当を統括へ返す。自動試験の合格と実機での確認、導入後の効果を別々に記録する。
