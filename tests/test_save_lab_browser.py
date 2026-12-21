"""Save Lab on the managers' board in a real browser against the mock engine (Owner, 2026-11-28: "ושים גם בממשק המנהלים שיהיה לנו בקרה על זה,
לראות את הנתונים של זה"). The card sits in the cancellations area of "נתונים נוספים", right under "why customers cancel". Admin: numbers + controls
(pause / resume behind two clicks, activate behind a dialog that says the offer and its cost). Viewer: the same numbers, no control, no write request.
Agent: nothing. 1280 + 390, no sideways scroll, no "null" / "NaN" / "{x}" on screen, no page error."""
import os

import pytest

from browser_server import open_fold, start
from pw_launch import launch, pw

USERS = (("guy", ["admin"], ["rozela", "celesta", "apexmen", "selera"], "he"), ("tamir", ["viewer"], ["rozela"], "he"),
         ("agent-two", ["agent"], ["rozela", "celesta"], "he"), ("amit", ["admin"], ["rozela"], "en"))
SHOTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "screens")
JUNK = ("null", "undefined", "NaN", "[object", "{n}", "{s}", "{t}", "{b}", "{o}", "{c}", "{p}", "{a}", "{w}", "{m}")


@pytest.fixture(scope="module")
def srv():
    base, pwd, proc = start(extra_env={}, users=USERS)
    yield base, pwd
    proc.terminate()


def login(p, base, pwd, user, width=1280, path="/cs"):
    pg = launch(p).new_page(viewport={"width": width, "height": 1000})
    pg.errors = []
    pg.writes = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("request", lambda r: pg.writes.append(r.url) if "apiSaveLabArm" in r.url else None)
    pg.goto(base + path + "/login")
    pg.fill("input[name=username]", user)
    pg.fill("input[name=password]", pwd)
    pg.click("button[type=submit]")
    pg.wait_for_load_state("networkidle")
    return pg


def open_lab(pg, base, path="/cs"):
    pg.goto(base + path + "#/dash/subs/sl")
    pg.wait_for_selector("[data-test=sl-arms]", timeout=30000)
    return pg.locator("[data-test=sl]")


def arm_row(pg, arm):
    return pg.locator("[data-test=sl-arm-row][data-arm=%s]" % arm)


def res_row(pg, seg, arm):
    return pg.locator("[data-test=sl-seg][data-seg='%s'] [data-test=sl-res][data-arm=%s]" % (seg, arm))


def no_overflow(pg):
    assert pg.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
    assert pg.evaluate("() => Array.from(document.querySelectorAll('[data-test=sl] .table-wrap')).every(w => w.scrollWidth <= w.clientWidth + 1)")


