"""Owner, 2026-12-11: the chargeback-risk flag (engine/ChargebackRisk.gs) is visible to the agents in the ticket LIST and in the ticket VIEW. The engine writes the marker
as the first character of the recommendation (🚨 = high risk, 🔴 = Amex: cancel now); the screen turns it into a red chip and a red "what to do" box."""
import json

import pytest

from test_resilience_browser import page, server  # noqa: F401

pw = pytest.importorskip("playwright.sync_api")
TID = "t18f2a01"
HIGH = "🚨 סיכון הכחשה גבוה — לבטל עכשיו: מנוי + החזר על החיוב. בדיקה"
AMEX = "🔴 אמקס — חובה לבטל מנוי ולהחזיר את החיוב עכשיו (אין לנו התראות על אמקס). בדיקה"


def _mark(pg, rec_first, rec_rest=None):
    def boot(route, req):
        r = route.fetch()
        j = r.json()
        ts = j.get("tickets") or []
        for t in ts:
            if t.get("id") == TID:
                t["recommendation"] = rec_first
            elif rec_rest is not None:
                t["recommendation"] = rec_rest
        route.fulfill(response=r, body=json.dumps(j))

    def full(route, req):
        r = route.fetch()
        j = r.json()
        if j.get("ok") and j.get("ticket"):
            j["ticket"]["recommendation"] = rec_first
        route.fulfill(response=r, body=json.dumps(j))
    pg.route("**/api/rozela/list**", boot)
    pg.route("**/api/rozela/ticket**", full)


def test_the_flag_shows_in_the_list_and_in_the_ticket_view_high_and_amex(page):
    pg, base = page
    _mark(pg, HIGH)
    pg.goto(base + "/cs#/b/rozela")
    pg.reload()
    pg.wait_for_selector("#list-pane > a.row")
    assert pg.locator("[data-test=risk-chip][data-risk=high]").count() == 1, "exactly the flagged row carries the chip"
    assert "סיכון הכחשה" in pg.inner_text("[data-test=risk-chip]")
    pg.locator("#list-pane > a.row[data-id=%s]" % TID).click()
    pg.wait_for_selector("[data-test=what-to-do]")
    assert pg.get_attribute("[data-test=what-to-do]", "data-risk") == "high"
    assert "risk-todo" in pg.get_attribute("[data-test=what-to-do]", "class")


def test_amex_is_its_own_chip_and_a_normal_ticket_has_none(page):
    pg, base = page
    _mark(pg, AMEX, rec_rest="לשלוח את הטיוטה כמו שהיא")
    pg.goto(base + "/cs#/b/rozela")
    pg.reload()
    pg.wait_for_selector("#list-pane > a.row")
    assert pg.locator("[data-test=risk-chip][data-risk=amex]").count() == 1
    assert "אמקס" in pg.inner_text("[data-test=risk-chip]")
    assert pg.locator("[data-test=risk-chip][data-risk=high]").count() == 0
    n_rows = pg.locator("#list-pane > a.row").count()
    assert n_rows > 1 and pg.locator("[data-test=risk-chip]").count() == 1, "the other rows are not marked"
