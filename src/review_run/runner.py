"""Core review execution engine: API-credit-first, subscription fallback, auto-resume."""

from __future__ import annotations

import json
import math
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any, NoReturn
from uuid import uuid4

from .circuit import (
    DEFAULT_RECHECK_SECONDS, close_circuit, is_circuit_open, is_quota_exhausted_error, record_api_credit, trip_circuit,
)
from .config import DEFAULT_API_BACKEND, resolve_secret_value
from .contracts import (
    PriorObligationsError, fetch_prior_obligations, get_worktree_digest, method_path_for, run_validate_review,
    schema_path_for,
)
from .spec_loader import (
    BindingError, BoundDoc, InputError, LoadedInput, SpecInputError, bind_documents, binding_record, campaign_documents,
    git_commit_oid, packet_documents, prepare_delivery, read_spec_input, read_strict_json, render_spec_section, worktree_head,
)

PACKAGE_ROOT = Path(__file__).resolve().parent
PI_EXTENSION_PATH = PACKAGE_ROOT / "pi_extensions" / "readonly_git.ts"
PI_THINKING_EXTENSION_PATH = PACKAGE_ROOT / "pi_extensions" / "anthropic_thinking.ts"


@dataclass
class RunConfig:
    kind: str  # spec | code | quality-gate
    repo_root: Path
    review_dir: Path
    contract_dir: Path
    packet_path: Path | None
    campaign_path: Path | None
    output_path: Path | None
    provider: str  # auto | anthropic | openai
    billing: str  # auto | api-only | sub-only
    model: str | None
    effort: str | None
    default_effort: str
    provider_models: dict[str, str]
    provider_efforts: dict[str, str]
    fresh: bool
    resume_target: str | None  # None (default: fresh), "latest", or explicit session_id
    with_prior: bool
    response_note: Path | None
    expected_sha: str | None
    validate: bool
    claude_cmd: str
    codex_cmd: str
    anthropic_key_env: str
    openai_key_env: str
    env_file: Path | None = None
    inline_limit_bytes: int = 120_000
    provider_billing: dict[str, str] = field(default_factory=dict)
    provider_api_backends: dict[str, str] = field(default_factory=dict)
    no_response_note: bool = False
    pi_cmd: str = "pi"
    backend: str | None = None
    preview: bool = False
    approve_input: str | None = None
    gemini_cmd: str | None = None
    google_arguments: str | None = None
    queue_ticket: str | None = None
    circuit_recheck_seconds: float = DEFAULT_RECHECK_SECONDS


@dataclass(frozen=True)
class Candidate:
    provider: str
    billing_tier: str
    model: str | None
    effort: str | None
    backend: str
    skip_reason: str | None = None

    def record(self, mode: str | None, outcome: str, reason: str | None, exit_code: int | None) -> dict[str, Any]:
        return {
            "provider": self.provider, "backend": self.backend, "billing_tier": self.billing_tier,
            "model": self.model, "effort": self.effort,
            "mode": mode, "outcome": outcome, "reason_code": reason, "cli_exit_code": exit_code,
        }


@dataclass
class InvokeResult:
    payload: dict[str, Any] | None = None
    session_id: str | None = None
    usage: dict[str, Any] | None = None
    home_dir: str | None = None
    reason_code: str | None = None
    cli_exit_code: int | None = None
    detail: str = ""


def classify_failure(stderr: str, stdout: str, billing_tier: str) -> str:
    if is_quota_exhausted_error(stderr + "\n" + stdout, billing_tier):
        return "quota_exhausted"
    if "json-schema" in stderr.lower():
        return "schema_rejected"
    return "cli_failed"


ANSI_ESCAPE = re.compile(
    r"(?:\x1b[\]PX^_]|[\x90\x98\x9d-\x9f])[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|\x1b[ -/]*[@-Z\\-_]"
)


URL_PATTERN = re.compile(r"https?://\S+", re.IGNORECASE)


def sanitize_detail(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        text = text.replace(secret, "***")
    text = ANSI_ESCAPE.sub("", text)
    for line in text.splitlines():
        clean = "".join(ch for ch in line if ch.isprintable()).strip()
        for secret in secrets:
            clean = clean.replace(secret, "***")
        # Provider limit messages link to account pages whose URLs can carry key or organization IDs.
        clean = URL_PATTERN.sub("<url>", clean)
        if clean:
            return clean[:200]
    return ""


def write_json(path: Path, record: dict[str, Any], *, exclusive: bool = False) -> None:
    contents = json.dumps(record, ensure_ascii=False, indent=2) + "\n"
    with path.open("x" if exclusive else "w", encoding="utf-8") as stream:
        stream.write(contents)


def save_failed_run(review_dir: Path, record: dict[str, Any]) -> Path:
    failed_dir = review_dir / "failed-runs"
    failed_dir.mkdir(exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = failed_dir / f"{timestamp}-{uuid4().hex[:12]}.json"
    write_json(path, record, exclusive=True)
    return path


def _reject_json_constant(constant: str) -> NoReturn:
    raise ValueError(f"invalid JSON constant: {constant}")


def load_contract_schema(path: Path) -> dict[str, Any]:
    try:
        schema = json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_json_constant)
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"could not read JSON schema: {path}") from exc
    if not isinstance(schema, dict):
        raise RuntimeError(f"schema must be a JSON object: {path}")
    return schema


class SchemaConversionError(RuntimeError):
    pass


