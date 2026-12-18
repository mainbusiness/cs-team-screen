"""'🤖 תיקון לבוט היום' (2026-12-18) on the managers' board, main tab, in a real browser against the mock engine (MOCK_BOT_REVIEW picks rozela's
record: proposed / zero / none / absent; the other brands answer latest = null). Pinned:
 - where: the main tab of #/dash (no new tab), after the end-of-day messages card and before the live strip;
 - the metric line first (per 100 chats, 14 days, by severity, a trend), up to 3 changes each with a red/green before/after, the proof quotes as
   TEXT (a quote holding markup never becomes an element) with a link that opens the ticket, the "approximate" regression line, questions for Guy;
 - copy puts EXACTLY the record's promptText on the clipboard and says what to do next; "back to the previous version" only shows that version's
   text with its own copy (a read, never a decision);
 - approve asks first, then writes once and the card says who; "not approving" refuses an empty reason (no request) and saves the reason;
 - the viewer sees the card with no button and never sends a write; an agent sees no card;
 - zero changes = a calm line + the metric; no review yet = one line; an engine without the fn = "לא זמין עדיין";
 - 1280 and 390 px: no sideways scroll, no "null" / "undefined" / "{x}" on screen, no page error.
"""
import os
from datetime import datetime, timezone

import pytest

import mock_engine
from browser_server import start
from pw_launch import launch, pw

ALL = ["rozela", "celesta", "apexmen", "selera"]
USERS = (("boss", ["admin", "user-manager"], ALL, "he"), ("mgr", ["user-manager"], ALL, "he"), ("tamir", ["viewer"], ["rozela"], "he"),
         ("agent1", ["agent"], ["rozela"], "he"), ("amit", ["admin"], ["rozela"], "en"))
SHOTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "screens")
JUNK = ("null", "undefined", "NaN", "[object", "{n}", "{v}", "{d}", "{b}", "{e}", "{t}", "{by}", "{a}", "{z}", "{g}")
REC = mock_engine.build_bot_review("rozela", datetime.now(timezone.utc), "proposed")


def _srv(state):
    base, pwd, proc = start(extra_env={"MOCK_BOT_REVIEW": state}, users=USERS)
    return base, pwd, proc


@pytest.fixture(scope="module")
def srv():
    base, pwd, proc = _srv("proposed")
    yield base, pwd
    proc.terminate()


def login(p, base, pwd, user, width=1280):
    br = launch(p)
    ctx = br.new_context(viewport={"width": width, "height": 1000}, permissions=["clipboard-read", "clipboard-write"])
    pg = ctx.new_page()
    pg.errors, pg.decides, pg.reads = [], [], []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("request", lambda r: pg.decides.append(r.post_data or "") if "apiBotReviewDecide" in r.url else
          (pg.reads.append(r.url) if "apiBotReview" in r.url else None))
    pg.goto(base + "/cs/login")
    pg.fill("input[name=username]", user)
    pg.fill("input[name=password]", pwd)
    pg.click("button[type=submit]")
    pg.wait_for_load_state("networkidle")
    return pg


def open_card(pg, base, ready="[data-test=br-brand], [data-test=br-not-yet], [data-test=br-none]"):
    pg.goto(base + "/cs#/dash")
    pg.wait_for_selector(ready, timeout=30000)
    return pg.locator("[data-test=botreview]")


def no_junk(pg, sec):
    txt = sec.inner_text()
    for bad in JUNK:
        assert bad not in txt, (bad, txt[:800])
    assert pg.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
    assert pg.errors == []


