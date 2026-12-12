"""Integration with the real review contract (validate-review.py with --kind prior-obligations).

The contract directory comes from REVIEW_CONTRACT_DIR (or the installed default). Without the prior-obligations
mode the tests skip, unless REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT=1 makes the missing contract a failure.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from test_prior_obligations import DETAILS_HEADING, SECTION_HEADING, prior_section

from review_run.cli import main
from review_run.contracts import resolve_contract_dir

ACTIVE = ["functional-correctness", "requirements-closure"]
UNREVIEWED = "src/ 日本語 の\n範囲"
UNRESOLVED = "未解決 item"


@pytest.fixture
def real_contract(monkeypatch) -> Path:
    directory = resolve_contract_dir()
    script = directory / "validate-review.py"
    help_text = ""
    if script.is_file():
        help_text = subprocess.run(
            [sys.executable, str(script), "--help"], capture_output=True, text=True, check=False,
        ).stdout
    if "prior-obligations" not in help_text:
        message = f"validate-review.py at {directory} has no --kind prior-obligations"
        if os.environ.get("REVIEW_RUN_REQUIRE_PRIOR_OBLIGATIONS_CONTRACT") == "1":
            pytest.fail(message)
        pytest.skip(message)
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    return directory


# The mock reviewer builds prior_obligation_dispositions only from the prompt's prior obligations section; the
# repository, branch and perspectives come from the prompt's campaign JSON and expected_sha binding.
MOCK_CLAUDE = r'''#!/usr/bin/env python3
import json, re, sys
from pathlib import Path

root = Path(__file__).parent
prompt = sys.stdin.buffer.read().decode("utf-8")
args = sys.argv[1:]
resume = args[args.index("--resume") + 1] if "--resume" in args else None
with (root / "calls.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps({"prompt_full": prompt, "resume": resume}) + "\n")
mode = (root / "mode.txt").read_text(encoding="utf-8").strip()

def fence_after(text, marker):
    body = (text.split(marker, 1)[1] if marker else text).split("```json\n", 1)[1]
    return json.loads(body.split("\n```", 1)[0])

campaign = fence_after(prompt, "## Campaign JSON")
if SECTION_HEADING in prompt:
    section = prompt.split(SECTION_HEADING, 1)[1]
    obligations, details = fence_after(section, ""), fence_after(section, DETAILS_HEADING)
else:  # Without the section the reviewer cannot know the IDs, as in the original failure.
    obligations, details = [], {}
sha = re.search(r"expected_sha: `([0-9a-f]{40})`", prompt).group(1)

keep = mode == "still_open"
findings, incomplete, unreviewed, unresolved = [], set(), [], []
dispositions = []
for item in obligations:
    dispositions.append({"obligation_id": item["obligation_id"], "kind": item["kind"],
                         "status": "still_open" if keep else "closed", "evidence": "checked at " + sha})
    if not keep:
        continue
    if item["kind"] == "finding":
        findings.append(details[item["obligation_id"]])
    elif item["kind"] == "incomplete_perspective":
        incomplete.add(details[item["obligation_id"]]["id"])
    elif item["kind"] == "unreviewed_area":
        unreviewed.append(item["value"])
    else:
        unresolved.append(item["value"])
if mode == "empty":
    dispositions = []
elif mode == "drop-one":
    dispositions = dispositions[:-1]
elif mode == "swap":
    dispositions[0], dispositions[1] = dispositions[1], dispositions[0]
perspectives = [{"id": p, "status": "incomplete" if p in incomplete else "complete", "summary": "reviewed"}
                for p in campaign["active_perspectives"]]
coverage = not incomplete and not unreviewed and not unresolved
blocker = any(f["severity"] in ("P0", "P1") for f in findings)
result = {
    "reviewed_repository": campaign["repository"], "reviewed_branch": campaign["branch"], "reviewed_sha": sha,
    "status": "pass" if coverage and not blocker else "fail", "coverage_complete": coverage,
    "perspectives": perspectives, "findings": findings, "unreviewed_areas": unreviewed,
    "unresolved_items": unresolved, "prior_obligation_dispositions": dispositions, "summary": "mock review",
}
print(json.dumps({"session_id": resume or "sess-real-new", "structured_output": result}))
'''.replace("SECTION_HEADING", repr(SECTION_HEADING)).replace("DETAILS_HEADING", repr(DETAILS_HEADING))


def finding(fid: str, severity: str) -> dict:
    return {"id": fid, "severity": severity, "perspective": "functional-correctness", "title": f"{fid} 日本語",
            "location": "doc.md:1", "evidence": "line 1\nline 2", "impact": "impact", "root_cause": "cause",
            "recommendation": "fix"}


def prior_result(repo: Path, with_obligations: bool) -> dict:
    findings = [finding("FQG-2", "P2"), finding("FQG-3", "P3")]
    if with_obligations:
        findings.insert(0, finding("FQG-1", "P1"))
    return {
        "reviewed_repository": str(repo), "reviewed_branch": "main", "reviewed_sha": "1" * 40,
        "status": "fail" if with_obligations else "pass", "coverage_complete": not with_obligations,
        "perspectives": [
            {"id": ACTIVE[0], "status": "incomplete" if with_obligations else "complete", "summary": "first"},
            {"id": ACTIVE[1], "status": "complete", "summary": "second"},
        ],
        "findings": findings,
        "unreviewed_areas": [UNREVIEWED] if with_obligations else [],
        "unresolved_items": [UNRESOLVED] if with_obligations else [],
        "prior_obligation_dispositions": [], "summary": "prior",
    }


def setup_review(tmp: Path, with_obligations: bool = True) -> dict[str, Path]:
    repo = tmp / "repo"
    repo.mkdir()
    (repo / "doc.md").write_text("# authority\n", encoding="utf-8")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git, "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run([*git, "add", "doc.md"], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-qm", "fixture"], cwd=repo, check=True)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    campaign = tmp / "campaign.json"
    campaign.write_text(json.dumps({
        "schema_version": 2, "kind": "final_quality_gate_campaign", "campaign_id": "real-contract",
        "repository": str(repo), "branch": "main", "base_sha": head, "objective": "integration",
        "scope": {"summary": "s", "included": [], "excluded": [], "directly_affected_contracts": []},
        "authority_paths": ["doc.md"], "record_paths": [], "active_perspectives": ACTIVE,
        "review_questions": [], "additional_instructions": [], "test_commands": ["true"],
        "assurance": "standard", "second_opinion": "none",
    }), encoding="utf-8")
    review_dir = tmp / "review"
    review_dir.mkdir()
    prior = review_dir / "round-1.json"
    prior.write_text(json.dumps(prior_result(repo, with_obligations), ensure_ascii=False), encoding="utf-8")
    meta = {"round": 1, "kind": "quality-gate", "provider": "anthropic", "billing_tier": "subscription",
            "backend": "claude", "session_id": "sess-real", "reviewed_sha": "1" * 40, "output_path": str(prior),
            "validation_exit_code": 10}
    (review_dir / "latest.meta.json").write_text(json.dumps(meta), encoding="utf-8")
    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    claude = bin_dir / "mock-claude"
    claude.write_text(MOCK_CLAUDE, encoding="utf-8")
    claude.chmod(claude.stat().st_mode | stat.S_IEXEC)
    return {"repo": repo, "campaign": campaign, "review_dir": review_dir, "prior": prior, "bin": bin_dir}


def run_review(paths: dict[str, Path], contract_dir: Path, mode: str, *flags: str, capsys) -> tuple[int, dict]:
    (paths["bin"] / "mode.txt").write_text(mode, encoding="utf-8")
    code = main([
        "run", "--kind", "quality-gate", "--repo", str(paths["repo"]), "--review-dir", str(paths["review_dir"]),
        "--contract-dir", str(contract_dir), "--campaign", str(paths["campaign"]),
        "--config", str(paths["bin"] / "config.toml"), "--env-file", str(paths["bin"] / ".env"),
        "--claude-cmd", str(paths["bin"] / "mock-claude"),
        "--provider", "anthropic", "--billing", "sub-only", "--model", "test", *flags,
    ])
    return code, json.loads(capsys.readouterr().out)


def last_prompt(paths: dict[str, Path]) -> dict:
    return json.loads((paths["bin"] / "calls.jsonl").read_text(encoding="utf-8").splitlines()[-1])


@pytest.mark.parametrize(("mode", "flags", "expected"), [
    ("closed", ("--with-prior",), 0),
    ("still_open", ("--with-prior",), 10),
    ("empty", ("--with-prior",), 20),
    ("drop-one", ("--with-prior",), 20),
    ("swap", ("--with-prior",), 20),
    ("closed", ("--resume",), 0),
    ("closed", (), 0),
])
def test_real_contract_dispositions_from_the_section(tmp_path, capsys, real_contract, mode, flags, expected):
    paths = setup_review(tmp_path)
    latest = paths["review_dir"] / "latest.meta.json"
    before = latest.read_bytes()
    code, summary = run_review(paths, real_contract, mode, *flags, capsys=capsys)
    assert code == expected, summary
    check = json.loads(Path(summary["check_path"]).read_text(encoding="utf-8"))
    assert check["valid"] is (expected != 20), check
    if expected == 20:
        assert latest.read_bytes() == before
    else:
        assert json.loads(latest.read_text())["prior_obligations"]["source_path"] == str(paths["prior"])
    if flags == ("--resume",):
        assert summary["resumed"] is True and last_prompt(paths)["resume"] == "sess-real"


@pytest.mark.parametrize("flags", [(), ("--resume",)])
def test_real_contract_section_equals_the_contract_list(tmp_path, capsys, real_contract, flags):
    paths = setup_review(tmp_path)
    listed = subprocess.run(
        [sys.executable, str(real_contract / "validate-review.py"), "--kind", "prior-obligations",
         "--campaign", str(paths["campaign"]), "--prior", str(paths["prior"]),
         "--expected-sha", subprocess.run(["git", "rev-parse", "HEAD"], cwd=paths["repo"], capture_output=True,
                                          text=True).stdout.strip()],
        capture_output=True, check=True,
    )
    expected = json.loads(listed.stdout.decode("utf-8"))["prior_obligations"]
    assert [item["kind"] for item in expected] == [
        "finding", "incomplete_perspective", "unreviewed_area", "unresolved_item",
    ]
    code, summary = run_review(paths, real_contract, "closed", *flags, capsys=capsys)
    assert code == 0, summary
    obligations, details = prior_section(last_prompt(paths)["prompt_full"])
    assert obligations == expected
    ids = {item["obligation_id"] for item in obligations}
    assert not ids & {"finding:FQG-2", "finding:FQG-3", f"perspective:{ACTIVE[1]}"}
    prior = json.loads(paths["prior"].read_text(encoding="utf-8"))
    assert details == {"finding:FQG-1": prior["findings"][0], f"perspective:{ACTIVE[0]}": prior["perspectives"][0]}
    values = {item["kind"]: item["value"] for item in obligations}
    assert values["unreviewed_area"] == UNREVIEWED and values["unresolved_item"] == UNRESOLVED


def test_real_contract_prior_without_obligations_accepts_empty_dispositions(tmp_path, capsys, real_contract):
    paths = setup_review(tmp_path, with_obligations=False)
    code, summary = run_review(paths, real_contract, "closed", capsys=capsys)
    assert code == 0, summary
    assert prior_section(last_prompt(paths)["prompt_full"]) == ([], {})
    meta = json.loads(Path(summary["meta_path"]).read_text(encoding="utf-8"))
    assert meta["prior_obligations"]["obligation_ids"] == []
