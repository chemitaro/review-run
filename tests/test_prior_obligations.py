"""Prior obligations of quality-gate re-reviews: contract call, prompt section, every route, and stops."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from test_pi_backend import prepare_pi
from test_review_run import commit_fixture, make_fake_contracts, make_mock_codex, run_mock_review, validate_calls

from review_run.contracts import PriorObligationsError, fetch_prior_obligations, run_validate_review
from review_run.runner import PROMPTS_DIR, extract_prior_summary, render_prior_obligations

FOUR_KINDS = [
    {"obligation_id": "finding:QG-1", "kind": "finding", "value": "QG-1"},
    {"obligation_id": "perspective:security", "kind": "incomplete_perspective", "value": "security"},
    {"obligation_id": "unreviewed_area:0123456789abcdef", "kind": "unreviewed_area", "value": "src/ 日本語 の\n範囲"},
    {"obligation_id": "unresolved_item:fedcba9876543210", "kind": "unresolved_item", "value": "未解決 item"},
]


SECTION_HEADING = "## 前回の義務（prior_obligations）"
DETAILS_HEADING = "### 前回の結果の該当項目（参照）"


def prior_section(prompt: str) -> tuple[list, dict] | None:
    """Return the obligation list and the details object of the prompt's prior obligations section, or None."""
    if SECTION_HEADING not in prompt:
        return None
    section = prompt.split(SECTION_HEADING, 1)[1]

    def first_fence(text: str):
        body = text.split("```json\n", 1)[1]
        return json.loads(body.split("\n```", 1)[0])

    return first_fence(section), first_fence(section.split(DETAILS_HEADING, 1)[1])


def set_contract_output(contract_dir: Path, exit_code: int, stdout: bytes | str) -> None:
    raw = stdout.encode("utf-8") if isinstance(stdout, str) else stdout
    (contract_dir / "prior-obligations-mode.json").write_text(
        json.dumps({"exit": exit_code, "stdout_b64": base64.b64encode(raw).decode("ascii")}), encoding="utf-8",
    )


def contract_summary(**overrides) -> str:
    summary = {"kind": "prior-obligations", "valid": True, "status": None, "errors": [], "prior_obligations": []}
    summary.update(overrides)
    return json.dumps(summary, ensure_ascii=False) + "\n"


@pytest.fixture
def fetch_inputs(tmp_path):
    contract_dir = make_fake_contracts(tmp_path)
    campaign = tmp_path / "campaign.json"
    campaign.write_text("{}", encoding="utf-8")
    prior = tmp_path / "prior.json"
    prior.write_text("{}", encoding="utf-8")
    return contract_dir, campaign, prior


def fetch(inputs):
    contract_dir, campaign, prior = inputs
    return fetch_prior_obligations(contract_dir, campaign, prior, "a" * 40)


@pytest.mark.parametrize("obligations", [FOUR_KINDS, []])
def test_fetch_prior_obligations_returns_the_list_unchanged(fetch_inputs, obligations):
    contract_dir, campaign, prior = fetch_inputs
    (contract_dir / "prior-obligations.json").write_text(json.dumps(obligations), encoding="utf-8")
    assert fetch(fetch_inputs) == obligations
    call, = validate_calls(contract_dir)
    assert call["args"] == [
        "--kind", "prior-obligations", "--campaign", str(campaign), "--prior", str(prior), "--expected-sha", "a" * 40,
    ]


@pytest.mark.parametrize(("errors", "expected"), [
    (["prior result is not valid"], ["prior result is not valid"]),
    ("not a list", ["prior-obligations rejected the prior result"]),
    (["kept", 3, None, {"x": 1}], ["kept"]),
])
def test_fetch_prior_obligations_maps_contract_rejection_to_20(fetch_inputs, errors, expected):
    set_contract_output(fetch_inputs[0], 20, contract_summary(valid=False, errors=errors, prior_obligations=None))
    with pytest.raises(PriorObligationsError) as caught:
        fetch(fetch_inputs)
    assert caught.value.exit_code == 20
    assert caught.value.errors == expected


@pytest.mark.parametrize(("exit_code", "stdout"), [
    (64, contract_summary(valid=False, errors=["argument --kind: invalid choice"])),
    (2, contract_summary(valid=False)),
    (0, contract_summary() + contract_summary()),
    (0, "not json\n"),
    (0, "[]\n"),
    (0, contract_summary(valid=False)),
    (0, contract_summary(kind="quality-gate")),
    (0, contract_summary(prior_obligations={"x": 1})),
    (0, contract_summary(prior_obligations=[{**FOUR_KINDS[0], "extra": "x"}])),
    (0, contract_summary(prior_obligations=[{"obligation_id": "finding:QG-1", "kind": "finding"}])),
    (0, contract_summary(prior_obligations=[{**FOUR_KINDS[0], "kind": "warning"}])),
    (0, contract_summary(prior_obligations=[{**FOUR_KINDS[0], "value": 1}])),
    (0, contract_summary(prior_obligations=["finding:QG-1"])),
    (0, b'{"kind": "prior-obligations", "valid": true, "errors": [], "prior_obligations": '
        b'[{"obligation_id": "finding:QG-1", "kind": "finding", "value": "QG-\xff"}]}\n'),
    (0, b"\xfe\xff\n"),
])
def test_fetch_prior_obligations_rejects_unsupported_or_broken_output_with_64(fetch_inputs, exit_code, stdout):
    set_contract_output(fetch_inputs[0], exit_code, stdout)
    with pytest.raises(PriorObligationsError) as caught:
        fetch(fetch_inputs)
    assert caught.value.exit_code == 64
    assert caught.value.errors


