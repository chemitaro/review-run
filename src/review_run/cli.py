"""CLI entrypoint for `review-run`."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from . import __version__
from .circuit import is_circuit_open, last_api_credit, reset_circuit
from .config import DEFAULT_API_BACKEND, load_user_config, resolve_secret_value
from .contracts import resolve_contract_dir
from .pin import pin_documents
from .runner import RunConfig, execute_review, load_latest_meta
from .workbench import ensure_review_dir

REMOVED_RUN_OPTIONS = {
    "--spec-scope": "store",
    "--spec-dir": "store",
    "--authority": "append",
    "--no-auto-spec": "store_true",
    "--spec-dock-cmd": "store",
}

EPILOG = """Configuration & environment variables (secret values are never printed or logged):
  ~/.config/review-run/config.toml  User config (see config.example.toml) for key variable names & defaults
  ~/.config/review-run/.env         Optional chmod 600 .env file for API keys (or pass --env-file)
  REVIEW_RUN_CONFIG                 Override config.toml path
  REVIEW_RUN_ENV_FILE               Override .env file path
  REVIEW_RUN_ANTHROPIC_API_KEY      Default Anthropic API-credit key env name (overridable in config.toml)
  REVIEW_RUN_OPENAI_API_KEY         Default OpenAI API-credit key env name (overridable in config.toml)
  REVIEW_CONTRACT_DIR               Override default ~/.agents/libexec/review-contracts
  USE_WORKBENCH_SCRIPT              Override default ~/.agents/skills/use-workbench/scripts/use-workbench

Gemini Web (explicit --provider google only, subscription, neon, no effort or fallback)
  Use a dedicated .workbench/.../gemini review directory. Run --preview, inspect the prompt and every
  copy, then replace --preview with --approve-input SHA256. Repeat for --resume (3 turns max).
  Preview pins a clean commit. Later edits do not move the verdict to a new HEAD.
  Use snapshot list and snapshot gc --repo . --review-dir DIR before retiring the series.
  Never resend after interruption. Use review-run recover --repo . --review-dir DIR.
  Only after failed recovery and confirming all processes stopped, use --abandon REQ --reason TEXT.
  Read README.md for privacy limits, required Task v2 setup and migration precautions.

API-credit backend
  Set [providers.<provider>].api_backend to pi, or use the default (claude for Anthropic,
  codex for OpenAI). Subscription attempts use the official CLI for the provider.
  Install Pi with npm install -g @mariozechner/pi-coding-agent and override its executable
  with run --pi-cmd if needed. Pi uses isolated settings and workspace directories and
  the selected API key via its environment. The available tools are read, grep, find,
  ls, and git_readonly. git_readonly requires Git 2.45 or later and disallows lazy fetching.
  Review summaries and metadata record backend for the selected route and for attempts.
  Only provider spend-limit or credit-balance messages, such as credit_balance_exhausted or
  "reached its configured spend limit", count as quota_exhausted. They open the circuit for
  that provider and advance to the next candidate. The circuit skips that provider's API
  credit until [defaults].circuit_recheck_hours (default 6) have passed; the next run then
  tries again, closing it on success and reopening it on exhaustion. A Pi error response
  that is not exhaustion is api_error. When a subscription run did not use API credit,
  the summary and metadata show api_credit_fallback and stderr has one WARNING line.
  Pi also loads anthropic_thinking.ts, which sends Claude 5 models adaptive thinking.
  Pi prompts end with the full output JSON Schema of the contract and ask for reviewed_sha.

Exit codes (aligned with validate-review.py):
  0   Local Google preview (validated=false), review passed, or an unvalidated result was written with --no-validate
  10  Valid review failed (P0/P1 findings present; fix and re-run with --resume)
  20  HEAD or document binding mismatch, reviewer execution failure, or invalid review result
  3   No available API credit when --billing api-only is set
  64  Usage or input error (missing specification documents, invalid inputs, unsafe workbench)

Specification inputs and review artifacts
  spec and code require a JSON packet (packet_version 2) with at least one documents entry.
  quality-gate requires a campaign with authority_paths. An optional packet cannot list documents.
  Use review-run pin to build the document list. Legacy document selection options return
  exit 64 with migration instructions. Missing documents and invalid inputs also return exit 64.
  Anthropic uses a schema copy with top-level $schema and $id removed, conditionals removed, and missing
  types inferred. Validation uses the original contract. A schema that cannot be converted produces exit 64.

  On resume or a fresh --with-prior run with prior metadata, review-response.md is picked up automatically.
  Use --response-note for an explicit file or --no-response-note to disable auto-detection. These flags
  are mutually exclusive. Included notes are reported to stderr and recorded as response_note in meta
  with the path, source, and SHA-256. The field is null when no note is included.
  Output files are round-<n>.json, round-<n>.meta.json, and round-<n>.check.json (when validated).
  With --output, .meta.json and .check.json replace the requested output's extension.
  --no-validate reports validated: false and leaves latest.meta.json unchanged.

