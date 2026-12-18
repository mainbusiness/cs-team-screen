"""digest_gates.py — the gates of the end-of-day team message (brief 2026-12-17_B, Guy).

Pure functions, no Flask, no network: every input is passed in, so each rule has a test (tests/test_digest_gates.py).

Why this file exists (DECISIONS 2026-12-04): "102 closed with no answer" went to the CS group; 40 of 40 listed chats HAD our replies.
A scolding that is not true destroys trust in the whole system faster than no scolding. So nothing reaches an agent unless:

  1. LIVE VERIFICATION (verify): the ticket, read fresh from the engine at send time, ends on a CUSTOMER message that asks for
     something (not "תודה", not 👍, not a sticker), and there is no reply to it on ANY path we can see: a message of ours after it in the
     conversation (screen, Dondy by hand, Gmail, bot, template), the screen's own confirmed send to that exact message (wa_sig), a send
     queued after it, a bot that still holds the chat. Anything we cannot prove is DROPPED with a reason, never sent.
  2. FAIRNESS (fair): the customer's message came in before the cutoff (16:30 Sun-Thu, 12:30 Friday), the agent was on shift today,
     and the brand is one the agent works.
  3. ATTRIBUTION (attribute): closed with no reply -> the agent who closed it. Left open -> the LAST agent who opened it after the
     customer wrote (personal). Nobody opened it -> everyone on shift in that brand (shared). Closed in Dondy by hand -> unverifiable, dropped.
  4. TEXT GATE (check_text): the written message cites exactly the verified chats (first name + last 4 digits), no internal id,
     no dash, at most 6 lines, no numbered list, the agent's language.
"""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Jerusalem")
OPEN_ST = ("ready", "action", "health", "delay")          # waiting for a person (dashboard.OPEN_ST)
ANSWERED_ST = ("sent", "wa_queued")                       # a person's reply went out / is queued
CLOSED_ST = ("done", "noreply")
OURS = ("us", "agent", "team", "bot", "human")

# the owner's decisions (grilling 2026-12-17, "תעשה את הדברים"): Sun-Thu run 17:05, cutoff 16:30; Friday run 13:05, cutoff 12:30; Saturday none.
# Python weekday: Mon=0 .. Sun=6.
SCHEDULE = {6: ((17, 5), (16, 30)), 0: ((17, 5), (16, 30)), 1: ((17, 5), (16, 30)), 2: ((17, 5), (16, 30)), 3: ((17, 5), (16, 30)),
            4: ((13, 5), (12, 30))}
MAX_LINES = 6
PROMISE_MIN_H = 20       # "I'll check and get back" with nothing after it for this long (wall hours) = not moved forward

# ---------------------------------------------------------------- time

def il(ts):
    return datetime.fromtimestamp(ts, TZ)


def parse_ts(s):
    if isinstance(s, (int, float)) and not isinstance(s, bool):
        return float(s) / (1000.0 if s > 1e11 else 1.0)
    if not s or not isinstance(s, str):
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.timestamp()


def _at(day, h, m):
    return datetime(day.year, day.month, day.day, h, m, tzinfo=TZ).timestamp()


def schedule(day):
    """day: date -> {run_at, cutoff, day_lo, window_lo} epochs, or None on a day with no run (Saturday).
    window_lo = the previous run day's cutoff: a message that came in after yesterday's cutoff is TODAY's to answer."""
    s = SCHEDULE.get(day.weekday())
    if not s:
        return None
    prev = day - timedelta(days=1)
    for _ in range(7):
        if prev.weekday() in SCHEDULE:
            break
        prev -= timedelta(days=1)
    (rh, rm), (ch, cm) = s
    ph, pm = SCHEDULE[prev.weekday()][1]
    return {"run_at": _at(day, rh, rm), "cutoff": _at(day, ch, cm), "day_lo": _at(day, 0, 0), "window_lo": _at(prev, ph, pm)}


# ---------------------------------------------------------------- does the customer's message ask for anything

