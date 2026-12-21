"""The end-of-day messages card on the managers' board, main tab (Owner, 2026-12-17; server digest.py — this pins the SCREEN only).
Real browser, mock engines, a seeded digest record for today (the JSON store the app reads through DIGEST_PATH):
 - the card sits on the main tab, after the quality card and before the live strip; the day; "ממתין לאישור של גיא";
 - each agent: the text exactly as written (byte for byte, line breaks kept on screen), RTL for Hebrew / LTR for English, copy, the send
   state; an agent with no text says why (gate problems = "ליהי כותבת בעצמה");
 - every chat behind a message is a link into the ticket, with the customer's first name, the brand, …last4, the kind and personal / shared;
 - the wording rule (DECISIONS 2026-12-04): "בלי תשובה" never appears; the dropped line is visible text, not a tooltip;
 - copy puts the exact text on the clipboard; approve asks first (cancel = nothing sent to the server), then saves and the card says who;
 - only can_approve sees the button (a pure user-manager and the viewer see the card without it; an agent sees nothing and gets 403);
 - before the run: "ההודעות ייבנו היום ב-HH:MM"; 1280 and 390 px with no horizontal overflow; no console errors.
"""
import json
import os
import tempfile
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

import browser_server
from pw_launch import launch, pw  # noqa: F401

ALL = ["rozela", "celesta", "apexmen", "selera", "velora"]
TZ = ZoneInfo("Asia/Jerusalem")
SHOTS = os.environ.get("DIGEST_SHOTS_DIR")
USERS = (("boss", ["admin", "user-manager"], ALL, "he"), ("agent-two", ["user-manager"], ALL, "he"),
         ("viewer1", ["viewer"], ["rozela", "celesta"], "he"), ("agent1", ["agent"], ["rozela"], "he"))

PAULA = "פאולה, היום נשארו אצלך שתי שיחות פתוחות.\nמיכל (…3302) ביקשה לבטל מנוי ב-12:00 והשיחה נסגרה.\n\nחוץ מזה, יום טוב. 30 תשובות זה יפה."
MARK = "Mark, one chat was left today.\nDana (…4821) asked at 11:40 when her order arrives.\n\nPlease answer her first thing tomorrow."
GUY = "היום: 4 שיחות בלי מענה להודעה האחרונה, 3 נציגים.\nפאולה הכי עמוסה."


def today():
    return datetime.now(TZ).date().isoformat()


def record(day):
    t0 = time.time() - 3 * 3600

    def it(brand, tid, kind, first, last4, mode, agents, ask, ago):
        return {"brand": brand, "tid": tid, "kind": kind, "at": t0 - ago, "ask": ask, "first": first, "last4": last4, "ch": "whatsapp",
                "mode": mode, "agents": agents}
    agents = [
        {"user": "paula", "name": "פאולה", "lang": "he", "text": PAULA, "gate": [],
         "items": [it("celesta", "t18f2a06", "closed", "מיכל", "3302", "personal", ["paula"], "תבטל לי את המנוי", 600),
                   it("celesta", "t18f2a07", "promise", "רונית", "7710", "personal", ["paula"], "אני בודקת ואחזור אלייך", 900),
                   it("rozela", "t18f2a08", "open", "יוסי", "1190", "shared", ["paula", "mark"], "מתי זה מגיע?", 300)]},
        {"user": "mark", "name": "Mark", "lang": "en", "text": MARK, "gate": [],
         "items": [it("rozela", "t18f2a03", "open", "Dana", "4821", "personal", ["mark"], "When does my order arrive? Tracking says nothing", 200)]},
        {"user": "lyra", "name": "Lyra", "lang": "en", "text": "", "gate": ["too_long", "names_internal_id"], "items": []},
        {"user": "dana", "name": "דנה", "lang": "he", "text": "", "gate": [], "items": []},
    ]
    msgs = [{"id": "%s:paula" % day, "to_kind": "agent", "to_user": "paula", "text": PAULA, "state": "pending"},
            {"id": "%s:mark" % day, "to_kind": "agent", "to_user": "mark", "text": MARK, "state": "pending"},
            {"id": "%s:guy" % day, "to_kind": "guy", "to_user": "guy", "text": GUY, "state": "pending"}]
    return {"day": day, "status": "built", "built_at": t0, "cutoff": t0 - 600, "window_lo": t0 - 86400, "approval_needed": True,
            "approved_by": "", "approved_at": None, "guy_text": GUY,
            "dropped": {"answered_by_screen_send": 4, "answered_in_conversation": 20, "no_reply_needed": 7, "closed_in_dondy_unverifiable": 3,
                        "snapshot_older_than_close": 1, "screen_send_failed": 1, "status_snoozed": 2},
            "daystats": {"rozela": {"received": 50, "person": 40, "auto": 5, "closed": 30, "filed": 3, "unanswered": 2}},
            "candidates": 45, "found": 4, "agents": agents, "messages": msgs}


