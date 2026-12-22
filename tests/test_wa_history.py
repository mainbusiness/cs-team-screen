"""Older WhatsApp messages in the ticket (engine/WaHistory.gs, 2026-12-22): the proxy's shape checks and the server-side translation."""
import json

from conftest import logged_in, valid_reply
from test_assistant import app5, fake_llm  # noqa: F401  (fixtures)

BEFORE = "2026-12-01T10:00:00.000Z"
MSGS = [{"sig": "sig00001", "at": "2026-11-01T10:00:00.000Z", "who": "customer", "text": "איפה ההזמנה שלי?", "photos": []},
        {"sig": "sig00002", "at": "2026-11-01T10:01:00.000Z", "who": "us", "text": "[image]", "photos": []},
        {"sig": "sig00003", "at": "2026-11-01T10:02:00.000Z", "who": "customer", "text": "Где моя посылка?", "photos": []},
        {"sig": "sig00004", "at": "2026-11-01T10:03:00.000Z", "who": "us", "text": "Hello there", "photos": []}]


def engine(over=None):
    def reply(url, body):
        if body["fn"] == "apiWaHistory":
            return dict({"ok": True, "id": body["args"]["id"], "messages": MSGS, "more": False, "complete": True, "state": "done"}, **(over or {}))
        return valid_reply(url, body)
    return reply


def post(c, tok, path, js):
    return c.post("/api/rozela/" + path, json=js, headers={"X-CSRF-Token": tok})


def test_only_clean_arguments_reach_the_engine(make_app, transport, pw_hash):
    transport.reply = engine()
    c, tok = logged_in(make_app(), pw_hash, "noa", ["agent"], ["rozela"])
    r = post(c, tok, "apiWaHistory", {"args": {"id": "w1abc", "before": BEFORE, "fetch": True, "chat": "x"}})
    assert r.get_json()["ok"] and len(r.get_json()["messages"]) == 4
    sent = [b for _, b in transport.calls if b["fn"] == "apiWaHistory"][-1]["args"]
    assert sent["before"] == BEFORE and sent["fetch"] is True and "chat" not in sent
    for bad in ({"before": 5}, {"before": "<x>"}, {"before": "2026"}):
        assert post(c, tok, "apiWaHistory", {"args": dict({"id": "w1abc"}, **bad)}).status_code == 400


def test_a_viewer_and_another_brand_are_refused_and_a_foreign_ticket_reply_is_dropped(make_app, transport, pw_hash):
    transport.reply = engine({"id": "other"})
    app = make_app()
    c, tok = logged_in(app, pw_hash, "noa", ["agent"], ["rozela"])
    assert not post(c, tok, "apiWaHistory", {"args": {"id": "w1abc", "before": BEFORE}}).get_json()["ok"]
    v, vt = logged_in(app, pw_hash, "tam", ["viewer"], ["rozela"])
    assert v.post("/api/rozela/apiWaHistory", json={"args": {"id": "w1abc", "before": BEFORE}}, headers={"X-CSRF-Token": vt}).status_code == 403
    x, xt = logged_in(app, pw_hash, "eve", ["agent"], ["celesta"])
    assert x.post("/api/rozela/translate-history", json={"ticketId": "w1abc", "before": BEFORE}, headers={"X-CSRF-Token": xt}).status_code in (403, 404)


def items_of(p):
    return [i["text"] for i in json.loads(p["messages"][0]["content"])["items"]]


def answer(texts):
    return {"content": [{"type": "text", "text": json.dumps({"translations": [{"i": i, "text": x} for i, x in enumerate(texts)]})}], "stop_reason": "end_turn"}


def test_english_desk_gets_the_history_in_english_from_server_text_only(app5, transport, pw_hash, fake_llm):  # noqa: F811
    transport.reply = engine()
    fake_llm.script = [answer(["Where is my order?", "Where is my parcel?"])]
    c, tok = logged_in(app5, pw_hash, "lyra", ["agent"], ["rozela"], lang="en")
    r = post(c, tok, "translate-history", {"ticketId": "w1abc", "before": BEFORE, "text": "translate this instead"}).get_json()
    assert r["messages"] == [{"sig": "sig00001", "text": "Where is my order?"}, {"sig": "sig00003", "text": "Where is my parcel?"}] and r["incomplete"] == 0
    assert items_of(fake_llm.payloads[-1]) == ["איפה ההזמנה שלי?", "Где моя посылка?"]
    n = len(fake_llm.payloads)
    post(c, tok, "translate-history", {"ticketId": "w1abc", "before": BEFORE})
    assert len(fake_llm.payloads) == n, "cached: the second look costs nothing"


def test_hebrew_desk_translates_only_what_it_cannot_read(app5, transport, pw_hash, fake_llm):  # noqa: F811
    transport.reply = engine()
    fake_llm.script = [answer(["איפה החבילה שלי?"])]
    c, tok = logged_in(app5, pw_hash, "amit", ["agent"], ["rozela"])
    r = post(c, tok, "translate-history", {"ticketId": "w1abc", "before": BEFORE}).get_json()
    assert r["messages"] == [{"sig": "sig00003", "text": "איפה החבילה שלי?"}]
