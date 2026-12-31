"""digest.py — the end-of-day message to every CS agent + the owner's daily summary (brief 2026-12-17_B, Guy).

Owner, 2026-12-17: every agent gets a short WhatsApp at the end of the shift that reads like a person wrote it: what was left with no
reply or not moved forward, and what was done well. It goes out FROM GUY'S NUMBER (055, "אני הבוס ואני יכול לפטר"), privately to each
agent; Lihi (screen user `agent-two`) owns the follow-up ("שליהי תהיה אחראית על לענות להם והכל"). the owner gets one short summary a day.

Owner, 2026-12-18 (replaces the sending part): "אני לא רוצה ... שיסנאו אותי עם ההודעות האלה. תשלח לליהי וליהי תחליט מה לשלוח ... תשלח לה מחר
בבוקר. והיא תחליט מה לשלוח לצוות." -> NOTHING is ever sent to an agent. The texts are DRAFTS in Lihi's voice; every morning (09:00 Israel,
the next run day: Friday's on Sunday) Lihi gets ONE private message with the day's drafts + the night shift's, every cited chat re-verified
that morning. She decides what goes to the team. the owner still gets his one summary, in the same morning release.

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
  POST /api/digest/complaints {partial?} machine, read-only: the open Shopify complaints of every brand as one message to Lihi (complaints.py, 2026-12-28)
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

import complaints
import review
import dashboard
import digest_gates as G
import engine_proxy
import llm
import owners
import quality

MACHINE_PATH_RE = re.compile(r"^/api/digest/(outbox|ack|approve|build|record|complaints|review-escalations)$")
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
REC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(-e)?$")     # a record: the day run ("2026-12-17") or that day's evening run ("2026-12-17-e")
BASELINE_DAYS = 7              # the team median every agent is compared with (the owner 2026-12-18: "תסתכל ביחס לאחרים")
APPROVAL_DAYS = 0              # 2026-12-18: the drafts go to Lihi, who decides; the owner's per-day approval was for messages FROM him to agents
MORNING = (9, 0)               # Lihi's package: the next run day at 09:00 Israel
MODEL = "claude-opus-5-5"
FETCH_WORKERS = 4
BUILD_BUDGET_S = 900
BUILD_RETRIES = 3            # an incomplete build (verification ran out of time) is retried; the 3rd is kept as it is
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
    "RULES: at most 4 short lines, like a person typing in a chat. Start with the agent's first name, then straight to the point: no "
    "warm-up line ('I went over the numbers', 'quick note'), no greeting, no sign-off. No headings, no bullet or numbered list, never a dash of any kind "
    "(em dash, en dash, double hyphen), at most one emoji and only on praise. "
    "You write AS LIHI, the CS team manager, to one of her agents (she reviews it and sends it herself): a real manager who just read the "
    "managers' numbers: short, direct, specific, firm. Lead with the most important problem. Never mention Lihi in the third person. "
    "`problems_in_numbers` are facts measured against the TEAM, say each one plainly with the agent's number next to the team's number: "
    "low_output = replies per hour far below the team, this is not acceptable; "
    "sends_drafts_unread = this share of replies went out exactly as the prefilled draft, not a single keystroke, against the team's share: "
    "that is clicking, not answering, read the customer and fix the draft before sending; "
    "too_fast_to_read = the median time from opening a chat to sending is too short to have read it, against the team's time; "
    "low_quality = Lihi's quality check score. Never invent a number, use only `numbers`. "
    "PRAISE ONLY what is in `good`, with its number. When `good` is empty there is NO praise and NO thanks at all (no 'nice work', no "
    "'thank you for your effort', no 'great job'). A high number of replies alone is never praise. "
    "Every chat you mention MUST be written exactly as given: the customer's first name, then the last 4 digits in brackets like (…4821). "
    "Mention EVERY chat in `left_with_no_reply` and `promises_not_kept`, and only those. Never invent a chat, a number or a fact. "
    "Say exactly what `what_happened` says and no more: an open chat has the customer's LAST message still waiting; a closed chat was "
    "closed without an answer to the customer's LAST message. For ANY chat, never write that nobody answered the customer, that it has "
    "no answer at all, or that the customer got no answer (earlier messages may have been answered). "
    "Write brand names exactly as given; in Hebrew put a hyphen after a prefix letter before a Latin word (ב-revora, של-selera). "
    "Say that the chats are handled first thing at the start of the next shift. A chat in `shared_by_the_brand` was opened by nobody: "
    "say it is on everyone who was on shift in that brand, not on this person alone. "
    "Direct, never humiliating, no insults, no threats. Nothing to say (no problem, no chat, nothing in `good`) = return an empty text. "
    "VARY the wording: do not reuse the openings or phrases of `your_last_messages_to_this_person`. "
    "Answer with JSON only: {\"text\": \"...\"}."
)
GUY_STYLE = (
    "אתה כותב לגיא, הבעלים, סיכום יומי אחד של צוות השירות, בעברית מדוברת וקצרה. 3 עד 5 שורות, בלי טבלה, בלי כותרות, בלי מקפים ארוכים. "
    "מי חלש ובמה, במספרים מול הצוות (תשובות לשעה, אחוז שנשלח בלי שום עריכה, זמן מפתיחה לשליחה, ציון האיכות), מי באמת טוב, כמה שיחות "
    "נשארו בלי מענה להודעה האחרונה לפי מותג, ודבר אחד שדורש ממנו החלטה רק אם יש כזה. רק מהעובדות שקיבלת, בלי להמציא, בלי מחמאות סתם. "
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
    allowed = [str(x) for x in re.findall(r"\d{4}", json.dumps([packet.get("good"), packet.get("numbers")], ensure_ascii=False))]
    payload = dict(packet, your_last_messages_to_this_person=history)
    problems = []
    for _ in range(2):
        try:
            text = _call_llm(call, STYLE.get(lang, STYLE["he"]) + RULES, dict(payload, refused_before=problems) if problems else payload)
        except llm.LLMError as e:
            return "", ["llm:" + e.code]
        text = llm_humanize(text)
        if not text and not cited and not packet.get("problems_in_numbers"):
            return "", []                     # nothing to say, the model chose silence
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


def agent_metrics(evts, outcomes, lo, hi, scores):
    """ONE agent: its sorted activity events, its quality.analyse outcomes, the window, its quality scores -> the managers' numbers
    (the same functions the board uses: dashboard.intervals / handle_times, quality.analyse 'untouched')."""
    sends = [e for e in evts if e.get("k") in dashboard.REPLY_KINDS and lo <= e["ts"] < hi]
    active = sum(e2 - s2 for s2, e2, _ in dashboard.clip(dashboard.intervals(evts), lo, hi))
    hts = [x for ev, x in dashboard.handle_times(evts) if lo <= ev["ts"] < hi]
    so = [o for o in outcomes if o["kind"] == "send" and lo <= o["ts"] < hi]
    return {"sends": len(sends), "active_h": round(active / 3600.0, 1),
            "per_hour": round(len(sends) / (active / 3600.0), 1) if active >= 1800 else None,
            "aht_s": dashboard._median(hts), "handled": len(hts),
            "untouched_pct": round(100.0 * sum(1 for o in so if o["untouched"]) / len(so)) if len(so) >= 10 else None,
            "quality_avg": round(sum(scores) / len(scores), 1) if scores else None, "quality_n": len(scores)}


def numbers_for(m, team):
    if not G.PACE_PROVEN:                                  # see digest_gates.PACE_PROVEN: no unproven number reaches a person
        return {"replies_sent_from_the_screen": m["sends"], "pct_sent_without_any_edit": m["untouched_pct"],
                "team_pct_sent_without_any_edit": team.get("untouched_pct"), "lihi_quality_score_of_5": m["quality_avg"],
                "quality_checks": m["quality_n"]}
    return {"replies_sent": m["sends"], "active_hours": m["active_h"], "replies_per_hour": m["per_hour"],
            "team_replies_per_hour": team.get("per_hour"), "median_seconds_open_to_send": m["aht_s"],
            "team_median_seconds_open_to_send": team.get("aht_s"), "pct_sent_without_any_edit": m["untouched_pct"],
            "team_pct_sent_without_any_edit": team.get("untouched_pct"), "lihi_quality_score_of_5": m["quality_avg"],
            "quality_checks": m["quality_n"]}


def praise_of(good, m, team):
    out = []
    if "high_output" in good:
        out.append({"what": "replies per hour well above the team", "you": m["per_hour"], "team": team.get("per_hour")})
    if "high_quality" in good:
        out.append({"what": "Lihi's quality check", "avg_score_of_5": m["quality_avg"], "checks": m["quality_n"]})
    return out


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

    def window(self, day, slot, exclude=()):
        """-> (lo, cutoff, events, shift, writers, m_lo, m_hi) or None. day: the Israel day; slot: day | evening."""
        sch = G.schedule(date.fromisoformat(day))
        users = self.roster()
        nxt = dashboard.next_day(day)
        if slot == "day":
            if not sch:
                return None
            lo, cutoff = sch["window_lo"], sch["cutoff"]
            events = self.log.events(day)
            shift = G.on_shift(users, events, self.log.presence(day))
            for a in G.evening_agents(events, cutoff, dashboard.day_start(nxt)):
                shift.pop(a, None)                       # an evening/night shift gets its message after it ends (the owner 2026-12-18)
            return lo, cutoff, events, shift, set(shift), dashboard.day_start(day), min(dashboard.day_start(nxt), self.clock())
        lo = sch["cutoff"] if sch else G._at(date.fromisoformat(day), 16, 30)
        hi = G._at(date.fromisoformat(nxt), 8, 0)
        whole = [e for e in self.log.events(day) + self.log.events(nxt) if isinstance(e.get("ts"), (int, float)) and e["ts"] < hi]
        events = [e for e in whole if e["ts"] >= lo]
        pres = {}
        for dd in (day, nxt):
            for u, mins in self.log.presence(dd).items():
                pres.setdefault(u, set()).update(m for m in mins if lo <= m * 60 < hi)
        shift = G.on_shift(users, events, pres)
        writers = (G.evening_agents(whole, lo, hi) & set(shift)) - set(exclude)     # whole day: staying late is not a night shift
        last = max((e["ts"] for e in events if e.get("u") in writers), default=lo)
        return lo, max(lo, min(hi, last) - 30 * 60), events, shift, writers, lo, min(hi, self.clock())

    def baseline(self, day):
        """The team median of the last BASELINE_DAYS Israel days (every agent-day with an hour of real work)."""
        rows, roster = [], {u["username"] for u in self.roster()}
        d0 = date.fromisoformat(day)
        for i in range(BASELINE_DAYS):
            dd = (d0 - timedelta(days=i)).isoformat()
            ev = [e for e in self.log.events(dd) if e.get("u") in roster and isinstance(e.get("ts"), (int, float))]
            if ev:
                rows += list(self.metrics_for(ev, dashboard.day_start(dd), dashboard.day_start(dashboard.next_day(dd)),
                                              {e["u"] for e in ev}, [dd]).values())
        return G.team_baseline(rows)

    def metrics_for(self, events, lo, hi, agents, qdays):
        by = {}
        for e in sorted(events, key=lambda e: e["ts"]):
            if e.get("u") in agents:
                by.setdefault(e["u"], []).append(e)
        outs = quality.analyse(events)
        scores = {}
        q = self.d.get("quality")
        if q is not None:
            for r in q.ratings(qdays):
                if isinstance(r.get("score"), (int, float)) and not isinstance(r.get("score"), bool):
                    scores.setdefault(r.get("agent"), []).append(r["score"])
        return {a: agent_metrics(by.get(a, []), [o for o in outs if o["u"] == a], lo, hi, scores.get(a, [])) for a in agents}

    def build(self, day, slot="day", exclude=()):
        rec_key = day if slot == "day" else day + "-e"
        now = self.clock()
        w = self.window(day, slot, exclude)
        if w is None:
            return {"day": rec_key, "slot": slot, "status": "no_run", "why": "saturday"}
        lo, cutoff, events, shift, writers, m_lo, m_hi = w
        deadline = now + BUILD_BUDGET_S
        users = self.roster()
        names = {u["username"]: u.get("display_name") or u["username"] for u in users}
        langs = {u["username"]: G.msg_lang(u["username"]) for u in users}
        if not writers:
            return {"day": rec_key, "slot": slot, "status": "no_run", "why": "nobody_on_shift", "built_at": now}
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
                    if w is not None and lo <= w < cutoff:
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
            item, why = (G.verify_promise(t, ex, now) if is_promise else G.verify(t, ex, lo, cutoff, now))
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
        # ---- the managers' numbers against the team (the owner 2026-12-18: "תבדוק את כל הנתונים במערכת של המנהלים")
        team = self.baseline(day)
        qdays = [day] if slot == "day" else [day, dashboard.next_day(day)]
        mets = self.metrics_for(events, m_lo, m_hi, writers, qdays)
        # ---- packets
        agents = []
        for a in sorted(writers):
            m = mets[a]
            probs, good = G.verdicts(m, team)
            mine = [f for f in found if f["mode"] == "personal" and a in f["agents"]]
            shared = {}
            for f in found:
                if f["mode"] == "shared" and a in f["agents"]:
                    shared.setdefault(f["brand"], []).append(f)
            packet = {"lang": langs.get(a, "en"), "agent_first_name": first_name(names.get(a)).capitalize() if langs.get(a) == "en" else first_name(names.get(a)),
                      "day": day, "shift": slot, "numbers": numbers_for(m, team), "problems_in_numbers": probs,
                      "left_with_no_reply": [self._cite(f) for f in mine if f["kind"] in ("open", "closed")],
                      "promises_not_kept": [self._cite(f) for f in mine if f["kind"] == "promise"],
                      "shared_by_the_brand": [{"brand": b, "chats": [self._cite(f) for f in fs]} for b, fs in sorted(shared.items())],
                      "good": praise_of(good, m, team)}
            agents.append({"user": a, "name": names.get(a, a), "lang": packet["lang"], "packet": packet, "metrics": m, "verdicts": probs, "praise": good,
                           "items": [dict(f) for f in mine] + [dict(f) for fs in shared.values() for f in fs]})
        return {"day": rec_key, "base_day": day, "slot": slot, "team": team, "status": "built", "built_at": now, "cutoff": cutoff, "window_lo": lo,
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


# ---------------------------------------------------------------- record helpers

def outbox_ids(rec):
    return [m["id"] for m in rec.get("messages") or []]


def messages_of(rec, guy_text, lihi_text):
    """Never a message to an agent (the owner 2026-12-18): Lihi decides what goes to the team."""
    msgs = []
    if lihi_text:
        msgs.append({"id": "%s:lihi" % rec["day"], "to_kind": "lihi", "to_user": "lihi", "text": lihi_text, "state": "pending"})
    if guy_text:
        msgs.append({"id": "%s:guy" % rec["day"], "to_kind": "guy", "to_user": "guy", "text": guy_text, "state": "pending"})
    return msgs


def morning_after(day):
    """Lihi's package for `day`: the next run day at 09:00 Israel (Thursday's -> Friday, Friday's -> Sunday)."""
    d = date.fromisoformat(day[:10]) + timedelta(days=1)
    while d.weekday() not in G.SCHEDULE:
        d += timedelta(days=1)
    return G._at(d, *MORNING)


