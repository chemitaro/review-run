"""CLI entrypoint for `review-run`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .circuit import is_circuit_open, reset_circuit
from .config import load_user_config, resolve_secret_value
from .contracts import resolve_contract_dir
from .runner import RunConfig, execute_review, load_latest_meta
from .workbench import ensure_review_dir

EPILOG = """Configuration & environment variables (secret values are never printed or logged):
  ~/.config/review-run/config.toml  User config (see config.example.toml) for key variable names & defaults
  ~/.config/review-run/.env         Optional chmod 600 .env file for API keys (or pass --env-file)
  REVIEW_RUN_CONFIG                 Override config.toml path
  REVIEW_RUN_ENV_FILE               Override .env file path
  REVIEW_RUN_ANTHROPIC_API_KEY      Default Anthropic API-credit key env name (overridable in config.toml)
  REVIEW_RUN_OPENAI_API_KEY         Default OpenAI API-credit key env name (overridable in config.toml)
  REVIEW_CONTRACT_DIR               Override default ~/.agents/libexec/review-contracts
  USE_WORKBENCH_SCRIPT              Override default ~/.agents/skills/use-workbench/scripts/use-workbench

Exit codes (aligned with validate-review.py):
  0   Review passed (zero P0/P1 findings and schema valid)
  10  Valid review failed (P0/P1 findings present; fix and re-run with --resume)
  20  Mechanical or validation failure (invalid JSON, binding mismatch, or CLI error)
  3   No available API credit when --billing api-only is set
  64  Usage or input error (missing specification documents, invalid inputs, unsafe workbench)

Specification inputs and review artifacts
  spec and code require at least one nonblank specification document, including on --resume.
  Supply --spec-dir, --authority, or packet/campaign document paths. SpecDock automatic resolution is disabled.
  --spec-scope is deprecated and will be removed in 0.2.0. Use --spec-dir or packet documents.
  An explicit scope that cannot be resolved produces exit 64.
  Missing or unreadable explicit inputs, a --spec-dir without candidate files, and invalid campaign JSON
  or authority_paths produce exit 64. For spec and code, a packet with missing or unparsed document
  entries also produces exit 64. Use JSON or one-line YAML {path: ..., role: ...} entries and authority_paths: [a, b].
  Anthropic uses a schema copy with top-level $schema and $id removed, conditionals removed, and missing
  types inferred. Validation uses the original contract. A schema that cannot be converted produces exit 64.

  On resume or a fresh --with-prior run with prior metadata, review-response.md is picked up automatically.
  Use --response-note for an explicit file or --no-response-note to disable auto-detection. These flags
  are mutually exclusive. Included notes are reported to stderr and recorded as response_note in meta
  with the path, source, and SHA-256. The field is null when no note is included.
  Output files are round-<n>.json, round-<n>.meta.json, and round-<n>.check.json (when validated).
  With --output, .meta.json and .check.json replace the requested output's extension.

Examples:
  # Default (no --resume): always starts a FRESH reviewer session
  review-run run --kind spec --repo . --slug iss-123 --packet packet.yaml

  # Re-review (same reviewer session): pass --resume to continue the latest session in review-dir
  review-run run --kind spec --repo . --slug iss-123 --packet packet.yaml --resume

  # Re-review from a specific session ID
  review-run run --kind spec --repo . --slug iss-123 --packet packet.yaml --resume <session_id>

  # Fresh reviewer session that still carries prior P0/P1 findings/obligations
  review-run run --kind spec --repo . --slug iss-123 --packet packet.yaml --with-prior

  # Check API key availability, config paths, circuit-breaker state, and latest review round
  review-run status --repo . --kind spec --slug iss-123

  # Reset monthly quota circuit breaker after credits refresh
  review-run reset-circuit
