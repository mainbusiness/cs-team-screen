"""Save Lab on the managers' board (Owner, 2026-11-28: "ושים גם בממשק המנהלים שיהיה לנו בקרה על זה, לראות את הנתונים של זה").
Contract: deliverables/save_lab_spec.md §3. apiSaveLab (admin + viewer read) -> /api/dash/save-lab (cached, read in the background, normalized);
apiSaveLabArm (admin only: pause / resume / activate) through the proxy, which drops the brand's cached copy. apiSaveLabSet is never reachable."""
import json
from datetime import datetime, timezone

import pytest

import dashboard as D
import engine_proxy
import mock_engine
from conftest import call, logged_in, valid_reply


def lab_engine(calls, absent=(), bare=(), nosubs=()):
    """A fake engine holding the mock fixtures (shaped exactly like §3); arm actions change its state like the real one."""
    now = datetime.now(timezone.utc)
    labs = {b: mock_engine.build_save_lab(b, now) for b in ("rozela", "celesta", "apexmen")}
    me = mock_engine.MockEngines.__new__(mock_engine.MockEngines)
    me.save_lab, me.save_lab_audit = labs, []
    me._now = lambda: "2026-11-28T10:00:00Z"

    def reply(url, body):
        fn, a = body["fn"], dict(body.get("args") or {})
        if fn not in ("apiSaveLab", "apiSaveLabArm"):
            return valid_reply(url, body)
        b = a.get("brand")
        calls.append((fn, b, a.get("armId"), a.get("action")))
        if b in absent:
            return {"ok": False, "error": "unauthorized", "fn": fn, "rid": body["rid"]}
        if b in bare:
            return {"ok": True, "fn": fn, "rid": body["rid"]}
        if b in nosubs or b == "selera":
            return {"ok": False, "error": "no_subscriptions", "fn": fn, "rid": body["rid"]}
        out = (me.apiSaveLab if fn == "apiSaveLab" else me.apiSaveLabArm)(b, a, {"user": "x"})
        return dict(out, fn=fn, rid=body["rid"])
    reply.me = me
    return reply


def drain(app):
    app.extensions["cs"]["savelab_drain"]()


def board(c, app, q=""):
    c.get("/api/dash/save-lab" + q)
    drain(app)
    return c.get("/api/dash/save-lab").get_json()


def test_the_fn_table_read_for_admin_and_viewer_write_for_admin_only_and_no_routine_job():
    roles, keys = engine_proxy.FN_TABLE["apiSaveLab"]
    assert roles == ("admin", "viewer") and keys == () and "apiSaveLab" in engine_proxy.READ_FNS and "apiSaveLab" in engine_proxy.VIEWER_FNS
    roles, keys = engine_proxy.FN_TABLE["apiSaveLabArm"]
    assert roles == ("admin",) and set(keys) == {"armId", "action"} and "apiSaveLabArm" not in engine_proxy.READ_FNS
    assert "apiSaveLabSet" not in engine_proxy.FN_TABLE and "apiSaveLabSet" not in engine_proxy.INTERNAL_FNS   # the daily routine's job, never the browser


@pytest.mark.parametrize("args", [{"armId": "o_p40", "action": "delete"}, {"armId": "../etc", "action": "pause"}, {"armId": "", "action": "pause"},
                                  {"armId": "x" * 25, "action": "pause"}, {"armId": "O_P40", "action": "pause"}, {"action": "pause"}, {"armId": "o_p40"},
                                  {"armId": ["o_p40"], "action": "pause"}])
def test_arm_args_outside_the_three_actions_never_leave_flask(app, pw_hash, transport, args):
    calls = []
    transport.reply = lab_engine(calls)
    c, tok = logged_in(app, pw_hash, "boss", ["admin"], ["rozela"])
    r = call(c, tok, "rozela", "apiSaveLabArm", args)
    assert r.status_code == 400 and calls == []


@pytest.mark.parametrize("roles", [["agent"], ["user-manager"]])
def test_an_agent_or_user_manager_sees_nothing_and_never_reaches_the_engine(app, pw_hash, transport, roles):
    calls = []
    transport.reply = lab_engine(calls)
    c, tok = logged_in(app, pw_hash, "agent-x", roles, ["rozela"])
    assert c.get("/api/dash/save-lab").status_code == 403
    assert call(c, tok, "rozela", "apiSaveLab", {}).status_code == 403
    assert call(c, tok, "rozela", "apiSaveLabArm", {"armId": "o_p40", "action": "pause"}).status_code == 403
    assert calls == []


def test_the_viewer_reads_the_board_but_every_control_is_refused_before_the_engine(app, pw_hash, transport):
    calls = []
    transport.reply = lab_engine(calls)
    c, tok = logged_in(app, pw_hash, "analyst", ["viewer"], ["rozela"])
    o = board(c, app)
    assert o["ok"] and o["can_control"] is False and o["brands"]["rozela"]["data"]["on"] is True
    before = len(calls)
    for action in ("pause", "resume", "activate"):
        r = call(c, tok, "rozela", "apiSaveLabArm", {"armId": "o_p40", "action": action})
        assert r.status_code == 403 and r.get_json()["error"] == "forbidden_role"
    assert len(calls) == before and transport.reply.me.save_lab_audit == []
    c.get("/api/dash/save-lab?refresh=1")                      # a viewer never forces an engine re-read
    drain(app)
    assert len(calls) == before