SCHEMA_TYPE_KEYWORDS = {
    "string": {"pattern", "minLength", "maxLength", "format"},
    "array": {"items", "prefixItems", "contains", "minItems", "maxItems", "uniqueItems", "minContains", "maxContains"},
    "object": {"properties", "required", "additionalProperties", "patternProperties", "propertyNames",
               "minProperties", "maxProperties"},
    "number": {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf"},
}
JSON_VALUE_TYPES = {
    bool: "boolean", int: "integer", float: "number", str: "string", type(None): "null", list: "array", dict: "object",
}


def to_anthropic_output_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Convert a copy of the review contract for Claude's structured output."""
    converted = deepcopy(schema)
    converted.pop("$schema", None)
    converted.pop("$id", None)
    _convert_schema_node(converted, "#")
    for key in ("allOf", "anyOf", "oneOf"):
        if key in converted:
            raise SchemaConversionError(f"Anthropic output schema cannot use {key} at the root")
    return converted


def _convert_schema_node(node: Any, path: str) -> None:
    if not isinstance(node, dict):
        return
    for key, value in list(node.items()):
        if key in ("properties", "patternProperties", "$defs", "definitions") and isinstance(value, dict):
            for name, child in value.items():
                _convert_schema_node(child, f"{path}/{key}/{name}")
        elif key in ("items", "contains", "additionalProperties", "propertyNames", "unevaluatedItems",
                     "unevaluatedProperties", "if", "then", "else", "not"):
            _convert_schema_node(value, f"{path}/{key}")
        elif key in ("prefixItems", "allOf", "anyOf", "oneOf") and isinstance(value, list):
            for index, child in enumerate(value):
                _convert_schema_node(child, f"{path}/{key}/{index}")

    for key in ("if", "then", "else", "not"):
        node.pop(key, None)
    if isinstance(node.get("allOf"), list):
        remaining = [child for child in node["allOf"] if child != {}]
        if remaining:
            node["allOf"] = remaining
        else:
            del node["allOf"]
    if "type" in node:
        return
    types = {name for name, keywords in SCHEMA_TYPE_KEYWORDS.items() if keywords & node.keys()}
    if len(types) > 1:
        raise SchemaConversionError(f"Anthropic output schema mixes type keywords at {path}: {', '.join(sorted(types))}")
    if not types:
        values = list(node["enum"]) if isinstance(node.get("enum"), list) else []
        if "const" in node:
            values.append(node["const"])
        types = {JSON_VALUE_TYPES[type(value)] for value in values}
        if "number" in types:
            types.discard("integer")
    if types:
        node["type"] = next(iter(types)) if len(types) == 1 else sorted(types)


def next_round_output(review_dir: Path) -> tuple[int, Path]:
    existing = sorted(review_dir.glob("round-*.json"))
    max_n = 0
    for p in existing:
        # A digest rejection reserves its number with a check alone.
        m = re.fullmatch(r"round-(\d+)(?:\.check)?\.json", p.name)
        if m:
            max_n = max(max_n, int(m.group(1)))
    n = max_n + 1
    return n, review_dir / f"round-{n}.json"


def load_latest_meta(review_dir: Path) -> dict[str, Any]:
    return load_meta(review_dir / "latest.meta.json")


def load_meta(path: Path) -> dict[str, Any]:
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return meta if isinstance(meta, dict) else {}


def load_meta_strict(path: Path) -> dict[str, Any] | None:
    """Read quality-gate's latest.meta.json: None only when absent; present but unreadable stops the run."""
    if not os.path.lexists(path):
        return None
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PriorObligationsError(20, [f"latest.meta.json is unreadable: {path}"]) from exc
    if not isinstance(meta, dict):
        raise PriorObligationsError(20, [f"latest.meta.json is unreadable: {path}"])
    return meta


def extract_prior_summary(prev_result_path: Path | None) -> str:
    if prev_result_path is None:
        return ""
    data = load_meta(prev_result_path)
    findings = data.get("findings")
    blockers = []
    if isinstance(findings, list):
        for finding in findings:
            if not isinstance(finding, dict):
                continue
            priority = finding.get("priority")
            if (
                (type(priority) is int and priority in (0, 1))
                or (isinstance(priority, str) and priority.upper() in ("P0", "P1"))
                or finding.get("severity") in ("P0", "P1")
            ):
                blockers.append(finding)
    if not blockers:
        return ""
    return "Prior P0/P1 findings:\n" + json.dumps(blockers, ensure_ascii=False, indent=2)


PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"

KIND_PROMPT_FILES = {
    "spec": "spec-review.md",
    "code": "code-review.md",
    "quality-gate": "quality-gate.md",
}


def load_prompt_file(filename: str) -> str:
    p = PROMPTS_DIR / filename
    if not p.is_file():
        raise RuntimeError(f"Prompt template not found: {p}")
    return p.read_text(encoding="utf-8").strip()


PRIOR_DETAILS_HEADING = "### 前回の結果の該当項目（参照）"


def render_prior_obligations(obligations: list[dict[str, str]], details: dict[str, dict[str, Any]]) -> str:
    """Render the quality-gate prior obligations section; the list is passed through unchanged."""
    # No str.format(): the JSON braces must reach the reviewer as they are.
    return "\n\n".join([
        load_prompt_file("prior-obligations.md"),
        "```json\n" + json.dumps(obligations, ensure_ascii=False, indent=2) + "\n```",
        PRIOR_DETAILS_HEADING,
        "```json\n" + json.dumps(details, ensure_ascii=False, indent=2) + "\n```",
    ])


@dataclass(frozen=True)
class PriorContext:
    """The prior quality-gate result bound once per run: its obligations, its snapshot, and the campaign snapshot."""

    obligations: list[dict[str, str]]
    source_path: str | None
    sha256: str | None
    prior_snapshot: Path | None
    campaign_snapshot: Path
    details: dict[str, dict[str, Any]]

    def meta_record(self) -> dict[str, Any] | None:
        if self.source_path is None:
            return None
        return {
            "source_path": self.source_path,
            "sha256": self.sha256,
            "obligation_ids": [item["obligation_id"] for item in self.obligations],
        }


DETAIL_SOURCES = {"finding": "findings", "incomplete_perspective": "perspectives"}


def prior_details(prior_raw: bytes, obligations: list[dict[str, str]]) -> dict[str, dict[str, Any]]:
    """Map each finding and incomplete-perspective obligation to the prior result's item it names."""
    try:
        prior = json.loads(prior_raw.decode("utf-8"))
    except ValueError:
        prior = None
    details: dict[str, dict[str, Any]] = {}
    for item in obligations:
        key = DETAIL_SOURCES.get(item["kind"])
        if key is None:
            continue
        entries = prior.get(key) if isinstance(prior, dict) else None
        match = next(
            (entry for entry in entries if isinstance(entry, dict) and entry.get("id") == item["value"]), None,
        ) if isinstance(entries, list) else None
        if match is None:
            raise PriorObligationsError(
                64, [f"prior result does not match the contract's obligations: {item['obligation_id']}"],
            )
        details[item["obligation_id"]] = match
    return details


def prepare_prior_context(
    cfg: RunConfig, prev_meta: dict[str, Any], prior_expected: bool, campaign: LoadedInput, expected_sha: str,
    snapshot_dir: Path,
) -> PriorContext:
    """Snapshot the campaign and the prior result once, then list the prior obligations from the snapshot."""
    campaign_snapshot = snapshot_dir / "campaign.json"
    try:
        campaign_snapshot.write_bytes(campaign.raw)
    except OSError as exc:
        raise PriorObligationsError(20, [f"could not snapshot prior inputs: {exc}"]) from exc
    if not prior_expected:
        return PriorContext([], None, None, None, campaign_snapshot, {})
    output_path = prev_meta.get("output_path")
    try:
        if not isinstance(output_path, str) or not output_path:
            raise OSError("output_path is not set")
        prior_raw = Path(output_path).read_bytes()
    except OSError as exc:
        raise PriorObligationsError(20, [f"prior result is missing or unreadable: {output_path}"]) from exc
    prior_snapshot = snapshot_dir / "prior.json"
    try:
        prior_snapshot.write_bytes(prior_raw)
    except OSError as exc:
        raise PriorObligationsError(20, [f"could not snapshot prior inputs: {exc}"]) from exc
    obligations = fetch_prior_obligations(cfg.contract_dir, campaign_snapshot, prior_snapshot, expected_sha)
    return PriorContext(
        obligations, output_path, sha256(prior_raw).hexdigest(), prior_snapshot, campaign_snapshot,
        prior_details(prior_raw, obligations),
    )


def load_active_perspectives(contract_dir: Path, campaign: LoadedInput) -> str:
    persp_ids = campaign.obj.get("active_perspectives")
    if not isinstance(persp_ids, list):
        return ""
    sections: list[str] = []
    for pid in persp_ids:
        if not isinstance(pid, str) or not re.fullmatch(r"[a-z0-9-]+", pid):
            continue
        pf = contract_dir / "perspectives" / f"{pid}.md"
        if pf.is_file():
            sections.append(f"### Perspective: {pid}\n{pf.read_text(encoding='utf-8').strip()}")
    return "\n\n".join(sections)


def build_prompt(
    cfg: RunConfig,
    expected_sha: str,
    prev_meta: dict[str, Any],
    is_resuming: bool,
    include_prior_handoff: bool,
    spec_docs: list[BoundDoc],
    *,
    packet: LoadedInput | None = None,
    campaign: LoadedInput | None = None,
    explicit_response_text: str = "",
    prior_context: PriorContext | None = None,
) -> tuple[str, dict[str, str] | None]:
    method_file = method_path_for(cfg.contract_dir, cfg.kind)
    schema_file = schema_path_for(cfg.contract_dir, cfg.kind)
    packet_text = packet.text if packet else ""
    campaign_sections = []
    if campaign is not None:
        campaign_sections.append(f"## Campaign JSON\n```json\n{campaign.text}\n```")
        persp_text = load_active_perspectives(cfg.contract_dir, campaign)
        if persp_text:
            campaign_sections.append(f"## 有効な品質ゲート観点（active_perspectives）\n{persp_text}")

    response_note_info = None
    response_text = ""
    response_name = ""
    if is_resuming or (include_prior_handoff and prev_meta):
        resp_path = cfg.response_note
        raw_text = explicit_response_text
        source = "explicit"
        if resp_path is None and not cfg.no_response_note:
            auto_resp = cfg.review_dir / "review-response.md"
            if auto_resp.is_file():
                resp_path = auto_resp
                raw_text = read_spec_input(resp_path, "response note")
                source = "auto"
        if resp_path is not None and raw_text:
            response_name = resp_path.name
            response_text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
            response_note_info = {
                "path": str(resp_path.absolute()),
                "source": source,
                "sha256": sha256(raw_text.encode("utf-8")).hexdigest(),
            }
    prev_sha = str(prev_meta.get("reviewed_sha") or "unknown")
    prior_section = (
        render_prior_obligations(prior_context.obligations, prior_context.details) if prior_context else ""
    )

    static_rule = "試験や計算を動かさない。確かめられない点は、確かめ方と一緒に指摘へ書く。"
    if is_resuming:
        resume_tpl = load_prompt_file("re-review-resume.md").format(
            prev_sha=prev_sha,
            expected_sha=expected_sha,
        )
        sections = [
            resume_tpl, static_rule,
            f"## 実行対象\n- kind: `{cfg.kind}`\n- repository: `{cfg.repo_root}`\n- expected_sha: `{expected_sha}`\n- previous_sha: `{prev_sha}`",
        ]
        if response_text:
            sections.append(f"## 著者回答メモ ({response_name})\n{response_text}")
        sections.append(render_spec_section(spec_docs, prev_meta, is_resuming=True))
        if packet_text:
            sections.append(f"## 更新パケット\n{packet_text}")
        sections.extend(campaign_sections)
        if prior_section:
            sections.append(prior_section)
        return "\n\n".join(sections), response_note_info

    # Fresh prompt: assembled entirely from Markdown files in src/review_run/prompts/ + review-contracts
    common_role = load_prompt_file("common-role.md")
    kind_guide = load_prompt_file(KIND_PROMPT_FILES[cfg.kind])
    binding_block = (
        f"## 実行対象（バインディング）\n"
        f"- kind: `{cfg.kind}`\n"
        f"- repository: `{cfg.repo_root}`\n"
        f"- expected_sha: `{expected_sha}`\n"
        f"- contract_dir: `{cfg.contract_dir}`\n"
        f"- output_schema: `{schema_file}`"
    )
    sections = [common_role, static_rule, kind_guide, binding_block]

    if method_file.is_file():
        sections.append(f"## 詳細契約メソッド ({method_file.name})\n{method_file.read_text(encoding='utf-8').strip()}")
    sections.extend(campaign_sections)
    if packet_text:
        sections.append(f"## レビューパケット\n{packet_text}")
    sections.append(render_spec_section(spec_docs, prev_meta, is_resuming=False))
    if prior_section:
        sections.append(prior_section)

    if include_prior_handoff and prev_meta:
        handoff_tpl = load_prompt_file("re-review-handoff.md").format(
            prev_sha=prev_sha,
            expected_sha=expected_sha,
        )
        sections.append(handoff_tpl)
        prev_out = Path(prev_meta["output_path"]) if prev_meta.get("output_path") else None
        if prior_context is not None and prior_context.prior_snapshot is not None:
            prev_out = prior_context.prior_snapshot  # The bound snapshot, never the file re-read later.
        prior_text = extract_prior_summary(prev_out)
        if prior_text:
            sections.append(prior_text)
        if response_text:
            sections.append(f"## 著者回答メモ\n{response_text}")

    return "\n\n".join(sections), response_note_info


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    # Try fenced ```json block
    m = re.search(r"```json\s*(\{.*?\})\s*```", text, re.S)
    if m:
        try:
            obj = json.loads(m.group(1))
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    # Try outermost braces
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return None


def _claude_tool_args(review_dir: Path) -> list[str]:
    command = shlex.join(["node", str(PACKAGE_ROOT / "claude_git.mjs")])
    # Claude treats hook exit 2 as blocking, including when Node cannot start.
    hook = {"type": "command", "command": command + " || exit 2"}
    settings = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [hook]}]}}
    args = [
        "--restricted", "--strict-mcp-config", "--permission-mode", "dontAsk",
        "--tools", "Read,Grep,Glob,Bash", "--allowedTools", "Read,Grep,Glob",
        "--settings", json.dumps(settings),
    ]
    snapshots = review_dir / "spec-snapshot"
    if snapshots.is_dir() and not snapshots.is_symlink():
        args.extend(["--add-dir", str(snapshots.resolve())])
    return args