def test_fetch_prior_obligations_unsupported_exit_keeps_string_errors(fetch_inputs):
    set_contract_output(fetch_inputs[0], 64, contract_summary(valid=False, errors=["invalid choice", 7]))
    with pytest.raises(PriorObligationsError) as caught:
        fetch(fetch_inputs)
    assert caught.value.exit_code == 64
    assert "exit 64" in caught.value.errors[0]
    assert caught.value.errors[1:] == ["invalid choice"]


def test_fetch_prior_obligations_without_script_is_64(fetch_inputs):
    (fetch_inputs[0] / "validate-review.py").unlink()
    with pytest.raises(PriorObligationsError) as caught:
        fetch(fetch_inputs)
    assert caught.value.exit_code == 64
    assert "validate-review.py not found" in caught.value.errors[0]


def test_fetch_prior_obligations_launch_failure_is_64(fetch_inputs):
    with patch("review_run.contracts.subprocess.run", side_effect=OSError("mock launch failure")):
        with pytest.raises(PriorObligationsError) as caught:
            fetch(fetch_inputs)
    assert caught.value.exit_code == 64
    assert "could not run validate-review.py" in caught.value.errors[0]
    assert "mock launch failure" in str(caught.value)


def test_fetch_prior_obligations_uses_the_current_interpreter(fetch_inputs):
    real_run = subprocess.run
    with patch("review_run.contracts.subprocess.run", side_effect=real_run) as run:
        fetch(fetch_inputs)
    command = run.call_args.args[0]
    assert command[1] == str(fetch_inputs[0] / "validate-review.py")
    assert run.call_args.kwargs.get("text") is not True


def test_validate_review_prior_missing_file_is_20_without_calling_contract(fetch_inputs):
    contract_dir, campaign, prior = fetch_inputs
    result = prior.with_name("result.json")
    result.write_text("{}", encoding="utf-8")
    missing = prior.with_name("missing-prior.json")
    code, record, _ = run_validate_review(contract_dir, "quality-gate", result, "a" * 40, campaign, missing)
    assert code == 20
    assert record == {"ok": False, "error": f"prior result not found at {missing}"}
    assert validate_calls(contract_dir) == []


def test_validate_review_prior_passes_existing_file(fetch_inputs):
    contract_dir, campaign, prior = fetch_inputs
    result = prior.with_name("result.json")
    result.write_text("{}", encoding="utf-8")
    assert run_validate_review(contract_dir, "quality-gate", result, "a" * 40, campaign, prior)[0] == 0
    assert run_validate_review(contract_dir, "quality-gate", result, "a" * 40, campaign, None)[0] == 0
    with_prior, without_prior = validate_calls(contract_dir, "quality-gate")
    assert with_prior["prior"] == str(prior)
    assert without_prior["prior"] is None


@pytest.mark.parametrize("kind", ["spec", "code"])
def test_validate_review_prior_is_ignored_for_spec_and_code(fetch_inputs, kind):
    contract_dir, _, prior = fetch_inputs
    result = prior.with_name("result.json")
    result.write_text("{}", encoding="utf-8")
    code, record, _ = run_validate_review(
        contract_dir, kind, result, "a" * 40, None, prior.with_name("missing-prior.json"),
    )
    assert (code, record) == (0, {"ok": True, "exit_code": 0})


def test_prior_summary_ignores_next_obligations(tmp_path):
    prior = tmp_path / "prior.json"
    prior.write_text(json.dumps({
        "findings": [{"id": "QG-1", "severity": "P1", "title": "blocking"}, {"id": "QG-2", "severity": "P2"}],
        "next_obligations": [{"obligation_id": "finding:SHOULD-NOT-APPEAR"}],
    }), encoding="utf-8")
    summary = extract_prior_summary(prior)
    assert "blocking" in summary and "QG-2" not in summary
    assert "SHOULD-NOT-APPEAR" not in summary and "obligations" not in summary


@pytest.mark.parametrize("name", ["re-review-resume.md", "re-review-handoff.md"])
def test_rereview_template_has_no_next_obligations(name):
    text = (PROMPTS_DIR / name).read_text(encoding="utf-8")
    assert "next_obligations" not in text
    assert "prior_obligation_dispositions" not in text


