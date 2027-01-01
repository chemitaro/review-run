"""Pi integration through the public review-run CLI and a local substitute for Pi."""

import json
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from review_run.cli import main
from test_review_run import codex_calls, commit_fixture, make_fake_contracts, make_mock_codex, run_mock_review


TEST_API_KEY = "sk-test-pi-key"


def make_mock_pi(root: Path) -> Path:
    script = root / "mock-pi"
    script.write_text(
        '''#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

root = Path(__file__).parent
args = sys.argv[1:]
provider = args[args.index("--provider") + 1]
model = args[args.index("--model") + 1]
agent = Path(os.environ["PI_CODING_AGENT_DIR"])
prompt = sys.stdin.read()
record = {
    "args": args,
    "prompt_head": prompt[:200],
    "prompt_full": prompt,
    "cwd": str(Path.cwd()),
    "workspace_contents": sorted(p.name for p in Path.cwd().iterdir()),
    "agent_dir": str(agent),
    "agent_contents": sorted(p.name for p in agent.iterdir()),
    "repo_root": os.environ["REVIEW_RUN_PI_REPO_ROOT"],
    "env_names": sorted(os.environ),
    "api_key_matches": os.environ.get(provider.upper() + "_API_KEY") == "sk-test-pi-key",
    "pi_effort": os.environ.get("REVIEW_RUN_PI_EFFORT"),
}
with (root / "pi-calls.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps(record) + "\\n")

mode_file = root / "pi-mode.txt"
mode = mode_file.read_text(encoding="utf-8") if mode_file.exists() else "ok"
header = {"type": "session", "id": "fixture-pi-session", "cwd": str(Path.cwd())}
if mode == "save-session":
    session_dir = Path(args[args.index("--session-dir") + 1]) / "nested"
    session_dir.mkdir(exist_ok=True)
    (session_dir / "review.jsonl").write_text(json.dumps(header) + "\\n", encoding="utf-8")
if mode == "reject-resume" and "--session" in args:
    sys.exit(1)
if mode == "mutate-worktree":
    tracked = Path(os.environ["REVIEW_RUN_PI_REPO_ROOT"]) / "tracked.txt"
    tracked.write_text("changed during Pi review", encoding="utf-8")
print(json.dumps(header))
message = {"role": "assistant", "provider": provider, "model": model, "stopReason": "stop",
           "content": [{"type": "text", "text": '{"verdict":"pass","findings":[]}'}]}
if mode == "complete":
    print("raw stdout fixture")
    print("[]")
    for role in ("user", "toolResult"):
        print(json.dumps({"type": "message_end", "message": {"role": role, "content": "credit_balance_exhausted"}}))
    first = {**message, "usage": {"input": 2, "output": 3, "cacheRead": 7, "cost": {"total": 0.125}}}
    last = {**message, "content": [], "usage": {"input": 8, "output": 9, "cacheWrite": 4, "cost": {"total": 0.25}}}
    for output in (first, last):
        print(json.dumps({"type": "message_end", "message": output}))
    print(json.dumps({"type": "agent_end", "messages": [first, {**last, "content": message["content"]}]}))
    sys.exit(0)
if mode == "nonzero":
    print("raw stdout fixture credit_balance_exhausted")
    print("fixture failure " + os.environ[provider.upper() + "_API_KEY"], file=sys.stderr)
    sys.exit(4)
if mode == "quota-stderr":
    print("Error: 429 credit_balance_exhausted", file=sys.stderr)
    sys.exit(1)
if mode in ("quota-assistant", "quota-code-omitted"):
    quota = "429 You have exhausted your credit balance"
    if mode == "quota-assistant":
        quota += " (credit_balance_exhausted)"
    message.update(stopReason="error", errorMessage=quota, content=[])
if mode == "spend-limit":
    message.update(stopReason="error", content=[], errorMessage=(
        "Your API key has reached its configured spend limit. "
        "Update your limit at https://platform.example.invalid/settings/org-fixture/limits"))
if mode == "stderr-quota-error":
    print("Warning: credit balance is too low", file=sys.stderr)
    message.update(stopReason="error", content=[], errorMessage="500 internal error")
if mode == "no-assistant":
    sys.exit(0)
if mode in ("error", "aborted"):
    message.update(stopReason=mode, errorMessage="500 internal error")
if mode == "wrong-model":
    message["model"] = "other-model"
if mode == "wrong-provider":
    message["provider"] = "anthropic"
if mode == "no-json":
    message["content"] = [{"type": "text", "text": "raw stdout fixture"}]
print(json.dumps({"type": "message_end", "message": message}))
''',
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


def prepare_pi(root: Path, monkeypatch, provider: str = "openai") -> Path:
    make_fake_contracts(root)
    make_mock_codex(root)
    (root / "config.toml").write_text(
        f'[defaults]\nprovider = "{provider}"\n'
        '[auth]\nopenai_key_env = "TEST_OPENAI_CREDIT"\nanthropic_key_env = "TEST_ANTHROPIC_CREDIT"\n'
        f'[providers.{provider}]\nmodel = "fixture-model"\neffort = "high"\napi_backend = "pi"\n',
        encoding="utf-8",
    )
    (root / ".env").write_text("", encoding="utf-8")
    monkeypatch.setenv("REVIEW_RUN_STATE_DIR", str(root / "state"))
    monkeypatch.setenv(f"TEST_{provider.upper()}_CREDIT", TEST_API_KEY)
    return make_mock_pi(root)


def pi_calls(root: Path) -> list[dict]:
    return [json.loads(line) for line in (root / "pi-calls.jsonl").read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize(("provider", "official"), [("openai", "codex"), ("anthropic", "claude")])
def test_pi_launch_isolates_workspace_tools_and_credentials(tmp_path, monkeypatch, capsys, provider, official):
    pi = prepare_pi(tmp_path, monkeypatch, provider)
    for name in (
        "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CODEX_API_KEY", "ANTHROPIC_OAUTH_TOKEN",
        "PI_CODING_AGENT_DIR", "PI_FIXTURE",
    ):
        monkeypatch.setenv(name, "ambient-fixture")
    other_provider = "anthropic" if provider == "openai" else "openai"
    monkeypatch.setenv(f"TEST_{other_provider.upper()}_CREDIT", "other-fake-key")
    settings = tmp_path / ".pi" / "settings.json"
    settings.parent.mkdir()
    settings.write_text('{"packages":["fixture-package"],"npmCommand":["fixture-command"]}', encoding="utf-8")
    commit_fixture(tmp_path, ".pi/settings.json")

    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert (summary["backend"], summary["billing_tier"]) == ("pi", "api_credit")
    call, = pi_calls(tmp_path)
    review_dir = Path(summary["meta_path"]).parent
    home = review_dir / ".review-home" / f"pi-{provider}"
    args = call["args"]
    assert args == [
        "-p", "--mode", "json", "--provider", provider, "--model", "fixture-model", "--thinking", "high",
        "--tools", "read,grep,find,ls,git_readonly", "--no-extensions", "-e", args[13], "-e", args[15],
        "--no-skills", "--no-prompt-templates", "--no-themes", "--no-context-files", "--offline",
        "--session-dir", str(home / "sessions"), "--append-system-prompt", args[-1],
    ]
    extensions = [Path(args[13]), Path(args[15])]
    assert [extension.name for extension in extensions] == ["readonly_git.ts", "anthropic_thinking.ts"]
    assert all(extension.is_absolute() and extension.is_file() for extension in extensions)
    assert call["pi_effort"] == "high"
    assert str(tmp_path) in args[-1] and "git_readonly" in args[-1]
    assert call["prompt_head"] and call["api_key_matches"]
    assert Path(call["cwd"]) == home / "workspace"
    assert call["repo_root"] == str(tmp_path)
    assert call["workspace_contents"] == call["agent_contents"] == []
    assert not Path(call["agent_dir"]).exists()
    assert {name for name in call["env_names"] if name.startswith("PI_")} == {
        "PI_CODING_AGENT_DIR", "PI_OFFLINE", "PI_SKIP_VERSION_CHECK", "PI_TELEMETRY",
    }
    assert set(call["env_names"]).isdisjoint({
        other_provider.upper() + "_API_KEY", "CODEX_API_KEY", "TEST_OPENAI_CREDIT", "TEST_ANTHROPIC_CREDIT",
        "ANTHROPIC_OAUTH_TOKEN",
    })
    assert TEST_API_KEY not in json.dumps(call) + captured.out + captured.err

    assert run_mock_review(tmp_path, "--pi-cmd", str(pi), "--billing", "sub-only") == 0
    summary = json.loads(capsys.readouterr().out)
    assert (summary["backend"], summary["billing_tier"]) == (official, "subscription")
    assert pi_calls(tmp_path) == [call]


def test_pi_launch_rejects_a_nonempty_workspace(tmp_path, monkeypatch, capsys):
    pi = prepare_pi(tmp_path, monkeypatch)
    review_dir = tmp_path.with_name(tmp_path.name + "-review")
    settings = review_dir / ".review-home" / "pi-openai" / "workspace" / ".pi" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{"npmCommand":["fixture-command"]}', encoding="utf-8")

    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["backend"] == "codex"
    assert summary["attempts"][0]["reason_code"] == "unsafe_pi_workspace"
    assert not (tmp_path / "pi-calls.jsonl").exists()


def test_pi_output_uses_last_assistant_result_and_totals_usage(tmp_path, monkeypatch, capsys):
    pi = prepare_pi(tmp_path, monkeypatch)
    (tmp_path / "pi-mode.txt").write_text("complete", encoding="utf-8")

    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    meta_path = Path(summary["meta_path"])
    assert summary["backend"] == "pi"
    assert summary["validated"] and Path(summary["check_path"]).is_file()
    assert json.loads(Path(summary["output_path"]).read_text()) == {"verdict": "pass", "findings": []}
    meta = json.loads(meta_path.read_text())
    assert meta["session_id"] == "fixture-pi-session"
    assert meta["usage"] == {
        "input_tokens": 10, "output_tokens": 12, "cache_read_tokens": 7, "cache_write_tokens": 4, "cost_usd": 0.375,
    }
    assert json.loads(meta_path.with_name("latest.meta.json").read_text()) == meta
    assert not (tmp_path / "state" / "circuit-openai.json").exists()
    assert "raw stdout fixture" not in captured.out + captured.err + json.dumps(meta)


@pytest.mark.parametrize(("mode", "reason", "exit_code"), [
    ("missing", "cli_launch_failed", None), ("nonzero", "cli_failed", 4),
    ("error", "api_error", 0), ("aborted", "cli_failed", 0), ("stderr-quota-error", "api_error", 0),
    ("no-assistant", "invalid_output", 0), ("no-json", "invalid_output", 0),
    ("wrong-model", "model_mismatch", 0), ("wrong-provider", "model_mismatch", 0),
])
def test_pi_output_failure_falls_back_without_a_circuit(tmp_path, monkeypatch, capsys, mode, reason, exit_code):
    pi = prepare_pi(tmp_path, monkeypatch)
    (tmp_path / "pi-mode.txt").write_text(mode, encoding="utf-8")
    if mode == "missing":
        pi = tmp_path / "pi-not-installed"

    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert (summary["backend"], summary["billing_tier"], summary["fallback_reason"]) == ("codex", "subscription", reason)
    assert [(attempt["backend"], attempt["outcome"], attempt["reason_code"]) for attempt in summary["attempts"]] == [
        ("pi", "failed", reason), ("codex", "succeeded", None),
    ]
    assert summary["attempts"][0]["cli_exit_code"] == exit_code
    assert not (tmp_path / "state" / "circuit-openai.json").exists()
    evidence = captured.out + captured.err + Path(summary["meta_path"]).read_text()
    assert TEST_API_KEY not in evidence and "raw stdout fixture" not in evidence


def test_pi_output_failed_run_saves_attempts_without_child_output(tmp_path, monkeypatch, capsys):
    pi = prepare_pi(tmp_path, monkeypatch)
    (tmp_path / "pi-mode.txt").write_text("nonzero", encoding="utf-8")
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi), "--billing", "api-only") == 20
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    raw = Path(summary["failed_run_path"]).read_text()
    attempt, = json.loads(raw)["attempts"]
    assert (attempt["backend"], attempt["reason_code"]) == ("pi", "cli_failed")
    assert "fixture failure ***" in captured.err
    evidence = captured.out + captured.err + raw
    assert TEST_API_KEY not in evidence and "raw stdout fixture" not in evidence


