"""'🤖 תיקון לבוט היום' (2026-12-18) on the managers' board: the proxy half. Contract (engine, built by another agent): apiBotReview {} and
apiBotReviewVersion {version} are reads for the managers + the read-only viewer; apiBotReviewDecide {version, decision, note?} is a WRITE for the
managers only (admin, user-manager), never the viewer and never an agent. Pinned here: the fn table, the walls before the engine (zero engine
calls on a refusal), the argument rebuild, the reply schemas (a bare {ok:true} is never "no review"; another brand's record is never shown)."""
import pytest

import engine_proxy
from conftest import call, logged_in, store_of, valid_reply

REC = {"version": 7, "brand": "rozela", "status": "proposed", "promptText": "p", "changes": [{"id": "c1", "before": "a", "after": "b", "proofs": []}]}


def engine_calls(transport, fn):
    return [b for _, b in transport.calls if b["fn"] == fn]


def test_the_fn_table_reads_for_managers_and_viewer_the_decision_for_managers_only():
    assert engine_proxy.FN_TABLE["apiBotReview"] == (("admin", "user-manager", "viewer"), ())
    assert engine_proxy.FN_TABLE["apiBotReviewVersion"] == (("admin", "user-manager", "viewer"), ("version",))
    roles, keys = engine_proxy.FN_TABLE["apiBotReviewDecide"]
    assert roles == ("admin", "user-manager") and set(keys) == {"version", "decision", "note"}
    assert {"apiBotReview", "apiBotReviewVersion"} <= engine_proxy.VIEWER_FNS and "apiBotReviewDecide" not in engine_proxy.VIEWER_FNS
    assert {"apiBotReview", "apiBotReviewVersion"} <= engine_proxy.READ_FNS and "apiBotReviewDecide" not in engine_proxy.READ_FNS


def test_an_agent_reaches_none_of_them_and_the_engine_is_never_called(app, pw_hash, transport):
    c, tok = logged_in(app, pw_hash, "agent-x", ["agent"], ["rozela"])
    for fn, args in (("apiBotReview", {}), ("apiBotReviewVersion", {"version": 6}), ("apiBotReviewDecide", {"version": 7, "decision": "approved"})):
        r = call(c, tok, "rozela", fn, args)
        assert r.status_code == 403 and r.get_json()["error"] == "forbidden_role", fn
    assert transport.calls == []


def test_the_viewer_reads_but_the_decision_is_refused_before_the_engine(app, pw_hash, transport):
    c, tok = logged_in(app, pw_hash, "analyst", ["viewer"], ["rozela"])
    assert call(c, tok, "rozela", "apiBotReview").status_code == 200
    assert call(c, tok, "rozela", "apiBotReviewVersion", {"version": 6}).status_code == 200
    n = len(transport.calls)
    for d in ("approved", "rejected"):
        r = call(c, tok, "rozela", "apiBotReviewDecide", {"version": 7, "decision": d, "note": "לא טוב"})
        assert r.status_code == 403 and r.get_json()["error"] == "forbidden_role"
    assert len(transport.calls) == n and not engine_calls(transport, "apiBotReviewDecide")


def test_a_view_only_brand_is_read_only_for_an_admin_too(app, pw_hash, transport):
    c, tok = logged_in(app, pw_hash, "boss2", ["admin"], ["celesta"])
    store_of(app).update("test", "boss2", lambda rec, _all: rec.update(view_brands=["rozela"]), "user_updated")
    assert call(c, tok, "rozela", "apiBotReview").status_code == 200
    r = call(c, tok, "rozela", "apiBotReviewDecide", {"version": 7, "decision": "approved"})
    assert r.status_code == 403 and not engine_calls(transport, "apiBotReviewDecide")


@pytest.mark.parametrize("roles", [["admin"], ["user-manager"], ["admin", "user-manager"]])
def test_a_manager_decides_and_the_args_are_rebuilt(app, pw_hash, transport, roles):
    transport.reply = lambda url, body: dict(valid_reply(url, body), ok=True)
    c, tok = logged_in(app, pw_hash, "mgr", roles, ["rozela"])
    r = call(c, tok, "rozela", "apiBotReviewDecide", {"version": 7, "decision": "approved", "note": "   ", "evil": "x", "decided_by": "guy"})
    assert r.status_code == 200 and r.get_json()["ok"] is True
    a = engine_calls(transport, "apiBotReviewDecide")[-1]["args"]
    assert a == {"version": 7, "decision": "approved", "brand": "rozela"} or {k: v for k, v in a.items() if k != "brand"} == {"version": 7, "decision": "approved"}
    r = call(c, tok, "rozela", "apiBotReviewDecide", {"version": "rozela-2026-12-18.1", "decision": "rejected", "note": "  הניסוח לא מדויק  "})
    assert r.status_code == 200
    a = engine_calls(transport, "apiBotReviewDecide")[-1]["args"]
    assert a["version"] == "rozela-2026-12-18.1" and a["decision"] == "rejected" and a["note"] == "הניסוח לא מדויק"


