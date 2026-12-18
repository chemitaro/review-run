"""User configuration (`~/.config/review-run/config.toml`) and `.env` loader."""

from __future__ import annotations

import math
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_ANTHROPIC_KEY_ENV = "REVIEW_RUN_ANTHROPIC_API_KEY"
DEFAULT_OPENAI_KEY_ENV = "REVIEW_RUN_OPENAI_API_KEY"
DEFAULT_API_BACKEND = {"anthropic": "claude", "openai": "codex"}
API_BACKEND_CHOICES = {provider: (backend, "pi") for provider, backend in DEFAULT_API_BACKEND.items()}


@dataclass
class UserConfig:
    anthropic_key_env: str = DEFAULT_ANTHROPIC_KEY_ENV
    openai_key_env: str = DEFAULT_OPENAI_KEY_ENV
    env_file: Path | None = None
    provider: str = "auto"
    billing: str = "auto"
    effort: str = "medium"
    inline_limit_kb: int = 120
    circuit_recheck_hours: float = 6.0
    config_path: Path | None = None
    provider_models: dict[str, str] = field(default_factory=dict)
    provider_efforts: dict[str, str] = field(default_factory=dict)
    provider_billing: dict[str, str] = field(default_factory=dict)
    provider_api_backends: dict[str, str] = field(default_factory=dict)


BILLING_CHOICES = ("auto", "api-only", "sub-only")


def default_config_path() -> Path:
    env = os.environ.get("REVIEW_RUN_CONFIG")
    if env:
        return Path(env).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".config")
    return base / "review-run" / "config.toml"


def default_env_file_path() -> Path:
    env = os.environ.get("REVIEW_RUN_ENV_FILE")
    if env:
        return Path(env).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".config")
    return base / "review-run" / ".env"


def parse_dotenv(path: Path) -> dict[str, str]:
    """Parse simple KEY=VALUE lines from a .env file without mutating os.environ."""
    result: dict[str, str] = {}
    if not path.is_file():
        return result
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        if k:
            result[k] = v
    return result


def load_user_config(explicit_config: Path | None = None, explicit_env_file: Path | None = None) -> UserConfig:
    cfg = UserConfig()
    cpath = explicit_config.expanduser() if explicit_config else default_config_path()
    data: dict[str, Any] = {}
    if cpath.is_file():
        try:
            data = tomllib.loads(cpath.read_text(encoding="utf-8"))
            cfg.config_path = cpath
        except Exception as exc:
            raise RuntimeError(f"Failed to parse config file {cpath}: {exc}") from exc

    auth = data.get("auth") if isinstance(data.get("auth"), dict) else {}
    defaults = data.get("defaults") if isinstance(data.get("defaults"), dict) else {}

    if isinstance(auth.get("anthropic_key_env"), str) and auth["anthropic_key_env"].strip():
        cfg.anthropic_key_env = auth["anthropic_key_env"].strip()
    if isinstance(auth.get("openai_key_env"), str) and auth["openai_key_env"].strip():
        cfg.openai_key_env = auth["openai_key_env"].strip()

    if explicit_env_file:
        cfg.env_file = explicit_env_file.expanduser()
    elif isinstance(auth.get("env_file"), str) and auth["env_file"].strip():
        cfg.env_file = Path(auth["env_file"].strip()).expanduser()
    else:
        cand = default_env_file_path()
        if cand.is_file():
            cfg.env_file = cand

    if isinstance(defaults.get("provider"), str) and defaults["provider"] in ("auto", "anthropic", "openai"):
        cfg.provider = defaults["provider"]
    if isinstance(defaults.get("billing"), str) and defaults["billing"] in ("auto", "api-only", "sub-only"):
        cfg.billing = defaults["billing"]
    if "effort" in defaults:
        cfg.effort = _nonempty_string(defaults["effort"], "defaults.effort")
    if isinstance(defaults.get("inline_limit_kb"), int) and defaults["inline_limit_kb"] > 0:
        cfg.inline_limit_kb = defaults["inline_limit_kb"]
    if "circuit_recheck_hours" in defaults:
        hours = defaults["circuit_recheck_hours"]
        if type(hours) not in (int, float) or not math.isfinite(hours) or hours <= 0:
            raise RuntimeError("defaults.circuit_recheck_hours must be a positive number")
        cfg.circuit_recheck_hours = float(hours)

    providers = data.get("providers", {})
    if not isinstance(providers, dict):
        raise RuntimeError("providers must be a table")
    if defaults.get("provider") == "google":
        raise RuntimeError("google requires explicit --provider google")
    for provider in ("anthropic", "openai", "google"):
        settings = providers.get(provider, {})
        if not isinstance(settings, dict):
            raise RuntimeError(f"providers.{provider} must be a table")
        if provider == "google" and (
            "effort" in settings or "api_backend" in settings
            or settings.get("backend", "gemini-web") != "gemini-web"
            or settings.get("model", "neon") != "neon"
        ):
            raise RuntimeError("providers.google supports only gemini-web / neon without effort")
        if "model" in settings:
            cfg.provider_models[provider] = _nonempty_string(settings["model"], f"providers.{provider}.model")
        if "effort" in settings:
            cfg.provider_efforts[provider] = _nonempty_string(settings["effort"], f"providers.{provider}.effort")
        if "billing" in settings:
            if settings["billing"] not in BILLING_CHOICES:
                raise RuntimeError(f"providers.{provider}.billing must be one of {', '.join(BILLING_CHOICES)}")
            cfg.provider_billing[provider] = settings["billing"]
        if "api_backend" in settings:
            backend = settings["api_backend"]
            choices = API_BACKEND_CHOICES[provider]
            if not isinstance(backend, str) or backend not in choices:
                raise RuntimeError(f"providers.{provider}.api_backend must be one of {', '.join(choices)}")
            cfg.provider_api_backends[provider] = backend

    return cfg


def _nonempty_string(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError(f"{name} must be a non-empty string")
    return value


def resolve_secret_value(var_name: str, env_file: Path | None = None) -> str:
    """Resolve an API key from process env first, then optional .env file. Never logged."""
    val = os.environ.get(var_name, "").strip()
    if val:
        return val
    if env_file and env_file.is_file():
        return parse_dotenv(env_file).get(var_name, "").strip()
    return ""