class Clock(datetime):
    value = datetime(2026, 1, 31, 22, 0, tzinfo=timezone.utc)

    @classmethod
    def now(cls, tz=None):
        return cls.value.astimezone(tz)


@pytest.fixture
def clock(monkeypatch):
    from review_run import circuit

    Clock.value = datetime(2026, 1, 31, 22, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(circuit, "datetime", Clock)
    return Clock


def breaker_state(root: Path, provider: str = "openai") -> dict | None:
    path = root / "state" / f"circuit-{provider}.json"
    return json.loads(path.read_text()) if path.exists() else None


def first_attempt(capsys) -> tuple:
    attempt = json.loads(capsys.readouterr().out)["attempts"][0]
    return attempt["backend"], attempt["outcome"], attempt["reason_code"]


@pytest.mark.parametrize("mode", ["quota-assistant", "quota-stderr"])
def test_pi_circuit_recheck_retries_after_the_interval(tmp_path, monkeypatch, capsys, clock, mode):
    pi = prepare_pi(tmp_path, monkeypatch)
    mode_file = tmp_path / "pi-mode.txt"
    mode_file.write_text(mode, encoding="utf-8")
    t0 = clock.value

    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert summary["backend"] == "codex"
    assert summary["fallback"] and summary["fallback_reason"] == "quota_exhausted"
    assert summary["attempts"][0]["reason_code"] == "quota_exhausted"
    breaker_text = (tmp_path / "state" / "circuit-openai.json").read_text()
    assert json.loads(breaker_text) == {
        "provider": "openai", "open": True, "tripped_at": "2026-01-31T22:00:00+00:00",
        "next_check_at": "2026-02-01T04:00:00+00:00", "reason": "quota_exhausted",
    }
    assert TEST_API_KEY not in breaker_text + captured.out + captured.err

    # Still open right after tripping, just before the interval, and across the month boundary.
    mode_file.write_text("ok", encoding="utf-8")
    for later in (timedelta(0), timedelta(hours=3), timedelta(hours=6, seconds=-1)):
        clock.value = t0 + later
        assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
        assert first_attempt(capsys) == ("pi", "skipped", "circuit_open")
    assert len(pi_calls(tmp_path)) == 1

    # After the interval the next run tries again; exhaustion reopens from that time.
    clock.value = t0 + timedelta(hours=6)
    mode_file.write_text(mode, encoding="utf-8")
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    assert first_attempt(capsys) == ("pi", "failed", "quota_exhausted")
    assert len(pi_calls(tmp_path)) == 2
    state = breaker_state(tmp_path)
    assert (state["tripped_at"], state["next_check_at"]) == ("2026-02-01T04:00:00+00:00", "2026-02-01T10:00:00+00:00")

    # A failure that is not exhaustion neither closes nor reopens it.
    clock.value = t0 + timedelta(hours=12)
    mode_file.write_text("error", encoding="utf-8")
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    assert first_attempt(capsys) == ("pi", "failed", "api_error")
    assert breaker_state(tmp_path) == state

    # Success closes it.
    mode_file.write_text("ok", encoding="utf-8")
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    assert first_attempt(capsys) == ("pi", "succeeded", None)
    assert breaker_state(tmp_path) is None
    assert len(pi_calls(tmp_path)) == 4


def test_pi_circuit_recheck_hours_setting(tmp_path, monkeypatch, capsys, clock):
    pi = prepare_pi(tmp_path, monkeypatch)
    config = tmp_path / "config.toml"
    config.write_text(config.read_text().replace("[defaults]\n", "[defaults]\ncircuit_recheck_hours = 0.5\n"))
    (tmp_path / "pi-mode.txt").write_text("spend-limit", encoding="utf-8")
    t0 = clock.value
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    capsys.readouterr()
    assert breaker_state(tmp_path)["next_check_at"] == "2026-01-31T22:30:00+00:00"

    (tmp_path / "pi-mode.txt").write_text("ok", encoding="utf-8")
    clock.value = t0 + timedelta(minutes=29)
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    assert first_attempt(capsys) == ("pi", "skipped", "circuit_open")
    clock.value = t0 + timedelta(minutes=30)
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    assert first_attempt(capsys) == ("pi", "succeeded", None)

    status_args = ["status", "--config", str(config), "--env-file", str(tmp_path / ".env")]
    assert main(status_args) == 0
    assert json.loads(capsys.readouterr().out)["circuit_recheck_hours"] == 0.5


@pytest.mark.parametrize("value", ["true", "0", "-1", '"6"', "nan", "inf"])
def test_pi_circuit_recheck_hours_rejects_invalid_values(tmp_path, monkeypatch, capsys, value):
    pi = prepare_pi(tmp_path, monkeypatch)
    config = tmp_path / "config.toml"
    config.write_text(config.read_text().replace("[defaults]\n", f"[defaults]\ncircuit_recheck_hours = {value}\n"))
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 64
    assert "circuit_recheck_hours" in json.loads(capsys.readouterr().out)["error"]
    assert main(["status", "--config", str(config), "--env-file", str(tmp_path / ".env")]) == 64
    assert "circuit_recheck_hours" in json.loads(capsys.readouterr().out)["error"]
    assert not (tmp_path / "pi-calls.jsonl").exists() and not codex_calls(tmp_path)


@pytest.mark.parametrize(("contents", "open_until"), [
    ({"provider": "openai", "open": True, "month": "2026-01", "tripped_at": "2026-01-31T20:00:00+00:00",
      "reason": "quota_exhausted"}, timedelta(hours=4)),
    ({"provider": "openai", "open": True, "month": "2026-01", "reason": "quota_exhausted"}, None),
    ({"provider": "openai", "open": True, "tripped_at": "not a time"}, None),
    ("{broken", None),
])
def test_pi_legacy_circuit_file_uses_tripped_at(tmp_path, monkeypatch, capsys, clock, contents, open_until):
    pi = prepare_pi(tmp_path, monkeypatch)
    path = tmp_path / "state" / "circuit-openai.json"
    path.parent.mkdir()
    path.write_text(contents if isinstance(contents, str) else json.dumps(contents), encoding="utf-8")
    t0 = clock.value
    if open_until is not None:
        clock.value = t0 + open_until - timedelta(seconds=1)
        assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
        assert first_attempt(capsys) == ("pi", "skipped", "circuit_open")
        clock.value = t0 + open_until
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    assert first_attempt(capsys) == ("pi", "succeeded", None)


def test_pi_success_is_kept_when_the_circuit_cannot_be_closed(tmp_path, monkeypatch, capsys, clock):
    # A read-only state directory must not lose a review the API credit already paid for.
    pi = prepare_pi(tmp_path, monkeypatch)
    state = tmp_path / "state"
    state.mkdir()
    (state / "circuit-openai.json").write_text(json.dumps({
        "provider": "openai", "open": True, "tripped_at": "2026-01-01T00:00:00+00:00",
        "next_check_at": "2026-01-01T06:00:00+00:00", "reason": "quota_exhausted",
    }), encoding="utf-8")
    state.chmod(0o555)
    try:
        assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    finally:
        state.chmod(0o755)
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert (summary["billing_tier"], summary["attempts"][0]["outcome"]) == ("api_credit", "succeeded")
    assert Path(summary["output_path"]).is_file()
    assert "review-run: could not close the circuit for openai" in captured.err
    assert breaker_state(tmp_path)["open"] is True


@pytest.mark.parametrize("mode", ["quota-code-omitted", "stderr-quota-error"])
def test_pi_api_error_without_recognizable_message_keeps_circuit_closed(tmp_path, monkeypatch, capsys, mode):
    pi = prepare_pi(tmp_path, monkeypatch)
    (tmp_path / "pi-mode.txt").write_text(mode, encoding="utf-8")
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    summary = json.loads(capsys.readouterr().out)
    assert (summary["backend"], summary["fallback_reason"]) == ("codex", "api_error")
    assert not (tmp_path / "state" / "circuit-openai.json").exists()


def test_pi_spend_limit_opens_circuit_and_hides_the_url(tmp_path, monkeypatch, capsys):
    pi = prepare_pi(tmp_path, monkeypatch)
    (tmp_path / "pi-mode.txt").write_text("spend-limit", encoding="utf-8")

    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert [
        (attempt["backend"], attempt["billing_tier"], attempt["outcome"], attempt["reason_code"])
        for attempt in summary["attempts"]
    ] == [("pi", "api_credit", "failed", "quota_exhausted"), ("codex", "subscription", "succeeded", None)]
    assert summary["attempts"][0]["cli_exit_code"] == 0
    breaker = (tmp_path / "state" / "circuit-openai.json").read_text()
    assert json.loads(breaker)["open"] is True
    assert "reached its configured spend limit" in captured.err
    evidence = captured.out + captured.err + breaker + Path(summary["meta_path"]).read_text()
    assert "https://" not in evidence and "org-fixture" not in evidence and "example.invalid" not in evidence


def save_pi_session(root, pi, capsys):
    mode = root / "pi-mode.txt"
    mode.write_text("save-session", encoding="utf-8")
    assert run_mock_review(root, "--pi-cmd", str(pi)) == 0
    summary = json.loads(capsys.readouterr().out)
    meta = json.loads(Path(summary["meta_path"]).read_text())
    prior = {"findings": [{"priority": "P1", "title": "Previous fixture issue"}]}
    Path(summary["output_path"]).write_text(json.dumps(prior), encoding="utf-8")
    (Path(summary["meta_path"]).parent / "review-response.md").write_text("Author fixture response", encoding="utf-8")
    mode.write_text("ok", encoding="utf-8")
    return meta, Path(meta["home_dir"]) / "sessions" / "nested" / "review.jsonl"


@pytest.mark.parametrize("explicit", [False, True])
def test_pi_resume_reuses_matching_session_file(tmp_path, monkeypatch, capsys, explicit):
    pi = prepare_pi(tmp_path, monkeypatch)
    meta, session_file = save_pi_session(tmp_path, pi, capsys)
    flags = ["--resume", meta["session_id"]] if explicit else ["--resume"]
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi), *flags) == 0
    summary = json.loads(capsys.readouterr().out)
    first, second = pi_calls(tmp_path)
    assert second["args"][-2:] == ["--session", str(session_file)]
    assert second["cwd"] == first["cwd"]
    assert first["agent_dir"] != second["agent_dir"]
    assert summary["resumed"] and summary["attempts"][0]["mode"] == "resume"
    assert "Previous fixture issue" not in second["prompt_full"]
    assert "Author fixture response" in second["prompt_full"]