@pytest.mark.parametrize("width", [1280, 390])
def test_the_card_on_the_main_tab_with_metric_changes_proofs_and_buttons(srv, width):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "boss", width)
        sec = open_card(pg, base)
        assert pg.locator("[data-test^=dash-tab-]").count() == 3                       # no new tab
        assert pg.evaluate("() => !!document.querySelector('#dash-main [data-test=botreview]')")
        order = pg.evaluate("""() => ['digest', 'botreview', 'dash-live'].map(t => { const el = document.querySelector('#dash-main [data-test=' + t + ']');
            return el ? el.getBoundingClientRect().top + window.scrollY : null; })""")
        assert None not in order and order[0] < order[1] < order[2], order
        blk = sec.locator("[data-test=br-brand][data-brand=rozela]")
        assert blk.count() == 1 and sec.locator("[data-test=br-brand]").count() == 1      # only brands that answered with a record
        head = blk.locator("h3").inner_text()
        assert head.startswith("🤖 תיקון לבוט היום — ") and "Rozela" in head, head
        assert blk.get_attribute("data-status") == "proposed" and blk.locator("[data-test=br-status]").inner_text() == "ממתין לאישור"
        d = REC["latest"]["reviewDate"]
        assert blk.locator("[data-test=br-day]").inner_text() == "סקירה של " + d[8:10] + "/" + d[5:7]
        # the metric line FIRST (before the changes), with severities and a trend
        m = blk.locator("[data-test=br-metric]")
        assert m.inner_text().startswith("טעויות בוט ל-100 שיחות:") and "(14 יום)" in m.inner_text()
        assert blk.locator("[data-test=br-metric-total]").inner_text() == "6.2"
        assert "הבטחה 1.4" in m.inner_text() and "עובדה 2.9" in m.inner_text() and "טון 1.9" in m.inner_text()
        assert blk.locator("[data-test=br-estimated]").inner_text() == "הערכה"
        assert "מגמה: מ-" in m.inner_text() and m.locator("svg.br-spark polyline").count() == 1
        assert pg.evaluate("() => { const b = document.querySelector('[data-test=br-brand]'); const m = b.querySelector('[data-test=br-metric]'),"
                           " c = b.querySelector('[data-test=br-changes]'); return !!(m.compareDocumentPosition(c) & Node.DOCUMENT_POSITION_FOLLOWING); }")
        # up to 3 changes: why in one line, red before / green after, proofs
        ch = blk.locator("[data-test=br-change]")
        assert ch.count() == 3
        assert "הבוט הבטיח תאריך הגעה" in ch.nth(0).locator(".br-why").inner_text()
        # severity 1 (worst) .. 6 (tone) from bot_review.py: the category in words, red for 1-2, amber 3-4, plain 5-6
        assert [ch.nth(i).locator("[data-test=br-sev]").inner_text() for i in range(3)] == ["הבטחה שגויה", "עובדה שגויה", "טון"]
        assert [ch.nth(i).locator("[data-test=br-sev]").get_attribute("class") for i in range(3)] == ["chip bad", "chip br-warn", "chip outline"]
        assert ch.nth(0).locator("[data-test=br-should]").first.inner_text() == "מה היה צריך לענות: המשלוח בדרך, הנה מספר המעקב שלך 💜"
        assert "נבדקו 142 שיחות, 4 ממצאים." in blk.locator("[data-test=br-stats]").inner_text()
        assert ch.nth(0).locator("[data-test=br-before] .br-txt").inner_text() == REC["latest"]["changes"][0]["before"]
        assert ch.nth(0).locator("[data-test=br-after] .br-txt").inner_text() == REC["latest"]["changes"][0]["after"]
        assert "שורה חדשה" in ch.nth(1).locator("[data-test=br-before]").inner_text()           # an added line
        assert "השורה יורדת" in ch.nth(2).locator("[data-test=br-after]").inner_text()          # a removed line
        bg = pg.evaluate("() => ['.br-before', '.br-after'].map(s => getComputedStyle(document.querySelector('[data-test=br-change] ' + s)).backgroundColor)")
        assert bg[0] != bg[1] and "rgba(0, 0, 0, 0)" not in bg, bg
        q = ch.nth(0).locator("[data-test=br-quote]")
        assert q.count() == 2 and q.nth(0).inner_text() == REC["latest"]["changes"][0]["proofs"][0]["quote"]
        assert sec.locator("img").count() == 0                                             # customer text is never markup
        link = ch.nth(0).locator("[data-test=br-proof-link]").first
        assert link.get_attribute("href") == "#/b/rozela/t/t18f2a01"
        assert ch.nth(2).locator("[data-test=br-proof]").count() == 0
        reg = blk.locator("[data-test=br-regression]").inner_text()
        assert "18 מתוך 20" in reg and "4 מתוך 5" in reg and "קירוב: נבדק על מודל מחליף, לא על המודל של דונדי" in reg
        assert "שאלות לגיא" in blk.locator("[data-test=br-questions]").inner_text()
        assert blk.locator("[data-test=br-history]").get_attribute("open") is None          # older versions: closed
        for t in ("br-copy", "br-approve", "br-reject", "br-prev-btn"):
            assert blk.locator("[data-test=%s]" % t).is_visible(), t
        assert blk.locator("[data-test=br-copy]").inner_text() == "📋 העתק את הפרומפט המלא"
        # the buttons are at the top of the card: above the first change
        assert pg.evaluate("() => document.querySelector('[data-test=br-btns]').getBoundingClientRect().top < document.querySelector('[data-test=br-change]').getBoundingClientRect().top")
        no_junk(pg, sec)
        os.makedirs(SHOTS, exist_ok=True)
        sec.screenshot(path=os.path.join(SHOTS, "80_botreview_proposed_%d.png" % width))
        # the link opens the ticket the usual way
        link.click()
        pg.wait_for_function("() => location.hash === '#/b/rozela/t/t18f2a01'")
        assert pg.decides == []


