"""digest.py — the end-of-day message to every CS agent + the owner's daily summary (brief 2026-12-17_B, Guy).

Owner, 2026-12-17: every agent gets a short WhatsApp at the end of the shift that reads like a person wrote it: what was left with no
reply or not moved forward, and what was done well. It goes out FROM GUY'S NUMBER (055, "אני הבוס ואני יכול לפטר"), privately to each
agent; Lihi (screen user `agent-two`) owns the follow-up ("שליהי תהיה אחראית על לענות להם והכל"). the owner gets one short summary a day.

Decisions (grilling, the owner "תעשה את הדברים"):
  * Sun-Thu: built 17:05, a customer message after 16:30 does not count. Friday: 13:05 / 12:30. Saturday: none. A day with nobody on
    shift (a holiday) has no run.
  * Attribution: closed with no reply -> the closer. Opened and left -> the last opener. Nobody opened -> everyone on shift in the brand.
  * The first APPROVAL_DAYS run days: nothing leaves until the owner approves the day (card button, or the machine route after his OK in chat).
    After that it goes out by itself and the owner gets only his summary.

Pipeline (one build per Israel day, stored, never rebuilt silently):
  collect   candidates per brand: the engine's dayStats lists (closed with the last message unanswered / still unanswered), today's 'close'
            events of the activity log, every open ticket of the cached list, and recent answered tickets (for broken promises)
  verify    every candidate read FRESH from the engine (apiTicketFull) and passed through digest_gates.verify / verify_promise;
            anything unproven is dropped WITH its reason (kept on the record, shown on the card, counted for Guy)
  attribute + fairness (digest_gates)
  write     Claude writes each agent's message (style rules + the agent's last days, so it never reads like a template), then
            digest_gates.check_text; two refusals = no text (the card says so, nothing is sent)
  release   POST /api/digest/outbox (the Mac sender, X-Digest-Token): every cited chat is verified AGAIN right before it is handed out;
            a chat answered meanwhile is removed and the message rewritten (in the approval days: back to Guy)

Routes:
  GET  /api/dash/digest[?day=]          managers + viewer: the day's record (texts, items, dropped, send states)
  POST /api/dash/digest/approve {day}   the owner (owner account) or an admin
  POST /api/dash/digest/build {day}     admin: build now (only when the day has no record, or {force: true} before anything was sent)
  POST /api/digest/outbox               machine (X-Digest-Token = DIGEST_SECRET): the messages ready to send now, re-verified
  POST /api/digest/ack {id, state, proof?}   machine: what happened to one message (delivered / sent / failed / no_phone)
  POST /api/digest/approve {day, by}    machine: the owner approved in chat (only after his explicit OK)
  POST /api/digest/build {day, force?}  machine: same as the admin route
  POST /api/digest/record {day}         machine, read-only: the day's record
No customer phone number, email or internal id ever leaves in a message text; the card shows ids only to managers (to open the ticket).
"""
import fcntl
import hmac
import json
import os
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from flask import jsonify, request

import dashboard
import digest_gates as G
import engine_proxy
import llm
import owners

MACHINE_PATH_RE = re.compile(r"^/api/digest/(outbox|ack|approve|build|record)$")
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
APPROVAL_DAYS = 3
MODEL = "claude-opus-5-5"
FETCH_WORKERS = 4
BUILD_BUDGET_S = 900
PROMISE_SCAN_MAX = 80          # answered tickets per brand read for broken promises
HISTORY_DAYS = 5
STATES_FINAL = ("delivered", "sent", "failed", "no_phone", "skipped")
BOT_USER = {"username": "digest", "roles": ["admin"], "brands": [], "lang": "he"}


# ---------------------------------------------------------------- storage