def test_the_board_reads_in_the_background_normalizes_and_hides_a_brand_without_subscriptions(app, pw_hash, transport):
    calls = []
    transport.reply = lab_engine(calls, absent=("apexmen",), nosubs=("velora",))
    c, _ = logged_in(app, pw_hash, "boss", ["admin"], ["rozela", "celesta", "apexmen", "velora"])
    first = c.get("/api/dash/save-lab").get_json()
    assert first["ok"] and first["busy"] and all(v["data"] is None for v in first["brands"].values())   # "reading", never empty tables as data
    drain(app)
    o = c.get("/api/dash/save-lab").get_json()
    assert o["can_control"] is True and o["thin_n"] == 30 and not o["busy"]
    assert "velora" not in o["brands"] and o["brands"]["apexmen"]["state"] == "not_deployed"       # no subscriptions: not drawn at all
    ce = o["brands"]["celesta"]["data"]
    assert ce["on"] is False and ce["switch"] is False
    r = o["brands"]["rozela"]["data"]
    assert r["ver"] == 1 and r["on"] and r["switch"] and r["loop"] is False and r["price_ils"] == 160.65
    assert [g["key"] for g in r["segments"]] == mock_engine.SL_SEGMENTS
    assert r["weekly"][0]["week"] == "2026-W48"                                                              # newest week first
    assert r["weekly"][0]["promoted"] == [{"arm": "o_p40", "segment": "calm|not_aware", "kind": "offer"}]
    g = next(x for x in r["segments"] if x["key"] == "calm|not_aware")
    assert g["temper"] == "calm" and g["reason"] == "not_aware" and g["n_open"] == 7
    arm = next(a for a in g["offer_arms"] if a["id"] == "o_p40")
    assert arm == {"id": "o_p40", "label_he": "40% על ההזמנה הבאה", "kind": "offer", "spec": {"type": "percent", "value": 40.0, "cycles": 1},
                   "status": "live", "weight": 0.55, "n": 79, "n_ripe14": 59, "kept": 29, "paused": 6, "lost": 40, "stuck": 4, "save_rate": 44.3,
                   "net_value_ils": 27.9, "p_best": 0.88, "override_n": 3, "since": "2026-11-20"}
    assert next(a for a in g["offer_arms"] if a["id"] == "o_p30x3")["blocked_reason"] == "multi_cycle_not_executable"
    assert next(a for a in g["word_arms"] if a["id"] == "w_gain")["spec"] == {"instruction_he": "לפתוח במה שהלקוח מקבל במנוי, ורק אחרי זה להציע."}
    assert r["challengers_today"] == [{"id": "w_c1128a1b2", "segment": "calm|not_aware", "state": "live",
                                       "text_he": "לפתוח במשפט אחד שמסביר מה הלקוח מקבל במנוי, בלי לחץ, ורק אז להציע."}]


def test_a_number_that_is_not_a_number_is_dropped_never_shown_as_zero():
    o = D.savelab_norm({"on": True, "segments": [{"key": "k", "temper": "Regular!", "reason": "expensive", "n_open": -1, "offer_arms": [
        {"id": "a1", "status": "weird", "weight": 1.5, "n": "40", "save_rate": 144, "p_best": True, "net_value_ils": float("nan"),
         "spec": {"type": "percent", "value": 140, "cycles": 0}, "blocked_reason": "<script>"},
        {"id": "bad id!", "status": "live"}, "junk"], "word_arms": {"not": "a list"}}, "junk"], "weekly": [{"week": "2026-11-27"}],
        "challengers_today": [{"status": "error: boom", "text_he": ""}, 5], "price_ils": -3})
    g = o["segments"][0]
    assert g["temper"] == "" and g["reason"] == "expensive" and g["n_open"] is None and g["word_arms"] == []
    assert [a["id"] for a in g["offer_arms"]] == ["a1"]
    a = g["offer_arms"][0]
    assert a["status"] == "unknown" and a["weight"] is None and a["n"] is None and a["save_rate"] is None and a["p_best"] is None and a["net_value_ils"] is None
    assert a["spec"] == {"type": "percent", "value": None, "cycles": None} and a["label_he"] == "a1" and a["blocked_reason"] == "other"
    assert o["weekly"] == [] and o["challengers_today"] == [{"id": "", "segment": "", "text_he": "", "state": "error"}] and o["price_ils"] is None


@pytest.mark.parametrize("bad", [{"ok": True}, {"ok": True, "on": "yes", "segments": []}, {"ok": True, "on": True, "segments": {}},
                                 {"ok": True, "on": True, "segments": [], "brand": "celesta"}])
