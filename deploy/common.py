"""Shared helpers for the serving database tooling: paths, stage folders, retries, result normalisation and comparison.

Nothing here imports bettl_analytics at module level. Worker processes call ``use_stage`` first, so the analytics
code is imported from a stage folder (a clean git export of the checked-out commit) and never from the worktree.
"""
from __future__ import annotations

import datetime as _dt
import decimal
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import io
import time

WORKTREE = Path(__file__).resolve().parents[1]
OUT = WORKTREE / "prod_output" / "serving"
STAGE_DIR = OUT / "stage"
STAGE_FULL = STAGE_DIR / "full"
STAGE_APP = STAGE_DIR / "app"
INPUTS = OUT / "inputs"
CATALOG_SNAPSHOT = INPUTS / "agent_catalog.json"
SERVING_ROUND = "serving"
FULL_ROUND = "serving_full"
# The package must be built from exactly the code that is deployed: the checked-out commit by default (round 12).
CODE_REF = os.environ.get("BETTL_CODE_REF", "HEAD")
TOL = 1e-9


def main_checkout() -> Path:
    """The main checkout that holds foundation_output/, data/ and eda_output/ (read-only inputs)."""
    if os.environ.get("BETTL_MAIN_CHECKOUT"):
        return Path(os.environ["BETTL_MAIN_CHECKOUT"])
    git = WORKTREE / ".git"
    if git.is_file():
        text = git.read_text(encoding="utf-8").strip()
        if text.startswith("gitdir:"):
            return Path(text.split(":", 1)[1].strip()).resolve().parents[2]
    return WORKTREE


MAIN = main_checkout()
FULL_DB = MAIN / "foundation_output" / "bettl.duckdb"


def retry(function, attempts=8, delay=0.5):
    """Run a file operation, retrying on the transient locks that OneDrive and virus scanners cause on Windows."""
    for attempt in range(attempts):
        try:
            return function()
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(delay * (attempt + 1))
        except OSError as exc:
            if getattr(exc, "winerror", None) not in (32, 33, 5) or attempt == attempts - 1:
                raise
            time.sleep(delay * (attempt + 1))


def write_json(path, value, indent=2):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, indent=indent, ensure_ascii=False, default=str, sort_keys=False)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    retry(lambda: os.replace(temporary, path))
    return path


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def sha256_file(path, chunk=1 << 20):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def rmtree(path, attempts=20):
    """Delete a folder, retrying paths that OneDrive or a scanner holds open for a moment (common on Windows)."""
    import stat

    def on_error(function, target, _exc):
        for attempt in range(attempts):
            try:
                os.chmod(target, stat.S_IWRITE)
                function(target)
                return
            except FileNotFoundError:
                return
            except OSError:
                time.sleep(0.25 * (attempt + 1))
        function(target)

    path = Path(path)
    if path.exists():
        retry(lambda: shutil.rmtree(path, onexc=on_error), attempts=4, delay=2)


# ---------------------------------------------------------------------------------------------------- stage folders
def export_code(dest, ref=CODE_REF):
    """Write a clean copy of the repository code at ``ref`` into ``dest`` with LF line endings (as a Linux checkout has).

    Cache keys hash the analytics source bytes, so a stage built this way produces the same keys as a cloud checkout.
    """
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    data = subprocess.run(["git", "-c", "core.autocrlf=false", "archive", "--format=tar", ref], cwd=WORKTREE,
                          check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(dest, filter="data")
    commit = subprocess.run(["git", "rev-parse", ref], cwd=WORKTREE, check=True, capture_output=True, text=True).stdout.strip()
    (dest / ".stage_commit").write_text(commit, encoding="utf-8")
    return commit


def ensure_catalog(stage):
    """The agent catalogue the code reads from prod_output/round9 (a frozen snapshot of the main checkout's file)."""
    target = Path(stage) / "prod_output" / "round9" / "agent_catalog.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(CATALOG_SNAPSHOT, target)
    return target


def make_full_stage(fresh=False):
    # Re-export when the stage holds another commit than CODE_REF: a stale full stage made the round 12 equality rerun
    # compare old full-side code with new serving-side code (9 agent tool calls differed only by the code change).
    marker = STAGE_FULL / ".stage_commit"
    wanted = subprocess.run(["git", "rev-parse", CODE_REF], cwd=WORKTREE, check=True, capture_output=True, text=True).stdout.strip()
    if fresh or (marker.exists() and marker.read_text(encoding="utf-8").strip() != wanted):
        rmtree(STAGE_FULL)
    if not (STAGE_FULL / ".stage_commit").exists():
        export_code(STAGE_FULL)
    ensure_catalog(STAGE_FULL)
    return STAGE_FULL


def stage_env(stage, side, extra=None):
    """Environment for a worker process on one side: 'full' reads the main checkout, 'serving' reads the stage itself."""
    env = dict(os.environ)
    for key in list(env):
        if key.startswith(("BETTL_", "EDA_ROUND", "AGENT_ROUND")):
            env.pop(key)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONHASHSEED"] = "0"
    env["BETTL_WARM_VISIT"] = "0"
    if side == "full":
        env["BETTL_DATA_ROOT"] = str(MAIN)
        env["EDA_ROUND"] = FULL_ROUND
    else:
        env["BETTL_DATA_ROOT"] = str(stage)
        env["EDA_ROUND"] = SERVING_ROUND
        # Cloud keys (merge notes 1 and 2): like the app's download hook, take the cache fingerprint from the install
        # marker, so the shipped caches match on any folder path. BETTL_SERVING (reduction caveats) stays unset here:
        # the equality harness compares data, and the caveats are checked separately.
        marker = Path(stage) / ".serving_manifest.json"
        if marker.exists():
            db_sha = json.loads(marker.read_text(encoding="utf-8")).get("db_sha256")
            if db_sha:
                env["BETTL_CACHE_FINGERPRINT"] = f"bettl-serving|{db_sha}"
    env["BETTL_STAGE"] = str(stage)
    env["BETTL_MAIN_CHECKOUT"] = str(MAIN)
    env.update(extra or {})
    return env


def use_stage(stage):
    """Make the stage the import root for bettl_analytics, bettl_agent, prod_app and eda_app (call before importing them)."""
    stage = str(Path(stage).resolve())
    for name in list(sys.modules):
        if name.split(".")[0] in ("bettl_analytics", "bettl_agent", "prod_app", "eda_app"):
            raise RuntimeError(f"{name} was imported before use_stage")
    sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != WORKTREE]
    sys.path.insert(0, stage)
    os.chdir(stage)