DETAILS = {
    "finding:QG-1": {"id": "QG-1", "severity": "P1", "title": "前回の\n指摘", "evidence": ["a b"]},
    "perspective:security": {"id": "security", "status": "incomplete", "reason": "途中"},
}


@pytest.mark.parametrize(("obligations", "details"), [([], {}), (FOUR_KINDS, DETAILS)])
def test_render_prior_obligations_round_trips_list_and_details(obligations, details):
    text = render_prior_obligations(obligations, details)
    assert text.startswith(SECTION_HEADING)
    assert prior_section(text) == (obligations, details)
    for rule in ("同じ順序", "still_open", "prior_obligation_dispositions: []", "evidence"):
        assert rule in text
    assert "next_obligations" not in text


# ---- S4: every route carries the same section -------------------------------------------------------------

PRIOR_FINDING = {"id": "QG-1", "severity": "P1", "title": "前回の\nブロッカー", "evidence": ["src/a.py:1"]}
PRIOR_PERSPECTIVE = {"id": "security", "status": "incomplete", "reason": "途中で止まった"}
PRIOR_RESULT = {
    "verdict": "fail",
    "findings": [PRIOR_FINDING, {"id": "QG-2", "severity": "P2", "title": "non-blocking"}],
    "perspectives": [PRIOR_PERSPECTIVE, {"id": "correctness", "status": "complete"}],
    "unreviewed_areas": [FOUR_KINDS[2]["value"]],
    "unresolved_items": [FOUR_KINDS[3]["value"]],
}
PRIOR_DETAILS = {"finding:QG-1": PRIOR_FINDING, "perspective:security": PRIOR_PERSPECTIVE}
REVIEWER_LOGS = ("calls.jsonl", "codex.jsonl", "pi-calls.jsonl")