@pytest.mark.parametrize("width", [1280, 390])
def test_admin_sees_the_lab_in_the_cancellations_area_with_its_numbers(srv, width):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "guy", width)
        sec = open_lab(pg, base)
        txt = sec.inner_text()
        for bad in JUNK:
            assert bad not in txt, (bad, txt[:600])
        # placement (2026-12-21): the "ביטולים, מנויים והזמנות" tab, the section right after "why customers cancel", not a tab of its own
        assert pg.evaluate("() => { const cr = document.querySelector('[data-test=fold-cr]'), sl = document.querySelector('[data-test=fold-sl]');"
                           " return !!cr && cr.nextElementSibling === sl && !!sl.querySelector('[data-test=sl]') && !!sl.closest('[data-test=dash-pane-subs]'); }")
        assert pg.locator("[data-test^=dash-tab-]").count() == 4
        # the switch of every brand with a lab (selera has no subscriptions: not listed)
        sw = {s.get_attribute("data-brand"): s.get_attribute("data-on") for s in pg.locator("[data-test=sl-switch]").all()}
        assert sw == {"rozela": "true", "celesta": "false", "apexmen": "true"}
        assert "עודכן" in pg.locator("[data-test=sl-switch][data-brand=rozela]").inner_text()
        # the arms once: status, one control each, the reason a proposed offer cannot run
        assert arm_row(pg, "o_p40").locator("[data-test=sl-status]").inner_text() == "רץ"
        assert arm_row(pg, "o_p40").locator("[data-test=sl-act]").inner_text() == "⏸ להשהות"
        assert arm_row(pg, "o_control").locator("[data-test=sl-act]").count() == 0            # the default is not paused (the engine refuses it)
        assert arm_row(pg, "o_p35").locator("[data-test=sl-act]").inner_text() == "✅ להפעיל"
        assert arm_row(pg, "o_p30x3").locator("[data-test=sl-act]").is_disabled()                 # blocked by code: shown, never clickable
        assert "אין עדיין דרך לתת הנחה על כמה הזמנות" in arm_row(pg, "o_p30x3").locator("[data-test=sl-blocked]").inner_text()
        assert arm_row(pg, "w_short").locator("[data-test=sl-act]").inner_text() == "▶ להמשיך"
        assert pg.locator("[data-test=sl-arm-row]").count() == len(set(a.get_attribute("data-arm") for a in pg.locator("[data-test=sl-arm-row]").all()))   # each arm once
        assert arm_row(pg, "w_ask").count() == 0 and "שאלה לפני ההצעה" in pg.locator("[data-test=sl-attic]").text_content()   # retired: the collapsed line only (closed: text_content, not innerText)
        assert not pg.locator("[data-test=sl-attic]").evaluate("e => e.open")
        # results per segment: only arms that ran there; the leader marked; thin data says "מעט מדי"
        r = res_row(pg, "calm|not_aware", "o_p40")
        assert r.locator("[data-test=sl-lead]").count() == 1 and "sl-lead" in r.get_attribute("class")
        assert r.locator("[data-test=sl-rate]").inner_text() == "44.3%" and r.locator("[data-test=sl-best]").inner_text() == "88%"
        assert r.locator("[data-test=sl-net]").inner_text() == "₪27.9" and r.locator("[data-test=sl-weight]").inner_text() == "55%"
        assert r.locator("[data-test=sl-over]").inner_text() == "3" and r.locator("[data-test=sl-n]").inner_text() == "79"
        assert res_row(pg, "calm|not_aware", "o_p35").count() == 0                              # proposed: in the list above, not in the results
        assert res_row(pg, "calm|not_aware", "w_c1128a1b2").locator("[data-test=sl-rate]").inner_text() == "מעט מדי"
        assert res_row(pg, "annoyed", "o_p40").locator("[data-test=sl-rate]").inner_text() == "מעט מדי"
        assert res_row(pg, "annoyed", "o_p40").locator("[data-test=sl-best]").inner_text() == "—"
        assert pg.locator("[data-test=sl-seg][data-seg=annoyed] [data-test=sl-lead]").count() == 0   # nobody leads on thin data
        assert pg.locator("[data-test=sl-seg][data-seg='calm|no_results'] [data-test=sl-lead]").count() == 0   # 53% vs 47% is not a winner
        assert res_row(pg, "calm|not_aware", "w_gain").locator("[data-test=sl-lead]").count() == 0             # 66%: ahead, not clearly
        assert "עוד אין פניות:" in pg.locator("[data-test=sl-empty-segs]").inner_text()
        assert "calm|" not in txt and "W48" not in txt and "2026-11-28" not in txt                              # machine words never on screen
        assert "אתגר 28.11 (רגוע · לא ידע שזה מנוי)" in arm_row(pg, "w_c1128a1b2").inner_text()
        # this week's verdicts + today's new wording
        wk = pg.locator("[data-test=sl-week]").inner_text()
        assert "שבוע 48" in wk and "40% על ההזמנה הבאה (רגוע · לא ידע שזה מנוי)" in pg.locator("[data-test=sl-promoted]").inner_text()
        assert "שאלה לפני ההצעה" in pg.locator("[data-test=sl-retired]").inner_text()
        assert "לפתוח במשפט אחד שמסביר מה הלקוח מקבל במנוי" in pg.locator("[data-test=sl-ch-text]").inner_text()
        no_overflow(pg)
        if width < 600:   # a phone: every row is a card, the labels come from data-l
            assert pg.locator("[data-test=sl] thead").first.evaluate("e => getComputedStyle(e).display") == "none"
        os.makedirs(SHOTS, exist_ok=True)
        sec.screenshot(path=os.path.join(SHOTS, "60_savelab_admin_%d.png" % width))
        assert pg.errors == []


