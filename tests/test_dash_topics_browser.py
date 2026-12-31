"""Owner, 2026-12-21 — the managers' board by topic: "מחולק לפי נושאים... פחות טקסט... collapsible... רשימות ארוכות... שעות העבודה של
הנציגים צריכות להיות למעלה — כמה הם עבדו, בפשטות". Real browser, mock engines, a pre-written activity log (the quality test's log):
 - the main tab opens with the work hours: one row per agent (name, bar, hours), longest first; the details (agents table, heat map) are
   folded under it and closed until opened; 7 days relabels the section;
 - every secondary section is a fold that is closed by default and shows ONE number on its closed row; the choice is remembered
   across a reload (localStorage); a deep link #/dash/<tab>/<section> opens that section; the old #/dash/more lands on the subs tab;
 - long lists show their first rows + "הצג הכל (N)": the cancellations' 14 days show 7, all 14 after the click, and the choice survives
   the section's own repaint;
 - tabs by role: a user-manager (no admin) has no cancellations tab; English labels;
 - every tab with every section open: no sideways scroll at 390, no console error.
"""
import re

import pytest

import browser_server
from browser_server import open_fold
from pw_launch import launch, pw  # noqa: F401
from test_quality_browser import ALL, login, no_overflow, write_log  # noqa: F401
import os
import tempfile


def start():
    d = tempfile.mkdtemp(prefix="cs-dashtopics-")
    write_log(os.path.join(d, "activity"))
    return browser_server.start(extra_env={"ACTIVITY_DIR": os.path.join(d, "activity"), "QUALITY_PATH": os.path.join(d, "quality.json"),
                                           "QUALITY_REMIND_HOUR": "24"},
                                users=(("agent-two", ["admin", "user-manager"], ALL, "he"), ("mgr", ["user-manager"], ALL, "he"),
                                       ("boss", ["admin", "user-manager"], ALL, "en"),
                                       ("agent1", ["agent"], ["rozela"], "he"), ("agent2", ["agent"], ["celesta"], "he")))


@pytest.fixture(scope="module")
def server():
    base, pwd, proc = start()
    yield base, pwd
    proc.terminate()
    proc.wait(timeout=10)


def fold_open(pg, k):
    return pg.evaluate("k => { const f = document.querySelector('[data-test=fold-' + k + ']'); return f ? f.open : null; }", k)


def test_work_hours_first_one_row_per_agent(server):
    base, pwd = server
    with pw.sync_playwright() as p:
        browser, pg, errors = login(p, base, pwd, "agent-two", 1280)
        pg.goto(base + "/cs#/dash")
        pg.wait_for_selector("[data-test=dash-pane-main] [data-test=hours-agent]", timeout=30000)
        assert pg.evaluate("() => document.querySelector('#dash-main > .dz-fold').dataset.fold") == "hours"
        assert fold_open(pg, "hours") is True
        rows = pg.locator("[data-test=hours-agent]")
        users = [rows.nth(i).get_attribute("data-user") for i in range(rows.count())]
        assert users == ["agent1", "agent2"], users                       # agent1 worked longer (first..last action) than agent2
        vals = [v.strip() for v in pg.locator("[data-test=hours-v]").all_inner_texts()]
        assert all(v and v != "—" for v in vals), vals
        # one row per agent and nothing else in it: no replies / AHT / shift columns on the simple view
        assert pg.locator("[data-test=fold-hours] > .dz-body > #dash-hours [data-test=ag-shift]").count() == 0
        assert "2 נציגים" in pg.inner_text("[data-test=fold-hours] > summary [data-test=fold-num]")
        # the details are folded under it, closed until opened
        assert fold_open(pg, "work-detail") is False
        assert not pg.locator("[data-test=dash-agents]").is_visible()
        open_fold(pg, "work-detail")
        pg.wait_for_selector("[data-test=dash-agents]", state="visible")
        pg.wait_for_selector("[data-test=heat-who], .heat-card", state="visible")
        # 7 days: the section says so, the rows count days
        pg.click("[data-test=range-7]")
        pg.wait_for_selector("[data-test=hours-agent] .hr-days")
        assert "7 ימים" in pg.inner_text("[data-test=fold-hours] > summary .dz-title")
        assert not errors, errors
        browser.close()


