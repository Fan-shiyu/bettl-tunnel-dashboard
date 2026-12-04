"""Agent settings, read from the repository-root .env file at runtime (never printed or logged)."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"
# Output folder of the current build round (AGENT_ROUND overrides; round 10 outputs stay in prod_output/round10).
OUT = ROOT / "prod_output" / os.environ.get("AGENT_ROUND", "round11")
LOG_DIR = OUT / "logs"


def _env():
    """Values from .env, with process environment variables taking precedence (used by tests)."""
    values = {}
    try:
        from dotenv import dotenv_values
        values = {k: v for k, v in dotenv_values(ENV_FILE).items() if v is not None}
    except Exception:  # noqa: BLE001 - a missing or unreadable .env leaves the defaults
        values = {}
    for key in list(values) + [k for k in os.environ if k.startswith(("ANTHROPIC_", "AGENT_"))]:
        if key in os.environ:
            values[key] = os.environ[key]
    return values


@dataclass(frozen=True)
class Settings:
    model: str = "claude-sonnet-5-5"
    max_tool_calls: int = 5
    max_session_questions: int = 30
    max_per_minute: int = 6
    daily_budget: int = 500
    max_output_tokens: int = 1500
    effort: str = "low"
    thinking: str = "adaptive"     # "adaptive" or "between_tools"
    fallback: bool = True          # server-side refusal fallback

    @property
    def has_key(self):
        return bool(api_key())


def api_key():
    """The API key, or an empty string. Callers pass it straight to the SDK and never show it."""
    return (_env().get("ANTHROPIC_API_KEY") or "").strip()


def load_settings():
    env = _env()

    def number(name, default):
        try:
            return int(env.get(name, default))
        except (TypeError, ValueError):
            return default
    return Settings(model=env.get("ANTHROPIC_MODEL") or "claude-sonnet-5-5",
                    max_tool_calls=number("AGENT_MAX_TOOL_CALLS", 5),
                    max_session_questions=number("AGENT_MAX_SESSION_QUESTIONS", 30),
                    max_per_minute=number("AGENT_MAX_PER_MINUTE", 6),
                    daily_budget=number("AGENT_DAILY_BUDGET", 500),
                    max_output_tokens=number("AGENT_MAX_OUTPUT_TOKENS", 1500),
                    effort=env.get("AGENT_EFFORT") or "low",
                    thinking=env.get("AGENT_THINKING") or "adaptive",
                    fallback=(env.get("AGENT_FALLBACK", "1") != "0"))