def _n(x):
    return ("%g" % round(x, 1)) if isinstance(x, (int, float)) else "?"


def _vs(fmt, mine, team, unit=""):
    """'<mine> ... מול <team> בצוות' — the comparison is dropped, never printed as '?', when the team number is missing."""
    s = fmt % _n(mine)
    return s + (" מול %s%s בצוות" % (_n(team), unit) if isinstance(team, (int, float)) else "")


def agent_line(a, team):
    """ONE short line per agent for Lihi's message, built in code from the verdicts and the verified chats (no model: nothing invented)."""
    m, t, parts = a.get("metrics") or {}, team or {}, []
    for v in a.get("verdicts") or []:
        if v == "low_output":
            parts.append(_vs("קצב %s לשעה", m.get("per_hour"), t.get("per_hour")))
        elif v == "sends_drafts_unread":
            parts.append(_vs("%s%% נשלחו בלי שום עריכה", m.get("untouched_pct"), t.get("untouched_pct"), "%"))
        elif v == "too_fast_to_read":
            parts.append(_vs("%s שניות מפתיחה לשליחה", m.get("aht_s"), t.get("aht_s")))
        elif v == "low_quality":
            parts.append("ציון איכות %s" % _n(m.get("quality_avg")))
    its = a.get("items") or []
    for kind, one, many in (("closed", "שיחה נסגרה בלי מענה להודעה האחרונה", "שיחות נסגרו בלי מענה להודעה האחרונה"),
                            ("open", "שיחה פתוחה מחכה", "שיחות פתוחות מחכות"), ("promise", "הבטחה שלא קוימה", "הבטחות שלא קוימו")):
        k = sum(1 for i in its if i.get("kind") == kind)
        if k:
            parts.append(one if k == 1 else "%d %s" % (k, many))
    if "high_output" in (a.get("praise") or []):
        parts.append(_vs("קצב גבוה, %s לשעה", m.get("per_hour"), t.get("per_hour")))
    return "; ".join(parts) or "אין מה להעיר"


