"""Owner, 2026-12-31 (phase 2): the review of the agents' answers (engine/AgentReview.gs) on the ticket. An agent sees WHAT TO DO and a ready reply, never who / why; the service
manager sees what happened too, a mark on the row and the two buttons; the mock engine is told what to show by the test (the engine fields are put on the row / the ticket)."""
import json

from test_resilience_browser import page, server  # noqa: F401
from test_sla_browser import login, srv  # noqa: F401

ROWS = "() => [...document.querySelectorAll('#list-pane > a.row')].map(a => a.dataset.id)"
FIX = "היי דנה, מה שכתבת חשוב לנו\nבבקשה אל תיקח יותר מהמוצר, ודבר היום עם הרופא שלך"
REVIEW = [{"k": "medical_reply_missing", "todo": "לשלוח ללקוח את הנוסח המצורף.", "fix": FIX}]
LEAD = [{"k": "medical_reply_missing", "why": "במענה חסר: להפסיק לקחת את המוצר.", "cause": "agent", "q": {"c": "יש לי סחרחורת", "u": "אנחנו כאן"}, "medical": False}]


def _inject(pg, tid, with_lead):
    def rows(route):
        r = route.fetch()
        j = r.json()
        for t in j.get("tickets") or []:
            if t.get("id") == tid:
                t["review_n"] = 1
        route.fulfill(response=r, body=json.dumps(j))

    def ticket(route):
        r = route.fetch()
        j = r.json()
        if isinstance(j.get("extras"), dict):
            j["extras"]["review"] = REVIEW
            if with_lead:
                j["extras"]["review_lead"] = LEAD
        route.fulfill(response=r, body=json.dumps(j))
    pg.route("**/api/rozela/list**", rows)
    pg.route("**/api/rozela/ticket", ticket)
    pg.route("**/api/rozela/watch", lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "changed": False})))


def test_an_agent_sees_what_to_do_and_the_ready_reply_only(page):
    pg, base = page
    pg.goto(base + "/cs#/b/rozela")
    pg.wait_for_selector("#list-pane > a.row")
    tid = pg.evaluate(ROWS)[0]
    _inject(pg, tid, with_lead=False)
    pg.reload()
    pg.wait_for_selector("#list-pane > a.row")
    assert pg.locator("[data-test=rv-row]").count() == 0, "no mark for an agent"
    pg.locator("#list-pane > a.row[data-id='%s']" % tid).click()
    pg.wait_for_selector("[data-test=rv-box]")
    box = pg.locator("[data-test=rv-box]").inner_text()
    assert "לשלוח ללקוח את הנוסח המצורף" in box and "ודבר היום עם הרופא שלך" in box
    assert pg.locator("[data-test=rv-why]").count() == 0 and "במענה חסר" not in box, "no who / why for an agent"
    assert pg.locator("[data-test=rv-handled]").count() == 0 and pg.locator("[data-test=rv-not-problem]").count() == 0


def test_the_service_manager_sees_why_and_marks_handled_or_not_a_problem():
    import browser_server
    import playwright.sync_api as pw
    base, pwd, proc = browser_server.start(extra_env={"SOCIAL_HANDLERS": "handler"}, users=(("handler", ["admin"], ["rozela"], "he"),))
    try:
        with pw.sync_playwright() as p:
            pg = login(p, base, pwd, "handler")
            pg.goto(base + "/cs#/b/rozela")
            pg.wait_for_selector("#list-pane > a.row")
            tid = pg.evaluate(ROWS)[0]
            sent = []
            _inject(pg, tid, with_lead=True)
            pg.route("**/api/rozela/apiReviewDecide", lambda route: (sent.append(route.request.post_data_json["args"]), route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "id": tid, "kind": "medical_reply_missing", "verdict": "x", "fn": "apiReviewDecide"}))))
            pg.reload()
            pg.wait_for_selector("[data-test=rv-row]")
            pg.locator("#list-pane > a.row[data-id='%s']" % tid).click()
            pg.wait_for_selector("[data-test=rv-why]")
            assert "במענה חסר: להפסיק לקחת את המוצר" in pg.locator("[data-test=rv-why]").inner_text()
            pg.click("[data-test=rv-handled]")
            assert sent == [], "the first press only arms"
            pg.wait_for_timeout(700)
            pg.click("[data-test=rv-handled]")
            pg.wait_for_timeout(500)
            assert sent and sent[-1] == {"id": tid, "kind": "medical_reply_missing", "verdict": "handled"}
    finally:
        proc.terminate()
