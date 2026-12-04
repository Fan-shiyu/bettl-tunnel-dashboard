"""One Playwright browser for the whole UI session (shared by Topic A, Topic B and AP-1 tests)."""
from __future__ import annotations

from playwright.sync_api import sync_playwright
import pytest


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        yield browser
        browser.close()
