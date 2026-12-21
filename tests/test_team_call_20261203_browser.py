"""The three things the owner approved from the CS team call of 03.12.2026, in a real browser, at 1280 and 390.

1. every message of ours says WHO sent it (agent / auto-reply / template), and a message written outside the system says nothing;
2. the cancellations card shows the per-provider split (Kaching / Loop / Reign) - the number Lihi reads;
3. "closed with NO reply" is its own loud number with an openable list, apart from the grey "needed no answer".

⛔ Nothing here clicks a real write button: the ticket is only opened and read.
"""
import json
import os
import shutil
import tempfile

import pytest

from browser_server import start
from pw_launch import launch, pw

USERS = (("agent1", ["agent"], ["rozela"], "he"), ("admin1", ["admin"], ["rozela", "celesta", "apexmen"], "he"),
         ("agent-en", ["agent"], ["rozela"], "en"))
YOSSI = "/cs#/b/rozela/t/t18f2a03"        # an agent wrote the reply: by = lyra
TAL = "/cs#/b/rozela/t/t18f2c01"          # the auto-reply answered
ROI = "/cs#/b/rozela/t/t18f2c03"          # answered outside the system: no author on record
SHOTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "screens")
# the quality reminder is a modal the server turns on by the hour; it tests nothing here
_NO_QREMIND = "(() => { const g = Storage.prototype.getItem; Storage.prototype.getItem = function (k) { return String(k).indexOf('cs-quality-later-') === 0 ? String(Date.now() + 864e5) : g.call(this, k); }; })();"


def _server(**env):
    """Its OWN cache dir: CACHE_BASE defaults to a path shared by every run, and a dayStats copy written there by an older
    build has no `filed` - the card would then be judged on a stale copy instead of on this build (seen while writing this)."""
    cache = tempfile.mkdtemp(prefix="cs-teamcall-cache-")
    base, pwd, proc = start(extra_env=dict({"MOCK_SWITCHES": json.dumps({"rozela": {"writes": False}}), "CACHE_BASE": cache}, **env),
                            users=USERS)
    return base, pwd, proc, cache


@pytest.fixture()
def srv():
    base, pwd, proc, cache = _server()
    yield base, pwd
    proc.terminate()
    shutil.rmtree(cache, ignore_errors=True)


def _page(p, base, pwd, user="agent1", width=1280):
    ctx = launch(p).new_context(viewport={"width": width, "height": 900})
    ctx.add_init_script(_NO_QREMIND)
    pg = ctx.new_page()
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.goto(base + "/cs/login")
    pg.fill("input[name=username]", user)
    pg.fill("input[name=password]", pwd)
    pg.click("button[type=submit]")
    pg.wait_for_load_state("networkidle")
    return pg


def _no_overflow(pg):
    assert pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") == 0


def _chips(pg):
    pg.wait_for_selector("[data-test=msg-files], .conv .msg", timeout=20000)
    return pg.evaluate("""() => Array.from(document.querySelectorAll('.conv .msg')).map(function (m) {
      const c = m.querySelector('[data-test=msg-by]');
      return { who: m.className, kind: c ? c.getAttribute('data-kind') : null, text: c ? c.textContent : null };
    })""")


# ---------- 1. who wrote each message ----------

@pytest.mark.parametrize("width", [1280, 390])
def test_every_message_of_ours_says_who_sent_it(srv, width):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = _page(p, base, pwd, width=width)
        pg.goto(base + YOSSI)
        rows = _chips(pg)
        ours = [r for r in rows if " us" in r["who"] or r["who"].endswith("us")]
        assert ours and ours[0]["kind"] == "agent" and "lyra" in ours[0]["text"] and "✍️" in ours[0]["text"]
        assert all(r["kind"] is None for r in rows if "customer" in r["who"])      # never on a customer's message
        _no_overflow(pg)
        pg.screenshot(path=os.path.join(SHOTS, "msgby-%d.png" % width), full_page=True)

        pg.goto(base + TAL)                                                        # the auto-reply: the robot, with no agent's name
        auto = [r for r in _chips(pg) if r["kind"]]
        assert auto and auto[0]["kind"] == "auto" and "🤖" in auto[0]["text"]
        assert "auto-reply" not in auto[0]["text"]                                 # a machine account is not a person's name

        pg.goto(base + ROI)                                                        # answered in Gmail directly: no record of an author
        assert [r for r in _chips(pg) if r["kind"]] == []
        assert pg.errors == []


def test_the_chip_is_not_in_the_draft_and_not_in_what_gets_sent(srv):
    """⛔ The hard one. The editor's text and the body of the POST that leaves the browser must hold no chip, no emoji, no name."""
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = _page(p, base, pwd)
        posts = []
        pg.on("request", lambda r: posts.append((r.url, r.post_data or "")) if r.method == "POST" else None)
        pg.goto(base + YOSSI)
        _chips(pg)                                                                  # the chip is on screen
        ta = pg.locator("[data-test=draft-card] textarea").first
        ta.wait_for(timeout=20000)
        draft = ta.input_value()
        for leak in ("✍️", "🤖", "📋", "lyra", "by_auto", "byKind"):
            assert leak not in draft, leak
        pg.wait_for_timeout(300)
        body = "\n".join(d for u, d in posts if "/api/" in u)
        for leak in ("✍️", "🤖", "📋", '"byKind"'):
            assert leak not in body, leak
        # and the message body on screen is exactly the engine's text: the chip lives in .meta, never inside .mbody
        assert pg.evaluate("Array.from(document.querySelectorAll('.conv .msg .mbody')).some(function (b) { return b.textContent.indexOf('\\u270d') >= 0; })") is False
        assert pg.errors == []