_ACK_WORDS = set("""
תודה תודהה תודה! תודה רבה רבה ממש המון אחלה סבבה סבבהה מעולה מצוין מצויין יופי טוב בסדר אוקי אוקיי אוקיי. קיבלתי הבנתי מושלם
נהדר נפלא מקסים מדהים יאללה ok okay okey k kk thanks thank you thx ty great perfect cool fine got it noted sure yes yep אחלה! לילה טוב
שבוע טוב ערב טוב בוקר טוב שבת שלום יום יום טוב סוף ותודה, תודה. אוקי. סבבה. ❤ ❤️ 🙏 👍 👌 😊 🙂 😍 ✅ 🌹 💕 💙 💜 🥰 🤗
""".split())
_EMOJI_ONLY = re.compile(r"^[\W_\s‍️\U0001F000-\U0001FAFF☀-➿]*$")
_QUESTION = re.compile(r"[?？]|\b(when|where|why|how|what|can you|could you|please|cancel|refund)\b|מתי|איפה|למה|איך|מה |האם|אפשר|תבטל|ביטול|החזר|תחזיר|תשלח|עדיין|לא קיבלתי|לא הגיע|בבקשה|תענו|דחוף", re.I)


def needs_reply(text, photos=None):
    """False for a message that asks for nothing: empty (a sticker / a photo with no words is not judged: we cannot read it),
    emoji or punctuation only, or up to four plain acknowledgement words ("תודה רבה", "אוקי סבבה", "thanks!"). Same idea as the engine's
    dsAckOnly_ (DayStats.gs), stricter: a question mark or an ask word always means it needs a reply."""
    t = str(text or "").strip()
    if not t:
        return False
    if _QUESTION.search(t):
        return True
    if _EMOJI_ONLY.match(t):
        return False
    words = [w for w in re.split(r"[\s,.!]+", t.lower()) if w]
    if 0 < len(words) <= 4 and all(w in _ACK_WORDS or _EMOJI_ONLY.match(w) for w in words):
        return False
    return True


_PROMISE = re.compile(r"אבדוק|בודק(?:ת)? (?:את זה|ו?אחזור|ומעדכ)|אחזור אלי|אחזור אל|אעדכן אות|נעדכן אות|נחזור אלי|אחזור עם תשובה|"
                      r"i(?:'ll| will) (?:check|look into|get back|update you|follow up)|let me check|we(?:'ll| will) (?:get back|update you)", re.I)


def is_promise(text):
    return bool(_PROMISE.search(str(text or "")))


# ---------------------------------------------------------------- 1. live verification

def _msgs(extras):
    conv = [m for m in ((extras or {}).get("conversation") or []) if isinstance(m, dict) and parse_ts(m.get("at")) is not None]
    return sorted(conv, key=lambda m: parse_ts(m["at"]))


def _ours(m):
    return m.get("who") in OURS