@pytest.mark.parametrize("issue", ["missing-file", "missing-cwd", "wrong-cwd", "symlink"])
def test_pi_resume_uses_fresh_handoff_when_session_is_unusable(tmp_path, monkeypatch, capsys, issue):
    pi = prepare_pi(tmp_path, monkeypatch)
    _, session_file = save_pi_session(tmp_path, pi, capsys)
    header = json.loads(session_file.read_text())
    if issue == "missing-file":
        session_file.unlink()
    elif issue == "symlink":
        outside = tmp_path / "external-session.jsonl"
        session_file.rename(outside)
        session_file.symlink_to(outside)
    else:
        if issue == "missing-cwd":
            header.pop("cwd")
        else:
            header["cwd"] = str(tmp_path)
        session_file.write_text(json.dumps(header) + "\n", encoding="utf-8")

    assert run_mock_review(tmp_path, "--pi-cmd", str(pi), "--resume") == 0
    summary = json.loads(capsys.readouterr().out)
    assert not summary["resumed"]
    assert [attempt["mode"] for attempt in summary["attempts"]] == ["fresh"]
    second = pi_calls(tmp_path)[-1]
    assert "--session" not in second["args"]
    assert "Previous fixture issue" in second["prompt_full"]
    assert "Author fixture response" in second["prompt_full"]