DROPPED = ("נבדקו 45 שיחות, נשארו 4. הוצאו: 24 כבר נענו · 7 לא דרשו מענה (כמו ״תודה״) · 4 אי אפשר לאמת · "
           "1 ענו, אבל השליחה בוואטסאפ נכשלה · 2 מסיבה אחרת")


def start():
    d = tempfile.mkdtemp(prefix="cs-digest-")
    path = os.path.join(d, "digest.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({today(): record(today())}, f, ensure_ascii=False)
    base, pwd, proc = browser_server.start(extra_env={"DIGEST_PATH": path, "ACTIVITY_DIR": os.path.join(d, "activity"),
                                                      "QUALITY_PATH": os.path.join(d, "quality.json")}, users=USERS)
    return base, pwd, proc, path


@pytest.fixture()
def server():
    base, pwd, proc, path = start()
    yield base, pwd, path
    proc.terminate()
    proc.wait(timeout=10)


def login(p, base, pwd, user, width=1280, clipboard=False):
    browser = launch(p)
    ctx = browser.new_context(viewport={"width": width, "height": 900}, locale="he-IL", timezone_id="Asia/Jerusalem")
    if clipboard:
        ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=base)
    pg = ctx.new_page()
    errors = []
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(base + "/cs/login")
    pg.fill("input[name=username]", user)
    pg.fill("input[name=password]", pwd)
    pg.click("button[type=submit]")
    pg.wait_for_load_state("networkidle")
    return browser, pg, errors


def open_card(pg, base):
    pg.goto(base + "/cs#/dash/quality/digest")       # 2026-12-21: the card lives in the quality tab, in its own fold (the deep link opens it)
    pg.wait_for_selector("#dash-quality [data-test=fold-digest][open] [data-test=digest] [data-test=digest-state]")


def card_text(pg):
    return pg.inner_text("[data-test=digest]")