def _invoke_anthropic(
    cfg: RunConfig,
    candidate: Candidate,
    api_key: str,
    prompt: str,
    schema_text: str,
    resume_session_id: str | None,
) -> InvokeResult:
    env = os.environ.copy()
    env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    env.pop("CLAUDE_CODE_SIMPLE", None)
    home_dir: Path | None = None
    if candidate.billing_tier == "api_credit":
        home_dir = cfg.review_dir / ".review-home" / "anthropic"
        home_dir.mkdir(parents=True, exist_ok=True)
        env["CLAUDE_CONFIG_DIR"] = str(home_dir)
        # --bare skips settings hooks, including the Git guard.
        for key in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR"):
            env.pop(key, None)
        env["ANTHROPIC_API_KEY"] = api_key
    else:
        # Subscription tier: explicitly strip API keys so OAuth subscription is used cleanly
        env.pop("ANTHROPIC_API_KEY", None)
        env.pop(cfg.anthropic_key_env, None)

    cmd = [
        cfg.claude_cmd,
        "-p",
        *_claude_tool_args(cfg.review_dir),
        "--output-format",
        "json",
        "--json-schema",
        schema_text,
        "--model",
        candidate.model,
        "--effort",
        candidate.effort,
    ]

    if resume_session_id:
        cmd.extend(["--resume", resume_session_id])

    try:
        proc = subprocess.run(
            cmd,
            input=prompt,
            cwd=str(cfg.repo_root),
            env=env,
            capture_output=True,
            encoding="utf-8", errors="replace",
            check=False,
        )
    except OSError as exc:
        return InvokeResult(reason_code="cli_launch_failed", detail=str(exc))
    combined_err = (proc.stderr or "") + "\n" + (proc.stdout or "")
    if proc.returncode != 0:
        return InvokeResult(
            reason_code=classify_failure(proc.stderr, proc.stdout, candidate.billing_tier), cli_exit_code=proc.returncode, detail=combined_err,
        )

    wrapper = _extract_json_object(proc.stdout)
    if wrapper is None:
        return InvokeResult(reason_code="invalid_output", cli_exit_code=0, detail=proc.stdout)
    payload = wrapper.get("structured_output")
    if not isinstance(payload, dict):
        return InvokeResult(reason_code="missing_structured_output", cli_exit_code=0, detail=proc.stdout)

    return InvokeResult(
        payload=payload,
        session_id=wrapper.get("session_id") or wrapper.get("sessionId") or resume_session_id,
        usage=wrapper["usage"] if isinstance(wrapper.get("usage"), dict) else None,
        home_dir=str(home_dir) if home_dir else None,
        cli_exit_code=0,
    )