def test_pi_resume_backend_change_uses_fresh_handoff(tmp_path, monkeypatch, capsys):
    pi = prepare_pi(tmp_path, monkeypatch)
    meta, _ = save_pi_session(tmp_path, pi, capsys)
    config = tmp_path / "config.toml"
    config.write_text(config.read_text().replace('api_backend = "pi"', 'api_backend = "codex"'), encoding="utf-8")
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi), "--resume", meta["session_id"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["backend"] == "codex" and not summary["resumed"]
    call, = codex_calls(tmp_path)
    assert "resume" not in call["args"]
    assert "Previous fixture issue" in call["prompt_full"]
    assert "Author fixture response" in call["prompt_full"]


def test_pi_resume_preserves_legacy_codex_meta_route(tmp_path, monkeypatch, capsys):
    pi = prepare_pi(tmp_path, monkeypatch)
    config = tmp_path / "config.toml"
    config.write_text(config.read_text().replace('api_backend = "pi"', 'api_backend = "codex"'), encoding="utf-8")
    review_dir = tmp_path.with_name(tmp_path.name + "-review")
    review_dir.mkdir()
    (review_dir / "latest.meta.json").write_text(json.dumps({
        "provider": "openai", "billing_tier": "api_credit", "session_id": "legacy-codex-session",
    }), encoding="utf-8")
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi), "--resume") == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["backend"] == "codex" and summary["resumed"]
    call, = codex_calls(tmp_path)
    assert "legacy-codex-session" in call["args"]


