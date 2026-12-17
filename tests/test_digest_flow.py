"""The end-of-day message, end to end on fakes: build -> the owner approves -> the Mac takes the outbox -> acks.
Failing cases: nothing leaves before approval; a chat answered after the build is removed before sending; a message is handed out once."""
import json
from datetime import date

import pytest
from flask import Flask, jsonify

import digest
import digest_gates as G

DAY = "2026-12-17"
SCH = G.schedule(date(2026, 12, 17))
SECRET = "s" * 40


def iso(h, m):
    return "2026-12-17T%02d:%02d:00+02:00" % (h, m)


class Log:
    def __init__(self, t):
        self.t = t
        self.ev = [{"u": "mark", "k": "open", "b": "rozela", "t": "tA", "ts": G.parse_ts(iso(12, 0))},
                   {"u": "paula", "k": "close", "b": "celesta", "t": "tB", "ts": G.parse_ts(iso(13, 0))}]

    def clock(self):
        return self.t

    def events(self, day):
        return self.ev

    def presence(self, day):
        return {"mark": {540}, "paula": {541}, "lyra": {542}}           # ActivityLog.presence's real shape


class Users:
    def all(self):
        return [{"username": "mark", "display_name": "Mark", "roles": ["agent"], "brands": ["rozela"], "lang": "en"},
                {"username": "lyra", "display_name": "Lyra", "roles": ["agent"], "brands": ["rozela"], "lang": "en"},
                {"username": "paula", "display_name": "פאולה", "roles": ["agent"], "brands": ["celesta"], "lang": "he"},
                {"username": "agent-two", "display_name": "ליהי", "roles": ["admin", "user-manager"], "brands": ["rozela", "celesta"]}]


class Cache:
    def cached_rows(self, b):
        return {"tA": {"id": "tA", "status": "ready", "waiting_since": iso(11, 40)}} if b == "rozela" else {}

    def sync_if_older(self, *a):
        return 0


TICKETS = {
    ("rozela", "tA"): ({"id": "tA", "status": "ready", "channel": "whatsapp", "name": "Dana Levi", "phone": "+972501234821"},
                       {"conversation": [{"sig": "a", "who": "customer", "at": iso(11, 40), "text": "מתי זה מגיע?"}]}),
    ("celesta", "tB"): ({"id": "tB", "status": "done", "channel": "whatsapp", "name": "מיכל כהן", "phone": "+972501113302", "handled_at": iso(13, 0)},
                        {"conversation": [{"sig": "b", "who": "customer", "at": iso(12, 0), "text": "תבטל לי את המנוי"}],
                         "dondy_close": {"rid": "close-1", "at": iso(13, 0)}, "_snapshotAt": iso(13, 0)}),
}


def fake_llm(payload):
    p = json.loads(payload["messages"][0]["content"])
    if "agents" in p:
        return {"content": [{"type": "text", "text": json.dumps({"text": "גיא, היום נשארו 2 שיחות בלי מענה."})}]}
    chats = p["left_with_no_reply"] + p["promises_not_kept"] + [c for s in p["shared_by_the_brand"] for c in s["chats"]]
    name = p["agent_first_name"]
    if not chats:
        return {"content": [{"type": "text", "text": json.dumps({"text": ""})}]}
    cites = " ".join("%s (…%s)" % (c["first"], c["last4"]) for c in chats)
    text = ("Hey %s, before you log off: no reply yet to %s. First thing tomorrow please." % (name, cites) if p["lang"] == "en"
            else "%s היי, לפני שאת סוגרת: נשארה בלי מענה %s. מחר בבוקר זה הדבר הראשון." % (name, cites))
    return {"content": [{"type": "text", "text": json.dumps({"text": text})}]}


@pytest.fixture
def env(tmp_path, monkeypatch):
    tickets = {k: (dict(t), json.loads(json.dumps(e))) for k, (t, e) in TICKETS.items()}
    monkeypatch.setattr(digest.Builder, "ticket_full", lambda self, b, tid: tickets.get((b, tid), (None, None)))
    monkeypatch.setattr(digest.Builder, "day_stats", lambda self, b, day: {"serviceHours": {}})
    app = Flask(__name__)
    app.extensions["cs"] = {}
    log = Log(SCH["run_at"])
    store = digest.DigestStore(str(tmp_path / "digest.json"))
    roles = {"user": {"username": "agent-two", "roles": ["admin", "user-manager"]}}
    d = {"api_user": lambda: (roles["user"], None), "json_error": lambda c, h, l=None: (jsonify({"ok": False, "error": c}), h),
         "ui_lang": lambda u: "he", "is_manager": lambda u: True, "store": Users(), "quality": None, "log": log, "cache": Cache(),
         "engines": {"rozela": "x", "celesta": "y"}, "llm": fake_llm, "digest": store, "secret": SECRET}
    digest.register(app, d)
    return app, store, tickets, roles


def post(c, path, body):
    return c.post(path, data=json.dumps(body), content_type="application/json", headers={"X-Digest-Token": SECRET}).get_json()


def test_build_attributes_and_writes(env):
    app, store, _, _ = env
    rec = app.extensions["cs"]["digest"]["build_day"](DAY)
    by = {a["user"]: a for a in rec["agents"]}
    assert by["mark"]["items"][0]["mode"] == "personal" and "Dana (…4821)" in by["mark"]["text"]        # opened and left
    assert by["paula"]["items"][0]["kind"] == "closed" and "מיכל (…3302)" in by["paula"]["text"]        # closed with no reply
    assert by["lyra"]["text"] == ""                                                                     # clean day: no message
    assert rec["approval_needed"] is True and rec["guy_text"]


