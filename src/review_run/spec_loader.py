"""SpecDock & specification document resolver with SHA-256 sealing and inline/snapshot delivery."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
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


class SpecInputError(RuntimeError):
    pass


class InputError(SpecInputError):
    pass


class BindingError(Exception):
    pass


@dataclass(frozen=True)
class LoadedInput:
    type: str
    path: Path
    raw: bytes
    text: str
    obj: dict[str, Any]
    sha256: str


@dataclass(frozen=True)
class DocumentRef:
    role: str
    path: str
    sha256: str | None


DOCUMENT_ROLES = frozenset({"requirement", "design", "plan", "spec", "decision", "authority"})


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant {value}")


def read_strict_json(path: Path, what: str) -> LoadedInput:
    try:
        if not path.is_file():
            raise InputError(f"{what} is not a file: {path}")
        raw = path.read_bytes()
        text = raw.decode("utf-8")
        obj = json.loads(text, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except (OSError, ValueError, RecursionError) as exc:
        raise InputError(f"could not read {what} as UTF-8 JSON: {path}: {exc}") from exc
    if not isinstance(obj, dict):
        raise InputError(f"{what} JSON must be an object: {path}")
    return LoadedInput(what, path, raw, text, obj, hashlib.sha256(raw).hexdigest())


def _check_packet_version(packet: LoadedInput) -> None:
    version = packet.obj.get("packet_version")
    if type(version) is not int or version != 2:
        raise InputError(f"packet_version must be the integer 2: {packet.path}")


def _valid_path(path: Any) -> bool:
    return isinstance(path, str) and bool(path) and not any(char in path for char in "\r\n\0")


def _valid_sha256(digest: Any) -> bool:
    return isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest) is not None


def packet_document_entries(entries: Any) -> list[DocumentRef]:
    if not isinstance(entries, list):
        raise InputError("documents must be an array")
    refs = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise InputError("each documents entry must be an object")
        extra_keys = entry.keys() - {"path", "role", "sha256"}
        if extra_keys:
            raise InputError(f"unknown documents keys: {', '.join(sorted(extra_keys))}")
        path, role, digest = entry.get("path"), entry.get("role"), entry.get("sha256")
        if not _valid_path(path):
            raise InputError("documents path must be a nonempty string without line breaks")
        if not isinstance(role, str) or role not in DOCUMENT_ROLES:
            raise InputError(f"invalid documents role: {role!r}")
        if "sha256" in entry and not _valid_sha256(digest):
            raise InputError(f"invalid sha256 for documents path {path!r}")
        refs.append(DocumentRef(role, path, digest))
    return refs


def packet_documents(packet: LoadedInput | None, kind: str) -> list[DocumentRef]:
    if packet is None:
        if kind != "quality-gate":
            raise InputError(f"--packet is required for {kind} review")
        return []
    _check_packet_version(packet)
    if "authority_paths" in packet.obj:
        raise InputError("packet authority_paths is unsupported; use documents with role: decision or authority")
    if kind == "quality-gate":
        if "documents" in packet.obj:
            raise InputError("quality-gate packet must not include documents; use campaign authority_paths")
        return []
    refs = packet_document_entries(packet.obj.get("documents"))
    if not refs:
        raise InputError("documents must contain at least one entry")
    return refs


def campaign_documents(campaign: LoadedInput, repo_root: Path) -> list[DocumentRef]:
    repository = campaign.obj.get("repository")
    try:
        matches = _valid_path(repository) and Path(repository).resolve() == repo_root.resolve()
    except (OSError, RuntimeError, ValueError):
        matches = False
    if not matches:
        raise InputError(f"campaign repository does not match --repo: {campaign.path}")

    entries = campaign.obj.get("authority_paths")
    if not isinstance(entries, list) or not entries:
        raise InputError(f"campaign authority_paths must be a nonempty array: {campaign.path}")
    refs = []
    for entry in entries:
        if _valid_path(entry) and not entry.startswith("/") and ".." not in entry.split("/"):
            refs.append(DocumentRef("authority", entry, None))
        elif isinstance(entry, dict) and entry.keys() == {"path", "sha256"}:
            path, digest = entry["path"], entry["sha256"]
            if _valid_path(path) and path.startswith("/") and len(path) > 1 and _valid_sha256(digest):
                refs.append(DocumentRef("authority", path, digest))
                continue
            raise InputError(f"campaign authority_paths requires an absolute path and SHA-256: {campaign.path}")
        else:
            raise InputError(f"invalid campaign authority_paths entry: {campaign.path}")
    return refs


def read_spec_input(path: Path, label: str) -> str:
    try:
        if not path.is_file():
            raise SpecInputError(f"{label} is not a file: {path}")
        with path.open(encoding="utf-8", newline="") as stream:
            return stream.read()
    except (OSError, UnicodeError) as exc:
        raise SpecInputError(f"could not read {label}: {path}: {exc}") from exc


@dataclass
class BoundDoc:
    ref: DocumentRef
    real_path: Path
    pin: str
    data: bytes
    sha256: str
    git_blob: str | None
    text: str | None
    delivery: str = "inline"
    snapshot_path: Path | None = None

    def to_binding(self) -> dict[str, Any]:
        return {
            "role": self.ref.role,
            "path": self.ref.path,
            "sha256": self.sha256,
            "bytes": len(self.data),
            "delivery": self.delivery,
            "snapshot_path": str(self.snapshot_path) if self.snapshot_path else None,
        }


def resolve_document(path: Path) -> Path:
    try:
        real = path.resolve(strict=True)
        if real.is_file():
            return real
    except FileNotFoundError:
        pass
    except (OSError, RuntimeError, ValueError) as exc:
        raise InputError(f"could not resolve document {path!s}: {exc}") from exc
    raise InputError(f"specification input is not a file: {path}")


def read_document(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except (OSError, ValueError) as exc:
        raise InputError(f"could not read specification input: {path}: {exc}") from exc


def read_git_blob(repo_root: Path, commit: str, path: str) -> tuple[str, bytes] | None:
    try:
        tree = subprocess.run(
            ["git", "--literal-pathspecs", "ls-tree", "-z", commit, "--", path],
            cwd=repo_root, capture_output=True, check=True,
        ).stdout
        if not tree:
            return None
        entry, found_path = tree.removesuffix(b"\0").split(b"\t", 1)
        mode, object_type, oid = entry.split()
        if found_path != os.fsencode(path) or object_type != b"blob" or mode not in (b"100644", b"100755"):
            return None
        blob = oid.decode("ascii")
        data = subprocess.run(
            ["git", "cat-file", "blob", blob], cwd=repo_root, capture_output=True, check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        raise BindingError(f"could not read {path!r} at {commit}: {exc}") from exc
    return blob, data


def bind_documents(refs: list[DocumentRef], repo_root: Path, expected_sha: str) -> list[BoundDoc]:
    repo_real = repo_root.resolve()
    seen: set[Path] = set()
    docs = []
    for ref in refs:
        if ref.sha256 is None and set(ref.path.split("/")) & {"", ".", ".."}:
            raise InputError(f"commit pin requires a repository-relative path: {ref.path!r}")
        candidate = repo_real / ref.path
        real = resolve_document(candidate)
        if real in seen:
            raise InputError(f"duplicate specification document: {ref.path!r} resolves to {real}")
        seen.add(real)
        data = read_document(real)
        digest = hashlib.sha256(data).hexdigest()
        git_blob = None
        if ref.sha256 is None:
            blob = read_git_blob(repo_real, expected_sha, ref.path) if candidate == real else None
            if blob is None:
                raise BindingError(f"{ref.path!r} is not a regular file at {expected_sha}; pin it by sha256")
            git_blob, committed = blob
            if committed != data:
                raise BindingError(f"{ref.path!r} working tree differs from {expected_sha}; pin it by sha256")
        elif ref.sha256 != digest:
            raise BindingError(f"SHA-256 mismatch for {ref.path}: expected {ref.sha256}, actual {digest}")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        pin = "commit" if ref.sha256 is None else "sha256"
        docs.append(BoundDoc(ref, real, pin, data, digest, git_blob, text))
    return docs


def _extract_scope_path(payload: Any, repo_root: Path) -> Path | None:
    if not isinstance(payload, dict):
        return None
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    result = data.get("result")
    nested_scope = result.get("scope") if isinstance(result, dict) else None
    for container in (data, result, data.get("scope"), nested_scope):
        if isinstance(container, dict):
            for key in ("path", "scope_path", "dir"):
                value = container.get(key)
                if isinstance(value, str) and value.strip():
                    return repo_root / value
    return None


def resolve_spec_dock_scope_dir(repo_root: Path, scope_id: str, spec_dock_cmd: str) -> Path:
    command = [spec_dock_cmd, "scope", "show", scope_id, "--json"]
    context = f"could not resolve SpecDock scope '{scope_id}': `{shlex.join(command)}`"
    searched = "searched data.path, data.result.path, data.result.scope.path, data.scope.path"
    try:
        proc = subprocess.run(command, cwd=repo_root, capture_output=True, timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SpecInputError(f"{context} exit unavailable; {searched}; {exc}") from exc

    diagnostic = f"{context} exit {proc.returncode}; {searched}"
    stderr = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()
    if stderr:
        diagnostic += f"; stderr: {stderr[0][:200]}"
    if proc.returncode != 0:
        raise SpecInputError(diagnostic)
    try:
        payload = json.loads(proc.stdout)
    except (json.JSONDecodeError, UnicodeError) as exc:
        raise SpecInputError(f"{diagnostic}; invalid JSON: {exc}") from exc
    path = _extract_scope_path(payload, repo_root)
    if path is None:
        raise SpecInputError(f"{diagnostic}; no scope path found")
    try:
        if not path.is_dir():
            raise SpecInputError(f"{diagnostic}; scope path is not a directory: {path}")
    except OSError as exc:
        raise SpecInputError(f"{diagnostic}; could not read scope path: {path}: {exc}") from exc
    return path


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


def _campaign_paths(repo_root: Path, campaign_path: Path) -> list[tuple[str, Path, str | None]]:
    try:
        campaign = json.loads(read_spec_input(campaign_path, "--campaign"))
    except json.JSONDecodeError as exc:
        raise SpecInputError(f"invalid campaign JSON: {campaign_path}: {exc}") from exc
    if not isinstance(campaign, dict):
        raise SpecInputError(f"campaign JSON must be an object: {campaign_path}")
    entries = campaign.get("authority_paths", [])
    if not isinstance(entries, list):
        raise SpecInputError(f"campaign authority_paths must be an array: {campaign_path}")
    items = []
    for entry in entries:
        if isinstance(entry, str):
            items.append(("authority", repo_root / entry, None))
        elif isinstance(entry, dict) and isinstance(entry.get("path"), str):
            items.append(("authority", repo_root / entry["path"], entry.get("sha256")))
        else:
            raise SpecInputError(f"campaign authority_paths entry requires a path: {campaign_path}")
    return items


def _packet_format_error(path: Path, reason: str) -> SpecInputError:
    return SpecInputError(
        f"packet format could not be read: {path}: {reason}. Use one-line {{path: ..., role: ...}} entries or a JSON packet."
    )


def _json_packet_paths(
    repo_root: Path, packet_path: Path, packet: Any, strict: bool,
) -> list[tuple[str, Path, str | None]]:
    if not isinstance(packet, dict):
        if strict:
            raise _packet_format_error(packet_path, "JSON packet must be an object")
        return []
    items = []
    for key, default_role in (("documents", "spec"), ("authority_paths", "authority")):
        entries = packet.get(key, [])
        if not isinstance(entries, list):
            if strict:
                raise _packet_format_error(packet_path, f"{key} must be an array")
            continue
        for entry in entries:
            if key == "authority_paths" and isinstance(entry, str):
                items.append(("authority", repo_root / entry, None))
            elif isinstance(entry, dict) and isinstance(entry.get("path"), str):
                role = str(entry.get("role") or default_role) if key == "documents" else "authority"
                items.append((role, repo_root / entry["path"], entry.get("sha256")))
            elif strict:
                raise _packet_format_error(packet_path, f"{key} entry requires a path")
    return items


def _yaml_packet_paths(
    repo_root: Path, packet_path: Path, text: str, strict: bool,
) -> list[tuple[str, Path, str | None]]:
    # Recognize only the supported flow forms, without adding a YAML dependency.
    body = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    flow_pattern = (
        r"\{[^{}\n]*(?<![\w-])path\s*:[ \t]*([^,}\s]+)[^{}\n]*\}"
        if strict else r"\{[^}]*path:\s*([^,}\s]+)[^}]*\}"
    )
    matches = list(re.finditer(flow_pattern, body))
    if strict and len(re.findall(r"(?<![\w-])path\s*:", body)) > len(matches):
        raise _packet_format_error(packet_path, "some document paths are outside a one-line flow entry")
    items = []
    for match in matches:
        block = match.group(0)
        role = re.search(r"role:\s*([^,}\s]+)", block)
        digest = re.search(r"sha256:\s*([0-9a-fA-F]{64})", block)
        items.append((
            role.group(1).strip("'\"") if role else "spec",
            repo_root / match.group(1).strip("'\""),
            digest.group(1) if digest else None,
        ))

    if strict:
        for authority in re.finditer(r"^\s*authority_paths[ \t]*:([^\n]*)", body, flags=re.MULTILINE):
            flow = re.fullmatch(r"\s*\[([^\]]*)\]\s*(?:#.*)?", authority.group(1))
            if flow is None:
                raise _packet_format_error(packet_path, "authority_paths requires a one-line flow array")
            for entry in flow.group(1).split(","):
                raw_path = entry.strip().strip("'\"")
                if raw_path:
                    items.append(("authority", repo_root / raw_path, None))
    return items


def _has_document_content(path: Path) -> bool:
    try:
        with path.open(encoding="utf-8") as stream:
            return any(line.strip() for line in stream)
    except UnicodeDecodeError:
        # Existing delivery supports non-UTF-8 documents as snapshots or decoded with replacement.
        return True
    except OSError as exc:
        raise SpecInputError(f"could not read specification input: {path}: {exc}") from exc


def prepare_legacy_delivery(docs: list[BoundDoc], review_dir: Path, inline_limit_bytes: int) -> None:
    if sum(len(doc.data) for doc in docs) > inline_limit_bytes:
        snap_dir = review_dir / "spec-snapshot"
        snap_dir.mkdir(parents=True, exist_ok=True)
        for idx, doc in enumerate(docs, 1):
            dest = snap_dir / f"{idx:02d}-{doc.ref.role}-{doc.real_path.name}"
            dest.write_bytes(doc.data)
            doc.delivery = "snapshot"
            doc.snapshot_path = dest


def render_spec_section(
    docs: list[BoundDoc],
    prev_bindings: list[dict[str, Any]] | None = None,
    is_resuming: bool = False,
) -> str:
    if not docs:
        return ""
    prev_by_path = {b.get("path"): b.get("sha256") for b in (prev_bindings or []) if isinstance(b, dict)}
    lines = ["## 参照仕様書（正本・SHA256自動固定）"]

    for d in docs:
        if is_resuming and prev_by_path.get(d.ref.path) == d.sha256:
            lines.append(f"- `{d.ref.path}` ({d.ref.role}, sha256=`{d.sha256[:12]}`): 前回から変更なし（再掲省略）")
            continue
        if d.delivery == "snapshot" and d.snapshot_path:
            lines.append(
                f"- `{d.ref.path}` ({d.ref.role}, {len(d.data):,} bytes, sha256=`{d.sha256[:12]}`): "
                f"大型ファイルのためローカルスナップショット `{d.snapshot_path}` を `Read` で参照してください。"
            )
        else:
            content = d.real_path.read_text(encoding="utf-8", errors="replace").strip()
            ext = d.real_path.suffix.lstrip(".") or "text"
            lines.append(
                f"### [{d.ref.role}] `{d.ref.path}` (sha256: `{d.sha256[:12]}`)\n"
                f"```{ext}\n{content}\n```"
            )
    return "\n\n".join(lines)