def test_folds_are_closed_with_a_number_and_remembered(server):
    base, pwd = server
    with pw.sync_playwright() as p:
        browser, pg, errors = login(p, base, pwd, "agent-two", 390)
        pg.goto(base + "/cs#/dash")
        pg.wait_for_selector("[data-test=dash-brand]", state="attached", timeout=30000)
        # closed by default, and the closed row carries its number
        assert fold_open(pg, "brands") is False and fold_open(pg, "service") is False
        assert not pg.locator("[data-test=dash-brand]").first.is_visible()
        assert "נכנסו" in pg.inner_text("[data-test=fold-brands] > summary [data-test=fold-num]")
        for _ in range(60):                                              # polled from Python: the CSP forbids a string-evaluated predicate
            if "חורגות" in (pg.text_content("[data-test=fold-sla] > summary [data-test=fold-num]") or ""):
                break
            pg.wait_for_timeout(250)
        assert "חורגות" in pg.text_content("[data-test=fold-sla] > summary [data-test=fold-num]")
        # open it: remembered over a reload; close it: remembered too
        pg.click("[data-test=fold-brands] > summary")
        pg.wait_for_selector("[data-test=dash-brand]", state="visible")
        pg.reload()
        pg.wait_for_selector("[data-test=dash-brand]", state="visible", timeout=30000)
        assert fold_open(pg, "brands") is True
        pg.click("[data-test=fold-sla] > summary")                       # an open-by-default section can be closed and stays closed
        pg.click("[data-test=fold-brands] > summary")
        pg.reload()
        pg.wait_for_selector("[data-test=dash-brand]", state="attached", timeout=30000)
        pg.wait_for_selector("[data-test=sla]", state="attached")
        assert fold_open(pg, "brands") is False and fold_open(pg, "sla") is False
        saved = pg.evaluate("() => JSON.parse(localStorage.getItem('cs.dash.fold'))")
        assert saved.get("brands") == 0 and saved.get("sla") == 0, saved
        # a deep link opens its section on its tab; the old "נתונים נוספים" link lands on the cancellations tab
        pg.goto(base + "/cs#/dash/ai/sysreq")
        pg.wait_for_selector("[data-test=dash-pane-ai] [data-test=sysreq]", state="visible", timeout=30000)
        assert fold_open(pg, "sysreq") is True
        pg.goto(base + "/cs#/dash/more")
        pg.wait_for_selector("[data-test=dash-pane-subs] [data-test=cx]", state="visible", timeout=30000)
        assert pg.locator("[data-test=dash-tab-subs].on").count() == 1
        assert not errors, errors
        browser.close()


def test_long_lists_show_the_first_rows_then_all(server):
    base, pwd = server
    with pw.sync_playwright() as p:
        browser, pg, errors = login(p, base, pwd, "agent-two", 1280)
        pg.goto(base + "/cs#/dash/subs")
        pg.wait_for_selector("[data-test=cx-days] [data-test=cx-day]", timeout=30000)
        total = pg.locator("[data-test=cx-days] [data-test=cx-day]").count()
        assert total == 14
        btn = "[data-test=show-all][data-key=cx-days]"
        assert pg.locator("[data-test=cx-days] [data-test=cx-day]:visible").count() == 7
        assert pg.inner_text(btn) == "הצג הכל (14)"
        pg.click(btn)
        assert pg.locator("[data-test=cx-days] [data-test=cx-day]:visible").count() == 14
        assert pg.inner_text(btn) == "הצג פחות"
        # the section repaints itself (another brand in its selector): the choice holds
        pg.select_option("[data-test=cx-brand-sel]", index=1)
        pg.wait_for_selector(btn)
        assert pg.locator("[data-test=cx-days] [data-test=cx-day]:visible").count() == 14
        pg.click(btn)
        assert pg.locator("[data-test=cx-days] [data-test=cx-day]:visible").count() == 7
        # the chosen day always shows, even past the first rows
        pg.click(btn)
        pg.locator("[data-test=cx-days] [data-test=cx-day-btn]").nth(12).click()
        pg.wait_for_selector("[data-test=cx-days] tr.on[data-test=cx-day]:nth-child(13)", timeout=20000)
        pg.click(btn)
        assert pg.locator("[data-test=cx-days] tr.on[data-test=cx-day]").is_visible()
        assert not errors, errors
        browser.close()


