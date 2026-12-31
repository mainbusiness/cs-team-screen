"""Owner, 2026-12-28: customers who complained about us to SHOPIFY have a tab of their own in every brand. Real browser against the mock engine; the engine field
shopify_complaint (engine/ShopifyComplaint.gs) is put on the rows by the test. The tab counts the open ones, they lead the open list, the ticket opens with the
banner, and a handled one stays in the tab, folded."""
import json
from datetime import datetime, timedelta, timezone

from test_resilience_browser import page, server  # noqa: F401
from test_sla_browser import login, srv  # noqa: F401


def _mark(pg, ids, closed=()):
    at = (datetime.now(timezone.utc) - timedelta(days=9)).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    def boot(route):
        r = route.fetch()
        j = r.json()
        for t in j.get("tickets") or []:
            if t.get("id") in ids:
                t["shopify_complaint"] = at
                if t["id"] in closed:
                    t.update(status="sent", handled_at=at, handled_by="agent")
        route.fulfill(response=r, body=json.dumps(j))
    pg.route("**/api/rozela/list**", boot)


ROWS = "() => [...document.querySelectorAll('#list-pane > a.row')].map(a => a.dataset.id)"


def test_tab_top_of_list_banner_and_handled(page):
    pg, base = page
    pg.goto(base + "/cs#/b/rozela")
    pg.wait_for_selector("#list-pane > a.row")
    tab = pg.locator("#tabs a.tab.shopify")
    assert tab.count() == 1, "the tab is always there"
    assert tab.locator(".n").inner_text() == "0" and pg.locator("[data-test=shc-row]").count() == 0
    rows = pg.evaluate(ROWS)
    one, two = rows[-1], rows[-2]
    _mark(pg, {one, two}, closed={two})
    pg.reload()
    pg.wait_for_selector("#tabs a.tab.shopify.hot")
    assert pg.locator("#tabs a.tab.shopify .n").inner_text() == "1", "only the open one is counted"
    assert pg.evaluate(ROWS)[0] == one, "first in the open list"
    pg.locator("#tabs a.tab.shopify").click()
    pg.wait_for_function("() => location.hash.endsWith('/shopify') && document.querySelectorAll('#list-pane > a.row').length === 1")
    assert pg.evaluate(ROWS) == [one]
    assert pg.locator("[data-test=shc-done] summary .n").inner_text() == "1"
    pg.locator("#list-pane > a.row").first.click()
    pg.wait_for_selector("[data-test=shc-banner]")
    assert "לשופיפיי" in pg.locator("[data-test=shc-banner]").inner_text()
    pg.set_viewport_size({"width": 390, "height": 760})
    pg.goto(base + "/cs#/b/rozela/shopify")
    pg.wait_for_selector("#list-pane > a.row [data-test=shc-row]")
    assert pg.evaluate("() => document.documentElement.scrollWidth <= innerWidth + 1"), "fits a phone"


def test_empty_tab_says_so(page):
    pg, base = page
    pg.goto(base + "/cs#/b/rozela/shopify")
    pg.wait_for_selector("#list-pane .empty")
    assert "אין פניות רפואיות ואין תלונות לשופיפיי" in pg.locator("#list-pane .empty").inner_text()


def _case(pg, tid, st):
    """The row of `tid` is an answered complaint whose case is still open, until apiComplaintDone went out (st["case"])."""
    at = (datetime.now(timezone.utc) - timedelta(days=9)).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    def boot(route):
        r = route.fetch()
        j = r.json()
        for t in j.get("tickets") or []:
            if t.get("id") == tid:
                t.update(shopify_complaint=at, shopify_case=st["case"], status="sent" if st["case"] == "open" else "done", handled_at=at, handled_by="agent")
        route.fulfill(response=r, body=json.dumps(j))

    def done(route):
        st["sent"].append(route.request.post_data_json["args"])
        r = route.fetch()
        st["http"] = r.status
        if r.status == 200:
            st["case"] = "done" if st["sent"][-1]["done"] else "open"
        route.fulfill(response=r)
    pg.route("**/api/rozela/list**", boot)
    pg.route("**/api/rozela/apiComplaintDone", done)


def test_an_answered_case_stays_and_an_agent_cannot_close_it(page):
    pg, base = page
    pg.goto(base + "/cs#/b/rozela")
    pg.wait_for_selector("#list-pane > a.row")
    tid, st = pg.evaluate(ROWS)[-1], {"case": "open", "sent": []}
    _case(pg, tid, st)
    pg.goto(base + "/cs#/b/rozela/shopify")
    pg.reload()
    pg.wait_for_selector("#list-pane > a.row [data-test=shc-row]")
    assert pg.locator("#tabs a.tab.shopify .n").inner_text() == "1", "answered, and still counted"
    assert "עוד לא נסגר" in pg.locator("[data-test=shc-row]").first.inner_text()
    pg.locator("#list-pane > a.row").first.click()
    pg.wait_for_selector("[data-test=shc-lock]")
    pg.wait_for_selector("[data-test=send-btn]")
    assert pg.locator("[data-test=close-btn]").count() == 0
    assert pg.locator("[data-test=send-close-btn]:visible").count() == 0
    assert pg.locator("[data-test=shc-end]").count() == 0, "only the service manager ends a case"
    code = pg.evaluate("""async (id) => (await fetch('/api/rozela/apiComplaintDone', {method: 'POST', headers: {'Content-Type': 'application/json',
        'X-CSRF-Token': (document.cookie.match(/csrf[^=]*=([^;]+)/) || [])[1] || ''}, body: JSON.stringify({args: {id: id, done: true}})})).status""", tid)
    assert code == 403 and st["case"] == "open"


def test_the_service_manager_ends_the_case_and_can_open_it_again():
    import browser_server
    import playwright.sync_api as pw
    base, pwd, proc = browser_server.start(extra_env={"SOCIAL_HANDLERS": "handler"}, users=(("handler", ["admin"], ["rozela"], "he"),))
    try:
        with pw.sync_playwright() as p:
            pg = login(p, base, pwd, "handler")
            pg.goto(base + "/cs#/b/rozela")
            pg.wait_for_selector("#list-pane > a.row")
            tid, st = pg.evaluate(ROWS)[-1], {"case": "open", "sent": []}
            _case(pg, tid, st)
            pg.goto(base + "/cs#/b/rozela/shopify")
            pg.reload()
            pg.wait_for_selector("#list-pane > a.row")
            pg.locator("#list-pane > a.row").first.click()
            pg.wait_for_selector("[data-test=shc-end]")
            pg.click("[data-test=shc-end]")
            assert st["sent"] == [], "the first press only arms"
            pg.wait_for_timeout(700)
            pg.click("[data-test=shc-end]")
            pg.wait_for_selector("[data-test=shc-back]")
            assert st["sent"] == [{"id": tid, "done": True}] and st["http"] == 200
            assert pg.locator("#tabs a.tab.shopify .n").inner_text() == "0"
            assert pg.locator("[data-test=shc-done] summary .n").inner_text() == "1"
            pg.click("[data-test=shc-back]")
            pg.wait_for_timeout(700)
            pg.click("[data-test=shc-back]")
            pg.wait_for_selector("[data-test=shc-end]")
            assert pg.locator("#tabs a.tab.shopify .n").inner_text() == "1"
            assert not [e for e in pg.errors if "pageerror" in e or "TypeError" in e]
    finally:
        proc.terminate()