def test_copy_puts_the_exact_prompt_on_the_clipboard_and_the_previous_version_is_read_only(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "boss")
        sec = open_card(pg, base)
        sec.locator("[data-test=br-copy]").click()
        pg.wait_for_selector("[data-test=br-msg]")
        assert pg.evaluate("() => navigator.clipboard.readText()") == REC["latest"]["promptText"]
        msg = sec.locator("[data-test=br-msg]").inner_text()
        assert "הפרומפט המלא הועתק" in msg and str(len(REC["latest"]["promptText"])) in msg and "דונדי" in msg
        sec.locator("[data-test=br-prev-btn]").click()
        pg.wait_for_selector("[data-test=br-prev][data-state=ok]")
        assert sec.locator("[data-test=br-prev-text]").inner_text() == REC["versions"]["6"]["promptText"].rstrip("\n") or \
            pg.evaluate("() => document.querySelector('[data-test=br-prev-text]').textContent") == REC["versions"]["6"]["promptText"]
        assert "גרסה 6" in sec.locator("[data-test=br-prev]").inner_text()
        sec.locator("[data-test=br-prev-copy]").click()
        pg.wait_for_function("() => (document.querySelector('[data-test=br-msg]') || {}).textContent.includes('הגרסה הקודמת הועתקה')")
        assert pg.evaluate("() => navigator.clipboard.readText()") == REC["versions"]["6"]["promptText"]
        assert sec.locator("[data-test=br-prev-btn]").inner_text() == "סגירת הגרסה הקודמת"
        sec.locator("[data-test=br-prev-btn]").click()
        assert sec.locator("[data-test=br-prev]").count() == 0
        assert pg.decides == [] and pg.errors == []
        assert any("apiBotReviewVersion" in u for u in pg.reads)


def test_the_viewer_sees_the_card_without_a_single_button(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "tamir", 390)
        sec = open_card(pg, base)
        assert sec.locator("[data-test=br-change]").count() == 3 and sec.locator("[data-test=br-metric]").count() == 1
        assert sec.locator("button").count() == 0 and sec.locator("[data-test=br-btns]").count() == 0
        no_junk(pg, sec)
        sec.screenshot(path=os.path.join(SHOTS, "81_botreview_viewer_390.png"))
        assert pg.decides == []


def test_an_agent_sees_no_card(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "agent1")
        pg.goto(base + "/cs#/dash")
        pg.wait_for_timeout(1500)
        assert pg.locator("[data-test=botreview]").count() == 0
        assert pg.reads == [] and pg.errors == []


def test_english_board_title(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "amit")
        sec = open_card(pg, base)
        assert sec.locator("h3").first.inner_text().startswith("🤖 Today's bot fix — ")
        assert "Approximate: checked on a stand-in model" in sec.inner_text()
        no_junk(pg, sec)


def test_not_approving_needs_a_reason_then_saves_it(srv):
    """Last on this server: it changes the mock's record to rejected."""
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = login(p, base, pwd, "boss")
        sec = open_card(pg, base)
        sec.locator("[data-test=br-reject]").click()
        dlg = pg.locator("#confirm-dlg")
        dlg.wait_for(state="visible")
        assert "למה לא מאשרת?" in dlg.inner_text()
        dlg.locator("button.danger").click()                               # empty reason
        pg.wait_for_selector("[data-test=br-msg]")
        assert "סיבה קצרה" in sec.locator("[data-test=br-msg]").inner_text()
        assert pg.decides == []
        sec.locator("[data-test=br-reject]").click()
        dlg.wait_for(state="visible")
        dlg.locator("[data-test=br-reason]").fill("הניסוח של המשלוח עוד לא מדויק")
        dlg.locator("button.danger").click()
        pg.wait_for_selector("[data-test=br-decided][data-status=rejected]", timeout=15000)
        assert len(pg.decides) == 1 and '"rejected"' in pg.decides[0] and "הניסוח של המשלוח" in pg.decides[0]
        txt = sec.locator("[data-test=br-decided]").inner_text()
        assert "לא אושר ע״י" in txt and "הניסוח של המשלוח עוד לא מדויק" in txt
        assert sec.locator("[data-test=br-approve]").count() == 0 and sec.locator("[data-test=br-reject]").count() == 0
        assert sec.locator("[data-test=br-copy]").count() == 0                    # a rejected prompt is not offered for pasting
        # after a reload the state comes from the engine, not from the page
        pg.reload()
        pg.wait_for_selector("[data-test=br-decided][data-status=rejected]", timeout=30000)
        assert "boss" in sec.locator("[data-test=br-decided]").inner_text()
        assert pg.errors == []


