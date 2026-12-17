"""Owner, 2026-12-18: the dispute tickets are pinned first in the sticky tabs bar (the agents answer from the bottom of the list). Real browser against the mock
engine; dispute_at is put on the rows by the test (same helper as test_dispute_banner_browser)."""
from test_resilience_browser import page, server  # noqa: F401
from test_sla_browser import login, srv  # noqa: F401
from test_dispute_banner_browser import _mark, _other_open_id, TID


def test_pin_in_top_bar_every_tab_and_opens_ticket(page):
    pg, base = page
    pg.goto(base + "/cs#/b/rozela")
    pg.wait_for_selector("#list-pane > a.row")
    assert pg.locator("[data-test=disp-pin]").count() == 0, "no dispute = no strip"
    last = _other_open_id(pg)
    _mark(pg, {TID: 10, last: 80})
    pg.reload()
    pg.wait_for_selector("#tabs [data-test=disp-pin]")
    first = pg.evaluate("() => document.querySelector('#tabs').firstElementChild.dataset.test")
    assert first == "disp-pin", "the strip is the first thing in the tabs bar"
    chips = pg.locator("#tabs [data-test=disp-pin-tk]")
    assert chips.count() == 2
    assert "(2)" in pg.locator("#tabs .disp-pin-t").inner_text()
    assert chips.nth(0).get_attribute("data-id") == last and "over" in chips.nth(0).get_attribute("class")
    assert chips.nth(0).locator(".lf").inner_text() == "עבר הזמן"
    assert chips.nth(1).get_attribute("data-id") == TID and chips.nth(1).locator(".lf").inner_text() in ("61 ש׳", "62 ש׳")
    for bad in ("null", "undefined", "NaN", "{n}"):
        assert bad not in pg.locator("#tabs [data-test=disp-pin]").inner_text()
    # still there on another tab
    pg.goto(base + "/cs#/b/rozela/sent")
    pg.wait_for_timeout(400)
    assert pg.locator("#tabs [data-test=disp-pin-tk]").count() == 2
    # click opens the ticket, the strip stays, the chip is marked current
    pg.locator("#tabs [data-test=disp-pin-tk][data-id=%s]" % TID).click()
    pg.wait_for_selector("[data-test=disp-banner]")
    assert TID in pg.url
    pg.wait_for_selector("#tabs [data-test=disp-pin-tk][data-id=%s]" % TID)


def test_pin_visible_on_phone(page):
    pg, base = page
    pg.set_viewport_size({"width": 390, "height": 760})
    pg.goto(base + "/cs#/b/rozela")
    pg.wait_for_selector("#list-pane > a.row")
    _mark(pg, {TID: 5})
    pg.reload()
    pg.wait_for_selector("#tabs [data-test=disp-pin-tk]")
    pg.mouse.wheel(0, 3000)
    pg.wait_for_timeout(300)
    box = pg.locator("#tabs [data-test=disp-pin-tk]").first.bounding_box()
    assert box and 0 <= box["y"] < 200, "the strip stays on screen after scrolling down: %s" % box
