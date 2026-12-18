"""Quota exhaustion detection and the per-provider circuit breaker with a recheck interval."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# Only the provider's own spend-limit and credit-balance messages count; generic words such as
# "payment required" or "402" can appear in warnings or review text and are not used.
QUOTA_PATTERNS = (
    # OpenAI
    "reached its configured spend limit",
    "insufficient_quota",
    "exceeded your current quota",
    "billing_hard_limit_reached",
    "billing hard limit",
    "credit_balance_exhausted",
    # Anthropic
    "credit balance is too low",
    "reached your specified api usage limits",
    "reached your specified workspace api usage limits",
)

# The subscription route keeps 0.7.0's classification unchanged: only API credit uses the narrow list.
SUBSCRIPTION_QUOTA_PATTERNS = (
    "credit_balance_exhausted",
    "insufficient_quota",
    "credit balance is too low",
    "exceeded your current quota",
    "quota exceeded",
    "billing hard limit",
    "out of credits",
    "payment required",
    "status 402",
    "http 402",
)

DEFAULT_RECHECK_SECONDS = 6 * 3600


def state_dir() -> Path:
    env_dir = os.environ.get("REVIEW_RUN_STATE_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return Path.home() / ".local" / "state" / "review-run"


def circuit_file(provider: str) -> Path:
    return state_dir() / f"circuit-{provider}.json"


def is_quota_exhausted_error(text: str, billing_tier: str = "api_credit") -> bool:
    tl = (text or "").lower()
    patterns = SUBSCRIPTION_QUOTA_PATTERNS if billing_tier == "subscription" else QUOTA_PATTERNS
    return any(pat in tl for pat in patterns)


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _write_atomic(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def is_circuit_open(
    provider: str, now: datetime | None = None, recheck_seconds: float = DEFAULT_RECHECK_SECONDS,
) -> tuple[bool, dict[str, Any]]:
    """Open until next_check_at; files from 0.7.0 and earlier stay open until tripped_at plus the interval."""
    cf = circuit_file(provider)
    if not cf.is_file():
        return False, {}
    try:
        data = json.loads(cf.read_text(encoding="utf-8"))
    except Exception:
        return False, {}
    if not isinstance(data, dict) or not data.get("open"):
        return False, {}
    next_check = _parse_time(data.get("next_check_at"))
    if next_check is None:
        tripped = _parse_time(data.get("tripped_at"))
        if tripped is None:
            return False, {}
        next_check = tripped + timedelta(seconds=recheck_seconds)
    data = {**data, "next_check_at": next_check.isoformat(timespec="seconds")}
    t = now or datetime.now(timezone.utc)
    return t < next_check, data


def trip_circuit(
    provider: str, reason: str, now: datetime | None = None, recheck_seconds: float = DEFAULT_RECHECK_SECONDS,
) -> Path:
    t = now or datetime.now(timezone.utc)
    cf = circuit_file(provider)
    _write_atomic(cf, {
        "provider": provider,
        "open": True,
        "tripped_at": t.isoformat(timespec="seconds"),
        "next_check_at": (t + timedelta(seconds=recheck_seconds)).isoformat(timespec="seconds"),
        "reason": reason[:300],
    })
    return cf


def close_circuit(provider: str) -> bool:
    """Close after an API-credit success; a state-file error is reported and never loses the review."""
    try:
        circuit_file(provider).unlink()
    except FileNotFoundError:
        return False
    except OSError as exc:
        print(f"review-run: could not close the circuit for {provider}: {exc}", file=sys.stderr)
        return False
    return True


def api_credit_file(provider: str) -> Path:
    return state_dir() / f"api-credit-{provider}.json"


def record_api_credit(provider: str, record: dict[str, Any], now: datetime | None = None) -> None:
    """Keep the last API-credit attempt for status; only the classification, never raw output."""
    t = now or datetime.now(timezone.utc)
    try:
        _write_atomic(api_credit_file(provider), {
            "provider": provider,
            "at": t.isoformat(timespec="seconds"),
            **{key: record.get(key) for key in ("outcome", "reason_code", "backend", "model")},
        })
    except OSError as exc:
        print(f"review-run: could not record the API credit attempt for {provider}: {exc}", file=sys.stderr)


def last_api_credit(provider: str) -> dict[str, Any] | None:
    try:
        data = json.loads(api_credit_file(provider).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def reset_circuit(provider: str | None = None) -> list[str]:
    targets = [provider] if provider else ["anthropic", "openai"]
    cleared: list[str] = []
    for p in targets:
        cf = circuit_file(p)
        if cf.exists():
            cf.unlink()
            cleared.append(p)
    return cleared
