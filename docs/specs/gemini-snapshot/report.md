## レビュー記録

2026-12-18　Phase A、standard、sdd、gemini-snapshot。合格コミット 907482fa67375bf5601db11b2ce17d5ac753dbee。

文書の SHA-256
~~~
372484cf099103f8062c1f2abb5b32d74f06049be137af70b5ccc255b0893744  docs/specs/gemini-snapshot/design.md
432e62f039404e2fc2dd1229901417fefacfb910f10644c3800e414fae321ad7  docs/specs/gemini-snapshot/plan.md
4a7a2d91fbcb5cfa5cc873b8017c03ed3f30843b87c9b7d72d7e4b0c1e5fcf94  docs/specs/gemini-snapshot/requirement.md
~~~

spec-review 第1回は exit 0、実 validator で valid / pass。provider anthropic、billing_tier subscription（circuit_open による自動切替）、claude-opus-5-5 / high。git diff --check 成功、前後の clean と digest 一致。

- /Volumes/990p2t/workspace/worktrees/orca/review-run/gemini-snapshot/.workbench/spec-review/gemini-snapshot/round-1.json
- /Volumes/990p2t/workspace/worktrees/orca/review-run/gemini-snapshot/.workbench/spec-review/gemini-snapshot/round-1.meta.json
- /Volumes/990p2t/workspace/worktrees/orca/review-run/gemini-snapshot/.workbench/spec-review/gemini-snapshot/round-1.check.json
- /Volumes/990p2t/workspace/worktrees/orca/review-run/gemini-snapshot/.workbench/spec-review/gemini-snapshot/review-response.md

合否担当の P0/P1 は0件。P2 2件と P3 1件は記録のみ。決定原文と調査ログは別 worktree にあり、要件に決定事項を収録して原本は渡していない。
Gemini は未取得・未登録・未送信。依頼書で共有ホームへの書込みと gemini-web-cli 直呼びが禁止され、queue register の台帳更新と review-execution §1 の browser status、doctor による事前確認を行えないため。時間帯による失効ではない。

- P2　取得前 stale の詳細理由を保存する手段と原因別集計の根拠が不足。
- P2　秘密値の検出基準と対応する試験が未具体化。
- P3　同時作成4件の適用範囲が不明確。

未解決の判断事項なし。実装、実機、導入は未実施。review-run → agents の2 PR、gemini-web-cli は変更なし。
## モデルと推論

方針 libexec/model-effort/policy.md §2 の standard を適用する。

- 仕様化の実績は統括が起動した codex gpt-6.3-astra / high。Phase B は担当しない。
- S1〜S6 は impl（codex gpt-6.3-astra / medium）。Python と CLI の動作を自動試験で検証できる。S7 は impl-agents（claude claude-opus-5-5 / medium）。指示文書と skill の変更を担当する。各担当は別セッション。
- 仕様レビューの合否は anthropic claude-opus-5-5 / high、通常追加なし。途中のコードレビューなし。最終品質ゲートの合否は各 repo の実装と逆の会社を選び、review-run は anthropic claude-opus-5-5 / medium、agents は openai gpt-6.3-astra / medium。通常追加なし。
- 全レビュー各回の常設追加は google gemini-web neon（Gemini 4 Neon、effort 指定なし）。review-run の共有キューのみ。通常追加とは別枠で、未取得理由を記録し、取得した P0/P1 は修正または根拠付き反証。課金は config.toml に委ねる。

### S1 1304f0585834de37a2aec8f5d21c109ddf251120
S1 基点の全503件、実契約78件、Node 9件、ruff、diff 成功。秘密3件・範囲5件・封印3件の誤受理を確認後、uvx pytest -q tests -k 'snapshot_input or google_input' 47件、ruff check src tests、git diff --check 成功。
### S2 ceb0efb40b02525a8e8afc3704cb2f060246b802
S2 4MiB超過と5組目が成功したRedから uvx pytest -q tests -k snapshot_limit 12件、ruff check src tests、git diff --check 成功。同時作成4件は共有ホーム全体。10万追跡・100変更の一時Gitでcode preview 3回、5.795/6.953/6.202秒、各10536300 B・割当20MiB。tracemalloc高水位11421651/11258779/11360643 B、Darwin getrusage peak RSS親47218688 B、子最大28164096/28229632/28508160 B（累積、Gitとdigestの個別内訳なし）。各変更は冒頭1行でpatchが小さく、設計概算7.5秒を下回った。
### S3 ecdeaaa6f5a30c8828fd35144425f979191b967f
S3 3種×予約有無の6例がworktree_changedから元SHAの0/10へ。uvx pytest -q tests/test_google.py は223成功・比較元改変2失敗、照合追加後 uvx pytest -q tests -k 'snapshot_pin or canonical_compare or reject_publishing or publish_guard or ticket_kind or queue_ticket' 27成功。ruff check src tests、git diff --check 成功。取得前staleはfailed-runsに理由を保存。
### S4 8898a95a542c4ba72aa9d7b2a68cc3acb4707ddf
S4 写し破損でreservedが残る例と正本証拠欠落2例を再現。uvx pytest -q tests -k 'snapshot_recover or canonical_changed or real_contract_dependency' 18成功、正本保存後 -k 'snapshot_recover or real_contract_prior or interrupt_then or stalled_yields or orphan_recovery or publish_abandon or owner_lost' 17成功。ruff check src tests、git diff --check 成功。
### S5 1a680565cb815a5baae2ffbd54ce157682ccf68e
S5 確定後にinputが残るRedから uvx pytest -q tests -k snapshot_gc 9成功、tests/test_google.py tests/test_review_queue.py tests/test_browser_queue.py 262成功、追加修正後 -k 'snapshot_gc or canonical_compare or owner_lost' 12成功。ruff check src tests、git diff --check 成功。
### S6 63de1378618df78a9da3c922158809a8795c8988
S6 旧系列・混在ログの欠落をRedで確認。0.6.0へ更新。旧Seriesを907482fから読み、双方向で20を実測。uvx pytest -q tests/test_google.py tests/test_review_queue.py tests/test_browser_queue.py 279成功、ruff check src tests、git diff --check、snapshot --help、--version 成功。追加で待機中discard、stale内訳、登録時branch、変更511/512/513件、5過程の作成競合、所有印、制御資料の途中変更、indexのみdirty、JSON展開を検査。
### S6追補 d1e5ce3e4a154eacaa7c952fff5fa779d60b4901
S6追補 63de137でuvx pytest -q testsは564成功・5プロセス競合1失敗。同SHAで当該試験だけ1回再実行してsnapshot.lockの初回作成時ENOENTを再現。排他作成と既存ロック取得を分離し、uvx pytest -q tests -k 'snapshot_limit_concurrent_processes or snapshot_limit_parallel or snapshot_gc' 12成功、ruff check src testsとgit diff --check成功。

