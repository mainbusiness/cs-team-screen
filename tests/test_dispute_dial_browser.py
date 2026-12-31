"""Dispute dial (Owner, 2027-01-01: "שזה גם יופיע לי בלוח מנהלים"), real browser against the mock engine (MOCK_DIAL=1: the engine's third-pass first read of
2027-01-01 - ORANGE on 90 days, the 30 days higher, alarm on; MOCK_RISK=1: four open rozela tickets in a risk segment, tiers 1/2/2/3, one waiting 30 h).
Managers' board, main tab: a row per brand with the level, both ratios, what it means now, the open risk-segment tickets and the late ones, and (admins) the
model's top segments as share of orders vs share of disputes, in spoken Hebrew, duplicates merged. Agents' queue: risk-segment customers above the rest, with a
short badge; the strip says the level in Hebrew only when it changes what the agent does."""
import json

import pytest

from browser_server import start
from pw_launch import launch, pw

USERS = (("guy", ["admin"], ["rozela", "celesta"], "he"), ("mgr", ["user-manager"], ["rozela", "celesta"], "he"),
         ("agent-two", ["agent"], ["rozela", "celesta"], "he"))
BAD = ("undefined", "null", "NaN", "{", "YELLOW", "ORANGE", "RED", "cs never", "funding", "cust_orders", "→", "⇒")


@pytest.fixture
def srv():
    base, pwd, proc = start(users=USERS, extra_env={"MOCK_DIAL": "1", "MOCK_RISK": "1", "MOCK_DIAL_FAIL": "celesta", "MOCK_DIAL_SLA": "1"})
    yield base, pwd
    proc.terminate()


@pytest.fixture
def srv_no_sla():
    """Today's engine: no dial.sla and no risk_late yet."""
    base, pwd, proc = start(users=USERS, extra_env={"MOCK_DIAL": "1", "MOCK_RISK": "1"})
    yield base, pwd
    proc.terminate()


def login(p, base, pwd, user):
    pg = launch(p).new_page(viewport={"width": 1280, "height": 1000})
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.goto(base + "/cs/login")
    pg.fill("input[name=username]", user)
    pg.fill("input[name=password]", pwd)
    pg.click("button[type=submit]")
    pg.wait_for_load_state("networkidle")
    pg.errors = errors
    return pg


def test_the_managers_board_shows_the_dial_per_brand_with_segments_and_risk_tickets(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "guy")
        pg.goto(base + "/cs#/dash")
        pg.wait_for_selector("[data-test=dash-tab-main].on", state="attached")
        fold = pg.locator("[data-test=fold-dial]")
        assert fold.get_attribute("open") is not None                                    # born open: the first thing the owner asked to see
        assert "סיכון הכחשות" in fold.locator("[data-test=fold-head]").inner_text()
        # the main tab, between "open now" and "did every ticket get an answer" - not a new tab
        order = pg.evaluate("() => [...document.querySelectorAll('#dash-main > details.dz-fold')].map(d => d.dataset.fold)")
        assert order.index("live") < order.index("dial") < order.index("service"), order
        pg.wait_for_selector("[data-test=dial-brand][data-brand=rozela] [data-test=dial-top-row]", timeout=20000)   # the segments come in the background
        roz = pg.locator("[data-test=dial-brand][data-brand=rozela]")
        assert roz.get_attribute("data-level") == "2"
        assert roz.locator("[data-test=dial-level]").inner_text() == "🟠 כתום"
        assert roz.locator("[data-test=dial-nums]").inner_text() == "הכחשות 0.67% · הונאה 0.28% (90 יום)"
        assert roz.locator("[data-test=dial-w30]").inner_text() == "30 הימים האחרונים: 0.87% · 0.25% · מגמה עולה"
        assert "אזעקה מוקדמת" in roz.locator("[data-test=dial-alarm]").inner_text()
        assert roz.locator("[data-test=dial-at]").inner_text() == "נבדק 31.12"
        assert roz.locator("[data-test=dial-mean]").inner_text() == "הקלה לכולם: בלי שימור, החזר בלי החזרה"
        tops = roz.locator("[data-test=dial-top-row]").all_inner_texts()
        assert tops == ["לא פנו לשירות + כרטיס אשראי: 50% מההזמנות · 88% מההכחשות",
                        "לא פנו לשירות + כרטיס ישראלי: 55% מההזמנות · 90% מההכחשות",          # the same orders under two names = one row
                        "כרטיס אשראי + הזמנה שנייה של הלקוח: 18% מההזמנות · 49% מההכחשות"], tops
        risk = roz.locator("[data-test=dial-risk]").inner_text()
        assert "לקוחות בסיכון עכשיו: 4 פתוחות" in risk and "מעל 3 שעות עבודה בלי מענה: 1" in risk, risk      # the engine's SLA + flag
        assert roz.locator("[data-test=dial-shift]").inner_text() == "שעות עבודה: א׳-ה׳ 09:00-23:00, ו׳ 09:00-14:00"
        segs = sorted(e.inner_text() for e in roz.locator("[data-test=dial-seg]").all())
        assert segs == sorted(["חיוב שני 2 (1⏰)", "אמקס 1 (1⏰)", "הזמנה שנייה 1", "סיכון הכחשה 1"]), segs    # charge2 + seg_charge2 = one chip
        # celesta: the level from the brand's own list copy even when the segments job fails - said in words, never an empty space
        cel = pg.locator("[data-test=dial-brand][data-brand=celesta]")
        assert cel.locator("[data-test=dial-nums]").inner_text() == "הכחשות 0.71% · הונאה 0.53%"    # the list copy states no window: none is guessed
        pg.wait_for_selector("[data-test=dial-brand][data-brand=celesta] [data-test=dial-top-err]", timeout=20000)
        assert "אין עכשיו פניות פתוחות" in cel.locator("[data-test=dial-risk]").inner_text()
        # the folded row: the worst level and the open risk tickets
        assert fold.locator("[data-test=fold-num]").inner_text() == "🟠 כתום ב-2 מותגים · 4 בסיכון פתוחות"
        assert "ב-90 הימים האחרונים. אדום מ-0.8% הכחשות" in pg.inner_text("[data-test=dial-def]")
        txt = fold.inner_text()
        for bad in BAD:
            assert bad not in txt, bad
        assert not pg.errors, pg.errors
        pg.set_viewport_size({"width": 390, "height": 900})                               # the phone: nothing sticks out
        pg.wait_for_timeout(500)
        assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


