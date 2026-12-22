"""Exceptional Facebook / Instagram comments (2026-12-22, social.py): brand separation, the machine token, 'done' needs a written note,
a second push never erases what a person wrote, a new comment opens it again. Plus the real screen. All people here are invented."""
import json
import os
import time
import urllib.request

import pytest

import browser_server
import social
import sysreq
from conftest import TOKEN_SECRET, client_for, logged_in
from pw_launch import launch, pw  # noqa: F401

K = "a" * 24
SHOTS = os.environ.get("SOCIAL_SHOTS_DIR")


def item(key=K, brand="rozela", n=1, **kw):
    x = {"key": key, "brand": brand, "kind": "health", "severe": True, "name": "ישראל ישראלי", "summary": "כותב שאושפז אחרי המוצר", "summary_en": "Says he was hospitalized",
         "at": "2026-11-13T14:48:41+0000", "last_at": "2026-11-13T14:51:21+0000",
         "comments": [{"at": "2026-11-13T14:48:41+0000", "text": "אושפזתי %d <b>" % i, "text_en": "Hospitalized", "platform": "fb", "link": "https://www.facebook.com/1/posts/2?comment_id=%d" % i} for i in range(n)],
         "match": {"how": "name", "tickets": [{"id": "w1test", "name": "ישראל ישראלי", "channel": "whatsapp", "status": "done", "summary": "ביקש לבטל מנוי", "at": "2026-11-09"}],
                   "orders": [{"name": "#1001", "ordered": "2026-11-07", "customer": "ישראל ישראלי"}]}}
    x.update(kw)
    return x


def mtok(secret=TOKEN_SECRET, user="hq-social", aud="cs-social"):
    import hashlib
    import hmac
    t = int(time.time())
    p = sysreq.b64url(json.dumps({"user": user, "role": user, "aud": aud, "brands": [], "iat": t, "exp": t + 120}).encode())
    return p + "." + sysreq.b64url(hmac.new(secret.encode(), p.encode(), hashlib.sha256).digest())


def push(app, items, token=None):
    return client_for(app).post("/hq/social", json={"items": items}, headers={"X-HQ-Token": mtok() if token is None else token})


def test_machine_door(app):
    assert push(app, [item()], "").status_code == 401
    assert push(app, [item()], sysreq.mint_token(TOKEN_SECRET)).status_code == 401, "the sysreq token does not open this door"
    assert push(app, [item(), item(key="bad")]).status_code == 400, "all or nothing"
    assert push(app, [item()]).get_json() == {"ok": True, "stored": 1}


def test_brands_never_mix_and_viewers_are_out(app, pw_hash):
    push(app, [item(), item(key="b" * 24, brand="celesta")])
    c, tok = logged_in(app, pw_hash, "ag", ["agent"], ["celesta"])
    assert [x["brand"] for x in c.get("/api/social").get_json()["items"]] == ["celesta"]
    r = c.post("/api/social/" + K, json={"status": "done", "outcome": "contacted", "note": "דיברנו איתו"}, headers={"X-CSRF-Token": tok})
    assert r.status_code == 404
    um, _ = logged_in(app, pw_hash, "um", ["user-manager"], ["rozela"])
    assert um.get("/api/social").status_code == 403
    assert client_for(app).get("/api/social").status_code == 401


def test_done_needs_words_and_survives_the_next_push(app, pw_hash):
    push(app, [item()])
    c, tok = logged_in(app, pw_hash, "ag", ["agent"], ["rozela"])

    def decide(**b):
        return c.post("/api/social/" + K, json=b, headers={"X-CSRF-Token": tok})
    assert decide(status="done", outcome="contacted", note=" ").get_json()["error"] == "social_bad_note"
    assert decide(status="done", note="דיברנו איתו").status_code == 400
    assert c.post("/api/social/" + K, json={"status": "open"}).status_code == 403, "CSRF"
    assert decide(status="done", outcome="contacted", note="דיברנו איתו").get_json()["item"]["status"] == "done"
    push(app, [item(summary="נוסח חדש")])
    x = c.get("/api/social").get_json()["items"][0]
    assert (x["status"], x["note"], x["summary"]) == ("done", "דיברנו איתו", "נוסח חדש")
    push(app, [item(n=2)])
    x = c.get("/api/social").get_json()["items"][0]
    assert (x["status"], x["note"]) == ("open", "דיברנו איתו"), "a new comment opens it again and the note stays"


def test_only_facebook_and_instagram_links():
    x = social.clean(item(comments=[{"text": "x", "link": "https://evil.example/facebook.com/"}]))
    assert x["comments"][0]["link"] == ""


@pytest.mark.parametrize("width", [390, 1280])
def test_screen(tmp_path, width):
    base, pwd, proc = browser_server.start(extra_env={"SOCIAL_PATH": str(tmp_path / "s.json")}, users=(("agent1", ["agent"], ["rozela", "celesta"], "he"),))
    try:
        items = [item(), item(key="c" * 24, severe=False, match={"how": "none"})] + [item(key=("%024x" % i), kind="legal", severe=False) for i in range(3)]
        rq = urllib.request.Request(base + "/hq/social", data=json.dumps({"items": items}).encode(), headers={"Content-Type": "application/json", "X-HQ-Token": mtok("k" * 48)})
        assert json.load(urllib.request.urlopen(rq))["stored"] == 5
        with pw.sync_playwright() as p:
            browser = launch(p)
            pg = browser.new_context(viewport={"width": width, "height": 900}).new_page()
            errors = []
            pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            pg.goto(base + "/cs/login")
            pg.fill("input[name=username]", "agent1")
            pg.fill("input[name=password]", pwd)
            pg.click("button[type=submit]")
            pg.goto(base + "/cs#/b/rozela/ready")
            card = "[data-key='%s'] " % K
            pg.wait_for_selector(card + "[data-test=social-ticket]")
            assert pg.evaluate("document.querySelector('#list-pane [data-test=social-box]').compareDocumentPosition(document.querySelector('#list-pane a.row')) & 4"), "above the tickets"
            assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
            if SHOTS:
                pg.screenshot(path="%s/social_%d.png" % (SHOTS, width))
            assert pg.get_attribute(card + "[data-test=social-ticket]", "href") == "#/b/rozela/t/w1test"
            pg.click(card + "[data-test=social-handle]")
            assert pg.is_disabled(card + "[data-test=social-save]")
            pg.select_option(card + "[data-test=social-outcome]", "contacted")
            pg.fill(card + "[data-test=social-note]", "דיברנו איתו בטלפון")
            pg.click(card + "[data-test=social-save]")
            pg.wait_for_selector("[data-test=social-done] [data-key='%s']" % K, state="attached")
            pg.reload()
            pg.wait_for_selector("[data-test=social-done] [data-key='%s']" % K, state="attached")
            pg.goto(base + "/cs#/b/celesta/ready")
            pg.wait_for_selector("#list-pane a.row")
            assert pg.query_selector("[data-test=social-box]") is None, "another brand shows nothing"
            assert not errors, errors
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