@pytest.mark.parametrize("args,code", [
    ({"decision": "approved"}, "bad_request"),                                     # no version
    ({"version": True, "decision": "approved"}, "bad_request"),                    # a bool is not a version
    ({"version": -1, "decision": "approved"}, "bad_request"),
    ({"version": "../x", "decision": "approved"}, "bad_request"),
    ({"version": "x" * 81, "decision": "approved"}, "bad_request"),
    ({"version": 7, "decision": "superseded"}, "bad_request"),                     # only the two decisions a person makes
    ({"version": 7}, "bad_request"),
    ({"version": 7, "decision": "rejected"}, "bad_note"),                          # "not approved" says why
    ({"version": 7, "decision": "rejected", "note": " x "}, "bad_note"),
    ({"version": 7, "decision": "approved", "note": "x" * 301}, "bad_note"),
    ({"version": [7], "decision": "approved"}, "bad_request"),
])
def test_bad_decide_args_never_leave_flask(app, pw_hash, transport, args, code):
    c, tok = logged_in(app, pw_hash, "mgr", ["admin"], ["rozela"])
    r = call(c, tok, "rozela", "apiBotReviewDecide", args)
    assert r.status_code == 400 and r.get_json()["error"] == code, (args, r.get_json())
    assert not engine_calls(transport, "apiBotReviewDecide")


def test_bad_version_on_the_read_never_leaves_flask(app, pw_hash, transport):
    c, tok = logged_in(app, pw_hash, "mgr", ["admin"], ["rozela"])
    for v in (None, True, "a b", {"x": 1}):
        r = call(c, tok, "rozela", "apiBotReviewVersion", {} if v is None else {"version": v})
        assert r.status_code == 400, v
    assert not engine_calls(transport, "apiBotReviewVersion")


def _reply_with(fn_out):
    def reply(url, body):
        if body["fn"] in fn_out:
            return dict(fn_out[body["fn"]](body.get("args") or {}), fn=body["fn"], rid=body["rid"])
        return valid_reply(url, body)
    return reply


@pytest.mark.parametrize("out,used", [
    ({"ok": True, "latest": None, "history": []}, True),                         # no review yet: a real answer
    ({"ok": True, "latest": REC, "history": []}, True),
    ({"ok": True}, False),                                                         # bare: never "no review"
    ({"ok": True, "latest": None}, False),                                         # no history list
    ({"ok": True, "latest": dict(REC, brand="celesta"), "history": []}, False),   # another brand's record
    ({"ok": True, "latest": dict(REC, version=None), "history": []}, False),
    ({"ok": True, "latest": dict(REC, changes="x"), "history": []}, False),
    ({"ok": True, "latest": dict(REC, promptText=5), "history": []}, False),
    ({"ok": True, "latest": dict(REC, version="v" * 81), "history": []}, False),                     # Codex 2026-12-18: bounded on the way out
    ({"ok": True, "latest": dict(REC, version="rozela/2026-12-18"), "history": []}, True),           # an unforeseen id format still shows
    ({"ok": True, "latest": None, "history": [{"version": 6, "status": "approved"}]}, True),
    ({"ok": True, "latest": None, "history": ["x"]}, False),                                         # every history row typed
    ({"ok": True, "latest": None, "history": [{"status": "approved"}]}, False),
    ({"ok": True, "latest": None, "history": [{"version": 6, "brand": "celesta"}]}, False),          # never another brand's row
])
def test_the_read_schema(app, pw_hash, transport, out, used):
    transport.reply = _reply_with({"apiBotReview": lambda a: out})
    c, tok = logged_in(app, pw_hash, "mgr", ["admin"], ["rozela"])
    r = call(c, tok, "rozela", "apiBotReview")
    j = r.get_json()
    assert (j.get("ok") is True) == used, j
    if used:
        assert j["latest"] == out["latest"]


@pytest.mark.parametrize("out,used", [
    (lambda a: {"ok": True, "record": dict(REC, version=a["version"])}, True),
    (lambda a: dict(REC, ok=True, version=a["version"]), True),                    # the record's fields at the top level
    (lambda a: {"ok": True, "record": dict(REC, version=99)}, False),             # another version
    (lambda a: {"ok": True, "record": {"version": a["version"]}}, False),         # no prompt text
    (lambda a: {"ok": True}, False),
])
def test_the_version_schema(app, pw_hash, transport, out, used):
    transport.reply = _reply_with({"apiBotReviewVersion": out})
    c, tok = logged_in(app, pw_hash, "mgr", ["admin"], ["rozela"])
    j = call(c, tok, "rozela", "apiBotReviewVersion", {"version": 6}).get_json()
    assert (j.get("ok") is True) == used, j


def test_an_engine_without_the_fn_answers_a_code_the_card_reads_as_not_yet(app, pw_hash, transport):
    """The live engine before its deploy answers an unknown fn with "unauthorized" (measured 2026-12-18, corecall rozela apiBotReview)."""
    transport.reply = _reply_with({"apiBotReview": lambda a: {"ok": False, "error": "unauthorized"}})
    c, tok = logged_in(app, pw_hash, "mgr", ["admin"], ["rozela"])
    j = call(c, tok, "rozela", "apiBotReview").get_json()
    assert j["ok"] is False and j["error"] == "unauthorized"


@pytest.mark.parametrize("err", ["not_found", "already_decided", "not_latest"])
def test_the_engine_refusals_of_a_decision_reach_the_card(app, pw_hash, transport, err):
    transport.reply = _reply_with({"apiBotReviewDecide": lambda a: {"ok": False, "error": err}})
    c, tok = logged_in(app, pw_hash, "mgr", ["admin"], ["rozela"])
    j = call(c, tok, "rozela", "apiBotReviewDecide", {"version": 7, "decision": "approved"}).get_json()
    assert j["ok"] is False and j["error"] == err
    assert len(engine_calls(transport, "apiBotReviewDecide")) == 1                # a write is never sent twice by the server
