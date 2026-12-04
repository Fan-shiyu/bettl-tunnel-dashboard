"""Cached read-only foundation connection with in-memory derived views."""
from __future__ import annotations

import contextvars
from functools import lru_cache
import os
from pathlib import Path
from threading import RLock
import duckdb

ROOT = Path(__file__).resolve().parents[1]
LOCK = RLock()


def _data_root():
    """Folder that holds foundation_output/ and data/ (read-only inputs, never committed).

    A git worktree has no copy of these ignored folders, so it reads them from the main checkout
    (found through the worktree's .git file). BETTL_DATA_ROOT overrides both.
    """
    if os.environ.get("BETTL_DATA_ROOT"):
        return Path(os.environ["BETTL_DATA_ROOT"])
    if (ROOT / "foundation_output").exists():
        return ROOT
    git = ROOT / ".git"
    if git.is_file():
        text = git.read_text(encoding="utf-8").strip()
        if text.startswith("gitdir:"):
            main = Path(text.split(":", 1)[1].strip()).resolve().parents[2]
            if (main / "foundation_output").exists():
                return main
    return ROOT


DATA_ROOT = _data_root()


@lru_cache(maxsize=1)
def get_connection():
    connection = duckdb.connect(str(DATA_ROOT / "foundation_output" / "bettl.duckdb"), read_only=True)
    connection.execute("SET TimeZone='UTC'")
    connection.execute((Path(__file__).parent / "sql" / "views.sql").read_text(encoding="utf-8"))
    return connection


# A caller (one chat session) may bind its own read-only cursor; queries in that context use it instead of the shared
# connection. Without a binding nothing changes.
_SESSION_CURSOR = contextvars.ContextVar("bettl_session_cursor", default=None)


def session_cursor():
    """A new cursor on the shared read-only database with the derived views created on it (one per chat session)."""
    cursor = get_connection().cursor()
    cursor.execute("SET TimeZone='UTC'")
    cursor.execute((Path(__file__).parent / "sql" / "views.sql").read_text(encoding="utf-8"))
    return cursor


def bind_cursor(cursor):
    return _SESSION_CURSOR.set(cursor)


def unbind_cursor(token):
    _SESSION_CURSOR.reset(token)


def query(sql, params=None):
    bound = _SESSION_CURSOR.get()
    if bound is not None:
        result = bound.execute(sql, params or [])
        names = [column[0] for column in result.description]
        return [dict(zip(names, row)) for row in result.fetchall()]
    with LOCK:
        cursor = get_connection().execute(sql, params or [])
        names = [column[0] for column in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]