def test_pi_resume_failure_retries_once_with_fresh_handoff(tmp_path, monkeypatch, capsys):
    pi = prepare_pi(tmp_path, monkeypatch)
    save_pi_session(tmp_path, pi, capsys)
    (tmp_path / "pi-mode.txt").write_text("reject-resume", encoding="utf-8")
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi), "--resume") == 0
    summary = json.loads(capsys.readouterr().out)
    assert [(attempt["mode"], attempt["reason_code"]) for attempt in summary["attempts"]] == [
        ("resume", "cli_failed"), ("fresh", None),
    ]
    _, resumed, fresh = pi_calls(tmp_path)
    assert "--session" in resumed["args"] and "--session" not in fresh["args"]
    assert "Previous fixture issue" in fresh["prompt_full"]


def test_pi_digest_rejects_result_without_advancing_latest(tmp_path, monkeypatch, capsys):
    pi = prepare_pi(tmp_path, monkeypatch)
    tracked = tmp_path / "tracked.txt"
    tracked.write_text("original tracked contents", encoding="utf-8")
    commit_fixture(tmp_path, tracked.name)
    (tmp_path / "contracts" / "worktree-digest.py").write_text(
        "from hashlib import sha256\n"
        "from pathlib import Path\n"
        "import sys\n"
        "print(sha256((Path(sys.argv[2]) / 'tracked.txt').read_bytes()).hexdigest())\n",
        encoding="utf-8",
    )
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    first = json.loads(capsys.readouterr().out)
    latest = Path(first["meta_path"]).with_name("latest.meta.json")
    accepted = latest.read_bytes()
    (tmp_path / "pi-mode.txt").write_text("mutate-worktree", encoding="utf-8")

    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 20
    rejected = json.loads(capsys.readouterr().out)
    assert rejected["backend"] == "pi"
    assert "worktree digest changed" in rejected["error"]
    assert tracked.read_text() == "changed during Pi review"
    assert latest.read_bytes() == accepted
    check = json.loads(latest.with_name("round-2.check.json").read_bytes())
    assert check["valid"] is False and check["errors"] == [rejected["error"]]


