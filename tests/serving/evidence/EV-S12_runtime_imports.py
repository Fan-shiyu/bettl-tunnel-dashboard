"""EV-S12: which installed distributions prod_app and bettl_agent import at run time (basis of requirements-deploy.txt).

Usage: python tests/serving/evidence/EV-S12_runtime_imports.py
Imports the app's pages, the agent and the analytics package inside stage/full (no Streamlit server), runs one call per
page function family, and maps every loaded top-level module to its distribution and installed version.
Writes prod_output/serving/evidence/EV-S12_runtime_imports.json.
"""
from __future__ import annotations

import importlib
import importlib.metadata as md
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from deploy import common  # noqa: E402

BUILD_ONLY = {"pytest", "playwright", "pip", "setuptools", "wheel", "_pytest", "pluggy", "iniconfig"}


def main():
    os.environ.update(common.stage_env(common.make_full_stage(), "full"))
    common.use_stage(common.STAGE_FULL)
    before = set(sys.modules)
    import streamlit  # noqa: F401
    import streamlit.components.v1  # noqa: F401
    agent_modules = [f"bettl_agent.{p.stem}" for p in sorted((common.STAGE_FULL / "bettl_agent").glob("*.py")) if p.stem != "__init__"]
    for name in ["bettl_analytics", "bettl_analytics.warmup", "prod_app.components.layout", "eda_app.components.state"] + agent_modules:
        importlib.import_module(name)
    for page in sorted((common.STAGE_FULL / "prod_app" / "pages").glob("p*.py")):
        importlib.import_module(f"prod_app.pages.{page.stem}")
    from bettl_analytics import Filters, run_analysis
    for fid in ("warnings_kpis", "detection_kpis", "event_kpis", "signal_health_kpis", "failure_kpis", "standby_kpis"):
        run_analysis(fid, Filters())
    try:
        import anthropic  # noqa: F401  (the live client; the app imports it lazily)
    except ImportError:
        pass
    loaded = {m.split(".")[0] for m in sys.modules} - {m.split(".")[0] for m in before if m in sys.modules and False}
    mapping = md.packages_distributions()
    dists = {}
    for module in sorted(loaded):
        for dist in mapping.get(module, []):
            try:
                dists[dist] = md.version(dist)
            except md.PackageNotFoundError:
                pass
    direct = {"streamlit", "duckdb", "pandas", "numpy", "plotly", "pydantic", "pyarrow", "anthropic", "python-dotenv", "PyYAML",
              "requests", "scipy", "jsonschema", "psutil"}
    result = {"python": sys.version.split()[0], "distributions_loaded": dists,
              "build_only_loaded": sorted(d for d in dists if d.lower() in BUILD_ONLY),
              "direct_candidates": {d: dists.get(d) for d in sorted(direct) if d in dists}}
    common.write_json(common.OUT / "evidence" / "EV-S12_runtime_imports.json", result)
    print(json.dumps(result["direct_candidates"], indent=1), result["build_only_loaded"])


if __name__ == "__main__":
    main()
