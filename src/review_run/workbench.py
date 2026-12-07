"""Safe .workbench resolution via use-workbench ensure."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path


def default_use_workbench_script() -> Path:
    env = os.environ.get("USE_WORKBENCH_SCRIPT")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".agents" / "skills" / "use-workbench" / "scripts" / "use-workbench"


def ensure_review_dir(
    repo_root: Path,
    kind: str,
    slug: str | None = None,
    review_dir: Path | None = None,
    use_workbench_script: Path | None = None,
) -> Path:
    """Resolve and safely create the review directory inside a Git-ignored .workbench.

    Delegates discovery and creation to `use-workbench ensure` so `.workbench` gets
    a self-ignored `.gitignore` (`*`) when absent and unsafe/tracked/ambiguous targets
    fail hard instead of making `git status` dirty.
    """
    script = use_workbench_script or default_use_workbench_script()
    kind_dir = {
        "spec": "spec-review",
        "code": "code-review",
        "quality-gate": "final-quality-gate",
    }[kind]

    rel_target: str
    if review_dir is not None:
        rd = review_dir.resolve()
        # Check if review_dir is under <repo>/.workbench/...
        wb_prefix = (repo_root / ".workbench").resolve()
        try:
            rel_inside = rd.relative_to(wb_prefix)
            rel_target = str(rel_inside / "latest.meta.json")
        except ValueError:
            # Allow explicit non-repo temp dirs (e.g. /tmp in tests) only if outside repo_root
            try:
                rd.relative_to(repo_root.resolve())
                raise RuntimeError(
                    f"--review-dir ({rd}) is inside repository {repo_root} but outside .workbench; "
                    "place review files under .workbench/ or omit --review-dir."
                )
            except ValueError:
                rd.mkdir(parents=True, exist_ok=True)
                return rd
    else:
        safe_slug = slug or "default"
        rel_target = f"{kind_dir}/{safe_slug}/latest.meta.json"

    if not script.is_file():
        # Fallback: create .workbench with self-ignored .gitignore if script is missing
        wb = repo_root / ".workbench"
        wb.mkdir(parents=True, exist_ok=True)
        gi = wb / ".gitignore"
        if not gi.exists():
            gi.write_text("*\n", encoding="utf-8")
        target_dir = (wb / rel_target).parent
        target_dir.mkdir(parents=True, exist_ok=True)
        return target_dir

    proc = subprocess.run(
        [str(script), "ensure", "--start", str(repo_root), "--target", rel_target, "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        msg = proc.stderr.strip() or proc.stdout.strip() or f"use-workbench ensure failed (exit {proc.returncode})"
        raise RuntimeError(f"Workbench resolution failed (exit {proc.returncode}): {msg}")

    wb_root_str = ""
    try:
        parsed = json.loads(proc.stdout)
        wb_root_str = parsed.get("workbench") or parsed.get("workbench_root") or parsed.get("path") or ""
    except Exception:
        wb_root_str = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""

    wb_root = Path(wb_root_str) if wb_root_str else (repo_root / ".workbench")
    target_dir = (wb_root / rel_target).parent
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir
