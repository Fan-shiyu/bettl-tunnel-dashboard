"""AG-TOUR: the tour configuration and number filling (offline)."""
from __future__ import annotations

from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from bettl_analytics.catalog.elements import ELEMENT_INDEX, PAGES  # noqa: E402
from bettl_analytics.registry import REGISTRY  # noqa: E402
from prod_app import tour  # noqa: E402

EXPECTED = ["P2-C2", "P3-C3", "P4-C1", "P5-C3", "P6-C1", "P1-C1"]


def test_tour_config():
    steps = tour.steps()
    assert [s["element"] for s in steps] == EXPECTED and tour.count() == 6
    for step in steps:
        assert step["page"] in PAGES and step["element"] in ELEMENT_INDEX and step["element"].startswith(step["page"] + "-")
        # No hard-coded figures: digits only in placeholders, the component name and the event date.
        plain = re.sub(r"\{[a-z_]+\}", "", step["text"]).replace("15 July", "").replace("Tube 1 fan 14", "")
        assert not re.search(r"\d", plain), step["text"]
        for spec in (step.get("numbers") or {}).values():
            assert spec["fn"] in REGISTRY


def test_tour_texts_filled_from_functions():
    texts = [tour.text(i) for i in range(1, 7)]
    assert texts[0] == "One system, public address and alarm, caused 96.1% of all warning hours."
    assert texts[1] == "Tube 1 fan 14 was out of service for 144.3 days without any warning."
    assert texts[2] == "The standby drainage pumps have not run for 143 days and the fire pumps have not had a counted run for 142 days."
    assert texts[3].startswith("All 5 detectors with fault reporting switched off")
    assert texts[4] == "On 15 July, 180 components went out after a power loss; everything was back after 17.9 hours."
    assert texts[5] == "Everything that needs attention today, in one place."
    assert all("\u2014" not in t for t in texts)


def test_tour_fallback_when_not_all():
    step = dict(tour.steps()[3])
    nums = {"n_off": 5, "n_problem": 4}
    template = step["fallback"] if nums["n_off"] != nums["n_problem"] else step["text"]
    assert template.format(**nums).startswith("4 of the 5 detectors")