def test_card_renders_every_part_at_1280_and_390(server):
    base, pwd, _ = server
    with pw.sync_playwright() as p:
        for width in (1280, 390):
            browser, pg, errors = login(p, base, pwd, "boss", width)
            open_card(pg, base)
            pg.wait_for_selector("[data-test=digest-agents]")
            # where (2026-12-21, the board by topic): the quality tab, after the quality score and the daily check, before the sources
            order = pg.evaluate("""() => Array.from(document.querySelectorAll('#dash-quality > .dz-fold')).map(f => f.dataset.fold)""")
            assert order[:4] == ['q-score', 'q-check', 'digest', 'sources'], order
            assert pg.locator("#dash-quality [data-test=fold-digest] [data-test=digest]").count() == 1 and pg.locator("#dash-main [data-test=digest]").count() == 0
            assert pg.inner_text("[data-test=digest-day]") == today()[8:] + "/" + today()[5:7]
            st = pg.inner_text("[data-test=digest-state]")
            assert "ממתין לאישור של גיא" in st, st
            assert pg.is_visible("[data-test=digest-approve]")
            # each agent's text, exactly as written, with its direction and its line breaks on screen
            got = pg.evaluate("""() => [...document.querySelectorAll('[data-test=digest-agent]')].map(a => { const b = a.querySelector('[data-test=digest-text]');
                return { user: a.dataset.user, text: b ? b.textContent : null, shown: b ? b.innerText : null, dir: b ? b.getAttribute('dir') : null,
                         ws: b ? getComputedStyle(b).whiteSpace : null, lines: b ? Math.round(b.getBoundingClientRect().height / parseFloat(getComputedStyle(b).lineHeight)) : 0,
                         none: (a.querySelector('[data-test=digest-no-text]') || {}).textContent || null, copy: !!a.querySelector('[data-test=digest-copy]'),
                         state: (a.querySelector('[data-test=digest-send-state]') || {}).textContent || null }; })""")
            by = {g["user"]: g for g in got}
            assert [g["user"] for g in got] == ["paula", "mark", "lyra", "dana"]
            assert by["paula"]["text"] == PAULA and by["paula"]["dir"] == "rtl"
            assert by["mark"]["text"] == MARK and by["mark"]["dir"] == "ltr"
            for u in ("paula", "mark"):
                assert by[u]["shown"].count("\n") >= 3, by[u]          # the line breaks (incl. the blank line) are on screen, not collapsed
                assert by[u]["ws"] == "pre-wrap" and by[u]["lines"] >= 4, by[u]
                assert by[u]["copy"] and by[u]["state"] == "ממתין לאישור"
            assert by["lyra"]["none"] == "לא נכתבה הודעה, ליהי כותבת בעצמה" and not by["lyra"]["copy"]
            assert by["dana"]["none"] == "אין הודעה היום" and not by["dana"]["copy"]
            # the chats behind each message: links into the ticket, the words of each kind
            items = pg.evaluate("""() => [...document.querySelectorAll('[data-test=digest-item]')].map(i => ({ user: i.closest('[data-test=digest-agent]').dataset.user,
                href: i.querySelector('a').getAttribute('href'), text: i.querySelector('a').innerText }))""")
            assert len(items) == 4
            hrefs = {i["href"] for i in items}
            assert hrefs == {"#/b/celesta/t/t18f2a06", "#/b/celesta/t/t18f2a07", "#/b/rozela/t/t18f2a08", "#/b/rozela/t/t18f2a03"}
            t = {i["href"]: i["text"] for i in items}
            assert "מיכל" in t["#/b/celesta/t/t18f2a06"] and "…3302" in t["#/b/celesta/t/t18f2a06"]
            assert "נסגרה בלי מענה להודעה האחרונה" in t["#/b/celesta/t/t18f2a06"] and "אישי" in t["#/b/celesta/t/t18f2a06"]
            assert "הבטחנו לחזור ועוד לא חזרנו" in t["#/b/celesta/t/t18f2a07"]
            assert "פתוחה, ההודעה האחרונה בלי מענה" in t["#/b/rozela/t/t18f2a08"] and "משותף למותג" in t["#/b/rozela/t/t18f2a08"]
            assert "Dana" in t["#/b/rozela/t/t18f2a03"] and "…4821" in t["#/b/rozela/t/t18f2a03"]
            txt = card_text(pg)
            assert "בלי תשובה" not in txt                              # DECISIONS 2026-12-04: a label is a claim
            assert GUY.split("\n")[0] in pg.inner_text("[data-test=digest-guy]")
            assert pg.text_content("[data-test=digest-dropped]") == DROPPED
            assert pg.is_visible("[data-test=digest-dropped]")
            assert pg.evaluate("document.querySelectorAll('[data-test=digest] [title]').length") == 0     # nothing hides in a tooltip
            assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), width
            assert pg.evaluate("""() => { const c = document.querySelector('[data-test=digest]').getBoundingClientRect();
                return [...document.querySelectorAll('[data-test=digest] *')].every(e => { const r = e.getBoundingClientRect();
                  return !r.width || (r.left >= c.left - 1 && r.right <= c.right + 1); }); }"""), "something sticks out of the card at %d" % width
            if SHOTS:
                pg.locator("[data-test=digest]").screenshot(path=os.path.join(SHOTS, "digest_%d.png" % width))
            # one link opens the ticket in the screen
            if width == 1280:
                pg.click("[data-test=digest-item-link][href='#/b/rozela/t/t18f2a03']")
                for _ in range(50):
                    if pg.evaluate("location.hash") == "#/b/rozela/t/t18f2a03":
                        break
                    time.sleep(0.1)
                assert pg.evaluate("location.hash") == "#/b/rozela/t/t18f2a03"
                pg.wait_for_selector("#ticket-pane:not([hidden])")
            assert not errors, errors
            browser.close()