def _invoke_openai(
    cfg: RunConfig,
    candidate: Candidate,
    api_key: str,
    prompt: str,
    resume_session_id: str | None,
) -> InvokeResult:
    env = os.environ.copy()
    home_dir: Path | None = None
    if candidate.billing_tier == "api_credit":
        home_dir = cfg.review_dir / ".review-home" / "openai"
        home_dir.mkdir(parents=True, exist_ok=True)
        env["CODEX_HOME"] = str(home_dir)
        # codex exec reads CODEX_API_KEY; OPENAI_API_KEY is kept for older Codex versions.
        env["CODEX_API_KEY"] = api_key
        env["OPENAI_API_KEY"] = api_key
    else:
        for name in ("CODEX_API_KEY", "OPENAI_API_KEY", cfg.openai_key_env):
            env.pop(name, None)

    cmd = [
        cfg.codex_cmd, "exec",
        "-m", candidate.model,
        "-c", f"model_reasoning_effort={candidate.effort}",
        "-c", "memories.use_memories=false",
        "-c", "memories.generate_memories=false",
        "-s", "read-only",
        "-C", str(cfg.repo_root),
    ]
    if resume_session_id:
        cmd.extend(["resume", resume_session_id])
    with tempfile.TemporaryDirectory(prefix="review-run-codex-") as tmpdir:
        output_path = Path(tmpdir) / "output.json"
        cmd.extend(["-o", str(output_path), "-"])
        try:
            proc = subprocess.run(
                cmd, input=prompt, cwd=str(cfg.repo_root), env=env,
                capture_output=True, encoding="utf-8", errors="replace", check=False,
            )
        except OSError as exc:
            return InvokeResult(reason_code="cli_launch_failed", detail=str(exc))
        if proc.returncode == 0:
            try:
                raw_out = output_path.read_text(encoding="utf-8")
            except FileNotFoundError:
                raw_out = proc.stdout
            except (OSError, ValueError) as exc:
                return InvokeResult(reason_code="invalid_output", cli_exit_code=0, detail=str(exc))

    combined_err = (proc.stderr or "") + "\n" + (proc.stdout or "")
    if proc.returncode != 0:
        return InvokeResult(
            reason_code=classify_failure(proc.stderr, proc.stdout, candidate.billing_tier), cli_exit_code=proc.returncode, detail=combined_err,
        )

    payload = _extract_json_object(raw_out)
    if not isinstance(payload, dict):
        return InvokeResult(reason_code="invalid_output", cli_exit_code=0, detail=raw_out)

    # Best-effort session id extraction from stderr/stdout
    sid = resume_session_id
    m = re.search(r"session[_ ]id[\"':=\s]+([0-9a-fA-F-]{16,})", combined_err)
    if m:
        sid = m.group(1)

    return InvokeResult(
        payload=payload, session_id=sid, home_dir=str(home_dir) if home_dir else None, cli_exit_code=0,
    )


def build_pi_env(
    cfg: RunConfig, provider: str, api_key: str, agent_dir: Path, effort: str | None = None,
) -> dict[str, str]:
    # Pi gives this OAuth token precedence over ANTHROPIC_API_KEY.
    credential_names = {
        "ANTHROPIC_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY",
        cfg.anthropic_key_env, cfg.openai_key_env,
    }
    env = {
        name: value for name, value in os.environ.items()
        if name not in credential_names and not name.startswith("PI_")
    }
    env.update({
        "PI_CODING_AGENT_DIR": str(agent_dir),
        "PI_OFFLINE": "1",
        "PI_SKIP_VERSION_CHECK": "1",
        "PI_TELEMETRY": "0",
        "REVIEW_RUN_PI_REPO_ROOT": str(cfg.repo_root.resolve()),
        f"{provider.upper()}_API_KEY": api_key,
    })
    if effort:
        # Read by anthropic_thinking.ts, which sends Claude 5 models adaptive thinking at this effort.
        env["REVIEW_RUN_PI_EFFORT"] = effort
    return env


@dataclass
class PiRun:
    session_id: str | None = None
    final: dict[str, Any] | None = None
    usage: dict[str, int | float] = field(default_factory=dict)


def parse_pi_events(stdout: str) -> PiRun:
    run = PiRun()
    for line in stdout.split("\n"):
        try:
            event = json.loads(line, parse_constant=_reject_json_constant)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        event_type = event.get("type")
        if event_type == "session" and run.session_id is None and isinstance(event.get("id"), str):
            run.session_id = event["id"]
        elif event_type == "message_end":
            message = event.get("message")
            if isinstance(message, dict) and message.get("role") == "assistant":
                run.final = message
                usage = message.get("usage")
                if isinstance(usage, dict):
                    cost = usage.get("cost")
                    for key, value in {
                        "input_tokens": usage.get("input"), "output_tokens": usage.get("output"),
                        "cache_read_tokens": usage.get("cacheRead"), "cache_write_tokens": usage.get("cacheWrite"),
                        "cost_usd": cost.get("total") if isinstance(cost, dict) else None,
                    }.items():
                        if type(value) is int or (type(value) is float and math.isfinite(value)):
                            run.usage[key] = run.usage.get(key, 0) + value
        elif event_type == "agent_end" and isinstance(event.get("messages"), list):
            for message in reversed(event["messages"]):
                if isinstance(message, dict) and message.get("role") == "assistant":
                    run.final = message
                    break
    return run