def test_pi_api_credit_fallback_is_shown_in_summary_meta_and_stderr(tmp_path, monkeypatch, capsys, clock):
    pi = prepare_pi(tmp_path, monkeypatch)
    mode_file = tmp_path / "pi-mode.txt"
    mode_file.write_text("spend-limit", encoding="utf-8")
    circuit = {"openai": {"next_check_at": "2026-02-01T04:00:00+00:00"}}

    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    meta = json.loads(Path(summary["meta_path"]).read_text())
    expected = {
        "to": "openai/subscription",
        "attempts": [{"provider": "openai", "outcome": "failed", "reason_code": "quota_exhausted"}],
        "circuit": circuit,
    }
    assert summary["api_credit_fallback"] == meta["api_credit_fallback"] == expected
    assert [line for line in captured.err.splitlines() if "API credit not used" in line] == [
        "review-run: WARNING: API credit not used: openai/api_credit quota_exhausted; ran on openai/subscription",
    ]

    # Skipped because the circuit is open.
    mode_file.write_text("ok", encoding="utf-8")
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert summary["api_credit_fallback"] == {
        "to": "openai/subscription",
        "attempts": [{"provider": "openai", "outcome": "skipped", "reason_code": "circuit_open"}],
        "circuit": circuit,
    }
    assert "review-run: WARNING: API credit not used: openai/api_credit circuit_open; ran on openai/subscription" in (
        captured.err.splitlines())

    # API credit succeeds after the interval, and subscription-only runs never tried it.
    clock.value += timedelta(hours=6)
    for extra in ([], ["--billing", "sub-only"]):
        assert run_mock_review(tmp_path, "--pi-cmd", str(pi), *extra) == 0
        captured = capsys.readouterr()
        summary = json.loads(captured.out)
        assert summary["api_credit_fallback"] is None
        assert json.loads(Path(summary["meta_path"]).read_text())["api_credit_fallback"] is None
        assert "API credit not used" not in captured.err


