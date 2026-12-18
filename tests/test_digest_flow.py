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
    assert rec["approval_needed"] is False and rec["guy_text"]                                         # Lihi decides, not a per-day approval


MORNING = G.parse_ts("2026-12-18T09:00:00+02:00")        # Friday 09:00: Thursday's package


def test_nothing_ever_goes_to_an_agent_only_lihi_gets_the_drafts_next_morning(env):
    """the owner 2026-12-18: 'תשלח לליהי וליהי תחליט מה לשלוח ... תשלח לה מחר בבוקר'."""
    app, store, _, _ = env
    dg = app.extensions["cs"]["digest"]
    dg["build_day"](DAY)
    c = app.test_client()
    assert c.post("/api/digest/outbox", data="{}", content_type="application/json").status_code == 403         # no token
    assert post(c, "/api/digest/outbox", {})["messages"] == []                                             # 17:05: nothing
    dg["log"].t = MORNING - 60
    assert post(c, "/api/digest/outbox", {})["messages"] == []                                             # 08:59: nothing
    dg["log"].t = MORNING
    out = post(c, "/api/digest/outbox", {})["messages"]
    assert sorted(m["to_kind"] for m in out) == ["guy", "lihi"]                                            # never an agent
    lihi = next(m["text"] for m in out if m["to_kind"] == "lihi")
    assert lihi.startswith("ליהי") and "\nMark: שיחה פתוחה מחכה" in lihi and "שיחה נסגרה בלי מענה" in lihi and "\nLyra: " in lihi
    assert len(lihi.split()) < 80 and "4821" not in lihi                                                   # short; the chats are on the card
    assert "*" not in lihi and "בוקר טוב" not in lihi                                                      # the owner 2026-12-04: no bold, no polite opener
    assert post(c, "/api/digest/outbox", {})["messages"] == []                                             # handed out once
    for m in out:
        assert post(c, "/api/digest/ack", {"id": m["id"], "state": "delivered", "proof": "x.png"})["ok"]
    assert all(m["state"] == "delivered" for m in store.get(DAY)["messages"])


def test_a_chat_answered_before_the_morning_is_removed_from_lihis_drafts(env):
    app, store, tickets, _ = env
    dg = app.extensions["cs"]["digest"]
    dg["build_day"](DAY)
    tickets[("rozela", "tA")][1]["conversation"].append({"sig": "z", "who": "us", "at": iso(17, 20), "text": "מחר"})   # mark answered at 17:20
    dg["log"].t = MORNING
    out = post(app.test_client(), "/api/digest/outbox", {})["messages"]
    assert "Mark: אין מה להעיר" in next(m["text"] for m in out if m["to_kind"] == "lihi")
    assert "4821" not in store.get(DAY)["agents"][0]["text"] + "".join(a["text"] for a in store.get(DAY)["agents"])


def test_fridays_package_goes_on_sunday_morning(env):
    app, store, _, _ = env
    dg = app.extensions["cs"]["digest"]
    store.mutate("2026-12-18", lambda _o: {"day": "2026-12-18", "status": "built", "approval_needed": False, "window_lo": 0, "cutoff": 0,
                                           "agents": [{"user": "mark", "name": "Mark", "text": "Mark, 12 replies per hour.", "items": []}],
                                           "messages": []})
    c = app.test_client()
    dg["log"].t = G.parse_ts("2026-12-19T20:00:00+02:00")                                  # Saturday night
    assert post(c, "/api/digest/outbox", {})["messages"] == []
    dg["log"].t = G.parse_ts("2026-12-20T09:00:00+02:00")                                  # Sunday 09:00
    assert [m["to_kind"] for m in post(c, "/api/digest/outbox", {})["messages"] if m["to_kind"] == "lihi"] == ["lihi"]


def test_drafts_are_written_in_lihis_voice_not_guys():
    import digest as D
    assert "AS LIHI" in D.RULES and "talk to Lihi" not in D.RULES and D.APPROVAL_DAYS == 0
    assert "at most 4 short lines" in D.RULES and "no greeting" in D.RULES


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


# ---------------------------------------------------------------- the owner's correction 2026-12-18: language, earned praise, the night shift

def _ts(day, h, m):
    return G.parse_ts("%sT%02d:%02d:00+02:00" % (day, h, m))


