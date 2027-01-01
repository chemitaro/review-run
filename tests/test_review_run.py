"""Unit tests for review-run (isolation, fallback, circuit breaker, auto-resume, --fresh, workbench)."""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import stat
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC_DIR))

from review_run.cli import main  # noqa: E402


def assert_claude_limits(call):
    args = call["args"]
    assert "--restricted" in args and "--strict-mcp-config" in args
    assert "--mcp-config" not in args and "--bare" not in args
    assert args[args.index("--tools") + 1] == "Read,Grep,Glob,Bash"
    assert args[args.index("--allowedTools") + 1] == "Read,Grep,Glob"
    assert args[args.index("--permission-mode") + 1] == "dontAsk"
    settings = json.loads(args[args.index("--settings") + 1])
    hook, = settings["hooks"]["PreToolUse"]
    assert hook["matcher"] == "Bash"
    assert "試験や計算を動かさない" in call["prompt_full"]


def make_mock_claude(tmp: Path, mode_file: Path, log_file: Path) -> Path:
    script = tmp / "mock-claude"
    script.write_text(
        f"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
prompt_in = sys.stdin.buffer.read().decode("utf-8")
mode = Path({str(mode_file)!r}).read_text(encoding="utf-8").strip()
rec = {{
    "args": args,
    "prompt_head": prompt_in[:120],
    "prompt_full": prompt_in,
    "has_api_key": bool(os.environ.get("ANTHROPIC_API_KEY")),
    "config_dir": os.environ.get("CLAUDE_CONFIG_DIR"),
    "disable_memory": os.environ.get("CLAUDE_CODE_DISABLE_AUTO_MEMORY"),
    "bare": "--bare" in args,
    "resume": args[args.index("--resume") + 1] if "--resume" in args else None,
}}
with open({str(log_file)!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps(rec) + "\\n")

if "$schema" in json.loads(args[args.index("--json-schema") + 1]):
    sys.stderr.write("Error: json-schema contains $schema\\n")
    sys.exit(1)

if mode == "quota_fail_api" and rec["has_api_key"]:
    sys.stderr.write("Error: credit balance is too low (insufficient_quota)\\n")
    sys.exit(1)

if mode == "generic_quota":
    sys.stderr.write("Error: quota exceeded\\n")
    sys.exit(1)

if mode.lower() == "credit_balance_exhausted" and rec["has_api_key"]:
    sys.stderr.write("Error: 429 " + json.dumps({{"code": mode}}) + "\\n")
    sys.exit(1)

if mode == "mutate-before-fallback":
    changes = Path({str(mode_file.with_name('mutations.json'))!r})
    for path, new_contents in json.loads(changes.read_text(encoding="utf-8")).items():
        Path(path).write_text(new_contents, encoding="utf-8")
    sys.exit(1)

if mode in ("mutate", "mutate-resume-stale"):
    changes = Path({str(mode_file.with_name('mutations.json'))!r})
    for path, new_contents in json.loads(changes.read_text(encoding="utf-8")).items():
        Path(path).write_text(new_contents, encoding="utf-8")

if mode in ("resume-stale", "mutate-resume-stale") and rec["resume"]:
    sys.exit(1)

if mode == "secret-failure":
    reason = "insufficient_quota" if rec["has_api_key"] else "authentication rejected"
    sys.stderr.write(f"\\x1b[31m{{reason}} sample-claude-key sample-codex-key\\x1b[0m " + "x" * 500 + "\\nsecond raw line\\n")
    print("raw stdout evidence")
    sys.exit(1)

out = {{
    "session_id": rec["resume"] or "sess-anthropic-001",
    "usage": {{"input_tokens": 100, "output_tokens": 50}},
    "structured_output": {{
        "verdict": "pass",
        "reviewed_sha": "deadbeef",
        "findings": [],
    }},
}}
if mode == "unstructured":
    out["result"] = json.dumps(out.pop("structured_output"))
if mode == "rotate-session":
    out["session_id"] = "rotated-session"
print(json.dumps(out))
""",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


# Fake contract. --kind prior-obligations and --kind quality-gate append their arguments, the SHA-256 of the
# --campaign and --prior files, and how many reviewer calls were logged before them to validate-calls.jsonl.
# prior-obligations returns prior-obligations.json (default []) in the contract's shape, unless
# prior-obligations-mode.json gives {"exit": <code>, "stdout_b64": <raw bytes>}.
FAKE_VALIDATE_REVIEW = """#!/usr/bin/env python3
import base64, hashlib, json, sys
from pathlib import Path

root = Path(__file__).parent
args = sys.argv[1:]

def option(name):
    return args[args.index(name) + 1] if name in args else None

def digest(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except (OSError, TypeError):
        return None

kind = option("--kind")
if kind in ("prior-obligations", "quality-gate"):
    logs = [root.parent / name for name in ("calls.jsonl", "codex.jsonl", "pi-calls.jsonl")]
    record = {
        "kind": kind, "args": args, "campaign": option("--campaign"), "prior": option("--prior"),
        "expected_sha": option("--expected-sha"),
        "campaign_sha256": digest(option("--campaign")), "prior_sha256": digest(option("--prior")),
        "reviewer_calls_before": sum(len(log.read_text().splitlines()) for log in logs if log.exists()),
    }
    with (root / "validate-calls.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record) + "\\n")
if kind == "prior-obligations":
    mode = root / "prior-obligations-mode.json"
    if mode.exists():
        behavior = json.loads(mode.read_text(encoding="utf-8"))
        sys.stdout.buffer.write(base64.b64decode(behavior["stdout_b64"]))
        sys.exit(behavior["exit"])
    listed = root / "prior-obligations.json"
    obligations = json.loads(listed.read_text(encoding="utf-8")) if listed.exists() else []
    summary = {"kind": "prior-obligations", "valid": True, "status": None, "errors": [],
               "prior_obligations": obligations}
    sys.stdout.buffer.write((json.dumps(summary, ensure_ascii=False) + "\\n").encode("utf-8"))
    sys.exit(0)
print(json.dumps({"ok": True, "exit_code": 0}))
sys.exit(0)
"""


def validate_calls(contract_dir: Path, kind: str | None = None) -> list[dict]:
    log = contract_dir / "validate-calls.jsonl"
    if not log.exists():
        return []
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    return [call for call in calls if kind is None or call["kind"] == kind]


def make_fake_contracts(tmp: Path) -> Path:
    cdir = tmp / "contracts"
    (cdir / "schemas").mkdir(parents=True)
    for name in ("spec-review.schema.json", "code-review.schema.json", "quality-gate.schema.json"):
        (cdir / "schemas" / name).write_text('{"type": "object"}\n', encoding="utf-8")
    for name in ("spec-review-method.md", "code-review-method.md", "quality-gate-method.md"):
        (cdir / name).write_text("# method\n", encoding="utf-8")
    (cdir / "validate-review.py").write_text(FAKE_VALIDATE_REVIEW, encoding="utf-8")
    (cdir / "worktree-digest.py").write_text(
        """#!/usr/bin/env python3
print("digest-clean-123")
""",
        encoding="utf-8",
    )
    return cdir


def write_packet(path: Path, *documents: dict) -> Path:
    path.write_text(json.dumps({"packet_version": 2, "documents": documents}), encoding="utf-8")
    return path


def content_ref(path: Path, role: str = "spec") -> dict:
    return {"path": str(path), "role": role, "sha256": sha256(path.read_bytes()).hexdigest()}


def run_mock_review(tmp, *args, with_spec=True):
    if not (tmp / ".git").exists():
        commit_fixture(tmp)
    mode = tmp / "mode.txt"
    if not mode.exists():
        mode.write_text("ok", encoding="utf-8")
    claude = make_mock_claude(tmp, mode, tmp / "calls.jsonl")
    spec_args = []
    kind = args[args.index("--kind") + 1] if "--kind" in args else "spec"
    option = "--campaign" if kind == "quality-gate" else "--packet"
    if with_spec and option not in args:
        document = tmp / "test-requirement.md"
        document.write_text("# Test requirements\n", encoding="utf-8")
        ref = content_ref(document, "requirement")
        if kind == "quality-gate":
            source = tmp / "auto-campaign.json"
            authority = {key: ref[key] for key in ("path", "sha256")}
            source.write_text(json.dumps({"repository": str(tmp), "authority_paths": [authority]}), encoding="utf-8")
        else:
            source = write_packet(tmp / "auto-packet.json", ref)
        spec_args = [option, str(source)]
    return main([
        "run", "--kind", "spec", "--repo", str(tmp), "--review-dir", str(tmp.parent / (tmp.name + "-review")),
        "--contract-dir", str(tmp / "contracts"),
        "--config", str(tmp / "config.toml"), "--env-file", str(tmp / ".env"),
        "--claude-cmd", str(claude), "--codex-cmd", str(tmp / "mock-codex"),
        *spec_args, *args,
    ])


def make_mock_codex(tmp: Path) -> Path:
    script = tmp / "mock-codex"
    script.write_text(
        """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
prompt = sys.stdin.buffer.read().decode("utf-8")
root = Path(__file__).parent
with (root / "codex.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps({"args": args, "prompt_full": prompt,
                          "has_api_key": bool(os.environ.get("OPENAI_API_KEY")),
                          "codex_api_key": os.environ.get("CODEX_API_KEY"),
                          "openai_api_key": os.environ.get("OPENAI_API_KEY")}) + "\\n")
mode_file = root / "codex-mode.txt"
mode = mode_file.read_text(encoding="utf-8") if mode_file.exists() else "ok"
if mode.lower() == "credit_balance_exhausted" and os.environ.get("OPENAI_API_KEY"):
    sys.stderr.write("Error: 429 " + json.dumps({"code": mode}) + "\\n")
    sys.exit(1)
if mode != "resume-stale" or "resume" in args:
    Path(args[args.index("-o") + 1]).write_text('{"verdict":"pass","findings":[]}', encoding="utf-8")
if mode == "resume-stale" and "resume" in args:
    sys.stderr.write("resume rejected\\n")
    sys.exit(1)
""",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


def test_provider_model_and_effort_resolution(tmp_path, capsys):
    make_fake_contracts(tmp_path)
    make_mock_codex(tmp_path)
    (tmp_path / "config.toml").write_text(
        '[defaults]\neffort = "default-effort"\n'
        '[providers.anthropic]\nmodel = "anthropic-configured"\neffort = "provider-effort"\n'
        '[providers.openai]\nmodel = "openai-configured"\n',
        encoding="utf-8",
    )
    for override in ([], ["--model", "X", "--effort", "Y"]):
        for provider in ("anthropic", "openai"):
            assert run_mock_review(tmp_path, "--provider", provider, "--billing", "sub-only", *override) == 0
            capsys.readouterr()
    for provider, filename, model_flag in (
        ("anthropic", "calls.jsonl", "--model"),
        ("openai", "codex.jsonl", "-m"),
    ):
        configured, overridden = [
            json.loads(line)["args"]
            for line in (tmp_path / filename).read_text(encoding="utf-8").splitlines()
        ]
        assert configured[configured.index(model_flag) + 1] == f"{provider}-configured"
        assert overridden[overridden.index(model_flag) + 1] == "X"
        if provider == "anthropic":
            assert configured[configured.index("--effort") + 1] == "provider-effort"
            assert overridden[overridden.index("--effort") + 1] == "Y"
        else:
            assert configured[configured.index("-c") + 1] == "model_reasoning_effort=default-effort"
            assert overridden[overridden.index("-c") + 1] == "model_reasoning_effort=Y"


def codex_calls(tmp: Path) -> list[dict]:
    path = tmp / "codex.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def write_models(tmp: Path, extra: str = "") -> None:
    (tmp / "config.toml").write_text(
        '[providers.anthropic]\nmodel = "test-claude"\n'
        '[providers.openai]\nmodel = "test-codex"\n' + extra,
        encoding="utf-8",
    )


def test_codex_api_credit_receives_codex_api_key_and_subscription_strips_it(tmp_path, capsys, monkeypatch):
    make_fake_contracts(tmp_path)
    make_mock_codex(tmp_path)
    write_models(tmp_path)
    monkeypatch.setenv("REVIEW_RUN_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("REVIEW_RUN_OPENAI_API_KEY", "sample-openai-key")
    monkeypatch.setenv("CODEX_API_KEY", "parent-codex-key")
    monkeypatch.setenv("OPENAI_API_KEY", "parent-openai-key")
    assert run_mock_review(tmp_path, "--provider", "openai", "--billing", "api-only") == 0
    capsys.readouterr()
    assert run_mock_review(tmp_path, "--provider", "openai", "--billing", "sub-only") == 0
    capsys.readouterr()
    api_call, sub_call = codex_calls(tmp_path)
    assert (api_call["codex_api_key"], api_call["openai_api_key"]) == ("sample-openai-key", "sample-openai-key")
    assert (sub_call["codex_api_key"], sub_call["openai_api_key"]) == (None, None)


def test_invalid_provider_billing_is_input_error(tmp_path, capsys, monkeypatch):
    make_fake_contracts(tmp_path)
    make_mock_codex(tmp_path)
    monkeypatch.setenv("REVIEW_RUN_STATE_DIR", str(tmp_path / "state"))
    for value in ('"monthly"', "1"):
        write_models(tmp_path, f"billing = {value}\n")
        assert run_mock_review(tmp_path) == 64
        assert json.loads(capsys.readouterr().out)["ok"] is False
        assert main(["status", "--config", str(tmp_path / "config.toml"),
                     "--env-file", str(tmp_path / ".env")]) == 64
        assert json.loads(capsys.readouterr().out)["ok"] is False
    assert not (tmp_path / "calls.jsonl").exists()
    assert codex_calls(tmp_path) == []


def test_provider_billing_limits_tiers_per_provider(tmp_path, capsys, monkeypatch):
    make_fake_contracts(tmp_path)
    make_mock_codex(tmp_path)
    write_models(tmp_path, 'billing = "sub-only"\n')
    monkeypatch.setenv("REVIEW_RUN_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("REVIEW_RUN_ANTHROPIC_API_KEY", "sample-claude-key")
    monkeypatch.setenv("REVIEW_RUN_OPENAI_API_KEY", "sample-codex-key")
    (tmp_path / "mode.txt").write_text("secret-failure", encoding="utf-8")
    assert run_mock_review(tmp_path) == 0
    summary = json.loads(capsys.readouterr().out)
    assert [(row["provider"], row["billing_tier"]) for row in summary["attempts"]] == [
        ("anthropic", "api_credit"), ("anthropic", "subscription"), ("openai", "subscription"),
    ]
    assert [call["codex_api_key"] for call in codex_calls(tmp_path)] == [None]
    assert [call["openai_api_key"] for call in codex_calls(tmp_path)] == [None]

    assert run_mock_review(tmp_path, "--provider", "openai", "--billing", "api-only") == 3
    assert json.loads(capsys.readouterr().out)["ok"] is False
    assert len(codex_calls(tmp_path)) == 1


def test_provider_without_api_tier_does_not_read_env_file(tmp_path, capsys, monkeypatch):
    make_fake_contracts(tmp_path)
    make_mock_codex(tmp_path)
    write_models(tmp_path, 'billing = "sub-only"\n')
    monkeypatch.setenv("REVIEW_RUN_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("REVIEW_RUN_OPENAI_API_KEY", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("REVIEW_RUN_OPENAI_API_KEY=sample-codex-key\n", encoding="utf-8")
    env_file.chmod(0)
    try:
        assert run_mock_review(tmp_path, "--provider", "openai") == 0
    finally:
        env_file.chmod(0o600)
    summary = json.loads(capsys.readouterr().out)
    assert (summary["provider"], summary["billing_tier"]) == ("openai", "subscription")


def test_resume_owner_tier_disallowed_by_provider_billing(tmp_path, capsys, monkeypatch):
    make_fake_contracts(tmp_path)
    make_mock_codex(tmp_path)
    write_models(tmp_path, 'billing = "sub-only"\n')
    monkeypatch.setenv("REVIEW_RUN_STATE_DIR", str(tmp_path / "state"))
    review_dir = tmp_path.parent / (tmp_path.name + "-review")
    review_dir.mkdir()
    (review_dir / "round-1.meta.json").write_text(
        json.dumps({"round": 1, "session_id": "sess-openai-api", "provider": "openai",
                    "billing_tier": "api_credit"}),
        encoding="utf-8",
    )
    assert run_mock_review(tmp_path, "--provider", "openai", "--resume", "sess-openai-api") == 64
    assert "incompatible" in json.loads(capsys.readouterr().out)["error"]
    assert codex_calls(tmp_path) == []


def test_status_shows_provider_billing(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("REVIEW_RUN_STATE_DIR", str(tmp_path))
    write_models(tmp_path, 'billing = "sub-only"\n')
    assert main(["status", "--config", str(tmp_path / "config.toml"), "--env-file", str(tmp_path / ".env")]) == 0
    status = json.loads(capsys.readouterr().out)
    assert (status["anthropic"]["billing"], status["openai"]["billing"]) == ("auto", "sub-only")


@pytest.mark.parametrize(("openai_config", "openai_backend"), [("", "codex"), ('api_backend = "pi"\n', "pi")])
def test_status_shows_api_backend(tmp_path, capsys, monkeypatch, openai_config, openai_backend):
    monkeypatch.setenv("REVIEW_RUN_STATE_DIR", str(tmp_path))
    write_models(tmp_path, openai_config)
    assert main(["status", "--config", str(tmp_path / "config.toml"), "--env-file", str(tmp_path / ".env")]) == 0
    status = json.loads(capsys.readouterr().out)
    assert (status["anthropic"]["api_backend"], status["openai"]["api_backend"]) == ("claude", openai_backend)


@pytest.mark.parametrize(("provider", "value"), [("anthropic", '"codex"'), ("openai", "123")])
def test_invalid_api_backend_stops_before_launch(tmp_path, capsys, provider, value):
    make_fake_contracts(tmp_path)
    make_mock_codex(tmp_path)
    config = tmp_path / "config.toml"
    config.write_text(f'[providers.{provider}]\nmodel = "test"\napi_backend = {value}\n', encoding="utf-8")

    assert run_mock_review(tmp_path, "--provider", provider) == 64
    assert f"providers.{provider}.api_backend" in json.loads(capsys.readouterr().out)["error"]
    assert not (tmp_path / "calls.jsonl").exists()
    assert codex_calls(tmp_path) == []


@pytest.mark.parametrize(("provider", "backend"), [("anthropic", "claude"), ("openai", "codex")])
@pytest.mark.parametrize(("billing", "tier"), [("api-only", "api_credit"), ("sub-only", "subscription")])
def test_api_backend_is_recorded_for_the_official_route(tmp_path, capsys, monkeypatch, provider, backend, billing, tier):
    make_fake_contracts(tmp_path)
    make_mock_codex(tmp_path)
    config = tmp_path / "config.toml"
    override = 'api_backend = "pi"\n' if billing == "sub-only" else ""
    config.write_text(f'[providers.{provider}]\nmodel = "test"\n{override}', encoding="utf-8")
    monkeypatch.setenv("REVIEW_RUN_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv(f"REVIEW_RUN_{provider.upper()}_API_KEY", "mock-key")

    assert run_mock_review(tmp_path, "--provider", provider, "--billing", billing) == 0
    summary = json.loads(capsys.readouterr().out)
    meta_path = Path(summary["meta_path"])
    for data in (summary, json.loads(meta_path.read_text()), json.loads(meta_path.with_name("latest.meta.json").read_text())):
        assert data["backend"] == backend
        assert [(attempt["backend"], attempt["billing_tier"]) for attempt in data["attempts"]] == [(backend, tier)]
    calls = tmp_path / {"claude": "calls.jsonl", "codex": "codex.jsonl"}[backend]
    call = json.loads(calls.read_text())
    assert call["has_api_key"] is (tier == "api_credit")
    if backend == "claude":
        assert call["disable_memory"] == "1"
        assert_claude_limits(call)
    else:
        assert call["args"][5:9] == [
            "-c", "memories.use_memories=false", "-c", "memories.generate_memories=false",
        ]


def test_missing_models_and_input_error_precede_unavailable_api(tmp_path, capsys, monkeypatch):
    make_fake_contracts(tmp_path)
    make_mock_codex(tmp_path)
    for key in ("REVIEW_RUN_ANTHROPIC_API_KEY", "REVIEW_RUN_OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    config = tmp_path / "config.toml"
    assert run_mock_review(tmp_path, "--billing", "api-only") == 64
    assert {row["reason_code"] for row in json.loads(capsys.readouterr().out)["attempts"]} == {"missing_model"}
    config.write_text('[providers.openai]\nmodel = "test-codex"\n', encoding="utf-8")
    assert run_mock_review(tmp_path, "--billing", "api-only", "--resume", "unknown") == 64
    assert "unknown resume session" in json.loads(capsys.readouterr().out)["error"]
    assert run_mock_review(tmp_path, "--billing", "api-only") == 3
    assert "missing_api_key" in {row["reason_code"] for row in json.loads(capsys.readouterr().out)["attempts"]}
    assert run_mock_review(tmp_path, "--billing", "sub-only") == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["provider"] == "openai"
    assert summary["attempts"][0] == {
        "provider": "anthropic", "backend": "claude", "billing_tier": "subscription", "model": None, "effort": "medium",
        "mode": None, "outcome": "skipped", "reason_code": "missing_model", "cli_exit_code": None,
    }
    assert not (tmp_path / "calls.jsonl").exists()


def test_status_resolves_settings_without_legacy_circuit_reason(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("REVIEW_RUN_STATE_DIR", str(tmp_path))
    (tmp_path / "circuit-anthropic.json").write_text(
        json.dumps({"month": datetime.now(timezone.utc).strftime("%Y-%m"), "open": True,
                    "tripped_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "reason": "legacy secret"}),
        encoding="utf-8",
    )
    config = tmp_path / "config.toml"
    args = ["status", "--config", str(config), "--env-file", str(tmp_path / ".env")]
    config.write_text(
        '[defaults]\neffort = "low"\n'
        '[providers.anthropic]\nmodel = "test-claude"\n'
        '[providers.openai]\nmodel = "test-codex"\neffort = "high"\n',
        encoding="utf-8",
    )
    assert main(args) == 0
    status = json.loads(capsys.readouterr().out)
    assert (status["anthropic"]["model"], status["anthropic"]["effort"]) == ("test-claude", "low")
    assert (status["openai"]["model"], status["openai"]["effort"]) == ("test-codex", "high")
    assert status["anthropic"]["circuit_open"] is True
    assert "reason" not in status["anthropic"]["circuit_info"]
    for setting in ('model = 1', 'model = ""', 'effort = false', 'effort = ""'):
        config.write_text(f"[providers.anthropic]\n{setting}\n", encoding="utf-8")
        assert main(args) == 64
        assert json.loads(capsys.readouterr().out)["ok"] is False
        assert run_mock_review(tmp_path, "--billing", "api-only") == 64
        assert json.loads(capsys.readouterr().out)["ok"] is False
    assert not (tmp_path / "calls.jsonl").exists()


def test_launch_failure_reaches_next_provider_for_fixed_billing(tmp_path, capsys, monkeypatch):
    make_fake_contracts(tmp_path)
    make_mock_codex(tmp_path)
    monkeypatch.setenv("REVIEW_RUN_STATE_DIR", str(tmp_path / "state"))
    for provider in ("ANTHROPIC", "OPENAI"):
        monkeypatch.setenv(f"REVIEW_RUN_{provider}_API_KEY", "mock-key")
    for billing in ("sub-only", "api-only"):
        assert run_mock_review(
            tmp_path, "--billing", billing, "--model", "test",
            "--claude-cmd", str(tmp_path / "missing-claude"),
        ) == 0
        summary = json.loads(capsys.readouterr().out)
        assert summary["provider"] == "openai"
        assert [(a["provider"], a["reason_code"], a["cli_exit_code"]) for a in summary["attempts"]] == [
            ("anthropic", "cli_launch_failed", None), ("openai", None, 0),
        ]


def test_codex_resume_command_and_isolated_output(tmp_path, capsys):
    make_fake_contracts(tmp_path)
    make_mock_codex(tmp_path)
    (tmp_path / "codex-mode.txt").write_text("resume-stale", encoding="utf-8")
    assert run_mock_review(
        tmp_path, "--provider", "openai", "--billing", "sub-only", "--model", "test",
        "--resume", "unlisted",
    ) == 20
    summary = json.loads(capsys.readouterr().out)
    assert [(a["mode"], a["reason_code"], a["cli_exit_code"]) for a in summary["attempts"]] == [
        ("resume", "cli_failed", 1), ("fresh", "invalid_output", 0),
    ]
    resumed, fresh = [
        json.loads(line)["args"]
        for line in (tmp_path / "codex.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert fresh[:-3] == resumed[:-5]
    assert resumed[:-3] == [
        "exec", "-m", "test", "-c", "model_reasoning_effort=medium",
        "-c", "memories.use_memories=false", "-c", "memories.generate_memories=false",
        "-s", "read-only", "-C", str(tmp_path), "resume", "unlisted",
    ]
    assert resumed[-3] == fresh[-3] == "-o"
    resume_output, fresh_output = Path(resumed[-2]), Path(fresh[-2])
    assert resume_output != fresh_output
    assert not resume_output.exists()
    assert not fresh_output.exists()
    assert not list((tmp_path.parent / (tmp_path.name + "-review")).glob("round-*.json"))


def test_explicit_resume_uses_matching_round_and_routes_only_to_owner(tmp_path, capsys, monkeypatch):
    make_fake_contracts(tmp_path)
    make_mock_codex(tmp_path)
    (tmp_path / "codex-mode.txt").write_text("resume-stale", encoding="utf-8")
    monkeypatch.setenv("REVIEW_RUN_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("REVIEW_RUN_ANTHROPIC_API_KEY", "dummy")
    monkeypatch.delenv("REVIEW_RUN_OPENAI_API_KEY", raising=False)
    review_dir = tmp_path.parent / (tmp_path.name + "-review")
    review_dir.mkdir()
    prior = review_dir / "round-1.json"
    prior.write_text('{"findings":[{"priority":"P1","title":"matching result"}]}', encoding="utf-8")
    owner = {
        "provider": "openai", "billing_tier": "subscription", "session_id": "chosen-session",
        "reviewed_sha": "matching-sha", "output_path": str(prior),
    }
    (review_dir / "round-1.meta.json").write_text(json.dumps(owner), encoding="utf-8")
    latest = {**owner, "provider": "anthropic", "session_id": "different-session", "reviewed_sha": "latest-sha"}
    (review_dir / "latest.meta.json").write_text(json.dumps(latest), encoding="utf-8")

    assert run_mock_review(tmp_path, "--model", "test", "--resume", "chosen-session") == 0
    summary = json.loads(capsys.readouterr().out)
    executed = [a for a in summary["attempts"] if a["mode"]]
    assert [(a["provider"], a["billing_tier"], a["mode"]) for a in executed] == [
        ("openai", "subscription", "resume"), ("openai", "subscription", "fresh"),
        ("anthropic", "api_credit", "fresh"),
    ]
    resume, fresh = [
        json.loads(line)
        for line in (tmp_path / "codex.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert "matching-sha" in resume["prompt_full"] and "latest-sha" not in resume["prompt_full"]
    assert "matching result" in fresh["prompt_full"]
    assert "chosen-session" in resume["args"] and "chosen-session" not in fresh["args"]
    claude = json.loads((tmp_path / "calls.jsonl").read_text(encoding="utf-8"))
    assert claude["resume"] is None

    for incompatible in (("--provider", "anthropic"), ("--billing", "api-only")):
        assert run_mock_review(tmp_path, "--model", "test", "--resume", "chosen-session", *incompatible) == 64
        assert "resume" in json.loads(capsys.readouterr().out)["error"]

    (review_dir / "round-1.meta.json").unlink()
    (review_dir / "latest.meta.json").write_text(json.dumps(owner), encoding="utf-8")
    (tmp_path / "codex-mode.txt").write_text("ok", encoding="utf-8")
    assert run_mock_review(tmp_path, "--model", "test", "--resume", "chosen-session") == 0
    assert json.loads(capsys.readouterr().out)["resumed"] is True


def test_resume_launch_failure_is_recorded_before_fresh_success(tmp_path, capsys):
    make_fake_contracts(tmp_path)
    real_run = subprocess.run

    def fail_resume(cmd, **kwargs):
        if "--resume" in cmd:
            raise OSError("mock failed to launch")
        return real_run(cmd, **kwargs)

    with patch("review_run.runner.subprocess.run", side_effect=fail_resume):
        assert run_mock_review(
            tmp_path, "--model", "test", "--provider", "anthropic", "--billing", "sub-only",
            "--resume", "unlisted",
        ) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["resumed"] is False
    assert summary["fallback"] is True
    assert summary["fallback_reason"] == "cli_launch_failed"
    assert [(a["mode"], a["outcome"], a["reason_code"], a["cli_exit_code"]) for a in summary["attempts"]] == [
        ("resume", "failed", "cli_launch_failed", None), ("fresh", "succeeded", None, 0),
    ]


@pytest.mark.parametrize(
    ("provider", "key_env", "mode_file"),
    [
        ("anthropic", "REVIEW_RUN_ANTHROPIC_API_KEY", "mode.txt"),
        ("openai", "REVIEW_RUN_OPENAI_API_KEY", "codex-mode.txt"),
    ],
)
@pytest.mark.parametrize("code", ["credit_balance_exhausted", "CREDIT_BALANCE_EXHAUSTED"])
def test_credit_balance_opens_provider_circuit(tmp_path, capsys, monkeypatch, provider, key_env, mode_file, code):
    make_fake_contracts(tmp_path)
    make_mock_codex(tmp_path)
    write_models(tmp_path)
    state = tmp_path / "state"
    monkeypatch.setenv("REVIEW_RUN_STATE_DIR", str(state))
    monkeypatch.setenv(key_env, "mock-key")
    (tmp_path / mode_file).write_text(code, encoding="utf-8")

    assert run_mock_review(tmp_path, "--provider", provider) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["fallback_reason"] == "quota_exhausted"
    assert [
        (attempt["billing_tier"], attempt["outcome"], attempt["reason_code"])
        for attempt in summary["attempts"]
    ] == [
        ("api_credit", "failed", "quota_exhausted"),
        ("subscription", "succeeded", None),
    ]
    assert json.loads((state / f"circuit-{provider}.json").read_text(encoding="utf-8"))["open"] is True


@pytest.mark.parametrize("text", [
    "Your API key has REACHED its configured spend limit.", "Error code: Insufficient_Quota",
    "You EXCEEDED YOUR CURRENT QUOTA, please check your plan", "billing_hard_limit_reached",
    "Billing Hard Limit has been reached", "CREDIT_BALANCE_EXHAUSTED",
    "Your Credit Balance Is Too Low to access the API",
    "You have reached your specified API usage limits.",
    "You have Reached Your Specified Workspace API Usage Limits.",
])
def test_quota_patterns_match_known_limit_messages(text):
    from review_run.circuit import is_quota_exhausted_error
    assert is_quota_exhausted_error(text)


@pytest.mark.parametrize("text", [
    "quota exceeded", "Payment Required", "status 402", "HTTP 402", "out of credits",
    "429 rate limit reached", "",
])
def test_quota_patterns_ignore_generic_words(text):
    from review_run.circuit import is_quota_exhausted_error
    assert not is_quota_exhausted_error(text)


def test_generic_quota_words_keep_the_subscription_classification(tmp_path, capsys, monkeypatch):
    # 0.7.0's generic words still mark a subscription failure as exhausted; only API credit uses R1's narrow list.
    make_fake_contracts(tmp_path)
    state = tmp_path / "state"
    monkeypatch.setenv("REVIEW_RUN_STATE_DIR", str(state))
    monkeypatch.setenv("REVIEW_RUN_ANTHROPIC_API_KEY", "mock-key")
    (tmp_path / "mode.txt").write_text("generic_quota", encoding="utf-8")
    assert run_mock_review(tmp_path, "--provider", "anthropic", "--model", "test") == 20
    attempts = json.loads(capsys.readouterr().out)["attempts"]
    assert [(row["billing_tier"], row["reason_code"]) for row in attempts] == [
        ("api_credit", "cli_failed"), ("subscription", "quota_exhausted"),
    ]
    assert not (state / "circuit-anthropic.json").exists()


def test_failure_detail_hides_urls_and_keys():
    from review_run.runner import sanitize_detail
    detail = sanitize_detail(
        "limit reached sample-key see https://platform.example.invalid/org-abc?x=1 and http://h.invalid/p now",
        ["sample-key"],
    )
    assert detail == "limit reached *** see <url> and <url> now"


def test_quota_fallback_is_visible_in_stdout_stderr_and_meta(tmp_path, capsys, monkeypatch):
    make_fake_contracts(tmp_path)
    monkeypatch.setenv("REVIEW_RUN_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("REVIEW_RUN_ANTHROPIC_API_KEY", "mock-key")
    args = ("--provider", "anthropic", "--model", "test")
    assert run_mock_review(tmp_path, *args) == 0
    first = capsys.readouterr()
    assert json.loads(first.out)["fallback"] is False
    assert "WARNING" not in first.err

    (tmp_path / "mode.txt").write_text("quota_fail_api", encoding="utf-8")
    assert run_mock_review(tmp_path, *args) == 0
    second = capsys.readouterr()
    summary = json.loads(second.out)
    meta = json.loads(Path(summary["meta_path"]).read_text(encoding="utf-8"))
    for data in (summary, meta):
        assert data["fallback"] is True
        assert data["fallback_reason"] == "quota_exhausted"
        assert data["model"] == "test"
        assert data["effort"] == "medium"
        assert [row["outcome"] for row in data["attempts"]] == ["failed", "succeeded"]
    assert [line for line in second.err.splitlines() if "WARNING" in line] == [
        "review-run: WARNING: fallback anthropic/api_credit -> anthropic/subscription (quota_exhausted)",
        "review-run: WARNING: API credit not used: anthropic/api_credit quota_exhausted; ran on anthropic/subscription",
    ]

    assert run_mock_review(tmp_path, *args) == 0
    third = capsys.readouterr()
    assert json.loads(third.out)["fallback_reason"] == "circuit_open"
    assert "(circuit_open)" in third.err
    monkeypatch.delenv("REVIEW_RUN_ANTHROPIC_API_KEY")
    assert run_mock_review(tmp_path, *args) == 0
    fourth = capsys.readouterr()
    assert json.loads(fourth.out)["fallback_reason"] == "missing_api_key"
    assert "(missing_api_key)" in fourth.err


def test_failed_run_persists_only_classification_and_preserves_round(tmp_path, capsys, monkeypatch):
    make_fake_contracts(tmp_path)
    state = tmp_path / "state"
    monkeypatch.setenv("REVIEW_RUN_STATE_DIR", str(state))
    monkeypatch.setenv("REVIEW_RUN_ANTHROPIC_API_KEY", "sample-claude-key")
    monkeypatch.setenv("REVIEW_RUN_OPENAI_API_KEY", "sample-codex-key")
    args = ("--provider", "anthropic", "--model", "test")
    assert run_mock_review(tmp_path, *args) == 0
    first = json.loads(capsys.readouterr().out)
    review_dir = Path(first["output_path"]).parent
    latest = (review_dir / "latest.meta.json").read_bytes()

    (tmp_path / "mode.txt").write_text("secret-failure", encoding="utf-8")
    assert run_mock_review(tmp_path, *args) == 20
    captured = capsys.readouterr()
    failure = json.loads(captured.out)
    failed_path = Path(failure["failed_run_path"])
    assert list((review_dir / "failed-runs").glob("*.json")) == [failed_path]
    assert json.loads(failed_path.read_text(encoding="utf-8"))["attempts"] == failure["attempts"]
    failed_meta = json.loads(failed_path.read_bytes())
    assert failed_meta["spec_binding_version"] == 2
    assert failed_meta["spec_binding_source"]["type"] == "packet"
    assert failed_meta["spec_bindings"][0]["sha256"] == sha256(b"# Test requirements\n").hexdigest()
    assert [row["reason_code"] for row in failure["attempts"]] == ["quota_exhausted", "cli_failed"]
    assert (review_dir / "latest.meta.json").read_bytes() == latest
    assert not (review_dir / "round-2.json").exists()
    assert not (review_dir / "round-2.meta.json").exists()
    circuit = state / "circuit-anthropic.json"
    assert json.loads(circuit.read_text(encoding="utf-8"))["reason"] == "quota_exhausted"
    for artifact in (captured.out, *(p.read_text(encoding="utf-8") for p in
                     [failed_path, circuit, *review_dir.glob("*.meta.json")])):
        for raw in ("sample-claude-key", "sample-codex-key", "second raw line", "raw stdout evidence"):
            assert raw not in artifact
    diagnostics = captured.err.splitlines()
    assert len(diagnostics) == 2
    for line in diagnostics:
        detail = line.split("): ", 1)[1]
        assert "*** ***" in detail
        assert "sample-" not in detail and "\x1b" not in detail and len(detail) <= 200

    (tmp_path / "mode.txt").write_text("ok", encoding="utf-8")
    assert run_mock_review(tmp_path, *args) == 0
    assert json.loads(capsys.readouterr().out)["round"] == 2


def test_latest_only_advances_after_accepted_validation(tmp_path, capsys):
    contract_dir = make_fake_contracts(tmp_path)
    args = ("--provider", "anthropic", "--billing", "sub-only", "--model", "test")
    assert run_mock_review(tmp_path, *args, "--no-validate") == 0
    first = json.loads(capsys.readouterr().out)
    latest_path = Path(first["meta_path"]).with_name("latest.meta.json")
    assert first["validated"] is False
    assert not latest_path.exists()

    validator = contract_dir / "validate-review.py"
    for code in (20, 10, 0):
        validator.write_text(f'print(\'{{"exit_code": {code}}}\')\nraise SystemExit({code})\n', encoding="utf-8")
        assert run_mock_review(tmp_path, *args) == code
        result = json.loads(capsys.readouterr().out)
        assert result["validated"] is True
        round_meta = json.loads(Path(result["meta_path"]).read_text(encoding="utf-8"))
        assert round_meta["validation_exit_code"] == code
        if code == 20:
            assert not latest_path.exists()
        else:
            assert json.loads(latest_path.read_bytes()) == round_meta

    original = latest_path.read_bytes()
    assert run_mock_review(tmp_path, *args, "--no-validate") == 0
    result = json.loads(capsys.readouterr().out)
    assert result["round"] == 5 and result["validated"] is False
    assert latest_path.read_bytes() == original


def test_explicit_output_collision_never_launches_reviewer(tmp_path, capsys):
    make_fake_contracts(tmp_path)
    args = ("--provider", "anthropic", "--billing", "sub-only", "--model", "test")
    outputs = [
        ("existing.json", "existing.json"),
        ("with-meta.json", "with-meta.meta.json"),
        ("with-check.json", "with-check.check.json"),
    ]
    for output_name, existing_name in outputs:
        existing = tmp_path / existing_name
        existing.write_text("keep this", encoding="utf-8")
        assert run_mock_review(tmp_path, *args, "--output", str(tmp_path / output_name)) == 64
        assert "output" in json.loads(capsys.readouterr().out)["error"]
        assert existing.read_text(encoding="utf-8") == "keep this"
    dangling = tmp_path / "dangling.json"
    dangling.symlink_to(tmp_path / "missing.json")
    assert run_mock_review(tmp_path, *args, "--output", str(dangling)) == 64
    assert dangling.is_symlink()
    assert not (tmp_path / "calls.jsonl").exists()


def test_latest_meta_output_collision_is_case_insensitive(tmp_path, capsys):
    make_fake_contracts(tmp_path)
    args = ("--provider", "anthropic", "--billing", "sub-only", "--model", "test")
    review_dir = tmp_path.parent / (tmp_path.name + "-review")
    for name in ("latest.meta.json", "LATEST.json", "LATEST.meta.json"):
        assert run_mock_review(tmp_path, *args, "--output", str(review_dir / name)) == 64
        assert "reserved output" in json.loads(capsys.readouterr().out)["error"]
    assert not (review_dir / "latest.meta.json").exists()
    assert not (tmp_path / "calls.jsonl").exists()


def test_latest_named_output_outside_review_dir_is_allowed(tmp_path, capsys):
    make_fake_contracts(tmp_path)
    output = tmp_path / "other-dir" / "latest.json"
    assert run_mock_review(
        tmp_path, "--provider", "anthropic", "--billing", "sub-only", "--model", "test",
        "--output", str(output),
    ) == 0
    summary = json.loads(capsys.readouterr().out)
    assert Path(summary["output_path"]) == output
    assert json.loads(output.read_text(encoding="utf-8"))["verdict"] == "pass"
    assert (tmp_path / "calls.jsonl").is_file()


def change_digest_once(contract_dir):
    digest_script = contract_dir / "worktree-digest.py"
    digest_script.write_text(
        "from pathlib import Path\n"
        "marker = Path(__file__).with_suffix('.marker')\n"
        "print('changed' if marker.exists() else 'before')\n"
        "marker.touch()\n",
        encoding="utf-8",
    )


@pytest.mark.parametrize("mode", ["auto", "explicit", "no-validate"])
def test_changed_digest_rejects_review_before_updating_latest(tmp_path, capsys, mode):
    contract_dir = make_fake_contracts(tmp_path)
    args = ("--provider", "anthropic", "--billing", "sub-only", "--model", "test")
    assert run_mock_review(tmp_path, *args) == 0
    result = json.loads(capsys.readouterr().out)
    latest_path = Path(result["meta_path"]).with_name("latest.meta.json")
    original = latest_path.read_bytes()
    output = latest_path.with_name("round-2.json")
    extra = []
    if mode == "explicit":
        output = tmp_path / "custom.json"
        extra = ["--output", str(output)]
    elif mode == "no-validate":
        extra = ["--no-validate"]

    change_digest_once(contract_dir)
    assert run_mock_review(tmp_path, *args, *extra) == 20
    rejected = json.loads(capsys.readouterr().out)
    assert "digest changed" in rejected["error"]
    assert latest_path.read_bytes() == original
    assert not output.exists()
    assert not output.with_suffix(".meta.json").exists()
    failed = Path(rejected["failed_run_path"])
    assert failed.parent == latest_path.parent / "failed-runs"
    record = json.loads(failed.read_bytes())
    assert record["error"] == rejected["error"]
    assert record["session_id"] == "sess-anthropic-001"
    assert "verdict" not in record
    check = output.with_suffix(".check.json")
    assert check.is_file()
    assert Path(rejected["check_path"]) == check
    diagnostic = json.loads(check.read_bytes())
    assert diagnostic["valid"] is False
    assert diagnostic["errors"] == [rejected["error"]]
    assert diagnostic["status"] is None
    assert run_mock_review(tmp_path, *args) == 0
    retry = json.loads(capsys.readouterr().out)
    assert retry["round"] == (2 if mode == "explicit" else 3)
    assert json.loads(check.read_bytes()) == diagnostic


@pytest.mark.parametrize("rotate", [False, True])
def test_digest_rejection_prevents_reusing_session_but_keeps_accepted_prior(tmp_path, capsys, rotate):
    contract_dir = make_fake_contracts(tmp_path)
    args = ("--provider", "anthropic", "--billing", "sub-only", "--model", "test", "--kind", "quality-gate")
    assert run_mock_review(tmp_path, *args) == 0
    first = json.loads(capsys.readouterr().out)
    prior = Path(first["output_path"])
    session = json.loads(Path(first["meta_path"]).read_bytes())["session_id"]
    prior.with_name("review-response.md").write_text("Read the accepted prior", encoding="utf-8")
    if rotate:
        (tmp_path / "mode.txt").write_text("rotate-session", encoding="utf-8")
    change_digest_once(contract_dir)
    assert run_mock_review(tmp_path, *args, "--resume") == 20
    assert "digest changed" in json.loads(capsys.readouterr().out)["error"]

    assert run_mock_review(tmp_path, *args, "--resume") == 0
    retry = json.loads(capsys.readouterr().out)
    calls = [json.loads(line) for line in (tmp_path / "calls.jsonl").read_text().splitlines()]
    assert [call["resume"] for call in calls] == [None, session, None]
    assert retry["resumed"] is False
    assert "Read the accepted prior" in calls[-1]["prompt_full"]
    assert "# Test requirements" in calls[-1]["prompt_full"]
    assert json.loads(Path(retry["meta_path"]).read_bytes())["prior_obligations"]["source_path"] == str(prior)


@pytest.mark.parametrize("reused", [False, True])
def test_explicit_resume_of_digest_rejected_session_stops_before_launch(tmp_path, capsys, reused):
    contract_dir = make_fake_contracts(tmp_path)
    args = ("--provider", "anthropic", "--billing", "sub-only", "--model", "test")
    if reused:
        assert run_mock_review(tmp_path, *args) == 0
        capsys.readouterr()
    change_digest_once(contract_dir)
    flags = ["--resume"] if reused else ["--output", str(tmp_path / "custom.json")]
    assert run_mock_review(tmp_path, *args, *flags) == 20
    assert "digest changed" in json.loads(capsys.readouterr().out)["error"]
    calls = tmp_path / "calls.jsonl"
    before = calls.read_bytes()

    assert run_mock_review(tmp_path, *args, "--resume", "sess-anthropic-001") == 64
    assert "rejected" in json.loads(capsys.readouterr().out)["error"]
    assert calls.read_bytes() == before


def test_fresh_handoff_includes_only_prior_p0_p1_across_review_kinds(tmp_path, capsys):
    make_fake_contracts(tmp_path)
    review_dir = tmp_path.parent / (tmp_path.name + "-review")
    review_dir.mkdir()
    prior_path = review_dir / "previous-result.json"
    latest_path = review_dir / "latest.meta.json"
    for kind in ("spec", "code", "quality-gate"):
        latest_path.write_text(json.dumps({"kind": kind, "output_path": str(prior_path)}), encoding="utf-8")
        if kind == "quality-gate":
            findings = [
                {"severity": "P0", "title": "first blocker"},
                {"severity": "P1", "title": "second blocker"},
                {"severity": "P2", "title": "non-blocking finding"},
            ]
        else:
            findings = [
                {"priority": 0, "title": "first blocker"},
                {"priority": 1, "title": "second blocker"},
                {"priority": "P1", "title": "legacy blocker"},
                {"priority": 2, "title": "non-blocking finding"},
                {"priority": True, "title": "invalid boolean priority"},
            ]
        prior_path.write_text(json.dumps({"findings": findings}), encoding="utf-8")
        assert run_mock_review(
            tmp_path, "--kind", kind, "--provider", "anthropic", "--billing", "sub-only",
            "--model", "test", "--with-prior", "--no-validate",
        ) == 0
        capsys.readouterr()
        calls = (tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()
        call = json.loads(calls[-1])
        assert call["resume"] is None
        assert "first blocker" in call["prompt_full"] and "second blocker" in call["prompt_full"]
        assert "non-blocking finding" not in call["prompt_full"]
        assert "invalid boolean priority" not in call["prompt_full"]
        if kind != "quality-gate":
            assert "legacy blocker" in call["prompt_full"]


def test_anthropic_receives_converted_schema_and_codex_receives_none(tmp_path, capsys):
    schema = make_fake_contracts(tmp_path) / "schemas" / "spec-review.schema.json"
    contract = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "urn:test:review",
        "$defs": {"value": {"pattern": "^a", "$schema": "nested"}},
        "allOf": [{"if": {"const": "a"}, "then": {"const": "b"}}],
        "$ref": "#/$defs/value",
    }
    original = json.dumps(contract)
    schema.write_text(original, encoding="utf-8")

    code = run_mock_review(tmp_path, "--provider", "anthropic", "--billing", "sub-only", "--model", "test")
    assert code == 0, capsys.readouterr()
    call = json.loads((tmp_path / "calls.jsonl").read_text(encoding="utf-8"))
    args = call["args"]
    delivered = json.loads(args[args.index("--json-schema") + 1])
    assert delivered == {
        "$defs": {"value": {"type": "string", "pattern": "^a", "$schema": "nested"}},
        "$ref": "#/$defs/value",
    }

    make_mock_codex(tmp_path)
    assert run_mock_review(tmp_path, "--provider", "openai", "--billing", "sub-only", "--model", "test") == 0
    assert "--json-schema" not in codex_calls(tmp_path)[0]["args"]
    assert schema.read_text(encoding="utf-8") == original


def schema_nodes(schema):
    if not isinstance(schema, dict):
        return
    yield schema
    for key in ("properties", "patternProperties", "$defs", "definitions"):
        for child in schema.get(key, {}).values():
            yield from schema_nodes(child)
    for key in ("items", "contains", "additionalProperties", "propertyNames", "unevaluatedItems",
                "unevaluatedProperties", "if", "then", "else", "not"):
        yield from schema_nodes(schema.get(key))
    for key in ("prefixItems", "allOf", "anyOf", "oneOf"):
        for child in schema.get(key, []):
            yield from schema_nodes(child)


@pytest.fixture
def installed_contracts():
    from review_run.contracts import resolve_contract_dir, schema_path_for

    directory = resolve_contract_dir()
    schemas = {kind: schema_path_for(directory, kind) for kind in ("spec", "code", "quality-gate")}
    if missing := [path for path in schemas.values() if not path.is_file()]:
        pytest.skip(f"Installed review contract schemas are missing: {missing}")
    return directory, schemas


def test_installed_contracts_convert_and_remain_unchanged(tmp_path, installed_contracts, capsys):
    from review_run.runner import to_anthropic_output_schema

    directory, schemas = installed_contracts
    before = {kind: sha256(path.read_bytes()).hexdigest() for kind, path in schemas.items()}
    conditions = {"if", "then", "else", "not"}
    requires_type = set("pattern minLength maxLength format items prefixItems contains minItems maxItems "
                        "uniqueItems minContains maxContains properties required additionalProperties "
                        "patternProperties propertyNames minProperties maxProperties minimum maximum "
                        "exclusiveMinimum exclusiveMaximum multipleOf enum const".split())
    for kind, path in schemas.items():
        original = json.loads(path.read_bytes())
        converted = to_anthropic_output_schema(original)
        assert original == json.loads(path.read_bytes())
        assert not converted.keys() & {"$schema", "$id", "allOf", "anyOf", "oneOf"}
        for node in schema_nodes(converted):
            assert not conditions & node.keys()
            if requires_type & node.keys():
                assert "type" in node, node
        finding_items = converted["properties"]["findings"]["items"]
        if kind == "quality-gate":
            assert finding_items["properties"]["location"]["oneOf"] == (
                original["properties"]["findings"]["items"]["properties"]["location"]["oneOf"]
            )
        else:
            assert finding_items == {"$ref": "#/$defs/finding"}

    commit_fixture(tmp_path)
    with (tmp_path / ".git/info/exclude").open("a", encoding="utf-8") as stream:
        stream.write("\n/calls.jsonl\n")
    assert run_mock_review(
        tmp_path, "--contract-dir", str(directory), "--provider", "anthropic", "--billing", "sub-only",
        "--model", "test", "--no-validate",
    ) == 0, capsys.readouterr()
    args = json.loads((tmp_path / "calls.jsonl").read_text(encoding="utf-8"))["args"]
    assert json.loads(args[args.index("--json-schema") + 1]) == (
        to_anthropic_output_schema(json.loads(schemas["spec"].read_bytes()))
    )
    assert {kind: sha256(path.read_bytes()).hexdigest() for kind, path in schemas.items()} == before


def test_schema_conversion_preserves_property_names_and_literal_values():
    from review_run.runner import to_anthropic_output_schema

    literal = {"if": True, "items": [], "$schema": "literal"}
    schema = {
        "properties": {
            "not": {"examples": [literal], "default": literal, "const": literal},
            "if": {"enum": [False, 1, 1.5, None, "word", []]},
            "required": {"minimum": 0, "type": "integer"},
            "array": {"prefixItems": [{"minLength": 1}], "contains": {"required": ["value"]}},
        },
        "additionalProperties": False,
    }
    converted = to_anthropic_output_schema(schema)
    assert converted == {
        "type": "object",
        "properties": {
            "not": {"type": "object", "examples": [literal], "default": literal, "const": literal},
            "if": {"type": ["array", "boolean", "null", "number", "string"], "enum": [False, 1, 1.5, None, "word", []]},
            "required": {"minimum": 0, "type": "integer"},
            "array": {"type": "array", "prefixItems": [{"type": "string", "minLength": 1}],
                      "contains": {"type": "object", "required": ["value"]}},
        },
        "additionalProperties": False,
    }
    assert "type" not in schema
    assert "type" not in schema["properties"]["not"]


def test_installed_validator_still_rejects_passing_review_with_p1(tmp_path, installed_contracts):
    directory, _ = installed_contracts
    validator = directory / "validate-review.py"
    if not validator.is_file():
        pytest.skip(f"Installed review validator is missing: {validator}")
    reviewed_sha = "a" * 40
    result = {
        "reviewed_sha": reviewed_sha,
        "review_scope_summary": "Reviewed specification",
        "review_status": "fail",
        "review_status_reason": "Blocking finding",
        "overall_confidence_score": 0.9,
        "findings": [{
            "title": "[P1] Missing requirement", "body": "A required behavior is missing.",
            "confidence_score": 0.9, "priority": 1,
            "artifact_location": {"repository_relative_path": "requirement.md", "section_or_line": "R1"},
        }],
    }
    path = tmp_path / "result.json"
    command = [sys.executable, "-B", str(validator), "--kind", "spec", "--result", str(path),
               "--expected-sha", reviewed_sha]
    path.write_text(json.dumps(result), encoding="utf-8")
    valid = subprocess.run(command, capture_output=True, text=True, check=False)
    assert valid.returncode == 10, (valid.stdout, valid.stderr)
    result["review_status"] = "pass"
    path.write_text(json.dumps(result), encoding="utf-8")
    invalid = subprocess.run(command, capture_output=True, text=True, check=False)
    assert invalid.returncode == 20, (invalid.stdout, invalid.stderr)
    assert json.loads(invalid.stdout)["valid"] is False


@pytest.mark.parametrize("schema", [{"anyOf": [{"type": "object"}]}, {"pattern": "^a", "items": {}}])
def test_unconvertible_contract_never_launches_reviewer(tmp_path, capsys, schema):
    path = make_fake_contracts(tmp_path) / "schemas" / "spec-review.schema.json"
    path.write_text(json.dumps(schema), encoding="utf-8")
    assert run_mock_review(tmp_path, "--provider", "anthropic", "--billing", "sub-only", "--model", "test") == 64
    assert json.loads(capsys.readouterr().out)["ok"] is False
    assert not (tmp_path / "calls.jsonl").exists()


def test_invalid_contract_schemas_never_launch_reviewer(tmp_path, capsys):
    schema = make_fake_contracts(tmp_path) / "schemas" / "spec-review.schema.json"
    for invalid in (b"{", b"[]", b"\xff", b'{"minimum": NaN}', b'{"maximum": Infinity}',
                    b'{"minimum": -Infinity}', None):
        if invalid is None:
            schema.unlink()
        else:
            schema.write_bytes(invalid)
        assert run_mock_review(tmp_path, "--provider", "anthropic", "--model", "test") == 64
        assert json.loads(capsys.readouterr().out)["ok"] is False
    assert not (tmp_path / "calls.jsonl").exists()


def test_anthropic_requires_structured_output(tmp_path, capsys):
    make_fake_contracts(tmp_path)
    (tmp_path / "mode.txt").write_text("unstructured", encoding="utf-8")
    assert run_mock_review(tmp_path, "--provider", "anthropic", "--billing", "sub-only", "--model", "test") == 20
    attempts = json.loads(capsys.readouterr().out)["attempts"]
    assert attempts == [{
        "provider": "anthropic", "backend": "claude", "billing_tier": "subscription", "model": "test",
        "effort": "medium", "mode": "fresh", "outcome": "failed",
        "reason_code": "missing_structured_output", "cli_exit_code": 0,
    }]


@pytest.mark.parametrize("kind", ["spec", "code", "quality-gate"])
def test_fresh_prompt_explains_structured_output_rules(tmp_path, capsys, kind):
    make_fake_contracts(tmp_path)
    assert run_mock_review(
        tmp_path, "--kind", kind, "--provider", "anthropic", "--billing", "sub-only", "--model", "test",
    ) == 0, capsys.readouterr()
    call = json.loads((tmp_path / "calls.jsonl").read_text(encoding="utf-8"))
    prompt = call["prompt_full"]
    for instruction in ("単一の JSON オブジェクトのみ", "結果ファイルは review-run が書きます", "plan mode", "`summary`", "理由"):
        assert instruction in prompt
    if kind in ("spec", "code"):
        for instruction in ("出力の整合", "P0・P1 が1件でもあれば", "`review_status` は `fail`",
                            "`pass` なら P0・P1 は0件", "`[P0] `〜`[P3] `", "`priority` と一致", "80字以内"):
            assert instruction in prompt
    if kind == "code":
        assert "`pass` なら `overall_correctness` は `patch is correct`" in prompt
        assert "`fail` または P0・P1 があれば `patch is incorrect`" in prompt


def assert_spec_input_rejected(tmp_path, capsys, *args, error, code=64, with_spec=True):
    review_dir = tmp_path.with_name(tmp_path.name + "-review")
    review_dir.mkdir(exist_ok=True)
    latest = review_dir / "latest.meta.json"
    latest.write_text('{"round": 7}\n', encoding="utf-8")
    before = latest.read_bytes()
    assert run_mock_review(
        tmp_path, "--billing", "sub-only", "--model", "test", "--provider", "anthropic",
        "--inline-limit-kb", "1", *args, with_spec=with_spec,
    ) == code, capsys.readouterr()
    assert str(error) in json.loads(capsys.readouterr().out)["error"]
    assert not (tmp_path / "calls.jsonl").exists()
    assert set(review_dir.iterdir()) == {latest}
    assert latest.read_bytes() == before


@pytest.mark.parametrize("option", ["--packet", "--campaign", "--response-note"])
def test_explicit_input_path_missing(tmp_path, capsys, option):
    make_fake_contracts(tmp_path)
    missing = tmp_path / "missing"
    assert_spec_input_rejected(tmp_path, capsys, option, str(missing), error=missing)


@pytest.mark.parametrize(("option", "field"), [("--packet", "documents"), ("--campaign", "authority_paths")])
def test_explicit_input_path_missing_in_manifest(tmp_path, capsys, option, field):
    make_fake_contracts(tmp_path)
    missing = tmp_path / "missing.md"
    present = tmp_path / "present.md"
    present.write_text("R1\n" * 500, encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    first = content_ref(present)
    second = {"path": str(missing), "role": "spec", "sha256": "0" * 64}
    kind = "spec" if field == "documents" else "quality-gate"
    if kind == "spec":
        write_packet(manifest, first, second)
    else:
        authorities = [{key: ref[key] for key in ("path", "sha256")} for ref in (first, second)]
        manifest.write_text(json.dumps({"repository": str(tmp_path), field: authorities}), encoding="utf-8")
    assert_spec_input_rejected(tmp_path, capsys, "--kind", kind, option, str(manifest), error=missing)


@pytest.mark.parametrize("contents", ["{", "[]", '{"authority_paths": {}}', '{"authority_paths": [42]}',
                                      '{"authority_paths": [{"path": false}]}', '{"authority_paths": null}'])
def test_malformed_campaign_is_rejected(tmp_path, capsys, contents):
    make_fake_contracts(tmp_path)
    campaign = tmp_path / "campaign.json"
    campaign.write_text(contents, encoding="utf-8")
    assert_spec_input_rejected(tmp_path, capsys, "--kind", "quality-gate", "--campaign", str(campaign), error=campaign)


def test_unreadable_explicit_document_is_rejected(tmp_path, capsys, monkeypatch):
    make_fake_contracts(tmp_path)
    document = tmp_path / "requirement.md"
    document.write_text("R1", encoding="utf-8")
    original_open = Path.open

    def open_path(path, *args, **kwargs):
        if path == document:
            raise PermissionError("test denied reading the document")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_path)
    ref = {"path": str(document), "role": "spec", "sha256": "0" * 64}
    packet = write_packet(tmp_path / "unreadable.json", ref)
    assert_spec_input_rejected(tmp_path, capsys, "--packet", str(packet), error=document)


def test_packet_v2_rejects_yaml(tmp_path, capsys):
    make_fake_contracts(tmp_path)
    (tmp_path / "requirement.md").write_text("Review this requirement", encoding="utf-8")
    packet = tmp_path / "packet.yaml"
    packet.write_text("documents: [{path: requirement.md, role: requirement}]\n", encoding="utf-8")
    assert_spec_input_rejected(tmp_path, capsys, "--packet", str(packet), error="JSON")


@pytest.mark.parametrize(("contents", "reason"), [
    (b'{"documents":[{"path":"valid.md","role":"spec"}]}', "packet_version"),
    (b'{"packet_version":true}', "packet_version"),
    (b'{"packet_version":2.0}', "packet_version"),
    (b'{"packet_version":"2"}', "packet_version"),
    (b'{"packet_version":2,"packet_version":2}', "duplicate key"),
    (b'{"packet_version":2,"objective":NaN}', "NaN"),
    (b'{"packet_version":2,"objective":Infinity}', "Infinity"),
    (b'[]', "object"),
    (b'\xff', "UTF-8"),
])
def test_packet_v2_rejects_invalid_json_and_version(tmp_path, capsys, contents, reason):
    make_fake_contracts(tmp_path)
    (tmp_path / "valid.md").write_text("Review this requirement", encoding="utf-8")
    packet = tmp_path / "packet.json"
    packet.write_bytes(contents)
    assert_spec_input_rejected(tmp_path, capsys, "--packet", str(packet), error=reason)


@pytest.mark.parametrize("kind", ["spec", "code"])
@pytest.mark.parametrize(("fields", "reason"), [
    (None, "--packet"),
    ({}, "documents"),
    ({"documents": []}, "documents"),
    ({"documents": [{"path": "valid.md", "role": "unknown"}]}, "role"),
    ({"documents": [{"path": "valid.md"}]}, "role"),
    ({"documents": [{"path": "valid.md", "role": "spec", "extra": 1}]}, "extra"),
    ({"documents": [{"path": "valid.md", "role": "spec", "sha256": "A" * 64}]}, "sha256"),
    ({"documents": [{"path": "valid.md", "role": "spec", "sha256": None}]}, "sha256"),
    ({"authority_paths": ["valid.md"]}, "role: decision"),
])
def test_packet_v2_requires_document_refs(tmp_path, capsys, kind, fields, reason):
    make_fake_contracts(tmp_path)
    (tmp_path / "valid.md").write_text("Review this requirement", encoding="utf-8")
    args = ["--kind", kind]
    if fields is not None:
        packet = tmp_path / "packet.json"
        packet.write_text(json.dumps({"packet_version": 2, **fields}), encoding="utf-8")
        args.extend(("--packet", str(packet)))
    assert_spec_input_rejected(tmp_path, capsys, *args, error=reason, with_spec=False)


@pytest.mark.parametrize(("scenario", "reason"), [
    ("missing-campaign", "--campaign"),
    ("empty-authorities", "authority_paths"),
    ("different-repository", "repository"),
    ("packet-documents", "documents"),
    ("packet-authorities", "authority_paths"),
    ("relative-object-path", "authority_paths"),
    ("parent-relative-path", "authority_paths"),
])
def test_quality_gate_uses_campaign_authorities(tmp_path, capsys, scenario, reason):
    make_fake_contracts(tmp_path)
    (tmp_path / "valid.md").write_text("Gate authority", encoding="utf-8")
    args = ["--kind", "quality-gate"]
    if scenario != "missing-campaign":
        authorities = {
            "empty-authorities": [],
            "relative-object-path": [{"path": "valid.md", "sha256": "a" * 64}],
            "parent-relative-path": ["../valid.md"],
        }.get(scenario, ["valid.md"])
        repository = tmp_path.parent if scenario == "different-repository" else tmp_path
        campaign = tmp_path / "campaign.json"
        campaign.write_text(json.dumps({"repository": str(repository), "authority_paths": authorities}), encoding="utf-8")
        args.extend(("--campaign", str(campaign)))
    if scenario.startswith("packet-"):
        key = "documents" if scenario == "packet-documents" else "authority_paths"
        packet = tmp_path / "packet.json"
        packet.write_text(json.dumps({"packet_version": 2, key: []}), encoding="utf-8")
        args.extend(("--packet", str(packet)))
    assert_spec_input_rejected(tmp_path, capsys, *args, error=reason, with_spec=False)


@pytest.mark.parametrize("kind", ["spec", "code"])
def test_packet_hash_mismatch_retains_exit_20(tmp_path, capsys, kind):
    make_fake_contracts(tmp_path)
    document = tmp_path / "requirement.md"
    document.write_text("R1", encoding="utf-8")
    packet = write_packet(tmp_path / "packet.json", {"path": document.name, "role": "spec", "sha256": "0" * 64})
    assert_spec_input_rejected(tmp_path, capsys, "--kind", kind, "--packet", str(packet), error="SHA-256 mismatch", code=20)


def commit_fixture(repo: Path, *paths: str) -> str:
    if not (repo / ".git").exists():
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    if paths:
        subprocess.run(["git", "add", "--", *paths], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false",
         "commit", "-qm", "fixture", "--allow-empty"], cwd=repo, check=True,
    )
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()


@pytest.mark.parametrize(("scenario", "code", "error"), [
    ("untracked", 20, "not a regular file at"),
    ("modified", 20, "working tree differs"),
    ("symlink", 20, "pin it by sha256"),
    ("missing", 64, "not a file"),
    ("directory", 64, "not a file"),
    ("absolute-unhashed", 64, "relative path"),
    ("noncanonical", 64, "relative path"),
    ("duplicate", 64, "duplicate"),
])
def test_document_binding_rejects_invalid_evidence(tmp_path, capsys, scenario, code, error):
    make_fake_contracts(tmp_path)
    document = tmp_path / "spec.md"
    document.write_text("Same canonical content\n" * 100, encoding="utf-8")
    alias = tmp_path / "alias.md"
    alias.symlink_to(document.name)
    head = commit_fixture(tmp_path, *(() if scenario == "untracked" else (document.name, alias.name)))
    if scenario == "modified":
        document.write_text("Edited", encoding="utf-8")
    if scenario in ("missing", "directory"):
        document.unlink()
    if scenario == "directory":
        document.mkdir()
    path = {"symlink": alias.name, "absolute-unhashed": str(document), "noncanonical": "./spec.md"}.get(
        scenario, document.name,
    )
    refs = [{"path": path, "role": "spec"}]
    if scenario == "duplicate":
        refs.append(content_ref(alias, "authority"))
    packet = write_packet(tmp_path / "packet.json", *refs)
    output = tmp_path.with_name(tmp_path.name + "-review") / "new-dir" / "result.json"
    assert_spec_input_rejected(
        tmp_path, capsys, "--packet", str(packet), "--expected-sha", head, "--output", str(output),
        error=error, code=code,
    )


@pytest.mark.parametrize("revision", ["previous-commit", "invalid-value"])
def test_expected_sha_rejects_stale_or_invalid_revision(tmp_path, capsys, revision):
    make_fake_contracts(tmp_path)
    previous = commit_fixture(tmp_path)
    head = commit_fixture(tmp_path)
    assert previous != head
    expected = previous if revision == "previous-commit" else revision
    assert_spec_input_rejected(
        tmp_path, capsys, "--expected-sha", expected, error=f"does not match HEAD {head}", code=20,
    )


def test_document_binding_accepts_committed_file_and_content_pinned_external_symlink(tmp_path, capsys):
    make_fake_contracts(tmp_path)
    committed = tmp_path / "empty.md"
    committed.touch()
    head = commit_fixture(tmp_path, committed.name)
    external = tmp_path.with_name(tmp_path.name + "-canonical.md")
    external.write_text("Externally pinned requirement", encoding="utf-8")
    alias = tmp_path / "linked.md"
    alias.symlink_to(external)
    packet = write_packet(
        tmp_path / "packet.json", {"path": committed.name, "role": "design"}, content_ref(alias, "requirement"),
    )
    assert run_mock_review(
        tmp_path, "--packet", str(packet), "--expected-sha", head[:12],
        "--provider", "anthropic", "--billing", "sub-only", "--model", "test",
    ) == 0, capsys.readouterr()
    result = json.loads(capsys.readouterr().out)
    meta = json.loads(Path(result["meta_path"]).read_text(encoding="utf-8"))
    assert meta["reviewed_sha"] == head
    assert [entry["bytes"] for entry in meta["spec_bindings"]] == [0, len(external.read_bytes())]
    committed_entry, external_entry = meta["spec_bindings"]
    assert committed_entry == {
        "role": "design", "path": committed.name, "real_path": str(committed.resolve()), "pin": "commit",
        "sha256": sha256(b"").hexdigest(), "git_blob": subprocess.check_output(
            ["git", "rev-parse", "HEAD:empty.md"], cwd=tmp_path, text=True,
        ).strip(), "bytes": 0, "encoding": "utf-8", "delivery": "inline", "snapshot_path": None,
    }
    assert external_entry["real_path"] == str(external.resolve()) and external_entry["pin"] == "sha256"
    assert external_entry["path"] == str(alias) and external_entry["git_blob"] is None
    assert "Externally pinned requirement" in (tmp_path / "calls.jsonl").read_text(encoding="utf-8")


def assert_binding_notice(prompt):
    for term in ("review-run が起動前に照合済み", "Git blob", "指定の SHA-256", "同じバイト列",
                 "再計算は不要", "計算できなくても照合失敗ではない", "repository", "branch",
                 "expected_sha", "worktree", "中止して報告"):
        assert term in prompt


@pytest.mark.parametrize("kind", ["code", "quality-gate"])
def test_notice_for_bound_inputs_of_other_reviews(tmp_path, capsys, kind):
    make_fake_contracts(tmp_path)
    assert run_mock_review(tmp_path, "--kind", kind, "--provider", "anthropic",
                           "--billing", "sub-only", "--model", "test") == 0, capsys.readouterr()
    assert_binding_notice(json.loads((tmp_path / "calls.jsonl").read_text())["prompt_full"])


@pytest.mark.parametrize("limit", ["1", "4"])
def test_document_notice_for_inline_or_snapshot(tmp_path, capsys, limit):
    make_fake_contracts(tmp_path)
    doc = tmp_path / "spec.md"
    doc.write_text("x" * 2048)
    packet = write_packet(tmp_path / "packet.json", content_ref(doc))
    assert run_mock_review(tmp_path, "--packet", str(packet), "--inline-limit-kb", limit,
                           "--provider", "anthropic", "--billing", "sub-only", "--model", "test") == 0
    prompt = json.loads((tmp_path / "calls.jsonl").read_text())["prompt_full"]
    assert (doc.read_text() in prompt) == (limit == "4")
    assert_binding_notice(prompt)


def test_delivery_preserves_inline_utf8_and_snapshots_binary(tmp_path, capsys):
    make_fake_contracts(tmp_path)
    text = tmp_path / "text.md"
    raw = b" lead \r\n`````\r\n  last \r\n"
    text.write_bytes(raw)
    binary = tmp_path / "binary.cue"
    binary.write_bytes(b"\x80\x00\xff\n")
    packet = write_packet(tmp_path / "packet.json", content_ref(text), content_ref(binary, "design"))
    assert run_mock_review(
        tmp_path, "--packet", str(packet), "--provider", "anthropic", "--billing", "sub-only", "--model", "test",
    ) == 0, capsys.readouterr()
    result = json.loads(capsys.readouterr().out)
    prompt = json.loads((tmp_path / "calls.jsonl").read_text(encoding="utf-8"))["prompt_full"]
    assert "``````\n" + raw.decode() + "\n``````" in prompt
    meta = json.loads(Path(result["meta_path"]).read_text(encoding="utf-8"))
    inline, snapshot = meta["spec_bindings"]
    assert inline["delivery"] == "inline"
    assert snapshot["delivery"] == "snapshot"
    snapshot_path = Path(snapshot["snapshot_path"])
    assert snapshot_path.read_bytes() == binary.read_bytes()
    assert str(snapshot_path) in prompt


def test_delivery_uses_original_inputs_after_provider_fallback(tmp_path, capsys):
    contracts = make_fake_contracts(tmp_path)
    (contracts / "perspectives").mkdir()
    (contracts / "perspectives" / "initial.md").write_text("First perspective", encoding="utf-8")
    (contracts / "perspectives" / "edited.md").write_text("Different perspective", encoding="utf-8")
    make_mock_codex(tmp_path)
    document = tmp_path / "spec.md"
    document.write_text("Original specification\n", encoding="utf-8")
    campaign_obj = {
        "repository": str(tmp_path), "active_perspectives": ["initial"],
        "authority_paths": [{"path": str(document), "sha256": sha256(document.read_bytes()).hexdigest()}],
    }
    campaign = tmp_path / "campaign.json"
    original_campaign = "\n" + json.dumps(campaign_obj, indent=2) + "\n "
    campaign.write_text(original_campaign, encoding="utf-8")
    packet = tmp_path / "packet.json"
    original_packet = ' \n{"packet_version": 2, "objective": "Original objective"}\n '
    packet.write_text(original_packet, encoding="utf-8")
    (tmp_path / "mode.txt").write_text("mutate-before-fallback", encoding="utf-8")
    (tmp_path / "mutations.json").write_text(json.dumps({
        str(document): "Changed specification",
        str(packet): '{"packet_version": 2, "objective": "Changed objective"}',
        str(campaign): json.dumps({**campaign_obj, "active_perspectives": ["edited"]}),
    }), encoding="utf-8")
    assert run_mock_review(
        tmp_path, "--kind", "quality-gate", "--packet", str(packet), "--campaign", str(campaign),
        "--billing", "sub-only", "--model", "test",
    ) == 0, capsys.readouterr()
    result = json.loads(capsys.readouterr().out)
    calls = codex_calls(tmp_path)
    assert result["provider"] == "openai" and len(calls) == 1
    prompt = calls[0]["prompt_full"]
    assert original_packet in prompt and original_campaign in prompt
    assert "Original specification\n" in prompt and "First perspective" in prompt
    for changed in ("Changed objective", "Changed specification", "Different perspective"):
        assert changed not in prompt
    meta = json.loads(Path(result["meta_path"]).read_text(encoding="utf-8"))
    assert meta["spec_bindings"][0]["sha256"] == sha256(b"Original specification\n").hexdigest()
    assert meta["spec_binding_source"] == {
        "type": "campaign", "path": str(campaign.resolve()), "sha256": sha256(original_campaign.encode()).hexdigest(),
    }


def test_binding_meta_hashes_document_content_as_an_unordered_set(tmp_path, capsys):
    make_fake_contracts(tmp_path)
    document_contents = (b"One", b"Two", b"One")
    refs = []
    for idx, contents in enumerate(document_contents):
        document = tmp_path / f"spec-{idx}.md"
        document.write_bytes(contents)
        refs.append(content_ref(document))
    digests = {sha256(b"One").hexdigest(), sha256(b"Two").hexdigest()}
    expected = sha256(("\n".join(sorted(digests)) + "\n").encode("ascii")).hexdigest()
    for ordering in (refs, refs[::-1]):
        packet = write_packet(tmp_path / "set.json", *ordering)
        assert run_mock_review(
            tmp_path, "--packet", str(packet), "--provider", "anthropic", "--billing", "sub-only", "--model", "test",
        ) == 0, capsys.readouterr()
        summary = json.loads(capsys.readouterr().out)
        meta_path = Path(summary["meta_path"])
        meta = json.loads(meta_path.read_bytes())
        assert meta["spec_binding_version"] == 2
        assert meta["spec_binding_source"] == {
            "type": "packet", "path": str(packet.resolve()), "sha256": sha256(packet.read_bytes()).hexdigest(),
        }
        assert meta["spec_set_sha256"] == expected and "spec_scope" not in meta
        assert [item["path"] for item in meta["spec_bindings"]] == [ref["path"] for ref in ordering]
        assert meta_path.with_name("latest.meta.json").read_bytes() == meta_path.read_bytes()


@pytest.mark.parametrize(("previous_version", "validation_code", "stale"), [
    (2, 0, False), (2, 10, True), (1, 0, False), (2, 20, False), (2, None, False),
])
def test_resume_binding_uses_only_accepted_v2_evidence(tmp_path, capsys, previous_version, validation_code, stale):
    make_fake_contracts(tmp_path)
    docs = {name: tmp_path / f"{name}.md" for name in ("same", "change", "drop", "add", "role")}
    for name, document in docs.items():
        document.write_text(f"Original body for {name}", encoding="utf-8")
    prior_refs = [content_ref(docs[name]) for name in ("same", "change", "drop", "role")]
    review_dir = tmp_path.with_name(tmp_path.name + "-review")
    review_dir.mkdir()
    previous = {
        "round": 1, "kind": "spec", "provider": "anthropic", "billing_tier": "subscription",
        "session_id": "accepted-test-session", "spec_binding_version": previous_version,
        "validation_exit_code": validation_code, "spec_bindings": prior_refs,
    }
    (review_dir / "latest.meta.json").write_text(json.dumps(previous), encoding="utf-8")
    docs["change"].write_text("Updated body for change", encoding="utf-8")
    docs["drop"].unlink()
    packet = write_packet(
        tmp_path / "packet.json", *(content_ref(docs[name]) for name in ("same", "change", "add")),
        content_ref(docs["role"], "design"),
    )
    if stale:
        (tmp_path / "mode.txt").write_text("resume-stale", encoding="utf-8")
    assert run_mock_review(
        tmp_path, "--packet", str(packet), "--provider", "anthropic", "--billing", "sub-only", "--model", "test", "--resume",
    ) == 0, capsys.readouterr()
    capsys.readouterr()
    calls = [json.loads(line) for line in (tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    assert calls[0]["resume"] == "accepted-test-session"
    assert_claude_limits(calls[0])
    prompt = calls[0]["prompt_full"]
    assert "Updated body for change" in prompt and "Original body for add" in prompt and "Original body for role" in prompt
    if previous_version == 2 and validation_code in (0, 10):
        assert_binding_notice(prompt)
        assert "Original body for same" not in prompt
        assert f"前回から変更なし（sha256={prior_refs[0]['sha256']}、本文を省略）" in prompt
        removed = prompt.split("### 現在の根拠ではない文書", 1)[1]
        assert str(docs["drop"]) in removed and str(docs["role"]) in removed
    else:
        assert "Original body for same" in prompt and "前回から変更なし" not in prompt
    assert "Original body for drop" not in prompt
    if stale:
        assert len(calls) == 2 and calls[1]["resume"] is None
        assert "Original body for same" in calls[1]["prompt_full"]
        assert "前回から変更なし" not in calls[1]["prompt_full"]


def test_delivery_keeps_previous_round_snapshot(tmp_path, capsys):
    make_fake_contracts(tmp_path)
    document = tmp_path / "spec.md"
    results = []
    for contents in (b"original\n" * 200, b"updated\n" * 200):
        document.write_bytes(contents)
        packet = write_packet(tmp_path / "packet.json", content_ref(document))
        assert run_mock_review(
            tmp_path, "--packet", str(packet), "--provider", "anthropic", "--billing", "sub-only",
            "--model", "test", "--inline-limit-kb", "1",
        ) == 0, capsys.readouterr()
        summary = json.loads(capsys.readouterr().out)
        meta = json.loads(Path(summary["meta_path"]).read_text(encoding="utf-8"))
        snapshot = Path(meta["spec_bindings"][0]["snapshot_path"])
        assert snapshot.read_bytes() == contents
        assert snapshot.parent.name.startswith(f"round-{summary['round']}-")
        results.append((snapshot, snapshot.stat().st_mtime_ns))
    first, first_mtime = results[0]
    second, _ = results[1]
    assert first.parent != second.parent
    assert first.read_bytes() == b"original\n" * 200
    assert first.stat().st_mtime_ns == first_mtime


def test_delivery_failure_cleans_partial_snapshot(tmp_path, capsys, monkeypatch):
    make_fake_contracts(tmp_path)
    documents = [tmp_path / "one.md", tmp_path / "two.md"]
    for document in documents:
        document.write_bytes(b"text\n" * 300)
    packet = write_packet(tmp_path / "packet.json", *(content_ref(doc) for doc in documents))
    open_path = Path.open

    def fail_second_snapshot(path, *args, **kwargs):
        if path.name == "02-spec-two.md":
            raise OSError("test snapshot write failure")
        return open_path(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_second_snapshot)
    assert_spec_input_rejected(tmp_path, capsys, "--packet", str(packet), error="test snapshot write failure", code=20)


def make_mock_spec_dock(tmp_path, payload):
    tmp_path.mkdir(exist_ok=True)
    script = tmp_path / "spec-dock"
    script.write_text(
        f"""#!/usr/bin/env python3
import json, sys
from pathlib import Path
with Path(__file__).with_suffix('.jsonl').open('a', encoding='utf-8') as log:
    log.write(json.dumps(sys.argv[1:]) + '\\n')
print(json.dumps({payload!r}))
""", encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


@pytest.mark.parametrize("retired", [
    ("--spec-scope", "iss-00123"), ("--spec-dir", "spec"), ("--authority", "decision.md"),
    ("--no-auto-spec",), ("--spec-dock-cmd", "spec-dock"), ("--spec-scope=",),
])
def test_retired_spec_flags_report_migration_before_config(tmp_path, capsys, monkeypatch, retired):
    mock = make_mock_spec_dock(tmp_path, {})
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    (tmp_path / "config.toml").write_text("invalid TOML", encoding="utf-8")
    flag = retired[0].removesuffix("=")
    assert_spec_input_rejected(tmp_path, capsys, *retired, error=f"{flag} was removed in 0.2.0", with_spec=False)
    assert not mock.with_suffix(".jsonl").exists()


def test_packet_does_not_discover_spec_dock(tmp_path, capsys, monkeypatch):
    make_fake_contracts(tmp_path)
    spec_dock = tmp_path / "spec-dock"
    spec_dock.mkdir()
    (spec_dock / "requirement.md").write_text("Do not use this active scope", encoding="utf-8")
    mock = make_mock_spec_dock(tmp_path / "bin", {"data": {"path": str(spec_dock)}})
    monkeypatch.setenv("PATH", str(mock.parent) + os.pathsep + os.environ["PATH"])
    explicit = tmp_path / "explicit.md"
    explicit.write_text("Use this pinned text", encoding="utf-8")
    packet = write_packet(tmp_path / "packet.json", content_ref(explicit))
    assert run_mock_review(
        tmp_path, "--packet", str(packet), "--provider", "anthropic", "--billing", "sub-only", "--model", "test",
    ) == 0, capsys.readouterr()
    assert not mock.with_suffix(".jsonl").exists()
    prompt = json.loads((tmp_path / "calls.jsonl").read_text(encoding="utf-8"))["prompt_full"]
    assert "Use this pinned text" in prompt
    assert "Do not use this active scope" not in prompt


@pytest.mark.parametrize(("source", "review_args", "include_note"), [
    ("auto", ("--with-prior",), True),
    ("auto", ("--resume",), True),
    ("auto", ("--resume", "--no-response-note"), False),
    ("auto", (), False),
    ("explicit", ("--with-prior",), True),
])
def test_response_note_prompt_and_metadata(tmp_path, capsys, source, review_args, include_note):
    make_fake_contracts(tmp_path)
    args = ("--provider", "anthropic", "--billing", "sub-only", "--model", "test")
    assert run_mock_review(tmp_path, *args) == 0, capsys.readouterr()
    first = json.loads(capsys.readouterr().out)
    review_dir = Path(first["meta_path"]).parent
    note_path = review_dir / "review-response.md"
    note_path.write_bytes(b"Automatic author note.\r\n")
    if source == "explicit":
        note_path = tmp_path / "answer.md"
        note_path.write_bytes(b"Explicit author note.\r\n")
        args += ("--response-note", str(note_path))
    assert run_mock_review(tmp_path, *args, *review_args) == 0, capsys.readouterr()
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    meta = json.loads(Path(result["meta_path"]).read_text(encoding="utf-8"))
    latest = json.loads((review_dir / "latest.meta.json").read_text(encoding="utf-8"))
    calls = (tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()
    prompt = json.loads(calls[-1])["prompt_full"]
    if include_note:
        assert captured.err.splitlines() == [f"review-run: response note included ({source}): {note_path}"]
        assert note_path.read_text(encoding="utf-8") in prompt
        assert meta["response_note"] == {
            "source": source, "path": str(note_path), "sha256": sha256(note_path.read_bytes()).hexdigest(),
        }
        if source == "explicit":
            assert "Automatic author note." not in prompt
    else:
        assert "response note included" not in captured.err
        assert "Automatic author note." not in prompt
        assert meta["response_note"] is None
    assert latest["response_note"] == meta["response_note"]


def test_response_note_options_are_mutually_exclusive(capsys):
    with pytest.raises(SystemExit) as error:
        main(["run", "--kind", "spec", "--response-note", "answer.md", "--no-response-note"])
    assert error.value.code == 2
    assert "not allowed with argument --response-note" in capsys.readouterr().err


def test_release_version_matches_package_metadata(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out.strip() == "review-run 0.8.16"
    metadata = tomllib.loads((SRC_DIR.parent / "pyproject.toml").read_text(encoding="utf-8"))
    assert metadata["project"]["version"] == "0.8.16"
    assert "SpecDock" not in metadata["project"]["description"]


def test_release_help_explains_spec_inputs_and_outputs(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["run", "--help"])
    assert exit_info.value.code == 0
    help_text = " ".join(capsys.readouterr().out.split())
    for flag in ("--spec-scope", "--spec-dir", "--authority", "--no-auto-spec", "--spec-dock-cmd"):
        assert flag not in help_text
    for text in ("packet_version 2", "authority_paths", "review-run pin",
                 "exit 64", "--no-response-note", "round-<n>.check.json", "original contract"):
        assert text in help_text


def test_release_with_prior_help_names_only_what_it_passes(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["run", "--help"])
    assert exit_info.value.code == 0
    help_text = " ".join(capsys.readouterr().out.split())
    assert "obligations" not in help_text.replace("prior obligations", "")
    for text in ("--with-prior", "prior P0/P1 findings", "prior obligations", "every route"):
        assert text in help_text
    readme = (SRC_DIR.parent / "README.md").read_text(encoding="utf-8")
    for text in ("## quality-gate の前回の義務", "`--kind prior-obligations`", "`prior_obligation_dispositions`",
                 "`prior_obligations`", "`--resume <session_id>`", "`validation_exit_code`",
                 "src/review_run/prompts/prior-obligations.md"):
        assert text in readme
    assert "next_obligations" not in readme


def test_release_help_explains_pi_api_backend(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["run", "--help"])
    assert exit_info.value.code == 0
    help_text = " ".join(capsys.readouterr().out.split())
    for text in ("api_backend", "--pi-cmd", "git_readonly", "Git 2.45", "credit_balance_exhausted", "attempts"):
        assert text in help_text
    for text in ("circuit_recheck_hours", "api_error", "api_credit_fallback", "anthropic_thinking.ts", "last_api_credit",
                 "output JSON Schema"):
        assert text in help_text
    assert "monthly" not in help_text
    example = tomllib.loads((SRC_DIR.parent / "config.example.toml").read_text(encoding="utf-8"))
    assert example["providers"]["openai"]["api_backend"] == "pi"
    assert example["defaults"]["circuit_recheck_hours"] == 6
    readme = (SRC_DIR.parent / "README.md").read_text(encoding="utf-8")
    for text in ("reached its configured spend limit", "reached your specified workspace api usage limits",
                 "`api_error`", "`circuit_recheck_hours`", "`next_check_at`", "`tripped_at`", "`api_credit_fallback`",
                 "`last_api_credit`", "`<url>`", "anthropic_thinking.ts", "`REVIEW_RUN_PI_EFFORT`",
                 "## 出力の JSON Schema"):
        assert text in readme
    assert "月次" not in readme and "月が替わるまで" not in readme


def test_release_readme_explains_spec_inputs_and_outputs():
    readme = (SRC_DIR.parent / "README.md").read_text(encoding="utf-8")
    for text in ('"packet_version": 2', "review-run pin", "`authority_paths`", "## 終了コード", "`validated: false`",
                 "`round-<n>.json`", "`round-<n>.meta.json`", "`round-<n>.check.json`", "`--no-response-note`"):
        assert text in readme
    header = "## 0.1.x からの移行"
    assert header in readme
    migration = readme.split(header, 1)[1].split("\n## ", 1)[0]
    for retired in ("--spec-scope", "--spec-dir", "--authority", "--no-auto-spec", "--spec-dock-cmd"):
        assert f"`{retired}`" in migration
        assert retired not in readme.replace(migration, "")


def test_end_to_end_flows() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        repo = tmp / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True)
        (repo / "a.txt").write_text("hello\n", encoding="utf-8")
        subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)

        spec_dir = tmp / "spec"
        spec_dir.mkdir()
        requirement = spec_dir / "requirement.md"
        requirement.write_text("# Requirements\n", encoding="utf-8")
        packet = write_packet(tmp / "packet.json", content_ref(requirement, "requirement"))
        cdir = make_fake_contracts(tmp)
        mode_file = tmp / "mode.txt"
        log_file = tmp / "calls.jsonl"
        mock_claude = make_mock_claude(tmp, mode_file, log_file)
        state_dir = tmp / "state"

        old_env = os.environ.copy()
        try:
            os.environ["REVIEW_RUN_STATE_DIR"] = str(state_dir)
            config = tmp / "config.toml"
            config.write_text('[providers.anthropic]\nmodel = "test-claude"\n', encoding="utf-8")
            os.environ["REVIEW_RUN_CONFIG"] = str(config)
            os.environ["REVIEW_RUN_ENV_FILE"] = str(tmp / "nonexistent.env")
            os.environ["REVIEW_RUN_ANTHROPIC_API_KEY"] = "sk-ant-test-dummy"
            os.environ.pop("REVIEW_RUN_OPENAI_API_KEY", None)

            # 1. Round 1: API credit isolated mode + safe .workbench creation
            mode_file.write_text("ok", encoding="utf-8")
            rc = main([
                "run", "--kind", "spec", "--repo", str(repo), "--slug", "demo", "--packet", str(packet),
                "--provider", "anthropic", "--contract-dir", str(cdir),
                "--claude-cmd", str(mock_claude),
            ])
            assert rc == 0, rc
            wb_dir = repo / ".workbench" / "spec-review" / "demo"
            assert (wb_dir / "round-1.json").is_file()
            assert (wb_dir / "round-1.meta.json").is_file()
            assert (wb_dir / "round-1.check.json").is_file()
            assert (wb_dir / "latest.meta.json").is_file()
            # Ensure git status stayed clean!
            st = subprocess.run(["git", "status", "--short"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()
            assert st == "", f"git status must stay clean, got: {st}"

            calls = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
            assert len(calls) == 1
            assert calls[0]["has_api_key"] is True and calls[0]["bare"] is False
            assert "共通レビュー規約" in calls[0]["prompt_head"], calls[0]["prompt_head"]
            assert ".review-home/anthropic" in (calls[0]["config_dir"] or "")
            assert calls[0]["resume"] is None

            # 2. Round 2 with bare --resume -> resumes latest.meta.json!
            rc = main([
                "run", "--kind", "spec", "--repo", str(repo), "--slug", "demo", "--packet", str(packet),
                "--provider", "anthropic", "--contract-dir", str(cdir),
                "--claude-cmd", str(mock_claude), "--resume",
            ])
            assert rc == 0, rc
            assert (wb_dir / "round-2.json").is_file()
            calls = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
            assert len(calls) == 2
            assert calls[1]["disable_memory"] == "1"
            assert calls[1]["resume"] == "sess-anthropic-001", calls[1]
            assert "再レビュー指示" in calls[1]["prompt_head"], calls[1]["prompt_head"]
            meta2 = json.loads((wb_dir / "round-2.meta.json").read_text(encoding="utf-8"))
            assert meta2["resumed"] is True and meta2["billing_tier"] == "api_credit"

            # 3. Round 3 WITHOUT --resume (default) -> FRESH session (no resume)!
            rc = main([
                "run", "--kind", "spec", "--repo", str(repo), "--slug", "demo", "--packet", str(packet),
                "--provider", "anthropic", "--contract-dir", str(cdir),
                "--claude-cmd", str(mock_claude), "--with-prior",
            ])
            assert rc == 0, rc
            calls = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
            assert len(calls) == 3
            assert calls[2]["resume"] is None

            # 3b. Explicit --resume <session_id> -> resumes that exact ID!
            rc = main([
                "run", "--kind", "spec", "--repo", str(repo), "--slug", "demo", "--packet", str(packet),
                "--provider", "anthropic", "--contract-dir", str(cdir),
                "--claude-cmd", str(mock_claude), "--resume", "sess-explicit-999",
            ])
            assert rc == 0, rc
            calls = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
            assert calls[-1]["resume"] == "sess-explicit-999", calls[-1]

            # 4. Round 5: API quota exhausted -> trips circuit breaker + auto-falls back to subscription!
            mode_file.write_text("quota_fail_api", encoding="utf-8")
            rc = main([
                "run", "--kind", "spec", "--repo", str(repo), "--slug", "demo", "--packet", str(packet),
                "--provider", "anthropic", "--contract-dir", str(cdir),
                "--claude-cmd", str(mock_claude),
            ])
            assert rc == 0, rc
            meta5 = json.loads((wb_dir / "round-5.meta.json").read_text(encoding="utf-8"))
            assert meta5["billing_tier"] == "subscription", meta5
            calls = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
            assert calls[-1]["has_api_key"] is False and calls[-1]["bare"] is False

            # 5. Round 6 with --resume: Circuit breaker is OPEN -> skips API immediately (1 call only, straight to subscription + resumes!)
            prev_call_count = len(calls)
            rc = main([
                "run", "--kind", "spec", "--repo", str(repo), "--slug", "demo", "--packet", str(packet),
                "--provider", "anthropic", "--contract-dir", str(cdir),
                "--claude-cmd", str(mock_claude), "--resume",
            ])
            assert rc == 0, rc
            calls = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
            assert len(calls) == prev_call_count + 1, "circuit breaker should skip API call"
            assert calls[-1]["has_api_key"] is False and calls[-1]["resume"] == "sess-anthropic-001"

            # 6. reset-circuit clears circuit breaker
            rc = main(["reset-circuit", "--provider", "anthropic"])
            assert rc == 0
        finally:
            os.environ.clear()
            os.environ.update(old_env)

    print("PASS: review-run unit tests")


def test_packet_v2_and_hybrid_delivery(capsys) -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        repo = tmp / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True)
        (repo / "a.txt").write_text("hello\n", encoding="utf-8")
        subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)

        # Simulate external SpecDock canonical dir linked via spec-dock/
        ext_spec = tmp / "canonical" / "iss-00123"
        ext_spec.mkdir(parents=True)
        (ext_spec / "requirement.cue").write_text('package spec\nR1: "要件1"\n', encoding="utf-8")
        (ext_spec / "design.cue").write_text('package spec\nD1: "設計1"\n', encoding="utf-8")
        (ext_spec / "plan.cue").write_text('package spec\nS1: "手順1"\n', encoding="utf-8")
        (repo / "spec-dock").mkdir()

        def packet_args():
            packet = write_packet(
                tmp / "packet.json",
                *(content_ref(ext_spec / f"{role}.cue", role) for role in ("requirement", "design", "plan")),
            )
            return ("--packet", str(packet))

        cdir = make_fake_contracts(tmp)
        mode_file = tmp / "mode.txt"
        mode_file.write_text("ok", encoding="utf-8")
        log_file = tmp / "calls.jsonl"
        mock_claude = make_mock_claude(tmp, mode_file, log_file)
        state_dir = tmp / "state"

        old_env = os.environ.copy()
        try:
            os.environ["REVIEW_RUN_STATE_DIR"] = str(state_dir)
            cfg_file = tmp / "config.toml"
            env_file = tmp / ".env"
            cfg_file.write_text(
                '[auth]\nanthropic_key_env = "CUSTOM_TEST_ANTHROPIC_KEY"\n'
                '[providers.anthropic]\nmodel = "test-claude"\n',
                encoding="utf-8",
            )
            env_file.write_text('CUSTOM_TEST_ANTHROPIC_KEY="sk-ant-from-dotenv"\n', encoding="utf-8")
            os.environ["REVIEW_RUN_CONFIG"] = str(cfg_file)
            os.environ["REVIEW_RUN_ENV_FILE"] = str(env_file)
            os.environ.pop("CUSTOM_TEST_ANTHROPIC_KEY", None)

            # 1. Inline the documents listed in the packet.
            rc = main([
                "run", "--kind", "code", "--repo", str(repo), "--slug", "sd-demo",
                "--provider", "anthropic", "--contract-dir", str(cdir),
                "--claude-cmd", str(mock_claude), *packet_args(),
            ])
            assert rc == 0, capsys.readouterr()
            wb_dir = repo / ".workbench" / "code-review" / "sd-demo"
            meta1 = json.loads((wb_dir / "round-1.meta.json").read_text(encoding="utf-8"))
            assert len(meta1["spec_bindings"]) == 3
            assert all(b["delivery"] == "inline" and len(b["sha256"]) == 64 for b in meta1["spec_bindings"])
            calls = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
            assert 'R1: "要件1"' in calls[0]["prompt_full"]
            assert 'S1: "手順1"' in calls[0]["prompt_full"]

            # 2. Modify only plan.cue, run --resume -> unchanged files omitted, changed plan.cue re-inlined!
            (ext_spec / "plan.cue").write_text('package spec\nS1: "手順1-更新"\n', encoding="utf-8")
            rc = main([
                "run", "--kind", "code", "--repo", str(repo), "--slug", "sd-demo",
                "--provider", "anthropic", "--contract-dir", str(cdir),
                "--claude-cmd", str(mock_claude), *packet_args(), "--resume",
            ])
            assert rc == 0, capsys.readouterr()
            calls = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
            assert "前回から変更なし" in calls[1]["prompt_full"]
            assert 'R1: "要件1"' not in calls[1]["prompt_full"]
            assert 'S1: "手順1-更新"' in calls[1]["prompt_full"]

            # 3. Exceed inline limit (--inline-limit-kb 1) -> switches to .workbench/.../spec-snapshot/!
            (ext_spec / "design.cue").write_text("X" * 3000, encoding="utf-8")
            rc = main([
                "run", "--kind", "code", "--repo", str(repo), "--slug", "sd-demo",
                "--provider", "anthropic", "--contract-dir", str(cdir),
                "--claude-cmd", str(mock_claude), *packet_args(),
                "--inline-limit-kb", "1",
            ])
            assert rc == 0, capsys.readouterr()
            meta3 = json.loads((wb_dir / "round-3.meta.json").read_text(encoding="utf-8"))
            assert all(b["delivery"] == "snapshot" and Path(b["snapshot_path"]).is_file() for b in meta3["spec_bindings"])
        finally:
            os.environ.clear()
            os.environ.update(old_env)