def test_another_brand_the_switch_off_and_a_loop_brand(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "guy")
        open_lab(pg, base)
        pg.select_option("[data-test=sl-brand-sel]", "celesta")
        assert "המעבדה כבויה" in pg.locator("[data-test=sl-off-note]").inner_text()
        pg.select_option("[data-test=sl-brand-sel]", "apexmen")
        assert pg.locator("[data-test=sl-loop-note]").count() == 0                              # 2026-11-28: Loop discounts execute now - the old note is gone
        assert "מתג ההנחות של Loop כבוי" in arm_row(pg, "o_p40").locator("[data-test=sl-blocked]").inner_text()
        assert arm_row(pg, "o_p40").locator("[data-test=sl-act]").is_disabled()
        assert pg.locator("[data-test=sl-ch-none]").inner_text() == "היום לא נכנס ניסוח חדש."   # a skipped challenger is one line, not its English reason
        assert pg.locator("[data-test=sl-seg]").count() == 0
        assert pg.errors == []


def test_the_viewer_reads_everything_and_has_no_control(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "tamir")
        sec = open_lab(pg, base)
        assert "צפייה בלבד" in sec.inner_text()
        assert res_row(pg, "calm|not_aware", "o_p40").locator("[data-test=sl-rate]").inner_text() == "44.3%"
        assert pg.locator("[data-test=sl-act]").count() == 0 and sec.locator("button").count() == 0
        assert sec.locator("th", has_text="פעולה").count() == 0
        pg.wait_for_timeout(500)
        assert pg.writes == []
        no_overflow(pg)
        pg.set_viewport_size({"width": 390, "height": 1000})
        no_overflow(pg)
        sec.screenshot(path=os.path.join(SHOTS, "61_savelab_viewer_390.png"))
        assert pg.errors == []


def test_an_agent_never_sees_it(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "agent-two")
        pg.goto(base + "/cs#/dash/subs/sl")
        pg.wait_for_timeout(2500)
        assert pg.locator("[data-test=sl]").count() == 0


def test_english_desk(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "amit", 1280, "/cs/en")
        sec = open_lab(pg, base, "/cs/en")
        t = sec.text_content()                                     # the card's own heading is hidden under the fold's row (2026-12-21)
        assert "Save Lab" in t and "What is being tested" in t and "too few" in t
        for bad in JUNK:
            assert bad not in t, bad
        assert pg.errors == []


def test_admin_pauses_and_resumes_with_two_clicks(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "guy")
        open_lab(pg, base)
        btn = arm_row(pg, "w_gain").locator("[data-test=sl-act]")
        btn.click()
        assert btn.inner_text() == "ללחוץ שוב להשהות" and pg.writes == []                   # one click is not a pause
        pg.wait_for_timeout(600)
        btn.click()
        pg.wait_for_function("() => { const r = document.querySelector('[data-test=sl-arm-row][data-arm=w_gain]'); return r && r.getAttribute('data-status') === 'paused'; }", timeout=15000)
        assert len(pg.writes) == 1
        assert "הושהה ✓" in arm_row(pg, "w_gain").inner_text()
        assert res_row(pg, "calm|not_aware", "w_gain").locator("text=מושהה").count() == 1       # every segment's copy follows the arm
        pg.wait_for_timeout(4000)                                                                # the re-read after the write lands (busy -> fresh)
        assert arm_row(pg, "w_gain").get_attribute("data-status") == "paused"                    # never flips back to the pre-write copy
        b2 = arm_row(pg, "w_gain").locator("[data-test=sl-act]")
        b2.click(); pg.wait_for_timeout(600); b2.click()
        pg.wait_for_function("() => { const r = document.querySelector('[data-test=sl-arm-row][data-arm=w_gain]'); return r && r.getAttribute('data-status') === 'live'; }", timeout=15000)
        assert len(pg.writes) == 2 and pg.errors == []