## Phase B 最終検証

branch gemini-snapshot、HEAD d1e5ce3e4a154eacaa7c952fff5fa779d60b4901。検証前後の SHA 一致、clean。仕様3ファイルの変更なし。新規系列の形式と CLI が変わるので 0.6.0。登録時 fingerprint は非公開 ticket と HMAC により既存の匿名 UUID に結び付け、キューの項目形式を保持。仕様の変更なし。

- uvx pytest -q tests は565件成功（233.07秒）。
- REVIEW_CONTRACT_DIR="$HOME/.agents/libexec/review-contracts" REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract は88件成功（87.01秒）、skip なし。
- ruff check src tests、node --test tests/pi_extensions/（9件）、git diff --check 5dd8d25589852f494c0517d08b75160e1f4c3335 HEAD、git diff --check はすべて終了0。
- S6途中、所有印を固定した版での計測。10万追跡の一時Gitで100件の冒頭1行を変更。実Gitで code preview のみ。各割当20971520 B、配布10536464 B。Darwin の親 getrusage と各子 wait4 による最大RSS、tracemalloc の作成中高水位はすべて B。後続の index 検査・JSON展開制限・ロック修正前の測定であり最終SHAの性能保証には使わない。

|回|秒|作成中高水位|親RSS|Git最大RSS（618子）|digest最大RSS（2子）|
|---|---:|---:|---:|---:|---:|
|1|6.233|11486519|49496064|27213824|28033024|
|2|7.129|11306026|49496064|27213824|30392320|
|3|6.952|11449992|49496064|27197440|28082176|

実機送信、共有実データの調査、導入、効果判定、PRは未実施。試験は一時環境のみ。実運用上の残件数は未確認。S7 は agents の別担当。統括が最終品質ゲート、導入前の排出と実機許可を担当。

## Phase C 最終品質ゲート

2026-12-18、standard、S1〜S6。基点 5dd8d25589852f494c0517d08b75160e1f4c3335、合格コミット d1e5ce3e4a154eacaa7c952fff5fa779d60b4901。第1回で審査・テストともに exit 0、実 validator で pass。前後の HEAD、clean、digest、キャンペーン外の Workbench 一覧は一致した。

- anthropic / claude-opus-5-5 / medium / subscription。3観点の確認完了。P0・P1・P3 は各0件。修正・再審査なし。
- P2 1件（FQG-metrics-conflation）。起動後の拒否は写しや制御資料の改変も worktree_changed に含む。効果判定では系列の state の rejection_detail と failed-runs を要求ごとに照合する。
- Gemini 4 Neon 未取得・未登録・未送信。共有ホームの実データ書き込み禁止により FIFO 登録不可。直接呼び出し禁止で review-execution §1 の browser status と doctor も実施不可。時間帯の制限によるものではない。
- 証跡は `.workbench/final-quality-gate/gemini-snapshot/` の closure.md、attempts/01/ の review.json、review.meta.json、review.check.json、review.validation.json、tests/manifest.json、tests/manifest.validation.json に保存。

- exit 0　`uvx pytest -q tests`
- exit 0　`REVIEW_CONTRACT_DIR="$HOME/.agents/libexec/review-contracts" REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 uvx pytest -q tests -k real_contract`
- exit 0　`ruff check src tests`
- exit 0　`node --test tests/pi_extensions/`
- exit 0　`git diff --check 5dd8d25589852f494c0517d08b75160e1f4c3335 HEAD`

agents の S7 と組で review-run を先にマージする。導入前に受付を止め、共有キューの予約・実行・未確定分を旧版で排出する。実機試験・導入・効果判定は未実施。