"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="review-run",
        description="Vendor-agnostic CLI reviewer (spec, code, quality-gate) with API-credit-first execution, automatic subscription fallback, safe .workbench resolution, and explicit --resume [SESSION_ID] continuity (fresh by default).",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="subcmd", required=True)

    # run
    sp_run = sub.add_parser(
        "run",
        help="Run a review (fresh by default; pass --resume [SESSION_ID] to continue a reviewer session).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=EPILOG,
    )
    sp_run.add_argument("--kind", required=True, choices=("spec", "code", "quality-gate"), help="Review kind")
    sp_run.add_argument("--repo", default=".", help="Target repository/worktree root (default: current directory)")
    sp_run.add_argument("--slug", default=None, help="Review slug under .workbench/<kind>-review/<slug>/")
    sp_run.add_argument("--review-dir", default=None, help="Explicit review directory inside .workbench/")
    sp_run.add_argument("--packet", default=None, help="Input review packet (YAML or JSON)")
    sp_run.add_argument("--campaign", default=None, help="Campaign JSON path (required for --kind quality-gate validation)")
    sp_run.add_argument("--output", default=None, help="Output JSON path (default: auto-numbered round-<n>.json in review-dir)")
    sp_run.add_argument("--expected-sha", default=None, help="Expected git HEAD SHA (default: git rev-parse HEAD)")
    response_note = sp_run.add_mutually_exclusive_group()
    response_note.add_argument("--response-note", default=None, help="Author response note (default: auto-detect review-response.md in review-dir)")
    response_note.add_argument("--no-response-note", action="store_true", help="Disable automatic inclusion of review-response.md")
    sp_run.add_argument("--provider", default=None, choices=("auto", "anthropic", "openai"), help="Reviewer provider (default: from config.toml or auto)")
    sp_run.add_argument("--billing", default=None, choices=("auto", "api-only", "sub-only"), help="Billing tier policy (default: from config.toml or auto)")
    sp_run.add_argument("--model", default=None, help="Override the model for every selected provider (passed as supplied)")
    sp_run.add_argument("--effort", default=None, help="Override the reasoning effort for every selected provider (passed as supplied)")
    sp_run.add_argument(
        "--resume",
        nargs="?",
        const="latest",
        default=None,
        metavar="SESSION_ID",
        help="Continue a previous reviewer session: bare `--resume` continues latest.meta.json in review-dir; `--resume <SESSION_ID>` continues that exact session. Omit for a fresh session (default).",
    )
    sp_run.add_argument("--with-prior", action="store_true", help="On a fresh session, inject prior P0/P1 findings/obligations from latest.meta.json")
    sp_run.add_argument("--spec-scope", default=None, help="Deprecated SpecDock Scope ID, resolved via `spec-dock scope show --json`; removed in 0.2.0")
    sp_run.add_argument("--spec-dir", default=None, help="Explicit specification directory (e.g. docs/specs/<slug>)")
    sp_run.add_argument("--authority", action="append", default=[], help="Additional authority/decision file to include (repeatable)")
    sp_run.add_argument("--no-auto-spec", action="store_true", help="Compatibility flag with no effect since 0.1.3; automatic spec resolution is disabled")
    sp_run.add_argument("--spec-dock-cmd", default="spec-dock", help="SpecDock CLI executable used only with --spec-scope (default: spec-dock)")
    sp_run.add_argument("--inline-limit-kb", type=int, default=None, help="Inline spec size ceiling in KB before switching to .workbench snapshot (default: 120)")
    sp_run.add_argument("--contract-dir", default=None, help="Path to review-contracts directory")
    sp_run.add_argument("--config", default=None, help="Path to config.toml (default: ~/.config/review-run/config.toml)")
    sp_run.add_argument("--env-file", default=None, help="Path to .env file holding API keys (default: ~/.config/review-run/.env if present)")
    sp_run.add_argument("--no-validate", action="store_true", help="Skip automatic validate-review.py check")
    sp_run.add_argument("--claude-cmd", default="claude", help="Claude CLI executable (default: claude)")
    sp_run.add_argument("--codex-cmd", default="codex", help="Codex CLI executable (default: codex)")
    sp_run.add_argument("--anthropic-key-env", default=None, help="Override env var name holding Anthropic API-credit key")
    sp_run.add_argument("--openai-key-env", default=None, help="Override env var name holding OpenAI API-credit key")

    # status
    sp_st = sub.add_parser("status", help="Show API key presence, config paths, circuit-breaker state, and latest review round.")
    sp_st.add_argument("--repo", default=".")
    sp_st.add_argument("--kind", choices=("spec", "code", "quality-gate"), default=None)
    sp_st.add_argument("--slug", default=None)
    sp_st.add_argument("--review-dir", default=None)
    sp_st.add_argument("--config", default=None)
    sp_st.add_argument("--env-file", default=None)
    sp_st.add_argument("--anthropic-key-env", default=None)
    sp_st.add_argument("--openai-key-env", default=None)

    # reset-circuit
    sp_rs = sub.add_parser("reset-circuit", help="Clear quota exhaustion circuit-breaker state.")
    sp_rs.add_argument("--provider", choices=("anthropic", "openai"), default=None, help="Specific provider (default: both)")

    return p


