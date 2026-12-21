"""Managers' dashboard in a real browser: an agent never sees it; an admin sees real counters, KPIs, agents, charts."""
import pytest

from test_resilience_browser import page, server  # noqa: F401
from browser_server import open_fold

pw = pytest.importorskip("playwright.sync_api")



# 2026-11-17: the CS manager's daily quality reminder (2026-11-12) is a modal that the server turns on by the hour of the day; on those hours it
# covered the dashboard link and these tests failed by the clock. They test the dashboard, not the reminder (test_quality_browser.py does):
# every context here starts with the reminder snoozed.
_NO_QREMIND = "(() => { const g = Storage.prototype.getItem; Storage.prototype.getItem = function (k) { return String(k).indexOf('cs-quality-later-') === 0 ? String(Date.now() + 864e5) : g.call(this, k); }; })();"


def _ctx(b, **kw):
    c = b.new_context(**kw)
    c.add_init_script(_NO_QREMIND)
    return c

def test_agent_has_no_dashboard_tab_and_no_data(page):
    pg, base = page                                                  # agent1: role agent
    pg.goto(base + "/cs#/b/rozela/ready")
    pg.wait_for_selector("#list-pane > a.row")
    assert pg.locator("[data-test=dash-link]").count() == 0
    pg.goto(base + "/cs#/dash")
    pg.wait_for_timeout(800)
    assert "/dash" not in pg.evaluate("location.hash") and pg.is_hidden("#dash-pane")
    st = pg.evaluate("async () => (await fetch('/api/dash')).status")
    assert st == 403


def test_admin_sees_live_numbers_from_real_actions(server):
    base, pwd = server
    from pw_launch import launch
    with pw.sync_playwright() as p:
        b = launch(p)
        # an agent works: opens a ticket, types, sends (mock engine, DRY_RUN off on rozela)
        ag = _ctx(b, viewport={"width": 1280, "height": 900}).new_page()
        ag.goto(base + "/cs/login"); ag.fill("input[name=username]", "agent1"); ag.fill("input[name=password]", pwd)
        ag.click("button[type=submit]"); ag.wait_for_load_state("networkidle")
        ag.goto(base + "/cs#/b/rozela/t/t18f2a11")
        ag.wait_for_selector(".draft textarea")
        ag.fill(".draft textarea", "היי אגי, ההזמנה בדרך — תגיע עד יום חמישי.")
        ag.click("[data-test=send-btn]"); ag.wait_for_timeout(600); ag.click("[data-test=send-btn]")
        ag.wait_for_timeout(2500)
        ad = _ctx(b, viewport={"width": 1280, "height": 900}).new_page()
        ad.goto(base + "/cs/login"); ad.fill("input[name=username]", "admin1"); ad.fill("input[name=password]", pwd)
        ad.click("button[type=submit]"); ad.wait_for_load_state("networkidle")
        ad.goto(base + "/cs#/b/rozela/ready")
        ad.wait_for_selector("[data-test=dash-link]")
        ad.click("[data-test=dash-link]")
        open_fold(ad, "brands", "work-detail")                    # 2026-12-21: folded sections on the main tab (remembered over reloads)
        ad.wait_for_selector("[data-test=dash-brand][data-brand=rozela]")
        assert ad.inner_text("[data-test=dash-brand][data-brand=rozela] [data-test=ov-awaiting] b") not in ("", "0")
        assert int(ad.inner_text("[data-test=dash-brand][data-brand=rozela] [data-test=ov-wafail] b")) >= 1
        row = ad.locator("[data-test=dash-agent][data-user=agent1]")
        assert row.count() == 1 and row.locator("[data-test=ag-replies] b").inner_text() == "1"
        assert "הנתונים בתיקון — לא סופיים" in ad.inner_text("[data-test=dash-fixing]")        # before dayStats has landed            # one reply (engine + log agree)
        assert "חסר" in ad.inner_text("[data-test=kpi-csat]") and "75–85%" in ad.inner_text("[data-test=kpi-occ]")
        assert ad.locator("[data-test=heatmap] .hc").count() >= 24 and ad.locator("[data-test=pie-channel] svg").count() == 1
        assert "פעילות במסך" in ad.inner_text("[data-test=dash-onscreen]")
        # dayStats is read in the background (rozela in two chunks): the next load shows the conversation numbers
        for _ in range(20):
            ad.reload()
            ad.wait_for_selector("[data-test=dash-brand][data-brand=rozela]")
            if ad.locator("[data-test=dash-brand][data-brand=rozela] [data-test=ov-from-conv]").count():
                break
            ad.wait_for_timeout(300)
        assert ad.locator("[data-test=dash-fixing]").count() == 0
        assert "אומת מול השיחות 15/15" in ad.inner_text("[data-test=dash-verify]")
        assert ad.inner_text("[data-test=dash-brand][data-brand=rozela] [data-test=ov-answered] .v") == "5"
        assert ad.inner_text("[data-test=src-answered-total] .v") == "5"
        assert "לפני" in ad.inner_text("[data-test=dash-brand][data-brand=rozela] [data-test=ov-from-conv]")   # the numbers' age
        card = "[data-test=dash-brand][data-brand=rozela] "
        assert ad.inner_text(card + "[data-test=ov-frt] b") == "37 דק׳" and "מענה ראשון של אדם" in ad.inner_text(card + "[data-test=ov-frt]")
        assert "כולל בוט: 0 שנ׳" in ad.inner_text(card + "[data-test=ov-frt-bot]")
        import json as _json

        def blocked(route, req):
            r = route.fetch(); j = r.json()
            j["brands"]["rozela"]["email_status"] = "gmail_blocked"
            route.fulfill(response=r, body=_json.dumps(j))
        ad.route("**/api/dash*", blocked)
        ad.reload()
        ad.wait_for_selector(card + "[data-test=ov-mail-blocked]")
        assert ad.inner_text(card + "[data-test=ov-mail-blocked]") == "מייל: גוגל חסם זמנית — יתעדכן"
        assert ad.inner_text("[data-test=src-answered] [data-test=src-mail-off]") == "—"
        ad.unroute("**/api/dash*")
        ad.reload()
        ad.wait_for_selector(card + "[data-test=ov-from-conv]")
        assert ad.inner_text("[data-test=src-answered-fromDondy] .v") == "1" and "אדם 1" in ad.inner_text("[data-test=src-answered-fromDondy]")
        assert ad.inner_text("[data-test=src-closed-fromDondy] .v") == "1" and "סגירה 1" in ad.inner_text("[data-test=src-closed-fromDondy]")
        assert ad.locator("[data-test=src-answered] svg.donut").count() == 1
        assert ad.inner_text("[data-test=dash-agent][data-user=agent1] [data-test=ag-conv]") == "2"
        assert "ישירות בדונדי 1" in ad.inner_text("[data-test=dash-direct]")
        ad.route("**/api/dash?range=1*", lambda route, req: (__import__("time").sleep(1.5), route.continue_()))   # an old answer, late
        ad.evaluate("() => document.querySelector('[data-test=range-1]').click()")
        ad.click("[data-test=range-7]")
        ad.wait_for_selector("[data-test=heat-who]", state="attached")                  # 2026-11-12: the heat map is in "נתונים נוספים"
        ad.wait_for_timeout(2500)                                                          # the late range-1 answer has landed
        assert " – " in ad.inner_text("[data-test=dash-shown]") and ad.locator("[data-test=heat-who]").count() == 1
        ad.unroute("**/api/dash?range=1*")
        b.close()