def pi_home(cfg: RunConfig, provider: str) -> Path:
    return cfg.review_dir / ".review-home" / f"pi-{provider}"


def with_pi_output_schema(prompt: str, schema_text: str, expected_sha: str) -> str:
    """Pi cannot enforce an output schema, so its prompt carries the contract schema itself."""
    return (
        f"{prompt.rstrip()}\n\n## 出力の JSON Schema\n\n"
        "最後の応答は、次の JSON Schema に合う JSON の object だけにしてください。"
        f"`reviewed_sha` には実行対象の expected_sha `{expected_sha}` を入れてください。\n\n"
        f"```json\n{schema_text if schema_text.endswith(chr(10)) else schema_text + chr(10)}```\n"
    )


def _invoke_pi(
    cfg: RunConfig, candidate: Candidate, api_key: str, prompt: str, session_file: Path | None,
) -> InvokeResult:
    home = pi_home(cfg, candidate.provider)
    workspace = home / "workspace"
    sessions = home / "sessions"
    try:
        if any(path.resolve() != path for path in (workspace, sessions)):
            return InvokeResult(reason_code="unsafe_pi_workspace")
        workspace.mkdir(parents=True, exist_ok=True)
        if any(workspace.iterdir()):
            return InvokeResult(reason_code="unsafe_pi_workspace")
        sessions.mkdir(exist_ok=True)
        system_prompt = load_prompt_file("pi-readonly.md")
        cmd = [
            cfg.pi_cmd, "-p", "--mode", "json",
            "--provider", candidate.provider, "--model", candidate.model, "--thinking", candidate.effort,
            "--tools", "read,grep,find,ls,git_readonly", "--no-extensions",
            "-e", str(PI_EXTENSION_PATH), "-e", str(PI_THINKING_EXTENSION_PATH),
            "--no-skills", "--no-prompt-templates", "--no-themes", "--no-context-files", "--offline",
            "--session-dir", str(sessions), "--append-system-prompt",
            system_prompt.replace("{repo_root}", str(cfg.repo_root.resolve())),
        ]
        if session_file is not None:
            cmd.extend(["--session", str(session_file)])
        with tempfile.TemporaryDirectory(prefix="review-run-pi-agent-") as agent_dir:
            proc = subprocess.run(
                cmd, input=prompt, cwd=workspace, env=build_pi_env(
                    cfg, candidate.provider, api_key, Path(agent_dir), candidate.effort,
                ),
                capture_output=True, encoding="utf-8", errors="replace", check=False,
            )
    except (OSError, RuntimeError) as exc:
        return InvokeResult(reason_code="cli_launch_failed", detail=str(exc))
    run = parse_pi_events(proc.stdout)
    final = run.final
    error_text = final.get("errorMessage") if final is not None else None
    error_text = error_text if isinstance(error_text, str) else ""
    stop_reason = final.get("stopReason") if final is not None else None
    if not proc.returncode and stop_reason == "error":
        # Pi reports a provider error response as a normal exit; its stderr may hold unrelated warnings.
        reason = "quota_exhausted" if is_quota_exhausted_error(error_text) else "api_error"
        return InvokeResult(reason_code=reason, cli_exit_code=0, detail=error_text)
    if proc.returncode or stop_reason == "aborted":
        evidence = error_text if final is not None else proc.stderr
        reason = "quota_exhausted" if is_quota_exhausted_error(evidence) else "cli_failed"
        return InvokeResult(reason_code=reason, cli_exit_code=proc.returncode, detail=error_text or proc.stderr)
    if final is None:
        return InvokeResult(reason_code="invalid_output", cli_exit_code=0, detail="no final assistant message")

    model, provider = final.get("model"), final.get("provider")
    if ((isinstance(model, str) and model != candidate.model)
        or (isinstance(provider, str) and provider != candidate.provider)):
        return InvokeResult(
            reason_code="model_mismatch", cli_exit_code=0,
            detail=f"requested {candidate.provider}/{candidate.model}, received {provider}/{model}",
        )

    content = final.get("content")
    text = "\n".join(
        part["text"] for part in content if isinstance(part, dict)
        and part.get("type") == "text" and isinstance(part.get("text"), str)
    ) if isinstance(content, list) else ""
    payload = _extract_json_object(text)
    if payload is None:
        return InvokeResult(reason_code="invalid_output", cli_exit_code=0, detail="no JSON object in final assistant text")
    return InvokeResult(payload=payload, session_id=run.session_id, usage=run.usage, home_dir=str(home), cli_exit_code=0)


def session_was_rejected(review_dir: Path, session_id: str) -> bool:
    for path in (review_dir / "failed-runs").glob("*.json"):
        record = load_meta(path)
        if record.get("reason_code") == "worktree_changed" and session_id in (
            record.get("session_id"), record.get("resumed_session_id"),
        ):
            return True
    return False


def find_session_meta(review_dir: Path, session_id: str, latest: dict[str, Any] | None = None) -> dict[str, Any]:
    def round_number(path: Path) -> int:
        match = re.fullmatch(r"round-(\d+)\.meta\.json", path.name)
        return int(match.group(1)) if match else -1

    rounds = sorted(review_dir.glob("round-*.meta.json"), key=round_number, reverse=True)
    if latest is not None and latest.get("session_id") == session_id:
        return latest
    for path in [*(() if latest is not None else (review_dir / "latest.meta.json",)), *rounds]:
        meta = load_meta(path)
        if meta.get("session_id") == session_id:
            return meta
    return {}


def find_pi_session_file(session_dir: Path, session_id: str) -> Path | None:
    try:
        if session_dir.resolve() != session_dir:
            return None
        candidates = sorted(session_dir.rglob("*.jsonl"))
    except (OSError, RuntimeError):
        return None
    # Pi reuses the header's cwd when opening a session. Keep its settings lookup in the isolated workspace.
    workspace = str(session_dir.with_name("workspace"))
    for path in candidates:
        try:
            if path.is_symlink() or not path.is_file():
                continue
            with path.open(encoding="utf-8") as stream:
                header = json.loads(stream.readline(), parse_constant=_reject_json_constant)
        except (OSError, ValueError):
            continue
        if (isinstance(header, dict) and header.get("type") == "session"
            and header.get("id") == session_id and header.get("cwd") == workspace):
            return path
    return None