class DigestStore:
    """JSON file (tests / local). One record per Israel day."""

    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)

    def _read(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
        except FileNotFoundError:
            return {}
        if not isinstance(d, dict):
            raise RuntimeError("digest file is not a digest file")
        return d

    def get(self, day):
        return self._read().get(day)

    def recent(self, n):
        d = self._read()
        return [d[k] for k in sorted(d)[-n:]]

    def mutate(self, day, fn):
        """fn(rec or None) -> new rec (or the same object). Returns what fn returned. Atomic, one writer at a time."""
        with self._lock:
            fd = os.open(self.path + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                d = self._read()
                new = fn(json.loads(json.dumps(d.get(day))) if d.get(day) is not None else None)
                if new is not None:
                    d[day] = new
                    tmp = tempfile.NamedTemporaryFile("w", dir=os.path.dirname(os.path.abspath(self.path)), delete=False, encoding="utf-8")
                    with tmp:
                        json.dump(d, tmp, ensure_ascii=False)
                    os.chmod(tmp.name, 0o600)
                    os.replace(tmp.name, self.path)
                return new
            finally:
                os.close(fd)


class PgDigestStore:
    """Core Postgres: screen_digest(day primary key, obj jsonb, updated_at). A change = one transaction holding the row FOR UPDATE."""

    def __init__(self, db):
        self.db = db
        db.x("create table if not exists screen_digest(day text primary key, obj jsonb not null, updated_at double precision not null)")

    def get(self, day):
        r = self.db.q("select obj from screen_digest where day=%s", (day,))
        return r[0][0] if r else None

    def recent(self, n):
        return [r[0] for r in reversed(self.db.q("select obj from screen_digest order by day desc limit %s", (n,)))]

    def mutate(self, day, fn):
        from psycopg.types.json import Jsonb

        def go(c):
            r = c.execute("select obj from screen_digest where day=%s for update", (day,)).fetchone()
            new = fn(r[0] if r else None)
            if new is not None:
                c.execute("insert into screen_digest(day, obj, updated_at) values (%s,%s,%s) on conflict (day) do update set obj=excluded.obj, "
                          "updated_at=excluded.updated_at", (day, Jsonb(new), time.time()))
            return new
        return self.db.run(go, tx=True)


# ---------------------------------------------------------------- writing (Claude)

STYLE = {
    "en": ("You write ONE WhatsApp message from Owner, the owner of the business, to one customer-service agent in the Philippines, at the end "
           "of their shift. the owner types it himself on his phone: plain, warm but firm English, like a boss who cares and checks. "),
    "he": ("אתה כותב הודעת וואטסאפ אחת מגיא, הבעלים של העסק, לנציג שירות לקוחות אחד, בסוף המשמרת. גיא מקליד אותה בעצמו בטלפון: "
           "עברית מדוברת, פשוטה, ישירה, חמה אבל תקיפה, כמו בוס שאכפת לו ובודק. כתוב בגוף ראשון של גיא. "),
}
RULES = (
    "RULES: at most 6 short lines. Start with the agent's first name. No headings, no bullet or numbered list, never a dash of any kind "
    "(em dash, en dash, double hyphen), at most one emoji and only on praise. "
    "Every chat you mention MUST be written exactly as given: the customer's first name, then the last 4 digits in brackets like (…4821). "
    "Mention EVERY chat in `left_with_no_reply` and `promises_not_kept`, and only those. Never invent a chat, a number or a fact. "
    "Say exactly what `what_happened` says and no more: an open chat has the customer's LAST message still waiting; a closed chat was "
    "closed without an answer to the customer's LAST message. For ANY chat, never write that nobody answered the customer, that it has "
    "no answer at all, or that the customer got no answer (earlier messages may have been answered). "
    "Write brand names exactly as given; in Hebrew put a hyphen after a prefix letter before a Latin word (ב-revora, של-selera). "
    "Scolding (when there are such chats): say plainly what was not done and that it is expected to be handled first thing tomorrow "
    "morning. Direct, never humiliating, no threats. A chat in `shared_by_the_brand` was opened by nobody: say it is on everyone who "
    "was on shift in that brand, not on this person alone. "
    "Praise only from `good` and only with its reason; never praise what is not there. A clean day with nothing good or bad = one short "
    "line, or return an empty text. "
    "If the agent has questions they talk to Lihi (the CS manager); you may say so once, naturally, only when there is something to fix. "
    "VARY the wording: do not reuse the openings or phrases of `your_last_messages_to_this_person`. "
    "Answer with JSON only: {\"text\": \"...\"}."
)
GUY_STYLE = (
    "אתה כותב לגיא, הבעלים, סיכום יומי אחד של צוות השירות, בעברית מדוברת וקצרה. 3 עד 5 שורות, בלי טבלה, בלי כותרות, בלי מקפים ארוכים. "
    "מי טוב היום, מי חלש, כמה שיחות נשארו בלי מענה להודעה האחרונה לפי מותג, ודבר אחד שדורש ממנו החלטה רק אם יש כזה. רק מהעובדות שקיבלת, בלי להמציא. "
    "open = שיחה פתוחה שההודעה האחרונה של הלקוח בה מחכה; closed = שיחה שנסגרה בלי מענה להודעה האחרונה של הלקוח (היא לא פתוחה); "
    "promise = הבטחנו לחזור ועוד לא חזרנו. אל תקרא לשיחה סגורה 'פתוחה'. "
    "ענה ב-JSON בלבד: {\"text\": \"...\"}."
)


def first_name(s):
    s = str(s or "").strip()
    s = re.sub(r"\(.*?\)", "", s).strip()
    return (s.split() or [""])[0]


def _call_llm(call, system, payload, max_tokens=2500):     # the model thinks first (measured 435 of 615 tokens): 700 cut the JSON off
    resp = call({"model": MODEL, "max_tokens": max_tokens, "system": system,
                 "messages": [{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]})
    out = llm.json_of(llm.text_of(resp))
    return str((out or {}).get("text") or "").strip() if isinstance(out, dict) else ""


def write_agent(call, packet, history):
    """-> (text, problems). Two tries; the second one is told what the gate refused."""
    lang = packet["lang"]
    cited = [{"first": c["first"], "last4": c["last4"]} for k in ("left_with_no_reply", "promises_not_kept") for c in packet[k]]
    cited += [{"first": c["first"], "last4": c["last4"]} for s in packet["shared_by_the_brand"] for c in s["chats"]]
    allowed = [str(x) for x in re.findall(r"\d{4}", json.dumps(packet.get("good"), ensure_ascii=False))]
    payload = dict(packet, your_last_messages_to_this_person=history)
    problems = []
    for _ in range(2):
        try:
            text = _call_llm(call, STYLE.get(lang, STYLE["he"]) + RULES, dict(payload, refused_before=problems) if problems else payload)
        except llm.LLMError as e:
            return "", ["llm:" + e.code]
        text = llm_humanize(text)
        if not text and not cited:
            return "", []                     # clean day, the model chose silence
        problems = G.check_text(text, lang, cited, allowed)
        if not problems:
            return text, []
    return "", problems


def llm_humanize(text):
    try:
        import assistant
        return assistant.humanize_hebrew_dashes(text)
    except Exception:                         # noqa: BLE001 — the gate still refuses a dash
        return text


# ---------------------------------------------------------------- the build

def il_day(ts):
    return G.il(ts).date().isoformat()


class Builder:
    def __init__(self, d, clock=time.time):
        self.d, self.clock = d, clock
        self.cache, self.log, self.users, self.engines = d["cache"], d["log"], d["store"], d["engines"]

    # ---- engine
    def _user(self, brands):
        return dict(BOT_USER, brands=sorted(brands))

    def engine(self, brand, fn, args):
        _, out = engine_proxy.call(self.engines, self.cache.transport, self.cache.secret(), self._user([brand]), brand, fn, args, "he", internal=True)
        return out if isinstance(out, dict) else {"ok": False, "error": "bad_reply"}

    def ticket_full(self, brand, tid):
        out = self.engine(brand, "apiTicketFull", {"id": tid})
        if not out.get("ok"):
            return None, None
        ex = dict(out.get("extras") or {})
        ex["_snapshotAt"] = out.get("snapshotAt")
        return out.get("ticket"), ex

    def day_stats(self, brand, day):
        cur, data = 0, None
        for _ in range(60):
            args = {"date": day}
            if cur:
                args["cursor"] = cur
            out = self.engine(brand, "apiDayStats", args)
            if not out.get("ok"):
                return None
            data = out
            if out.get("partial") and isinstance(out.get("next"), int) and not isinstance(out.get("next"), bool):
                cur = out["next"]
                continue
            break
        return None if (data is None or data.get("partial")) else data

    # ---- roster
    def roster(self):
        return [u for u in self.users.all() if "agent" in (u.get("roles") or []) and not u.get("disabled")
                and not dashboard.is_test_user(u["username"]) and not owners.is_hidden(u["username"])]

    def build(self, day):
        sch = G.schedule(date.fromisoformat(day))
        if not sch:
            return {"day": day, "status": "no_run", "why": "saturday"}
        now = self.clock()
        deadline = now + BUILD_BUDGET_S
        users = self.roster()
        names = {u["username"]: u.get("display_name") or u["username"] for u in users}
        langs = {u["username"]: ("en" if u.get("lang") == "en" else "he") for u in users}
        events = self.log.events(day)
        shift = G.on_shift(users, events, self.log.presence(day))
        if not shift:
            return {"day": day, "status": "no_run", "why": "nobody_on_shift", "built_at": now}
        brands = sorted({b for bs in shift.values() for b in bs} & set(self.engines))
        # ---- candidates
        cands = {}          # (brand, tid) -> source
        ds_note = {}
        for b in brands:
            ds = self.day_stats(b, day)
            sh = (ds or {}).get("serviceHours") or {}
            ds_note[b] = {k: (sh.get(k) or {}).get("total") for k in ("received", "person", "auto", "closed", "filed", "unanswered")} if ds else None
            for x in (sh.get("closedNoReplyTickets") or []) + (sh.get("unansweredTickets") or []):
                if isinstance(x, dict) and isinstance(x.get("id"), str):
                    cands.setdefault((b, x["id"]), "daystats")
            try:
                self.cache.sync_if_older(self._user([b]), b, 120)
            except Exception:                         # noqa: BLE001 — a slow brand is read from its last copy
                pass
            for r in self.cache.cached_rows(b).values():
                if not isinstance(r, dict) or not isinstance(r.get("id"), str):
                    continue
                if r.get("status") in G.OPEN_ST:
                    w = G.parse_ts(r.get("waiting_since"))
                    if w is not None and sch["window_lo"] <= w < sch["cutoff"]:
                        cands.setdefault((b, r["id"]), "open")
        for e in events:
            if e.get("k") == "close" and e.get("b") in brands and isinstance(e.get("t"), str):
                cands.setdefault((e["b"], e["t"]), "close_event")
        promise = []
        for b in brands:
            rows = [r for r in self.cache.cached_rows(b).values() if isinstance(r, dict) and r.get("status") in G.ANSWERED_ST
                    and G.parse_ts(r.get("handled_at")) is not None and now - 96 * 3600 <= G.parse_ts(r["handled_at"]) <= now - G.PROMISE_MIN_H * 3600]
            rows.sort(key=lambda r: G.parse_ts(r["handled_at"]), reverse=True)
            promise += [(b, r["id"]) for r in rows[:PROMISE_SCAN_MAX] if (b, r["id"]) not in cands]
        # ---- verify (fresh from the engine)
        found, dropped, seen = [], {}, {}

        def one(key, is_promise):
            if self.clock() > deadline:
                return key, is_promise, None, None, "build_timeout"
            t, ex = self.ticket_full(*key)
            if t is None:
                return key, is_promise, None, None, "fetch_failed"
            item, why = (G.verify_promise(t, ex, now) if is_promise else G.verify(t, ex, sch["window_lo"], sch["cutoff"], now))
            return key, is_promise, t, item, why

        jobs = [(k, False) for k in cands] + [(k, True) for k in promise]
        with ThreadPoolExecutor(max_workers=FETCH_WORKERS, thread_name_prefix="cs-digest") as ex:
            for key, is_p, t, item, why in ex.map(lambda j: one(*j), jobs):
                if item is None:
                    if not is_p:
                        dropped[why] = dropped.get(why, 0) + 1
                    continue
                att = G.attribute(item, key[0], key[1], events, shift, closer=self._closer(events, key, item))
                if not att.get("mode"):
                    dropped[att["why"]] = dropped.get(att["why"], 0) + 1
                    continue
                found.append({"brand": key[0], "tid": key[1], "kind": item["kind"], "at": item["at"], "ask": item["text"][:160],
                              "first": first_name(t.get("name")) or ("לקוח" if langs.get(att["agents"][0]) == "he" else "customer"),
                              "last4": G.last4(t.get("phone")), "ch": t.get("channel") or "", "mode": att["mode"], "agents": att["agents"]})
        if any(not f["last4"] for f in found):            # an email with no phone cannot be named safely: counted, not cited
            dropped["no_phone_to_name_it"] = sum(1 for f in found if not f["last4"])
        found = [f for f in found if f["last4"]]
        # ---- praise facts (only what the logs prove)
        good = self._good(day, events, shift)
        # ---- packets
        agents = []
        for a in sorted(shift):
            mine = [f for f in found if f["mode"] == "personal" and a in f["agents"]]
            shared = {}
            for f in found:
                if f["mode"] == "shared" and a in f["agents"]:
                    shared.setdefault(f["brand"], []).append(f)
            packet = {"lang": langs.get(a, "he"), "agent_first_name": first_name(names.get(a)), "day": day,
                      "left_with_no_reply": [self._cite(f) for f in mine if f["kind"] in ("open", "closed")],
                      "promises_not_kept": [self._cite(f) for f in mine if f["kind"] == "promise"],
                      "shared_by_the_brand": [{"brand": b, "chats": [self._cite(f) for f in fs]} for b, fs in sorted(shared.items())],
                      "good": good.get(a, [])}
            agents.append({"user": a, "name": names.get(a, a), "lang": packet["lang"], "packet": packet,
                           "items": [dict(f) for f in mine] + [dict(f) for fs in shared.values() for f in fs]})
        return {"day": day, "status": "built", "built_at": now, "cutoff": sch["cutoff"], "window_lo": sch["window_lo"],
                "shift": {a: sorted(bs) for a, bs in shift.items()}, "agents": agents, "dropped": dropped, "daystats": ds_note,
                "candidates": len(jobs), "found": len(found)}

    @staticmethod
    def _closer(events, key, item):
        if item["kind"] != "closed":
            return None
        evs = [e for e in events if e.get("b") == key[0] and e.get("t") == key[1] and e.get("k") == "close" and e.get("ts", 0) >= item["at"]]
        return evs[-1]["u"] if evs else None

    @staticmethod
    def _cite(f):
        return {"first": f["first"], "last4": f["last4"], "brand": f["brand"], "customer_wrote_at": G.il(f["at"]).strftime("%H:%M"),
                "what_they_asked": f["ask"], "what_happened": {"open": "still open, no reply", "closed": "closed with no reply to this message",
                                                               "promise": "we promised to check and get back, nothing since"}[f["kind"]]}

    def _good(self, day, events, shift):
        out = {}
        sends = {}
        for e in events:
            if e.get("k") in ("send", "resend") and e.get("u") in shift:
                sends[e["u"]] = sends.get(e["u"], 0) + 1
        for a, n in sends.items():
            if n >= 20:
                out.setdefault(a, []).append({"what": "replies sent today", "n": n})
        q = self.d.get("quality")
        if q is not None:
            per = {}
            for r in q.ratings([day]):
                per.setdefault(r.get("agent"), []).append(r.get("score") or 0)
            for a, xs in per.items():
                if a in shift and xs and sum(xs) / len(xs) >= 4.5:
                    out.setdefault(a, []).append({"what": "Lihi's daily quality check", "avg_score_of_5": round(sum(xs) / len(xs), 1), "n": len(xs)})
        return out


# ---------------------------------------------------------------- record helpers

def outbox_ids(rec):
    return [m["id"] for m in rec.get("messages") or []]


def messages_of(rec, guy_text, lihi_text):
    msgs = []
    for a in rec.get("agents") or []:
        if a.get("text"):
            msgs.append({"id": "%s:%s" % (rec["day"], a["user"]), "to_kind": "agent", "to_user": a["user"], "text": a["text"], "state": "pending"})
    if lihi_text:
        msgs.append({"id": "%s:lihi" % rec["day"], "to_kind": "lihi", "to_user": "lihi", "text": lihi_text, "state": "pending"})
    if guy_text:
        msgs.append({"id": "%s:guy" % rec["day"], "to_kind": "guy", "to_user": "guy", "text": guy_text, "state": "pending"})
    return msgs


def lihi_text_of(rec):
    sent = [a for a in rec.get("agents") or [] if a.get("text")]
    if not sent:
        return ""
    head = "ליהי, ההודעות של סוף היום יצאו עכשיו לצוות, מהמספר שלי, לכל אחד בפרטי. אם מישהו שואל או עונה, את מטפלת. הנה מה שכל אחד קיבל:"
    body = "\n\n".join("%s:\n%s" % (a["name"], a["text"]) for a in sent)
    return head + "\n\n" + body


def approval_needed(store, day, n=APPROVAL_DAYS):
    """The first n days that were ever APPROVED need Guy; from then on a day goes out by itself."""
    approved = [r for r in store.recent(30) if isinstance(r, dict) and r.get("approved_by") and r.get("day") != day]
    return len(approved) < n


# ---------------------------------------------------------------- Flask

def register(app, d):
    """d: api_user, json_error, ui_lang, is_manager, store (users), quality, log, cache, engines, llm, digest (DigestStore), start_thread."""
    ds = d["digest"]
    secret = d.get("secret") if d.get("secret") is not None else os.environ.get("DIGEST_SECRET", "")
    builder = Builder(d, clock=d["log"].clock)
    building = threading.Lock()
    releasing = threading.Lock()

    def now():
        return d["log"].clock()

    def history(user, day):
        out = []
        for r in ds.recent(HISTORY_DAYS + 1):
            if r.get("day") == day:
                continue
            for a in r.get("agents") or []:
                if a.get("user") == user and a.get("text"):
                    out.append(a["text"])
        return out[-HISTORY_DAYS:]

    def write_all(rec):
        def one(a):
            text, probs = write_agent(d["llm"], a["packet"], history(a["user"], rec["day"]))
            return a["user"], text, probs
        with ThreadPoolExecutor(max_workers=3) as ex:
            res = {u: (t, p) for u, t, p in ex.map(one, rec["agents"])}
        for a in rec["agents"]:
            a["text"], a["gate"] = res[a["user"]]
        try:
            facts = {"agents": [{"name": a["name"], "personal": sum(1 for i in a["items"] if i["mode"] == "personal"),
                                 "shared": sum(1 for i in a["items"] if i["mode"] == "shared"), "good": a["packet"]["good"],
                                 "open": sum(1 for i in a["items"] if i["kind"] == "open"),
                                 "closed": sum(1 for i in a["items"] if i["kind"] == "closed"),
                                 "promise": sum(1 for i in a["items"] if i["kind"] == "promise"),
                                 "message_written": bool(a["text"])} for a in rec["agents"]],
                     "unanswered_by_brand": {}, "dropped_as_unproven": rec.get("dropped"), "engine_daystats": rec.get("daystats")}
            for a in rec["agents"]:
                for i in a["items"]:
                    facts["unanswered_by_brand"].setdefault(i["brand"], set()).add(i["tid"])
            facts["unanswered_by_brand"] = {b: len(v) for b, v in facts["unanswered_by_brand"].items()}
            rec["guy_text"] = llm_humanize(_call_llm(d["llm"], GUY_STYLE, facts))
        except llm.LLMError:
            rec["guy_text"] = ""
        return rec

    def build_day(day, force=False):
        with building:
            cur = ds.get(day)
            if cur and not force:
                return cur
            if cur and any(m.get("state") != "pending" for m in cur.get("messages") or []):
                return cur                                   # something already left: never rebuilt
            rec = builder.build(day)
            if rec.get("status") == "built":
                rec = write_all(rec)
                rec["approval_needed"] = approval_needed(ds, day)
                rec["approved_by"], rec["approved_at"] = "", None
                rec["messages"] = messages_of(rec, rec.get("guy_text"), "")
            return ds.mutate(day, lambda _old: rec)

    def due():
        """The scheduler: today's run time has passed, nothing built yet."""
        t = now()
        day = il_day(t)
        sch = G.schedule(date.fromisoformat(day))
        if not sch or t < sch["run_at"] or t > sch["run_at"] + 6 * 3600 or ds.get(day):
            return None
        return day

    # ---- release (machine): re-verify every cited chat right before it leaves
    def recheck(rec, a, t):
        """Drop the chats answered since the build; rewrite the text when anything was dropped. -> True when the text changed."""
        still = []
        for it in a["items"]:
            tk, ex = builder.ticket_full(it["brand"], it["tid"])
            if tk is None:
                continue                                      # cannot read it now = not cited
            ok = (G.verify_promise(tk, ex, t)[0] if it["kind"] == "promise" else G.verify(tk, ex, rec["window_lo"], rec["cutoff"], t)[0])
            if ok:
                still.append(it)
        if len(still) == len(a["items"]):
            return False
        a["items"] = still
        keys = {(i["first"], i["last4"]) for i in still}
        pk = a["packet"]
        for k in ("left_with_no_reply", "promises_not_kept"):
            pk[k] = [c for c in pk[k] if (c["first"], c["last4"]) in keys]
        pk["shared_by_the_brand"] = [dict(s, chats=[c for c in s["chats"] if (c["first"], c["last4"]) in keys]) for s in pk["shared_by_the_brand"]]
        pk["shared_by_the_brand"] = [s for s in pk["shared_by_the_brand"] if s["chats"]]
        a["text"], a["gate"] = write_agent(d["llm"], pk, history(a["user"], rec["day"]))
        return True

    def release(day):
        """The messages to send now. Each is handed out ONCE (leased_at): a sender that dies after sending never causes a second send;
        such a message stays 'leased' on the card for a person to look at."""
        with releasing:
            rec = ds.get(day)
            if not rec or rec.get("status") != "built" or (rec.get("approval_needed") and not rec.get("approved_by")):
                return []
            t = now()
            rewritten = False
            for a in rec["agents"]:
                m = next((m for m in rec["messages"] if m["id"] == "%s:%s" % (day, a["user"])), None)
                if not m or m["state"] != "pending" or m.get("checked_at"):
                    continue
                if recheck(rec, a, t):
                    m["text"], m["rewritten"] = a["text"], True
                    if not a["text"]:
                        m["state"] = "skipped"
                    rewritten = True
                m["checked_at"] = t
            if rewritten and rec.get("approval_needed"):
                rec["approved_by"], rec["approved_at"] = "", None          # the approval days: the owner sees the new text first
                ds.mutate(day, lambda _old: rec)
                return []
            if not any(m["to_kind"] == "lihi" for m in rec["messages"]):
                lt = lihi_text_of(rec)
                if lt:
                    rec["messages"].append({"id": "%s:lihi" % day, "to_kind": "lihi", "to_user": "lihi", "text": lt, "state": "pending"})
            out = []
            for m in rec["messages"]:
                if m["state"] == "pending" and not m.get("leased_at"):
                    m["leased_at"] = t
                    out.append(dict(m))
            ds.mutate(day, lambda _old: rec)
            return out

    # ---- auth
    def machine_ok():
        sent = request.headers.get("X-Digest-Token") or ""
        return bool(secret) and len(secret) >= 32 and hmac.compare_digest(sent.encode(), secret.encode())

    def deny():
        return jsonify({"ok": False, "error": "forbidden"}), 403

    def day_arg(v):
        return v if isinstance(v, str) and DAY_RE.match(v) else None

    def public(rec):
        return rec

    def no_store(resp):
        resp.headers["Cache-Control"] = "no-store, private"
        return resp

    # ---- manager routes
    @app.get("/api/dash/digest")
    def dash_digest():
        u, err = d["api_user"]()
        if err:
            return err
        if not (d["is_manager"](u) or "viewer" in u.get("roles", [])):
            return d["json_error"]("forbidden_role", 403, d["ui_lang"](u))
        day = day_arg(request.args.get("day")) or il_day(now())
        rec = ds.get(day)
        can_approve = owners.is_hidden(u["username"]) or "admin" in u.get("roles", [])
        return no_store(jsonify({"ok": True, "day": day, "rec": public(rec), "can_approve": can_approve,
                                 "schedule": {k: v for k, v in (G.schedule(date.fromisoformat(day)) or {}).items()}}))

    def approve(day, by):
        def m(rec):
            if not rec or rec.get("status") != "built":
                return None
            if not rec.get("approved_by"):
                rec["approved_by"], rec["approved_at"] = by, now()
            return rec
        return ds.mutate(day, m)

    @app.post("/api/dash/digest/approve")
    def dash_digest_approve():
        u, err = d["api_user"]()
        if err:
            return err
        if not (owners.is_hidden(u["username"]) or "admin" in u.get("roles", [])):
            return d["json_error"]("forbidden_role", 403, d["ui_lang"](u))
        day = day_arg((request.get_json(silent=True) or {}).get("day"))
        if not day:
            return d["json_error"]("bad_request", 400, d["ui_lang"](u))
        rec = approve(day, u["username"])
        return no_store(jsonify({"ok": bool(rec), "rec": rec}))

    @app.post("/api/dash/digest/build")
    def dash_digest_build():
        u, err = d["api_user"]()
        if err:
            return err
        if "admin" not in u.get("roles", []):
            return d["json_error"]("forbidden_role", 403, d["ui_lang"](u))
        body = request.get_json(silent=True) or {}
        day = day_arg(body.get("day"))
        if not day or day > il_day(now()):
            return d["json_error"]("bad_request", 400, d["ui_lang"](u))
        threading.Thread(target=build_day, args=(day, bool(body.get("force"))), daemon=True).start()
        return no_store(jsonify({"ok": True, "started": day}))

    # ---- machine routes (the Mac sender)
    @app.post("/api/digest/outbox")
    def m_outbox():
        if not machine_ok():
            return deny()
        day = day_arg((request.get_json(silent=True) or {}).get("day")) or il_day(now())
        return no_store(jsonify({"ok": True, "day": day, "messages": release(day)}))

    @app.post("/api/digest/ack")
    def m_ack():
        if not machine_ok():
            return deny()
        body = request.get_json(silent=True) or {}
        mid, st = body.get("id"), body.get("state")
        if not isinstance(mid, str) or st not in STATES_FINAL or not DAY_RE.match(mid[:10]):
            return jsonify({"ok": False, "error": "bad_request"}), 400

        def m(rec):
            if not rec:
                return None
            for x in rec.get("messages") or []:
                if x["id"] == mid and x["state"] == "pending":
                    x["state"], x["at"] = st, now()
                    x["proof"] = str(body.get("proof") or "")[:300]
                    return rec
            return None
        rec = ds.mutate(mid[:10], m)
        return jsonify({"ok": rec is not None})

    @app.post("/api/digest/approve")
    def m_approve():
        if not machine_ok():
            return deny()
        body = request.get_json(silent=True) or {}
        day, by = day_arg(body.get("day")), str(body.get("by") or "")
        if not day or not re.match(r"^[a-z][a-z0-9-]{1,30}$", by):
            return jsonify({"ok": False, "error": "bad_request"}), 400
        rec = approve(day, by)
        return jsonify({"ok": bool(rec)})

    @app.post("/api/digest/record")
    def m_record():
        """Read-only: the day's record (what the card shows), for the operator to put in front of Guy."""
        if not machine_ok():
            return deny()
        day = day_arg((request.get_json(silent=True) or {}).get("day")) or il_day(now())
        return no_store(jsonify({"ok": True, "day": day, "rec": ds.get(day)}))

    @app.post("/api/digest/build")
    def m_build():
        if not machine_ok():
            return deny()
        body = request.get_json(silent=True) or {}
        day = day_arg(body.get("day"))
        if not day or day > il_day(now()):
            return jsonify({"ok": False, "error": "bad_request"}), 400
        threading.Thread(target=build_day, args=(day, bool(body.get("force"))), daemon=True).start()
        return jsonify({"ok": True, "started": day})

    app.extensions["cs"]["digest"] = {"build_day": build_day, "release": release, "due": due, "store": ds}
    if d.get("start_thread"):
        def loop():
            while True:
                time.sleep(60)
                try:
                    day = due()
                    if day:
                        build_day(day)
                except Exception:                     # noqa: BLE001 — a failed build must never take the screen down
                    app.logger.exception("digest build failed")
        threading.Thread(target=loop, name="cs-digest", daemon=True).start()
