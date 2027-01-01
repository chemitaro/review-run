"""Strict review inputs, document binding, and delivery."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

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
        source = path.resolve(strict=True)
        if not source.is_file():
            raise ValueError("not a regular file")
        raw = source.read_bytes()
        text = raw.decode("utf-8")
        obj = json.loads(text, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except (OSError, ValueError, RuntimeError) as exc:
        raise InputError(f"could not read {what} as UTF-8 JSON: {path}: {exc}") from exc
    if not isinstance(obj, dict):
        raise InputError(f"{what} JSON must be an object: {path}")
    return LoadedInput(what, source, raw, text, obj, hashlib.sha256(raw).hexdigest())


def check_packet_version(packet: LoadedInput) -> None:
    version = packet.obj.get("packet_version")
    if type(version) is not int or version != 2:
        raise InputError(f"packet_version must be the integer 2: {packet.path}")


def valid_document_path(path: Any) -> bool:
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
        if not valid_document_path(path):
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
    check_packet_version(packet)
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
        matches = valid_document_path(repository) and Path(repository).resolve() == repo_root.resolve()
    except (OSError, RuntimeError, ValueError):
        matches = False
    if not matches:
        raise InputError(f"campaign repository does not match --repo: {campaign.path}")

    entries = campaign.obj.get("authority_paths")
    if not isinstance(entries, list) or not entries:
        raise InputError(f"campaign authority_paths must be a nonempty array: {campaign.path}")
    refs = []
    for entry in entries:
        if valid_document_path(entry) and not entry.startswith("/") and ".." not in entry.split("/"):
            refs.append(DocumentRef("authority", entry, None))
        elif isinstance(entry, dict) and entry.keys() == {"path", "sha256"}:
            path, digest = entry["path"], entry["sha256"]
            if valid_document_path(path) and path.startswith("/") and len(path) > 1 and _valid_sha256(digest):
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
            "real_path": str(self.real_path),
            "pin": self.pin,
            "sha256": self.sha256,
            "git_blob": self.git_blob,
            "bytes": len(self.data),
            "encoding": "utf-8" if self.text is not None else "binary",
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


def git_commit_oid(repo_root: Path, revision: str = "HEAD") -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}"],
            cwd=repo_root, capture_output=True, encoding="ascii", errors="replace", check=False,
        )
    except (OSError, ValueError):
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def worktree_head(repo_root: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree", "HEAD"],
            cwd=repo_root, capture_output=True, encoding="ascii", errors="replace", check=False,
        )
    except (OSError, ValueError):
        return ""
    lines = proc.stdout.splitlines()
    if proc.returncode == 0 and len(lines) == 2 and lines[0] == "true":
        return lines[1]
    return ""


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


def prepare_delivery(
    docs: list[BoundDoc], review_dir: Path, round_num: int, run_id: str, inline_limit_bytes: int,
) -> None:
    snapshot_all = sum(len(doc.data) for doc in docs) > inline_limit_bytes
    snapshots = [(idx, doc) for idx, doc in enumerate(docs, 1) if snapshot_all or doc.text is None]
    if not snapshots:
        return
    root = review_dir / "spec-snapshot"
    snap_dir = root / f"round-{round_num}-{run_id}"
    created_root = created_dir = False
    try:
        try:
            root.mkdir()
            created_root = True
        except FileExistsError:
            pass
        snap_dir.mkdir()
        created_dir = True
        for idx, doc in snapshots:
            dest = snap_dir / f"{idx:02d}-{doc.ref.role}-{doc.real_path.name}"
            with dest.open("xb") as stream:
                stream.write(doc.data)
            doc.delivery = "snapshot"
            doc.snapshot_path = dest
    except OSError as exc:
        if created_dir:
            shutil.rmtree(snap_dir, ignore_errors=True)
        if created_root:
            with suppress(OSError):
                root.rmdir()
        raise BindingError(f"could not prepare specification snapshot: {exc}") from exc


def spec_set_sha256(docs: list[BoundDoc]) -> str:
    digests = sorted({doc.sha256 for doc in docs})
    return hashlib.sha256(("\n".join(digests) + "\n").encode("ascii")).hexdigest()


def binding_record(source: LoadedInput, docs: list[BoundDoc]) -> dict[str, Any]:
    return {
        "spec_binding_version": 2,
        "spec_binding_source": {"type": source.type, "path": str(source.path), "sha256": source.sha256},
        "spec_set_sha256": spec_set_sha256(docs),
        "spec_bindings": [doc.to_binding() for doc in docs],
    }


def _previous_bindings(meta: dict[str, Any]) -> dict[tuple[str, str], str]:
    version, validation, bindings = (
        meta.get("spec_binding_version"), meta.get("validation_exit_code"), meta.get("spec_bindings"),
    )
    if type(version) is not int or version != 2 or type(validation) is not int or validation not in (0, 10):
        return {}
    if not isinstance(bindings, list):
        return {}
    previous = {}
    for entry in bindings:
        if not isinstance(entry, dict):
            return {}
        role, path, digest = entry.get("role"), entry.get("path"), entry.get("sha256")
        if not isinstance(role, str) or role not in DOCUMENT_ROLES or not valid_document_path(path) or not _valid_sha256(digest):
            return {}
        previous[role, path] = digest
    return previous


def render_spec_section(docs: list[BoundDoc], prev_meta: dict[str, Any], is_resuming: bool) -> str:
    previous = _previous_bindings(prev_meta) if is_resuming else {}
    current = {(doc.ref.role, doc.ref.path) for doc in docs}
    lines = ["## 参照仕様書（正本・固定済み）"]

    if docs:
        lines.append(
            "今回の参照仕様書は、expected_sha の Git blob または指定の SHA-256 と review-run が起動前に照合済み。"
            "写しがある場合は照合したものと同じバイト列です。本文を省略した文書も今回照合しています。"
            "SHA-256 の再計算は不要で、計算できなくても照合失敗ではない。"
            "repository・branch・expected_sha・worktree を確認し、文書を含め実際に不一致を見つけたら中止して報告してください。"
        )

    for d in docs:
        if previous.get((d.ref.role, d.ref.path)) == d.sha256:
            lines.append(f"- `{d.ref.path}` ({d.ref.role}): 前回から変更なし（sha256={d.sha256}、本文を省略）")
            continue
        if d.snapshot_path is not None:
            lines.append(
                f"- `{d.ref.path}` ({d.ref.role}, {len(d.data)} bytes, sha256=`{d.sha256}`): "
                f"ローカルのスナップショット `{d.snapshot_path}` を Read で読む（このファイルが根拠）"
            )
        elif d.text is not None:
            longest = max((len(run) for run in re.findall(r"`+", d.text)), default=0)
            fence = "`" * max(3, longest + 1)
            lines.append(
                f"### [{d.ref.role}] `{d.ref.path}` (sha256: `{d.sha256}`, {d.pin})\n"
                f"{fence}\n{d.text}\n{fence}"
            )
    removed = [f"- `{path}` ({role})" for role, path in previous if (role, path) not in current]
    if removed:
        lines.append("### 現在の根拠ではない文書\n前回のレビューで渡したが、今回の一覧には無い。根拠にしない。\n" + "\n".join(removed))
    return "\n\n".join(lines)