class NightLog(Log):
    """Mark works the day; Cris works 17:48-23:06 (her real 17.12 shift) and leaves a rozela chat (tC, 20:00) open."""
    def __init__(self, t):
        super().__init__(t)
        self.ev = [e for e in self.ev if e["u"] == "mark"] + [
            {"u": "mark", "k": "send", "b": "rozela", "t": "x%d" % i, "ts": _ts(DAY, 10, i)} for i in range(30)] + [
            {"u": "cris", "k": "send", "b": "rozela", "t": "c%d" % i, "ts": _ts(DAY, 17, 48) + 600 * i} for i in range(30)] + [
            {"u": "cris", "k": "open", "b": "rozela", "t": "tC", "ts": _ts(DAY, 20, 5)}] + [
            {"u": "paula", "k": "send", "b": "rozela", "t": "l%d" % i, "ts": _ts(DAY, 9, i)} for i in range(20)] + [
            {"u": "paula", "k": "send", "b": "rozela", "t": "n%d" % i, "ts": _ts(DAY, 21, i)} for i in range(6)]

    def events(self, day):
        return self.ev if day == DAY else []

    def presence(self, day):
        return {"mark": {int(_ts(DAY, 10, 0) // 60)}, "cris": {int(_ts(DAY, 20, 0) // 60)}, "paula": {int(_ts(DAY, 21, 0) // 60)}} if day == DAY else {}


class NightUsers:
    def all(self):
        return [{"username": "mark", "display_name": "MARK", "roles": ["agent"], "brands": ["rozela"], "lang": "he"},
                {"username": "cris", "display_name": "Cris", "roles": ["agent"], "brands": ["rozela"], "lang": "en"},
                {"username": "paula", "display_name": "Paula", "roles": ["agent"], "brands": ["rozela"], "lang": "he"}]


class NightCache(Cache):
    def cached_rows(self, b):
        return {"tC": {"id": "tC", "status": "ready", "waiting_since": iso(20, 0)}} if b == "rozela" else {}


@pytest.fixture
def night(tmp_path, monkeypatch):
    tickets = {("rozela", "tC"): ({"id": "tC", "status": "ready", "channel": "whatsapp", "name": "Rina", "phone": "+972501117777"},
                                  {"conversation": [{"sig": "c", "who": "customer", "at": iso(20, 0), "text": "איפה ההזמנה שלי?"}]})}
    monkeypatch.setattr(digest.Builder, "ticket_full", lambda self, b, tid: tickets.get((b, tid), (None, None)))
    monkeypatch.setattr(digest.Builder, "day_stats", lambda self, b, day: {"serviceHours": {}})
    seen = []

    def llm(payload):
        p = json.loads(payload["messages"][0]["content"])
        if "agents" in p:
            return {"content": [{"type": "text", "text": json.dumps({"text": "סיכום"})}]}
        seen.append(p)
        chats = p["left_with_no_reply"] + [c for s in p["shared_by_the_brand"] for c in s["chats"]]
        text = "%s, %s" % (p["agent_first_name"], " ".join("%s (…%s) is waiting." % (c["first"], c["last4"]) for c in chats) or "replies today.")
        return {"content": [{"type": "text", "text": json.dumps({"text": text})}]}
    app = Flask(__name__)
    app.extensions["cs"] = {}
    log = NightLog(_ts(DAY, 17, 6))
    store = digest.DigestStore(str(tmp_path / "digest.json"))
    d = {"api_user": lambda: ({"username": "agent-two", "roles": ["admin"]}, None), "json_error": lambda c, h, l=None: (jsonify({"ok": False}), h),
         "ui_lang": lambda u: "he", "is_manager": lambda u: True, "store": NightUsers(), "quality": None, "log": log, "cache": NightCache(),
         "engines": {"rozela": "x"}, "llm": llm, "digest": store, "secret": SECRET}
    digest.register(app, d)
    return app, store, log, seen


def test_the_night_agent_is_not_in_the_day_run_and_mark_gets_english(night):
    app, store, log, seen = night
    rec = app.extensions["cs"]["digest"]["build_day"](DAY)
    assert [a["user"] for a in rec["agents"]] == ["mark", "paula"]            # Cris is told after HER shift, not at 17:05
    mark = next(p for p in seen if p["agent_first_name"] == "Mark")                        # written in parallel: any order
    assert rec["agents"][0]["lang"] == "en" and mark["lang"] == "en"                         # screen says he; the owner says English


def test_the_evening_run_waits_for_the_shift_to_end_and_rides_in_the_morning_package(night):
    app, store, log, seen = night
    dg = app.extensions["cs"]["digest"]
    dg["build_day"](DAY)
    log.t = _ts(DAY, 23, 30)                                                  # Cris's last action 22:38: idle only 52 min
    assert DAY + "-e" not in dg["due"]()
    log.t = _ts(DAY, 23, 45)
    assert DAY + "-e" in dg["due"]()
    rec = dg["build_day"](DAY + "-e")
    assert rec["slot"] == "evening" and [a["user"] for a in rec["agents"]] == ["cris"]   # Paula's 6 replies at 21:00 = staying late
    assert "Rina (…7777)" in rec["agents"][0]["text"] and rec["guy_text"] == ""
    c = app.test_client()
    assert post(c, "/api/digest/outbox", {})["messages"] == []                # night: nothing
    log.t = _ts("2026-12-18", 9, 0)
    out = post(c, "/api/digest/outbox", {})["messages"]
    lihi = next(m["text"] for m in out if m["to_kind"] == "lihi")
    assert any(l.startswith("Cris (ערב): ") and "שיחה פתוחה מחכה" in l for l in lihi.splitlines()) and "?" not in lihi and "\nMark: " in lihi
    assert "Rina (…7777)" in store.get(DAY + "-e")["agents"][0]["text"]                                   # the full draft is on the card
    assert not any(m["to_kind"] == "agent" for m in out)


def test_nothing_leaves_on_shabbat(night):
    app, store, log, seen = night
    dg = app.extensions["cs"]["digest"]
    dg["build_day"](DAY)
    log.t = _ts("2026-12-18", 17, 0)                                          # Friday 17:00
    assert dg["release"](DAY) == []
    log.t = _ts("2026-12-19", 19, 30)                                         # Saturday night
    assert dg["release"](DAY)


def test_an_agent_told_in_the_day_run_gets_no_second_message_at_night(night):
    app, store, log, seen = night
    dg = app.extensions["cs"]["digest"]
    store.mutate(DAY, lambda _o: {"day": DAY, "status": "built", "agents": [{"user": "cris", "text": "Cris, ..."}], "messages": []})
    log.t = _ts(DAY, 23, 45)
    rec = dg["build_day"](DAY + "-e")
    assert rec["status"] == "no_run"


def test_a_day_and_its_evening_are_one_approval_day(tmp_path):
    st = digest.DigestStore(str(tmp_path / "d.json"))
    for k in ("2026-12-14", "2026-12-14-e", "2026-12-15", "2026-12-15-e"):
        st.mutate(k, lambda _o, k=k: {"day": k, "status": "built", "approved_by": "guy"})
    assert digest.approval_needed(st, "2026-12-16", 3) is True              # 2 days approved, not 4
    st.mutate("2026-12-16", lambda _o: {"day": "2026-12-16", "status": "built", "approved_by": "guy"})
    assert digest.approval_needed(st, "2026-12-17", 3) is False
    assert digest.approval_needed(st, "2026-12-16-e", 3) is True               # its own day does not count for itself


def test_lihis_line_is_built_from_the_numbers_not_written():
    import digest as D
    a = {"verdicts": ["low_output", "sends_drafts_unread"], "praise": [], "metrics": {"per_hour": 27.1, "untouched_pct": 84},
         "items": [{"kind": "closed"}, {"kind": "closed"}, {"kind": "open"}]}
    line = D.agent_line(a, {"per_hour": 68.2, "untouched_pct": 68})
    assert line == "קצב 27.1 לשעה מול 68.2 בצוות; 84% נשלחו בלי שום עריכה מול 68% בצוות; 2 שיחות נסגרו בלי מענה להודעה האחרונה; שיחה פתוחה מחכה"


def test_a_build_that_ran_out_of_time_is_not_stored_as_nothing_to_say(env, monkeypatch):
    """2026-12-18 live: build_timeout 272/272 was stored as an empty evening and never retried."""
    app, store, _, _ = env
    dg = app.extensions["cs"]["digest"]
    monkeypatch.setattr(digest, "BUILD_BUDGET_S", -1)                      # every verification is past the deadline
    r1 = dg["build_day"](DAY)
    assert r1["status"] == "retry" and r1["why_retry"] == "build_timeout" and store.get(DAY) is None
    assert dg["build_day"](DAY)["retry"] == 2 and store.get(DAY) is None
    assert dg["build_day"](DAY)["status"] == "built" and store.get(DAY)["dropped"]["build_timeout"]   # the 3rd is kept
    monkeypatch.setattr(digest, "BUILD_BUDGET_S", 900)
    rec = dg["build_day"](DAY, force=True)
    assert "build_timeout" not in rec["dropped"] and rec["found"] >= 2                                 # a complete build replaces it


def test_guys_summary_is_only_verified_numbers_and_refuses_an_interpretation(env):
    import digest as D
    app, store, _, _ = env
    rec = app.extensions["cs"]["digest"]["build_day"](DAY)
    g = rec["guy_text"]
    assert g and D.guy_text_ok(g) == []
    assert "Mark: " in g and "שיחה אחת פתוחה מחכה" in g and "פאולה: " in g and "נסגרה בלי מענה להודעה האחרונה" in g
    bad = g + "\nעמית: 39 תשובות; עורך הרבה ומוציא מעט"
    assert D.guy_text_ok(bad) == ["עמית: 39 תשובות; עורך הרבה ומוציא מעט"]
    assert D.guy_text_ok("Lyra שולחת טיוטות בלי לקרוא: 84% יצאו בלי שום עריכה") != []
    assert D.guy_text_ok("Mark באמת טוב: 128 תשובות לשעה") != []


def test_an_interpretive_summary_never_reaches_guy(env, monkeypatch):
    import digest as D
    app, store, _, _ = env
    monkeypatch.setattr(D, "guy_text_of", lambda rec, prev=None: "עמית: 39 תשובות; כלומר עורך הרבה ומוציא מעט")
    rec = app.extensions["cs"]["digest"]["build_day"](DAY)
    assert rec["guy_text"] == "" and not any(m["to_kind"] == "guy" for m in rec["messages"])
