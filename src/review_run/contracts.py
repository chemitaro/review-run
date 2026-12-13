"""Contract directory resolution, digest checks, and validate-review.py integration."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any


def resolve_contract_dir(explicit: Path | None = None) -> Path:
    if explicit:
        return explicit.expanduser().resolve()
    env = os.environ.get("REVIEW_CONTRACT_DIR")
    if env:
        return Path(env).expanduser().resolve()
    return (Path.home() / ".agents" / "libexec" / "review-contracts").resolve()


def schema_path_for(contract_dir: Path, kind: str) -> Path:
    mapping = {
        "spec": "spec-review.schema.json",
        "code": "code-review.schema.json",
        "quality-gate": "quality-gate.schema.json",
    }
    return contract_dir / "schemas" / mapping[kind]


def method_path_for(contract_dir: Path, kind: str) -> Path:
    mapping = {
        "spec": "spec-review-method.md",
        "code": "code-review-method.md",
        "quality-gate": "quality-gate-method.md",
    }
    return contract_dir / mapping[kind]


def get_worktree_digest(contract_dir: Path, repo_root: Path) -> str | None:
    script = contract_dir / "worktree-digest.py"
    if not script.is_file():
        return None
    proc = subprocess.run(
        [sys.executable, str(script), "--repository", str(repo_root)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


PRIOR_OBLIGATION_KINDS = frozenset({"finding", "incomplete_perspective", "unreviewed_area", "unresolved_item"})
PRIOR_OBLIGATION_KEYS = frozenset({"obligation_id", "kind", "value"})


class PriorObligationsError(Exception):
    """The prior obligations could not be listed; the run stops before any reviewer starts."""

    def __init__(self, exit_code: int, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.exit_code = exit_code
        self.errors = errors


def _string_errors(summary: dict[str, Any]) -> list[str]:
    errors = summary.get("errors")
    return [error for error in errors if isinstance(error, str)] if isinstance(errors, list) else []


def _is_obligation(item: Any) -> bool:
    return (
        isinstance(item, dict)
        and item.keys() == PRIOR_OBLIGATION_KEYS
        and all(isinstance(value, str) for value in item.values())
        and item["kind"] in PRIOR_OBLIGATION_KINDS
    )


def fetch_prior_obligations(
    contract_dir: Path, campaign_path: Path, prior_path: Path, expected_sha: str,
) -> list[dict[str, str]]:
    """List the prior result's obligations with validate-review.py --kind prior-obligations, unchanged."""
    script = contract_dir / "validate-review.py"
    if not script.is_file():
        raise PriorObligationsError(64, [f"validate-review.py not found at {script}"])
    cmd = [
        sys.executable, str(script), "--kind", "prior-obligations",
        "--campaign", str(campaign_path), "--prior", str(prior_path), "--expected-sha", expected_sha,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, check=False)
    except OSError as exc:
        raise PriorObligationsError(64, [f"could not run validate-review.py: {exc}"]) from exc
    try:
        stdout = proc.stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PriorObligationsError(64, ["prior-obligations output is not valid UTF-8"]) from exc
    line = stdout.strip()
    try:
        if not line or "\n" in line:
            raise ValueError("expected exactly one line")
        summary = json.loads(line)
        if not isinstance(summary, dict):
            raise ValueError("expected a JSON object")
    except ValueError as exc:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        detail = f"{exc}; stderr: {stderr[:200]}" if stderr else str(exc)
        raise PriorObligationsError(64, [f"prior-obligations output is not one JSON line: {detail}"]) from exc
    if proc.returncode == 0:
        obligations = summary.get("prior_obligations")
        if (
            summary.get("valid") is True
            and summary.get("kind") == "prior-obligations"
            and isinstance(obligations, list)
            and all(_is_obligation(item) for item in obligations)
        ):
            return obligations
        raise PriorObligationsError(64, ["prior-obligations output does not match the contract"])
    if proc.returncode == 20:
        raise PriorObligationsError(20, _string_errors(summary) or ["prior-obligations rejected the prior result"])
    raise PriorObligationsError(64, [
        f"validate-review.py does not support --kind prior-obligations or failed (exit {proc.returncode})",
        *_string_errors(summary),
    ])


def run_validate_review(
    contract_dir: Path,
    kind: str,
    result_path: Path,
    expected_sha: str,
    campaign_path: Path | None = None,
    prior_path: Path | None = None,
    *, stdout_only: bool = False,
) -> tuple[int, dict[str, Any], str]:
    script = contract_dir / "validate-review.py"
    if not script.is_file():
        return 20, {"ok": False, "error": f"validate-review.py not found at {script}"}, ""
    if kind == "quality-gate" and prior_path is not None and not prior_path.is_file():
        # A prior result was bound to this run; dropping --prior would silently skip its obligations.
        return 20, {"ok": False, "error": f"prior result not found at {prior_path}"}, ""

    cmd = [
        sys.executable,
        str(script),
        "--kind",
        kind,
        "--result",
        str(result_path),
        "--expected-sha",
        expected_sha,
    ]
    if kind == "quality-gate" and campaign_path:
        cmd.extend(["--campaign", str(campaign_path)])
    if kind == "quality-gate" and prior_path is not None:
        cmd.extend(["--prior", str(prior_path)])

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    raw = (proc.stdout or proc.stderr or "").strip()
    parsed: dict[str, Any] = {}
    if raw:
        try:
            parsed = json.loads(raw.splitlines()[-1])
        except Exception:
            parsed = {"raw": raw}
    return proc.returncode, parsed, proc.stdout if stdout_only else raw
