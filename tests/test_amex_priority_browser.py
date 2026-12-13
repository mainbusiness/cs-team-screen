"""Owner, 2026-12-14: "שהכרטיסי אשראי של אמריקן אקספרס פלוס אנשים שהם מאיימים בהכחשה או לפנות לבנק יהיו למעלה ... אחרי זה בעדיפות עליונה ... המילים הכי גדולות
שאנשים עושים לפני שהם מכחישים ... שתסמן להם את זה". Real browser against the mock engine; the engine fields amex / risk_sig / dispute_at are put on the rows by the
test. Queue: Amex + a threat first, then the 72-hour dispute clock, then every Amex customer, then the risk words, then the rest. Chips: a blue Amex chip, and the
risk chip names the words."""
import json
import time
from datetime import datetime, timezone

from test_resilience_browser import page, server  # noqa: F401
from pw_launch import pw  # noqa: F401


def iso(hours_ago):
    return datetime.fromtimestamp(time.time() - hours_ago * 3600, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _route(pg, marks):
    def boot(route, req):
        r = route.fetch()
        j = r.json()
        for t in j.get("tickets") or []:
            m = marks.get(t.get("id"))
            if m:
                t.update(m)
        route.fulfill(response=r, body=json.dumps(j))
    pg.route("**/api/rozela/list**", boot)


def _ids(pg):
    return pg.evaluate("() => [...document.querySelectorAll('#list-pane > a.row')].map(a => a.dataset.id)")


def test_queue_order_and_chips(page):
    pg, base = page
    pg.goto(base + "/cs#/b/rozela")
    pg.wait_for_selector("#list-pane > a.row")
    ids = _ids(pg)
    assert len(ids) >= 6, ids
    plain, words, amex, disp, amex_threat = ids[0], ids[1], ids[2], ids[3], ids[-1]
    _route(pg, {
        words: {"risk_sig": "renewal_not_ordered,card_blocked"},
        amex: {"amex": 1},
        disp: {"dispute_at": iso(10)},
        amex_threat: {"amex": 1, "dispute_at": iso(5)},
    })
    pg.reload()
    pg.wait_for_selector("[data-test=amex-chip]")
    got = _ids(pg)
    assert got[:4] == [amex_threat, disp, amex, words], got[:6]
    assert plain in got[4:]
    a = pg.locator("#list-pane > a.row[data-id=%s] [data-test=amex-chip]" % amex)
    assert "אמקס — לטפל ראשון" in a.inner_text()
    w = pg.locator("#list-pane > a.row[data-id=%s] [data-test=risk-chip]" % words)
    txt = w.inner_text()
    assert "סיכון הכחשה: ״לא הזמנתי״ על חיוב חוזר · חסם / ביטל את הכרטיס" == txt, txt
    assert pg.locator("#list-pane > a.row[data-id=%s] [data-test=amex-chip]" % plain).count() == 0
    assert pg.locator("#list-pane > a.row[data-id=%s] [data-test=risk-chip]" % plain).count() == 0
    for bad in ("undefined", "null", "{w}", "rsig_"):
        assert bad not in pg.locator("#list-pane").inner_text()