def verify(ticket, extras, win_lo, cutoff, now):
    """One ticket read fresh from the engine (apiTicketFull: ticket + extras). -> (item, None) or (None, reason).
    item = {kind: open|closed, at: the customer's message epoch, text, sig}. Every path that could hold a reply is checked; any doubt = a reason."""
    if not isinstance(ticket, dict):
        return None, "no_ticket"
    msgs = _msgs(extras)
    if not msgs:
        return None, "no_conversation"
    last = msgs[-1]
    if _ours(last):
        return None, "answered_in_conversation"           # a reply of ours (any path: screen, Dondy, Gmail, bot, template) is the last word
    cust = last
    at = parse_ts(cust["at"])
    if not (win_lo <= at < cutoff):
        return None, "outside_window"                     # fairness: came in after the cutoff, or before the window (yesterday's work)
    if not needs_reply(cust.get("text"), cust.get("photos")):
        return None, "no_reply_needed"
    st = str(ticket.get("status") or "")
    send = str(ticket.get("wa_send") or "")
    sig = cust.get("sig")
    if sig and ticket.get("wa_sig") == sig and send:
        if send.startswith(("fail", "error", "unknown")):
            return None, "screen_send_failed"             # the agent DID answer; WhatsApp refused it: a system problem, never the agent's fault
        return None, "answered_by_screen_send"            # the screen sent (or queued) the reply to THIS message; the echo is not ingested yet
    h_at = parse_ts(ticket.get("handled_at"))
    if st in ANSWERED_ST and h_at is not None and h_at >= at:
        return None, "answered_by_screen_send"
    if st == "wa_queued" or send.startswith(("queued", "leased", "pending")):
        return None, "reply_queued"
    dondy = (extras or {}).get("dondy") or {}
    if str(dondy.get("assignee") or "").lower() in ("bot", "ai") and str(dondy.get("status") or "").lower() not in ("closed", "done"):
        return None, "bot_handling"
    if st in OPEN_ST:
        return {"kind": "open", "at": at, "text": str(cust.get("text") or "")[:200], "sig": sig}, None
    if st in CLOSED_ST:
        if str(ticket.get("channel") or "").lower() == "whatsapp":
            dc = (extras or {}).get("dondy_close") or {}
            dc_at = parse_ts(dc.get("at"))
            ours_close = bool(dc.get("rid")) and dc_at is not None and dc_at >= at     # the screen's close request reached Dondy after the message
            if not ours_close:
                return None, "closed_in_dondy_unverifiable"   # closed in Dondy by hand: a reply typed there may not be ingested
        snap = parse_ts((extras or {}).get("_snapshotAt"))
        if snap is not None and h_at is not None and snap + 5 < h_at:
            return None, "snapshot_older_than_close"      # the stored conversation predates the close: cannot prove the last word
        return {"kind": "closed", "at": at, "text": str(cust.get("text") or "")[:200], "sig": sig}, None
    return None, "status_" + (st or "unknown")


def verify_promise(ticket, extras, now):
    """'I'll check and get back' with nothing after it for PROMISE_MIN_H hours, ticket not closed. -> (item, None) or (None, reason).
    item.by = the agent who wrote the promise (the message's own author, MsgAuthors.gs)."""
    msgs = _msgs(extras)
    if not msgs or not _ours(msgs[-1]):
        return None, "not_our_last"
    last = msgs[-1]
    if not is_promise(last.get("text")):
        return None, "no_promise"
    at = parse_ts(last["at"])
    if now - at < PROMISE_MIN_H * 3600:
        return None, "too_recent"
    if str(ticket.get("status") or "") in CLOSED_ST:
        return None, "closed"
    by = str(last.get("by") or "")
    if not by or last.get("byKind") not in (None, "agent"):
        return None, "promise_author_unknown"
    return {"kind": "promise", "at": at, "text": str(last.get("text") or "")[:200], "by": by}, None


# ---------------------------------------------------------------- 2. fairness

def on_shift(users, events, presence):
    """-> {username: set(brands worked today)} for agents who were on shift today: a presence minute or any action today.
    Brands = the agent's WORKING brands (users.brands, never view_brands)."""
    if isinstance(presence, dict):                        # ActivityLog.presence(day): {user: set(minutes)}
        present = {u for u, mins in presence.items() if mins}
    else:                                                 # raw rows [{u, m}]
        present = {p.get("u") for p in presence or [] if isinstance(p, dict)}
    active = present | {e.get("u") for e in events if isinstance(e, dict)}
    out = {}
    for u in users:
        name = u.get("username")
        if name in active and "agent" in (u.get("roles") or []) and not u.get("disabled"):
            out[name] = set(u.get("brands") or [])
    return out


def fair(agent, brand, shift):
    """The agent was on shift today and works this brand."""
    return agent in shift and brand in shift[agent]


# ---------------------------------------------------------------- 3. attribution

