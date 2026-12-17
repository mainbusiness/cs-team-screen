"""View-only brands (the owner 2026-12-17: the dispute handler answers only in Rozela + Velora, but must READ every brand to gather evidence).
A user keeps her working role on `brands`; on `view_brands` she is a viewer: reads pass with a token whose role is "viewer", every write is
403 before the engine is contacted, nothing else (snooze, assistant, translate-out, zip, boards) opens, and the field is managed like brands."""
import base64
import json

import engine_proxy
import security
from conftest import add_user, call, client_for, login, spa_csrf, store_of

READS = engine_proxy.VIEWER_FNS


def lyra(app, pw_hash, view=("celesta", "apexmen")):
    add_user(app, pw_hash, "lyra", ["agent"], ["rozela"])
    store_of(app).update("test", "lyra", lambda rec, _all: rec.update(view_brands=sorted(view)), "user_updated")
    c = client_for(app)
    assert login(c, "lyra").status_code == 302
    return c, spa_csrf(c)


def token_role(body):
    tok = (body or {}).get("token") or ""
    p = tok.split(".")[0]
    return json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))


def test_brand_role():
    u = {"roles": ["agent"], "brands": ["rozela"], "view_brands": ["celesta"]}
    assert security.brand_role(u, "rozela") == "agent"
    assert security.brand_role(u, "celesta") == "viewer"
    assert security.brand_role(u, "apexmen") is None
    assert security.brand_role({"roles": ["admin"], "brands": ["rozela"]}, "celesta") is None


def test_reads_on_a_view_brand_carry_a_viewer_token(app, pw_hash, transport):
    c, tok = lyra(app, pw_hash)
    r = call(c, tok, "celesta", "apiSearch", {"q": "dana"})
    assert r.status_code == 200, r.get_json()
    pay = token_role(transport.calls[-1][1])
    assert pay["role"] == "viewer" and pay["brands"] == ["celesta"]


def test_her_own_brand_keeps_the_agent_role(app, pw_hash, transport):
    c, tok = lyra(app, pw_hash)
    assert call(c, tok, "rozela", "apiSearch", {"q": "dana"}).status_code == 200
    assert token_role(transport.calls[-1][1])["role"] == "agent"


def test_every_write_on_a_view_brand_is_403_without_an_engine_call(app, pw_hash, transport):
    c, tok = lyra(app, pw_hash)
    n = 0
    for fn in engine_proxy.FN_TABLE:
        if fn in READS:
            continue
        r = call(c, tok, "celesta", fn, {"id": "t1", "text": "x", "contractId": "gid://shopify/SubscriptionContract/1", "action": "pause", "confirm": "0001"})
        assert r.status_code == 403, (fn, r.status_code)
        n += 1
    assert n >= 40
    assert transport.calls == []


def test_a_brand_in_neither_list_stays_closed(app, pw_hash, transport):
    c, tok = lyra(app, pw_hash, view=("celesta",))
    r = call(c, tok, "apexmen", "apiSearch", {"q": "x"})
    assert r.status_code == 403 and r.get_json()["error"] == "forbidden_brand"
    assert transport.calls == []


def test_other_write_routes_stay_closed_on_a_view_brand(app, pw_hash, transport):
    c, tok = lyra(app, pw_hash)
    h = {"X-CSRF-Token": tok}
    for path, body in (("/api/celesta/snooze", {"id": "t1", "kind": "1h"}), ("/api/celesta/assistant", {"q": "x"}),
                       ("/api/celesta/translate-out", {"text": "x"}), ("/api/celesta/zipfix", {}), ("/api/celesta/activity", {"id": "t1", "kind": "edit"}),
                       ("/api/celesta/result", {"rid": "abcd1234"})):
        r = c.post(path, json=body, headers=h)
        assert r.status_code in (403, 404), (path, r.status_code)
    assert transport.calls == []


def test_the_cached_list_and_ticket_open_on_a_view_brand(app, pw_hash, transport):
    c, tok = lyra(app, pw_hash)
    h = {"X-CSRF-Token": tok}
    assert c.post("/api/celesta/list", json={}, headers=h).status_code == 200
    r = c.post("/api/celesta/ticket", json={"id": "t1", "open": True}, headers=h)
    assert r.status_code == 200
    assert "others" not in r.get_json() or r.get_json()["others"] in (None, [])
    assert all(token_role(b)["role"] == "viewer" for _u, b in transport.calls)


def test_me_lists_view_brands_apart(app, pw_hash):
    c, tok = lyra(app, pw_hash)
    me = c.get("/api/me").get_json()
    assert [b["id"] for b in me["brands"]] == ["rozela"]
    assert [b["id"] for b in me["view_brands"]] == ["apexmen", "celesta"]
    assert all(b["read_only"] for b in me["view_brands"])
    assert me["engine_role"] == "agent" and not me["is_admin"] and not me["can_manage_users"]


def test_view_brands_never_overlap_working_brands(app, pw_hash):
    admin = add_user(app, pw_hash, "boss", ["admin", "user-manager"], ["rozela", "celesta", "apexmen"])
    assert admin
    add_user(app, pw_hash, "lyra", ["agent"], ["rozela"])
    c = client_for(app)
    assert login(c, "boss").status_code == 302
    tok = spa_csrf(c)
    r = c.post("/api/manage/users/lyra", json={"view_brands": ["rozela", "celesta", "apexmen"]}, headers={"X-CSRF-Token": tok})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["user"]["view_brands"] == ["apexmen", "celesta"]
    r = c.post("/api/manage/users/lyra", json={"view_brands": ["nope"]}, headers={"X-CSRF-Token": tok})
    assert r.status_code == 400