def cmd_status(args: argparse.Namespace) -> int:
    try:
        ucfg = load_user_config(
            Path(args.config) if args.config else None,
            Path(args.env_file) if args.env_file else None,
        )
    except RuntimeError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 64
    anth_env = args.anthropic_key_env or ucfg.anthropic_key_env
    oai_env = args.openai_key_env or ucfg.openai_key_env
    anth_open, anth_info = is_circuit_open("anthropic")
    oai_open, oai_info = is_circuit_open("openai")
    out = {
        "ok": True,
        "config_path": str(ucfg.config_path) if ucfg.config_path else None,
        "env_file": str(ucfg.env_file) if ucfg.env_file else None,
        "anthropic": {
            "api_key_set": bool(resolve_secret_value(anth_env, ucfg.env_file)),
            "api_key_env": anth_env,
            "circuit_open": anth_open,
            "circuit_info": {key: value for key, value in anth_info.items() if key != "reason"} if anth_open else None,
            "model": ucfg.provider_models.get("anthropic"),
            "effort": ucfg.provider_efforts.get("anthropic", ucfg.effort),
            "billing": ucfg.provider_billing.get("anthropic", "auto"),
        },
        "openai": {
            "api_key_set": bool(resolve_secret_value(oai_env, ucfg.env_file)),
            "api_key_env": oai_env,
            "circuit_open": oai_open,
            "circuit_info": {key: value for key, value in oai_info.items() if key != "reason"} if oai_open else None,
            "model": ucfg.provider_models.get("openai"),
            "effort": ucfg.provider_efforts.get("openai", ucfg.effort),
            "billing": ucfg.provider_billing.get("openai", "auto"),
        },
    }
    if args.review_dir:
        out["latest_meta"] = load_latest_meta(Path(args.review_dir).expanduser().resolve())
    elif args.kind and args.slug:
        repo_root = Path(args.repo).expanduser().resolve()
        kind_dir = {"spec": "spec-review", "code": "code-review", "quality-gate": "final-quality-gate"}[args.kind]
        cand = repo_root / ".workbench" / kind_dir / args.slug
        out["latest_meta"] = load_latest_meta(cand) if cand.is_dir() else {}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_reset(args: argparse.Namespace) -> int:
    cleared = reset_circuit(args.provider)
    print(json.dumps({"ok": True, "cleared": cleared}, ensure_ascii=False))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    if args.spec_scope:
        print(
            "review-run: warning: --spec-scope is deprecated and will be removed in 0.2.0; "
            "use --spec-dir or packet documents",
            file=sys.stderr,
        )
    try:
        ucfg = load_user_config(
            Path(args.config) if args.config else None,
            Path(args.env_file) if args.env_file else None,
        )
    except RuntimeError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 64

    repo_root = Path(args.repo).expanduser().resolve()
    contract_dir = resolve_contract_dir(Path(args.contract_dir) if args.contract_dir else None)

    try:
        review_dir = ensure_review_dir(
            repo_root=repo_root,
            kind=args.kind,
            slug=args.slug,
            review_dir=Path(args.review_dir).expanduser() if args.review_dir else None,
        )
    except RuntimeError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 64

    inline_kb = args.inline_limit_kb if args.inline_limit_kb is not None else ucfg.inline_limit_kb
    cfg = RunConfig(
        kind=args.kind,
        repo_root=repo_root,
        review_dir=review_dir,
        contract_dir=contract_dir,
        packet_path=Path(args.packet).expanduser().resolve() if args.packet else None,
        campaign_path=Path(args.campaign).expanduser().resolve() if args.campaign else None,
        output_path=Path(args.output).expanduser().absolute() if args.output else None,
        provider=args.provider or ucfg.provider,
        billing=args.billing or ucfg.billing,
        model=args.model,
        effort=args.effort,
        default_effort=ucfg.effort,
        provider_models=ucfg.provider_models,
        provider_efforts=ucfg.provider_efforts,
        provider_billing=ucfg.provider_billing,
        fresh=args.resume is None,
        resume_target=args.resume,
        with_prior=args.with_prior,
        response_note=Path(args.response_note).expanduser().resolve() if args.response_note else None,
        no_response_note=args.no_response_note,
        expected_sha=args.expected_sha,
        validate=not args.no_validate,
        claude_cmd=args.claude_cmd,
        codex_cmd=args.codex_cmd,
        anthropic_key_env=args.anthropic_key_env or ucfg.anthropic_key_env,
        openai_key_env=args.openai_key_env or ucfg.openai_key_env,
        env_file=ucfg.env_file,
        spec_scope=args.spec_scope,
        spec_dir=Path(args.spec_dir).expanduser() if args.spec_dir else None,
        authority_paths=[Path(a).expanduser() for a in (args.authority or [])],
        spec_dock_cmd=args.spec_dock_cmd,
        inline_limit_bytes=max(1, inline_kb) * 1024,
    )
    rc, summary = execute_review(cfg)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.subcmd == "status":
        return cmd_status(args)
    if args.subcmd == "reset-circuit":
        return cmd_reset(args)
    return cmd_run(args)


if __name__ == "__main__":
    raise SystemExit(main())