def test_service_hours_block_shows_who_got_no_answer_and_opens_the_ticket(server):
    """Owner, 2026-10-07: every ticket written to before the desk closed (17:00) — answered or not, and the unanswered ones are links."""
    base, pwd = server
    from pw_launch import launch
    with pw.sync_playwright() as p:
        b = launch(p)
        ad = _ctx(b, viewport={"width": 390, "height": 800}).new_page()
        ad.goto(base + "/cs/login"); ad.fill("input[name=username]", "admin1"); ad.fill("input[name=password]", pwd)
        ad.click("button[type=submit]"); ad.wait_for_load_state("networkidle")
        ad.goto(base + "/cs#/dash/main/service")                    # 2026-12-21: its own folded section; the link opens it
        for _ in range(30):                                          # dayStats lands in the background
            ad.wait_for_selector("[data-test=dash-brand]", state="attached")
            if ad.locator("[data-test=service-table] tr[data-brand=rozela]").count():
                break
            ad.wait_for_timeout(300); ad.reload()
        assert "17:00" in ad.inner_text("[data-test=service] h3") and "17:00" in ad.text_content("[data-test=service-def]")
        n = ad.locator("[data-test=service-table] tbody tr").count()
        assert n >= 1
        assert ad.inner_text("[data-test=service-received] .v") == str(5 * n) and ad.inner_text("[data-test=service-unanswered] .v") == str(n)
        assert "bad" in ad.get_attribute("[data-test=service-unanswered]", "class")
        row = ad.locator("[data-test=service-table] tr[data-brand=rozela] td")
        assert row.nth(1).inner_text().startswith("5") and row.nth(2).inner_text().startswith("1")     # received, then unanswered
        assert ad.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") == 0
        det = ad.locator("[data-test=service-list][data-brand=rozela]")
        assert "1" in det.locator("summary").inner_text()
        det.locator("summary").click()
        link = det.locator("[data-test=service-ticket]")
        assert link.count() == 1 and any(x in link.inner_text() for x in ("16:05", "15:05"))        # 13:05Z in Israel (summer / winter time)
        link.click()
        ad.wait_for_function("location.hash.indexOf('#/b/rozela/t/') === 0")
        ad.wait_for_selector(".ticket-pane, #ticket-pane")
        assert ad.is_hidden("#dash-pane")


def _login(b, base, pwd, user, width=1280):
    pg = _ctx(b, viewport={"width": width, "height": 900}).new_page()
    pg.goto(base + "/cs/login"); pg.fill("input[name=username]", user); pg.fill("input[name=password]", pwd)
    pg.click("button[type=submit]"); pg.wait_for_load_state("networkidle")
    return pg