def route_of(meta: dict[str, Any]) -> tuple[Any, Any, Any]:
    provider = meta.get("provider")
    legacy_backend = DEFAULT_API_BACKEND.get(provider) if isinstance(provider, str) else None
    return provider, meta.get("billing_tier"), meta.get("backend", legacy_backend)


def resolve_resume(
    cfg: RunConfig, prev_meta: dict[str, Any], candidate: Candidate, explicit_owner: tuple[str, str] | None,
) -> str | None:
    if not cfg.resume_target:
        return None
    route = (candidate.provider, candidate.billing_tier, candidate.backend)
    previous_route = route_of(prev_meta)
    if cfg.resume_target == "latest":
        if route == previous_route:
            session_id = prev_meta.get("session_id")
            if session_id and not session_was_rejected(cfg.review_dir, str(session_id)):
                return str(session_id)
        return None
    if explicit_owner is None or route == previous_route:
        return cfg.resume_target
    return None


_BILLING_TIERS = {
    "auto": ("api_credit", "subscription"),
    "api-only": ("api_credit",),
    "sub-only": ("subscription",),
}


def allowed_tiers(cfg: RunConfig, provider: str) -> list[str]:
    """Tiers permitted by both the run's billing policy and the provider's own billing setting."""
    provider_tiers = _BILLING_TIERS[cfg.provider_billing.get(provider, "auto")]
    return [tier for tier in _BILLING_TIERS[cfg.billing] if tier in provider_tiers]


def permitted_providers(cfg: RunConfig) -> list[str]:
    return ["anthropic", "openai"] if cfg.provider == "auto" else [cfg.provider]


def backend_for(cfg: RunConfig, provider: str, tier: str) -> str:
    default = DEFAULT_API_BACKEND[provider]
    if tier == "subscription":
        return default
    return cfg.provider_api_backends.get(provider, default)


def plan_attempts(cfg: RunConfig, prev_meta: dict[str, Any], api_keys: dict[str, str]) -> list[Candidate]:
    if cfg.provider == "google":
        model = cfg.model if cfg.model is not None else cfg.provider_models.get("google")
        if (model != "neon" or cfg.backend not in (None, "gemini-web") or cfg.effort is not None
                or not cfg.validate or "google" in cfg.provider_efforts or "google" in cfg.provider_api_backends):
            raise ValueError("google requires neon, gemini-web, validation and no effort")
        if "subscription" not in allowed_tiers(cfg, "google"):
            return []
        return [Candidate("google", "subscription", "neon", None, "gemini-web")]
    providers = permitted_providers(cfg)
    previous_provider = prev_meta.get("provider")
    if cfg.resume_target and previous_provider in providers:
        providers.remove(previous_provider)
        providers.insert(0, previous_provider)

    models = {provider: cfg.model if cfg.model is not None else cfg.provider_models.get(provider)
              for provider in providers}
    efforts = {provider: cfg.effort if cfg.effort is not None else cfg.provider_efforts.get(provider, cfg.default_effort)
               for provider in providers}
    candidates = []
    for tier in ("api_credit", "subscription"):
        for provider in providers:
            if tier not in allowed_tiers(cfg, provider):
                continue
            model = models[provider]
            reason = None
            if model is None:
                reason = "missing_model"
            elif tier == "api_credit":
                if not api_keys[provider]:
                    reason = "missing_api_key"
                elif is_circuit_open(provider, recheck_seconds=cfg.circuit_recheck_seconds)[0]:
                    reason = "circuit_open"
            candidates.append(Candidate(provider, tier, model, efforts[provider], backend_for(cfg, provider, tier), reason))
    return candidates


def api_credit_fallback(chosen: Candidate, attempts: list[dict[str, Any]], cfg: RunConfig) -> dict[str, Any] | None:
    """Show that a subscription run did not use API credit, and why, without any raw provider text."""
    if chosen.billing_tier != "subscription":
        return None
    unused = [
        {key: row[key] for key in ("provider", "outcome", "reason_code")}
        for row in attempts
        if row["billing_tier"] == "api_credit"
        and (row["outcome"] == "failed" or row["reason_code"] in ("circuit_open", "missing_api_key"))
    ]
    if not unused:
        return None
    circuit = {}
    for provider in dict.fromkeys(row["provider"] for row in unused):
        is_open, info = is_circuit_open(provider, recheck_seconds=cfg.circuit_recheck_seconds)
        if is_open:
            circuit[provider] = {"next_check_at": info["next_check_at"]}
    return {"to": f"{chosen.provider}/subscription", "attempts": unused, "circuit": circuit}


def execute_review(cfg: RunConfig) -> tuple[int, dict[str, Any]]:
    # The stack owns the prior snapshot directory, so every return path removes it.
    with ExitStack() as stack:
        return _execute_review(cfg, stack)


def prior_failure(exc: PriorObligationsError) -> tuple[int, dict[str, Any]]:
    return exc.exit_code, {"ok": False, "error": str(exc), "errors": exc.errors}


