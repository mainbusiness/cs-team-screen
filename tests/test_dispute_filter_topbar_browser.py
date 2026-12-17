"""Owner, 2026-12-18 (Agent Two's ask): the dispute filter is the first button of the sticky tabs bar, in every tab: on = the open list holds only the tickets with the
72-hour dispute clock, so the agents answer only those; off = everything is back. Real browser against the mock engine; dispute_at is put on the rows by the test."""
from test_resilience_browser import page, server  # noqa: F401
from test_sla_browser import login, srv  # noqa: F401
from test_dispute_banner_browser import _mark, _other_open_id, TID


def _rows(pg):
    return pg.evaluate("() => [...document.querySelectorAll('#list-pane > a.row')].map(a => a.dataset.id)")


def test_filter_first_in_top_bar_from_any_tab(page):
    pg, base = page
    pg.goto(base + "/cs#/b/rozela")
    pg.wait_for_selector("#list-pane > a.row")
    assert pg.locator("[data-test=disp-filter]").count() == 0, "no dispute = no button"
    last = _other_open_id(pg)
    _mark(pg, {TID: 10, last: 80})
    pg.reload()
    pg.wait_for_selector("#tabs [data-test=disp-filter]")
    assert pg.evaluate("() => document.querySelector('#tabs').firstElementChild.dataset.test") == "disp-filter", "first in the tabs bar"
    assert pg.locator("[data-test=disp-filter]").count() == 1, "one place only: no second copy inside the list"
    f = pg.locator("#tabs [data-test=disp-filter]")
    assert "הכחשות עסקה" in f.inner_text() and f.locator(".n").inner_text() == "2"
    assert f.get_attribute("aria-pressed") == "false"
    full = len(_rows(pg))
    assert full > 2
    # from another tab: on -> the open list with only the two, least time left first
    pg.goto(base + "/cs#/b/rozela/sent")
    pg.wait_for_selector("#tabs [data-test=disp-filter]")
    pg.locator("#tabs [data-test=disp-filter]").click()
    pg.wait_for_function("() => location.hash === '#/b/rozela/ready' && document.querySelectorAll('#list-pane > a.row').length === 2")
    assert _rows(pg) == [last, TID]
    assert pg.locator("#tabs [data-test=disp-filter]").get_attribute("aria-pressed") == "true"
    # off -> everything is back
    pg.locator("#tabs [data-test=disp-filter]").click()
    pg.wait_for_function("(n) => document.querySelectorAll('#list-pane > a.row').length === n", arg=full)
    assert pg.locator("#tabs [data-test=disp-filter]").get_attribute("aria-pressed") == "false"


def test_filter_on_screen_on_phone_after_scroll(page):
    pg, base = page
    pg.set_viewport_size({"width": 390, "height": 760})
    pg.goto(base + "/cs#/b/rozela")
    pg.wait_for_selector("#list-pane > a.row")
    _mark(pg, {TID: 5})
    pg.reload()
    pg.wait_for_selector("#tabs [data-test=disp-filter]")
    pg.mouse.wheel(0, 3000)
    pg.wait_for_timeout(300)
    box = pg.locator("#tabs [data-test=disp-filter]").bounding_box()
    assert box and 0 <= box["y"] < 200 and box["x"] >= 0, "the button stays on screen after scrolling down: %s" % box
