"""social.py — exceptional Facebook / Instagram comments on our ads: a private page of the OWNER account (Owner, 2026-12-22).

The team never sees them ("it scares the service people, and it is not even a customer's request"): every route below answers 403 to
anyone but the owner account (owners.py), managers and ops accounts included. A severe case is also emailed to the owner by the Mini.

The Mini (CS_Engine/social_alerts) finds them: health = someone was hurt after taking the product, legal = a formal step against us. This keeps
them OPEN until the owner says what was done. Nothing here answers, hides or deletes a comment, or writes to a customer.

  Browser (the owner account only, every brand; CSRF by app.py):
    GET  /api/social                                -> {ok, items: open first (severe, then newest) + the last closed ones}
    POST /api/social/<key> {status, outcome, note}  -> {ok, item}      done needs an outcome, the note is optional; open = bring back
  Machine (the Mini; HMAC token in X-HQ-Token, audience cs-social):
    POST /hq/social {items: [...]}                  -> {ok, stored}    upsert by key; a new comment on a closed alert opens it again
"""
import fcntl
import json
import os
import re
import tempfile
import threading
import time

from flask import jsonify, request

import owners
import sysreq

HQ_USER, HQ_AUD = "hq-social", "cs-social"
MACHINE_PATH_RE = re.compile(r"^/hq/social$")
KEY_RE = re.compile(r"^[0-9a-f]{24}$")
BRAND_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,29}$")
OUTCOMES = ("forwarded", "contacted", "not_found", "not_relevant")
NOTE_MAX, ITEMS_MAX, DONE_SHOWN = 1000, 500, 20


def _s(v, n):
    return v.strip()[:n] if isinstance(v, str) else ""


def clean(it):
    """The alert as stored, or None. Whitelisted fields only; links must be Facebook / Instagram."""
    if not isinstance(it, dict) or not KEY_RE.match(str(it.get("key"))) or not BRAND_RE.match(str(it.get("brand"))) or it.get("kind") not in ("health", "legal"):
        return None
    coms = []
    for c in (it.get("comments") if isinstance(it.get("comments"), list) else [])[:10]:
        if isinstance(c, dict) and _s(c.get("text"), 1500):
            link = _s(c.get("link"), 600)
            coms.append({"at": _s(c.get("at"), 40), "text": _s(c.get("text"), 1500), "text_en": _s(c.get("text_en"), 1500),
                         "platform": "ig" if c.get("platform") == "ig" else "fb",
                         "link": link if re.match(r"^https://(www\.)?(facebook|instagram)\.com/", link) else ""})
    if not coms:
        return None
    m = it.get("match") if isinstance(it.get("match"), dict) else {}

    def rows(k, fields):
        return [{f: _s(r.get(f), n) for f, n in fields} for r in (m.get(k) if isinstance(m.get(k), list) else [])[:4] if isinstance(r, dict)]
    return {"key": it["key"], "brand": it["brand"], "kind": it["kind"], "severe": it.get("severe") is True, "name": _s(it.get("name"), 80),
            "summary": _s(it.get("summary"), 300), "summary_en": _s(it.get("summary_en"), 300), "at": _s(it.get("at"), 40), "last_at": _s(it.get("last_at"), 40),
            "comments": coms, "match": {"how": m.get("how") if m.get("how") in ("phone", "email", "order", "name", "unchecked") else "none",
                                        "tickets": rows("tickets", (("id", 80), ("name", 80), ("channel", 20), ("status", 20), ("summary", 200), ("at", 40))),
                                        "orders": rows("orders", (("name", 20), ("ordered", 20), ("customer", 80)))}}


def merge(old, data, now):
    """The stored record after the Mini sent `data`. What people wrote is never touched; more comments than before open it again."""
    rec = dict(old) if old else {"status": "open", "outcome": "", "note": "", "by": "", "done_at": 0, "created": now}
    if old and old["status"] == "done" and len(data["comments"]) > len(old["data"]["comments"]):
        rec["status"] = "open"
    rec["data"] = data
    return rec


