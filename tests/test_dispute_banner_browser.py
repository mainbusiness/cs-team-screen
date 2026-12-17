"""CS manager request #6 (Agent Two, 2026-12-13): a customer who mentioned a dispute / the credit card company. Real browser against the mock engine; the engine field
dispute_at (engine/ChargebackRisk.gs) is put on the rows by the test. The row gets a red line and goes to the top of the queue, the filter "⚠️ הכחשת עסקה" shows only
those, the ticket opens with the red banner (X hours left, until date + time), and past 72 hours both say "עבר הזמן — לטפל מיד". The managers' board lists the overdue."""
import json
import time
from datetime import datetime, timezone

import pytest

from test_resilience_browser import page, server  # noqa: F401
from test_sla_browser import login, srv  # noqa: F401
from pw_launch import pw

TID = "t18f2a01"


def iso(ms_ago):
    return datetime.fromtimestamp(time.time() - ms_ago / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _mark(pg, marks):
    """marks: {ticket id or '*first-other*': hours ago}. Applied to the list (boot / changes) responses."""
    def boot(route, req):
        r = route.fetch()
        j = r.json()
        for t in j.get("tickets") or []:
            if t.get("id") in marks:
                t["dispute_at"] = iso(marks[t["id"]] * 3600000)
        route.fulfill(response=r, body=json.dumps(j))
    pg.route("**/api/rozela/list**", boot)


def _other_open_id(pg):
    return pg.evaluate("() => { const r = [...document.querySelectorAll('#list-pane > a.row')].map(a => a.dataset.id); return r[r.length - 1]; }")


def test_row_line_top_of_queue_filter_and_ticket_banner(page):
    pg, base = page
    pg.goto(base + "/cs#/b/rozela")
    pg.wait_for_selector("#list-pane > a.row")
    last = _other_open_id(pg)
    assert last and last != TID
    _mark(pg, {TID: 10, last: 80})
    pg.reload()
    pg.wait_for_selector("[data-test=disp-row]")
    rows = pg.evaluate("() => [...document.querySelectorAll('#list-pane > a.row')].map(a => [a.dataset.id, !!a.querySelector('[data-test=disp-row]')])")
    assert [r[0] for r in rows[:2]] == [last, TID], "the overdue one first, then the one with time left: %s" % rows[:3]
    assert all(not r[1] for r in rows[2:]), "only the marked rows carry the line"
    over = pg.locator("#list-pane > a.row[data-id=%s] [data-test=disp-row]" % last)
    live = pg.locator("#list-pane > a.row[data-id=%s] [data-test=disp-row]" % TID)
    assert over.get_attribute("data-over") == "1" and "עבר הזמן — לטפל מיד" in over.inner_text()
    txt = live.inner_text()
    assert live.get_attribute("data-over") == "0"
    assert "הלקוח הזכיר הכחשת עסקה / חברת אשראי — יש 72 שעות לזכות, לבטל מנוי או לטפל בלקוח. נשאר: 61 שעות (עד " in txt or "נשאר: 62 שעות (עד " in txt, txt
    for bad in ("null", "undefined", "NaN", "{left}", "{until}"):
        assert bad not in txt
    # the filter: only the two
    f = pg.locator("[data-test=disp-filter]")
    assert f.locator(".n").inner_text() == "2"
    f.click()
    pg.wait_for_timeout(300)
    assert pg.locator("#list-pane > a.row").count() == 2
    assert pg.locator("[data-test=disp-filter]").get_attribute("aria-pressed") == "true"
    # the ticket: banner at the very top of the ticket pane
    pg.locator("#list-pane > a.row[data-id=%s]" % TID).click()
    pg.wait_for_selector("#ticket-pane [data-test=disp-banner]")
    first = pg.evaluate("() => document.querySelector('#ticket-pane').firstElementChild.getAttribute('data-test')")
    assert first == "disp-banner"
    assert "נשאר:" in pg.inner_text("#ticket-pane [data-test=disp-banner]")
    # back to the list (390 px: the ticket covers it), the filter off again: every row is back
    pg.evaluate("() => { location.hash = '#/b/rozela'; }")
    pg.wait_for_selector("[data-test=disp-filter]", state="visible")
    pg.locator("[data-test=disp-filter]").click()
    pg.wait_for_timeout(300)
    assert pg.locator("#list-pane > a.row").count() > 2


def test_the_minute_timer_turns_the_banner_over_without_a_rerender(page):
    pg, base = page
    pg.goto(base + "/cs#/b/rozela")
    pg.wait_for_selector("#list-pane > a.row")
    _mark(pg, {TID: 72 - 0.5 / 60})          # 30 seconds left
    pg.reload()
    pg.wait_for_selector("[data-test=disp-row]")
    el = pg.locator("[data-test=disp-row]")
    assert el.get_attribute("data-over") == "0" and "פחות משעה" in el.inner_text()
    pg.evaluate("() => { window.__disp = document.querySelector('[data-test=disp-row]'); }")
    for _ in range(150):                      # the strict CSP blocks wait_for_function's polling (no eval): poll from here
        if pg.evaluate("() => window.__disp.getAttribute('data-over')") == "1":
            break
        pg.wait_for_timeout(500)
    assert pg.evaluate("() => window.__disp.getAttribute('data-over') === '1' && document.body.contains(window.__disp)")
    assert "עבר הזמן — לטפל מיד" in pg.evaluate("() => window.__disp.textContent")


def test_no_mark_no_line_no_filter(page):
    pg, base = page
    pg.goto(base + "/cs#/b/rozela")
    pg.reload()
    pg.wait_for_selector("#list-pane > a.row")
    assert pg.locator("[data-test=disp-row]").count() == 0 and pg.locator("[data-test=disp-filter]").count() == 0


@pytest.mark.parametrize("path", ["/cs", "/cs/en"])
def test_the_managers_board_lists_the_overdue(srv, path):  # noqa: F811
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "guy", 1280, path)

        def sla_route(route, req):
            r = route.fetch()
            j = r.json()
            j["disputes"] = {"hours": 72, "open": 3, "overdue_n": 1, "overdue_more": 0,
                             "overdue": [{"id": TID, "brand": "rozela", "ch": "email", "at": time.time() - 80 * 3600, "over_h": 8.0}]}
            route.fulfill(response=r, body=json.dumps(j))
        pg.route("**/api/dash/sla", sla_route)
        pg.goto(base + path + "#/dash")
        pg.wait_for_selector("[data-test=disp-overdue-row]", timeout=20000)
        box = pg.locator("[data-test=disp-board]")
        assert "bad" in box.get_attribute("class")
        txt = box.inner_text()
        for bad in ("null", "undefined", "NaN", "{h}", "{n}", "{o}"):
            assert bad not in txt
        assert ("עבר הזמן (72 שעות)" in txt and "3 פניות פתוחות" in txt) if path == "/cs" else ("time is up (72 hours)" in txt)
        href = pg.locator("[data-test=disp-overdue-row] a").get_attribute("href")
        assert href == "#/b/rozela/t/" + TID
        assert pg.errors == []
