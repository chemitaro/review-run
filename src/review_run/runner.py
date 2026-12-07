"""Core review execution engine: API-credit-first, subscription fallback, auto-resume."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .circuit import is_circuit_open, is_quota_exhausted_error, trip_circuit
from .config import resolve_secret_value
from .contracts import get_worktree_digest, method_path_for, run_validate_review, schema_path_for
from .spec_loader import SpecDoc, render_spec_section, resolve_spec_documents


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
    spec_scope: str | None = None
    spec_dir: Path | None = None
    authority_paths: list[Path] | None = None
    auto_spec: bool = True
    spec_dock_cmd: str = "spec-dock"
    inline_limit_bytes: int = 120_000


@dataclass(frozen=True)
class Candidate:
    provider: str
    billing_tier: str
    model: str | None
    effort: str
    skip_reason: str | None = None

    def record(self, mode: str | None, outcome: str, reason: str | None, exit_code: int | None) -> dict[str, Any]:
        return {
            "provider": self.provider, "billing_tier": self.billing_tier, "model": self.model, "effort": self.effort,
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


def classify_failure(text: str) -> str:
    if is_quota_exhausted_error(text):
        return "quota_exhausted"
    if "json-schema" in text.lower():
        return "schema_rejected"
    return "cli_failed"


def git_head(repo_root: Path) -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else ""


def load_contract_schema(path: Path) -> dict[str, Any]:
    try:
        schema = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"could not read JSON schema: {path}") from exc
    if not isinstance(schema, dict):
        raise RuntimeError(f"schema must be a JSON object: {path}")
    return schema


def anthropic_schema_text(schema: dict[str, Any]) -> str:
    return json.dumps({key: value for key, value in schema.items() if key != "$schema"})


def next_round_output(review_dir: Path) -> tuple[int, Path]:
    existing = sorted(review_dir.glob("round-*.json"))
    max_n = 0
    for p in existing:
        m = re.fullmatch(r"round-(\d+)\.json", p.name)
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


def extract_prior_summary(prev_result_path: Path | None) -> str:
    if not prev_result_path or not prev_result_path.is_file():
        return ""
    try:
        data = json.loads(prev_result_path.read_text(encoding="utf-8"))
    except Exception:
        return ""
    findings = data.get("findings") or []
    blockers = [f for f in findings if isinstance(f, dict) and str(f.get("priority", "")).upper() in ("P0", "P1")]
    obligations = data.get("next_obligations") or []
    parts = []
    if blockers:
        parts.append("Prior P0/P1 findings:\n" + json.dumps(blockers, ensure_ascii=False, indent=2))
    if obligations:
        parts.append("Prior obligations:\n" + json.dumps(obligations, ensure_ascii=False, indent=2))
    return "\n\n".join(parts)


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


def load_active_perspectives(contract_dir: Path, campaign_path: Path | None) -> str:
    if not campaign_path or not campaign_path.is_file():
        return ""
    try:
        camp = json.loads(campaign_path.read_text(encoding="utf-8"))
    except Exception:
        return ""
    persp_ids = camp.get("active_perspectives") or []
    sections: list[str] = []
    for pid in persp_ids:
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
    spec_docs: list[SpecDoc] | None = None,
) -> str:
    method_file = method_path_for(cfg.contract_dir, cfg.kind)
    schema_file = schema_path_for(cfg.contract_dir, cfg.kind)
    packet_text = cfg.packet_path.read_text(encoding="utf-8") if (cfg.packet_path and cfg.packet_path.is_file()) else ""
    campaign_text = cfg.campaign_path.read_text(encoding="utf-8") if (cfg.campaign_path and cfg.campaign_path.is_file()) else ""

    resp_path = cfg.response_note
    if resp_path is None:
        auto_resp = cfg.review_dir / "review-response.md"
        if auto_resp.is_file():
            resp_path = auto_resp
    response_text = resp_path.read_text(encoding="utf-8") if (resp_path and resp_path.is_file()) else ""
    prev_sha = str(prev_meta.get("reviewed_sha") or "unknown")

    if is_resuming:
        resume_tpl = load_prompt_file("re-review-resume.md").format(
            prev_sha=prev_sha,
            expected_sha=expected_sha,
        )
        sections = [
            resume_tpl,
            f"## 実行対象\n- kind: `{cfg.kind}`\n- repository: `{cfg.repo_root}`\n- expected_sha: `{expected_sha}`\n- previous_sha: `{prev_sha}`",
        ]
        if response_text:
            sections.append(f"## 著者回答メモ ({resp_path.name})\n{response_text}")
        spec_sec = render_spec_section(spec_docs or [], prev_meta.get("spec_bindings"), is_resuming=True)
        if spec_sec:
            sections.append(spec_sec)
        if packet_text:
            sections.append(f"## 更新パケット\n{packet_text}")
        return "\n\n".join(sections)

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
    sections = [common_role, kind_guide, binding_block]

    if method_file.is_file():
        sections.append(f"## 詳細契約メソッド ({method_file.name})\n{method_file.read_text(encoding='utf-8').strip()}")
    if campaign_text:
        sections.append(f"## Campaign JSON\n```json\n{campaign_text.strip()}\n```")
        persp_text = load_active_perspectives(cfg.contract_dir, cfg.campaign_path)
        if persp_text:
            sections.append(f"## 有効な品質ゲート観点（active_perspectives）\n{persp_text}")
    if packet_text:
        sections.append(f"## レビューパケット\n{packet_text.strip()}")
    spec_sec = render_spec_section(spec_docs or [], prev_meta.get("spec_bindings"), is_resuming=False)
    if spec_sec:
        sections.append(spec_sec)

    if include_prior_handoff and prev_meta:
        handoff_tpl = load_prompt_file("re-review-handoff.md").format(
            prev_sha=prev_sha,
            expected_sha=expected_sha,
        )
        sections.append(handoff_tpl)
        prev_out = Path(prev_meta["output_path"]) if prev_meta.get("output_path") else None
        prior_text = extract_prior_summary(prev_out)
        if prior_text:
            sections.append(prior_text)
        if response_text:
            sections.append(f"## 著者回答メモ\n{response_text}")

    return "\n\n".join(sections)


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


def _invoke_anthropic(
    cfg: RunConfig,
    candidate: Candidate,
    prompt: str,
    schema_text: str,
    resume_session_id: str | None,
) -> InvokeResult:
    env = os.environ.copy()
    home_dir: Path | None = None
    if candidate.billing_tier == "api_credit":
        key = resolve_secret_value(cfg.anthropic_key_env, cfg.env_file)
        if not key:
            return InvokeResult(reason_code="missing_api_key")
        home_dir = cfg.review_dir / ".review-home" / "anthropic"
        home_dir.mkdir(parents=True, exist_ok=True)
        env["CLAUDE_CONFIG_DIR"] = str(home_dir)
        env["ANTHROPIC_API_KEY"] = key
    else:
        # Subscription tier: explicitly strip API keys so OAuth subscription is used cleanly
        env.pop("ANTHROPIC_API_KEY", None)
        env.pop(cfg.anthropic_key_env, None)

    cmd = [
        cfg.claude_cmd,
        "-p",
        "--allowedTools",
        "Read,Grep,Glob",
        "--output-format",
        "json",
        "--json-schema",
        schema_text,
        "--model",
        candidate.model,
        "--effort",
        candidate.effort,
    ]
    if candidate.billing_tier == "api_credit":
        cmd.append("--bare")
    else:
        cmd.extend(["--permission-mode", "plan"])
    if resume_session_id:
        cmd.extend(["--resume", resume_session_id])

    try:
        proc = subprocess.run(
            cmd,
            input=prompt,
            cwd=str(cfg.repo_root),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        return InvokeResult(reason_code="cli_launch_failed", detail=str(exc))
    combined_err = (proc.stderr or "") + "\n" + (proc.stdout or "")
    if proc.returncode != 0:
        return InvokeResult(
            reason_code=classify_failure(combined_err), cli_exit_code=proc.returncode, detail=combined_err,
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
        usage=wrapper.get("usage") or {},
        home_dir=str(home_dir) if home_dir else None,
        cli_exit_code=0,
    )


def _invoke_openai(
    cfg: RunConfig,
    candidate: Candidate,
    prompt: str,
    resume_session_id: str | None,
) -> InvokeResult:
    env = os.environ.copy()
    home_dir: Path | None = None
    if candidate.billing_tier == "api_credit":
        key = resolve_secret_value(cfg.openai_key_env, cfg.env_file)
        if not key:
            return InvokeResult(reason_code="missing_api_key")
        home_dir = cfg.review_dir / ".review-home" / "openai"
        home_dir.mkdir(parents=True, exist_ok=True)
        env["CODEX_HOME"] = str(home_dir)
        env["OPENAI_API_KEY"] = key
    else:
        env.pop("OPENAI_API_KEY", None)
        env.pop(cfg.openai_key_env, None)

    cmd = [
        cfg.codex_cmd, "exec",
        "-m", candidate.model,
        "-c", f"model_reasoning_effort={candidate.effort}",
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
                capture_output=True, text=True, check=False,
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
            reason_code=classify_failure(combined_err), cli_exit_code=proc.returncode, detail=combined_err,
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


def find_session_meta(review_dir: Path, session_id: str) -> dict[str, Any]:
    def round_number(path: Path) -> int:
        match = re.fullmatch(r"round-(\d+)\.meta\.json", path.name)
        return int(match.group(1)) if match else -1

    rounds = sorted(review_dir.glob("round-*.meta.json"), key=round_number, reverse=True)
    for path in [review_dir / "latest.meta.json", *rounds]:
        meta = load_meta(path)
        if meta.get("session_id") == session_id:
            return meta
    return {}


def resolve_resume(
    cfg: RunConfig, prev_meta: dict[str, Any], candidate: Candidate, explicit_owner: tuple[str, str] | None,
) -> str | None:
    if not cfg.resume_target:
        return None
    route = (candidate.provider, candidate.billing_tier)
    if cfg.resume_target == "latest":
        if route == (prev_meta.get("provider"), prev_meta.get("billing_tier")):
            session_id = prev_meta.get("session_id")
            return str(session_id) if session_id else None
        return None
    if explicit_owner is None or route == explicit_owner:
        return cfg.resume_target
    return None


def plan_attempts(cfg: RunConfig, prev_meta: dict[str, Any]) -> list[Candidate]:
    providers = ["anthropic", "openai"] if cfg.provider == "auto" else [cfg.provider]
    previous_provider = prev_meta.get("provider")
    if cfg.resume_target and previous_provider in providers:
        providers.remove(previous_provider)
        providers.insert(0, previous_provider)

    models = {provider: cfg.model if cfg.model is not None else cfg.provider_models.get(provider)
              for provider in providers}
    efforts = {provider: cfg.effort if cfg.effort is not None else cfg.provider_efforts.get(provider, cfg.default_effort)
               for provider in providers}
    candidates = []
    tiers = []
    if cfg.billing != "sub-only":
        tiers.append("api_credit")
    if cfg.billing != "api-only":
        tiers.append("subscription")
    for tier in tiers:
        for provider in providers:
            model = models[provider]
            reason = None
            if model is None:
                reason = "missing_model"
            elif tier == "api_credit":
                key_env = cfg.anthropic_key_env if provider == "anthropic" else cfg.openai_key_env
                if not resolve_secret_value(key_env, cfg.env_file):
                    reason = "missing_api_key"
                elif is_circuit_open(provider)[0]:
                    reason = "circuit_open"
            candidates.append(Candidate(provider, tier, model, efforts[provider], reason))
    return candidates


def execute_review(cfg: RunConfig) -> tuple[int, dict[str, Any]]:
    t0 = time.monotonic()
    expected_sha = cfg.expected_sha or git_head(cfg.repo_root)
    if not expected_sha:
        return 64, {"ok": False, "error": "could not determine expected_sha (pass --expected-sha or run inside Git repo)"}

    schema_file = schema_path_for(cfg.contract_dir, cfg.kind)
    try:
        schema_text = anthropic_schema_text(load_contract_schema(schema_file))
    except RuntimeError as exc:
        return 64, {"ok": False, "error": str(exc)}

    latest_meta = load_latest_meta(cfg.review_dir)
    prev_meta = latest_meta
    explicit_owner = None
    if cfg.resume_target and cfg.resume_target != "latest":
        session_meta = find_session_meta(cfg.review_dir, cfg.resume_target)
        if session_meta:
            provider, tier = session_meta.get("provider"), session_meta.get("billing_tier")
            if (
                provider not in ("anthropic", "openai")
                or cfg.provider not in ("auto", provider)
                or tier not in ("api_credit", "subscription")
                or (cfg.billing == "api-only" and tier != "api_credit")
                or (cfg.billing == "sub-only" and tier != "subscription")
            ):
                return 64, {"ok": False, "error": "resume session owner is incompatible with --provider or --billing"}
            explicit_owner = (provider, tier)
            prev_meta = session_meta
        elif cfg.provider == "auto":
            return 64, {"ok": False, "error": "unknown resume session ID; specify a provider"}
    if cfg.output_path:
        output_path = cfg.output_path.resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        round_num = int(latest_meta.get("round") or 0) + 1
    else:
        round_num, output_path = next_round_output(cfg.review_dir)

    digest_before = get_worktree_digest(cfg.contract_dir, cfg.repo_root)
    try:
        spec_docs, resolved_scope_id = resolve_spec_documents(
            repo_root=cfg.repo_root,
            review_dir=cfg.review_dir,
            spec_scope=cfg.spec_scope,
            spec_dir=cfg.spec_dir,
            authority_paths=cfg.authority_paths,
            packet_path=cfg.packet_path,
            campaign_path=cfg.campaign_path,
            auto_spec=cfg.auto_spec,
            spec_dock_cmd=cfg.spec_dock_cmd,
            inline_limit_bytes=cfg.inline_limit_bytes,
        )
    except RuntimeError as exc:
        return 20, {"ok": False, "error": str(exc)}

    candidates = plan_attempts(cfg, prev_meta)
    if explicit_owner is not None:
        candidates.sort(key=lambda c: (c.provider, c.billing_tier) != explicit_owner)
    skipped = [c.record(None, "skipped", c.skip_reason, None) for c in candidates if c.skip_reason]
    if all(c.model is None for c in candidates):
        return 64, {"ok": False, "error": "no model configured for the permitted providers", "attempts": skipped}
    if all(c.skip_reason for c in candidates):
        return 3, {"ok": False, "error": "no available billing tier (API key unset or circuit open with --billing api-only)",
                   "attempts": skipped}

    attempts = skipped.copy()
    chosen_provider = ""
    chosen_tier = ""
    resumed_used = False
    payload: dict[str, Any] | None = None
    result = InvokeResult()

    for candidate in candidates:
        if candidate.skip_reason:
            continue
        provider, tier = candidate.provider, candidate.billing_tier
        resume_sid = resolve_resume(cfg, prev_meta, candidate, explicit_owner)
        can_resume = resume_sid is not None
        mode = "resume" if can_resume else "fresh"
        while True:
            include_prior = not can_resume and bool(prev_meta) and (bool(cfg.resume_target) or cfg.with_prior)
            prompt = build_prompt(
                cfg, expected_sha, prev_meta, is_resuming=can_resume,
                include_prior_handoff=include_prior, spec_docs=spec_docs,
            )
            if provider == "anthropic":
                result = _invoke_anthropic(cfg, candidate, prompt, schema_text, resume_sid)
            else:
                result = _invoke_openai(cfg, candidate, prompt, resume_sid)
            attempts.append(candidate.record(
                mode, "succeeded" if result.payload is not None else "failed",
                result.reason_code, result.cli_exit_code,
            ))
            if result.payload is not None or not can_resume or result.reason_code == "quota_exhausted":
                break
            can_resume = False
            resume_sid = None
            mode = "fresh"

        if result.payload is not None:
            payload = result.payload
            chosen_provider = provider
            chosen_tier = tier
            resumed_used = can_resume
            break

        if tier == "api_credit" and result.reason_code == "quota_exhausted":
            trip_circuit(provider, result.reason_code)
            continue

    if payload is None:
        return 20, {"ok": False, "error": "review execution failed: all candidates failed", "attempts": attempts}

    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    digest_after = get_worktree_digest(cfg.contract_dir, cfg.repo_root)
    if digest_before and digest_after and digest_before != digest_after:
        return 20, {"ok": False, "error": "worktree digest changed during read-only review; result rejected"}

    duration_sec = round(time.monotonic() - t0, 2)
    meta_record = {
        "round": round_num,
        "kind": cfg.kind,
        "provider": chosen_provider,
        "billing_tier": chosen_tier,
        "model": attempts[-1]["model"],
        "effort": attempts[-1]["effort"],
        "session_id": result.session_id,
        "resumed": resumed_used,
        "resume_requested": cfg.resume_target,
        "home_dir": result.home_dir,
        "reviewed_sha": expected_sha,
        "spec_scope": resolved_scope_id,
        "spec_bindings": [d.to_binding() for d in spec_docs],
        "output_path": str(output_path),
        "usage": result.usage or {},
        "duration_sec": duration_sec,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    meta_path = output_path.with_suffix(".meta.json")
    meta_path.write_text(json.dumps(meta_record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (cfg.review_dir / "latest.meta.json").write_text(json.dumps(meta_record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    exit_code = 0
    check_record: dict[str, Any] = {}
    check_path: Path | None = None
    if cfg.validate:
        prior_res = Path(prev_meta["output_path"]) if prev_meta.get("output_path") else None
        rc, check_record, _ = run_validate_review(
            contract_dir=cfg.contract_dir,
            kind=cfg.kind,
            result_path=output_path,
            expected_sha=expected_sha,
            campaign_path=cfg.campaign_path,
            prior_path=prior_res,
        )
        check_path = output_path.with_suffix(".check.json")
        check_path.write_text(json.dumps(check_record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        exit_code = rc

    summary = {
        "ok": exit_code == 0,
        "attempts": attempts,
        "exit_code": exit_code,
        "round": round_num,
        "kind": cfg.kind,
        "provider": chosen_provider,
        "billing_tier": chosen_tier,
        "resumed": resumed_used,
        "output_path": str(output_path),
        "meta_path": str(meta_path),
        "check_path": str(check_path) if check_path else None,
        "duration_sec": duration_sec,
    }
    return exit_code, summary