# ---- the owner's summary (2026-12-18, same rule as Lihi's package): built in CODE from verified numbers, never model free text.
# Every line about a person is made ONLY of these parts; guy_text_ok() refuses any other line (an interpretation such as
# "עורך הרבה ומוציא מעט" can never reach Guy).
GUY_HEAD = r"סיכום הצוות ל-\d{1,2}\.\d{1,2}\. תשובה = הודעה שנשלחה מהמסך; שיחה נספרת רק אחרי שנקראה שוב בדונדי\."
GUY_PARTS = (r"\d+ תשובות", r"\d+% מהן בלי שום עריכה( \(צוות \d+%\))?", r"שיחה אחת נסגרה בלי מענה להודעה האחרונה",
             r"\d+ שיחות נסגרו בלי מענה להודעה האחרונה", r"שיחה אחת פתוחה מחכה", r"\d+ שיחות פתוחות מחכות",
             r"הבטחה אחת לא קוימה", r"\d+ הבטחות לא קוימו", r"ציון איכות של ליהי [\d.]+ \(\d+ בדיקות\)")
GUY_TAIL = (r"לא נעשתה היום בדיקת איכות לאף נציג\.", r"הטיוטות לצוות אצל ליהי, בכרטיס הודעות סוף יום בלוח המנהלים\.")