def test_approve_asks_first_then_writes_once_and_says_who():
    base, pwd, proc = _srv("proposed")
    try:
        with pw.sync_playwright() as p:
            pg = login(p, base, pwd, "mgr")                                    # a pure user-manager is a manager too
            sec = open_card(pg, base)
            sec.locator("[data-test=br-approve]").click()
            dlg = pg.locator("#confirm-dlg")
            dlg.wait_for(state="visible")
            assert "לאשר את גרסה 7?" in dlg.inner_text() and "הודבק ונשמר בדונדי" in dlg.inner_text()
            dlg.locator("button.ghost").click()                                 # cancel = nothing sent
            pg.wait_for_timeout(300)
            assert pg.decides == []
            sec.locator("[data-test=br-approve]").click()
            dlg.wait_for(state="visible")
            dlg.locator("button.primary").click()
            pg.wait_for_selector("[data-test=br-decided][data-status=approved]", timeout=15000)
            assert len(pg.decides) == 1 and '"approved"' in pg.decides[0]
            assert "אושר והודבק ע״י" in sec.locator("[data-test=br-decided]").inner_text()
            assert sec.locator("[data-test=br-approve]").count() == 0 and sec.locator("[data-test=br-copy]").count() == 1
            pg.wait_for_timeout(1500)
            assert len(pg.decides) == 1                                          # never re-sent by itself
            no_junk(pg, sec)
            sec.screenshot(path=os.path.join(SHOTS, "82_botreview_approved_1280.png"))
    finally:
        proc.terminate()


@pytest.mark.parametrize("state,expect", [("zero", "br-calm"), ("none", "br-none"), ("absent", "br-not-yet"), ("alignment", "br-btns")])
def test_quiet_states(state, expect):
    base, pwd, proc = _srv(state)
    try:
        with pw.sync_playwright() as p:
            pg = login(p, base, pwd, "boss", 390)
            sec = open_card(pg, base)
            pg.wait_for_selector("[data-test=botreview] [data-test=%s]" % expect)
            if state == "zero":
                assert sec.locator("[data-test=br-calm]").inner_text() == "אין תיקון היום. הבוט ענה בסדר אתמול."
                assert sec.locator("[data-test=br-metric-total]").inner_text() == "6.2"
                assert sec.locator("[data-test=br-change]").count() == 0 and sec.locator("[data-test=br-btns]").count() == 0
                assert "נבדקו 97 שיחות" in sec.inner_text()
            elif state == "alignment":                                        # the live v1 shape
                assert sec.locator("[data-test=br-kind]").inner_text() == "יישור ראשון של הפרומפט"
                assert "(יום אחד)" in sec.locator("[data-test=br-metric]").inner_text() and sec.locator("[data-test=br-trend]").count() == 0
                assert sec.locator("[data-test=br-prev-btn]").count() == 0                       # prevVersion 0 = there is none
                assert sec.locator("[data-test=br-approve]").count() == 1 and sec.locator("[data-test=br-history]").count() == 0
                no_junk(pg, sec)
                return
            elif state == "none":
                assert sec.locator("[data-test=br-none]").inner_text() == "עוד אין סקירה של הבוט"
            else:
                assert sec.locator("[data-test=br-not-yet]").inner_text() == "לא זמין עדיין"
                assert sec.locator("[data-test=br-err]").count() == 0
            assert sec.locator("button").count() == 0
            no_junk(pg, sec)
            sec.screenshot(path=os.path.join(SHOTS, "83_botreview_%s_390.png" % state))
    finally:
        proc.terminate()
