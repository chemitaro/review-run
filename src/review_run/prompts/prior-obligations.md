## 前回の義務（prior_obligations）

下の JSON の配列は、今回の検査（`validate-review.py --kind quality-gate --prior`）が数える前回の義務の正本です。セッションの履歴や著者回答ではなく、この一覧で義務を識別してください。

- `prior_obligation_dispositions` に、一覧と同じ順序で1件ずつ、`obligation_id` と `kind` を変えずに書く。件数は一覧と同じにする。
- `status` は `still_open`・`closed`・`disproved`・`superseded` のどれか。`still_open` なら、その項目（同じ ID の指摘、`incomplete` の観点、同じ文字列の `unreviewed_areas`・`unresolved_items`）を今回の結果にも残す。`closed`・`disproved`・`superseded` なら今回の結果に残さない。
- `evidence` には今回の SHA での具体的な根拠を書く。著者の「直した」という主張だけで `closed` にしない。
- 一覧が空（`[]`）なら `prior_obligation_dispositions: []` を返す。
- 一覧の後の「前回の結果の該当項目（参照）」は、指摘と `incomplete` の観点の義務の ID が指す前回の項目の中身です。処置の対象と順序は一覧だけで決める。