def _live(ad):
    card = ad.locator("[data-test=dash-live] [data-test=live-brand][data-brand=rozela]")
    card.locator("[data-test=live-n]").wait_for()
    n = int(card.locator("[data-test=live-n]").inner_text())
    import re as _re
    wa, em = (int(x) for x in _re.findall(r"\d+", card.locator("[data-test=live-ch]").inner_text()))
    return n, wa, em


def _until(pg, expr, want, tries=60):
    for _ in range(tries):                       # polled from Python: the screen's CSP forbids a string-evaluated predicate
        if pg.evaluate(expr) == want:
            return
        pg.wait_for_timeout(250)
    assert pg.evaluate(expr) == want


def test_live_open_strip_equals_the_agents_open_tab(server):
    """Owner, 2026-10-13: the managers' board shows, live, how many tickets are open in every brand — the same number as the
    agents' "פתוחות" badge at the same moment, split WhatsApp / email, at the top of the board."""
    base, pwd = server
    from pw_launch import launch
    with pw.sync_playwright() as p:
        b = launch(p)
        ag = _login(b, base, pwd, "agent1")
        ag.goto(base + "/cs#/b/rozela/ready")
        ag.wait_for_selector("a.tab.ready .n")
        badge = int(ag.inner_text("a.tab.ready .n"))
        assert badge > 0
        ad = _login(b, base, pwd, "admin1", width=390)
        api = ad.evaluate("async () => (await (await fetch('/api/dash/open')).json())")
        assert api["ok"] and api["brands"]["rozela"]["total"] == badge
        ad.goto(base + "/cs#/dash")
        n, wa, em = _live(ad)
        assert n == badge and wa + em == n and "פתוחות עכשיו — בלייב" in ad.text_content("[data-test=dash-live] h3")
        assert "כמו הלשונית \"פתוחות\" של הנציגים" in ad.text_content("[data-test=dash-live]")
        # prominent: above the brand cards (their own folded section since 2026-12-21), and no sideways scroll on a phone
        ad.wait_for_selector("[data-test=dash-brand]", state="attached")
        assert ad.evaluate("document.querySelector('[data-test=dash-live]').getBoundingClientRect().top"
                           " < document.querySelector('[data-test=fold-brands]').getBoundingClientRect().top")
        assert ad.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") == 0
        # the 30 s board reload moves the SAME strip element (never a rebuild flicker), and an unchanged answer repaints nothing
        ad.evaluate("() => { window.__live = document.querySelector('[data-test=dash-live]'); }")
        open_fold(ad, "work-detail")                              # 2026-12-21: when they worked = folded under the work hours, main tab
        ad.click("[data-test=range-7]"); ad.wait_for_selector("[data-test=heat-who]")
        assert ad.evaluate("() => document.querySelector('[data-test=dash-live]') === window.__live")
        # an agent answers one open ticket: the agent's badge and the managers' strip move together
        ag.click("#list-pane > a.row >> nth=0")
        ag.wait_for_selector(".draft textarea")
        ag.fill(".draft textarea", "היי, ההזמנה בדרך — תגיע עד יום חמישי.")
        ag.click("[data-test=send-btn]"); ag.wait_for_timeout(600); ag.click("[data-test=send-btn]")
        _until(ag, "Number((document.querySelector('a.tab.ready .n') || {}).textContent)", badge - 1)
        ad.goto(base + "/cs#/b/rozela/ready"); ad.wait_for_selector("#list-pane > a.row")
        ad.goto(base + "/cs#/dash")
        _until(ad, "Number((document.querySelector('[data-test=live-brand][data-brand=rozela] [data-test=live-n]') || {}).textContent)", badge - 1)
        n2, wa2, em2 = _live(ad)
        assert n2 == int(ag.inner_text("a.tab.ready .n")) == badge - 1 and wa2 + em2 == n2
        assert ad.locator("[data-test=dash-live]").count() == 1
        # work time (Owner, 2026-10-13): the method in one line, the shift with its breaks, and the old on-screen number beside it
        open_fold(ad, "work-detail")
        ad.click("[data-test=range-1]")
        ad.wait_for_selector("[data-test=dash-agent][data-user=agent1] [data-test=ag-shift]")
        assert "–" in ad.inner_text("[data-test=dash-agent][data-user=agent1] [data-test=ag-shift]")
        assert ad.locator("[data-test=dash-agent][data-user=agent1] [data-test=ag-screen]").count() == 1
        meth = ad.text_content("[data-test=dash-method]")       # behind ⓘ since 2026-12-21
        assert "פחות הפסקות" in meth and "30 דק׳" in meth and "5 דק׳" in meth and "ג׳ימייל" in meth
        ad.click("[data-test=dash-tab-quality]"); open_fold(ad, "kpis")      # KPIs vs the market: the agent-quality tab
        assert "במסך ÷ זמן עבודה" in ad.inner_text("[data-test=kpi-occ]")
        assert ad.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") == 0
        b.close()


def test_live_open_is_managers_only(page):
    pg, base = page                                                  # agent1: role agent
    assert pg.evaluate("async () => (await fetch('/api/dash/open')).status") == 403