# ---------------------------------------------------------------------------------------------------- normalisation
def normalise(value):
    """JSON-safe, deterministic form of an analysis output (floats kept exact; NaN and infinities as tagged strings)."""
    try:
        import numpy as np
    except ImportError:  # pragma: no cover
        np = None
    if value is None or isinstance(value, (bool, str)):
        return value
    if np is not None and isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isnan(value):
            return "__nan__"
        if math.isinf(value):
            return "__inf__" if value > 0 else "__-inf__"
        return value
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (_dt.datetime, _dt.date, _dt.time)):
        return value.isoformat()
    if isinstance(value, _dt.timedelta):
        return value.total_seconds()
    if hasattr(value, "isoformat") and callable(value.isoformat):
        try:
            return value.isoformat()
        except Exception:  # noqa: BLE001
            pass
    if isinstance(value, dict):
        return {str(k): normalise(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        items = [normalise(v) for v in value]
        if isinstance(value, (set, frozenset)):
            items.sort(key=lambda x: json.dumps(x, sort_keys=True, default=str))
        return items
    if np is not None and isinstance(value, np.ndarray):
        return [normalise(v) for v in value.tolist()]
    if hasattr(value, "to_dict") and hasattr(value, "columns"):   # pandas DataFrame
        return {"__frame__": [normalise(r) for r in value.to_dict("records")], "columns": [str(c) for c in value.columns]}
    if hasattr(value, "to_dict") and hasattr(value, "index"):     # pandas Series
        return {"__series__": normalise(value.to_dict())}
    if hasattr(value, "model_dump"):
        return normalise(value.model_dump(mode="python"))
    if hasattr(value, "__dict__"):
        return normalise(vars(value))
    return repr(value)


def compare(a, b, path="", tol=TOL, out=None, limit=50):
    """List of differences between two normalised values (floats equal within an absolute or relative tolerance)."""
    out = [] if out is None else out
    if len(out) >= limit:
        return out
    if isinstance(a, bool) or isinstance(b, bool):
        if a is not b and a != b:
            out.append({"path": path, "full": a, "serving": b})
        return out
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if a == b:
            return out
        if abs(a - b) <= tol or abs(a - b) <= tol * max(abs(a), abs(b)):
            return out
        out.append({"path": path, "full": a, "serving": b})
        return out
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b)):
            if key not in a or key not in b:
                out.append({"path": f"{path}.{key}", "full": a.get(key, "<missing>"), "serving": b.get(key, "<missing>")})
            else:
                compare(a[key], b[key], f"{path}.{key}", tol, out, limit)
        return out
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append({"path": f"{path}[len]", "full": len(a), "serving": len(b)})
        for i, (x, y) in enumerate(zip(a, b)):
            compare(x, y, f"{path}[{i}]", tol, out, limit)
            if len(out) >= limit:
                break
        return out
    if a != b:
        out.append({"path": path, "full": a, "serving": b})
    return out


def short(value, n=160):
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= n else text[: n - 3] + "..."
