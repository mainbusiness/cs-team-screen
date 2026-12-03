"""Who wrote each message of ours (Owner, 2026-12-03, from the CS team call: "the system only shows the last agent who replied,
not who wrote every message"). The engine (MsgAuthors.gs) adds `by` + `byKind` to our messages; the screen shows a chip.

What is pinned here:
  1. `by` / `byKind` reach the browser untouched through the proxy AND through the cache's merge path;
  2. an OWNER account's name (owners.py) is dropped before the browser sees it - an owner is never a per-person row anywhere;
  3. ⛔ the attribution NEVER reaches the customer: not in the draft that is saved, not in the text that is sent.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import engine_proxy                                                 # noqa: E402
import owners                                                       # noqa: E402
from conftest import call, logged_in, valid_reply                   # noqa: E402

AGENT = {"id": "m1", "who": "us", "at": "2026-12-03T09:00:00.000Z", "text": "היי, בדקנו והחבילה בדרך.", "by": "lyra", "byKind": "agent"}
AUTO = {"id": "m2", "who": "automatic", "at": "2026-12-03T09:01:00.000Z", "text": "קיבלנו את ההודעה.", "by": "auto-reply", "byKind": "auto"}
TEMPLATE = {"id": "m3", "who": "us", "at": "2026-12-03T09:02:00.000Z", "text": "עדכון הזמנה", "by": "order-update", "byKind": "template"}
OUTSIDE = {"id": "m4", "who": "us", "at": "2026-12-03T09:03:00.000Z", "text": "ענינו ישר בג׳ימייל."}          # no `by`: written outside the system
OWNER = {"id": "m5", "who": "us", "at": "2026-12-03T09:04:00.000Z", "text": "אני טיפלתי בזה.", "by": "guy", "byKind": "agent"}


def _conv_reply(conv):
    def reply(url, body):
        if body["fn"] in ("apiTicketFull", "apiTicketExtras"):
            return {"ok": True, "ticket": {"id": body["args"]["id"]}, "id": body["args"]["id"], "extras": {"conversation": list(conv)}}
        return valid_reply(url, body)
    return reply


def _conv_of(c, tok, tid="t1"):
    """The route the screen itself uses: /api/<brand>/ticket (served by the cache, which fetches through the proxy)."""
    r = c.post("/api/rozela/ticket", json={"id": tid}, headers={"X-CSRF-Token": tok})
    assert r.status_code == 200, r.get_data(as_text=True)[:300]
    return (r.get_json().get("extras") or {}).get("conversation") or []


def test_every_message_carries_its_author_to_the_screen(app, pw_hash, transport):
    transport.reply = _conv_reply([AGENT, AUTO, TEMPLATE, OUTSIDE])
    c, tok = logged_in(app, pw_hash, "noa", ["agent"], ["rozela"])
    conv = _conv_of(c, tok)
    assert [(m.get("by"), m.get("byKind")) for m in conv] == [
        ("lyra", "agent"), ("auto-reply", "auto"), ("order-update", "template"), (None, None)]
    # a message written outside the system keeps NO author fields at all - the screen must show no chip, never a guessed name
    assert "by" not in conv[3] and "byKind" not in conv[3]
    assert [m["text"] for m in conv] == [AGENT["text"], AUTO["text"], TEMPLATE["text"], OUTSIDE["text"]]      # texts untouched


def test_an_owner_account_is_never_shown_as_the_author(app, pw_hash, transport):
    """owners.py: an owner is counted in the brand totals and is never a per-person row - including on a message bubble.
    Scrubbed in the proxy, the one door every read (cache included) passes, so a copy another user warmed cannot leak it."""
    owners.configure(hidden="guy")
    transport.reply = _conv_reply([AGENT, OWNER])
    for user, roles in (("noa", ["agent"]), ("guy", ["admin"])):
        c, tok = logged_in(app, pw_hash, user, roles, ["rozela"])
        conv = _conv_of(c, tok)
        assert conv[0]["by"] == "lyra"                                        # a normal agent is untouched
        assert "by" not in conv[1] and "byKind" not in conv[1], user          # the owner's name never leaves the server
        assert conv[1]["text"] == OWNER["text"]                               # the MESSAGE is still there in full


def test_the_author_is_dropped_from_the_lite_merge_path_too(app, pw_hash, transport):
    """From 2026-12-04 the engine attributes the LITE slice too (Api.gs joins msgByAttach_ onto newMessages), so this branch
    really does carry names now - the scrub on it went from defensive to load-bearing. A normal agent's name passes."""
    owners.configure(hidden="guy")
    out = engine_proxy.localize("apiTicketLite", {"ok": True, "v": 2, "changed": True, "newMessages": [AGENT, AUTO, OWNER]}, "he")
    assert (out["newMessages"][0]["by"], out["newMessages"][0]["byKind"]) == ("lyra", "agent")
    assert (out["newMessages"][1]["by"], out["newMessages"][1]["byKind"]) == ("auto-reply", "auto")
    assert "by" not in out["newMessages"][2] and "byKind" not in out["newMessages"][2]
    assert out["newMessages"][2]["text"] == OWNER["text"]