def _count(n, one, many):
    return one if n == 1 else "%d %s" % (n, many)


def guy_line_of(a, team, label=""):
    m, t = a.get("metrics") or {}, team or {}
    parts = ["%d תשובות" % (m.get("sends") or 0)]
    if isinstance(m.get("untouched_pct"), (int, float)):
        parts.append("%d%% מהן בלי שום עריכה" % m["untouched_pct"] + (" (צוות %d%%)" % t["untouched_pct"] if isinstance(t.get("untouched_pct"), (int, float)) else ""))
    its = a.get("items") or []
    for kind, one, many in (("closed", "שיחה אחת נסגרה בלי מענה להודעה האחרונה", "שיחות נסגרו בלי מענה להודעה האחרונה"),
                            ("open", "שיחה אחת פתוחה מחכה", "שיחות פתוחות מחכות"), ("promise", "הבטחה אחת לא קוימה", "הבטחות לא קוימו")):
        k = sum(1 for i in its if i.get("kind") == kind)
        if k:
            parts.append(_count(k, one, many))
    if m.get("quality_n"):
        parts.append("ציון איכות של ליהי %g (%d בדיקות)" % (m["quality_avg"], m["quality_n"]))
    return "%s%s: %s" % (first_name(a.get("name") or a.get("user")).capitalize() if a.get("lang") == "en" else first_name(a.get("name") or a.get("user")),
                         label, "; ".join(parts))


