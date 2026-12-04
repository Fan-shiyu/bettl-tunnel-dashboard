"""Disk cache for expensive, read-only query results shared by the topics.

The key combines the foundation database (path, size, modification time), the cached function's
module source and its arguments, so any change to the data or the code rebuilds the entry.
Entries live under eda_output/<round>/cache/ (an output folder, never committed). Set
BETTL_DISK_CACHE=0 to disable.
"""
from __future__ import annotations

from functools import wraps
import hashlib
import inspect
import os
import pickle

from .db import DATA_ROOT, ROOT
from .paths import OUT_DIR

CACHE_DIR = OUT_DIR / "cache"
DATABASE = DATA_ROOT / "foundation_output" / "bettl.duckdb"


def _fingerprint():
    """Database part of every cache key; BETTL_CACHE_FINGERPRINT replaces it in the deployed app (set from the package manifest)."""
    override = os.environ.get("BETTL_CACHE_FINGERPRINT")
    if override:
        return override
    stat = DATABASE.stat()
    return f"{DATABASE}|{stat.st_size}|{stat.st_mtime_ns}"


def _package_source():
    """Hash of every analytics module, so derived caches built on other modules' functions never go stale."""
    digest = hashlib.sha256()
    for path in sorted((ROOT / "bettl_analytics").rglob("*.py")):
        digest.update(path.read_bytes())
    for path in sorted((ROOT / "bettl_analytics").rglob("*.sql")):
        digest.update(path.read_bytes())
    return digest.hexdigest()


PACKAGE_SOURCE = _package_source()


def disk_cached(function):
    source = inspect.getsource(inspect.getmodule(function)) + PACKAGE_SOURCE

    @wraps(function)
    def wrapped(*args, **kwargs):
        if os.environ.get("BETTL_DISK_CACHE", "1") == "0":
            return function(*args, **kwargs)
        call = f"{args!r}|{sorted(kwargs.items())!r}"
        key = hashlib.sha256(f"{_fingerprint()}|{function.__module__}.{function.__qualname__}|{source}|{call}".encode()).hexdigest()[:24]
        path = CACHE_DIR / f"{function.__qualname__}-{key}.pkl"
        if path.exists():
            try:
                with path.open("rb") as handle:
                    return pickle.load(handle)
            except (OSError, pickle.UnpicklingError, EOFError):
                pass
        value = function(*args, **kwargs)
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            with temporary.open("wb") as handle:
                pickle.dump(value, handle, protocol=pickle.HIGHEST_PROTOCOL)
            os.replace(temporary, path)
        except OSError:
            pass
        return value
    return wrapped