def test_activate_says_the_offer_and_its_cost_and_cancel_sends_nothing(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "guy")
        open_lab(pg, base)
        arm_row(pg, "o_p35").locator("[data-test=sl-act]").click()
        dlg = pg.locator("#confirm-dlg")
        dlg.wait_for(state="visible")
        t = dlg.inner_text()
        assert "להפעיל את ההצעה?" in t and "35% על ההזמנה הבאה · עולה בערך ₪56 ללקוח שנשאר" in t       # price_ils 160.65 (rozela live) x 35% = 56.2
        dlg.screenshot(path=os.path.join(SHOTS, "62_savelab_activate_dialog.png"))
        dlg.locator("button", has_text="חזרה").click()
        pg.wait_for_timeout(500)
        assert pg.writes == [] and arm_row(pg, "o_p35").get_attribute("data-status") == "proposed"
        arm_row(pg, "o_p35").locator("[data-test=sl-act]").click()
        dlg.wait_for(state="visible")
        dlg.locator("button", has_text="להפעיל").click()
        pg.wait_for_function("() => { const r = document.querySelector('[data-test=sl-arm-row][data-arm=o_p35]'); return r && r.getAttribute('data-status') === 'live'; }", timeout=15000)
        assert len(pg.writes) == 1 and "הופעל ✓" in arm_row(pg, "o_p35").inner_text()
        assert arm_row(pg, "o_p35").locator("[data-test=sl-act]").inner_text() == "⏸ להשהות"
        assert pg.errors == []


def test_an_engine_without_the_lab_says_so_and_the_rest_of_the_board_stands():
    base, pwd, proc = start(extra_env={"MOCK_SAVE_LAB": "absent"}, users=USERS[:1])
    try:
        with pw.sync_playwright() as p:
            pg = login(p, base, pwd, "guy")
            pg.goto(base + "/cs#/dash/subs/sl")
            pg.wait_for_selector("[data-test=sl-unavailable]", timeout=30000)
            assert "עוד לא זמין במנוע של:" in pg.locator("[data-test=sl-unavailable]").inner_text()
            open_fold(pg, "cr")                                   # 2026-12-21: "why they cancel" is its own (folded) section
            pg.wait_for_selector("[data-test=cr-table]", timeout=30000)
            assert pg.errors == []
    finally:
        proc.terminate()


def test_with_no_tickets_anywhere_the_brand_that_is_on_and_has_arms_opens_first(srv):
    """Live 2026-11-28: every brand had 0 lab tickets; the JSON keys come sorted, so an empty brand (apexmen) opened first and the card showed nothing."""
    import json
    base, pwd = srv
    seg = lambda arms: [{"key": "calm|expensive", "temper": "calm", "reason": "expensive", "n_open": 0, "offer_arms": [], "word_arms": arms}]
    arm = {"id": "w_empathy", "label_he": "אמפתיה אחת", "kind": "word", "spec": {"instruction_he": "x"}, "status": "live", "weight": 0.33, "n": 0, "n_ripe14": 0,
           "kept": 0, "paused": 0, "lost": 0, "stuck": 0, "save_rate": None, "net_value_ils": None, "p_best": 0.33, "override_n": 0, "since": "2026-11-28"}
    lab = lambda on, arms: {"state": "ok", "busy": False, "error": None, "stale": False, "data": {"ver": 1 if on else 0, "on": on, "switch": on, "loop": True,
                            "updated_at": "", "price_ils": None, "segments": seg(arms), "weekly": [], "challengers_today": []}}
    body = json.dumps({"ok": True, "at": 0, "busy": False, "thin_n": 30, "can_control": True,
                       "brands": {"apexmen": lab(False, []), "celesta": lab(False, []), "rozela": lab(True, [arm])}})
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "guy")
        pg.route("**/api/dash/save-lab*", lambda r: r.fulfill(status=200, content_type="application/json", body=body))
        open_lab(pg, base)
        assert pg.locator("[data-test=sl-brand]").get_attribute("data-brand") == "rozela"
        assert pg.errors == []