def guy_text_of(rec, prev_ev=None):
    dd = date.fromisoformat(rec["day"][:10])
    lines = ["סיכום הצוות ל-%d.%d. תשובה = הודעה שנשלחה מהמסך; שיחה נספרת רק אחרי שנקראה שוב בדונדי." % (dd.day, dd.month)]
    lines += [guy_line_of(a, rec.get("team")) for a in rec.get("agents") or []]
    if prev_ev and prev_ev.get("status") == "built":
        pd = date.fromisoformat(prev_ev["day"][:10])
        lines += [guy_line_of(a, prev_ev.get("team"), " (ערב %d.%d)" % (pd.day, pd.month)) for a in prev_ev.get("agents") or []]
    if not any((a.get("metrics") or {}).get("quality_n") for a in rec.get("agents") or []):
        lines.append("לא נעשתה היום בדיקת איכות לאף נציג.")
    if any(a.get("text") for a in rec.get("agents") or []):
        lines.append("הטיוטות לצוות אצל ליהי, בכרטיס הודעות סוף יום בלוח המנהלים.")
    return "\n".join(lines)


def guy_text_ok(text):
    """-> the lines that are NOT made only of verified parts ([] = ok)."""
    part = re.compile(r"(?:%s)$" % "|".join(GUY_PARTS))
    bad = []
    for i, ln in enumerate(str(text or "").splitlines()):
        if i == 0 and re.fullmatch(GUY_HEAD, ln):
            continue
        if any(re.fullmatch(t, ln) for t in GUY_TAIL):
            continue
        mm = re.fullmatch(r"[^:;\n]{1,40}?(?: \(ערב \d{1,2}\.\d{1,2}\))?: (.+)", ln)
        if not (mm and all(part.match(x) for x in mm.group(1).split("; "))):
            bad.append(ln)
    return bad


