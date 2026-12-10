"""the owner's CS team, 2026-10-16: "כפתור במערכת שמאשר שבאמת יבוטל המנוי" — the "לבטל את המנוי" button in the send area (mock engine, real
browser). One click + one confirm step that names the customer and the product, no typed digits; several subscriptions = the agent picks;
the verdict ("✅ ... אומת בקאצ'ינג HH:MM" or a red failure) stays on the ticket after a reload; no Kaching = disabled with the reason."""
import json
import re

import pytest

from browser_server import start
from pw_launch import launch, pw

YOSSI = "/cs#/b/rozela/t/t18f2a03"          # cancel_subscription, one ACTIVE subscription (…0123) + one CANCELLED
RONIT = "/cs#/b/rozela/t/t18f2a02"          # a product question: no cancel request
CID = "gid://shopify/SubscriptionContract/9876543210123"


@pytest.fixture()
def srv():
    base, pwd, proc = start(users=(("agent1", ["agent"], ["rozela"], "he"), ("agent-en", ["agent"], ["rozela"], "en")))
    yield base, pwd
    proc.terminate()


def _login(p, base, pwd, user="agent1", width=390, routes=()):
    browser = launch(p)
    pg = browser.new_page(viewport={"width": width, "height": 900})
    for pattern, handler in routes:               # before the first page load: the app keeps its first answers across hash navigation
        pg.route(pattern, handler)
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(base + "/cs/login")
    pg.fill("input[name=username]", user)
    pg.fill("input[name=password]", pwd)
    pg.click("button[type=submit]")
    pg.wait_for_load_state("networkidle")
    return browser, pg, errors


