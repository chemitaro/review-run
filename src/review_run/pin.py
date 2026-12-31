"""Build pinned document lists for review packets and campaigns."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from .contracts import get_worktree_digest, resolve_contract_dir
from .runner import next_round_output
from .spec_loader import (
    DOCUMENT_ROLES, BindingError, InputError, check_packet_version, packet_document_entries,
    read_document, read_git_blob, read_strict_json, resolve_document, valid_document_path, worktree_head,
)

DIRECTORY_ROLES = ("requirement", "design", "plan", "spec")
DIRECTORY_NAMES = {f"{role}{suffix}": role for role in DIRECTORY_ROLES for suffix in (".cue", ".md")}


def _doc_argument(value: str, authority_paths: bool) -> tuple[str, str]:
    role, separator, path = value.partition("=")
    if separator and role in DOCUMENT_ROLES:
        return role, path
    if authority_paths:
        return "authority", value
    raise InputError(f"--doc requires ROLE=PATH with a known role: {value!r}")


def _directory_documents(directory: Path) -> list[tuple[str, str]]:
    if not directory.is_dir():
        raise InputError(f"--dir is not a directory: {directory}")
    files = {entry.name: entry for entry in directory.iterdir() if entry.is_file()}
    for name in sorted(files.keys() - DIRECTORY_NAMES.keys()):
        print(f"review-run pin: skipped {files[name]}", file=sys.stderr)
    documents = [(role, str(files[name])) for name, role in DIRECTORY_NAMES.items() if name in files]
    if not documents:
        raise InputError(f"--dir contains no specification files: {directory}")
    return documents


def _classify(repo_root: Path, head: str, path: Path, real: Path) -> tuple[str, str | None]:
    data = read_document(real)
    if head and real.is_relative_to(repo_root) and Path(os.path.abspath(path)) == real:
        if not any(item.is_symlink() for item in (path, *path.parents)):
            relative = real.relative_to(repo_root).as_posix()
            blob = read_git_blob(repo_root, head, relative)
            if blob is not None and blob[1] == data:
                return relative, None
    if not valid_document_path(str(real)):
        raise InputError(f"resolved document path contains a line break: {str(real)!r}")
    return str(real), hashlib.sha256(data).hexdigest()


def _refresh_worktree(contents: dict[str, Any], repo_root: Path, head: str, packet_path: Path) -> None:
    if "expected_sha" in contents:
        if not head:
            raise InputError("cannot refresh expected_sha without a Git HEAD")
        contents["expected_sha"] = head
    if contents.get("worktree") not in ("clean", "dirty") and "worktree_digest" not in contents:
        return

    # Writing a tracked or unignored packet would immediately invalidate its own binding.
    target = packet_path.parent.resolve() / packet_path.name
    if target.is_relative_to(repo_root) and subprocess.run(
        ["git", "check-ignore", "-q", "--", str(target)], cwd=repo_root, capture_output=True,
    ).returncode:
        raise InputError("put the packet in a Git-ignored directory or outside the worktree before pinning its state")

    raw = get_worktree_digest(resolve_contract_dir(), repo_root)
    state = json.loads(raw) if raw else None
    if (not isinstance(state, dict) or not head or state.get("head") != head
            or not isinstance(state.get("dirty"), bool)):
        raise InputError("could not determine worktree state at HEAD from worktree-digest.py")
    if contents.get("worktree") in (None, "clean", "dirty"):
        contents["worktree"] = "dirty" if state["dirty"] else "clean"
    if state["dirty"]:
        digest = state.get("digest")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise InputError("invalid digest from worktree-digest.py")
        contents["worktree_digest"] = digest
    else:
        contents.pop("worktree_digest", None)


def _refresh_output(contents: dict[str, Any]) -> None:
    output = contents.get("output_path")
    if not isinstance(output, str) or not re.fullmatch(r"round-[1-9]\d*\.json", Path(output).name):
        return
    review_dir = Path(output).parent
    if os.path.lexists(review_dir / "snapshot-series"):
        # Google counts reservations even when they never produced a result file.
        from .google import Series, Stop

        try:
            state = Series(review_dir).state
            number = len(state["rounds"]) + 1
        except (Stop, KeyError, TypeError, ValueError) as exc:
            raise InputError("cannot determine next round from Google review series") from exc
        next_output = review_dir / f"round-{number}.json"
    else:
        _, next_output = next_round_output(review_dir)
    contents["output_path"] = str(next_output)


def _write_packet(path: Path, contents: dict[str, Any]) -> None:
    serialized = json.dumps(contents, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    temp_path = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temp_path = Path(stream.name)
            stream.write(serialized)
        os.replace(temp_path, path)
        temp_path = None
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def pin_documents(
    repo: str | None, docs: list[str], dirs: list[str], output_format: str,
    packet_file: str | None, replace: bool, dry_run: bool,
) -> dict[str, Any] | list[Any]:
    if not repo:
        raise InputError("--repo is required")
    if not docs and not dirs:
        raise InputError("at least one --doc or --dir is required")
    if output_format not in ("packet", "authority-paths"):
        raise InputError("--format must be packet or authority-paths")
    authority_paths = output_format == "authority-paths"
    if authority_paths and (packet_file is not None or replace):
        raise InputError("--packet and --replace are only valid with --format packet")
    if not authority_paths and not packet_file:
        raise InputError("--packet is required with --format packet")

    repo_root = Path(repo).expanduser().resolve()
    if not repo_root.is_dir():
        raise InputError(f"--repo is not a directory: {repo_root}")
    head = worktree_head(repo_root)
    entries = [_doc_argument(value, authority_paths) for value in docs]
    for directory in dirs:
        entries.extend(_directory_documents(repo_root / directory))

    packet_path = Path(packet_file).expanduser().absolute() if packet_file else None
    contents: dict[str, Any] = {"packet_version": 2}
    existing = []
    seen: set[Path] = set()
    if packet_path is not None and os.path.lexists(packet_path):
        packet = read_strict_json(packet_path, "packet")
        if "packet_version" in packet.obj:
            check_packet_version(packet)
            contents = packet.obj.copy()
        else:
            contents.update(packet.obj)
        refs = packet_document_entries(contents.get("documents", []))
        if not replace:
            existing = contents.get("documents", [])
            for ref in refs:
                try:
                    seen.add(resolve_document(repo_root / ref.path))
                except InputError:
                    continue

    added = []
    for role, raw in entries:
        if not valid_document_path(raw):
            raise InputError(f"invalid document path: {raw!r}")
        path = repo_root / raw
        real = resolve_document(path)
        if real in seen:
            raise InputError(f"duplicate specification document: {raw!r} resolves to {real}")
        seen.add(real)
        try:
            fixed_path, digest = _classify(repo_root, head, path, real)
        except BindingError as exc:
            raise InputError(str(exc)) from exc
        record = {"path": fixed_path}
        if not authority_paths:
            record["role"] = role
        if digest is not None:
            record["sha256"] = digest
        added.append(fixed_path if authority_paths and digest is None else record)

    if authority_paths:
        return added
    assert packet_path is not None  # The arguments for packet output were checked above.
    contents["documents"] = [*existing, *added]
    if replace:
        _refresh_worktree(contents, repo_root, head, packet_path)
        _refresh_output(contents)
    if dry_run:
        return contents
    _write_packet(packet_path, contents)
    return {"ok": True, "packet": str(packet_path), "documents": added}