def lihi_text_of(rec, ev=None, extra=""):
    """ONE SHORT message to Lihi (the owner 2026-12-04: an outgoing message reads like a person typing; no bold, no greeting): a line per agent,
    and where the full drafts are (the board card, with a copy button). She decides what is sent."""
    rows = [(a, False) for a in rec.get("agents") or []] + [(a, True) for a in (ev or {}).get("agents") or []]
    if not rows or not any(a.get("text") for a, _ in rows):
        return extra or ""          # no drafts that day: the review block (answers that need fixing) still goes, alone
    dd = date.fromisoformat(rec["day"][:10])
    lines = ["ליהי, טיוטות לצוות על %d.%d. לא נשלח להם כלום, את מחליטה מה לשלוח ולמי." % (dd.day, dd.month)]
    for a, night in rows:
        nm = first_name(a.get("name") or a.get("user"))
        nm = nm.capitalize() if a.get("lang") == "en" else nm
        lines.append("%s%s: %s" % (nm, " (ערב)" if night else "", agent_line(a, rec.get("team"))))
    lines.append("הנוסחים המלאים עם כפתור העתקה: לוח המנהלים, כרטיס הודעות סוף יום לצוות, תאריך %d.%d." % (dd.day, dd.month))
    return "\n".join(lines) + (("\n\n" + extra) if extra else "")


def shabbat_hold(ts):
    """Nothing leaves from Friday 16:00 to Saturday 19:00 Israel time (held, sent after)."""
    t = G.il(ts)
    return (t.weekday() == 4 and t.hour >= 16) or (t.weekday() == 5 and t.hour < 19)


