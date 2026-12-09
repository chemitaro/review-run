"""Pi integration through the public review-run CLI and a local substitute for Pi."""

import json
import stat
from pathlib import Path

import pytest

from test_review_run import commit_fixture, make_fake_contracts, make_mock_codex, run_mock_review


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
    "cwd": str(Path.cwd()),
    "workspace_contents": sorted(p.name for p in Path.cwd().iterdir()),
    "agent_dir": str(agent),
    "agent_contents": sorted(p.name for p in agent.iterdir()),
    "repo_root": os.environ["REVIEW_RUN_PI_REPO_ROOT"],
    "env_names": sorted(os.environ),
    "api_key_matches": os.environ.get(provider.upper() + "_API_KEY") == "sk-test-pi-key",
}
with (root / "pi-calls.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps(record) + "\\n")

print(json.dumps({"type": "session", "id": "fixture-pi-session"}))
message = {"role": "assistant", "provider": provider, "model": model, "stopReason": "stop",
           "content": [{"type": "text", "text": '{"verdict":"pass","findings":[]}'}]}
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
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CODEX_API_KEY", "PI_CODING_AGENT_DIR", "PI_FIXTURE"):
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
        "--tools", "read,grep,find,ls,git_readonly", "--no-extensions", "-e", args[13],
        "--no-skills", "--no-prompt-templates", "--no-themes", "--no-context-files", "--offline",
        "--session-dir", str(home / "sessions"), "--append-system-prompt", args[-1],
    ]
    extension = Path(args[13])
    assert extension.is_absolute() and extension.name == "readonly_git.ts" and extension.is_file()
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