def test_tabs_by_role_and_language(server):
    base, pwd = server
    with pw.sync_playwright() as p:
        browser, pg, errors = login(p, base, pwd, "mgr", 1280)          # user-manager, not admin: no cancellations / sales tab
        pg.goto(base + "/cs#/dash")
        pg.wait_for_selector("[data-test=dash-tabs] a")
        tabs = [pg.locator("[data-test=dash-tabs] a").nth(i).get_attribute("data-test") for i in range(pg.locator("[data-test=dash-tabs] a").count())]
        assert tabs == ["dash-tab-main", "dash-tab-quality", "dash-tab-ai"], tabs
        pg.goto(base + "/cs#/dash/subs")
        pg.wait_for_selector("[data-test=dash-pane-main] [data-test=sla]", state="visible", timeout=30000)
        assert pg.locator("[data-test=cx]").count() == 0
        assert not errors, errors
        browser.close()
        browser, pg, errors = login(p, base, pwd, "boss", 1280)
        pg.goto(base + "/cs/en#/dash")
        pg.wait_for_selector("[data-test=dash-tabs] a")
        assert pg.locator("[data-test=dash-tabs] a").all_inner_texts() == ["Main", "Cancellations, subscriptions & orders", "Agent quality", "AI & system"]
        assert pg.inner_text("[data-test=fold-hours] > summary .dz-title") == "Work hours"
        assert not errors, errors
        browser.close()


def test_every_tab_fully_open_fits_a_phone(server):
    base, pwd = server
    with pw.sync_playwright() as p:
        browser, pg, errors = login(p, base, pwd, "agent-two", 390)
        for tab, keys in (("", ("hours", "work-detail", "sla", "live", "dial", "service", "brands")),
                          ("subs", ("cx", "cr", "sl", "bh", "sales")),
                          ("quality", ("q-score", "q-check", "digest", "sources", "kpis")),
                          ("ai", ("botreview", "ai-notes", "sysreq"))):
            pg.goto(base + "/cs#/dash" + ("/" + tab if tab else ""))
            pg.wait_for_selector("[data-test=dash-pane-%s]" % (tab or "main"), state="visible", timeout=30000)
            for k in keys:
                if pg.locator("[data-test=fold-%s]" % k).is_visible():
                    open_fold(pg, k)
            pg.wait_for_timeout(1500)
            assert no_overflow(pg), tab
            txt = pg.inner_text("[data-test=dash-pane-%s]" % (tab or "main"))
            for bad in ("[object", "undefined", "NaN", "{n}", "{t}"):
                assert bad not in txt, (tab, bad)
        assert not errors, errors
        browser.close()


def test_hours_round_up_to_the_next_hour(server):
    """6:59:30 of work is "7:00", never "6:60"; 59:40 is "1:00", never "60 דק׳" (Owner, 2026-12-22)."""
    base, pwd = server

    def patch(route):
        r = route.fetch()
        j = r.json()
        for a in j.get("agents", []):
            if a.get("user") in SET:
                a["active_s"] = SET[a["user"]]
        route.fulfill(response=r, json=j)
    SET = {"agent1": 6 * 3600 + 59 * 60 + 30, "agent2": 59 * 60 + 40}
    with pw.sync_playwright() as p:
        browser, pg, errors = login(p, base, pwd, "agent-two", 1280)
        pg.route(re.compile(r"/api/dash(\?|$)"), patch)          # the board payload only (a glob '?' is one any-char)
        pg.goto(base + "/cs#/dash")
        pg.wait_for_selector("[data-test=hours-agent][data-user=agent2] [data-test=hours-v]", timeout=30000)
        got = {u: pg.inner_text("[data-test=hours-agent][data-user=%s] [data-test=hours-v]" % u).strip() for u in SET}
        assert got == {"agent1": "7:00 ש׳", "agent2": "1:00 ש׳"}, got
        assert ":60" not in pg.inner_text("[data-test=fold-hours]") and "60 דק׳" not in pg.inner_text("[data-test=fold-hours]")
        assert not errors, errors
        browser.close()