Examples:
  # Pin reviewed documents to the current commit or to their content hash
  review-run pin --repo . --dir docs/specs/iss-123 --packet packet.json

  # Default (no --resume): always starts a FRESH reviewer session
  review-run run --kind spec --repo . --slug iss-123 --packet packet.json

  # Re-review (same reviewer session): pass --resume to continue the latest session in review-dir
  review-run run --kind spec --repo . --slug iss-123 --packet packet.json --resume

  # Re-review from a specific session ID
  review-run run --kind spec --repo . --slug iss-123 --packet packet.json --resume <session_id>

  # Fresh reviewer session that still carries the prior P0/P1 findings and the author's response note.
  # quality-gate always passes the prior obligations, on every route, with or without --with-prior.
  review-run run --kind spec --repo . --slug iss-123 --packet packet.json --with-prior

  # Check API key availability, config paths, circuit-breaker state (next_check_at),
  # the last API-credit attempt (last_api_credit), and latest review round
  review-run status --repo . --kind spec --slug iss-123

  # Clear the quota circuit breaker now, for example after raising a provider spend limit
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

    queue = sub.add_parser("queue", help="Hold or release new Gemini starts, inspect queue status, manage tickets, read metrics or use report --ticket for a shareable snapshot.")
    queue.add_argument("action", choices=("hold", "release-hold", "register", "status", "gate", "cancel", "metrics", "browser", "report"))
    queue.add_argument("--request-id")
    queue.add_argument("--kind", choices=("task", "chat", "deep-research", "quality-gate", "spec", "code"))
    queue.add_argument("--repo")
    queue.add_argument("--review-dir")
    queue.add_argument("--ticket", help="Local reservation ID from the ticket field of queue register")
    queue.add_argument("--expected-sha")
    queue.add_argument("--contract-dir", type=Path)
    queue.add_argument("--since", help="ISO 8601 cohort start (inclusive)")
    queue.add_argument("--until", help="ISO 8601 observation end (exclusive)")

    snapshot = sub.add_parser("snapshot", help="List Gemini snapshots or reclaim one review series.")
    snapshot.add_argument("action", choices=("list", "gc"))
    snapshot.add_argument("--repo", default=".")
    snapshot.add_argument("--review-dir")
    action = snapshot.add_mutually_exclusive_group()
    action.add_argument("--ack-late", metavar="REQ", help="Confirm late findings have been checked")
    action.add_argument("--discard", metavar="TOKEN", help="Withdraw an unreserved preview")

    recover = sub.add_parser("recover", help="Check a Google reservation and recover without resending.")
    recover.add_argument("--repo", default=".")
    recover.add_argument("--review-dir", required=True, help="Original .workbench/.../gemini review directory")
    recover.add_argument("--abandon", metavar="REQ", help="After failed recovery, attest all processes stopped and abandon")
    recover.add_argument("--reason", help="Required explanation for --abandon")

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
    sp_run.add_argument("--packet", default=None, help="Input review packet (JSON, packet_version 2)")
    sp_run.add_argument("--campaign", default=None, help="Campaign JSON path (required for --kind quality-gate)")
    sp_run.add_argument("--output", default=None, help="Output JSON path (default: auto-numbered round-<n>.json in review-dir)")
    sp_run.add_argument("--expected-sha", default=None, help="Expected git HEAD SHA (default: git rev-parse HEAD)")
    response_note = sp_run.add_mutually_exclusive_group()
    response_note.add_argument("--response-note", default=None, help="Author response note (default: auto-detect review-response.md in review-dir)")
    response_note.add_argument("--no-response-note", action="store_true", help="Disable automatic inclusion of review-response.md")
    sp_run.add_argument("--provider", default=None, choices=("auto", "anthropic", "openai", "google"), help="Reviewer provider (default: from config.toml or auto)")
    sp_run.add_argument("--billing", default=None, choices=("auto", "api-only", "sub-only"), help="Billing tier policy (default: from config.toml or auto)")
    sp_run.add_argument("--backend", help="gemini-web for explicit Google reviews")
    sp_run.add_argument("--gemini-cmd", help="Single Gemini Web CLI executable")
    sp_run.add_argument("--queue-ticket", help="Local reservation ID from the ticket field of queue register")
    sp_run.add_argument("--preview", action="store_true", help="Prepare Google inputs locally without sending")
    sp_run.add_argument("--approve-input", metavar="SHA256", help="Approve the inspected Google preview for one run")
    sp_run.add_argument("--model", default=None, help="Override the model for every selected provider (passed as supplied)")
    sp_run.add_argument("--effort", default=None, help="Override the reasoning effort for every selected provider (passed as supplied)")
    sp_run.add_argument(
        "--resume",
        nargs="?",
        const="latest",
        default=None,
        metavar="SESSION_ID",
        help="Bare `--resume` continues latest.meta.json in review-dir; `--resume <SESSION_ID>` continues that exact session. For a digest-rejected session, bare resume starts fresh and an explicit ID returns 64. Omit for a fresh session (default).",
    )
    sp_run.add_argument("--with-prior", action="store_true", help="On a fresh session, inject the prior P0/P1 findings from latest.meta.json and the author's response note. quality-gate passes the prior obligations on every route regardless of this flag.")
    for flag, action in REMOVED_RUN_OPTIONS.items():
        sp_run.add_argument(flag, action=action, default=None, help=argparse.SUPPRESS)
    sp_run.add_argument("--inline-limit-kb", type=int, default=None, help="Inline spec size ceiling in KB before switching to .workbench snapshot (default: 120)")
    sp_run.add_argument("--contract-dir", default=None, help="Path to review-contracts directory")
    sp_run.add_argument("--config", default=None, help="Path to config.toml (default: ~/.config/review-run/config.toml)")
    sp_run.add_argument("--env-file", default=None, help="Path to .env file holding API keys (default: ~/.config/review-run/.env if present)")
    sp_run.add_argument("--no-validate", action="store_true", help="Skip automatic validate-review.py check")
    sp_run.add_argument("--claude-cmd", default="claude", help="Claude CLI executable (default: claude)")
    sp_run.add_argument("--codex-cmd", default="codex", help="Codex CLI executable (default: codex)")
    sp_run.add_argument("--pi-cmd", default="pi", help="Pi CLI executable for the Pi API-credit backend (default: pi)")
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

    sp_pin = sub.add_parser("pin", help="Build a pinned document list for a packet or campaign")
    sp_pin.add_argument("--repo", metavar="REPO", help="Repository used to resolve document paths (required)")
    sp_pin.add_argument("--doc", action="append", default=[], metavar="ROLE=PATH", help="Document to pin (repeatable)")
    sp_pin.add_argument("--dir", action="append", default=[], metavar="DIR", help="Directory of specification files (repeatable)")
    sp_pin.add_argument("--format", default="packet", metavar="{packet,authority-paths}", help="Output format (default: packet)")
    sp_pin.add_argument("--packet", metavar="FILE", help="JSON packet to update (required for packet format)")
    sp_pin.add_argument("--replace", action="store_true", help="Replace documents and refresh existing HEAD, worktree and round-N.json output bindings")
    sp_pin.add_argument("--dry-run", action="store_true", help="Print the resulting packet without writing it")
    return p


