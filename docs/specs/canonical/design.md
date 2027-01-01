# 設計
spec-dock canonical status --help と読取専用 status で catalog.path、registered_path、branch、head を確認した。Git worktree list --porcelain も同じ版を返す。実行時は Git の登録を直接使い、プロジェクトのスクリプトを起動しない。

|要件|実装と検証|
|---|---|
|R1|gemini_web.collect で main checkout 直下 spec-dock/.canonical の登録、refs/heads/spec-dock/canonical、実際の worktree root・共通 Git dir・HEAD と追跡済み format 1 の .spec-dock-canonical.json を照合。通常の開発用 linked worktree からも使える。spec_loader.bind_documents で Anthropic/OpenAI と同じ実体と SHA-256 を照合し、正本の固定 commit の通常 blob とバイト一致を要求。manifest の bindings と結果 meta に正本 commit と blob を残す。|
|R2|正本の直下から各成分に既存の秘密名・リンク検査を適用し、親参照や隠し領域を拒否。requirement、design、plan、spec の .md と .cue のみ。pin が initiatives リンクを解決した後の実体を使う。相対名への偽装や suffix 一致だけの許可はしない。外部パスは照合前に排除し通常入力と差分の規則は維持する。|
|R3|正本の source は絶対パスで repo 相対名と分離。既存の承認時再収集と google.guard で登録、版と原本を再検査。通常のファイルやメモに例外を広げない。旧 manifest も扱う。再審査も全写しを提示。spec と code は再 pin 可能、gate は campaign 固定のため authority 変更時は別 campaign が必要。別文書だけの正本 HEAD 更新は、入力文書の現在の blob と作業ファイルが一致すれば続行する（PR #31 で変更）。検査間に戻った変更は検出できない。|
|R4|実契約と fake CLI の結果・再開・拒否と版表示で観測。実機は専用ブラウザを予約し診断と全写し確認後のみ送る。|

## R3 正本の比較
対象 repo の差分だけでは正本だけの更新を表せない。spec と code の同じ系列では継続・新規会話とも、直近の検証済み回と直近の回答済み回（同じ回は一度）それぞれの承認済み正本文書と今回の正本文書を実体パスで比較する。過去の manifest と当時の写しを承認 SHA、写し SHA と原文 SHA で検証し、今回も許す登録先・文書名のものだけを使う。不明なら送らない。変更・追加・除外を示す比較資料に該当する旧本文と新本文を明示する。正本全体の Git 差分や他の資料は含めない。比較資料も通常の写し同様に全文確認・承認・読取証拠・改変検査の対象とし、原本として再読しない。正本だけ変更し repo HEAD が同じ場合、削除、過去の写しの改変を S1 のテストに含める。gate は同じ campaign のため正本の内容が変われば既存の固定条件で停止する。
