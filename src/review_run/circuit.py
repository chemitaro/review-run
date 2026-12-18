"""Quota exhaustion detection and monthly circuit breaker state."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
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


def state_dir() -> Path:
    env_dir = os.environ.get("REVIEW_RUN_STATE_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return Path.home() / ".local" / "state" / "review-run"


def circuit_file(provider: str) -> Path:
    return state_dir() / f"circuit-{provider}.json"


def current_month_key(now: datetime | None = None) -> str:
    t = now or datetime.now(timezone.utc)
    return t.strftime("%Y-%m")


def is_quota_exhausted_error(text: str) -> bool:
    tl = (text or "").lower()
    return any(pat in tl for pat in QUOTA_PATTERNS)


def is_circuit_open(provider: str, now: datetime | None = None) -> tuple[bool, dict[str, Any]]:
    cf = circuit_file(provider)
    if not cf.is_file():
        return False, {}
    try:
        data = json.loads(cf.read_text(encoding="utf-8"))
    except Exception:
        return False, {}
    # Auto-reset when calendar month rolls over
    if data.get("month") != current_month_key(now):
        return False, {}
    return bool(data.get("open", False)), data


def trip_circuit(provider: str, reason: str, now: datetime | None = None) -> Path:
    t = now or datetime.now(timezone.utc)
    cf = circuit_file(provider)
    cf.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "provider": provider,
        "open": True,
        "month": current_month_key(t),
        "tripped_at": t.isoformat(timespec="seconds"),
        "reason": reason[:300],
    }
    cf.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return cf


def reset_circuit(provider: str | None = None) -> list[str]:
    targets = [provider] if provider else ["anthropic", "openai"]
    cleared: list[str] = []
    for p in targets:
        cf = circuit_file(p)
        if cf.exists():
            cf.unlink()
            cleared.append(p)
    return cleared
