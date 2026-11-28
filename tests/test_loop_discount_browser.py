"""Loop "💸 הנחת שימור" in a real browser against the mock engine (the owner 2026-11-28, Save Lab: rozela's drafts promise 40% / ₪72 / 30%x3 and the agent
applies it in Loop with one click once the customer agrees). The button sits in the subscription row under the reply (where Loop's pause / postpone
are). The plan is shown in Hebrew, ONE confirmation, only {id, contractId} is sent; verified -> green; unverified -> "check Loop", never a success;
failed -> red; the switch off / a subscription that already has it / no stored offer -> said, and nothing can be sent. 1280 + 390."""
import json
import os
import zlib

import pytest

from browser_server import start
from pw_launch import launch, pw

YOSSI = "/cs#/b/rozela/t/t18f2a03"          # cancel_subscription: a save conversation
RONIT = "/cs#/b/rozela/t/t18f2a02"          # a product question
USERS = (("agent1", ["agent"], ["rozela"], "he"), ("analyst", ["viewer"], ["rozela"], "he"), ("agent-en", ["agent"], ["rozela"], "en"))
SHOTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "screens")
PLANS = ["40% הנחה על ההזמנה הבאה", "30% הנחה על כל אחת מ-3 ההזמנות הבאות", "₪72 הנחה על ההזמנה הבאה", "30% הנחה על ההזמנה הבאה"]


def server(**env):
    sw = {"rozela": dict({"writes": False, "loop": True}, **env.pop("switches", {}))}
    return start(extra_env=dict({"MOCK_SWITCHES": json.dumps(sw)}, **env), users=USERS)


@pytest.fixture()
def srv():
    base, pwd, proc = server()
    yield base, pwd
    proc.terminate()


def login(p, base, pwd, user="agent1", width=1280):
    pg = launch(p).new_page(viewport={"width": width, "height": 900})
    pg.errors, pg.sent = [], []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("request", lambda r: pg.sent.append(json.loads(r.post_data or "{}")) if r.url.endswith("/apiSubDiscount") else None)
    pg.goto(base + "/cs/login")
    pg.fill("input[name=username]", user)
    pg.fill("input[name=password]", pwd)
    pg.click("button[type=submit]")
    pg.wait_for_load_state("networkidle")
    return pg


def open_dialog(pg, base):
    pg.goto(base + YOSSI)
    btn = pg.locator("[data-test=draft-card] [data-test=subdisc-btn]")
    btn.wait_for(timeout=20000)
    btn.click()
    dlg = pg.locator("[data-test=subdisc-dlg]")
    dlg.wait_for()
    pg.wait_for_selector("[data-test=subdisc-dlg] [data-test=subx-loading]", state="detached", timeout=20000)
    return dlg


@pytest.mark.parametrize("width", [1280, 390])
def test_the_plan_one_confirmation_and_a_verified_discount(srv, width):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, width=width)
        dlg = open_dialog(pg, base)
        plan = PLANS[zlib.crc32(b"t18f2a03") % 4]
        assert dlg.locator("[data-test=subdisc-plan-text]").inner_text() == plan
        assert "לפני" not in dlg.locator("[data-test=subdisc-plan]").inner_text() and pg.sent == []          # opening sends nothing
        assert pg.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth && (d => d.scrollWidth <= d.clientWidth + 1)(document.querySelector('#subx-dlg'))")
        dlg.screenshot(path=os.path.join(SHOTS, "72_subdisc_plan_mock_%d.png" % width))
        go = dlg.locator("[data-test=subdisc-go]")
        assert go.is_enabled()
        go.click()
        pg.wait_for_selector("[data-test=tk-subcancel] [data-test=subdisc-ok], #tk-subcancel [data-test=subdisc-ok]", timeout=20000)
        assert len(pg.sent) == 1 and set(pg.sent[0]["args"]) == {"id", "contractId"} and pg.sent[0]["args"]["contractId"].startswith("loop-")
        assert not dlg.is_visible()
        b = pg.locator("[data-test=draft-card] [data-test=subdisc-btn]")
        assert b.is_disabled() and "כבר נוספה הנחת שימור" in pg.locator("[data-test=subdisc-why]").inner_text()      # one per ticket, and it says why
        assert pg.errors == []