def test_a_reply_that_is_not_this_brands_lab_is_never_drawn(app, pw_hash, transport, bad):
    transport.reply = lambda url, body: dict(bad, fn=body["fn"], rid=body["rid"]) if body["fn"] == "apiSaveLab" else valid_reply(url, body)
    c, tok = logged_in(app, pw_hash, "boss", ["admin"], ["rozela"])
    assert call(c, tok, "rozela", "apiSaveLab", {}).get_json()["ok"] is False


def test_an_arm_reply_must_name_this_arm_and_its_status():
    ok = engine_proxy.SCHEMAS["apiSaveLabArm"]
    a = {"armId": "o_p40", "action": "pause"}
    assert ok({"ok": True, "armId": "o_p40", "status": "paused"}, a)                         # engine/SaveLab.gs apiSaveLabArm
    assert not ok({"ok": True}, a) and not ok({"ok": True, "armId": "o_p35", "status": "paused"}, a) and not ok({"ok": True, "armId": "o_p40", "status": "gone"}, a)


def test_admin_pause_resume_activate_change_the_engine_and_the_next_read_shows_it(app, pw_hash, transport):
    calls = []
    transport.reply = lab_engine(calls)
    now = [1_800_000_000.0]
    app.extensions["cs"]["activity"]["log"].clock = lambda: now[0]
    c, tok = logged_in(app, pw_hash, "boss", ["admin"], ["rozela"])
    board(c, app)
    reads = lambda: sum(1 for x in calls if x[0] == "apiSaveLab")
    n0 = reads()
    now[0] += 5
    board(c, app)
    assert reads() == n0                                                       # cached between writes

    def status(o, arm):
        return {a["id"]: a["status"] for g in o["brands"]["rozela"]["data"]["segments"] for a in g["offer_arms"] + g["word_arms"]}[arm]

    r = call(c, tok, "rozela", "apiSaveLabArm", {"armId": "o_p40", "action": "pause"}).get_json()
    assert r["ok"] and r["armId"] == "o_p40" and r["status"] == "paused"
    mid = c.get("/api/dash/save-lab").get_json()                               # while the re-read runs: the engine's answer is already in the copy
    assert status(mid, "o_p40") == "paused"
    o = board(c, app)
    assert reads() == n0 + 1 and status(o, "o_p40") == "paused"               # the write dropped the cached copy: the next read asks the engine
    assert call(c, tok, "rozela", "apiSaveLabArm", {"armId": "o_p40", "action": "resume"}).get_json()["status"] == "live"
    r = call(c, tok, "rozela", "apiSaveLabArm", {"armId": "o_p35", "action": "activate"}).get_json()
    assert r["ok"] and r["status"] == "live"
    assert status(board(c, app), "o_p35") == "live"
    refused = call(c, tok, "rozela", "apiSaveLabArm", {"armId": "o_p30x3", "action": "activate"}).get_json()   # not executable: refused by code
    assert refused["ok"] is False and refused["error"] == "arm_refused"
    assert call(c, tok, "rozela", "apiSaveLabArm", {"armId": "o_control", "action": "pause"}).get_json()["error"] == "bad_state"   # only a live arm pauses
    assert transport.reply.me.save_lab_audit == [("rozela", "x", "o_p40", "pause"), ("rozela", "x", "o_p40", "resume"), ("rozela", "x", "o_p35", "activate")]


def test_the_mock_lab_matches_the_engine_shape():
    """engine/SaveLab.gs apiSaveLab field list, so a preview never shows something the engine will not send."""
    lab = mock_engine.build_save_lab("rozela", datetime.now(timezone.utc))
    assert {"ver", "on", "updated_at", "segments", "weekly", "challengers_today"} <= set(lab)
    assert set(lab) - {"ver", "on", "updated_at", "segments", "weekly", "challengers_today"} <= {"ok", "brand", "rev", "switch", "loop", "guard", "price_ils"}
    arm_keys = {"id", "label_he", "kind", "spec", "status", "weight", "n", "n_ripe14", "kept", "paused", "lost", "stuck", "save_rate", "net_value_ils",
                "p_best", "override_n", "since"}
    for g in lab["segments"]:
        assert set(g) == {"key", "temper", "reason", "n_open", "offer_arms", "word_arms"}
        for a in g["offer_arms"] + g["word_arms"]:
            assert set(a) - {"blocked_reason"} == arm_keys and a["status"] in engine_proxy.SAVE_LAB_STATUSES and engine_proxy.SAVE_LAB_ARM_RE.match(a["id"])
    # an arm's status is the arm's, the same in every segment (only weight / numbers differ)
    st = {}
    for g in lab["segments"]:
        for a in g["offer_arms"] + g["word_arms"]:
            assert st.setdefault(a["id"], a["status"]) == a["status"], a["id"]
    assert all(set(w) == {"week", "promoted", "retired", "note"} for w in lab["weekly"])
    assert all(set(x) == {"id", "segment", "text_he", "status"} for x in lab["challengers_today"])
    json.dumps(lab)