def test_a_manager_who_is_not_admin_sees_the_level_and_tickets_but_never_triggers_the_admin_job(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "mgr")
        r = pg.request.get(base + "/api/dash/dial")
        assert r.status == 200
        j = r.json()
        assert j["brands"]["rozela"]["dial"]["level"] == 2 and j["brands"]["rozela"]["top"] is None and j["brands"]["rozela"]["top_state"] == "no_access"
        assert "window_days" not in j["brands"]["rozela"]["dial"] and j["brands"]["rozela"]["risk"]["open"] == 4      # like the live apiBoot.dial
        pg.goto(base + "/cs#/dash")
        pg.wait_for_selector("[data-test=dial-brand][data-brand=rozela]")
        assert pg.locator("[data-test=dial-top-row], [data-test=dial-top-wait], [data-test=dial-top-err]").count() == 0
        assert pg.inner_text("[data-test=dial-brand][data-brand=rozela] [data-test=dial-nums]") == "הכחשות 0.67% · הונאה 0.28%"   # no guessed window
        assert "יום" not in pg.inner_text("[data-test=dial-def]").split(".")[0]
        assert not pg.errors, pg.errors


def test_without_the_engines_sla_the_board_says_no_data_and_counts_nothing_itself(srv_no_sla):
    base, pwd = srv_no_sla
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "guy")
        j = pg.request.get(base + "/api/dash/dial").json()
        assert j["brands"]["rozela"]["risk"]["open"] == 4 and j["brands"]["rozela"]["risk"]["late"] is None    # a 30 h wait, and still no verdict of our own
        pg.goto(base + "/cs#/dash")
        pg.wait_for_selector("[data-test=dial-brand][data-brand=rozela] [data-test=dial-nosla]")
        roz = pg.locator("[data-test=dial-brand][data-brand=rozela]")
        assert roz.locator("[data-test=dial-nosla]").inner_text() == "מענה בזמן: עוד אין נתון מהמנוע"
        assert roz.locator("[data-test=dial-late], [data-test=dial-ontime], [data-test=dial-shift]").count() == 0
        assert "⏰" not in roz.inner_text() and "24" not in roz.locator("[data-test=dial-risk]").inner_text()
        assert not pg.errors, pg.errors


def test_an_agent_cannot_read_the_dial_board(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "agent-two")
        assert pg.request.get(base + "/api/dash/dial").status == 403


def test_the_agents_queue_puts_risk_segment_customers_first_by_tier_with_a_short_badge(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "agent-two")
        pg.goto(base + "/cs#/b/rozela")
        pg.wait_for_selector("#list-pane > a.row [data-test=seg-chip]")
        rows = pg.evaluate("""() => [...document.querySelectorAll('#list-pane > a.row')].map(a => {
            const c = a.querySelector('[data-test=seg-chip]'); return c ? [c.dataset.tier, c.innerText] : null; })""")
        marked = [r for r in rows if r]
        assert len(marked) == 4 and rows[:4] == marked, rows                       # above every row without a risk mark
        assert [r[0] for r in marked] == ["1", "2", "2", "3"], marked               # tier 1, then 2, then 3
        assert marked[0][1] == "⚠️ סיכון הכחשה" and sorted(r[1] for r in marked[1:3]) == ["⚠️ הזמנה שנייה", "⚠️ חיוב שני · אמקס"] and marked[3][1] == "⚠️ חיוב שני", marked
        assert "דרגה 1" in pg.locator("[data-test=seg-chip][data-tier='1']").get_attribute("title")   # the engine's own sentence on hover
        assert "warn" in pg.locator("[data-test=seg-chip][data-tier='3']").get_attribute("class")
        strip = pg.locator("[data-test=dial-strip]")
        assert strip.inner_text() == "🟠 מצב כתום: לכולם בלי שימור, החזר בלי החזרה"
        assert not pg.errors, pg.errors


def test_a_yellow_level_changes_nothing_for_the_agent_so_no_strip(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "agent-two")

        def boot(route, req):
            r = route.fetch()
            j = r.json()
            if j.get("dial"):
                j["dial"]["level"] = 1
            route.fulfill(response=r, body=json.dumps(j))
        pg.route("**/api/rozela/list**", boot)
        pg.goto(base + "/cs#/b/rozela")
        pg.wait_for_selector("#list-pane > a.row")
        assert pg.locator("[data-test=dial-strip]").count() == 0