def test_nothing_leaves_before_approval_then_each_message_once(env):
    app, store, _, _ = env
    app.extensions["cs"]["digest"]["build_day"](DAY)
    c = app.test_client()
    assert post(c, "/api/digest/outbox", {"day": DAY})["messages"] == []
    assert c.post("/api/digest/outbox", data="{}", content_type="application/json").status_code == 403         # no token
    assert post(c, "/api/digest/approve", {"day": DAY, "by": "guy-chat"})["ok"]
    out = post(c, "/api/digest/outbox", {"day": DAY})["messages"]
    kinds = sorted(m["to_kind"] for m in out)
    assert kinds == ["agent", "agent", "guy", "lihi"]
    assert "Dana (…4821)" in next(m["text"] for m in out if m["to_kind"] == "lihi")
    assert post(c, "/api/digest/outbox", {"day": DAY})["messages"] == []                                   # handed out once
    for m in out:
        assert post(c, "/api/digest/ack", {"id": m["id"], "state": "delivered", "proof": "x.png"})["ok"]
    rec = store.get(DAY)
    assert all(m["state"] == "delivered" for m in rec["messages"])


def test_a_chat_answered_after_the_build_is_removed_before_sending(env):
    app, store, tickets, _ = env
    app.extensions["cs"]["digest"]["build_day"](DAY)
    c = app.test_client()
    post(c, "/api/digest/approve", {"day": DAY, "by": "guy-chat"})
    tickets[("rozela", "tA")][1]["conversation"].append({"sig": "z", "who": "us", "at": iso(17, 20), "text": "מחר"})   # mark answered at 17:20
    out = post(c, "/api/digest/outbox", {"day": DAY})["messages"]
    assert out == []                                                       # approval days: the changed day goes back to Guy
    rec = store.get(DAY)
    mark = next(m for m in rec["messages"] if m["id"].endswith(":mark"))
    assert mark["state"] == "skipped" and not rec["approved_by"]
    post(c, "/api/digest/approve", {"day": DAY, "by": "guy-chat"})
    out = post(c, "/api/digest/outbox", {"day": DAY})["messages"]
    assert not any(m["id"].endswith(":mark") for m in out)
    assert "4821" not in next(m["text"] for m in out if m["to_kind"] == "lihi")


def test_after_the_approval_days_it_goes_out_by_itself(env, monkeypatch):
    app, store, _, _ = env
    for dd in ("2026-12-14", "2026-12-15", "2026-12-16"):
        store.mutate(dd, lambda _o, dd=dd: {"day": dd, "status": "built", "approved_by": "guy", "agents": [], "messages": []})
    rec = app.extensions["cs"]["digest"]["build_day"](DAY)
    assert rec["approval_needed"] is False
    out = post(app.test_client(), "/api/digest/outbox", {"day": DAY})["messages"]
    assert len(out) == 4


def test_no_run_on_saturday_or_when_nobody_is_on_shift(env):
    app, store, _, _ = env
    assert app.extensions["cs"]["digest"]["build_day"]("2026-12-19")["status"] == "no_run"


def test_only_guy_or_an_admin_approves_on_the_board(env):
    app, store, _, roles = env
    app.extensions["cs"]["digest"]["build_day"](DAY)
    roles["user"] = {"username": "mark", "roles": ["agent"]}
    c = app.test_client()
    assert c.post("/api/dash/digest/approve", json={"day": DAY}).status_code == 403


def test_record_route_needs_the_token(env):
    app, store, _, _ = env
    app.extensions["cs"]["digest"]["build_day"](DAY)
    c = app.test_client()
    assert c.post("/api/digest/record", json={"day": DAY}).status_code == 403
    assert post(c, "/api/digest/record", {"day": DAY})["rec"]["status"] == "built"


def test_production_reads_the_secret_from_the_environment(monkeypatch, tmp_path):
    """wsgi.py passes only DASH_SNAPSHOT_THREAD: the secret must come from the env, or every Mac call is refused."""
    import app as A
    monkeypatch.setenv("DIGEST_SECRET", "e" * 40)
    a = A.create_app({"MOCK_ENGINE": True, "SECRET_KEY": "k" * 40, "TOKEN_SECRET": "t" * 40, "USERS_PATH": str(tmp_path / "u.json"),
                      "CACHE_BASE": str(tmp_path), "COOKIE_SECURE": False})
    c = a.test_client()
    assert c.post("/api/digest/record", json={"day": DAY}, headers={"X-Digest-Token": "e" * 40}).status_code == 200
    assert c.post("/api/digest/record", json={"day": DAY}, headers={"X-Digest-Token": "x" * 40}).status_code == 403


def test_the_model_gets_room_to_think_before_the_json():
    """2026-12-17 live: Opus spent 435 of 615 output tokens thinking; max_tokens 700 cut the JSON -> Mark got no message."""
    import digest as D
    seen = {}

    def fake(p):
        seen.update(p)
        return {"content": [{"type": "text", "text": '{"text": "x"}'}]}
    D._call_llm(fake, "s", {})
    assert seen["max_tokens"] >= 2000


def test_the_writer_is_told_closed_is_only_the_last_message():
    import digest as D
    assert "For ANY chat, never write that nobody answered" in D.RULES
    assert "אל תקרא לשיחה סגורה 'פתוחה'" in D.GUY_STYLE