def test_copy_puts_the_exact_text_on_the_clipboard(server):
    base, pwd, _ = server
    with pw.sync_playwright() as p:
        browser, pg, errors = login(p, base, pwd, "boss", clipboard=True)
        open_card(pg, base)
        btn = pg.locator("[data-test=digest-agent][data-user=paula] [data-test=digest-copy]")
        btn.click()
        assert pg.evaluate("navigator.clipboard.readText()") == PAULA
        assert btn.inner_text() == "הועתק"
        pg.click("[data-test=digest-agent][data-user=mark] [data-test=digest-copy]")
        assert pg.evaluate("navigator.clipboard.readText()") == MARK
        assert not errors, errors
        browser.close()


def test_approve_asks_first_then_saves_and_only_can_approve_sees_it(server):
    base, pwd, path = server
    with pw.sync_playwright() as p:
        # a pure user-manager and the viewer: the card, no button
        for user in ("agent-two", "viewer1"):
            browser, pg, errors = login(p, base, pwd, user)
            open_card(pg, base)
            pg.wait_for_selector("[data-test=digest-agents]")
            assert "ממתין לאישור של גיא" in pg.inner_text("[data-test=digest-state]")
            assert pg.locator("[data-test=digest-approve]").count() == 0, user
            assert not errors, errors
            browser.close()
        # an agent: nothing, and the API says no
        browser, pg, errors = login(p, base, pwd, "agent1")
        assert pg.evaluate("fetch('/api/dash/digest', {credentials: 'same-origin'}).then(r => r.status)") == 403
        assert pg.locator("[data-test=digest]").count() == 0
        browser.close()
        # the owner / an admin
        browser, pg, errors = login(p, base, pwd, "boss")
        posts = []
        pg.on("request", lambda r: posts.append(r.url) if r.method == "POST" and "/api/dash/digest/approve" in r.url else None)
        open_card(pg, base)
        pg.click("[data-test=digest-approve]")
        pg.wait_for_selector("#confirm-dlg[open]")
        assert "לשלוח את ההודעות של" in pg.inner_text("#confirm-dlg")
        pg.click("#confirm-dlg .btn.ghost")                          # cancel: nothing reaches the server
        pg.wait_for_selector("#confirm-dlg", state="hidden")
        time.sleep(0.3)
        assert posts == []
        with open(path, encoding="utf-8") as f:
            assert json.load(f)[today()]["approved_by"] == ""
        pg.click("[data-test=digest-approve]")
        pg.wait_for_selector("#confirm-dlg[open]")
        pg.click("#confirm-dlg .btn.primary")
        pg.locator("[data-test=digest-state]", has_text="אושר ע״י boss").wait_for()
        assert len(posts) == 1
        assert pg.locator("[data-test=digest-approve]").count() == 0
        assert pg.inner_text("[data-test=digest-agent][data-user=paula] [data-test=digest-send-state]") == "ממתין לשליחה"
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)[today()]
        assert rec["approved_by"] == "boss" and rec["approved_at"]
        assert not errors, errors
        browser.close()


def test_before_the_run_says_when_it_will_be_built(server):
    base, pwd, _ = server
    run_at = time.time() + 2 * 3600
    body = {"ok": True, "day": today(), "can_approve": True, "rec": None,
            "schedule": {"run_at": run_at, "cutoff": run_at - 2100, "day_lo": run_at - 60000, "window_lo": run_at - 86400}}
    with pw.sync_playwright() as p:
        browser, pg, errors = login(p, base, pwd, "boss", 390)
        pg.route("**/api/dash/digest*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(body)))
        open_card(pg, base)
        want = "ההודעות ייבנו היום ב-" + datetime.fromtimestamp(run_at, TZ).strftime("%H:%M")
        assert pg.inner_text("[data-test=digest-state]") == want
        assert pg.locator("[data-test=digest-approve]").count() == 0
        assert pg.locator("[data-test=digest-agents]").count() == 0
        assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        assert not errors, errors
        browser.close()
