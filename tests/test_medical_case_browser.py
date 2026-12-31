"""Owner, 2026-12-31: a customer who reports harm after using the product is a MEDICAL CASE (engine/MedicalCase.gs). Real browser against the mock engine; the engine fields
medical_at / medical_case are put on the rows by the test. It shares the Shopify tab: the open ones are counted, lead the list, the row and the ticket carry the mark and
the banner, an agent has no close button and cannot end it (403), the service manager ends it with the armed button and can open it again."""
import json
from datetime import datetime, timedelta, timezone

from test_resilience_browser import page, server  # noqa: F401
from test_sla_browser import login, srv  # noqa: F401

ROWS = "() => [...document.querySelectorAll('#list-pane > a.row')].map(a => a.dataset.id)"


def _case(pg, tid, st):
    at = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    def boot(route):
        r = route.fetch()
        j = r.json()
        for t in j.get("tickets") or []:
            if t.get("id") == tid:
                t.update(medical_at=at, medical_case=st["case"])
                if not st.get("keep"):
                    t.update(status="sent" if st["case"] == "open" else "done", handled_at=at, handled_by="agent")
        route.fulfill(response=r, body=json.dumps(j))

    def done(route):
        st["sent"].append(route.request.post_data_json["args"])
        r = route.fetch()
        st["http"] = r.status
        if r.status == 200:
            st["case"] = "done" if st["sent"][-1]["done"] else "open"
        route.fulfill(response=r)
    pg.route("**/api/rozela/list**", boot)
    pg.route("**/api/rozela/apiMedicalDone", done)


def test_mark_tab_banner_and_no_close_for_an_agent(page):
    pg, base = page
    pg.goto(base + "/cs#/b/rozela")
    pg.wait_for_selector("#list-pane > a.row")
    tid, st = pg.evaluate(ROWS)[-1], {"case": "open", "sent": [], "keep": True}
    _case(pg, tid, st)
    pg.reload()
    pg.wait_for_selector("#tabs a.tab.shopify.hot")
    assert pg.locator("#tabs a.tab.shopify .n").inner_text() == "1"
    assert pg.evaluate(ROWS)[0] == tid, "first in the open list"
    assert "פנייה רפואית" in pg.locator("[data-test=mdc-row]").first.inner_text()
    pg.goto(base + "/cs#/b/rozela/shopify")
    pg.wait_for_selector("#list-pane > a.row [data-test=mdc-row]")
    pg.locator("#list-pane > a.row").first.click()
    pg.wait_for_selector("[data-test=mdc-banner]")
    assert "פנייה רפואית" in pg.locator("[data-test=mdc-banner]").inner_text()
    pg.wait_for_selector("[data-test=mdc-lock]")
    pg.wait_for_selector("[data-test=send-btn]")
    assert "אפשר לענות ולסגור" in pg.locator("[data-test=mdc-lock]").inner_text(), "Owner, 2027-01-01: a medical ticket may be closed; the close is checked"
    assert pg.locator("[data-test=mdc-end]").count() == 0, "only the service manager ends a case"
    code = pg.evaluate("""async (id) => (await fetch('/api/rozela/apiMedicalDone', {method: 'POST', headers: {'Content-Type': 'application/json',
        'X-CSRF-Token': (document.cookie.match(/csrf[^=]*=([^;]+)/) || [])[1] || ''}, body: JSON.stringify({args: {id: id, done: true}})})).status""", tid)
    assert code == 403 and st["case"] == "open"


def test_the_service_manager_ends_the_medical_case_and_can_open_it_again():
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
            pg.wait_for_selector("[data-test=mdc-end]")
            pg.click("[data-test=mdc-end]")
            assert st["sent"] == [], "the first press only arms"
            pg.wait_for_timeout(700)
            pg.click("[data-test=mdc-end]")
            pg.wait_for_selector("[data-test=mdc-back]")
            assert st["sent"] == [{"id": tid, "done": True}] and st["http"] == 200
            assert pg.locator("#tabs a.tab.shopify .n").inner_text() == "0"
            pg.click("[data-test=mdc-back]")
            pg.wait_for_timeout(700)
            pg.click("[data-test=mdc-back]")
            pg.wait_for_selector("[data-test=mdc-end]")
            assert pg.locator("#tabs a.tab.shopify .n").inner_text() == "1"
            assert not [e for e in pg.errors if "pageerror" in e or "TypeError" in e]
    finally:
        proc.terminate()
