"""The Apply board's page in a real browser, against its real local server, with invented data.

Needs Playwright like test_forms_in_browser.py; without it these are skipped, and CI sets REQUIRE_BROWSER=1."""

from __future__ import annotations

import os
import threading

import pytest

from resume_tools import board, typed
from resume_tools.cli import saved_answers

REQUIRED = bool(os.environ.get("REQUIRE_BROWSER"))
SETUP = "pip install -r requirements-browser.txt, then python -m playwright install chromium"
if REQUIRED:
    from playwright import sync_api
else:
    sync_api = pytest.importorskip("playwright.sync_api", reason=f"Playwright is not installed ({SETUP})")

pytestmark = pytest.mark.browser


def test_offers_that_start_alike_are_saved_under_their_own_question(cfg):
    (cfg.data_dir / "application_answers.md").write_text("# Invented answers\n", encoding="utf-8")
    start = "Thinking about the role described above and the team you would be joining at Examplecorp, "
    assert len(start) > 80
    first, second = start + "which editor do you use?", start + "which shell do you use?"
    typed.write(cfg, [{"q": q, "a": a, "type": "text", "options": [], "company": "Examplecorp", "date": "2027-01-01"}
                      for q, a in ((first, "Vim"), (second, "Zsh"))])
    b = board.Board(cfg)
    server = board.serve(b, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_api.sync_playwright() as p:
            try:
                chromium = p.chromium.launch()
            except sync_api.Error as e:
                if REQUIRED:
                    raise
                pytest.skip(f"Chromium did not start ({SETUP}; on Linux also --with-deps): {str(e).splitlines()[0]}")
            page = chromium.new_page()
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/?key={b.key}#answers")
            row = page.locator("li", has_text=second)
            assert row.get_by_label("Your answer").input_value() == "Zsh"
            with page.expect_response("**/api/do"):
                row.get_by_role("button", name="Save for later forms").click()
            chromium.close()
    finally:
        server.shutdown()
        server.server_close()
    assert dict(saved_answers(cfg)) == {second.replace(":", ""): "Zsh"}
    assert [o["q"] for o in typed.offers(cfg)] == [first]
