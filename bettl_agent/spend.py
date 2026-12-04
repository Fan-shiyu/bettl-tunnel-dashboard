"""Spending ledger and hard cap for live calls (agent and judge).

Every live call appends one JSON line (time, source, model, usage, cost) to prod_output/<round>/evaluation/spend.jsonl.
Before a live call, check() raises SpendCapReached when the running total has reached the cap (AGENT_SPEND_CAP_USD,
default 80). Costs use the Sonnet 5.5 list prices: $2 input, $10 output, $0.10 cache read, $2.50 cache write per MTok.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from threading import Lock

from .config import OUT

LEDGER = OUT / "evaluation" / "spend.jsonl"
PRICES = {"input_tokens": 2.0, "output_tokens": 10.0, "cache_read_input_tokens": 0.10, "cache_creation_input_tokens": 2.50}
_LOCK = Lock()


class SpendCapReached(RuntimeError):
    pass


def cap():
    try:
        return float(os.environ.get("AGENT_SPEND_CAP_USD", "80"))
    except ValueError:
        return 80.0


def cost(usage):
    usage = usage or {}
    get = (lambda k: usage.get(k, 0)) if isinstance(usage, dict) else (lambda k: getattr(usage, k, 0) or 0)
    return sum(int(get(k) or 0) * p for k, p in PRICES.items()) / 1e6


def total(ledger=None):
    path = Path(ledger) if ledger else LEDGER
    if not path.exists():
        return 0.0
    return sum(json.loads(line)["cost_usd"] for line in path.read_text(encoding="utf-8").splitlines() if line.strip())


def check(ledger=None):
    spent = total(ledger)
    if spent >= cap():
        raise SpendCapReached(f"Spending cap reached: {spent:.2f} USD of {cap():.2f} USD")
    return spent


def record(source, model, usage, ledger=None):
    path = Path(ledger) if ledger else LEDGER
    usage_dict = {k: int((usage.get(k, 0) if isinstance(usage, dict) else getattr(usage, k, 0)) or 0) for k in PRICES}
    line = {"time": datetime.now(timezone.utc).isoformat(), "source": source, "model": model, "usage": usage_dict,
            "cost_usd": round(cost(usage_dict), 6)}
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line) + "\n")
    return line["cost_usd"]
