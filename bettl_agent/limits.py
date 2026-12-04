"""Usage limits: tool calls per turn, questions per session, questions per minute per session and a daily app budget.

The daily budget is counted in a local JSON file (prod_output/round10/logs/daily_budget.json), shared by all sessions.
"""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
from threading import Lock
import time

from .config import LOG_DIR

MESSAGES = {
    "session": "This conversation has reached its limit of {n} questions. Start a new conversation to continue.",
    "minute": "That was quick! Please wait a moment: at most {n} questions per minute.",
    "daily": "Today's assistant budget is used up; the dashboard still works.",
}
_LOCK = Lock()


class LimitReached(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind
        self.message = message


class Limits:
    def __init__(self, settings, budget_file=None, clock=time.time, today=date.today):
        self.settings = settings
        self.budget_file = Path(budget_file) if budget_file else LOG_DIR / "daily_budget.json"
        self.clock = clock
        self.today = today
        self.session_count = 0
        self.stamps = []

    def reset_session(self):
        self.session_count = 0
        self.stamps = []

    def _read(self):
        try:
            return json.loads(self.budget_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def daily_used(self):
        return int(self._read().get(self.today().isoformat(), 0))

    def check_and_count(self):
        """Raise LimitReached, or count one question against every limit."""
        s = self.settings
        if self.session_count >= s.max_session_questions:
            raise LimitReached("session", MESSAGES["session"].format(n=s.max_session_questions))
        now = self.clock()
        self.stamps = [t for t in self.stamps if now - t < 60]
        if len(self.stamps) >= s.max_per_minute:
            raise LimitReached("minute", MESSAGES["minute"].format(n=s.max_per_minute))
        with _LOCK:
            data = self._read()
            key = self.today().isoformat()
            if int(data.get(key, 0)) >= s.daily_budget:
                raise LimitReached("daily", MESSAGES["daily"])
            data = {key: int(data.get(key, 0)) + 1}
            self.budget_file.parent.mkdir(parents=True, exist_ok=True)
            self.budget_file.write_text(json.dumps(data), encoding="utf-8")
        self.session_count += 1
        self.stamps.append(now)
