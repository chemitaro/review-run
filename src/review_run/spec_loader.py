"""SpecDock & specification document resolver with SHA-256 sealing and inline/snapshot delivery."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SPEC_CANDIDATE_FILES = (
    ("requirement", "requirement.cue"),
    ("design", "design.cue"),
    ("plan", "plan.cue"),
    ("requirement", "requirement.md"),
    ("design", "design.md"),
    ("plan", "plan.md"),
    ("spec", "spec.md"),
)


@dataclass
class SpecDoc:
    role: str
    display_path: str
    real_path: Path
    sha256: str
    size_bytes: int
    delivery: str  # "inline" | "snapshot"
    snapshot_path: Path | None = None

    def to_binding(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "path": self.display_path,
            "sha256": self.sha256,
            "bytes": self.size_bytes,
            "delivery": self.delivery,
            "snapshot_path": str(self.snapshot_path) if self.snapshot_path else None,
        }


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _run_spec_dock_json(repo_root: Path, spec_dock_cmd: str, args: list[str]) -> dict[str, Any] | None:
    try:
        proc = subprocess.run(
            [spec_dock_cmd, *args],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except Exception:
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        return json.loads(proc.stdout)
    except Exception:
        return None


def _extract_scope_path(payload: dict[str, Any], repo_root: Path) -> Path | None:
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    for container in (data, data.get("result") if isinstance(data.get("result"), dict) else {}, data.get("scope") if isinstance(data.get("scope"), dict) else {}):
        if isinstance(container, dict):
            for key in ("path", "scope_path", "dir"):
                val = container.get(key)
                if isinstance(val, str) and val.strip():
                    p = Path(val)
                    return p if p.is_absolute() else (repo_root / p)
    return None


def resolve_spec_dock_scope_dir(repo_root: Path, scope_id: str, spec_dock_cmd: str) -> Path | None:
    payload = _run_spec_dock_json(repo_root, spec_dock_cmd, ["scope", "show", scope_id, "--json"])
    if not payload:
        return None
    return _extract_scope_path(payload, repo_root)


def resolve_active_spec_dock_dir(repo_root: Path, spec_dock_cmd: str) -> tuple[str | None, Path | None]:
    """Use `spec-dock active show --json` (never reading spec-dock/active/ symlinks directly)."""
    payload = _run_spec_dock_json(repo_root, spec_dock_cmd, ["active", "show", "--json"])
    if not payload:
        return None, None
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    sel = data.get("selection") if isinstance(data.get("selection"), dict) else {}
    scope_id = sel.get("scope_id")
    if not scope_id and isinstance(data.get("scope"), dict):
        scope_id = data["scope"].get("id")
    if not scope_id:
        return None, None

    p = _extract_scope_path(payload, repo_root)
    if p and p.exists():
        return str(scope_id), p
    p2 = resolve_spec_dock_scope_dir(repo_root, str(scope_id), spec_dock_cmd)
    return str(scope_id), p2


def _collect_dir_spec_files(spec_dir: Path) -> list[tuple[str, Path, str | None]]:
    found: list[tuple[str, Path, str | None]] = []
    seen_roles: set[str] = set()
    for role, fname in SPEC_CANDIDATE_FILES:
        cand = spec_dir / fname
        if cand.is_file():
            # Prefer .cue over .md for the same role if both exist
            if role in seen_roles and fname.endswith(".md"):
                continue
            seen_roles.add(role)
            found.append((role, cand, None))
    return found


def _extract_packet_or_campaign_paths(
    repo_root: Path,
    packet_path: Path | None,
    campaign_path: Path | None,
) -> list[tuple[str, Path, str | None]]:
    items: list[tuple[str, Path, str | None]] = []
    if campaign_path and campaign_path.is_file():
        try:
            camp = json.loads(campaign_path.read_text(encoding="utf-8"))
            for entry in camp.get("authority_paths") or []:
                if isinstance(entry, str):
                    p = Path(entry)
                    items.append(("authority", p if p.is_absolute() else (repo_root / p), None))
                elif isinstance(entry, dict) and entry.get("path"):
                    p = Path(entry["path"])
                    items.append(("authority", p if p.is_absolute() else (repo_root / p), entry.get("sha256")))
        except Exception:
            pass

    if packet_path and packet_path.is_file():
        text = packet_path.read_text(encoding="utf-8")
        # Support JSON packet directly or simple YAML lines like `{path: ..., role: ..., sha256: ...}`
        try:
            pkt = json.loads(text)
            if isinstance(pkt, dict):
                for doc in pkt.get("documents") or []:
                    if isinstance(doc, dict) and doc.get("path"):
                        p = Path(doc["path"])
                        items.append((str(doc.get("role") or "spec"), p if p.is_absolute() else (repo_root / p), doc.get("sha256")))
                for ap in pkt.get("authority_paths") or []:
                    if isinstance(ap, str):
                        p = Path(ap)
                        items.append(("authority", p if p.is_absolute() else (repo_root / p), None))
                    elif isinstance(ap, dict) and ap.get("path"):
                        p = Path(ap["path"])
                        items.append(("authority", p if p.is_absolute() else (repo_root / p), ap.get("sha256")))
                return items
        except Exception:
            pass

        # Lightweight YAML extraction (zero external PyYAML dependency)
        for m in re.finditer(r"\{[^}]*path:\s*([^,}\s]+)[^}]*\}", text):
            block = m.group(0)
            raw_path = m.group(1).strip("'\"")
            role_m = re.search(r"role:\s*([^,}\s]+)", block)
            sha_m = re.search(r"sha256:\s*([0-9a-fA-F]{64})", block)
            p = Path(raw_path)
            items.append((
                role_m.group(1).strip("'\"") if role_m else "spec",
                p if p.is_absolute() else (repo_root / p),
                sha_m.group(1) if sha_m else None,
            ))
    return items


def resolve_spec_documents(
    repo_root: Path,
    review_dir: Path,
    spec_scope: str | None = None,
    spec_dir: Path | None = None,
    authority_paths: list[Path] | None = None,
    packet_path: Path | None = None,
    campaign_path: Path | None = None,
    auto_spec: bool = True,
    spec_dock_cmd: str = "spec-dock",
    inline_limit_bytes: int = 120_000,
) -> tuple[list[SpecDoc], str | None]:
    """Resolve spec files, verify any expected sha256, and choose inline vs snapshot delivery."""
    raw_entries: list[tuple[str, Path, str | None]] = []
    resolved_scope_id: str | None = spec_scope

    if spec_scope:
        sdir = resolve_spec_dock_scope_dir(repo_root, spec_scope, spec_dock_cmd)
        if not sdir or not sdir.exists():
            raise RuntimeError(f"Could not resolve SpecDock scope '{spec_scope}' via `{spec_dock_cmd} scope show`")
        raw_entries.extend(_collect_dir_spec_files(sdir))
    elif spec_dir:
        sdir = spec_dir if spec_dir.is_absolute() else (repo_root / spec_dir)
        if not sdir.is_dir():
            raise RuntimeError(f"--spec-dir does not exist: {sdir}")
        raw_entries.extend(_collect_dir_spec_files(sdir))
    elif auto_spec and (repo_root / "spec-dock").exists():
        sid, sdir = resolve_active_spec_dock_dir(repo_root, spec_dock_cmd)
        if sid and sdir and sdir.exists():
            resolved_scope_id = sid
            raw_entries.extend(_collect_dir_spec_files(sdir))

    raw_entries.extend(_extract_packet_or_campaign_paths(repo_root, packet_path, campaign_path))
    for ap in authority_paths or []:
        p = ap if ap.is_absolute() else (repo_root / ap)
        raw_entries.append(("authority", p, None))

    # Deduplicate by resolved real path and verify expected sha256
    docs: list[SpecDoc] = []
    seen_real: set[Path] = set()
    for role, path, expected_sha in raw_entries:
        if not path.is_file():
            continue
        rp = path.resolve()
        actual_sha = sha256_file(rp)
        if expected_sha and actual_sha != expected_sha:
            raise RuntimeError(
                f"SHA-256 mismatch for {path}: expected {expected_sha}, actual {actual_sha}"
            )
        if rp in seen_real:
            continue
        seen_real.add(rp)
        try:
            disp = str(path.relative_to(repo_root))
        except ValueError:
            disp = str(path)
        docs.append(SpecDoc(
            role=role,
            display_path=disp,
            real_path=rp,
            sha256=actual_sha,
            size_bytes=rp.stat().st_size,
            delivery="inline",
        ))

    total_bytes = sum(d.size_bytes for d in docs)
    if total_bytes > inline_limit_bytes and docs:
        snap_dir = review_dir / "spec-snapshot"
        snap_dir.mkdir(parents=True, exist_ok=True)
        for idx, d in enumerate(docs, 1):
            dest = snap_dir / f"{idx:02d}-{d.role}-{d.real_path.name}"
            shutil.copyfile(d.real_path, dest)
            d.delivery = "snapshot"
            d.snapshot_path = dest

    return docs, resolved_scope_id


def render_spec_section(
    docs: list[SpecDoc],
    prev_bindings: list[dict[str, Any]] | None = None,
    is_resuming: bool = False,
) -> str:
    if not docs:
        return ""
    prev_by_path = {b.get("path"): b.get("sha256") for b in (prev_bindings or []) if isinstance(b, dict)}
    lines = ["## 参照仕様書（正本・SHA256自動固定）"]

    for d in docs:
        if is_resuming and prev_by_path.get(d.display_path) == d.sha256:
            lines.append(f"- `{d.display_path}` ({d.role}, sha256=`{d.sha256[:12]}`): 前回から変更なし（再掲省略）")
            continue
        if d.delivery == "snapshot" and d.snapshot_path:
            lines.append(
                f"- `{d.display_path}` ({d.role}, {d.size_bytes:,} bytes, sha256=`{d.sha256[:12]}`): "
                f"大型ファイルのためローカルスナップショット `{d.snapshot_path}` を `Read` で参照してください。"
            )
        else:
            content = d.real_path.read_text(encoding="utf-8", errors="replace").strip()
            ext = d.real_path.suffix.lstrip(".") or "text"
            lines.append(
                f"### [{d.role}] `{d.display_path}` (sha256: `{d.sha256[:12]}`)\n"
                f"```{ext}\n{content}\n```"
            )
    return "\n\n".join(lines)