@pytest.mark.parametrize("outcome,box,text", [("unverified", "subdisc-unverified", "לא אומת"), ("failed", "subdisc-fail", "ההנחה לא נוספה")])
def test_an_unverified_or_failed_discount_is_never_shown_as_done(outcome, box, text):
    base, pwd, proc = server(MOCK_LOOP_DISCOUNT_OUTCOME=outcome)
    try:
        with pw.sync_playwright() as p:
            pg = login(p, base, pwd)
            dlg = open_dialog(pg, base)
            dlg.locator("[data-test=subdisc-go]").click()
            dlg.locator("[data-test=%s]" % box).wait_for(timeout=20000)
            assert text in dlg.inner_text() and dlg.locator("[data-test=subdisc-ok]").count() == 0
            assert dlg.locator("[data-test=subdisc-go]").is_hidden()                                 # never clicked again on reflex
            assert pg.locator("#tk-subcancel [data-test=subdisc-ok]").count() == 0 and pg.locator("#tk-subcancel [data-test=%s]" % box).count() == 1
            if outcome == "unverified":
                assert "לבדוק ב-Loop" in dlg.inner_text()
                assert pg.locator("[data-test=draft-card] [data-test=subdisc-btn]").is_disabled()
            assert pg.errors == []
    finally:
        proc.terminate()


def test_the_switch_off_says_why_and_nothing_can_be_sent():
    base, pwd, proc = server(switches={"loop_discount": False})
    try:
        with pw.sync_playwright() as p:
            pg = login(p, base, pwd)
            dlg = open_dialog(pg, base)
            assert "הכפתור כבוי" in dlg.locator("[data-test=subdisc-off]").inner_text()
            assert dlg.locator("[data-test=subdisc-go]").is_disabled()
            dlg.locator("[data-test=subdisc-go]").click(force=True)
            pg.wait_for_timeout(500)
            assert pg.sent == [] and pg.errors == []
    finally:
        proc.terminate()


def test_no_offer_on_the_ticket_says_so():
    base, pwd, proc = server(MOCK_NO_SAVE_OFFER="1")
    try:
        with pw.sync_playwright() as p:
            pg = login(p, base, pwd)
            dlg = open_dialog(pg, base)
            assert "לא הציעה ללקוח הנחה" in dlg.locator("[data-test=subdisc-noplan]").inner_text()
            assert dlg.locator("[data-test=subdisc-go]").count() == 0 and pg.sent == []
    finally:
        proc.terminate()


def test_a_subscription_that_already_has_a_save_discount_cannot_be_picked(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd)

        def has(route):
            resp = route.fetch()
            body = resp.json()
            for c in body.get("contracts") or []:
                c["hasSaveDiscount"] = True
            route.fulfill(response=resp, body=json.dumps(body), headers=dict(resp.headers, **{"content-type": "application/json"}))
        pg.route("**/api/rozela/apiSubDiscountPreview", has)
        dlg = open_dialog(pg, base)
        assert "כבר יש במנוי הזה הנחת שימור" in dlg.locator("[data-test=subdisc-has]").inner_text()
        assert dlg.locator("[data-test=subdisc-go]").is_disabled() and pg.sent == []


def test_who_sees_the_button(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd)
        pg.goto(base + RONIT)
        pg.wait_for_selector("[data-test=draft-card]", timeout=20000)
        pg.wait_for_timeout(1000)
        assert pg.locator("[data-test=subdisc-btn]").count() == 0                       # not a save conversation
        v = login(p, base, pwd, "analyst")
        v.goto(base + YOSSI)
        v.wait_for_timeout(4000)
        assert v.locator("[data-test=subdisc-btn]").count() == 0 and v.sent == []      # the viewer: no button
        en = login(p, base, pwd, "agent-en")
        en.goto(base + "/cs/en#/b/rozela/t/t18f2a03")
        en.wait_for_timeout(4000)
        b = en.locator("[data-test=subdisc-btn]")
        if b.count():
            assert "Save discount" in b.first.inner_text()


def test_a_kaching_brand_has_no_loop_discount_button():
    base, pwd, proc = start(users=USERS[:1])           # rozela on Kaching (no Loop switch): the Kaching "ניהול מנוי" add-discount stays the way
    try:
        with pw.sync_playwright() as p:
            pg = login(p, base, pwd)
            pg.goto(base + YOSSI)
            pg.wait_for_selector("[data-test=draft-card]", timeout=20000)
            pg.wait_for_timeout(1500)
            assert pg.locator("[data-test=subdisc-btn]").count() == 0
    finally:
        proc.terminate()
