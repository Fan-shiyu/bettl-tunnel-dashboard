"""EV-EDA-DATE-DIAG: inspect keyboard date entry through the rendered widget."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from test_EV_EDA_UI import BASE, navigate, read_debug
from playwright.sync_api import sync_playwright

observed = []
with sync_playwright() as playwright:
    browser = playwright.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    state, timing = navigate(page)
    field = page.get_by_label("Date from", exact=True)
    for kind, value in (("year", "2026"), ("month", "09"), ("day", "01")):
        segment = field.locator(f'[data-type="{kind}"]')
        segment.click()
        for _ in range(4):
            if not any(character.isdigit() for character in segment.inner_text()):
                break
            segment.press("Delete")
        observed.append({"segment": kind + " cleared", "text": field.inner_text(), "debug": read_debug(page)})
        segment.press_sequentially(value, delay=150)
        observed.append({"segment": kind, "text": field.inner_text(), "debug": read_debug(page)})
    field.locator('[data-type="day"]').press("Enter")
    page.get_by_role("heading", name="Warnings: duration, drivers and early signals", exact=True).click()
    page.wait_for_function("JSON.parse(document.getElementById('debug-json').textContent).run_counter > 1", timeout=15000)
    observed.append({"final": read_debug(page)})
    browser.close()
path = Path(__file__).resolve().parents[2] / "eda_output/round1/verification/date_diag.json"
path.write_text(json.dumps(observed, indent=2), encoding="utf-8")
print(json.dumps([{"segment": row.get("segment"), "text": row.get("text"), "filters": row.get("final", row.get("debug", {})).get("filters")} for row in observed], indent=2))