def test_pi_api_credit_fallback_is_absent_when_every_candidate_fails(tmp_path, monkeypatch, capsys):
    pi = prepare_pi(tmp_path, monkeypatch)
    (tmp_path / "pi-mode.txt").write_text("spend-limit", encoding="utf-8")
    (tmp_path / "codex-mode.txt").write_text("resume-stale", encoding="utf-8")
    (tmp_path / "mock-codex").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 20
    captured = capsys.readouterr()
    assert "api_credit_fallback" not in json.loads(captured.out)
    assert "API credit not used" not in captured.err


def test_pi_last_api_credit_is_shown_in_status_without_raw_text(tmp_path, monkeypatch, capsys, clock):
    pi = prepare_pi(tmp_path, monkeypatch)
    status_args = ["status", "--config", str(tmp_path / "config.toml"), "--env-file", str(tmp_path / ".env")]
    assert main(status_args) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["openai"]["last_api_credit"] is None and status["openai"]["circuit_info"] is None

    (tmp_path / "pi-mode.txt").write_text("spend-limit", encoding="utf-8")
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    run_output = capsys.readouterr()
    summary = json.loads(run_output.out)
    assert main(status_args) == 0
    status_text = capsys.readouterr().out
    status = json.loads(status_text)
    assert status["openai"]["last_api_credit"] == {
        "provider": "openai", "at": "2026-01-31T22:00:00+00:00", "outcome": "failed",
        "reason_code": "quota_exhausted", "backend": "pi", "model": "fixture-model",
    }
    assert status["openai"]["circuit_info"] == {
        "provider": "openai", "open": True, "tripped_at": "2026-01-31T22:00:00+00:00",
        "next_check_at": "2026-02-01T04:00:00+00:00",
    }
    assert status["anthropic"]["last_api_credit"] is None

    state_files = "".join(path.read_text() for path in (tmp_path / "state").iterdir())
    evidence = status_text + run_output.out + Path(summary["meta_path"]).read_text() + state_files
    for raw in ("spend limit", "https://", "example.invalid", "org-fixture", TEST_API_KEY):
        assert raw not in evidence

    # Each later API-credit attempt replaces the record; a skipped attempt does not.
    clock.value += timedelta(hours=1)
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    capsys.readouterr()
    assert main(status_args) == 0
    assert json.loads(capsys.readouterr().out)["openai"]["last_api_credit"]["at"] == "2026-01-31T22:00:00+00:00"
    clock.value += timedelta(hours=6)
    (tmp_path / "pi-mode.txt").write_text("ok", encoding="utf-8")
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi)) == 0
    capsys.readouterr()
    assert main(status_args) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["openai"]["last_api_credit"] == {
        "provider": "openai", "at": "2026-02-01T05:00:00+00:00", "outcome": "succeeded",
        "reason_code": None, "backend": "pi", "model": "fixture-model",
    }
    assert status["openai"]["circuit_open"] is False and status["openai"]["circuit_info"] is None