def test_an_older_engine_without_the_fields_still_works(app, pw_hash, transport):
    """The engine before 2026-12-03 sends plain messages. Nothing is invented and nothing breaks."""
    plain = [{"id": "m1", "who": "us", "at": "2026-12-03T09:00:00.000Z", "text": "שלום"},
             {"id": "m2", "who": "customer", "at": "2026-12-03T09:05:00.000Z", "text": "תודה"}]
    transport.reply = _conv_reply(plain)
    c, tok = logged_in(app, pw_hash, "noa", ["agent"], ["rozela"])
    assert _conv_of(c, tok) == plain


def test_the_attribution_never_reaches_the_customer(app, pw_hash, transport):
    """⛔ The chip is display only. Whatever the conversation says about authors, the text WE SEND and the draft WE SAVE
    must be byte-exact what the agent typed - no name, no emoji, no 'by' anywhere in the engine payload."""
    sent = []

    def reply(url, body):
        if body["fn"] in ("apiSend", "apiSaveDraft"):
            sent.append(body)
        if body["fn"] in ("apiTicketFull", "apiTicketExtras"):
            return {"ok": True, "ticket": {"id": body["args"]["id"]}, "id": body["args"]["id"],
                    "extras": {"conversation": [AGENT, AUTO, TEMPLATE, OWNER]}}
        return valid_reply(url, body)
    transport.reply = reply
    c, tok = logged_in(app, pw_hash, "noa", ["agent"], ["rozela"])
    _conv_of(c, tok)                                                   # the screen has seen every author
    text = "היי מיכל, ההזמנה יצאה אתמול ותגיע עד חמישי."
    assert call(c, tok, "rozela", "apiSaveDraft", {"id": "t1", "text": text}).status_code == 200
    assert call(c, tok, "rozela", "apiSend", {"id": "t1", "text": text}).status_code == 200
    assert len(sent) == 2
    for body in sent:
        assert body["args"]["text"] == text                            # byte-exact, nothing appended
        blob = json.dumps(body["args"], ensure_ascii=False)            # args only: the signed token is opaque bytes
        for leak in ("byKind", "✍️", "🤖", "📋", "lyra", "auto-reply", "order-update", '"by"'):
            assert leak not in blob, (leak, blob[:400])


def test_the_chip_is_built_outside_the_message_body():
    """A structural guard on the screen code: the author chip is appended to `.meta` and is never part of `.mbody`, of
    ORIG (what the translate toggle restores) or of anything the draft editor reads."""
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "app.js"), encoding="utf-8").read()
    i = src.index("function byChip(")
    body = src[i:src.index("\n  function convCard(", i)]
    for forbidden in ("ORIG", ".value", "mbody", "draft"):
        assert forbidden not in body, forbidden
    # the chip's only host is the meta line of the bubble, and the body line next to it never mentions it
    meta = src[src.index("class: 'meta' }, h('b', { text: t(who) })"):][:400]
    assert "byChip(m)" in meta
    assert "byChip" not in src[src.index("class: 'mbody' }, messageBody(bodyText(m))"):][:200]
