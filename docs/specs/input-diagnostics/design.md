# 入力診断の設計

## R1・R2 → D1　検出と出力
backends/gemini_web.py で最初の拒否を Stop の任意の構造化情報にする。例外文字列は従来の理由だけ。google.py の error_result で対象の失敗だけに diagnostic オブジェクトを追加する。キーは check、path、source に限定する。同じ情報を標準エラーに単一行 JSON として記録し、既存の stale 失敗記録を作る場合にも同じ diagnostic を追加する。標準エラーの書込失敗で判定を変えない。共有台帳にパスを載せず、永続化には呼出元の stdout または stderr ログを使う。

- check は utf8、env_assignment、private_key、known_token、secret_assignment、nul、unsafe_path、untracked_input。従来の順序・コードを保ち、型付き代入も secret_assignment、JSON 復号後の環境変数も env_assignment とする。機密判定の真偽を使う既存箇所を維持する。
- source は packet、campaign、document（authority 含む）、before、after、patch、note、copy、prompt、その他の path。base と previous からの各比較で旧 blob が before、新 blob が after。削除は旧のみ。読み出し前の名前の拒否は path。生成物は diff.patch 等の既存名と prompt.md。seal の再検査も対象。
- path はリポジトリ相対、正規の canonical 文書は登録済みカタログ相対。未検証の絶対名は出さない。診断用に分解した各要素が英数字・ピリオド・下線・ハイフンのみで、空、ドット単体、親参照、SECRET パターン、既知トークン、連続32文字以上の英数字を含まない場合だけ出す。全体256文字以内。条件外・所在不明・unsafe_path は固定の [redacted]。入力値や一致文字列をパスに使わない。一般のファイル名から任意の秘密を推測できないため、通常名も非公開ログとして扱う。

## R3 → D2　固定例
_quoted_value が終端を確定した時点で、二重引用符1個ずつに囲まれた内容が UTF-8 の固定文字列 `file:〈専用ディレクトリ〉/client-key` とバイト単位で一致した場合に限り既存のプレースホルダーと同様に扱う。可変部分、正規化、エスケープの展開は設けない。ほかの代入と全検査を続ける。環境変数の検査は優先し、許可を広げない。任意の file: は値を隠せるため採用しない。追加走査は定数長比較に限る。

## R4 → D3　互換性
README.md に出力先、項目、伏字、対象外、例外の説明を加え、パッケージと CLI の版を 0.8.2 に揃える。観測点は AC1・2 が CLI の両ストリームと失敗記録・fake 呼出履歴、AC3 が単体と preview、AC4 が版テストと文書差分。問題時は送信を停止し本変更を revert する。既に外部へ送った内容は戻せない。