def attribute(item, brand, tid, events, shift, closer=None):
    """-> {"mode": personal|shared, "agents": [...]} or {"mode": None, "why": ...}.
    closed: the agent who closed it (closer, or the last 'close' event on the ticket after the message).
    open:   the LAST on-shift agent who opened the ticket after the customer's message; nobody -> every on-shift agent of the brand."""
    evs = sorted((e for e in events if isinstance(e, dict) and e.get("t") == tid and e.get("b") == brand
                  and isinstance(e.get("ts"), (int, float)) and e["ts"] >= item["at"]), key=lambda e: e["ts"])
    if item["kind"] == "promise":
        a = item.get("by")
        return {"mode": "personal", "agents": [a]} if fair(a, brand, shift) else {"mode": None, "why": "author_not_on_shift"}
    if item["kind"] == "closed":
        who = closer or next((e.get("u") for e in reversed(evs) if e.get("k") == "close"), None)
        if not who:
            return {"mode": None, "why": "closer_unknown"}
        if not fair(who, brand, shift):
            return {"mode": None, "why": "closer_not_on_shift"}
        return {"mode": "personal", "agents": [who]}
    opener = next((e.get("u") for e in reversed(evs) if e.get("k") in ("open", "edit") and fair(e.get("u"), brand, shift)), None)
    if opener:
        return {"mode": "personal", "agents": [opener]}
    team = sorted(a for a, bs in shift.items() if brand in bs)
    if not team:
        return {"mode": None, "why": "nobody_on_shift"}
    return {"mode": "shared", "agents": team}


# ---------------------------------------------------------------- 4. the text the agent reads

ID_RE = re.compile(r"\b[wt][0-9a-z]{12,}\b|\b[0-9a-f]{16,}\b", re.I)
DASH_RE = re.compile(r"[‒–—―]|--")
NUMBERED_RE = re.compile(r"(?m)^\s*(?:\d+[.)]|[-*•])\s")
HEB_RE = re.compile(r"[֐-׿]")
LAT_RE = re.compile(r"[A-Za-z]")
DIGITS4_RE = re.compile(r"(?<!\d)(\d{4})(?!\d)")


def last4(phone):
    d = re.sub(r"\D", "", str(phone or ""))
    return d[-4:] if len(d) >= 7 else ""


def check_text(text, lang, cited, allowed_numbers=()):
    """The written message. cited = [{"first": name, "last4": "1234"}] — the verified chats of THIS agent (personal + shared).
    -> list of problems ([] = ok)."""
    probs = []
    t = str(text or "").strip()
    if not t:
        return ["empty"]
    lines = [ln for ln in t.splitlines() if ln.strip()]
    if len(lines) > MAX_LINES:
        probs.append("too_long")
    if DASH_RE.search(t):
        probs.append("dash")
    if NUMBERED_RE.search(t):
        probs.append("list")
    if ID_RE.search(t):
        probs.append("internal_id")
    heb, lat = len(HEB_RE.findall(t)), len(LAT_RE.findall(t))
    if lang == "en" and heb > lat:
        probs.append("language")
    if lang != "en" and lat > heb:
        probs.append("language")
    want = {c["last4"] for c in cited if c.get("last4")}
    seen = set(DIGITS4_RE.findall(t))
    extra = seen - want - set(allowed_numbers)
    if extra:
        probs.append("unverified_chat:" + ",".join(sorted(extra)))
    missing = want - seen
    if missing:
        probs.append("missing_chat:" + ",".join(sorted(missing)))
    for c in cited:
        if c.get("last4") and c.get("first") and c["first"] not in t:
            probs.append("missing_name:" + c["last4"])
    return probs


# ---------------------------------------------------------------- the owner's correction 2026-12-18 (before the first send)
# "כל העובדים האלה יודעים רק אנגלית... רק עמית הוא בעברית" · "39 זה גרוע מאוד. תסתכל ביחס לאחרים... אל סתם תיתן מחמאות" ·
# "תעשה באמת ביקורת אמיתית, תבדוק את כל הנתונים במערכת של המנהלים" · "קריסי עושה משמרת לילה, אז צריך לשלוח לאחרי המשמרות לילה".

