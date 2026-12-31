"""
app.py — the CS team screen (Flask). Serves /cs (Hebrew) and /cs/en (English UI strings, phase 5),
logs the team in, proxies engine calls, and hosts the user manager.

Safety model (the parts that live here; see security.py, users_store.py, engine_proxy.py):
 - Session: Flask signed cookie, HttpOnly + Secure + SameSite=Strict, named __Host-cs (no Domain, Path=/).
   It carries {u, sv, iat, csrf}. Every request re-reads the user record: a disabled user, a changed
   session version (password / role / brand change) or a session older than 12h ends the session.
 - CSRF: every state-changing request must carry the session's CSRF token (header X-CSRF-Token or form
   field) AND, when the browser sends an Origin header, it must be this site. SameSite=Strict on top.
 - Login: rate-limited per IP and per username (security.LoginLimiter); same answer and same time for an
   unknown user, a wrong password and a disabled account.
 - A user with must_change (temp password) can reach only the change-password page.
 - Mock mode (MOCK_ENGINE=1) refuses to start when ENGINES_JSON is set, so fake tickets can never be
   shown on the real deployment.
 - Headers: strict CSP (no inline script), no-store on HTML and API, frame-ancestors none, Referrer-Policy
   same-origin (no referrer to other sites; ticket ids live only in the URL fragment anyway).
"""

import base64
import hashlib
import hmac
import logging
import os
import secrets
import re
import tempfile
import threading
import time
from urllib.parse import urlparse

from flask import Flask, abort, g, jsonify, redirect, render_template, request, send_from_directory, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

import assistant
import complaints
import review
import attach
import engine_proxy
import ticket_cache
import llm
import messages
import dashboard
import security
import sla
import snooze
import social
import sysreq
import notice
import owners
import quality
import digest
from zipfix import routes as zipfix_routes
from users_store import ROLES, PgUserStore, UserStore, UserStoreError, public_user

SESSION_MAX_S = 12 * 3600
MANAGER_ROLES = ("admin", "user-manager")
log = logging.getLogger("cs_screen")


