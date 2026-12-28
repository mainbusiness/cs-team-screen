#!/usr/bin/env python3
"""LIVE read-only check of the "תלונות לשופיפיי" tab (2026-12-28, engine/ShopifyComplaint.gs): the count equals the rows, the ticket opens with the banner.
Every write call is aborted in the browser.  live_ui_shopify_complaint.py <screenshot folder> <brand ...>"""
import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CS = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(CS, "deploy"))
sys.path.insert(0, os.path.join(CS, "team_screen", "tests"))
import render_deploy as rd          # noqa: E402
from pw_launch import launch, pw    # noqa: E402

BASE = "https://cs-team-screen.onrender.com"
WRITES = ("apiSend", "apiSendTemplate", "apiClose", "apiMarkHandled", "apiSaveDraft", "apiNote", "apiWaTakeOver", "apiRedraftOne", "apiSubCancel", "ack")
fails = []


def say(ok, name, extra=""):
    print(("PASS " if ok else "FAIL ") + name + "  " + extra, flush=True)
    if not ok:
        fails.append(name)



with pw.sync_playwright() as p:
    b = launch(p)
    pg = b.new_context(viewport={"width": 1280, "height": 900}, extra_http_headers={"X-Claude-Probe": "shopify-complaint-live-check"}).new_page()
    pg.route("**/api/**", lambda r: r.abort() if r.request.url.split("?")[0].rsplit("/", 1)[-1] in WRITES else r.continue_())
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "/cs/login")
    pg.fill("input[name=username]", rd.BOT)
    pg.fill("input[name=password]", rd.kc_get("screen/claude-admin"))
    pg.click("button[type=submit]")
    pg.wait_for_load_state("load")
    for brand in sys.argv[2:]:
        try:
            pg.goto("about:blank")
            pg.goto(BASE + "/cs#/b/%s/shopify" % brand, wait_until="domcontentloaded")
            pg.wait_for_selector("#list-pane > a.row, #list-pane .empty", timeout=40000)
            n = pg.locator("#tabs a.tab.shopify .n").inner_text()
            rows = pg.locator("#list-pane > a.row").count()
            say(int(n) == rows, brand, "tab says %s, rows %d" % (n, rows))
            if rows:
                pg.locator("#list-pane > a.row").first.click()
                pg.wait_for_selector("[data-test=shc-banner]", timeout=40000)
                say(True, brand + " banner")
                pg.wait_for_timeout(1500)
                pg.screenshot(path=sys.argv[1] + "/live_%s.png" % brand)
        except Exception as e:      # noqa: BLE001
            say(False, brand, str(e)[:160])
    say(not errors, "no script error", "; ".join(errors)[:200])
    b.close()
sys.exit(1 if fails else 0)
