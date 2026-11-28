"""Loop "💸 הנחת שימור" through the proxy (the owner 2026-11-28, Save Lab): agent + admin only, the viewer never reaches the engine, only a Loop subscription
id leaves Flask (never a value), and a reply without the read-back verdict for THIS subscription is never shown as done."""
import pytest

import engine_proxy
from conftest import call, logged_in, valid_reply


def test_roles_and_args():
    assert engine_proxy.FN_TABLE["apiSubDiscountPreview"] == (("agent", "admin"), ("id",))
    assert engine_proxy.FN_TABLE["apiSubDiscount"] == (("agent", "admin"), ("id", "contractId"))
    assert "apiSubDiscountPreview" in engine_proxy.READ_FNS and "apiSubDiscount" not in engine_proxy.READ_FNS
    assert not ({"apiSubDiscountPreview", "apiSubDiscount"} & engine_proxy.VIEWER_FNS)
    # whatever the browser adds, only id + a Loop id reach the engine: no value, no type, no percent
    out = engine_proxy.clean_args("apiSubDiscount", {"id": "t1", "contractId": "loop-40012345", "value": 90, "type": "FIXED_AMOUNT", "percent": 90})
    assert out == {"id": "t1", "contractId": "loop-40012345"}


@pytest.mark.parametrize("cid", ["gid://shopify/SubscriptionContract/1", "loop-0", "loop-", "loop-12a", "loop-1234567890123", "", None])
def test_anything_but_a_loop_subscription_id_never_leaves_flask(app, pw_hash, transport, cid):
    c, tok = logged_in(app, pw_hash, "agent1", ["agent"], ["rozela"])
    args = {"id": "t1"} if cid is None else {"id": "t1", "contractId": cid}
    assert call(c, tok, "rozela", "apiSubDiscount", args).status_code == 400
    assert transport.calls == []


def test_the_viewer_is_refused_before_the_engine(app, pw_hash, transport):
    c, tok = logged_in(app, pw_hash, "analyst", ["viewer"], ["rozela"])
    for fn, args in (("apiSubDiscountPreview", {"id": "t1"}), ("apiSubDiscount", {"id": "t1", "contractId": "loop-40012345"})):
        r = call(c, tok, "rozela", fn, args)
        assert r.status_code == 403 and r.get_json()["error"] == "forbidden_role"
    assert transport.calls == []


@pytest.mark.parametrize("bad", [{"ok": True}, {"ok": True, "verified": True}, {"ok": True, "verified": True, "contractId": "loop-999"},
                                 {"ok": True, "verified": "yes", "contractId": "loop-40012345"}])
def test_a_reply_without_the_verdict_for_this_subscription_is_never_done(app, pw_hash, transport, bad):
    transport.reply = lambda url, body: dict(bad, fn=body["fn"], rid=body["rid"]) if body["fn"] == "apiSubDiscount" else valid_reply(url, body)
    c, tok = logged_in(app, pw_hash, "agent1", ["agent"], ["rozela"])
    r = call(c, tok, "rozela", "apiSubDiscount", {"id": "t1", "contractId": "loop-40012345"}).get_json()
    assert r.get("ok") is not True and r.get("verified") is not True


def test_a_preview_must_name_this_ticket_and_the_switch():
    ok = engine_proxy.SCHEMAS["apiSubDiscountPreview"]
    assert ok({"ok": True, "id": "t1", "switchOn": False, "contracts": []}, {"id": "t1"})
    assert not ok({"ok": True, "id": "t2", "switchOn": True, "contracts": []}, {"id": "t1"}) and not ok({"ok": True, "id": "t1", "contracts": []}, {"id": "t1"})
