"""Prior obligations of quality-gate re-reviews: contract call, prompt section, every route, and stops."""

from __future__ import annotations

import base64
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from test_review_run import make_fake_contracts, validate_calls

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