def _execute_review(cfg: RunConfig, stack: ExitStack) -> tuple[int, dict[str, Any]]:
    if cfg.provider == "google":
        try:
            if not plan_attempts(cfg, {}, {}):
                return 3, {"ok": False, "error": "subscription disabled"}
        except ValueError as exc:
            return 64, {"ok": False, "error": str(exc)}
        from .google import execute
        return execute(cfg)
    if any(os.path.lexists(cfg.review_dir / name) for name in ("series", "snapshot-series")):
        return 64, {"ok": False, "error": "reserved Google review directory"}
    if cfg.preview or any(x is not None for x in (cfg.approve_input, cfg.backend, cfg.gemini_cmd, cfg.queue_ticket)):
        return 64, {"ok": False, "error": "Google options require --provider google"}
    t0 = time.monotonic()
    expected_sha = worktree_head(cfg.repo_root)
    if not expected_sha:
        return 64, {"ok": False, "error": "could not determine HEAD; --repo must be a Git worktree with a commit"}
    if cfg.expected_sha is not None and git_commit_oid(cfg.repo_root, cfg.expected_sha) != expected_sha:
        return 20, {"ok": False, "error": f"--expected-sha {cfg.expected_sha} does not match HEAD {expected_sha}"}

    schema_file = schema_path_for(cfg.contract_dir, cfg.kind)
    try:
        schema_text = json.dumps(to_anthropic_output_schema(load_contract_schema(schema_file)))
        contract_schema_text = schema_file.read_text(encoding="utf-8")
    except (OSError, RuntimeError) as exc:
        return 64, {"ok": False, "error": str(exc)}

    latest_path = cfg.review_dir / "latest.meta.json"
    if cfg.output_path is not None:
        output_path = cfg.output_path
        if os.path.lexists(output_path):
            return 64, {"ok": False, "error": f"output path already exists: {output_path}"}
        companions = (output_path.with_suffix(".meta.json"), output_path.with_suffix(".check.json"))
        output_dir = output_path.parent.resolve()
        for artifact in (output_path, *companions):
            if artifact.name.casefold() == latest_path.name:
                review_dir = latest_path.parent.resolve()
                if output_dir == review_dir or (output_dir.exists() and output_dir.samefile(review_dir)):
                    return 64, {"ok": False, "error": f"reserved output path: {artifact}"}
        for existing in companions:
            if os.path.lexists(existing):
                return 64, {"ok": False, "error": f"output companion path already exists: {existing}"}
        output_path = output_dir / output_path.name
    quality_gate = cfg.kind == "quality-gate"
    prior_expected = False
    if quality_gate:
        try:
            strict_latest = load_meta_strict(latest_path)
        except PriorObligationsError as exc:
            return prior_failure(exc)
        prior_expected = strict_latest is not None
        latest_meta = strict_latest or {}
    else:
        latest_meta = load_latest_meta(cfg.review_dir)
    prev_meta = latest_meta
    explicit_owner = None
    if cfg.resume_target and cfg.resume_target != "latest":
        if session_was_rejected(cfg.review_dir, cfg.resume_target):
            return 64, {"ok": False, "error": "resume session was rejected after a worktree change; omit the ID"}
        session_meta = find_session_meta(
            cfg.review_dir, cfg.resume_target, (strict_latest or {}) if quality_gate else None,
        )
        if quality_gate:
            # Only the first matching meta counts; an invalid or unchecked round never binds a prior result.
            if not session_meta:
                return 64, {"ok": False,
                            "error": "quality-gate resume session not found in review dir; cannot bind its prior result"}
            code = session_meta.get("validation_exit_code")
            if not (type(code) is int and code in (0, 10)):
                return 64, {"ok": False, "error": "quality-gate resume session has no valid prior result"}
        if session_meta:
            provider, tier = session_meta.get("provider"), session_meta.get("billing_tier")
            if (
                provider not in ("anthropic", "openai")
                or cfg.provider not in ("auto", provider)
                or tier not in ("api_credit", "subscription")
                or (cfg.billing == "api-only" and tier != "api_credit")
                or (cfg.billing == "sub-only" and tier != "subscription")
                or tier not in allowed_tiers(cfg, provider)
            ):
                return 64, {"ok": False, "error": "resume session owner is incompatible with --provider or --billing"}
            explicit_owner = (provider, tier)
            prev_meta = session_meta
            prior_expected = quality_gate
        elif cfg.provider == "auto":
            return 64, {"ok": False, "error": "unknown resume session ID; specify a provider"}
    if cfg.output_path is not None:
        round_num = int(latest_meta.get("round") or 0) + 1
    else:
        round_num, output_path = next_round_output(cfg.review_dir)

    explicit_response_text = ""
    if cfg.response_note is not None:
        try:
            explicit_response_text = read_spec_input(cfg.response_note, "--response-note")
        except SpecInputError as exc:
            return 64, {"ok": False, "error": str(exc)}

    try:
        packet = read_strict_json(cfg.packet_path, "packet") if cfg.packet_path is not None else None
        refs = packet_documents(packet, cfg.kind)
        campaign = read_strict_json(cfg.campaign_path, "campaign") if cfg.campaign_path is not None else None
        if cfg.kind == "quality-gate":
            if campaign is None:
                raise InputError("--campaign is required for quality-gate review")
            refs = campaign_documents(campaign, cfg.repo_root)
            source = campaign
        else:
            assert packet is not None  # packet_documents requires one for spec and code.
            source = packet
        spec_docs = bind_documents(refs, cfg.repo_root, expected_sha)
        prepare_delivery(spec_docs, cfg.review_dir, round_num, uuid4().hex[:12], cfg.inline_limit_bytes)
    except SpecInputError as exc:
        return 64, {"ok": False, "error": str(exc)}
    except BindingError as exc:
        return 20, {"ok": False, "error": str(exc)}
    bindings = binding_record(source, spec_docs)

    prior_context: PriorContext | None = None
    if quality_gate:
        assert campaign is not None
        try:
            try:
                snapshot_dir = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="review-run-prior-")))
            except OSError as exc:
                raise PriorObligationsError(20, [f"could not snapshot prior inputs: {exc}"]) from exc
            prior_context = prepare_prior_context(
                cfg, prev_meta, prior_expected, campaign, expected_sha, snapshot_dir,
            )
        except PriorObligationsError as exc:
            return prior_failure(exc)

    if cfg.output_path is not None:
        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return 64, {"ok": False, "error": f"could not create output directory: {exc}"}
    digest_before = get_worktree_digest(cfg.contract_dir, cfg.repo_root)

    key_envs = {"anthropic": cfg.anthropic_key_env, "openai": cfg.openai_key_env}
    api_keys = {
        provider: resolve_secret_value(env_name, cfg.env_file)
        if provider in permitted_providers(cfg) and "api_credit" in allowed_tiers(cfg, provider) else ""
        for provider, env_name in key_envs.items()
    }
    # Children inherit os.environ, so redact keys present there even when this run does not use them.
    inherited = [os.environ.get(name, "").strip() for name in key_envs.values()]
    secrets = sorted({key for key in [*api_keys.values(), *inherited] if key}, key=len, reverse=True)
    candidates = plan_attempts(cfg, prev_meta, api_keys)
    if explicit_owner is not None:
        candidates.sort(key=lambda c: (c.provider, c.billing_tier) != explicit_owner)
    skipped = [c.record(None, "skipped", c.skip_reason, None) for c in candidates if c.skip_reason]
    if all(cfg.model is None and not cfg.provider_models.get(p) for p in permitted_providers(cfg)):
        return 64, {"ok": False, "error": "no model configured for the permitted providers", "attempts": skipped}
    if all(c.skip_reason for c in candidates):
        return 3, {"ok": False, "error": "no available billing tier (API key unset or circuit open with --billing api-only)",
                   "attempts": skipped}

    primary = next(c for c in candidates if c.model is not None)
    attempts: list[dict[str, Any]] = []
    chosen: Candidate | None = None
    fallback_reason = None
    resumed_used = False
    payload: dict[str, Any] | None = None
    result = InvokeResult()
    response_note_info = None
    response_note_logged = False

    for candidate in candidates:
        if candidate.skip_reason:
            attempts.append(candidate.record(None, "skipped", candidate.skip_reason, None))
            continue
        if chosen is not None:
            continue
        provider, tier = candidate.provider, candidate.billing_tier
        resume_sid = resolve_resume(cfg, prev_meta, candidate, explicit_owner)
        wanted_resume = resume_sid is not None
        pi_session = None
        if resume_sid is not None and candidate.backend == "pi":
            pi_session = find_pi_session_file(pi_home(cfg, provider) / "sessions", resume_sid)
        can_resume = wanted_resume and (candidate.backend != "pi" or pi_session is not None)
        mode = "resume" if can_resume else "fresh"
        while True:
            include_prior = not can_resume and bool(prev_meta) and (bool(cfg.resume_target) or cfg.with_prior)
            try:
                prompt, response_note_info = build_prompt(
                    cfg, expected_sha, prev_meta, is_resuming=can_resume,
                    include_prior_handoff=include_prior, spec_docs=spec_docs,
                    packet=packet, campaign=campaign,
                    explicit_response_text=explicit_response_text, prior_context=prior_context,
                )
            except SpecInputError as exc:
                return 64, {"ok": False, "error": str(exc)}
            if response_note_info and not response_note_logged:
                print(
                    f"review-run: response note included ({response_note_info['source']}): {response_note_info['path']}",
                    file=sys.stderr,
                )
                response_note_logged = True
            if candidate.backend == "claude":
                result = _invoke_anthropic(cfg, candidate, api_keys[provider], prompt, schema_text, resume_sid)
            elif candidate.backend == "codex":
                result = _invoke_openai(cfg, candidate, api_keys[provider], prompt, resume_sid)
            else:
                result = _invoke_pi(
                    cfg, candidate, api_keys[provider],
                    with_pi_output_schema(prompt, contract_schema_text, expected_sha), pi_session,
                )
            attempts.append(candidate.record(
                mode, "succeeded" if result.payload is not None else "failed",
                result.reason_code, result.cli_exit_code,
            ))
            if tier == "api_credit":
                record_api_credit(provider, attempts[-1])
            if result.reason_code:
                detail = sanitize_detail(result.detail, secrets)
                diagnostic = f"review-run: attempt {provider}/{tier} failed ({result.reason_code})"
                print(f"{diagnostic}: {detail}" if detail else diagnostic, file=sys.stderr)
            if result.payload is not None or not can_resume or result.reason_code == "quota_exhausted":
                break
            can_resume = False
            resume_sid = None
            pi_session = None
            mode = "fresh"

        if result.payload is not None:
            payload = result.payload
            chosen = candidate
            if tier == "api_credit":
                close_circuit(provider)
            resumed_used = can_resume
            if candidate != primary or (wanted_resume and not resumed_used):
                fallback_reason = next(
                    (a["reason_code"] for a in attempts[:-1] if a["reason_code"] not in (None, "missing_model")),
                    None,
                )
            continue

        if tier == "api_credit" and result.reason_code == "quota_exhausted":
            trip_circuit(provider, result.reason_code, recheck_seconds=cfg.circuit_recheck_seconds)
            continue

    if payload is None or chosen is None:
        failed_run_path = save_failed_run(cfg.review_dir, {"attempts": attempts, **bindings})
        return 20, {
            "ok": False, "exit_code": 20, "error": "review execution failed: all candidates failed",
            "attempts": attempts, "failed_run_path": str(failed_run_path),
        }

    if fallback_reason:
        print(
            f"review-run: WARNING: fallback {primary.provider}/{primary.billing_tier} -> "
            f"{chosen.provider}/{chosen.billing_tier} ({fallback_reason})",
            file=sys.stderr,
        )
    credit_fallback = api_credit_fallback(chosen, attempts, cfg)
    if credit_fallback is not None:
        skipped_credit = ", ".join(
            f"{row['provider']}/api_credit {row['reason_code']}" for row in credit_fallback["attempts"]
        )
        print(
            f"review-run: WARNING: API credit not used: {skipped_credit}; ran on {credit_fallback['to']}",
            file=sys.stderr,
        )
    route_summary = {
        "provider": chosen.provider,
        "backend": chosen.backend,
        "billing_tier": chosen.billing_tier,
        "model": chosen.model,
        "effort": chosen.effort,
        "fallback": fallback_reason is not None,
        "fallback_reason": fallback_reason,
        "attempts": attempts,
        "api_credit_fallback": credit_fallback,
        "resumed": resumed_used,
    }

    duration_sec = round(time.monotonic() - t0, 2)
    meta_record = {
        "round": round_num,
        "kind": cfg.kind,
        **route_summary,
        "session_id": result.session_id,
        "resume_requested": cfg.resume_target,
        "home_dir": result.home_dir,
        "reviewed_sha": expected_sha,
        **bindings,
        "response_note": response_note_info,
        "output_path": str(output_path),
        "usage": result.usage or {},
        "duration_sec": duration_sec,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "validation_exit_code": None,
        "prior_obligations": prior_context.meta_record() if prior_context else None,
    }
    digest_after = get_worktree_digest(cfg.contract_dir, cfg.repo_root)
    if digest_before and digest_after and digest_before != digest_after:
        error = "worktree digest changed during read-only review; result rejected"
        meta_record["requested_output_path"] = meta_record.pop("output_path")
        failed_run_path = save_failed_run(cfg.review_dir, {
            **meta_record, "error": error, "reason_code": "worktree_changed",
            "resumed_session_id": resume_sid if resumed_used else None,
        })
        check_path = output_path.with_suffix(".check.json")
        try:
            write_json(check_path, {
                "kind": cfg.kind, "valid": False, "status": None, "errors": [error],
            }, exclusive=True)
        except FileExistsError:
            return 64, {"ok": False, "error": f"output companion path already exists: {check_path}"}
        return 20, {
            "ok": False, "exit_code": 20, "error": error, "failed_run_path": str(failed_run_path),
            "check_path": str(check_path), "validated": False, **route_summary,
        }

    meta_path = output_path.with_suffix(".meta.json")
    try:
        write_json(output_path, payload, exclusive=cfg.output_path is not None)
    except FileExistsError:
        return 64, {"ok": False, "error": f"output path already exists: {output_path}"}
    try:
        write_json(meta_path, meta_record, exclusive=cfg.output_path is not None)
    except FileExistsError:
        output_path.unlink()
        return 64, {"ok": False, "error": f"output companion path already exists: {meta_path}"}

    exit_code = 0
    check_path: Path | None = None
    if cfg.validate:
        exit_code, check_record, _ = run_validate_review(
            contract_dir=cfg.contract_dir,
            kind=cfg.kind,
            result_path=output_path,
            expected_sha=expected_sha,
            campaign_path=prior_context.campaign_snapshot if prior_context else cfg.campaign_path,
            prior_path=prior_context.prior_snapshot if prior_context else None,
        )
        meta_record["validation_exit_code"] = exit_code
        write_json(meta_path, meta_record)
        check_path = output_path.with_suffix(".check.json")
        try:
            write_json(check_path, check_record, exclusive=cfg.output_path is not None)
        except FileExistsError:
            return 64, {"ok": False, "error": f"output companion path already exists: {check_path}"}

    if cfg.validate and exit_code in (0, 10):
        write_json(latest_path, meta_record)

    summary = {
        "ok": exit_code == 0,
        "exit_code": exit_code,
        "round": round_num,
        "kind": cfg.kind,
        **route_summary,
        "output_path": str(output_path),
        "meta_path": str(meta_path),
        "check_path": str(check_path) if check_path else None,
        "validated": cfg.validate,
        "duration_sec": duration_sec,
    }
    return exit_code, summary
