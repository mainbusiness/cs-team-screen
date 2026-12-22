#!/usr/bin/env python3
"""LIVE check of "הודעות קודמות" (2026-12-22, engine/WaHistory.gs) on https://cs-team-screen.onrender.com. Read-only: signs in as claude-admin, opens
one WhatsApp ticket per brand whose conversation is cut at 30 messages, clicks the button, and checks that older messages appear and that every
picture really decoded. Every write call is aborted in the browser. Prints counts only, never a customer's words.
  team_screen/.venv/bin/python team_screen/tools/live_ui_history.py [brand ...]"""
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
WRITES = ("apiSend", "apiSendTemplate", "apiClose", "apiMarkHandled", "apiSaveDraft", "apiNote", "apiWaTakeOver", "apiRedraftOne", "apiSubCancel")
fails = []


def say(ok, name, extra=""):
    print(("PASS " if ok else "FAIL ") + name + "  " + extra, flush=True)
    if not ok:
        fails.append(name)


PICK = """async (b) => { const H = {'Content-Type': 'application/json', 'X-CSRF-Token': (document.querySelector('meta[name*=csrf]') || {}).content || ''};
  const post = async (p, j) => (await fetch('/api/' + b + p, {method: 'POST', headers: H, body: JSON.stringify(j)})).json();
  const l = ((await post('/list', {})).tickets || []).filter(t => t.channel === 'whatsapp').slice(0, 40); let best = null;
  for (const t of l) { const x = await post('/ticket', {id: t.id}); const c = (x.extras || {}).conversation || [];
    if (c.length >= 28 && /^wa:/.test((x.ticket || {}).thread_id || '')) { best = {id: t.id, n: c.length}; break; } }
  return best; }"""

with pw.sync_playwright() as p:
    b = launch(p)
    pg = b.new_context(viewport={"width": 1280, "height": 900}, extra_http_headers={"X-Claude-Probe": "history-live-check"}).new_page()
    pg.route("**/api/**", lambda r: r.abort() if r.request.url.split("?")[0].rsplit("/", 1)[-1] in WRITES else r.continue_())
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "/cs/login")
    pg.fill("input[name=username]", rd.BOT)
    pg.fill("input[name=password]", rd.kc_get("screen/claude-admin"))
    pg.click("button[type=submit]")
    pg.wait_for_load_state("load")
    pg.goto(BASE + "/cs#/dash")
    pg.wait_for_timeout(2500)
    src = pg.evaluate("() => Array.from(document.scripts).map(s => s.src).filter(s => /app\\.js/.test(s))[0] || ''")
    body = pg.request.get(src).body() if src else b""
    mirror = open(os.path.join(CS, "deploy", "render_repo", "static", "app.js"), "rb").read()
    say(hashlib.sha256(body).digest() == hashlib.sha256(mirror).digest() and b"apiWaHistory" in body, "the served app.js is the pushed one and has the button")
    for brand in sys.argv[1:] or ["rozela", "celesta", "apexmen", "velora", "selera"]:
        t = pg.evaluate(PICK, brand)
        if not t:
            print("SKIP " + brand + ": no chat at the 30-message cap right now", flush=True)
            continue
        pg.goto("about:blank")
        pg.goto(BASE + "/cs#/b/%s/t/%s" % (brand, t["id"]), wait_until="domcontentloaded")
        try:
            pg.wait_for_selector("[data-test=hist-btn]", timeout=30000)
            pg.click("[data-test=hist-btn]")
            pg.wait_for_selector("[data-test=hist-msg], [data-test=hist-start], [data-test=hist-err]", timeout=80000)
            for _ in range(40):
                if not pg.locator("[data-test=hist-media], [data-test=hist-loading]").count():
                    break
                pg.wait_for_timeout(1500)
            n = pg.locator("[data-test=hist-msg]").count()
            imgs = pg.locator("[data-test=hist-msg] [data-test=photo-img] img")
            for i in range(imgs.count()):
                imgs.nth(i).scroll_into_view_if_needed()
                pg.wait_for_timeout(250)
            pg.wait_for_timeout(1500)
            w = pg.evaluate("() => [...document.querySelectorAll('[data-test=hist-msg] [data-test=photo-img] img')].map(i => i.naturalWidth)")
            say(n > 0 and all(w) and not pg.locator("[data-test=hist-err]").count(), "%s …%s" % (brand, t["id"][-5:]), "%d in the ticket + %d older, %d pictures decoded of %d, voice players %d, start of chat %s" % (
                t["n"], n, sum(1 for x in w if x), len(w), pg.locator("[data-test=hist-msg] audio").count(), bool(pg.locator("[data-test=hist-start]").count())))
        except Exception as e:      # noqa: BLE001
            say(False, brand, str(e)[:160])
    say(not errors, "no script error", "; ".join(errors)[:200])
    b.close()
print("ALL PASSED" if not fails else "FAILED: " + ", ".join(fails))
sys.exit(1 if fails else 0)
