"""Analysis registry, typed parameter schemas, and timing metadata."""
from __future__ import annotations

import os
import re

from dataclasses import dataclass, field
from functools import wraps
import inspect
import json
from pathlib import Path
from statistics import median
from threading import Lock
from time import perf_counter
from datetime import datetime, timezone
from typing import Any, Callable
from pydantic import create_model
from .filters import Filters


@dataclass
class AnalysisSpec:
    id: str
    question: str
    when_to_use: str
    how_to_read: str
    parameter_model: Any
    function: Callable
    outputs: str
    chart_functions: list[Callable] = field(default_factory=list)
    timings_ms: list[float] = field(default_factory=list)

    @property
    def parameters_schema(self):
        return self.parameter_model.model_json_schema()

    def as_dict(self):
        return {"id": self.id, "question": self.question, "when_to_use": self.when_to_use,
                "how_to_read": self.how_to_read, "parameters": self.parameters_schema,
                "outputs": self.outputs, "charts": [f.__name__ for f in self.chart_functions],
                "median_run_time_ms": median(self.timings_ms) if self.timings_ms else None,
                "runs": len(self.timings_ms)}


REGISTRY: dict[str, AnalysisSpec] = {}
# AP-1: the foundation data is read-only, so a result depends only on the function id and
# its validated parameters. Results are cached in memory (insertion-ordered, bounded).
CACHE_SIZE = 512
_RESULT_CACHE: dict[tuple[str, str], Any] = {}
_CACHE_LOCK = Lock()


def clear_cache():
    with _CACHE_LOCK:
        _RESULT_CACHE.clear()


_REDUCTIONS = None


def _serving_caveats(function_id, parsed):
    """Caveat texts of deploy/reductions.yaml entries that apply to this call in the deployed (serving) version."""
    global _REDUCTIONS
    if _REDUCTIONS is None:
        import yaml
        path = Path(__file__).resolve().parents[1] / "deploy" / "reductions.yaml"
        _REDUCTIONS = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("reductions", []) if path.exists() else []
    out = []
    for r in _REDUCTIONS:
        if function_id not in r.get("functions", []):
            continue
        ok = True
        for name, allowed in (r.get("params") or {}).items():
            value = getattr(parsed, name, None)
            if isinstance(allowed, dict) and "not_in" in allowed:
                ok = ok and value not in allowed["not_in"]
            else:
                ok = ok and value in (allowed if isinstance(allowed, list) else [allowed])
        if ok:
            out.append(r["caveat"])
    return out


def register(*, id: str, question: str, when_to_use: str, how_to_read: str, outputs: str):
    def decorate(function):
        signature = inspect.signature(function)
        annotations = inspect.get_annotations(function, eval_str=True)
        fields = {name: (annotations.get(name, Any), ... if p.default is inspect.Parameter.empty else p.default)
                  for name, p in signature.parameters.items()}
        model = create_model(f"{id.title().replace('_', '')}Parameters", **fields)

        @wraps(function)
        def wrapped(filters=None, **kwargs):
            parsed = model.model_validate({"filters": filters or Filters(), **kwargs})
            key = parsed.model_dump_json()
            started = perf_counter()
            with _CACHE_LOCK:
                cached = _RESULT_CACHE.get((id, key))
            if cached is None:
                result = function(**{name: getattr(parsed, name) for name in fields})
                elapsed = (perf_counter() - started) * 1000
                result.provenance.update({"filters": parsed.filters.model_dump(mode="json"),
                                          "generated_at_utc": datetime.now(timezone.utc).isoformat(),
                                          "query_duration_ms": elapsed})
                if result.n < 5:
                    result.caveats.append(f"Small sample: n = {result.n}; descriptive patterns may be unstable.")
                if os.environ.get("BETTL_SERVING") == "1":
                    for caveat in _serving_caveats(id, parsed):
                        if caveat not in result.caveats:
                            result.caveats.append(caveat)
                with _CACHE_LOCK:
                    if len(_RESULT_CACHE) >= CACHE_SIZE:
                        _RESULT_CACHE.pop(next(iter(_RESULT_CACHE)))
                    _RESULT_CACHE[(id, key)] = result
                cached = result
            spec.timings_ms.append((perf_counter() - started) * 1000)
            # Callers receive a private copy, so presentation code cannot alter the cached result.
            return cached.model_copy(deep=True)

        plain = re.sub(r" ?\((?:[A-D]|BP|CP)-[A-Z]{0,2}\d+[^)]*\)", "", when_to_use)
        spec = AnalysisSpec(id, question, plain, how_to_read, model, wrapped, outputs)
        REGISTRY[id] = spec
        return wrapped
    return decorate


def run_analysis(id: str, filters: Filters | None = None, **kwargs):
    return REGISTRY[id].function(filters or Filters(), **kwargs)


def attach_charts(id: str, *functions):
    REGISTRY[id].chart_functions = list(functions)


def list_registry():
    return [spec.as_dict() for spec in REGISTRY.values()]


def export_registry(path=None):
    from .paths import OUT_DIR
    target = Path(path) if path else OUT_DIR / "registry.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(list_registry(), indent=2), encoding="utf-8")
    return target