def test_the_english_desk_says_it_in_english(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = _page(p, base, pwd, user="agent-en")
        pg.goto(base + "/cs/en#/b/rozela/t/t18f2c01")
        auto = [r for r in _chips(pg) if r["kind"]]
        assert auto and "Auto-reply" in auto[0]["text"]
        assert pg.errors == []


# ---------- 2 + 3. the managers' board ----------

def _dash(pg, base, marker, route=""):
    """dayStats lands in the background, and the first dash read is what starts it. reload() - NOT goto() - because a goto to
    the same URL with only a hash is a same-document navigation and refetches nothing (that is why this first read as green)."""
    pg.goto(base + "/cs#/dash" + route)                 # 2026-12-21: the board is by topic; route = /<tab>/<section to open>
    for _ in range(40):
        pg.wait_for_selector("[data-test=dash-brand]", state="attached", timeout=20000)
        if pg.locator(marker).count():
            return
        pg.wait_for_timeout(400)
        pg.reload()
    raise AssertionError("never appeared: " + marker)


@pytest.mark.parametrize("width", [1280, 390])
def test_the_cancellations_card_splits_the_day_by_provider(srv, width):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = _page(p, base, pwd, user="admin1", width=width)
        _dash(pg, base, "[data-test=cx-prov]", "/subs/cx")
        got = {}
        for k in ("kaching", "loop", "reign"):
            got[k] = pg.inner_text("[data-test=cx-prov-%s] .v" % k)
            assert pg.inner_text("[data-test=cx-prov-%s] .l" % k).strip(), k         # every provider is labelled in Hebrew
        assert any(v.isdigit() and int(v) > 0 for v in got.values()), got            # Loop brands are no longer a silent zero
        assert int(got["loop"]) > 0, got                                            # celesta + rozela run on Loop
        assert pg.text_content("[data-test=cx-prov-src]").strip()                    # where the number comes from, in words (behind ⓘ)
        _no_overflow(pg)
        pg.screenshot(path=os.path.join(SHOTS, "cxprov-%d.png" % width), full_page=True)
        assert pg.errors == []


@pytest.mark.parametrize("width", [1280, 390])
def test_closed_with_no_reply_is_loud_and_separate_from_needed_no_answer(srv, width):
    base, pwd = srv
    with pw.sync_playwright() as p:
        pg = _page(p, base, pwd, user="admin1", width=width)
        _dash(pg, base, "[data-test=service-filed]", "/main/service")
        closed, filed = pg.locator("[data-test=service-closed]"), pg.locator("[data-test=service-filed]")
        # ⛔ the CS team read the first wording ("נסגרו בלי תשובה") as "the customer never got an answer", which is FALSE:
        # the conversation was answered, the customer's LAST message was not. The label must say which (2026-12-04).
        assert "נסגרו בלי מענה להודעה האחרונה של הלקוח" in closed.inner_text()
        assert "בלי תשובה" not in closed.inner_text(), closed.inner_text()
        assert "לא דרשו מענה" in filed.inner_text() and "תודה" in filed.inner_text()
        note = pg.inner_text("[data-test=service-closed-note]")
        assert "כן ענינו ללקוח" in note and "ההודעה האחרונה" in note and "תודה" in note
        assert "bad" in (closed.get_attribute("class") or ""), closed.get_attribute("class")      # the serious one is loud
        assert "bad" not in (filed.get_attribute("class") or "")                                  # the legitimate one never is
        assert int(closed.locator(".v").inner_text()) > 0
        assert pg.text_content("[data-test=service-filed-note]").strip()               # behind ⓘ since 2026-12-21
        # the list behind the number: a link into the ticket, and WHO held it
        det = pg.locator("[data-test=service-closed-list]").first
        det.wait_for(timeout=20000)
        det.locator("summary").click()
        link = det.locator("[data-test=service-ticket]").first
        assert "lyra" in link.inner_text()
        _no_overflow(pg)
        pg.screenshot(path=os.path.join(SHOTS, "svclosed-%d.png" % width), full_page=True)
        link.click()
        pg.wait_for_function("location.hash.indexOf('#/b/') === 0")
        pg.wait_for_selector(".ticket-pane, #ticket-pane")
        assert pg.errors == []


def test_an_engine_without_the_new_fields_breaks_nothing():
    """MOCK_CANCEL_NO_PROVIDER=1 is the engine from before the fix: no provider strip, and the rest of the card is intact."""
    base, pwd, proc, cache = _server(MOCK_CANCEL_NO_PROVIDER="1")
    try:
        with pw.sync_playwright() as p:
            pg = _page(p, base, pwd, user="admin1")
            _dash(pg, base, "[data-test=cx-subs_team]")
            assert pg.locator("[data-test=cx-prov]").count() == 0                   # nothing, rather than three zeros
            assert pg.locator("[data-test=cx-prov-title]").count() == 0
            assert int(pg.inner_text("[data-test=cx-subs_team] .v") or 0) >= 0       # the card itself still works
            assert pg.locator("[data-test=service]").count() == 1
            assert pg.errors == []
    finally:
        proc.terminate()
        shutil.rmtree(cache, ignore_errors=True)