@pytest.fixture(autouse=True)
def isolated_credentials(tmp_path, monkeypatch):
    for name in ("REVIEW_RUN_ANTHROPIC_API_KEY", "REVIEW_RUN_OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("REVIEW_RUN_STATE_DIR", str(tmp_path / "state"))


def review_dir_of(tmp: Path) -> Path:
    return tmp.parent / (tmp.name + "-review")


def prepare_prior(tmp: Path, obligations=FOUR_KINDS, prior_result=PRIOR_RESULT, **meta_fields) -> dict:
    """A quality-gate review dir whose latest.meta.json points at round-1.json."""
    if not (tmp / ".git").exists():
        commit_fixture(tmp)
    if not (tmp / "contracts").exists():
        make_fake_contracts(tmp)
    make_mock_codex(tmp)
    (tmp / "contracts" / "prior-obligations.json").write_text(json.dumps(obligations), encoding="utf-8")
    review_dir = review_dir_of(tmp)
    review_dir.mkdir(exist_ok=True)
    prior = review_dir / "round-1.json"
    prior.write_text(json.dumps(prior_result, ensure_ascii=False), encoding="utf-8")
    meta = {
        "round": 1, "kind": "quality-gate", "provider": "anthropic", "billing_tier": "subscription",
        "session_id": "sess-prev", "reviewed_sha": "prev-sha", "output_path": str(prior), "validation_exit_code": 10,
        **meta_fields,
    }
    (review_dir / "round-1.meta.json").write_text(json.dumps(meta), encoding="utf-8")
    (review_dir / "latest.meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return meta


def reviewer_prompts(tmp: Path) -> list[str]:
    prompts = []
    for name in REVIEWER_LOGS:
        log = tmp / name
        if log.exists():
            prompts.extend(json.loads(line)["prompt_full"] for line in log.read_text(encoding="utf-8").splitlines())
    return prompts


def section_text(prompt: str) -> str:
    start = prompt.index(SECTION_HEADING)
    details = prompt.index(DETAILS_HEADING, start)
    return prompt[start:prompt.index("\n```", prompt.index("```json\n", details)) + 4]


def log_lengths(tmp: Path) -> dict[str, int]:
    return {name: len((tmp / name).read_text().splitlines()) if (tmp / name).exists() else 0 for name in REVIEWER_LOGS}


def prompts_since(tmp: Path, before: dict[str, int]) -> list[str]:
    prompts = []
    for name in REVIEWER_LOGS:
        if (tmp / name).exists():
            lines = (tmp / name).read_text(encoding="utf-8").splitlines()[before[name]:]
            prompts.extend(json.loads(line)["prompt_full"] for line in lines)
    return prompts


def run_qg(tmp: Path, *args, capsys) -> tuple[int, dict, list[str]]:
    """Run a quality-gate review; return the exit code, the summary, and the prompts of this run's attempts."""
    before = log_lengths(tmp)
    code = run_mock_review(tmp, "--kind", "quality-gate", "--model", "test", *args)
    summary = json.loads(capsys.readouterr().out)
    return code, summary, prompts_since(tmp, before)


def assert_same_section(prompts: list[str], obligations=FOUR_KINDS, details=PRIOR_DETAILS) -> None:
    assert prompts
    for prompt in prompts:
        assert prior_section(prompt) == (obligations, details)
    assert len({section_text(prompt) for prompt in prompts}) == 1


SUB_ONLY = ("--billing", "sub-only")


@pytest.mark.parametrize(("provider", "flags", "resumed", "handoff"), [
    ("anthropic", ("--resume",), True, False),
    ("openai", ("--resume",), True, False),
    ("anthropic", ("--with-prior",), False, True),
    ("openai", ("--with-prior",), False, True),
    ("anthropic", (), False, False),
    ("openai", (), False, False),
])
def test_prior_obligations_route_official_cli(tmp_path, capsys, provider, flags, resumed, handoff):
    prepare_prior(tmp_path, provider=provider)
    code, summary, prompts = run_qg(tmp_path, "--provider", provider, *SUB_ONLY, *flags, capsys=capsys)
    assert code == 0, summary
    assert summary["resumed"] is resumed
    assert_same_section(prompts)
    assert ("Prior P0/P1 findings:" in prompts[0]) is handoff


def test_prior_obligations_route_contract_called_once_before_reviewer(tmp_path, capsys):
    prepare_prior(tmp_path)
    (tmp_path / "mode.txt").write_text("resume-stale", encoding="utf-8")
    code, summary, prompts = run_qg(tmp_path, "--provider", "anthropic", *SUB_ONLY, "--resume", capsys=capsys)
    assert code == 0, summary
    assert [a["mode"] for a in summary["attempts"]] == ["resume", "fresh"]
    assert len(prompts) == 2
    assert_same_section(prompts)
    call, = validate_calls(tmp_path / "contracts", "prior-obligations")
    assert call["reviewer_calls_before"] == 0
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp_path, capture_output=True, text=True).stdout.strip()
    assert call["expected_sha"] == head
    for option in ("campaign", "prior"):
        snapshot = Path(call[option])
        assert snapshot.parent.name.startswith("review-run-prior-")
        assert not snapshot.exists()
    meta = json.loads(Path(summary["meta_path"]).read_text(encoding="utf-8"))
    prior = review_dir_of(tmp_path) / "round-1.json"
    assert meta["prior_obligations"] == {
        "source_path": str(prior),
        "sha256": hashlib.sha256(prior.read_bytes()).hexdigest(),
        "obligation_ids": [item["obligation_id"] for item in FOUR_KINDS],
    }
    assert json.loads((review_dir_of(tmp_path) / "latest.meta.json").read_text())["prior_obligations"] == (
        meta["prior_obligations"]
    )


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_prior_obligations_route_resume_failure_retries_fresh_with_same_section(tmp_path, capsys, provider):
    prepare_prior(tmp_path, provider=provider)
    (tmp_path / ("mode.txt" if provider == "anthropic" else "codex-mode.txt")).write_text(
        "resume-stale", encoding="utf-8",
    )
    if provider == "openai":
        # The Codex mock fails its fresh retry after a stale resume; the section must still match on both tries.
        code, summary, prompts = run_qg(tmp_path, "--provider", provider, *SUB_ONLY, "--resume", capsys=capsys)
        assert code == 20
    else:
        code, summary, prompts = run_qg(tmp_path, "--provider", provider, *SUB_ONLY, "--resume", capsys=capsys)
        assert code == 0, summary
    assert [a["mode"] for a in summary["attempts"] if a["mode"]] == ["resume", "fresh"]
    assert len(prompts) == 2
    assert_same_section(prompts)
    assert len(validate_calls(tmp_path / "contracts", "prior-obligations")) == 1


def test_prior_obligations_route_provider_fallback(tmp_path, capsys):
    prepare_prior(tmp_path)
    (tmp_path / "mode.txt").write_text("secret-failure", encoding="utf-8")
    code, summary, prompts = run_qg(tmp_path, "--provider", "auto", *SUB_ONLY, capsys=capsys)
    assert code == 0, summary
    assert summary["provider"] == "openai"
    assert len(prompts) == 2
    assert_same_section(prompts)


@pytest.mark.parametrize(("provider", "key_env", "mode_file", "mode"), [
    ("anthropic", "REVIEW_RUN_ANTHROPIC_API_KEY", "mode.txt", "quota_fail_api"),
    ("openai", "REVIEW_RUN_OPENAI_API_KEY", "codex-mode.txt", "credit_balance_exhausted"),
])
def test_prior_obligations_route_billing_switch(tmp_path, capsys, monkeypatch, provider, key_env, mode_file, mode):
    prepare_prior(tmp_path, provider=provider, billing_tier="api_credit")
    monkeypatch.setenv(key_env, "mock-key")
    (tmp_path / mode_file).write_text(mode, encoding="utf-8")
    code, summary, prompts = run_qg(tmp_path, "--provider", provider, "--resume", capsys=capsys)
    assert code == 0, summary
    assert [a["billing_tier"] for a in summary["attempts"]] == ["api_credit", "subscription"]
    assert len(prompts) == 2
    assert_same_section(prompts)


def test_prior_obligations_route_circuit_open(tmp_path, capsys, monkeypatch):
    latest = prepare_prior(tmp_path)
    monkeypatch.setenv("REVIEW_RUN_ANTHROPIC_API_KEY", "mock-key")
    (tmp_path / "mode.txt").write_text("quota_fail_api", encoding="utf-8")
    assert run_qg(tmp_path, "--provider", "anthropic", capsys=capsys)[0] == 0
    (review_dir_of(tmp_path) / "latest.meta.json").write_text(json.dumps(latest), encoding="utf-8")
    code, summary, prompts = run_qg(tmp_path, "--provider", "anthropic", capsys=capsys)
    assert code == 0, summary
    assert summary["fallback_reason"] == "circuit_open"
    assert len(prompts) == 1
    assert_same_section(prompts)


def test_prior_obligations_route_explicit_session(tmp_path, capsys):
    prepare_prior(tmp_path, session_id="sess-explicit")
    latest = review_dir_of(tmp_path) / "latest.meta.json"
    other = review_dir_of(tmp_path) / "round-0.json"
    other.write_text(json.dumps({"findings": []}), encoding="utf-8")
    latest.write_text(json.dumps({"provider": "anthropic", "billing_tier": "subscription", "session_id": "sess-other",
                                  "output_path": str(other), "validation_exit_code": 0}), encoding="utf-8")
    code, summary, prompts = run_qg(
        tmp_path, "--provider", "anthropic", *SUB_ONLY, "--resume", "sess-explicit", capsys=capsys,
    )
    assert code == 0, summary
    assert summary["resumed"] is True
    assert_same_section(prompts)
    call, = validate_calls(tmp_path / "contracts", "prior-obligations")
    prior = review_dir_of(tmp_path) / "round-1.json"
    assert call["prior_sha256"] == hashlib.sha256(prior.read_bytes()).hexdigest()


def test_prior_obligations_route_first_run_has_empty_section(tmp_path, capsys):
    commit_fixture(tmp_path)
    make_fake_contracts(tmp_path)
    code, summary, prompts = run_qg(tmp_path, "--provider", "anthropic", *SUB_ONLY, capsys=capsys)
    assert code == 0, summary
    assert_same_section(prompts, [], {})
    assert "prior_obligation_dispositions: []" in prompts[0]
    assert validate_calls(tmp_path / "contracts", "prior-obligations") == []
    check, = validate_calls(tmp_path / "contracts", "quality-gate")
    assert "--prior" not in check["args"]
    assert json.loads(Path(summary["meta_path"]).read_text())["prior_obligations"] is None


def test_prior_obligations_route_prior_without_obligations(tmp_path, capsys):
    prepare_prior(tmp_path, obligations=[], prior_result={"verdict": "pass", "findings": []})
    code, summary, prompts = run_qg(tmp_path, "--provider", "anthropic", *SUB_ONLY, capsys=capsys)
    assert code == 0, summary
    assert_same_section(prompts, [], {})
    assert len(validate_calls(tmp_path / "contracts", "prior-obligations")) == 1
    check, = validate_calls(tmp_path / "contracts", "quality-gate")
    assert "--prior" in check["args"]
    record = json.loads(Path(summary["meta_path"]).read_text())["prior_obligations"]
    assert record["obligation_ids"] == [] and record["sha256"]


@pytest.mark.parametrize("kind", ["spec", "code"])
@pytest.mark.parametrize("flags", [("--resume",), ("--with-prior",)])
def test_prior_obligations_route_spec_and_code_have_no_section(tmp_path, capsys, kind, flags):
    prepare_prior(tmp_path, kind=kind)
    code = run_mock_review(tmp_path, "--kind", kind, "--model", "test", "--provider", "anthropic", *SUB_ONLY, *flags)
    summary = json.loads(capsys.readouterr().out)
    assert code == 0, summary
    prompt, = reviewer_prompts(tmp_path)
    assert "## 前回の義務" not in prompt and "prior_obligation_dispositions" not in prompt
    assert validate_calls(tmp_path / "contracts", "prior-obligations") == []
    assert json.loads(Path(summary["meta_path"]).read_text())["prior_obligations"] is None


def prepare_pi_prior(tmp: Path, monkeypatch, capsys) -> tuple[Path, dict]:
    """A first pi quality-gate round that saved a session, then rewritten to carry the four prior obligations."""
    pi = prepare_pi(tmp, monkeypatch)
    (tmp / "pi-mode.txt").write_text("save-session", encoding="utf-8")
    code, summary, _ = run_qg(tmp, "--pi-cmd", str(pi), capsys=capsys)
    assert code == 0, summary
    Path(summary["output_path"]).write_text(json.dumps(PRIOR_RESULT, ensure_ascii=False), encoding="utf-8")
    (tmp / "contracts" / "prior-obligations.json").write_text(json.dumps(FOUR_KINDS), encoding="utf-8")
    (tmp / "pi-mode.txt").write_text("ok", encoding="utf-8")
    return pi, json.loads(Path(summary["meta_path"]).read_text(encoding="utf-8"))


@pytest.mark.parametrize(("mode", "flags", "modes", "backends"), [
    ("ok", ("--resume",), ["resume"], ["pi"]),
    ("ok", ("--with-prior",), ["fresh"], ["pi"]),
    ("ok", (), ["fresh"], ["pi"]),
    ("reject-resume", ("--resume",), ["resume", "fresh"], ["pi", "pi"]),
    ("missing-session", ("--resume",), ["fresh"], ["pi"]),
    ("quota-assistant", (), ["fresh", "fresh"], ["pi", "codex"]),
])
def test_prior_obligations_route_pi(tmp_path, capsys, monkeypatch, mode, flags, modes, backends):
    pi, meta = prepare_pi_prior(tmp_path, monkeypatch, capsys)
    if mode == "missing-session":
        (Path(meta["home_dir"]) / "sessions" / "nested" / "review.jsonl").unlink()
    else:
        (tmp_path / "pi-mode.txt").write_text(mode, encoding="utf-8")
    code, summary, prompts = run_qg(tmp_path, "--pi-cmd", str(pi), *flags, capsys=capsys)
    assert code == 0, summary
    executed = [a for a in summary["attempts"] if a["mode"]]
    assert [a["mode"] for a in executed] == modes
    assert [a["backend"] for a in executed] == backends
    assert len(prompts) == len(modes)
    assert_same_section(prompts)
    assert len(validate_calls(tmp_path / "contracts", "prior-obligations")) == 1


# ---- S5: the check and the handoff use the snapshot ----------------------------------------------------------


def sha_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("target", ["prior", "campaign"])
def test_prior_snapshot_is_used_by_the_check_after_inputs_change(tmp_path, capsys, target):
    prepare_prior(tmp_path)
    prior = review_dir_of(tmp_path) / "round-1.json"
    campaign = tmp_path / "auto-campaign.json"
    path = prior if target == "prior" else campaign
    (tmp_path / "mutations.json").write_text(json.dumps({str(path): '{"rewritten": true}'}), encoding="utf-8")
    (tmp_path / "mode.txt").write_text("mutate", encoding="utf-8")
    original_prior = sha_of(prior)
    code, summary, _ = run_qg(tmp_path, "--provider", "anthropic", *SUB_ONLY, "--resume", capsys=capsys)
    assert code == 0, summary
    assert sha_of(path) == hashlib.sha256(b'{"rewritten": true}').hexdigest()
    fetched, = validate_calls(tmp_path / "contracts", "prior-obligations")
    checked, = validate_calls(tmp_path / "contracts", "quality-gate")
    assert checked["prior_sha256"] == fetched["prior_sha256"] == original_prior
    assert checked["campaign_sha256"] == fetched["campaign_sha256"]
    assert checked["campaign_sha256"] != sha_of(campaign) if target == "campaign" else True
    assert checked["prior"] == fetched["prior"] and checked["campaign"] == fetched["campaign"]
    assert json.loads(Path(summary["meta_path"]).read_text())["prior_obligations"]["sha256"] == original_prior


def test_prior_snapshot_feeds_the_handoff_after_a_failed_resume(tmp_path, capsys):
    prepare_prior(tmp_path)
    prior = review_dir_of(tmp_path) / "round-1.json"
    mutated = {**PRIOR_RESULT, "findings": [{**PRIOR_FINDING, "title": "MUTATED TITLE"}]}
    (tmp_path / "mutations.json").write_text(json.dumps({str(prior): json.dumps(mutated)}), encoding="utf-8")
    (tmp_path / "mode.txt").write_text("mutate-resume-stale", encoding="utf-8")
    code, summary, prompts = run_qg(tmp_path, "--provider", "anthropic", *SUB_ONLY, "--resume", capsys=capsys)
    assert code == 0, summary
    assert [a["mode"] for a in summary["attempts"]] == ["resume", "fresh"]
    handoff = prompts[1].split("Prior P0/P1 findings:", 1)[1]
    assert "前回の\\nブロッカー" in handoff and "MUTATED TITLE" not in handoff
    assert_same_section(prompts)


def test_prior_snapshot_directory_is_removed_after_a_failed_run(tmp_path, capsys):
    prepare_prior(tmp_path)
    (tmp_path / "mode.txt").write_text("secret-failure", encoding="utf-8")
    code, summary, _ = run_qg(tmp_path, "--provider", "anthropic", *SUB_ONLY, capsys=capsys)
    assert code == 20 and summary["failed_run_path"]
    fetched, = validate_calls(tmp_path / "contracts", "prior-obligations")
    assert not Path(fetched["prior"]).parent.exists()


# ---- S6: stop before any reviewer when the prior obligations cannot be listed --------------------------------


def break_latest(review_dir: Path, how: str) -> None:
    latest = review_dir / "latest.meta.json"
    if how == "truncated":
        latest.write_text(latest.read_text()[:20], encoding="utf-8")
    elif how == "array":
        latest.write_text("[]", encoding="utf-8")
    elif how == "broken-symlink":
        latest.unlink()
        latest.symlink_to(review_dir / "missing.meta.json")
    elif how == "empty-object":
        latest.write_text("{}", encoding="utf-8")
    else:
        meta = json.loads(latest.read_text())
        if how == "no-output-path":
            del meta["output_path"]
        elif how == "numeric-output-path":
            meta["output_path"] = 3
        elif how == "deleted-prior":
            Path(meta["output_path"]).unlink()
        latest.write_text(json.dumps(meta), encoding="utf-8")


UNAVAILABLE = [
    ("truncated", 20, "latest.meta.json is unreadable"),
    ("array", 20, "latest.meta.json is unreadable"),
    ("broken-symlink", 20, "latest.meta.json is unreadable"),
    ("empty-object", 20, "prior result is missing or unreadable"),
    ("no-output-path", 20, "prior result is missing or unreadable"),
    ("numeric-output-path", 20, "prior result is missing or unreadable"),
    ("deleted-prior", 20, "prior result is missing or unreadable"),
    ("contract-20", 20, "prior campaign is invalid"),
    ("contract-64", 64, "does not support --kind prior-obligations"),
    ("contract-broken-errors", 64, "does not match the contract"),
    ("contract-not-json", 64, "not one JSON line"),
    ("no-script", 64, "validate-review.py not found"),
    ("snapshot-failure", 20, "could not snapshot prior inputs"),
]


@pytest.mark.parametrize("validate", [True, False])
@pytest.mark.parametrize(("case", "exit_code", "error"), UNAVAILABLE)
def test_prior_obligations_unavailable_stops_before_reviewer(tmp_path, capsys, monkeypatch, case, exit_code, error,
                                                             validate):
    prepare_prior(tmp_path)
    review_dir = review_dir_of(tmp_path)
    contract_dir = tmp_path / "contracts"
    if case == "contract-20":
        set_contract_output(contract_dir, 20, contract_summary(valid=False, errors=["prior campaign is invalid"]))
    elif case == "contract-64":
        set_contract_output(contract_dir, 64, contract_summary(valid=False, errors=["invalid choice"]))
    elif case == "contract-broken-errors":
        set_contract_output(contract_dir, 0, contract_summary(errors="broken", prior_obligations=[{"kind": 1}]))
    elif case == "contract-not-json":
        set_contract_output(contract_dir, 0, "usage: validate-review.py\n")
    elif case == "no-script":
        (contract_dir / "validate-review.py").unlink()
    elif case == "snapshot-failure":
        real = tempfile.TemporaryDirectory

        def refuse_prior_snapshot(*args, **kwargs):
            if kwargs.get("prefix") == "review-run-prior-":
                raise OSError("mock snapshot failure")
            return real(*args, **kwargs)

        monkeypatch.setattr("review_run.runner.tempfile.TemporaryDirectory", refuse_prior_snapshot)
    else:
        break_latest(review_dir, case)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    latest = review_dir / "latest.meta.json"
    latest_before = latest.read_bytes() if latest.exists() else os.readlink(latest)
    code, summary, prompts = run_qg(
        tmp_path, "--provider", "anthropic", *SUB_ONLY, "--resume", *(() if validate else ("--no-validate",)),
        capsys=capsys,
    )
    assert (code, summary["ok"]) == (exit_code, False), summary
    assert error in summary["error"]
    assert isinstance(summary["errors"], list) and "attempts" not in summary
    assert prompts == [] and not (tmp_path / "calls.jsonl").exists()
    assert (latest.read_bytes() if latest.exists() else os.readlink(latest)) == latest_before
    expected_rounds = ["round-1.json", "round-1.meta.json"]
    if case == "deleted-prior":
        expected_rounds.remove("round-1.json")
    assert sorted(p.name for p in review_dir.glob("round-*")) == expected_rounds
    assert not (review_dir / "failed-runs").exists()
    assert list(scratch.iterdir()) == []
    assert validate_calls(contract_dir, "quality-gate") == []


# ---- S7: --resume <session ID> must bind a valid prior result ------------------------------------------------

MISSING = object()


def write_round(review_dir: Path, number: int, session: str, code, result=PRIOR_RESULT) -> dict:
    output = review_dir / f"round-{number}.json"
    output.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    meta = {"round": number, "kind": "quality-gate", "provider": "anthropic", "billing_tier": "subscription",
            "session_id": session, "reviewed_sha": f"sha-{number}", "output_path": str(output)}
    if code is not MISSING:
        meta["validation_exit_code"] = code
    (review_dir / f"round-{number}.meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return meta


def explicit_setup(tmp: Path) -> Path:
    commit_fixture(tmp)
    contract_dir = make_fake_contracts(tmp)
    (contract_dir / "prior-obligations.json").write_text(json.dumps(FOUR_KINDS), encoding="utf-8")
    review_dir = review_dir_of(tmp)
    review_dir.mkdir()
    return review_dir


def run_explicit(tmp: Path, capsys, session: str = "sess-S"):
    return run_qg(tmp, "--provider", "anthropic", *SUB_ONLY, "--resume", session, capsys=capsys)


@pytest.mark.parametrize("code", [20, None, False, MISSING, 1, "0"])
def test_quality_gate_explicit_resume_rejects_unchecked_or_invalid_round(tmp_path, capsys, code):
    review_dir = explicit_setup(tmp_path)
    write_round(review_dir, 1, "sess-S", code)
    latest = write_round(review_dir, 2, "sess-other", 0, {"findings": []})
    (review_dir / "latest.meta.json").write_text(json.dumps(latest), encoding="utf-8")
    exit_code, summary, prompts = run_explicit(tmp_path, capsys)
    assert exit_code == 64, summary
    assert summary["error"] == "quality-gate resume session has no valid prior result"
    assert prompts == [] and validate_calls(tmp_path / "contracts") == []


def test_quality_gate_explicit_resume_rejects_unknown_session_with_provider(tmp_path, capsys):
    review_dir = explicit_setup(tmp_path)
    latest = write_round(review_dir, 1, "sess-other", 0)
    (review_dir / "latest.meta.json").write_text(json.dumps(latest), encoding="utf-8")
    exit_code, summary, prompts = run_explicit(tmp_path, capsys)
    assert exit_code == 64, summary
    assert summary["error"] == "quality-gate resume session not found in review dir; cannot bind its prior result"
    assert prompts == [] and validate_calls(tmp_path / "contracts") == []


@pytest.mark.parametrize("code", [0, 10])
@pytest.mark.parametrize("with_latest", [True, False])
def test_quality_gate_explicit_resume_binds_the_matching_valid_round(tmp_path, capsys, code, with_latest):
    review_dir = explicit_setup(tmp_path)
    write_round(review_dir, 1, "sess-S", code)
    if with_latest:
        latest = write_round(review_dir, 2, "sess-other", 0, {"findings": []})
        (review_dir / "latest.meta.json").write_text(json.dumps(latest), encoding="utf-8")
    exit_code, summary, prompts = run_explicit(tmp_path, capsys)
    assert exit_code == 0, summary
    assert summary["resumed"] is True
    assert_same_section(prompts)
    expected = sha_of(review_dir / "round-1.json")
    fetched, = validate_calls(tmp_path / "contracts", "prior-obligations")
    checked, = validate_calls(tmp_path / "contracts", "quality-gate")
    assert fetched["prior_sha256"] == checked["prior_sha256"] == expected
    record = json.loads(Path(summary["meta_path"]).read_text())["prior_obligations"]
    assert record["source_path"] == str(review_dir / "round-1.json")


def test_quality_gate_explicit_resume_uses_latest_when_it_matches(tmp_path, capsys):
    review_dir = explicit_setup(tmp_path)
    accepted = write_round(review_dir, 1, "sess-S", 10)
    (review_dir / "latest.meta.json").write_text(json.dumps(accepted), encoding="utf-8")
    write_round(review_dir, 2, "sess-S", 20, {"findings": []})
    exit_code, summary, _ = run_explicit(tmp_path, capsys)
    assert exit_code == 0, summary
    fetched, = validate_calls(tmp_path / "contracts", "prior-obligations")
    assert fetched["prior_sha256"] == sha_of(review_dir / "round-1.json")


def test_quality_gate_explicit_resume_does_not_search_past_the_first_match(tmp_path, capsys):
    review_dir = explicit_setup(tmp_path)
    write_round(review_dir, 1, "sess-S", 10)
    write_round(review_dir, 2, "sess-S", 20, {"findings": []})
    latest = write_round(review_dir, 3, "sess-other", 0, {"findings": []})
    (review_dir / "latest.meta.json").write_text(json.dumps(latest), encoding="utf-8")
    exit_code, summary, prompts = run_explicit(tmp_path, capsys)
    assert exit_code == 64, summary
    assert summary["error"] == "quality-gate resume session has no valid prior result"
    assert prompts == []