class SocialStore:
    """{key: rec} in one JSON file (local / tests): thread lock + flock, temp + fsync + replace."""

    def __init__(self, path):
        self.path, self._lock = path, threading.Lock()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)

    def all(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return {}

    def mutate(self, key, fn):
        """fn(old record or None) -> the new record (None = no change). One key at a time."""
        with self._lock, open(self.path + ".lock", "w") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            d = self.all()
            rec = fn(d.get(key))
            if rec is None:
                return d.get(key)
            d[key] = rec
            with tempfile.NamedTemporaryFile("w", dir=os.path.dirname(os.path.abspath(self.path)), delete=False, encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(f.name, self.path)
            return rec


class PgSocialStore:
    """Same contract on the core Postgres (pgstore.SCHEMA: screen_social_alerts), safe with two instances during a deploy."""

    def __init__(self, db):
        self.db = db

    def all(self):
        return dict(self.db.q("select key, rec from screen_social_alerts"))

    def mutate(self, key, fn):
        from psycopg.types.json import Jsonb

        def go(c):
            c.execute("select pg_advisory_xact_lock(hashtext(%s))", ("social:" + key,))
            row = c.execute("select rec from screen_social_alerts where key=%s", (key,)).fetchone()
            rec = fn(row[0] if row else None)
            if rec is None:
                return row[0] if row else None
            c.execute("insert into screen_social_alerts(key, rec) values (%s,%s) on conflict (key) do update set rec=excluded.rec", (key, Jsonb(rec)))
            return rec
        return self.db.run(go, tx=True)


def register(app, d):
    """d: api_user, json_error, ui_lang, store (users: names + audit), social, token_secret (callable)."""
    alerts, users = d["social"], d["store"]

    def owner():
        u, err = d["api_user"]()
        if err:
            return None, err
        if not owners.is_hidden(u["username"]):
            return None, d["json_error"]("forbidden_role", 403, d["ui_lang"](u))
        return u, None

    def public(rec, names):
        return dict(rec["data"], status=rec["status"], outcome=rec["outcome"], note=rec["note"], by=names.get(rec["by"], rec["by"]), done_at=rec["done_at"])

    def names():
        return {u["username"]: u.get("display_name") or u["username"] for u in users.all()}

    @app.get("/api/social")
    def social_list():
        u, err = owner()
        if err:
            return err
        nm = names()
        rows = [public(r, nm) for r in alerts.all().values()]
        live = sorted((r for r in rows if r["status"] == "open"), key=lambda r: r["last_at"], reverse=True)
        live.sort(key=lambda r: (not r["severe"], r["kind"] != "health"))
        done = {}
        for r in sorted((r for r in rows if r["status"] != "open"), key=lambda r: -r["done_at"]):
            done.setdefault(r["brand"], []).append(r)
        resp = jsonify({"ok": True, "items": live + [r for v in done.values() for r in v[:DONE_SHOWN]]})
        resp.headers["Cache-Control"] = "no-store, private"
        return resp

    @app.post("/api/social/<key>")
    def social_decide(key):
        u, err = owner()
        if err:
            return err
        lang, b = d["ui_lang"](u), request.get_json(silent=True)
        if not isinstance(b, dict) or not KEY_RE.match(key) or b.get("status") not in ("open", "done"):
            return d["json_error"]("bad_request", 400, lang)
        cur = alerts.all().get(key)
        if not cur:
            return d["json_error"]("not_found", 404, lang)
        note, outcome = _s(b.get("note"), NOTE_MAX), b.get("outcome")
        if b["status"] == "done" and outcome not in OUTCOMES:
            return d["json_error"]("social_bad_note", 400, lang)

        def put(old):
            if b["status"] == "open":
                return dict(old, status="open")
            return dict(old, status="done", outcome=outcome, note=note, by=u["username"], done_at=time.time())
        rec = alerts.mutate(key, put)
        users.audit(u["username"], "social_" + b["status"], key, {"brand": rec["data"]["brand"], "outcome": rec["outcome"], "chars": len(note)})
        return jsonify({"ok": True, "item": public(rec, names())})

    @app.post("/hq/social")
    def hq_social():
        why = sysreq.verify_token(d["token_secret"](), request.headers.get("X-HQ-Token", ""), user=HQ_USER, aud=HQ_AUD)
        if why:
            app.logger.warning("social machine call refused: %s", why)
            return jsonify({"ok": False, "error": "unauthorized"}), 401
        b = request.get_json(silent=True)
        items = b.get("items") if isinstance(b, dict) else None
        if not isinstance(items, list) or len(items) > ITEMS_MAX:
            return jsonify({"ok": False, "error": "bad_request"}), 400
        data = [clean(i) for i in items]
        if None in data:                                                    # all or nothing: the Mini must hear about a bad row
            return jsonify({"ok": False, "error": "bad_item"}), 400
        have = alerts.all()
        for x in data:
            if (have.get(x["key"]) or {}).get("data") != x:
                alerts.mutate(x["key"], lambda old, x=x: merge(old, x, time.time()))
        return jsonify({"ok": True, "stored": len(data)})
