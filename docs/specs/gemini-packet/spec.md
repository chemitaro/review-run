# Gemini のレビュー入力と作業ツリーの照合

## 要件

- spec-review と code-review の Gemini 用 packet v2 は、repository に作業ツリーのルートの絶対パス、worktree に状態 clean を指定する。追跡済み文書の相対パスを保ち、code は axis が both で祖先から HEAD までの range を持つ。これらをそのまま preview、承認、検証できること。
- worktree の従来の省略と正しいルートの絶対パスに対応する。実際の未コミット変更、dirty、任意の相対パス、異なるルート、repository・branch・expected_sha・明示した output_path の不一致では送信しない。
- final-quality-gate の Gemini 追加担当は従来どおり campaign v3 のみで動く。通常担当の packet は渡さない。FIFO、送信前の再照合、再送禁止、ほかの担当の契約は変更しない。

## 設計と検証

実際の状態は既存の fingerprint で確認し、清浄な場合に限り packet の状態表現も受理する。CLI から一時 Git、実際の検証契約、模擬 Gemini を使って3スキルの入力と不一致時の未送信を検証する。パッチ版は 0.4.1 とする。

standard の最終品質ゲートは afe9b121edb6de79cd41239a7df8519404363a9f 以降の全差分を対象とする。合否担当は anthropic claude-opus-5-5 medium、追加担当は google gemini-web neon。導入とマージは CTO が行う。