def circuit_view(info: dict) -> dict:
    # The stored reason and legacy fields stay out of status.
    return {key: info.get(key) for key in ("provider", "open", "tripped_at", "next_check_at")}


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
    recheck_seconds = ucfg.circuit_recheck_hours * 3600
    anth_open, anth_info = is_circuit_open("anthropic", recheck_seconds=recheck_seconds)
    oai_open, oai_info = is_circuit_open("openai", recheck_seconds=recheck_seconds)
    out = {
        "ok": True,
        "circuit_recheck_hours": ucfg.circuit_recheck_hours,
        "config_path": str(ucfg.config_path) if ucfg.config_path else None,
        "env_file": str(ucfg.env_file) if ucfg.env_file else None,
        "anthropic": {
            "api_key_set": bool(resolve_secret_value(anth_env, ucfg.env_file)),
            "api_key_env": anth_env,
            "circuit_open": anth_open,
            "circuit_info": circuit_view(anth_info) if anth_open else None,
            "last_api_credit": last_api_credit("anthropic"),
            "model": ucfg.provider_models.get("anthropic"),
            "effort": ucfg.provider_efforts.get("anthropic", ucfg.effort),
            "billing": ucfg.provider_billing.get("anthropic", "auto"),
            "api_backend": ucfg.provider_api_backends.get("anthropic", DEFAULT_API_BACKEND["anthropic"]),
        },
        "openai": {
            "api_key_set": bool(resolve_secret_value(oai_env, ucfg.env_file)),
            "api_key_env": oai_env,
            "circuit_open": oai_open,
            "circuit_info": circuit_view(oai_info) if oai_open else None,
            "last_api_credit": last_api_credit("openai"),
            "model": ucfg.provider_models.get("openai"),
            "effort": ucfg.provider_efforts.get("openai", ucfg.effort),
            "billing": ucfg.provider_billing.get("openai", "auto"),
            "api_backend": ucfg.provider_api_backends.get("openai", DEFAULT_API_BACKEND["openai"]),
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
    for flag in REMOVED_RUN_OPTIONS:
        if getattr(args, flag[2:].replace("-", "_")) is not None:
            error = (
                f"{flag} was removed in 0.2.0; list documents in the JSON packet "
                "(packet_version 2) or build them with `review-run pin`"
            )
            print(json.dumps({"ok": False, "error": error}))
            return 64
    try:
        ucfg = load_user_config(
            Path(args.config) if args.config else None,
            Path(args.env_file) if args.env_file else None,
        )
    except RuntimeError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 64

    try:
        repo_root = Path(args.repo).expanduser().resolve()
        contract_dir = resolve_contract_dir(Path(args.contract_dir) if args.contract_dir else None)
        packet_path = Path(args.packet).expanduser().absolute() if args.packet is not None else None
        campaign_path = Path(args.campaign).expanduser().absolute() if args.campaign is not None else None
        response_note = Path(args.response_note).expanduser().absolute() if args.response_note else None
        if args.provider == "google":
            group = {"spec": "spec-review", "code": "code-review", "quality-gate": "final-quality-gate"}[args.kind]
            review_dir = (Path(args.review_dir).expanduser().absolute() if args.review_dir else
                          repo_root / ".workbench" / group / (args.slug or "default") / "gemini")
        else:
            if response_note:
                response_note = response_note.resolve()
            review_dir = ensure_review_dir(
                repo_root=repo_root,
                kind=args.kind,
                slug=args.slug,
                review_dir=Path(args.review_dir).expanduser() if args.review_dir else None,
            )
    except (OSError, RuntimeError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 64

    inline_kb = args.inline_limit_kb if args.inline_limit_kb is not None else ucfg.inline_limit_kb
    cfg = RunConfig(
        kind=args.kind,
        repo_root=repo_root,
        review_dir=review_dir,
        contract_dir=contract_dir,
        packet_path=packet_path,
        campaign_path=campaign_path,
        output_path=Path(args.output).expanduser().absolute() if args.output else None,
        provider=args.provider or ucfg.provider,
        backend=args.backend, preview=args.preview, approve_input=args.approve_input,
        gemini_cmd=args.gemini_cmd, queue_ticket=args.queue_ticket,
        google_arguments=hashlib.sha256(json.dumps({k: v for k, v in vars(args).items()
            if k not in ("preview", "approve_input") and (k != "queue_ticket" or v is not None)}, sort_keys=True).encode()).hexdigest() if args.provider == "google" else None,
        billing=args.billing or ucfg.billing,
        model=args.model,
        effort=args.effort,
        default_effort=ucfg.effort,
        provider_models=ucfg.provider_models,
        provider_efforts=ucfg.provider_efforts,
        provider_billing=ucfg.provider_billing,
        provider_api_backends=ucfg.provider_api_backends,
        circuit_recheck_seconds=ucfg.circuit_recheck_hours * 3600,
        fresh=args.resume is None,
        resume_target=args.resume,
        with_prior=args.with_prior,
        response_note=response_note,
        no_response_note=args.no_response_note,
        expected_sha=args.expected_sha,
        validate=not args.no_validate,
        claude_cmd=args.claude_cmd,
        codex_cmd=args.codex_cmd,
        pi_cmd=args.pi_cmd,
        anthropic_key_env=args.anthropic_key_env or ucfg.anthropic_key_env,
        openai_key_env=args.openai_key_env or ucfg.openai_key_env,
        env_file=ucfg.env_file,
        inline_limit_bytes=max(1, inline_kb) * 1024,
    )
    rc, summary = execute_review(cfg)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return rc


def cmd_pin(args: argparse.Namespace) -> int:
    try:
        result = pin_documents(args.repo, args.doc, args.dir, args.format, args.packet, args.replace, args.dry_run)
        output = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2)
    except (OSError, ValueError, RuntimeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 64
    print(output)
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    # argparse echoes invalid values. Keep even malformed report requests private.
    if argv[:2] == ["queue", "report"]:
        options = argv[2:]
        if not (options in (["-h"], ["--help"])
                or len(options) == 1 and options[0].startswith("--ticket=")
                or len(options) == 2 and options[0] == "--ticket" and not options[1].startswith("-")):
            argv = argv[:2]
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.subcmd == "snapshot":
        from .google import snapshot_command
        rc, info = snapshot_command(args)
        print(json.dumps(info, ensure_ascii=False))
        return rc
    if args.subcmd == "queue":
        from .review_queue import command
        rc, info = command(args)
        print(json.dumps(info, ensure_ascii=False))
        return rc
    if args.subcmd == "recover":
        from .google import recover_command
        rc, info = recover_command(args)
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return rc
    if args.subcmd == "status":
        return cmd_status(args)
    if args.subcmd == "reset-circuit":
        return cmd_reset(args)
    if args.subcmd == "pin":
        return cmd_pin(args)
    return cmd_run(args)


if __name__ == "__main__":
    raise SystemExit(main())