def _env_bool(name, default=False):
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def create_app(overrides=None):
    o = dict(overrides or {})
    app = Flask(__name__, static_folder="static", static_url_path="/cs/static", template_folder="templates")
    app.request_class = attach.request_class(app.request_class)   # one larger body cap: the file upload route only

    mock = o.get("MOCK_ENGINE", _env_bool("MOCK_ENGINE"))
    engines_raw = o.get("ENGINES_JSON", os.environ.get("ENGINES_JSON", ""))
    if mock and engines_raw:
        raise RuntimeError("MOCK_ENGINE=1 together with ENGINES_JSON: refusing to start (fake tickets on a real deployment)")

    secret_key = o.get("SECRET_KEY", os.environ.get("SECRET_KEY", ""))
    if len(secret_key) < 32:
        if not mock:
            raise RuntimeError("SECRET_KEY must be set (32+ characters)")
        secret_key = secrets.token_urlsafe(48)
    token_secret = o.get("TOKEN_SECRET", os.environ.get("TOKEN_SECRET", ""))
    if len(token_secret) < security.TOKEN_SECRET_MIN:
        if not mock:     # Codex 2026-10-05: fail at start, not on every engine call
            raise RuntimeError("TOKEN_SECRET must be set (32+ characters, same value as the engines' Script Property)")
        token_secret = secrets.token_urlsafe(48)

    cookie_secure = o.get("COOKIE_SECURE", _env_bool("COOKIE_SECURE", True))
    if not cookie_secure and not mock:
        raise RuntimeError("COOKIE_SECURE=0 is allowed only in local mock preview")

    users_path = o.get("USERS_PATH", os.environ.get("USERS_PATH", "/var/data/users.json"))
    audit_path = o.get("AUDIT_PATH", os.environ.get("AUDIT_PATH", os.path.join(os.path.dirname(users_path), "users-audit.jsonl")))
    # 2026-10-16: durable state lives in the core Postgres (no persistent disk -> zero-downtime deploys). Without a DB url
    # (local tests / preview) the file backends below are used exactly as before.
    db_url = o.get("DB_URL", os.environ.get("CORE_DB_URL", ""))
    pgdb = None
    media_db = o.get("MEDIA_DB")      # tests inject a fake; production: the same pool (set below)
    if db_url:
        import pgstore
        pgdb = pgstore.DB(db_url)
        pgstore.init(pgdb)
        media_db = media_db or pgdb
        # one-time: whole-disk backup row + import of users / audit / activity / snapshots / snoozes (idempotent)
        pgstore.backup_and_import(pgdb, o.get("IMPORT_DIR", os.environ.get("IMPORT_DIR", os.path.dirname(users_path))), users_path)
        # regenerable caches (ticket cache, dayStats files, zip fill) live in an ephemeral dir: gone on deploy, rebuilt in seconds
        cache_base = o.get("CACHE_BASE", os.environ.get("CACHE_BASE", os.path.join(tempfile.gettempdir(), "cs-cache")))
    else:
        cache_base = os.path.dirname(users_path)

    app.config.update(
        SECRET_KEY=secret_key,
        SESSION_COOKIE_NAME="__Host-cs" if cookie_secure else "cs_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=cookie_secure,
        SESSION_COOKIE_SAMESITE="Strict",
        SESSION_COOKIE_PATH="/",
        PERMANENT_SESSION_LIFETIME=SESSION_MAX_S,
        MAX_CONTENT_LENGTH=256 * 1024,
        TOKEN_SECRET=token_secret,
        MOCK=mock,
    )
    try:
        hops = int(o.get("TRUSTED_PROXY_HOPS", os.environ.get("TRUSTED_PROXY_HOPS", "1")))
    except (TypeError, ValueError):
        raise RuntimeError("TRUSTED_PROXY_HOPS must be a whole number")
    if hops < 0 or hops > 5:
        raise RuntimeError("TRUSTED_PROXY_HOPS must be between 0 and 5")
    if hops > 0:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=hops, x_proto=hops, x_host=0)

    url_re = o.get("ENGINE_URL_RE", engine_proxy.ENGINE_URL_RE)
    engines, bad = engine_proxy.parse_engines(engines_raw, url_re)
    for line in bad:
        log.warning(line)
    extra = [b.strip().lower() for b in os.environ.get("EXTRA_BRANDS", "").split(",") if b.strip()]
    valid_brands = sorted(set(engine_proxy.KNOWN_BRANDS) | set(engines) | set(extra))

    if mock:
        import mock_engine
        mock_state = mock_engine.MockEngines(token_secret)
        engines = {b: "mock://" + b for b in mock_engine.MOCK_BRANDS}
        valid_brands = sorted(set(valid_brands) | set(engines))
        transport = o.get("TRANSPORT") or mock_state.transport
    else:
        transport = o.get("TRANSPORT") or engine_proxy.http_transport()

    api_key = o.get("ANTHROPIC_API_KEY", os.environ.get("ANTHROPIC_API_KEY", ""))
    if o.get("LLM"):
        llm_call = o["LLM"]
    elif mock and not api_key:
        import mock_llm
        llm_call = mock_llm.MockClaude()
    else:
        llm_call = llm.anthropic_transport(api_key)
    ai_health = llm.Health()
    llm_call = ai_health.watch(llm_call)        # every model call reports outages that retrying cannot fix (spend limit, bad key)
    ai_probe_lock = threading.Lock()

    store = PgUserStore(pgdb) if pgdb else UserStore(users_path, audit_path)
    limiter = o.get("LIMITER") or security.LoginLimiter()
    app.extensions["cs"] = {"store": store, "limiter": limiter, "engines": engines, "valid_brands": valid_brands}

    # ---------- first-run bootstrap ----------
    boot = o.get("ADMIN_BOOTSTRAP", os.environ.get("ADMIN_BOOTSTRAP", ""))
    bootstrap_env_present = bool(boot)
    if boot:
        if store.count() == 0:
            uname, _, pw = boot.partition(":")
            uname = uname.strip().lower()
            prob = security.password_problem(pw, uname)
            if prob:
                log.error("ADMIN_BOOTSTRAP ignored: %s", prob)
            else:
                try:
                    store.create("bootstrap", uname, security.hash_password(pw),
                                 {"display_name": uname, "roles": ["admin", "user-manager"], "brands": valid_brands, "lang": "he"},
                                 valid_brands, must_change=True)
                    log.warning("ADMIN_BOOTSTRAP created admin '%s'. Remove ADMIN_BOOTSTRAP from the environment now.", uname)
                except UserStoreError as e:
                    log.error("ADMIN_BOOTSTRAP failed: %s", e.code)
        else:
            log.warning("ADMIN_BOOTSTRAP is set but users already exist: it was ignored. Remove it from the environment.")

    # ---------- helpers ----------

    asset_versions = {}
    for name in os.listdir(app.static_folder):
        p = os.path.join(app.static_folder, name)
        if os.path.isfile(p):
            with open(p, "rb") as f:
                asset_versions[name] = hashlib.sha256(f.read()).hexdigest()[:10]

    @app.template_global()
    def asset(name):
        return url_for("static", filename=name, v=asset_versions.get(name, "0"))

    def lang_of(path_lang=None):
        if path_lang in ("he", "en"):
            return path_lang
        if g.get("ui_lang"):
            return g.ui_lang
        u = g.get("user")
        return (u or {}).get("lang", "he")

    def csrf_token():
        t = session.get("csrf")
        if not t:
            t = secrets.token_urlsafe(32)
            session["csrf"] = t
        return t

    app.jinja_env.globals["csrf_token"] = csrf_token

    def is_manager(u):
        return bool(u) and any(r in u.get("roles", []) for r in MANAGER_ROLES)

    def json_error(code, http, lang=None, **kw):
        return jsonify({"ok": False, "error": code, "msg": messages.proxy_msg(code, lang or lang_of(), **kw)}), http

    def home_path(u):
        return "/cs/en" if (u or {}).get("lang") == "en" else "/cs"

    def start_session(u):
        session.clear()
        session.permanent = True
        session["u"] = u["username"]
        session["sv"] = int(u.get("sv", 1))
        session["iat"] = int(time.time())
        session["csrf"] = secrets.token_urlsafe(32)

    # ---------- per request ----------

    @app.before_request
    def start_timer():
        g.t0 = time.perf_counter()
        g.timings = []
        hl = request.headers.get("X-UI-Lang")
        g.ui_lang = hl if hl in ("he", "en") else None    # messages follow the PAGE (/cs vs /cs/en), not the profile

    def ui_lang(u=None):
        return g.get("ui_lang") or (u or g.get("user") or {}).get("lang", "he")

    @app.before_request
    def load_user():
        g.user = None
        uname = session.get("u")
        if not uname:
            return
        u = store.get(uname)
        fresh = time.time() - float(session.get("iat", 0)) < SESSION_MAX_S
        if not u or u.get("disabled") or int(u.get("sv", 1)) != int(session.get("sv", -1)) or not fresh:
            session.clear()
            return
        g.user = u

    @app.before_request
    def csrf_protect():
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return
        if request.path.startswith("/bot/zipfix"):       # machine route: no session, authenticated by X-Zipbot-Token instead
            return
        if sysreq.MACHINE_PATH_RE.match(request.path):   # the two machine routes only (the Mini): no session, HMAC token in X-HQ-Token
            return
        if social.MACHINE_PATH_RE.match(request.path):   # exceptional comments from the Mini: no session, HMAC token in X-HQ-Token
            return
        if digest.MACHINE_PATH_RE.match(request.path):   # the end-of-day sender (the Mac): no session, X-Digest-Token = DIGEST_SECRET
            return
        origin = request.headers.get("Origin")
        if origin:
            want = urlparse(request.host_url)
            got = urlparse(origin)
            if (got.scheme, got.netloc) != (want.scheme, want.netloc):
                return _csrf_fail()
        sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf") or ""
        have = session.get("csrf") or ""
        if not have or not hmac.compare_digest(str(sent), str(have)):
            return _csrf_fail()

    def _csrf_fail():
        if request.path.startswith("/api/"):
            return json_error("csrf", 403)
        abort(403)

    @app.after_request
    def headers(resp):
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")
        resp.headers["X-Content-Type-Options"] = "nosniff"
        # same-origin, NOT no-referrer: with no-referrer Chromium sends "Origin: null" on our own form posts and
        # the Origin check above locks everyone out (measured in a real browser, 2026-10-05). same-origin still
        # sends nothing to other sites (17track links), so ticket ids never leave.
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if cookie_secure:
            resp.headers["Strict-Transport-Security"] = "max-age=31536000"
        if not request.path.startswith("/cs/static/") and not (resp.status_code == 200 and (resp.mimetype.startswith("image/") or resp.mimetype.startswith("audio/"))
                                                                and re.match(r"^/api/[a-z0-9]+/photo/m[0-9a-f]{24}$", request.path)):
            resp.headers["Cache-Control"] = "no-store"          # a customer photo may stay in THIS browser's private cache (1 day)
        if request.path.startswith("/api/") and hasattr(g, "t0"):
            # debug timing for the browser's Network panel (durations and cache hit/miss only — no data)
            parts = []
            for name, dur, desc in getattr(g, "timings", []):
                p = name
                if desc:
                    p += ';desc="%s"' % str(desc).replace('"', "")[:40]
                if dur is not None:
                    p += ";dur=%.1f" % dur
                parts.append(p)
            parts.append("app;dur=%.1f" % ((time.perf_counter() - g.t0) * 1000))
            resp.headers["Server-Timing"] = ", ".join(parts)
        return resp

    # ---------- pages ----------

    @app.get("/healthz")
    def healthz():
        try:
            store.count()
        except Exception:
            return "users store unreadable", 500
        return "ok", 200

    AI_PROBE_OK_S, AI_PROBE_DOWN_S = 900, 300

    @app.get("/healthz/ai")
    def healthz_ai():
        """Public, for the VPS watcher (Owner, 2026-11-24). A 1-token call at most every 15 min (every 5 while down), so a
        spend-limit outage is seen at night too, before the team meets it. One probe at a time; others get the last state."""
        h = ai_health.snapshot()
        due = AI_PROBE_DOWN_S if h["state"] != "ok" else AI_PROBE_OK_S
        last = max(ai_health.probed_at, h["ok_at"] or 0)
        if time.time() - last >= due and ai_probe_lock.acquire(blocking=False):
            try:
                ai_health.probed_at = time.time()
                llm_call({"model": assistant.TRANSLATE_MODEL, "max_tokens": 1, "messages": [{"role": "user", "content": "ping"}]})
            except llm.LLMError:
                pass
            except Exception:
                log.exception("healthz/ai probe")
            finally:
                ai_probe_lock.release()
            h = ai_health.snapshot()
        return jsonify(dict(h, ok=True))

    @app.get("/favicon.ico")
    def favicon():
        resp = send_from_directory(app.static_folder, "favicon.ico", mimetype="image/x-icon", max_age=7 * 86400)
        return resp

    @app.get("/")
    def root():
        return redirect("/cs")

    def _login_page(path_lang, error=None, status=200, username=""):
        return render_template("login.html", lang=path_lang, error=error, username=username, mock=mock), status

    @app.get("/cs/login")
    @app.get("/cs/en/login")
    def login_form():
        path_lang = "en" if request.path.startswith("/cs/en") else "he"
        if g.user:
            return redirect(home_path(g.user))
        return _login_page(path_lang)

    @app.post("/cs/login")
    @app.post("/cs/en/login")
    def login_submit():
        path_lang = "en" if request.path.startswith("/cs/en") else "he"
        uname = (request.form.get("username") or "").strip().lower()[:64]
        pw = request.form.get("password") or ""
        ip = request.remote_addr or "?"
        wait = limiter.blocked(ip, uname)
        if wait:
            return _login_page(path_lang, messages.proxy_msg("rate_limited", path_lang, wait=max(1, (wait + 59) // 60)), 429, uname)
        u = store.get(uname) if uname else None
        if not u:
            security.burn_time_for_unknown_user(pw)
            ok = False
        else:
            ok = security.verify_password(pw, u["pw"]) and not u.get("disabled")
        if not ok:
            limiter.fail(ip, uname)
            store.audit(uname if u else "?", "login_failed", uname if u else "", {"ip": ip})
            return _login_page(path_lang, messages.proxy_msg("bad_login", path_lang), 401, uname)
        limiter.success(uname)
        if security.needs_rehash(u["pw"]):
            new_hash = security.hash_password(pw)
            store.update(uname, uname, lambda rec, _a: rec.__setitem__("pw", new_hash), None)
            u = store.get(uname)
        store.touch_login(uname)
        store.audit(uname, "login", uname, {"ip": ip})
        start_session(store.get(uname))
        if u.get("must_change"):
            return redirect("/cs/password")
        return redirect(home_path(u))

    @app.post("/cs/logout")
    def logout():
        if g.user:
            store.audit(g.user["username"], "logout", g.user["username"])
        session.clear()
        return redirect("/cs/login")

    @app.route("/cs/password", methods=["GET", "POST"])
    def change_password():
        u = g.user
        if not u:
            return redirect("/cs/login")
        lang = u.get("lang", "he")
        if request.method == "GET":
            return render_template("password.html", lang=lang, error=None, forced=u.get("must_change"), mock=mock)
        cur = request.form.get("current") or ""
        new = request.form.get("new") or ""
        rep = request.form.get("repeat") or ""
        err = None
        if not security.verify_password(cur, u["pw"]):
            err = "wrong_current_password"
        elif new != rep:
            err = "password_mismatch"
        elif new == cur:
            err = "password_same"
        else:
            err = security.password_problem(new, u["username"])
        if err:
            return render_template("password.html", lang=lang, error=messages.proxy_msg(err, lang), forced=u.get("must_change"), mock=mock), 400
        new_hash = security.hash_password(new)

        def m(rec, _all):
            rec["pw"] = new_hash
            rec["must_change"] = False
        store.update(u["username"], u["username"], m, "password_changed", bump_sv=True)
        start_session(store.get(u["username"]))
        return redirect(home_path(u))

    @app.get("/cs")
    @app.get("/cs/")
    @app.get("/cs/en")
    @app.get("/cs/en/")
    def spa():
        path_lang = "en" if request.path.startswith("/cs/en") else "he"
        if not g.user:
            return redirect("/cs/en/login" if path_lang == "en" else "/cs/login")
        if g.user.get("must_change"):
            return redirect("/cs/password")
        if g.user.get("lang") == "en" and path_lang != "en":
            return redirect("/cs/en")
        return render_template("index.html", lang=path_lang, mock=mock)

    # ---------- JSON API ----------

    def api_user():
        """(user, error_response). Logged in, not in must-change."""
        if not g.user:
            return None, json_error("not_logged_in", 401)
        if g.user.get("must_change"):
            return None, json_error("not_logged_in", 401)
        return g.user, None

    @app.get("/api/me")
    def me():
        u, err = api_user()
        if err:
            return err
        warnings = []
        if bootstrap_env_present and "admin" in u.get("roles", []):
            warnings.append("bootstrap_env")
        ai_state = ai_health.snapshot()["state"]
        if ai_state != "ok" and "admin" in u.get("roles", []):
            warnings.append("ai_" + ai_state)          # ai_quota / ai_misconfigured / ai_off: a red banner for admins
        try:
            erole = security.engine_role(u.get("roles", []))
        except ValueError:
            erole = None
        return jsonify({
            "ok": True, "user": public_user(u, u["username"]), "engine_role": erole,
            "brands": [{"id": b, "connected": b in engines} for b in u.get("brands", [])],
            # the owner 2026-12-17: brands she may only READ - never in `brands`, so no list/board/zip/scan loop over `brands` ever reaches them
            "view_brands": [{"id": b, "connected": b in engines, "read_only": True} for b in (u.get("view_brands") or [])
                            if b not in u.get("brands", []) and erole not in (None, "viewer")],
            "can_manage_users": is_manager(u), "is_admin": "admin" in u.get("roles", []), "is_owner": owners.is_hidden(u["username"]),
            "social": social.can_see(u["username"]), "read_only": erole == "viewer",
            "valid_brands": valid_brands if is_manager(u) else [], "roles": list(ROLES),
            "mock": mock, "warnings": warnings, "assistant": bool(api_key) or mock or bool(o.get("LLM")),
            "sales_sheet_url": dashboard.SALES_SHEET_URL if "admin" in u.get("roles", []) else "",   # the managers' sales table mirror (Google Sheet)
        })

    PHOTO_ID_RE = re.compile(r"^m[0-9a-f]{24}$")
    MEDIA_MAX_PARTS = 8              # = 12 MB at the engine's 1.5 MB parts; an email image is at most 10 MB
    # 2026-10-11: voice messages are served by the same route (stored on the core, kept 30 days)
    # 2026-10-30: the customer's email images too (png / webp / gif, up to 10 MB: read in parts, at most MEDIA_MAX_PARTS)
    MEDIA_MIMES = frozenset(("image/jpeg", "image/png", "image/webp", "image/gif", "audio/ogg", "audio/mpeg", "audio/mp4", "audio/aac", "audio/webm", "audio/amr",
                             "audio/x-m4a", "audio/wav", "audio/opus"))

    @app.get("/api/<brand>/photo/<fid>")
    def wa_photo(brand, fid):
        """A customer's WhatsApp photo (2026-10-11: stored on the core; before, agents had to open Dondy). Logged-in, brand-checked."""
        u, err = api_user()
        if err:
            return err
        if not PHOTO_ID_RE.match(str(fid)):
            return json_error("bad_request", 400)
        brand = str(brand).lower()
        # 2026-11-17 (the CS team: "most pictures don't open, it says deleted"): measured 10-17.11, 161 picture loads failed 502 "busy" on
        # pictures that WERE stored: every part was an engine round-trip on one of the brand's 6 slots, competing with sends and opens.
        # The picture lives in the same Postgres (cs_media): read it there, same walls as the engine call, no slot. The engine path stays
        # as the fallback (no DB url, or a DB error).
        denied = engine_proxy.authorize(u, brand, "apiWaPhotoGet", ui_lang(u), internal=True)
        if denied:
            return json_error(denied[1].get("error") or "forbidden", denied[0])
        if media_db is not None:
            try:
                row = media_db.run(lambda c: c.execute("select mime, data from cs_media where brand = %s and id = %s", (brand, str(fid))).fetchone())
            except Exception:   # noqa: BLE001 - any DB trouble: the engine path below answers instead
                log.warning("photo %s %s: db read failed, engine fallback", brand, fid, exc_info=True)
                row = False
            if row is None:
                return json_error("not_found", 404)
            if row:
                mime, b64 = row[0], row[1]
                if mime not in MEDIA_MIMES:
                    return json_error("bad_request", 400)
                try:
                    data = base64.b64decode(b64, validate=True)
                except ValueError:
                    log.error("photo %s %s: stored bytes are not valid base64", brand, fid)
                    return json_error("media_corrupt", 500)
                return photo_response(data, mime)
        chunks, part, parts, mime = [], 0, 1, None
        while part < parts:
            status, out = engine_proxy.call(engines, transport, app.config["TOKEN_SECRET"], u, str(brand).lower(), "apiWaPhotoGet",
                                            {"id": fid, "part": part}, ui_lang(u), internal=True)
            if status != 200 or not isinstance(out, dict) or out.get("ok") is not True or not isinstance(out.get("data"), str):
                code = out.get("error") if isinstance(out, dict) else ""
                return json_error("not_found" if code == "not_found" else (code or "engine_error"), 404 if code == "not_found" else 502)
            if part == 0:
                mime, parts = out.get("mime"), out.get("parts", 1)
                if isinstance(parts, bool) or not isinstance(parts, int) or not 1 <= parts <= MEDIA_MAX_PARTS:
                    return json_error("engine_error", 502)
            if out.get("mime") != mime or mime not in MEDIA_MIMES:
                return json_error("bad_request", 400)
            try:
                chunks.append(base64.b64decode(out["data"], validate=True))
            except ValueError:
                return json_error("engine_error", 502)
            part += 1
        return photo_response(b"".join(chunks), mime)

    def photo_response(data, mime):
        resp = app.response_class(data, mimetype=mime)
        resp.headers["Cache-Control"] = "private, max-age=86400"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    @app.post("/api/<brand>/<fn>")
    def engine_call(brand, fn):
        u, err = api_user()
        if err:
            return err
        body = request.get_json(silent=True)
        if body is None:
            body = {}
        if not isinstance(body, dict):
            return json_error("bad_request", 400)
        # A browser toggle or direct API call cannot bypass the English employee's delivery policy.
        tpl_then = (fn == "apiSendTemplate" and isinstance(body.get("args"), dict) and isinstance(body["args"].get("then"), str)
                    and body["args"]["then"].strip())     # the reply that waits is customer text too: Hebrew or refused
        if ((fn in ("apiSend", "apiSaveDraft", "apiAutoCancelApprove") or tpl_then)
                and (u.get("lang") == "en" or body.get("lang") == "en")):
            clean, failure = app.extensions["cs_assistant"]["prepare_customer_write"](
                u, str(brand).lower(), fn, body.get("args"))
            if failure is not None:
                return failure
            body = dict(body, args=clean)
        if (fn in ("apiComplaintDone", "apiMedicalDone", "apiReviewDecide") and not complaints.may_end(u)
                and engine_proxy.authorize(u, str(brand).lower(), fn, ui_lang(u)) is None):      # Owner, 2026-12-28: only the service manager (or the owner) ends a Shopify complaint
            return json_error("forbidden_role", 403)
        t0 = time.perf_counter()
        status, out = engine_proxy.call(engines, transport, app.config["TOKEN_SECRET"], u, str(brand).lower(), fn,
                                        body.get("args", {}), ui_lang(u), rid=body.get("rid"))
        if isinstance(body.get("rid"), str):
            out = dict(out, rid=body["rid"])                       # the outbox matches the answer to its item
        ticket_cache.timing("engine", (time.perf_counter() - t0) * 1000, fn)
        if fn in ("apiSend", "apiSendTemplate") and isinstance(out, dict):
            # 2026-10-09: a reply that did not go out left no trace of the reason anywhere. Codes only, never the text.
            attempt = body.get("attempt") if type(body.get("attempt")) is int else 1
            code = lambda v, n: re.sub(r"[^A-Za-z0-9_ :-]", "", str(v))[:n]                    # noqa: E731
            if out.get("ok") is not True:
                log.warning("send not accepted: %s %s user=%s error=%s http=%d attempt=%d detail=%s", code(brand, 24), fn, code(u.get("username"), 40),
                            code(out.get("error"), 40), status, attempt,
                            code(out.get("detail") or out.get("problem") or out.get("providerStatus") or "", 60))
            elif attempt > 1:
                log.warning("send accepted on attempt %d: %s %s user=%s", attempt, code(brand, 24), fn, code(u.get("username"), 40))
        if status == 200 and fn in ticket_cache.WRITE_FNS and isinstance(body.get("args"), dict):
            app.extensions["cs"]["ticket_cache"].after_write(u, str(brand).lower(), fn, body["args"], out)
        if status == 200 and fn in dashboard.FN_KIND and isinstance(out, dict):
            try:
                app.extensions["cs"]["activity"]["after_engine"](u, str(brand).lower(), fn, body, out)
            except Exception:                                           # noqa: BLE001 — the log never fails a send
                log.exception("activity log failed")
        if status == 200 and fn == "apiSettings" and isinstance(body.get("args"), dict):
            app.extensions["cs"]["ticket_cache"].after_settings(str(brand).lower(), body["args"], out)
        if fn == "apiSaveLabArm" and status not in (400, 403, 404) and app.extensions["cs"].get("savelab_forget"):   # Save Lab (2026-11-28): reached the engine (even "unknown"): the next board read asks it
            app.extensions["cs"]["savelab_forget"](str(brand).lower(), out)
        if fn in ("apiTicketFull", "apiTicketExtras") and isinstance(out, dict) and isinstance(out.get("extras"), dict):
            out = dict(out, extras=review.scrub_extras(out["extras"], complaints.may_end(u)))      # the findings' who / why: the service manager and the owner only
        return jsonify(out), status

    # ---------- user manager ----------

    def manager():
        u, err = api_user()
        if err:
            return None, err
        if not is_manager(u):
            return None, json_error("forbidden_role", 403)
        return u, None

    def enabled_admins(all_users):
        return [n for n, r in all_users.items() if "admin" in r.get("roles", []) and not r.get("disabled")]

    @app.get("/api/manage/users")
    def users_list():
        actor, err = manager()
        if err:
            return err
        return jsonify({"ok": True, "users": [public_user(x, actor["username"]) for x in store.all()], "valid_brands": valid_brands})

    @app.get("/api/manage/audit")
    def users_audit():
        actor, err = manager()
        if err:
            return err
        me = actor["username"]          # an owner account's lines (sign-ins, its own actions, changes to it) only to the owner himself
        lines = [x for x in store.audit_tail(400) if isinstance(x, dict)          # audit() writes dicts only; anything else fails closed
                 and (owners.is_hidden(me) or not owners.mentions(x))]             # the owner's name anywhere in the line (actor, target, detail)
        return jsonify({"ok": True, "lines": lines[:100]})

    def store_error(e, lang):
        return jsonify({"ok": False, "error": e.code, "msg": messages.proxy_msg(e.code, lang)}), 400

    @app.post("/api/manage/users")
    def users_create():
        actor, err = manager()
        if err:
            return err
        lang = actor.get("lang", "he")
        b = request.get_json(silent=True) or {}
        roles = b.get("roles") or []
        if isinstance(roles, list) and "admin" in roles and "admin" not in actor["roles"]:
            return json_error("only_admin_grants_admin", 403, lang)
        temp = security.temp_password()
        try:
            rec = store.create(actor["username"], str(b.get("username", "")).strip().lower(), security.hash_password(temp),
                               {k: b.get(k) for k in ("display_name", "roles", "brands", "view_brands", "lang") if k in b}, valid_brands)
        except UserStoreError as e:
            return store_error(e, lang)
        return jsonify({"ok": True, "user": public_user(rec, actor["username"]), "temp_password": temp})

    def guard_target(actor, target_name, all_users, new_roles=None, new_disabled=None):
        """Raises UserStoreError when the actor may not make this change."""
        if not owners.may_change(actor["username"], target_name):     # an owner account: only the owner himself or an ops account
            raise UserStoreError("owner_protected")
        target = all_users.get(target_name)
        actor_admin = "admin" in actor["roles"]
        if target and "admin" in target.get("roles", []) and not actor_admin:
            raise UserStoreError("only_admin_grants_admin")
        if new_roles is not None and "admin" in new_roles and not actor_admin:
            raise UserStoreError("only_admin_grants_admin")
        if target_name == actor["username"]:
            if new_disabled:
                raise UserStoreError("self_lockout")
            if new_roles is not None and set(new_roles) != set(actor["roles"]):
                raise UserStoreError("self_lockout")

    @app.post("/api/manage/users/<username>")
    def users_update(username):
        actor, err = manager()
        if err:
            return err
        lang = actor.get("lang", "he")
        b = request.get_json(silent=True) or {}
        try:
            fields = UserStore.clean_fields({k: b[k] for k in ("display_name", "roles", "brands", "view_brands", "lang", "disabled") if k in b},
                                            valid_brands, partial=True)
        except UserStoreError as e:
            return store_error(e, lang)
        changed_fields = {}

        def m(rec, all_users):
            guard_target(actor, username, all_users, fields.get("roles"), fields.get("disabled"))
            for k, v in fields.items():
                if rec.get(k) != v:
                    changed_fields[k] = v
                    rec[k] = v
            if rec.get("view_brands"):         # a view-only brand is never also a working brand (brands win)
                vb = sorted(set(rec["view_brands"]) - set(rec.get("brands", [])))
                if vb != rec["view_brands"]:
                    rec["view_brands"] = changed_fields["view_brands"] = vb
            if not enabled_admins(all_users):
                raise UserStoreError("last_admin")

        security_change = any(k in fields for k in ("roles", "brands", "view_brands", "disabled"))
        try:
            rec, changed = store.update(actor["username"], username, m, None, bump_sv=security_change)
        except UserStoreError as e:
            code = 403 if e.code in ("only_admin_grants_admin", "self_lockout", "last_admin", "owner_protected") else 400
            return jsonify({"ok": False, "error": e.code, "msg": messages.proxy_msg(e.code, lang)}), code
        if changed:
            store.audit(actor["username"], "user_updated", username, changed_fields)
        return jsonify({"ok": True, "user": public_user(rec, actor["username"]), "changed": changed})

    @app.post("/api/manage/users/<username>/reset")
    def users_reset(username):
        actor, err = manager()
        if err:
            return err
        lang = actor.get("lang", "he")
        temp = security.temp_password()
        new_hash = security.hash_password(temp)

        def m(rec, all_users):
            guard_target(actor, username, all_users)
            rec["pw"] = new_hash
            rec["must_change"] = True
        try:
            rec, _ = store.update(actor["username"], username, m, "password_reset", bump_sv=True)
        except UserStoreError as e:
            code = 403 if e.code in ("only_admin_grants_admin", "self_lockout", "last_admin", "owner_protected") else 400
            return jsonify({"ok": False, "error": e.code, "msg": messages.proxy_msg(e.code, lang)}), code
        return jsonify({"ok": True, "user": public_user(rec, actor["username"]), "temp_password": temp})

    tcache = o.get("TICKET_CACHE") or ticket_cache.TicketCache(
        o.get("TICKET_CACHE_DIR", os.environ.get("TICKET_CACHE_DIR", os.path.join(cache_base, "ticket-cache"))),
        engines, transport, lambda: app.config["TOKEN_SECRET"])
    app.extensions["cs"]["ticket_cache"] = tcache
    ticket_cache.register(app, {"api_user": api_user, "json_error": json_error, "engines": engines, "cache": tcache, "ui_lang": ui_lang})

    # managers' dashboard (Owner, 2026-10-06): activity log on the private disk, real work time per agent
    _act_dir = o.get("ACTIVITY_DIR", os.environ.get("ACTIVITY_DIR", os.path.join(cache_base, "activity")))
    act_log = o.get("ACTIVITY_LOG") or (dashboard.PgActivityLog(pgdb, _act_dir) if pgdb else dashboard.ActivityLog(_act_dir))
    # "לענות מאוחר יותר" (2026-10-14): per agent, on the private disk next to the users file
    snooze_store = o.get("SNOOZE_STORE") or (snooze.PgSnoozeStore(pgdb) if pgdb else snooze.SnoozeStore(
        o.get("SNOOZE_PATH", os.environ.get("SNOOZE_PATH", os.path.join(cache_base, "snooze.json")))))
    dashboard.register(app, {"api_user": api_user, "json_error": json_error, "is_manager": is_manager, "store": store,
                             "cache": tcache, "engines": engines, "log": act_log, "ui_lang": ui_lang, "snooze": snooze_store,
                             "start_thread": bool(o.get("DASH_SNAPSHOT_THREAD"))})

    sla.register(app, {"api_user": api_user, "json_error": json_error, "is_manager": is_manager, "cache": tcache, "engines": engines, "ui_lang": ui_lang})

    assistant.register(app, {
        "ticket_cache": tcache, "ui_lang": ui_lang,
        "api_user": api_user, "json_error": json_error, "engines": engines, "transport": transport, "store": store,
        "llm_call": llm_call,
        "cache_dir": o.get("TRANSLATE_CACHE_DIR", os.environ.get("TRANSLATE_CACHE_DIR", os.path.join(cache_base, "translate-cache"))),
        "translate_cache": pgstore.PgTranslateCache(pgdb) if pgdb else None,
        "assist_limiter": o.get("ASSIST_LIMITER"), "translate_limiter": o.get("TRANSLATE_LIMITER"),
        "knowledge_cache": o.get("KNOWLEDGE_CACHE"),
    })

    zipfix_routes.register(app, {"store": store, "api_user": api_user, "ui_lang": ui_lang, "users_path": os.path.join(cache_base, "users.json"), "overrides": o, "mock": mock})
    attach.register(app, {"engines": engines, "transport": transport, "api_user": api_user, "ui_lang": ui_lang, "store": store})
    snooze.register(app, {"api_user": api_user, "json_error": json_error, "ui_lang": ui_lang, "store": store, "cache": tcache,
                          "snooze": snooze_store, "is_test_user": dashboard.is_test_user})

    # system change requests from the managers to the owner (2026-10-25): admins on the board, the Mini through the machine API
    sysreq_store = o.get("SYSREQ_STORE") or (sysreq.PgSysReqStore(pgdb) if pgdb else sysreq.SysReqStore(
        o.get("SYSREQ_PATH", os.environ.get("SYSREQ_PATH", os.path.join(cache_base, "system-requests.json")))))
    app.extensions["cs"]["sysreq"] = sysreq_store
    sysreq.register(app, {"api_user": api_user, "json_error": json_error, "ui_lang": ui_lang, "store": store, "sysreq": sysreq_store,
                          "token_secret": lambda: app.config["TOKEN_SECRET"]})

    # exceptional Facebook / Instagram comments (2026-12-22): the brand's agents see them above the ticket list until handled
    social_store = o.get("SOCIAL_STORE") or (social.PgSocialStore(pgdb) if pgdb else social.SocialStore(
        o.get("SOCIAL_PATH", os.environ.get("SOCIAL_PATH", os.path.join(cache_base, "social-alerts.json")))))
    social.register(app, {"api_user": api_user, "json_error": json_error, "ui_lang": ui_lang, "store": store, "social": social_store,
                          "token_secret": lambda: app.config["TOKEN_SECRET"]})

    # must-read notices (Owner, 2026-10-26: the Kaching subscriptions procedure for Manager): modal until each user acks, then in the menu
    notice_acks = o.get("NOTICE_STORE") or (notice.PgAckStore(pgdb) if pgdb else notice.AckStore(
        o.get("NOTICE_PATH", os.environ.get("NOTICE_PATH", os.path.join(cache_base, "notice-acks.json")))))
    app.extensions["cs"]["notice_acks"] = notice_acks
    notice.register(app, {"api_user": api_user, "json_error": json_error, "ui_lang": ui_lang, "store": store, "acks": notice_acks})

    # the CS manager's daily sampled quality check (Owner, 2026-11-12): managers only, on the board + a reminder at the end of the day
    quality_store = o.get("QUALITY_STORE") or (quality.PgQualityStore(pgdb) if pgdb else quality.QualityStore(
        o.get("QUALITY_PATH", os.environ.get("QUALITY_PATH", os.path.join(cache_base, "quality.json")))))
    app.extensions["cs"]["quality"] = quality_store
    quality.register(app, {"api_user": api_user, "json_error": json_error, "ui_lang": ui_lang, "is_manager": is_manager, "store": store,
                           "quality": quality_store, "log": act_log, "cache": tcache, "engines": engines})

    # the end-of-day message to every agent + the owner's summary (Owner, 2026-12-17, brief B): built at 17:05 (Fri 13:05), sent from the Mac
    digest_store = o.get("DIGEST_STORE") or (digest.PgDigestStore(pgdb) if pgdb else digest.DigestStore(
        o.get("DIGEST_PATH", os.environ.get("DIGEST_PATH", os.path.join(cache_base, "digest.json")))))
    digest.register(app, {"api_user": api_user, "json_error": json_error, "ui_lang": ui_lang, "is_manager": is_manager, "store": store,
                          "quality": quality_store, "log": act_log, "cache": tcache, "engines": engines, "llm": llm_call, "digest": digest_store,
                          "secret": o.get("DIGEST_SECRET", os.environ.get("DIGEST_SECRET", "")), "start_thread": bool(o.get("DASH_SNAPSHOT_THREAD"))})

    @app.errorhandler(404)
    def nf(_e):
        if request.path.startswith("/api/"):
            return json_error("forbidden_fn", 404)
        return "Not found", 404

    @app.errorhandler(Exception)
    def api_crash(e):
        """An unexpected error on /api never becomes Render's HTML page or a bare 500: JSON the screen can show."""
        from werkzeug.exceptions import HTTPException
        if isinstance(e, HTTPException):
            return e
        log.exception("unhandled error on %s", request.path)
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": "server_error", "msg": messages.proxy_msg("server_error", lang_of())}), 500
        return "Server error", 500

    @app.errorhandler(413)
    def too_big(_e):
        return json_error("attach_too_big" if attach.PATH_RE.match(request.path or "") else "bad_request", 413)

    return app