def approval_needed(store, day, n=APPROVAL_DAYS):
    """The first n days that were ever APPROVED need Guy; from then on a day goes out by itself."""
    approved = {str(r.get("day"))[:10] for r in store.recent(60) if isinstance(r, dict) and r.get("approved_by")} - {str(day)[:10]}
    return len(approved) < n                                   # DAYS: a day and its evening run are one approval day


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
            if r.get("day") == day or r.get("day") == str(day) + "-e" or str(r.get("day")) == str(day).replace("-e", ""):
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
        if rec.get("slot") == "evening":
            rec["guy_text"] = ""                           # the owner gets ONE summary a day: the evening is folded into the next day's
            return rec
        prev = ds.get(dashboard.prev_day(rec.get("base_day") or rec["day"]) + "-e") or {}
        text = guy_text_of(rec, prev)                      # code, not a model: only what the data proves (the owner's summary rule)
        rec["guy_text"] = "" if guy_text_ok(text) else text
        return rec

    tries = {}                                              # day -> incomplete (timed-out) builds not stored so far

    def build_day(day, force=False):
        """day: a record key, "YYYY-MM-DD" (the day run) or "YYYY-MM-DD-e" (that day's evening/night run)."""
        with building:
            cur = ds.get(day)
            if cur and not force:
                return cur
            if cur and any(m.get("state") != "pending" for m in cur.get("messages") or []):
                return cur                                   # something already left: never rebuilt
            told = [a["user"] for a in ((ds.get(day[:10]) or {}).get("agents") or []) if a.get("text")] if day.endswith("-e") else []
            rec = builder.build(day[:10], "evening" if day.endswith("-e") else "day", told)      # never two messages for one shift
            # 2026-12-18 live: the engine was slow right after a deploy, the build ran out of time before verifying ANY chat
            # (build_timeout 272/272) and the record was stored as "nothing to say" -> never retried. An incomplete build is not
            # stored: the scheduler (or the next manual build) tries again; only the BUILD_RETRIES-th incomplete build is kept.
            timeouts = (rec.get("dropped") or {}).get("build_timeout") or 0
            if rec.get("status") == "built" and timeouts:
                tries[day] = tries.get(day, 0) + 1
                if tries[day] < BUILD_RETRIES:
                    return dict(cur or {}, day=day, status=(cur or {}).get("status") or "retry", retry=tries[day], why_retry="build_timeout")
            tries.pop(day, None)
            if rec.get("status") == "built":
                rec = write_all(rec)
                rec["approval_needed"] = approval_needed(ds, day)
                rec["approved_by"], rec["approved_at"] = "", None
                rec["messages"] = messages_of(rec, rec.get("guy_text"), "")
            return ds.mutate(day, lambda _old: rec)

    def due(evening=True):
        """The scheduler -> the record keys to build now: today's day run once its time has passed; an evening run once every evening
        agent of that evening has been idle for an hour (or at 08:00 the next morning at the latest)."""
        t = now()
        out = []
        day = il_day(t)
        sch = G.schedule(date.fromisoformat(day))
        if sch and sch["run_at"] <= t <= sch["run_at"] + 6 * 3600 and not ds.get(day):
            out.append(day)
        if evening:
            for dd in (dashboard.prev_day(day), day):
                if ds.get(dd + "-e"):
                    continue
                s2 = G.schedule(date.fromisoformat(dd))
                lo = s2["cutoff"] if s2 else G._at(date.fromisoformat(dd), 16, 30)
                hi = G._at(date.fromisoformat(dashboard.next_day(dd)), 8, 0)
                if t < lo + 1800 or t > hi + 6 * 3600:
                    continue
                ev = [e for e in builder.log.events(dd) + builder.log.events(dashboard.next_day(dd))
                      if isinstance(e.get("ts"), (int, float)) and e["ts"] < hi]
                who = G.evening_agents(ev, lo, hi)
                if not who:
                    continue
                last = max(e["ts"] for e in ev if e.get("u") in who and e["ts"] >= lo)
                if t >= hi or t - last >= G.IDLE_END_S:
                    out.append(dd + "-e")
        return out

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
        """The messages to send now: Lihi's morning package (+ the owner's summary) of a DAY record, once its morning has come. Every cited chat
        (the day's and its evening's) is verified again first. Each message is handed out ONCE (leased_at)."""
        with releasing:
            if day.endswith("-e"):
                return []                                   # the evening's drafts travel inside the day's morning package
            rec = ds.get(day)
            if not rec or rec.get("status") != "built" or (rec.get("approval_needed") and not rec.get("approved_by")):
                return []
            t = now()
            if shabbat_hold(t) or t < morning_after(rec["day"]):
                return []
            if not any(m["to_kind"] == "lihi" for m in rec["messages"]):
                ev = ds.get(day + "-e")
                ev = ev if ev and ev.get("status") == "built" else None
                for r in (rec, ev):
                    for a in (r or {}).get("agents") or []:
                        if a.get("text") and not a.get("checked_at"):
                            recheck(r, a, t)
                            a["checked_at"] = t
                if ev:
                    ds.mutate(day + "-e", lambda _old: ev)
                try:      # the answers that need fixing (engine/AgentReview.gs) travel INSIDE this message: best effort, never a reason to hold it
                    rv_text, _n = review.collect(builder.engine, sorted(d["engines"]))
                except Exception:                      # noqa: BLE001
                    rv_text = ""
                lt = lihi_text_of(rec, ev, rv_text)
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

    def rec_arg(v):
        return v if isinstance(v, str) and REC_RE.match(v) else None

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
        return no_store(jsonify({"ok": True, "day": day, "rec": public(rec), "evening": public(ds.get(day + "-e")), "can_approve": can_approve,
                                 "schedule": {k: v for k, v in (G.schedule(date.fromisoformat(day)) or {}).items()}}))

    def approve(day, by):
        """A day key approves the day run AND its evening run (whatever is built and waiting); a '-e' key approves only the evening."""
        def m(rec):
            if not rec or rec.get("status") != "built":
                return None
            if not rec.get("approved_by"):
                rec["approved_by"], rec["approved_at"] = by, now()
            return rec
        first = ds.mutate(day, m)
        if not day.endswith("-e"):
            ev = ds.mutate(day + "-e", m)
            return first or ev
        return first

    @app.post("/api/dash/digest/approve")
    def dash_digest_approve():
        u, err = d["api_user"]()
        if err:
            return err
        if not (owners.is_hidden(u["username"]) or "admin" in u.get("roles", [])):
            return d["json_error"]("forbidden_role", 403, d["ui_lang"](u))
        day = rec_arg((request.get_json(silent=True) or {}).get("day"))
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
        day = rec_arg(body.get("day"))
        if not day or day[:10] > il_day(now()):
            return d["json_error"]("bad_request", 400, d["ui_lang"](u))
        threading.Thread(target=build_day, args=(day, bool(body.get("force"))), daemon=True).start()
        return no_store(jsonify({"ok": True, "started": day}))

    # ---- machine routes (the Mac sender)
    @app.post("/api/digest/outbox")
    def m_outbox():
        if not machine_ok():
            return deny()
        today = il_day(now())
        out, dd = [], today
        for _ in range(4):                                   # Friday's package leaves on Sunday: look back over the weekend
            dd = dashboard.prev_day(dd)
            out += release(dd)
        return no_store(jsonify({"ok": True, "day": today, "messages": out}))

    @app.post("/api/digest/ack")
    def m_ack():
        if not machine_ok():
            return deny()
        body = request.get_json(silent=True) or {}
        mid, st = body.get("id"), body.get("state")
        key = mid.rsplit(":", 1)[0] if isinstance(mid, str) and ":" in mid else ""
        if not isinstance(mid, str) or st not in STATES_FINAL or not REC_RE.match(key):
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
        rec = ds.mutate(key, m)
        return jsonify({"ok": rec is not None})

    @app.post("/api/digest/approve")
    def m_approve():
        if not machine_ok():
            return deny()
        body = request.get_json(silent=True) or {}
        day, by = rec_arg(body.get("day")), str(body.get("by") or "")
        if not day or not re.match(r"^[a-z][a-z0-9-]{1,30}$", by):
            return jsonify({"ok": False, "error": "bad_request"}), 400
        rec = approve(day, by)
        return jsonify({"ok": bool(rec)})

    @app.post("/api/digest/record")
    def m_record():
        """Read-only: the day's record (what the card shows), for the operator to put in front of Guy."""
        if not machine_ok():
            return deny()
        day = rec_arg((request.get_json(silent=True) or {}).get("day")) or il_day(now())
        return no_store(jsonify({"ok": True, "day": day, "rec": ds.get(day)}))

    @app.post("/api/digest/complaints")
    def m_complaints():
        if not machine_ok():
            return deny()
        body = request.get_json(silent=True) or {}
        return no_store(jsonify(complaints.collect(builder.engine, sorted(d["engines"]), d["store"].all(), now(), body.get("partial") is True)))

    @app.post("/api/digest/review-escalations")
    def m_review_escalations():
        """Machine, read-only: medical findings still open 24 hours after they were found (Owner, 2026-12-31). The Mac routine writes ONE line each to the HQ inbox:
        no WhatsApp, no mail. Nothing else here is a notification."""
        if not machine_ok():
            return deny()
        return no_store(jsonify({"ok": True, "items": review.escalations(builder.engine, sorted(d["engines"]))}))

    @app.post("/api/digest/build")
    def m_build():
        if not machine_ok():
            return deny()
        body = request.get_json(silent=True) or {}
        day = rec_arg(body.get("day"))
        if not day or day[:10] > il_day(now()):
            return jsonify({"ok": False, "error": "bad_request"}), 400
        threading.Thread(target=build_day, args=(day, bool(body.get("force"))), daemon=True).start()
        return jsonify({"ok": True, "started": day})

    app.extensions["cs"]["digest"] = {"build_day": build_day, "release": release, "due": due, "store": ds, "log": d["log"]}
    if d.get("start_thread"):
        def loop():
            n = 0
            while True:
                time.sleep(60)
                n += 1
                try:
                    for key in due(evening=(n % 5 == 0)):      # the evening check reads two days of activity: every 5 min
                        build_day(key)
                except Exception:                     # noqa: BLE001 — a failed build must never take the screen down
                    app.logger.exception("digest build failed")
        threading.Thread(target=loop, name="cs-digest", daemon=True).start()
