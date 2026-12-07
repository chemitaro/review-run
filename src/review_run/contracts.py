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


def run_validate_review(
    contract_dir: Path,
    kind: str,
    result_path: Path,
    expected_sha: str,
    campaign_path: Path | None = None,
    prior_path: Path | None = None,
) -> tuple[int, dict[str, Any], str]:
    script = contract_dir / "validate-review.py"
    if not script.is_file():
        return 20, {"ok": False, "error": f"validate-review.py not found at {script}"}, ""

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
    if kind == "quality-gate" and prior_path and prior_path.is_file():
        cmd.extend(["--prior", str(prior_path)])

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    raw = (proc.stdout or proc.stderr or "").strip()
    parsed: dict[str, Any] = {}
    if raw:
        try:
            parsed = json.loads(raw.splitlines()[-1])
        except Exception:
            parsed = {"raw": raw}
    return proc.returncode, parsed, raw