HEBREW_AGENTS = frozenset({"amit"})      # the message language is the owner's fact, NOT the screen's UI language (Mark's screen is Hebrew)


def msg_lang(user):
    return "he" if user in HEBREW_AGENTS else "en"


EVENING_MIN_SENDS = 5        # replies after the day cutoff that make a shift an evening/night shift
IDLE_END_S = 3600            # an evening shift has ended once the agent did nothing for an hour


def evening_agents(events, cutoff, day_end):
    """Agents whose shift that day is after the cutoff: >= EVENING_MIN_SENDS replies in [cutoff, day_end) and more than before it."""
    after, before = {}, {}
    for e in events:
        if e.get("k") not in ("send", "resend") or not isinstance(e.get("ts"), (int, float)):
            continue
        u = e.get("u")
        if cutoff <= e["ts"] < day_end:
            after[u] = after.get(u, 0) + 1
        elif e["ts"] < cutoff:
            before[u] = before.get(u, 0) + 1
    return {u for u, n in after.items() if n >= EVENING_MIN_SENDS and n > before.get(u, 0)}


def _med(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2.0


MIN_ACTIVE_H = 1.0           # a rate is only judged after an hour of real work


def team_baseline(rows):
    """rows: per agent-day metrics (the last days, the whole team). -> medians over the agent-days with an hour of real work."""
    rs = [r for r in rows if (r.get("active_h") or 0) >= MIN_ACTIVE_H]
    out = {k: _med([r.get(k) for r in rs]) for k in ("per_hour", "aht_s", "untouched_pct", "sends", "active_h")}
    out["n"] = len(rs)
    return out


# Thresholds against the team median (measured, not guessed: the build stores every number on the record so they can be re-tuned).
LOW_RATE, HIGH_RATE = 0.6, 1.25
RUSH_UNTOUCHED_PP, RUSH_UNTOUCHED_MIN = 15, 60
RUSH_AHT, RUSH_MIN_HANDLED = 0.5, 15
Q_LOW, Q_HIGH, Q_MIN_N = 3.5, 4.5, 2


# 2026-12-18 (people-numbers rule): per_hour = screen sends / on-screen hours (actions <= 5 min apart). It misses replies sent in
# Dondy itself and idle time, and cannot be said plainly in three words: no person is judged or praised on it until a row is
# proven end to end. The same holds for the open-to-send seconds. Only facts read in the data are used: drafts sent unedited,
# Lihi's own quality score, and the chats themselves.
PACE_PROVEN = False


def verdicts(m, team, pace=None):
    """m: one agent's metrics for the shift; team: team_baseline(). -> (problems, praise). Praise only when EARNED and nothing undercuts it."""
    probs, good = [], []
    rate, trate = m.get("per_hour"), (team or {}).get("per_hour")
    pace = PACE_PROVEN if pace is None else pace
    judged = pace and (m.get("active_h") or 0) >= MIN_ACTIVE_H and rate is not None and trate
    if judged and rate <= LOW_RATE * trate:
        probs.append("low_output")
    un, tun = m.get("untouched_pct"), (team or {}).get("untouched_pct")
    if un is not None and un >= RUSH_UNTOUCHED_MIN and (tun is None or un >= tun + RUSH_UNTOUCHED_PP):
        probs.append("sends_drafts_unread")
    aht, taht = m.get("aht_s"), (team or {}).get("aht_s")
    if pace and aht is not None and taht and (m.get("handled") or 0) >= RUSH_MIN_HANDLED and aht <= RUSH_AHT * taht:
        probs.append("too_fast_to_read")
    q, qn = m.get("quality_avg"), m.get("quality_n") or 0
    if q is not None and qn >= Q_MIN_N and q <= Q_LOW:
        probs.append("low_quality")
    if not probs:
        if judged and rate >= HIGH_RATE * trate:
            good.append("high_output")
        if q is not None and qn >= Q_MIN_N and q >= Q_HIGH:
            good.append("high_quality")
    return probs, good
