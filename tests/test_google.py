import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from review_run.config import BILLING_CHOICES, load_user_config  # noqa: E402
from review_run.runner import RunConfig, Candidate, plan_attempts  # noqa: E402


def config(root, **kwargs):
    defaults = dict(kind="spec", repo_root=root, review_dir=root / ".workbench/gemini",
                    contract_dir=Path.home() / ".agents/libexec/review-contracts",
                    packet_path=root / ".workbench/packet.json", campaign_path=None,
                    output_path=None, provider="google", billing="auto", model="neon",
                    effort=None, default_effort="medium", provider_models={}, provider_efforts={},
                    fresh=True, resume_target=None, with_prior=False, response_note=None,
                    expected_sha=None, validate=True, claude_cmd="", codex_cmd="",
                    anthropic_key_env="", openai_key_env="")
    return RunConfig(**(defaults | kwargs))


@pytest.mark.parametrize("global_policy", BILLING_CHOICES)
@pytest.mark.parametrize("policy", BILLING_CHOICES)
def test_google_route(tmp_path, global_policy, policy):
    path = tmp_path / "config.toml"
    path.write_text(f'[providers.google]\nmodel="neon"\nbilling="{policy}"')
    user = load_user_config(path)
    cfg = config(tmp_path, billing=global_policy, model=None, provider_models=user.provider_models,
                 provider_billing=user.provider_billing)
    expected = [] if "api-only" in (global_policy, policy) else [
        Candidate("google", "subscription", "neon", None, "gemini-web")]
    assert plan_attempts(cfg, {}, {}) == expected
    cfg.provider = "auto"
    assert [c.provider for c in plan_attempts(cfg, {}, {})] == [
        "anthropic", "openai"] * (2 if global_policy == "auto" else 1)


@pytest.mark.parametrize("options", [dict(model=None), dict(model="other"), dict(effort="low"),
                                     dict(validate=False), dict(backend="pi")])
def test_google_route_reject(tmp_path, options):
    with pytest.raises(ValueError):
        plan_attempts(config(tmp_path, **options), {}, {})


@pytest.mark.parametrize("text", ['[defaults]\nprovider="google"', *[
    f'[providers.google]\n{key}="other"' for key in ("backend", "model", "effort", "api_backend")]])
def test_google_route_bad_config(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text)
    with pytest.raises(RuntimeError):
        load_user_config(path)