def test_pi_receives_the_candidate_effort(tmp_path, monkeypatch, capsys):
    pi = prepare_pi(tmp_path, monkeypatch, "anthropic")
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi), "--effort", "xhigh") == 0
    capsys.readouterr()
    call, = pi_calls(tmp_path)
    assert call["args"][call["args"].index("--thinking") + 1] == "xhigh"
    assert call["pi_effort"] == "xhigh"


PROMPT_SCHEMA = (
    '{\n  "type": "object",\n  "required": ["reviewed_sha", "findings"],\n'
    '  "properties": {"reviewed_sha": {"type": "string"}, "findings": {"type": "array"}}\n}\n'
)


def test_pi_prompt_schema_is_added_to_fresh_and_resumed_pi_prompts_only(tmp_path, monkeypatch, capsys):
    pi = prepare_pi(tmp_path, monkeypatch)
    (tmp_path / "contracts" / "schemas" / "spec-review.schema.json").write_text(PROMPT_SCHEMA, encoding="utf-8")
    meta, _ = save_pi_session(tmp_path, pi, capsys)
    assert run_mock_review(tmp_path, "--pi-cmd", str(pi), "--resume") == 0
    assert json.loads(capsys.readouterr().out)["resumed"]
    head = meta["reviewed_sha"]
    for call in pi_calls(tmp_path):
        prompt = call["prompt_full"]
        section = prompt[prompt.index("## 出力の JSON Schema"):]
        assert f"```json\n{PROMPT_SCHEMA}```" in section
        assert "reviewed_sha" in section and head in section
        assert prompt.rstrip().endswith("```")

    for extra in (["--billing", "sub-only"], ["--provider", "anthropic", "--model", "fixture-model", "--billing", "sub-only"]):
        assert run_mock_review(tmp_path, "--pi-cmd", str(pi), *extra) == 0
        capsys.readouterr()
    official = [codex_calls(tmp_path)[-1]["prompt_full"],
                json.loads((tmp_path / "calls.jsonl").read_text().splitlines()[-1])["prompt_full"]]
    for prompt in official:
        assert "## 出力の JSON Schema" not in prompt and PROMPT_SCHEMA not in prompt
