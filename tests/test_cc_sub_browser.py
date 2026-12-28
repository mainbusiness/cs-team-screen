"""Owner, 2026-12-28: "when she cancels the order, a button in the customer-service screen to cancel the subscription too" (Checkout Champ, celesta).
The same button and dialog as every provider; Kaching and Loop writes are OFF here, so only CC can be what keeps the button alive."""
import json
import re

import pytest

from browser_server import start
from pw_launch import pw
from test_loop_sub_browser import _spy
from test_sub_cancel_button_browser import _login, _no_sideways, YOSSI


def _srv(switches):
    return start(extra_env={"MOCK_SWITCHES": json.dumps({"rozela": switches})}, users=(("agent1", ["agent"], ["rozela"], "he"), ("agent-en", ["agent"], ["rozela"], "en")))


@pytest.mark.parametrize("width", [1280, 390])
def test_the_button_cancels_the_checkout_champ_subscription_only_on_the_click(width):
    base, pwd, proc = _srv({"writes": False, "cc": True})
    try:
        with pw.sync_playwright() as p:
            browser, pg, errors = _login(p, base, pwd, width=width)
            sent = _spy(pg, "apiSubCancel")
            pg.goto(base + YOSSI)
            btn = pg.locator("[data-test=draft-card] [data-test=subx-btn]")
            btn.wait_for()
            assert btn.is_enabled() and pg.locator("[data-test=subx-why]").count() == 0
            assert pg.locator("[data-test=subp-btn]").count() == 0, "no pause button: Checkout Champ has only a cancel here"
            btn.click()
            opt = pg.locator("[data-test=subx-opt]", has_text="כורכומין")
            opt.wait_for()
            assert opt.get_attribute("data-off") is None and "cc-" not in opt.inner_text(), opt.inner_text()
            assert "Checkout Champ" in pg.locator("#subx-dlg").inner_text()
            assert _no_sideways(pg) == {"page": True, "dlg": True}
            opt.click()
            pg.wait_for_timeout(200)
            assert sent == [], "opening and picking cancels nothing"
            pg.locator("[data-test=subx-go]").click()
            ok = pg.locator("[data-test=subx-ok]")
            ok.wait_for()
            assert re.search(r"המנוי בוטל — אומת \d{1,2}:\d{2}", ok.inner_text())
            assert len(sent) == 1 and re.match(r"^cc-\d+$", sent[0]["args"]["contractId"]), sent
            assert not errors, errors
            browser.close()
    finally:
        proc.terminate()