def test_one_click_cancel_is_verified_and_stays_on_the_ticket(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        browser, pg, errors = _login(p, base, pwd)
        pg.goto(base + YOSSI)
        btn = pg.locator("[data-test=draft-card] [data-test=subx-btn]")      # inside the send area
        btn.wait_for()
        assert btn.inner_text() == "לבטל את המנוי" and btn.is_enabled()
        btn.click()
        q = pg.locator("[data-test=subx-q]")
        q.wait_for()
        dlg = pg.locator("#subx-dlg")
        assert "יוסי מזרחי" in q.inner_text()                                # names the customer
        assert "רוזלה סלק" in dlg.inner_text()                                # names the product of the subscription
        assert "0123" in dlg.inner_text()                                     # and which subscription it will cancel
        assert "null" not in dlg.inner_text() and "undefined" not in dlg.inner_text(), dlg.inner_text()   # 2026-11-18: a stray "null" line shipped
        assert dlg.locator("input.code, input[inputmode=numeric]").count() == 0, "no typed digits"
        pg.click("[data-test=subx-go]")
        ok = pg.locator("[data-test=subx-ok]")
        ok.wait_for()
        assert re.search(r"המנוי בוטל — אומת \d{1,2}:\d{2}", ok.inner_text()), ok.inner_text()
        more = pg.locator("[data-test=subx-btn]")                             # 2026-12-10: another subscription of the same customer can still be cancelled
        assert more.count() == 1 and more.inner_text() == "לבטל מנוי נוסף", more.all_inner_texts()
        assert not dlg.is_visible()
        pg.reload()                                                           # every device: the verdict is on the ticket, not in this page
        pg.locator("[data-test=subx-ok]").wait_for()
        assert "המנוי בוטל — אומת" in pg.inner_text("[data-test=subx-ok]")
        pg.goto(base + "/cs#/b/rozela")                                       # the list row carries the chip
        row = pg.locator("#list-pane > a.row", has_text="יוסי מזרחי").first
        row.wait_for()
        row.locator(".chip", has_text="בוטל דרך המערכת").wait_for(timeout=15000)
        assert not errors, errors
        browser.close()


def test_several_subscriptions_the_agent_picks_never_a_guess(srv):
    base, pwd = srv
    other = {"id": "gid://shopify/SubscriptionContract/1112223334449", "status": "PAUSED", "every": "2 month", "items": [{"title": "מוצר אחר", "quantity": 2}]}
    sent = []

    def two(route):
        r = route.fetch()
        j = r.json()
        if j.get("ok"):
            j["contracts"] = j["contracts"] + [other]
        route.fulfill(response=r, body=json.dumps(j))

    with pw.sync_playwright() as p:
        browser, pg, errors = _login(p, base, pwd)
        pg.route("**/api/rozela/apiSubCancelPreview", two)
        pg.on("request", lambda r: sent.append(json.loads(r.post_data or "{}")) if r.url.endswith("/apiSubCancel") else None)
        pg.goto(base + YOSSI)
        pg.click("[data-test=subx-btn]")
        pg.locator("[data-test=subx-opt]").nth(1).wait_for()
        assert "2 מנויים פעילים" in pg.inner_text("[data-test=subx-q]")
        assert pg.locator("[data-test=subx-opt]").count() == 2
        assert pg.is_disabled("[data-test=subx-go]"), "nothing is preselected"
        pg.locator("[data-test=subx-opt]", has_text="0123").click()
        assert pg.is_enabled("[data-test=subx-go]")
        pg.click("[data-test=subx-go]")
        pg.locator("[data-test=subx-ok]").wait_for()
        assert [s["args"]["contractId"] for s in sent] == [CID]
        assert not errors, errors
        browser.close()


def test_a_failure_is_red_with_the_reason_and_stays(srv):
    base, pwd = srv
    rec = {"state": "failed", "contractId": CID, "status": "ACTIVE", "items": [], "at": "2026-10-16T09:00:00Z", "by": "agent1",
           "reason": "cancellations are frozen: test"}

    def refuse(route):
        route.fulfill(content_type="application/json", body=json.dumps({
            "ok": False, "verified": False, "error": "not_cancelled", "state": "failed", "status": "ACTIVE", "contractId": CID,
            "message": "cancellations are frozen: test", "msg": "ביטולי מנויים מוקפאים (test).", "record": rec}))

    with pw.sync_playwright() as p:
        browser, pg, errors = _login(p, base, pwd)
        pg.route("**/api/rozela/apiSubCancel", refuse)
        pg.goto(base + YOSSI)
        pg.click("[data-test=subx-btn]")
        pg.click("[data-test=subx-go]")
        fail = pg.locator("#subx-dlg [data-test=subx-fail]")
        fail.wait_for()
        txt = fail.inner_text()
        assert "המנוי לא בוטל" in txt and "מוקפאים" in txt and "לבטל ידנית ב-Kaching" in txt
        assert pg.locator("[data-test=subx-go]").is_hidden()
        assert pg.locator("[data-test=subx-ok]").count() == 0, "never shown as cancelled"
        pg.keyboard.press("Escape")
        pg.locator("#tk-subcancel [data-test=subx-fail]").wait_for()        # the ticket itself shows it after the dialog closes
        assert pg.locator("#tk-subcancel [data-test=subx-btn]").is_enabled()  # and the agent can try again
        assert not errors, errors
        browser.close()


def test_hidden_without_a_cancel_request_until_the_reply_says_cancelled(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        browser, pg, errors = _login(p, base, pwd)
        pg.goto(base + RONIT)
        pg.wait_for_selector("[data-test=send-btn]")
        pg.wait_for_timeout(500)
        assert pg.locator("[data-test=subx-btn]").count() == 0
        pg.locator("[data-test=draft-card] textarea").fill("היי רונית, ביטלתי לך את המנוי.")
        pg.locator("[data-test=subx-btn]").wait_for()
        assert not errors, errors
        browser.close()


def test_no_kaching_token_disabled_with_one_line_reason(srv):
    base, pwd = srv

    def no_token(route):
        r = route.fetch()
        j = r.json()
        j["kachingReady"] = False
        route.fulfill(response=r, body=json.dumps(j))

    with pw.sync_playwright() as p:
        browser, pg, errors = _login(p, base, pwd, routes=(("**/api/rozela/list", no_token),))   # apiBoot comes through the server's cache (/list)
        pg.goto(base + YOSSI)
        pg.locator("[data-test=subx-btn]").wait_for()
        assert pg.is_disabled("[data-test=subx-btn]")
        assert "אין חיבור לקאצ'ינג" in pg.inner_text("[data-test=subx-why]")
        assert not errors, errors
        browser.close()


def test_english_desk_has_the_same_button(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        browser, pg, errors = _login(p, base, pwd, user="agent-en", width=1280)
        pg.goto(base + "/cs/en#/b/rozela/t/t18f2a03")
        btn = pg.locator("[data-test=subx-btn]")
        btn.wait_for()
        assert btn.inner_text() == "Cancel the subscription"
        btn.click()
        pg.locator("[data-test=subx-q]").wait_for()
        assert "Are you sure you want to cancel" in pg.inner_text("[data-test=subx-q]") and "יוסי מזרחי" in pg.inner_text("[data-test=subx-q]")
        assert "From the chat: cancel it" in pg.inner_text("[data-test=subx-adv]")
        pg.click("[data-test=subx-go]")
        pg.locator("[data-test=subx-ok]").wait_for()
        assert "Subscription cancelled — verified" in pg.inner_text("[data-test=subx-ok]")
        assert not errors, errors
        browser.close()


# the owner's CS team, 2026-10-20 (order #12057): the subscription WAS cancelled and the dialog said "nothing to cancel", so the agent believed it
# was not done. Already cancelled = a green, verified line naming the subscription; no cancel button.
def test_already_cancelled_says_so_verified_never_nothing_to_cancel(srv):
    base, pwd = srv

    def only_ended(route):
        r = route.fetch()
        j = r.json()
        if j.get("ok"):
            j["ended"] = [dict(c, status="CANCELLED") for c in j["contracts"]] + j.get("ended", [])
            j["contracts"] = []
        route.fulfill(response=r, body=json.dumps(j))

    with pw.sync_playwright() as p:
        browser, pg, errors = _login(p, base, pwd)
        pg.route("**/api/rozela/apiSubCancelPreview", only_ended)
        pg.goto(base + YOSSI)
        pg.click("[data-test=subx-btn]")
        ok = pg.locator("#subx-dlg [data-test=subx-ended]")
        ok.wait_for()
        assert "כבר מבוטל בקאצ'ינג" in ok.inner_text() and "יוסי מזרחי" in ok.inner_text()
        dlg = pg.inner_text("#subx-dlg")
        assert "0123" in dlg and "אין מה לבטל שוב" in dlg
        assert "אין מנוי פעיל" not in dlg
        assert pg.locator("[data-test=subx-go]").count() == 0
        assert not errors, errors
        browser.close()


# the owner's CS team, 2026-10-20: only a WhatsApp phone that is not the order's. The agent asks for the order number and links it in the dialog;
# the dialog then finds the subscription, and the orders panel shows the link for every agent.
def test_unidentified_customer_link_the_order_number_then_cancel(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        browser, pg, errors = _login(p, base, pwd)
        pg.goto(base + "/cs#/b/rozela/t/w8ab77c1")
        pg.locator("[data-test=lk-open] [data-test=lk-in]").wait_for()           # the orders panel offers the link at once
        assert "מספר ההזמנה" in pg.inner_text("[data-test=lk-open]")
        pg.locator("[data-test=draft-card] textarea").fill("היי עומר, ביטלתי לך את המנוי.")
        pg.click("[data-test=subx-btn]")
        pg.locator("#subx-dlg [data-test=subx-noemail]").wait_for()
        assert "מספר ההזמנה או את המייל" in pg.inner_text("#subx-dlg [data-test=subx-noemail]")
        pg.fill("#subx-dlg [data-test=lk-in]", "#9999")
        pg.click("#subx-dlg [data-test=lk-go]")
        pg.locator("#subx-dlg [data-test=lk-err]").wait_for()                   # none = refused with the reason, never a guess
        assert "לא נמצאו הזמנה או מנוי" in pg.inner_text("#subx-dlg [data-test=lk-err]")
        pg.fill("#subx-dlg [data-test=lk-in]", "#4530")
        pg.keyboard.press("Enter")
        pg.locator("#subx-dlg [data-test=subx-q]").wait_for()
        assert "0123" in pg.inner_text("#subx-dlg")
        assert "yossi.m@example.com" in pg.inner_text("#subx-dlg")
        pg.click("[data-test=subx-go]")
        pg.locator("[data-test=subx-ok]").wait_for()
        box = pg.locator("#orders-card [data-test=lk-box]")
        box.wait_for()
        assert "yossi.m@example.com" in box.inner_text() and "#4530" in box.inner_text()
        pg.reload()
        pg.locator("#orders-card [data-test=lk-box]").wait_for()                 # kept on the ticket
        pg.click("[data-test=lk-unlink]")
        pg.locator("#orders-card [data-test=lk-open]").wait_for()
        assert not errors, errors
        browser.close()


# ---------- Owner, 2026-11-15: "בטוח/ה?" + the advice from the chat (engine Api.gs subCancelAdvice_). Advisory only: never blocks. ----------
TRY_SAVE = {"verdict": "try_save", "why": "no_offer", "step": "discount", "percent": 50, "reason": "expensive", "intent": "regular"}


def _with_advice(adv):
    def handler(route):
        r = route.fetch()
        j = r.json()
        if j.get("ok"):
            j["advice"] = adv
        route.fulfill(response=r, body=json.dumps(j))
    return handler


def _no_sideways(pg):
    return pg.evaluate("""() => { const d = document.querySelector('#subx-dlg');
        return { page: document.documentElement.scrollWidth <= window.innerWidth, dlg: d.scrollWidth <= d.clientWidth + 1 }; }""")


@pytest.mark.parametrize("width", [390, 1280])
def test_cancel_ok_advice_keeps_cancel_primary_and_asks_are_you_sure(srv, width):
    base, pwd = srv
    with pw.sync_playwright() as p:
        browser, pg, errors = _login(p, base, pwd, width=width)
        pg.goto(base + YOSSI)
        pg.click("[data-test=subx-btn]")
        card = pg.locator("#subx-dlg [data-test=subx-adv]")
        card.wait_for()
        assert card.get_attribute("data-verdict") == "cancel_ok"
        assert "לפי הצ'אט צריך לבטל" in card.inner_text() and "לא ביקש מנוי" in card.inner_text()
        assert "בטוח/ה שרוצה לבטל את המנוי של יוסי מזרחי?" in pg.inner_text("[data-test=subx-q]")
        go = pg.locator("[data-test=subx-go]")
        assert go.inner_text() == "כן, לבטל את המנוי" and "danger" in go.get_attribute("class").split()
        assert pg.locator("[data-test=subx-save]").count() == 0
        assert card.bounding_box()["y"] < go.bounding_box()["y"], "the advice sits above the confirm button"
        assert _no_sideways(pg) == {"page": True, "dlg": True}
        assert not errors, errors
        browser.close()


@pytest.mark.parametrize("width", [390, 1280])
def test_try_save_primary_does_not_cancel_and_goes_back_to_the_reply(srv, width):
    base, pwd = srv
    sent = []
    with pw.sync_playwright() as p:
        browser, pg, errors = _login(p, base, pwd, width=width)
        pg.route("**/api/rozela/apiSubCancelPreview", _with_advice(TRY_SAVE))
        pg.on("request", lambda r: sent.append(r.url) if r.url.endswith("/apiSubCancel") else None)
        pg.goto(base + YOSSI)
        pg.click("[data-test=subx-btn]")
        card = pg.locator("#subx-dlg [data-test=subx-adv]")
        card.wait_for()
        txt = card.inner_text()
        assert card.get_attribute("data-verdict") == "try_save"
        assert "לפני שמבטלים" in txt and "יקר לו" in txt
        assert pg.inner_text("[data-test=subx-adv-step]") == "להציע קודם: הנחה 50% על ההזמנה הבאה במנוי."
        keep = pg.locator("[data-test=subx-save]")
        go = pg.locator("[data-test=subx-go]")
        assert keep.inner_text() == "לא לבטל — לשלוח הצעה קודם" and "primary" in keep.get_attribute("class").split()
        assert go.inner_text() == "לבטל בכל זאת" and "danger" not in go.get_attribute("class").split()
        assert go.is_enabled(), "never blocked"
        assert card.bounding_box()["y"] < go.bounding_box()["y"]
        assert _no_sideways(pg) == {"page": True, "dlg": True}
        keep.click()
        pg.wait_for_function("() => !document.querySelector('#subx-dlg').open")
        assert pg.evaluate("() => document.activeElement && document.activeElement.matches('[data-test=draft-card] textarea')"), "the reply editor has the focus"
        pg.wait_for_timeout(300)
        assert sent == [], "the primary button cancels nothing"
        assert pg.locator("[data-test=subx-ok]").count() == 0
        assert pg.locator("#tk-subcancel [data-test=subx-btn]").is_enabled(), "the cancel stays one click away"
        assert not errors, errors
        browser.close()


def test_cancel_anyway_still_cancels_against_try_save(srv):
    base, pwd = srv
    sent = []
    with pw.sync_playwright() as p:
        browser, pg, errors = _login(p, base, pwd)
        pg.route("**/api/rozela/apiSubCancelPreview", _with_advice(TRY_SAVE))
        pg.on("request", lambda r: sent.append(json.loads(r.post_data or "{}")) if r.url.endswith("/apiSubCancel") else None)
        pg.goto(base + YOSSI)
        pg.click("[data-test=subx-btn]")
        pg.locator("[data-test=subx-save]").wait_for()
        pg.click("[data-test=subx-go]")
        ok = pg.locator("[data-test=subx-ok]")
        ok.wait_for()
        assert re.search(r"המנוי בוטל — אומת \d{1,2}:\d{2}", ok.inner_text()), ok.inner_text()
        assert [s["args"]["contractId"] for s in sent] == [CID]
        assert "advice" not in sent[0]["args"], "the advice on the audit row is the engine's own, never sent by the screen"
        assert not errors, errors
        browser.close()


def test_unknown_advice_is_neutral_and_english_desk_try_save(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        browser, pg, errors = _login(p, base, pwd)
        pg.route("**/api/rozela/apiSubCancelPreview", _with_advice({"verdict": "unknown", "why": "no_data"}))
        pg.goto(base + YOSSI)
        pg.click("[data-test=subx-btn]")
        card = pg.locator("#subx-dlg [data-test=subx-adv]")
        card.wait_for()
        assert card.get_attribute("data-verdict") == "unknown" and "אין המלצה" in card.inner_text()
        assert pg.locator("[data-test=subx-adv-step]").count() == 0 and pg.locator("[data-test=subx-save]").count() == 0
        assert pg.inner_text("[data-test=subx-go]") == "כן, לבטל את המנוי"
        browser.close()

        def no_advice(route):                       # an engine that sends no advice (older revision): neutral, never a verdict
            r = route.fetch()
            j = r.json()
            j.pop("advice", None)
            route.fulfill(response=r, body=json.dumps(j))
        browser, pg, errors = _login(p, base, pwd)
        pg.route("**/api/rozela/apiSubCancelPreview", no_advice)
        pg.goto(base + YOSSI)
        pg.click("[data-test=subx-btn]")
        pg.locator("#subx-dlg [data-test=subx-adv]").wait_for()
        assert pg.get_attribute("#subx-dlg [data-test=subx-adv]", "data-verdict") == "unknown"
        browser.close()
        browser, pg, errors = _login(p, base, pwd, user="agent-en", width=390)
        pg.route("**/api/rozela/apiSubCancelPreview", _with_advice(dict(TRY_SAVE, why="no_reason", step="ask_why", percent=0, reason=None)))
        pg.goto(base + "/cs/en#/b/rozela/t/t18f2a03")
        pg.click("[data-test=subx-btn]")
        pg.locator("[data-test=subx-adv]").wait_for()
        assert "Before you cancel" in pg.inner_text("[data-test=subx-adv]")
        assert pg.inner_text("[data-test=subx-adv-step]") == "First ask what made them want to cancel."
        assert pg.inner_text("[data-test=subx-save]") == "Don't cancel — send an offer first"
        assert pg.inner_text("[data-test=subx-go]") == "Cancel anyway"
        assert _no_sideways(pg) == {"page": True, "dlg": True}
        assert not errors, errors
        browser.close()


# ---------- 2026-11-18 (Owner, rozela): Kaching subscription writes OFF, Phoenix / Reign cancels ON ----------
# The button stays on; inside the dialog a Kaching subscription is shown but cannot be picked (the existing "off" reason), a Reign one can.
REIGN_SUB = {"id": "sub_abcdefghijklmn987654", "status": "ACTIVE", "every": "1 month", "provider": "reign",
             "items": [{"title": "Phoenix gummies", "quantity": 1}]}


def _srv_with(switches):
    return start(extra_env={"MOCK_SWITCHES": json.dumps({"rozela": switches})}, users=(("agent1", ["agent"], ["rozela"], "he"),))


@pytest.fixture()
def srv_reign():
    base, pwd, proc = _srv_with({"writes": False, "reign": True})
    yield base, pwd
    proc.terminate()


def _with_reign(extra=None):
    def handler(route):
        r = route.fetch()
        j = r.json()
        if j.get("ok"):
            j["contracts"] = j["contracts"] + [REIGN_SUB]
            j.update(extra or {})
        route.fulfill(response=r, body=json.dumps(j))
    return handler


def _no_cancel_sent(pg):
    """Every apiSubCancel is answered here with a refusal and recorded: a test never cancels anything."""
    sent = []

    def catch(route):
        sent.append(json.loads(route.request.post_data or "{}"))
        route.fulfill(content_type="application/json", body=json.dumps({"ok": False, "verified": False, "error": "test_stop", "msg": "test"}))
    pg.route("**/api/rozela/apiSubCancel", catch)
    return sent


@pytest.mark.parametrize("width", [1280, 390])
def test_kaching_off_reign_on_button_stays_on_only_reign_is_pickable(srv_reign, width):
    base, pwd = srv_reign
    with pw.sync_playwright() as p:
        browser, pg, errors = _login(p, base, pwd, width=width)
        pg.route("**/api/rozela/apiSubCancelPreview", _with_reign())
        sent = _no_cancel_sent(pg)
        pg.goto(base + YOSSI)
        btn = pg.locator("[data-test=draft-card] [data-test=subx-btn]")
        btn.wait_for()
        assert btn.is_enabled(), "Reign cancels are on: the button must stay on"
        assert pg.locator("[data-test=subx-why]").count() == 0
        btn.click()
        pg.locator("[data-test=subx-opt]").nth(1).wait_for()
        k = pg.locator("[data-test=subx-opt]", has_text="0123")
        r = pg.locator("[data-test=subx-opt]", has_text="Phoenix gummies")
        assert k.get_attribute("data-off") == "1" and k.locator("input").is_disabled()
        assert "ביטולים כבויים במערכת" in k.inner_text()
        assert r.get_attribute("data-off") is None and r.locator("input").is_enabled()
        assert pg.is_disabled("[data-test=subx-go]"), "nothing preselected"
        k.click(force=True)                                                   # clicking the Kaching one picks nothing
        assert pg.is_disabled("[data-test=subx-go]")
        r.click()
        assert pg.is_enabled("[data-test=subx-go]")
        pg.click("[data-test=subx-go]")
        pg.locator("[data-test=subx-fail]").wait_for()
        assert [s["args"]["contractId"] for s in sent] == [REIGN_SUB["id"]], sent
        assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "no sideways scroll"
        assert not errors, errors
        browser.close()


def test_kaching_off_only_a_kaching_subscription_nothing_can_be_cancelled(srv_reign):
    base, pwd = srv_reign
    with pw.sync_playwright() as p:
        browser, pg, errors = _login(p, base, pwd)
        sent = _no_cancel_sent(pg)
        pg.goto(base + YOSSI)
        pg.click("[data-test=subx-btn]")
        pg.locator("[data-test=subx-q]").wait_for()
        assert "ביטולים כבויים במערכת" in pg.inner_text("[data-test=subx-off]")
        assert pg.is_disabled("[data-test=subx-go]")
        pg.locator("[data-test=subx-go]").click(force=True)
        pg.wait_for_timeout(300)
        assert sent == []
        assert not errors, errors
        browser.close()


def test_kaching_frozen_and_reign_off_are_not_pickable_with_their_reason(srv_reign):
    base, pwd = srv_reign
    with pw.sync_playwright() as p:
        browser, pg, errors = _login(p, base, pwd)
        pg.route("**/api/rozela/apiSubCancelPreview", _with_reign({"writes": True, "frozen": True, "reignWrites": False}))
        pg.goto(base + YOSSI)
        pg.click("[data-test=subx-btn]")
        pg.locator("[data-test=subx-opt]").nth(1).wait_for()
        assert pg.locator("[data-test=subx-opt][data-off='1']").count() == 2
        assert "מוקפאים" in pg.inner_text("[data-test=subx-opt] >> nth=0")
        assert "ביטולי Phoenix כבויים" in pg.locator("[data-test=subx-opt]", has_text="Phoenix gummies").inner_text()
        assert pg.is_disabled("[data-test=subx-go]")
        assert not errors, errors
        browser.close()


def test_kaching_off_and_reign_off_the_button_is_off_as_before():
    base, pwd, proc = _srv_with({"writes": False})
    try:
        with pw.sync_playwright() as p:
            browser, pg, errors = _login(p, base, pwd)
            pg.goto(base + YOSSI)
            pg.locator("[data-test=subx-btn]").wait_for()
            assert pg.is_disabled("[data-test=subx-btn]")
            assert "ביטולים כבויים במערכת" in pg.inner_text("[data-test=subx-why]")
            assert not errors, errors
            browser.close()
    finally:
        proc.terminate()


# 2026-11-18: a Reign line showed "[object Object]" — Reign's interval is {interval, count}, Kaching's is "1 month". Both read the same way.
@pytest.mark.parametrize("every,want", [({"interval": "DAY", "count": 30}, "כל 30 ימים"), ({"interval": "MONTH", "count": 1}, "כל חודש"),
                                        ({"weird": 1}, "—")])
def test_reign_interval_reads_like_kaching_never_object_object(srv_reign, every, want):
    base, pwd = srv_reign
    with pw.sync_playwright() as p:
        browser, pg, errors = _login(p, base, pwd)
        pg.route("**/api/rozela/apiSubCancelPreview", lambda route: _reign_every(route, every))
        pg.goto(base + YOSSI)
        pg.click("[data-test=subx-btn]")
        opt = pg.locator("[data-test=subx-opt]", has_text="Phoenix gummies")
        opt.wait_for()
        txt = opt.inner_text()
        assert "object" not in txt.lower() and want in txt, txt
        assert "null" not in pg.inner_text("#subx-dlg"), pg.inner_text("#subx-dlg")
        assert "כל חודש" in pg.locator("[data-test=subx-opt]", has_text="0123").inner_text()   # the Kaching line unchanged
        assert not errors, errors
        browser.close()


def _reign_every(route, every):
    r = route.fetch()
    j = r.json()
    if j.get("ok"):
        j["contracts"] = j["contracts"] + [dict(REIGN_SUB, every=every)]
    route.fulfill(response=r, body=json.dumps(j))


OTHER = {"id": "gid://shopify/SubscriptionContract/1112223334449", "status": "ACTIVE", "every": "1 month", "items": [{"title": "מוצר אחר", "quantity": 1}]}
LOOPX = {"id": "loop-12345678", "status": "ACTIVE", "every": "1 month", "provider": "loop", "items": [{"title": "פורמולת לופ", "quantity": 1}]}


def _with(extra):
    def handler(route):
        r = route.fetch()
        j = r.json()
        if j.get("ok"):
            j["contracts"] = j["contracts"] + extra
            j["loopWrites"] = True
        route.fulfill(response=r, body=json.dumps(j))
    return handler


def _ticket_reads(sent, fail=()):
    """The real engine writes each verified cancel onto the ticket (`cancelled`); the faked cancels below must show there too."""
    def handler(route):
        r = route.fetch()
        j = r.json()
        if j.get("ok") and isinstance(j.get("ticket"), dict):
            done = [x for x in str(j["ticket"].get("cancelled") or "").split(",") if x]
            done += [c for c in sent if c not in fail and c not in done]
            j["ticket"]["cancelled"] = ",".join(done)
        route.fulfill(response=r, body=json.dumps(j))
    return handler


def _cancel_answers(sent, fail=()):
    def handler(route):
        body = json.loads(route.request.post_data or "{}")
        cid = body["args"]["contractId"]
        sent.append(cid)
        ok = cid not in fail
        rec = {"state": "cancelled" if ok else "failed", "contractId": cid, "status": "CANCELLED" if ok else "ACTIVE", "items": [],
               "at": "2026-12-10T09:00:00Z", "by": "agent1", "reason": "" if ok else "the gate refused: test"}
        out = {"ok": ok, "verified": ok, "state": rec["state"], "status": rec["status"], "contractId": cid, "at": rec["at"],
               "message": "" if ok else "the gate refused: test", "record": rec}
        if not ok:
            out["error"] = "not_cancelled"
        route.fulfill(content_type="application/json", body=json.dumps(out))
    return handler


@pytest.mark.parametrize("width", [390, 1280])
def test_several_subscriptions_can_all_be_cancelled_in_one_go(srv, width):
    """the owner 2026-12-10: "שיהיה להם אופציה לראות את כל המנויים של הלקוח ולבטל כמה מנויים" - Kaching + Loop together, select all, one click."""
    base, pwd = srv
    sent = []
    with pw.sync_playwright() as p:
        browser, pg, errors = _login(p, base, pwd, width=width, routes=(("**/api/rozela/apiSubCancelPreview", _with([OTHER, LOOPX])),
                                                                         ("**/api/rozela/apiSubCancel", _cancel_answers(sent)), ("**/api/rozela/ticket", _ticket_reads(sent))))
        pg.goto(base + YOSSI)
        pg.click("[data-test=subx-btn]")
        pg.locator("[data-test=subx-opt]").nth(2).wait_for()
        assert "3 מנויים פעילים" in pg.inner_text("[data-test=subx-q]")
        assert pg.locator("[data-test=subx-opt] input[type=checkbox]").count() == 3
        assert pg.is_disabled("[data-test=subx-go]"), "nothing is preselected"
        pg.locator("[data-test=subx-opt]", has_text="0123").click()
        pg.locator("[data-test=subx-opt]", has_text="פורמולת לופ").click()
        assert pg.inner_text("[data-test=subx-go]") == "כן, לבטל 2 מנויים"
        pg.click("[data-test=subx-all]")                                      # select all
        assert pg.inner_text("[data-test=subx-go]") == "כן, לבטל 3 מנויים"
        assert pg.inner_text("[data-test=subx-all]") == "לנקות סימון"
        pg.click("[data-test=subx-go]")
        ok = pg.locator("[data-test=subx-ok]")
        ok.wait_for()
        assert sent == [CID, OTHER["id"], LOOPX["id"]], sent                 # one gated cancel each, in the list's order
        assert "3 מנויים בוטלו" in ok.inner_text(), ok.inner_text()
        assert not pg.locator("#subx-dlg").is_visible()
        assert pg.inner_text("[data-test=subx-btn]") == "לבטל מנוי נוסף"
        assert not errors, errors
        browser.close()


def test_several_one_fails_the_rest_are_cancelled_and_the_failure_is_red(srv):
    base, pwd = srv
    sent = []
    with pw.sync_playwright() as p:
        browser, pg, errors = _login(p, base, pwd, routes=(("**/api/rozela/apiSubCancelPreview", _with([OTHER])),
                                                           ("**/api/rozela/apiSubCancel", _cancel_answers(sent, fail=(OTHER["id"],))), ("**/api/rozela/ticket", _ticket_reads(sent, fail=(OTHER["id"],)))))
        pg.goto(base + YOSSI)
        pg.click("[data-test=subx-btn]")
        pg.locator("[data-test=subx-opt]").nth(1).wait_for()
        pg.click("[data-test=subx-all]")
        pg.click("[data-test=subx-go]")
        pg.locator("[data-test=subx-partial]").wait_for()
        assert "בוטלו 1 מתוך 2" in pg.inner_text("[data-test=subx-partial]")
        assert pg.locator("[data-test=subx-line-ok]", has_text="0123").count() == 1
        fail = pg.locator("#subx-dlg [data-test=subx-fail]")
        assert fail.count() == 1 and "4449" in fail.inner_text() and "המנוי לא בוטל" in fail.inner_text()
        assert pg.locator("[data-test=subx-go]").is_hidden(), "a failure is read, not clicked again"
        assert sent == [CID, OTHER["id"]]
        assert not errors, errors
        browser.close()


def test_english_desk_several_subscriptions(srv):
    base, pwd = srv
    sent = []
    with pw.sync_playwright() as p:
        browser, pg, errors = _login(p, base, pwd, user="agent-en", routes=(("**/api/rozela/apiSubCancelPreview", _with([OTHER])),
                                                                            ("**/api/rozela/apiSubCancel", _cancel_answers(sent)), ("**/api/rozela/ticket", _ticket_reads(sent))))
        pg.goto(base + "/cs/en#/b/rozela/t/t18f2a03")
        pg.click("[data-test=subx-btn]")
        pg.locator("[data-test=subx-opt]").nth(1).wait_for()
        assert "Tick the ones to cancel" in pg.inner_text("[data-test=subx-q]")
        pg.click("[data-test=subx-all]")
        assert pg.inner_text("[data-test=subx-go]") == "Yes, cancel 2 subscriptions"
        pg.click("[data-test=subx-go]")
        pg.locator("[data-test=subx-ok]").wait_for()
        assert "2 subscriptions cancelled" in pg.inner_text("[data-test=subx-ok]")
        assert len(sent) == 2
        assert not errors, errors
        browser.close()
