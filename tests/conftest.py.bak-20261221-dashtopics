import os
import re
import sys

import pytest

os.environ.setdefault("MOCK_LATENCY_MS", "0")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import engine_proxy  # noqa: E402
import security  # noqa: E402
from app import create_app  # noqa: E402

TOKEN_SECRET = "t" * 40 + "-test-secret-not-real"
PASSWORD = "Correct-Horse-91"
ENGINES = {b: "https://script.google.com/macros/s/AKfycb%s0000000000000000000000/exec" % b for b in ("rozela", "celesta", "velora", "apexmen")}


@pytest.fixture(scope="session")
def pw_hash():
    # one real 600k-round hash for the whole run (hashing per user would make the suite slow)
    return security.hash_password(PASSWORD)


def valid_reply(url, body):
    """A schema-valid engine answer for every fn (QA round 3: a bare {"ok": true} is what we must reject)."""
    fn, a = body["fn"], body.get("args") or {}
    tid = a.get("id", "t1")
    by_fn = {
        "apiBoot": {"tickets": [], "counts": {}, "version": 1}, "apiChanges": {"tickets": [], "version": 1, "removed": []},
        "apiTicket": {"ticket": {"id": tid}}, "apiTicketFull": {"ticket": {"id": tid}, "extras": {}},
        "apiTicketExtras": {"id": tid, "extras": {}}, "apiTickets": {"tickets": []}, "apiSearch": {"tickets": []},
        "apiStatus": {"counts": {}, "dryRun": True}, "apiKnowledge": {"knowledge": "k", "policy": ["1. p"]},
        "apiCustomerLookup": {"orders": [], "tickets": []}, "apiAutoReplyList": {"items": []}, "apiAutoCancelList": {"items": []},
        "apiSettings": {"settings": {}} if a.get("action") == "get" else {"key": a.get("key"), "to": a.get("value")},
        "apiSend": {"sent": True}, "apiSaveDraft": {"problem": None}, "apiKachingCancel": {"status": None, "message": "cancelled"},
        "apiAutoCancelApprove": {"id": tid, "state": "queued"}, "apiAutoCancelReject": {"id": tid}, "apiWaTakeOver": {"id": tid, "status": "action"},
        "apiResult": {"found": False}, "apiRedraftOne": {"draft": "היי, תשובה אחרת.", "recommendation": "", "left": 4},
        "apiSaleCandidates": {"ticket": tid, "orders": []}, "apiSaleLog": {"sale": {"id": "o1", "ticket": tid}}, "apiSaleMine": {"sales": [], "summary": []},
        "apiSaleProof": {"id": tid, "proof": None}, "apiSaleList": {"sales": [], "summary": []}, "apiSaleDecide": {"sale": {"id": tid}},
        "apiSaleSuggestions": {"items": []}, "apiSaleSuggestCredit": {"sale": {"id": tid}}, "apiSaleScan": {"result": {}},
        "apiBotReview": {"latest": None, "history": []}, "apiBotReviewVersion": {"record": {"version": a.get("version"), "promptText": ""}},
    }
    return dict(by_fn.get(fn, {}), ok=True)


class FakeTransport:
    def __init__(self):
        self.calls = []
        self.reply = valid_reply
        self.raise_ = None

    def __call__(self, url, body):
        self.calls.append((url, body))
        if self.raise_:
            raise self.raise_
        return self.reply(url, body) if callable(self.reply) else dict(self.reply)


@pytest.fixture
def transport():
    return FakeTransport()


@pytest.fixture(autouse=True)
def fresh_gates():
    engine_proxy.reset_gates()                       # the per-brand gate and breaker are process-wide
    engine_proxy.ECHO_SEEN.clear()
    yield
    engine_proxy.reset_gates()
    engine_proxy.ECHO_SEEN.clear()


@pytest.fixture
def make_app(tmp_path, transport):
    import json
    apps = []

    def _make(**over):
        cfg = {
            "SECRET_KEY": "s" * 48, "TOKEN_SECRET": TOKEN_SECRET, "ENGINES_JSON": json.dumps(ENGINES),
            "USERS_PATH": str(tmp_path / "users.json"), "AUDIT_PATH": str(tmp_path / "audit.jsonl"),
            "TRANSPORT": transport, "TRUSTED_PROXY_HOPS": 0, "ADMIN_BOOTSTRAP": "",
        }
        pg = os.environ.get("CS_TEST_PG")               # the whole suite can run on Postgres: CS_TEST_PG=<url of the local test db>
        if pg and "DB_URL" not in over and "USERS_PATH" not in over:
            import pgstore
            if not apps:                                 # one empty database per TEST: a second make_app() in it is a restart and must see the data
                pgstore.reset_all(pg)
            cfg.update({"DB_URL": pg, "IMPORT_DIR": "", "CACHE_BASE": str(tmp_path / "cache")})
        cfg.update(over)
        app = create_app(cfg)
        app.testing = True
        apps.append(app)
        return app
    yield _make
    # A finished test must not leave mock-engine reads that mutate the next test's
    # process-wide gate/echo capability state (observed in the complete suite).
    for app in apps:
        cache = app.extensions["cs"]["ticket_cache"]
        cache.drain()
        for pool in (cache.top_pool, cache.fg_pool, cache.pool):
            pool.shutdown(wait=True)


@pytest.fixture
def app(make_app):
    return make_app()


def audit_text(app, tmp_path=None):
    """The user-manager audit log as JSON lines, oldest first - from the file backend or from Postgres alike."""
    import json
    return "\n".join(json.dumps(x, ensure_ascii=False) for x in reversed(store_of(app).audit_tail(100000)))


def store_of(app):
    return app.extensions["cs"]["store"]


def add_user(app, pw_hash, username, roles, brands, lang="he", must_change=False):
    vb = app.extensions["cs"]["valid_brands"]
    return store_of(app).create("test", username, pw_hash, {"display_name": username, "roles": roles, "brands": brands, "lang": lang},
                                vb, must_change=must_change)


def client_for(app, ip="10.0.0.1"):
    c = app.test_client()
    c.environ_base.update({"wsgi.url_scheme": "https", "HTTP_HOST": "cs.test", "REMOTE_ADDR": ip})
    return c


def csrf_from(html):
    m = re.search(r'name="csrf" value="([^"]+)"', html) or re.search(r'name="csrf" content="([^"]+)"', html)
    return m.group(1) if m else None


def login(c, username, password=PASSWORD, path="/cs/login"):
    page = c.get(path)
    tok = csrf_from(page.get_data(as_text=True))
    return c.post(path, data={"username": username, "password": password, "csrf": tok})


def spa_csrf(c):
    r = c.get("/cs", follow_redirects=True)
    assert r.status_code == 200, r.status_code
    return csrf_from(r.get_data(as_text=True))


def logged_in(app, pw_hash, username, roles, brands, **kw):
    add_user(app, pw_hash, username, roles, brands, **kw)
    c = client_for(app)
    r = login(c, username)
    assert r.status_code == 302, r.get_data(as_text=True)[:300]
    tok = spa_csrf(c)
    return c, tok


def call(c, tok, brand, fn, args=None, origin=None):
    headers = {"X-CSRF-Token": tok} if tok else {}
    if origin:
        headers["Origin"] = origin
    return c.post("/api/%s/%s" % (brand, fn), json={"args": args or {}}, headers=headers)
