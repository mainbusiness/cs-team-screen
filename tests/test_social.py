"""Exceptional Facebook / Instagram comments (2026-12-22, social.py): the handler and the owner only (the agents get 403 and no trace on screen), the machine token,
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
    r = push(app, [item()]).get_json()
    assert (r["ok"], r["stored"], r["open"][K]["passed"]) == (True, 1, False) and abs(r["open"][K]["since"] - time.time()) < 60


def test_only_the_handler_and_the_owner_see_them(app, pw_hash, monkeypatch):
    monkeypatch.setenv("SOCIAL_HANDLERS", "handler")
    push(app, [item(), item(key="b" * 24, brand="celesta")])
    every = ["rozela", "celesta"]
    for name, roles in (("ag", ["agent"]), ("boss", ["admin", "user-manager"]), ("um", ["user-manager"]), ("vw", ["viewer"]), ("claude-admin", ["admin"]), ("agent-one", ["agent"])):
        c, tok = logged_in(app, pw_hash, name, roles, every)
        r = c.get("/api/social")
        assert r.status_code == 403 and "items" not in r.get_json(), name
        assert c.post("/api/social/" + K, json={"status": "done", "outcome": "contacted"}, headers={"X-CSRF-Token": tok}).status_code == 403, name
        me = c.get("/api/me").get_json()
        assert me["is_owner"] is False and me["social"] is False
    assert client_for(app).get("/api/social").status_code == 401
    c, _ = logged_in(app, pw_hash, "guy", ["admin"], ["rozela"])
    assert c.get("/api/me").get_json()["is_owner"] is True
    assert {x["brand"] for x in c.get("/api/social").get_json()["items"]} == {"rozela", "celesta"}, "every brand, also one he does not work on"
    c, tok = logged_in(app, pw_hash, "handler", ["admin", "user-manager"], ["rozela"])
    me = c.get("/api/me").get_json()
    assert me["social"] is True and me["is_owner"] is False, "a handler is not an owner"
    assert len(c.get("/api/social").get_json()["items"]) == 2
    monkeypatch.setenv("SOCIAL_HANDLERS", "")
    assert c.get("/api/social").status_code == 403, "taken off the list = out at once"


def test_passed_to_the_team_stays_open_and_the_clock_runs(app, pw_hash, monkeypatch):
    monkeypatch.setenv("SOCIAL_HANDLERS", "handler")
    since = push(app, [item()]).get_json()["open"][K]["since"]
    c, tok = logged_in(app, pw_hash, "handler", ["admin"], ["rozela"])

    def decide(**b):
        return c.post("/api/social/" + K, json=b, headers={"X-CSRF-Token": tok}).get_json()
    x = decide(status="passed")["item"]
    assert x["status"] == "open" and x["passed_at"] and x["passed_by"]
    assert push(app, [item()]).get_json()["open"][K] == {"since": since, "passed": True}
    assert decide(status="done", outcome="forwarded")["error"] == "social_bad_note", "passing it on does not close it"
    assert decide(status="done", outcome="refunded")["item"]["status"] == "done"
    assert push(app, [item()]).get_json()["open"] == {}
    assert decide(status="passed")["item"]["status"] == "done"
    x = decide(status="open")["item"]
    again = push(app, [item()]).get_json()["open"][K]
    assert x["status"] == "open" and not x["passed_at"] and again["since"] > since and not again["passed"]


def test_a_case_from_before_gets_its_clock_now():
    old = {"status": "open", "outcome": "", "note": "", "by": "", "done_at": 0, "created": 5, "data": {"comments": [1]}}
    assert social.merge(old, {"comments": [1]}, 100)["since"] == 100
    assert social.merge(dict(old, since=50), {"comments": [1, 2]}, 100)["since"] == 50, "one more comment does not restart it"
    assert "since" not in social.merge(dict(old, status="done"), {"comments": [1]}, 100)


def test_done_survives_the_next_push(app, pw_hash):
    push(app, [item()])
    c, tok = logged_in(app, pw_hash, "guy", ["admin"], ["rozela"])

    def decide(**b):
        return c.post("/api/social/" + K, json=b, headers={"X-CSRF-Token": tok})
    assert decide(status="done", note="x").get_json()["error"] == "social_bad_note", "an outcome is needed"
    assert c.post("/api/social/" + K, json={"status": "open"}).status_code == 403, "CSRF"
    assert decide(status="done", outcome="refunded").get_json()["item"]["status"] == "done", "the note is optional"
    assert decide(status="done", outcome="contacted", note="דיברנו איתו").get_json()["item"]["status"] == "done"
    push(app, [item(summary="נוסח חדש")])
    x = c.get("/api/social").get_json()["items"][0]
    assert (x["status"], x["note"], x["summary"]) == ("done", "דיברנו איתו", "נוסח חדש")
    push(app, [item(n=2)])
    x = c.get("/api/social").get_json()["items"][0]
    assert (x["status"], x["note"]) == ("open", "דיברנו איתו"), "a new comment opens it again and the note stays"


def test_the_owner_closes_from_the_mini(app, pw_hash):
    other = "b" * 24
    push(app, [item(), item(key=other)])

    def close(token=None, **c):
        return client_for(app).post("/hq/social", json={"items": [item(), item(key=other)], "close": [dict({"key": K, "outcome": "not_found", "note": "לפי הבעלים"}, **c)]},
                                    headers={"X-HQ-Token": mtok() if token is None else token})
    assert close("").status_code == 401
    assert close(key="f" * 24).status_code == 400 and close(outcome="forwarded").status_code == 400 and close(key=None).status_code == 400
    c, _ = logged_in(app, pw_hash, "guy", ["admin"], ["rozela"])
    assert all(x["status"] == "open" for x in c.get("/api/social").get_json()["items"]), "a refused call closes nothing"
    r = close().get_json()
    assert r["closed"] == 1 and set(r["open"]) == {other} and list(r["seen"]) == ["guy"]
    assert close(outcome="refunded", note="x").get_json()["closed"] == 0, "a closed case is not rewritten"
    x = next(x for x in c.get("/api/social").get_json()["items"] if x["key"] == K)
    assert (x["status"], x["outcome"], x["note"], x["by"]) == ("done", "not_found", "לפי הבעלים", "Claude")
    assert set(push(app, [item(n=2), item(key=other)]).get_json()["open"]) == {K, other}, "he wrote again: open again"


def test_only_facebook_and_instagram_links():
    x = social.clean(item(comments=[{"text": "x", "link": "https://evil.example/facebook.com/"}]))
    assert x["comments"][0]["link"] == ""


@pytest.mark.parametrize("width", [390, 1280])
def test_screen(tmp_path, width):
    base, pwd, proc = browser_server.start(extra_env={"SOCIAL_PATH": str(tmp_path / "s.json"), "SOCIAL_HANDLERS": "handler"}, users=(
        ("guy", ["admin", "user-manager"], ["rozela", "celesta"], "he"), ("agent1", ["agent"], ["rozela", "celesta"], "he"), ("boss", ["admin", "user-manager"], ["rozela", "celesta"], "en"),
        ("handler", ["admin", "user-manager"], ["rozela", "celesta"], "he")))
    try:
        items = [item(), item(key="c" * 24, brand="unknown", severe=False, match={"how": "none"})]
        rq = urllib.request.Request(base + "/hq/social", data=json.dumps({"items": items}).encode(), headers={"Content-Type": "application/json", "X-HQ-Token": mtok("k" * 48)})
        assert json.load(urllib.request.urlopen(rq))["stored"] == 2
        with pw.sync_playwright() as p:
            browser = launch(p)

            def enter(name):
                pg = browser.new_context(viewport={"width": width, "height": 900}).new_page()
                pg.errors, pg.asked = [], []
                pg.on("console", lambda m: pg.errors.append(m.text) if m.type == "error" else None)
                pg.on("request", lambda r: pg.asked.append(r.url) if "/api/social" in r.url else None)
                pg.goto(base + "/cs/login")
                pg.fill("input[name=username]", name)
                pg.fill("input[name=password]", pwd)
                pg.click("button[type=submit]")
                pg.goto(base + "/cs#/b/rozela/ready")
                pg.wait_for_selector("#list-pane a.row")
                return pg
            for name in ("agent1", "boss"):                       # the agents and other managers: nothing on the list, no link, no page, not even a request
                pg = enter(name)
                pg.evaluate("location.hash = '#/social'")
                pg.wait_for_function("location.hash.indexOf('#/b/') === 0")
                pg.wait_for_selector("#list-pane a.row")
                assert pg.query_selector("[data-test=social-link], [data-test=social-card], [data-test=social-banner]") is None
                assert "אושפזתי" not in pg.content() and not pg.asked and not pg.errors, (name, pg.asked, pg.errors)
            pg = enter("handler")                                 # the alert is on top of her ticket list
            pg.wait_for_selector("[data-test=social-banner][data-n='2']")
            if SHOTS:
                pg.screenshot(path="%s/banner_%d.png" % (SHOTS, width))
            pg.click("[data-test=social-go]")
            card = "#social-pane [data-key='%s'] " % K
            pg.wait_for_selector(card + "[data-test=social-pass]")
            assert not pg.is_visible("[data-test=social-banner]") and not {"undefined", "null"} & set(pg.inner_text("#social-pane").split())
            assert "מותג לא ידוע" in pg.inner_text("#social-pane") and "החזר כספי מלא" in pg.inner_text(".soc-rule")
            pg.click(card + "[data-test=social-pass]")
            pg.wait_for_selector(card + "[data-test=social-passed]")
            assert pg.query_selector(card + "[data-test=social-pass]") is None and pg.is_visible(card + "[data-test=social-handle]")
            assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth") and not pg.errors, pg.errors
            if SHOTS:
                pg.screenshot(path="%s/handler_%d.png" % (SHOTS, width))
            pg = enter("guy")
            assert pg.query_selector("[data-test=social-banner]") is None, "the owner has only the link"
            assert pg.query_selector("#list-pane [data-test=social-card]") is None, "not on the ticket list, not even his"
            pg.wait_for_function("document.querySelector('[data-test=social-link]').textContent.indexOf('2') > 0")
            pg.click("[data-test=social-link]")
            card = "#social-pane [data-key='%s'] " % K
            pg.wait_for_selector(card + "[data-test=social-ticket]")
            assert not pg.is_visible("#list-pane")
            assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
            if SHOTS:
                pg.screenshot(path="%s/social_%d.png" % (SHOTS, width))
            assert pg.get_attribute(card + "[data-test=social-ticket]", "href") == "#/b/rozela/t/w1test"
            pg.click(card + "[data-test=social-handle]")
            assert pg.is_disabled(card + "[data-test=social-save]")
            pg.select_option(card + "[data-test=social-outcome]", "refunded")
            pg.click(card + "[data-test=social-save]")
            pg.wait_for_selector("[data-test=social-done] [data-key='%s']" % K, state="attached")
            pg.reload()
            pg.wait_for_selector("[data-test=social-done] [data-key='%s']" % K, state="attached")
            pg.goto(base + "/cs#/b/rozela/ready")
            pg.wait_for_selector("#list-pane a.row")
            assert not pg.is_visible("#social-pane") and not pg.errors, pg.errors
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
