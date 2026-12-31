"""
engine_proxy.py — the only path from the browser to a brand engine (Apps Script web app).

Safety model:
 - The browser never sees an engine URL or a token. It calls POST /api/<brand>/<fn>; this module
   checks the brand is one the session user holds, the fn is on FN_TABLE, and the user's engine role may
   call it (a mirror of Api.gs apiTable_ — the engine re-checks anyway).
 - Arguments are rebuilt from a per-fn allowlist of keys; anything else the browser sends is dropped.
   `brand` is always set by the server: Api.gs rejects a call whose args.brand is not its own BRAND.
 - The token is minted per call, 10 minutes, and names ONLY the brand being called. If ENGINES_JSON ever
   points brand A's name at brand B's engine, the engine answers "wrong brand" instead of serving B.
 - Engine URLs must look like an Apps Script web app (script.google.com/.../exec); anything else is
   treated as not configured. No customer data is ever put in a URL or a log line here.
"""

import json
import logging
import os
import re
import secrets
import threading
import time
from urllib.parse import urlparse

import requests
import requests.adapters

import messages
import owners
import security

ALL_ROLES = ("agent", "admin", "user-manager", "viewer")
WORK_ROLES = ("agent", "admin")
READ_ROLES = ("agent", "admin", "viewer")      # reads of tickets / lists: the read-only viewer (the owner 2026-11-09) may call exactly these
ADMIN_ONLY = ("admin",)
STATS_ROLES = ("admin", "viewer")              # the dashboards' numbers: admin + the read-only viewer
MANAGER_ROLES = ("admin", "user-manager")      # the bot-review decision (2026-12-18): the managers, never an agent or the viewer
BOT_REVIEW_READ_ROLES = ("admin", "user-manager", "viewer")
BOT_REVIEW_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
BOT_REVIEW_DECISIONS = ("approved", "rejected")
BOT_REVIEW_NOTE_MAX = 300

# apiKachingAction: the actions and their own fields (strings; the engine parses and range-checks them).
KACHING_ACTIONS = ("pause", "resume", "reactivate", "skip", "unskip", "reschedule", "add_discount", "add_line", "update_line", "remove_line",
                   "pause_until", "postpone")   # 2026-11-01: a pause for a period / a postponement to a date (plans of skip / reschedule steps)
KACHING_ACTION_FIELDS = ("cycleIndex", "billingDate", "discountType", "value", "title", "recurringCycleLimit", "variantId", "quantity", "price", "lineId", "plan")   # plan: the steps the agent saw

# fn -> (roles allowed, argument keys the browser may send). Mirrors engine/Api.gs apiTable_.
# NOT here on purpose: apiAdminRun (maintenance, CLI only; server code reaches ONE read job of it through INTERNAL_FNS, see INTERNAL_ADMIN_JOBS),
# apiWa* (the WhatsApp extension's own secret).
FN_TABLE = {
    "apiBoot": (ALL_ROLES, ()),
    "apiStatus": (ALL_ROLES, ()),
    "apiTicket": (READ_ROLES, ("id",)),
    "apiTicketExtras": (READ_ROLES, ("id",)),
    "apiTickets": (READ_ROLES, ("ids",)),
    "apiSearch": (READ_ROLES, ("q",)),
    "apiSaveDraft": (WORK_ROLES, ("id", "text")),
    # followup: another message on an answered / closed ticket; seen: the ticket's handled_at as the screen showed it (Owner, 2026-10-11)
    "apiSend": (WORK_ROLES, ("id", "text", "override", "followup", "seen", "attachments", "fileClaimOk")),   # fileClaimOk: the agent says "my message does not say a file is attached" (2026-11-13)   # attachments: ids from POST /api/<brand>/attach
    "apiMarkHandled": (WORK_ROLES, ("id",)),
    "apiClose": (WORK_ROLES, ("id",)),
    # a customer who complained to Shopify (Owner, 2026-12-28): the case is ended / brought back by the service manager or the owner only (complaints.may_end, app.py)
    "apiComplaintDone": (ADMIN_ONLY, ("id", "done")),
    # a harm report = a medical case (Owner, 2026-12-31): ended / brought back by the service manager or the owner only (complaints.may_end, app.py)
    "apiMedicalDone": (ADMIN_ONLY, ("id", "done")),
    # the review of the agents' answers (engine/AgentReview.gs, the owner 2026-12-31): the service manager marks a finding handled / not a problem; the digest reads the open ones
    "apiReviewDecide": (ADMIN_ONLY, ("id", "kind", "verdict")),
    "apiReviewOpen": (ADMIN_ONLY, ()),
    "apiReviewEscalations": (ADMIN_ONLY, ()),
    "apiNote": (WORK_ROLES, ("id", "text")),
    "apiKachingCancel": (WORK_ROLES, ("id", "contractId", "confirm", "reason")),
    # Every other Kaching action (Owner, 2026-10-14): pause, resume, reactivate, skip / unskip / reschedule a billing cycle,
    # add a discount, add / change / remove a product. The engine gate re-checks everything; here only shapes.
    "apiKachingContract": (WORK_ROLES, ("id", "contractId")),
    "apiKachingAction": (WORK_ROLES, ("id", "contractId", "action", "confirm", "reason") + KACHING_ACTION_FIELDS),
    "apiKachingVariants": (WORK_ROLES, ()),
    # Order edits in Shopify (Owner, 2026-10-16; engine/OrderEdit.gs). State = the live order; apiOrderEdit = preview | apply of ONE edit
    # (address fields / item changes, both JSON strings the engine parses and range-checks). The gate re-checks everything.
    "apiOrderEditState": (WORK_ROLES, ("id", "orderId")),
    "apiOrderEdit": (WORK_ROLES, ("id", "orderId", "kind", "mode", "address", "ops", "expectDelta", "confirm", "reason")),
    # "לבטל את המנוי" in the send area (2026-10-16): the confirm step's live list, then one click. No typed digits; the engine's
    # cancel gate re-checks everything and reads the contract back. draft = the reply on the agent's screen (does it say "cancelled"?).
    "apiSubCancelPreview": (WORK_ROLES, ("id", "draft")),
    "apiSubCancel": (WORK_ROLES, ("id", "contractId", "draft")),
    # Loop (Owner, 2026-11-20; engine/Loop.gs): "להשהות את המנוי" - a dated pause (weeks: "2" | "4" | "6" | "8"), resume, and the live list they pick from
    "apiSubPausePreview": (WORK_ROLES, ("id",)),
    "apiSubPause": (WORK_ROLES, ("id", "contractId", "weeks")),
    "apiSubResume": (WORK_ROLES, ("id", "contractId")),
    "apiSubPostpone": (WORK_ROLES, ("id", "contractId", "days")),   # Loop: "⏭ לדחות משלוח" (the owner 2026-11-23)
    # Loop "💸 הנחת שימור" (the owner 2026-11-28, Save Lab): the ticket's OWN stored offer (engine saveLabDiscountPlan_) on the customer's Loop subscription,
    # read back. No value ever comes from the browser - only which subscription. Preview = the plan + the live subscriptions + the switch.
    "apiSubDiscountPreview": (WORK_ROLES, ("id",)),
    "apiSubDiscount": (WORK_ROLES, ("id", "contractId")),
    # "קישור לקוח" (2026-10-20): the order number / email the customer gave -> the ticket; unlink removes it. The engine reads the store live.
    "apiLinkCustomer": (WORK_ROLES, ("id", "q", "unlink")),
    # "מיזוג פניות" (the CS team, 2026-10-31): email ticket `from` is merged INTO ticket `id` (engine Jobs.gs mergeTickets_)
    "apiMergeTickets": (WORK_ROLES, ("id", "from")),
    # Auto-cancel queue (Owner, 2026-10-05: the CS team decides). Shapes come from the engine builder later.
    "apiAutoCancelList": (READ_ROLES, ()),
    "apiAutoCancelApprove": (WORK_ROLES, ("id", "replyText")),
    "apiAutoCancelReject": (WORK_ROLES, ("id", "note")),
    # Auto-reply review queue (Owner, 2026-10-05: easy emails answered by the engine, "only a human eye goes over it")
    "apiAutoReplyList": (READ_ROLES, ()),
    "apiAutoReplyReview": (WORK_ROLES, ("id", "verdict", "note")),
    # WhatsApp chats the Dondy AI bot is handling (status "bot"): a person takes the conversation back (engine @18)
    "apiWaTakeOver": (WORK_ROLES, ("id",)),
    # "תשובה אחרת" (2026-10-14, engine/AgentRedraft.gs): one ticket's AI draft again, with an optional short wish; undo = the replaced draft back
    "apiRedraftOne": (WORK_ROLES, ("id", "hint", "seen", "last", "base", "undo")),
    # WhatsApp past its 24 hours (Owner, 2026-10-07): the brand's approved Dondy templates, and sending one from the screen.
    # `then` = the agent's real answer, sent by the engine once the customer replies to the template.
    "apiTemplates": (WORK_ROLES, ()),
    # older WhatsApp messages + pictures of the ticket's chat (engine/WaHistory.gs, 2026-12-22). before = the oldest time on screen (ISO);
    # fetch = also read the chat back from Dondy when our copy is not whole. Changes nothing toward a customer or a ticket.
    "apiWaHistory": (WORK_ROLES, ("id", "before", "fetch")),
    "apiSendTemplate": (WORK_ROLES, ("id", "template", "then", "seen")),
    # Sales log for bonuses (Owner, 2026-10-14; engine/Sales.gs). The agent is ALWAYS the logged-in user (the engine takes it from the token):
    # no argument names an agent except the manager's credit of a suggestion nobody could be attributed to.
    # Owner, 2026-10-14 (later the same day): "only I see the sales, in the managers' table" — every sales call is admin-only (the engine refuses too)
    "apiSaleCandidates": (ADMIN_ONLY, ("id",)),
    "apiSaleLog": (ADMIN_ONLY, ("id", "orderNo", "note")),
    "apiSaleMine": (ADMIN_ONLY, ()),
    "apiSaleProof": (ADMIN_ONLY, ("id",)),
    "apiSaleList": (ADMIN_ONLY, ()),
    "apiSaleDecide": (ADMIN_ONLY, ("id", "decision", "note")),
    "apiSaleSuggestions": (ADMIN_ONLY, ()),
    "apiSaleSuggestCredit": (ADMIN_ONLY, ("id", "agent")),
    "apiSaleSuggestDismiss": (ADMIN_ONLY, ("id",)),
    "apiSaleScan": (ADMIN_ONLY, ()),
    # System switches. Admin only — checked HERE as well as in the engine.
    "apiSettings": (ADMIN_ONLY, ("action", "key", "value")),
    # Managers' notes to the AI (Owner, 2026-10-11): written into every draft the engine writes. Admin only — checked HERE as
    # well as in the engine. `id` is made by the browser, so one general note fanned out to every brand keeps ONE id.
    "apiAiNotes": (ADMIN_ONLY, ()),
    "apiAiNoteAdd": (ADMIN_ONLY, ("id", "scope", "text")),
    "apiAiNoteDelete": (ADMIN_ONLY, ("id",)),
    # 2026-10-18: a note's document (an upload id from POST /api/<brand>/attach), and the live check of a note (3 model calls in the engine).
    "apiAiNoteAttach": (ADMIN_ONLY, ("id", "file")),
    "apiAiNoteCheck": (ADMIN_ONLY, ("id",)),
    # 2026-10-22 (engine AiLearn.gs): the team's edits of AI drafts, distilled into proposed notes; a manager approves (as is or
    # edited) or rejects one. Approve = a brand note made by the engine through apiAiNoteAdd (the same checks as a typed note).
    "apiAiNoteSuggestions": (ADMIN_ONLY, ()),
    "apiAiNoteSuggestDecide": (ADMIN_ONLY, ("id", "decision", "text")),
    # 2026-10-23 (Guy: "כמה מנויים הצוות מבטל כל יום וכמה ביטולים בכללי"): cancellations per day / agent + the monthly Kaching churn. A read,
    # admin only (like the sales table). from / to = Israel days, YYYY-MM-DD, at most CANCEL_STATS_MAX_DAYS apart (checked in clean_args).
    "apiCancelStats": (STATS_ROLES, ("from", "to")),
    # 2026-11-01 (Guy: "למה אנשים מבטלים את המנוי", five categories, a weekly run on Fridays 02:00): the engine's stored answers, per week. A read,
    # admin only; no argument from the browser (the engine shows its newest 8 complete weeks).
    "apiCancelReasons": (STATS_ROLES, ()),
    # 2026-11-09 (Guy: cancellation reasons + failed-charge retry settings visible for analysis): Kaching /analytics billingHealth, a read; admin + viewer. period = one of 3 fixed values.
    "apiBillingHealth": (STATS_ROLES, ("period",)),
    # 2026-11-28 Save Lab (Guy: "ושים גם בממשק המנהלים שיהיה לנו בקרה על זה, לראות את הנתונים של זה"; deliverables/save_lab_spec.md §3):
    # the A/B tests of subscription-save offers and wording. apiSaveLab = the read (admin + viewer); apiSaveLabArm = pause / resume an arm, or
    # activate a PROPOSED offer arm (admin only, here as well as in the engine; the engine writes the audit row). apiSaveLabSet is the daily
    # routine's admin job and is NOT reachable from the browser.
    "apiSaveLab": (STATS_ROLES, ()),
    "apiSaveLabArm": (ADMIN_ONLY, ("armId", "action")),
    # 2026-12-18 "🤖 תיקון לבוט היום" (main tab of the managers' board): the morning routine's review of yesterday's Dondy bot answers, ≤3 prompt
    # changes per brand. Reads: managers + the read-only viewer. The decision ("I approved + pasted it into Dondy" / "not approved" + a reason):
    # managers only, never the viewer (here, in VIEWER_FNS and in the engine). version = the engine's own id (int or short string).
    "apiBotReview": (BOT_REVIEW_READ_ROLES, ()),
    "apiBotReviewVersion": (BOT_REVIEW_READ_ROLES, ("version",)),
    "apiBotReviewDecide": (MANAGER_ROLES, ("version", "decision", "note")),
}

# Server-internal only (phase 5 assistant): never reachable from the browser route, only via call(internal=True).
INTERNAL_FNS = {
    # 2026-10-11: a stored WhatsApp photo, served as an image by GET /api/<brand>/photo/<id> (never JSON to the browser)
    "apiWaPhotoGet": (READ_ROLES, ("id", "part")),   # 2026-10-30: email images up to 10 MB come in parts (the reply cap is 3 MB)
    # 2026-10-11: one part of a file an agent attaches; only attach.py (POST /api/<brand>/attach) calls it, after its own checks
    "apiAttachPut": (WORK_ROLES, ("id", "part", "parts", "size", "sha256", "name", "mime", "data")),
    "apiKnowledge": (WORK_ROLES, ()),
    "apiCustomerLookup": (WORK_ROLES, ("q",)),
    # performance (2026-10-05): one-call ticket open + incremental list polling
    "apiTicketFull": (READ_ROLES, ("id", "fresh")),
    "apiAutoReplyList": (READ_ROLES, ()),
    "apiChanges": (READ_ROLES, ("since",)),        # final shape: agent/admin, since = int >= 0
    # engine @35/36 (2026-10-05): the open ticket's cheap check. {id, since: ticket v, seen: messages we hold}
    "apiTicketLite": (READ_ROLES, ("id", "since", "seen")),
    # engine 2026-10-06: the day's numbers from the conversations themselves (managers' dashboard). Chunked: partial + next.
    "apiDayStats": (("admin", "user-manager", "viewer"), ("date", "cursor")),
    # QA round 4: the stored final reply of a write, by the rid it was sent with (engine keeps it 30 min)
    "apiResult": (WORK_ROLES, ("rid",)),
    "apiTicket": FN_TABLE["apiTicket"],
    "apiTicketExtras": FN_TABLE["apiTicketExtras"],
    # 2027-01-01 dispute dial on the managers' board (dashboard.py /api/dash/dial): the admin job dialBoard (level, ratios, the model's top risk
    # segments; read-only in the engine). clean_args lets ONLY the jobs in INTERNAL_ADMIN_JOBS through, with no other argument; the token is the
    # asking admin's own, so the engine's admin wall still decides. Never in FN_TABLE: the browser cannot name a job.
    "apiAdminRun": (ADMIN_ONLY, ("job",)),
}
INTERNAL_ADMIN_JOBS = frozenset(("dialBoard",))

BILLING_PERIODS = ("LAST_7_DAYS", "LAST_30_DAYS", "LAST_90_DAYS")

# apiSettings: the only actions, keys and values the screen may send. Anything else never leaves Flask.
SETTINGS_VALUES = {"DRY_RUN": ("on", "off"), "KACHING_WRITES": ("on", "off"), "AUTO_CANCEL": ("off", "shadow", "on"),
                   "AUTO_REPLY": ("off", "shadow", "on")}

# The ONLY functions the read-only viewer may reach (the owner 2026-11-09). Mirror of engine/Api.gs API_VIEWER_FNS. The tables above name roles per fn;
# this literal is the second, independent statement of the same thing - the import below refuses to start if they ever disagree.
VIEWER_FNS = frozenset(("apiBoot", "apiStatus", "apiTicket", "apiTicketExtras", "apiTicketFull", "apiTicketLite", "apiChanges", "apiTickets", "apiSearch",
                        "apiAutoCancelList", "apiAutoReplyList", "apiWaPhotoGet", "apiDayStats", "apiCancelStats", "apiCancelReasons", "apiBillingHealth",
                        "apiSaveLab", "apiBotReview", "apiBotReviewVersion"))
_in_tables = frozenset(fn for fn, (roles, _k) in dict(FN_TABLE, **INTERNAL_FNS).items() if "viewer" in roles)
if _in_tables != VIEWER_FNS:
    raise RuntimeError("viewer role drift between FN_TABLE/INTERNAL_FNS and VIEWER_FNS: %s" % sorted(_in_tables ^ VIEWER_FNS))


def _core_url_re():
    """The core server (Node + Postgres) may replace a brand's Apps Script URL. Only the ONE host named in CORE_ENGINE_HOST is accepted."""
    host = os.environ.get("CORE_ENGINE_HOST", "").strip().lower()
    if not re.match(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$", host):
        return None
    return re.compile(r"^https://" + re.escape(host) + r"/exec/[a-z][a-z0-9]{1,30}$")


class _EngineUrl:
    """Apps Script web-app URLs, plus the core server's per-brand URL when CORE_ENGINE_HOST is set."""
    def __init__(self, gas):
        self.gas = gas

    def match(self, url):
        core = _core_url_re()
        return self.gas.match(url) or (core.match(url) if core else None)


ENGINE_URL_RE = _EngineUrl(re.compile(r"^https://script\.google\.com/(?:a/macros/[A-Za-z0-9.-]+|macros)/s/[A-Za-z0-9_-]{20,200}/exec$"))
KNOWN_BRANDS = ("velora", "rozela", "celesta", "apexmen")    # + EXTRA_BRANDS (selera, elevanu, ...) from the environment

CONNECT_TIMEOUT_S = 5
READ_TIMEOUT_S = 45            # Api.gs holds its lock up to 20s; a Gmail send adds a few seconds
MAX_RESPONSE_BYTES = 3_000_000


log = logging.getLogger("cs_screen.engine")

# Idempotent reads: Apps Script sometimes answers with Google's HTML error page (a few times an hour, often minutes
# after an engine redeploy). Those are retried; a write is NEVER retried (it may have landed). Timeouts are not
# retried either: a slow engine would turn into minutes of waiting.
READ_FNS = frozenset(("apiReviewOpen", "apiReviewEscalations", "apiBoot", "apiChanges", "apiTicket", "apiTicketFull", "apiTicketExtras", "apiTickets", "apiSearch",
                      "apiStatus", "apiAutoReplyList", "apiAutoCancelList", "apiKnowledge", "apiCustomerLookup",
                      "apiResult", "apiTicketLite", "apiDayStats", "apiTemplates", "apiAiNotes", "apiWaPhotoGet", "apiWaHistory",
                      "apiKachingContract", "apiKachingVariants", "apiOrderEditState", "apiSubCancelPreview", "apiSubPausePreview", "apiSubDiscountPreview", "apiSaleCandidates", "apiSaleMine", "apiSaleProof", "apiSaleList",
                      "apiSaleSuggestions", "apiAiNoteSuggestions", "apiCancelStats", "apiCancelReasons", "apiBillingHealth", "apiSaveLab",
                      "apiBotReview", "apiBotReviewVersion"))   # apiResult is a read: it must NEVER enter write resolution (that recursed)
READ_RETRY_DELAYS_S = (1.5, 3.0)
# Measured live (2026-10-05): many of these HTML answers come after 9-44 s of engine work. Retrying THOSE tripled
# the time a server thread was held (70-110 s), the 16 threads ran out, Render's health check timed out and the
# edge served 502s. So only a FAST failure (a redeploy blip) is retried, inside a total budget, and background work
# (prefetch, revalidation, polling) is never retried at all — its next tick is the retry.
RETRY_FAST_FAIL_S = 8.0
RETRY_TOTAL_BUDGET_S = 20.0
# Engine agent, 2026-10-05: these run in 11-77 ms inside Apps Script; the 8-42 s we saw is Google's front door (302 queue,
# POST->GET, 404) BEFORE the engine runs. So: a short read timeout and ONE immediate retry with the same rid (reads
# only — a write is never retried), and for the open ticket a hedge: a second identical request after HEDGE_AFTER_S,
# only if a SHARED slot is free (never the reserved one, never over the cap of 6).
FAST_READS = frozenset(("apiTicketLite", "apiChanges", "apiTicketFull", "apiTicket", "apiTicketExtras", "apiResult"))
FAST_READ_TIMEOUT_S = 12.0
FAST_RETRY_BUDGET_S = 26.0
HEDGE_AFTER_S = 4.0
_sleep = time.sleep
_clock = time.monotonic


# ---------- per-brand gate (2026-10-05) ----------
# Apps Script runs the web app as the deploying user, and that user has ~30 simultaneous executions in total. Over
# it, calls queue ~30 s and then fail with Google's HTML page — measured: one burst at 02:56-03:04 UTC hit every read
# on three brands at once (our retry deploy + prefetch + verification opens). So this process never has more than
# GATE_CAP calls in flight per brand engine. Interactive calls (an agent's open, send, save, search) wait for a slot
# (at most GATE_WAIT_S, then "busy"); background calls (prefetch, revalidation, list refresh) take only a FREE slot,
# at most GATE_BG_CAP at a time, never while an interactive call is waiting, and are dropped (not queued) otherwise.
# An error answer (HTML/404/unreachable) or engine work (serverMs) > BREAKER_SLOW_S trips a per-brand breaker that stops
# background calls for BREAKER_S. Wall time alone never trips it (2026-10-05: that is Google's gateway, not engine load).
GATE_CAP = 6
GATE_BG_CAP = 2
# P0 speed: of the 6 slots, GATE_RESERVED are kept for the ticket an agent has OPEN and an approved human send.
# A send must not fail busy while the sixth slot sits idle (live incident, 2026-10-06).
# Ordinary interactive calls (list, saves, assistant) use at most GATE_CAP - GATE_RESERVED; background
# calls only that much too. A "top" call may take any free slot and is served before every other waiter.
GATE_RESERVED = 1
GATE_WAIT_S = 15.0
BREAKER_SLOW_S = 10.0
BREAKER_S = 60.0
BREAKER_CODES = ("engine_bad_response", "engine_unreachable")    # error answers; a timeout is wall time (see release)


class BrandGate:
    def __init__(self):
        self.cond = threading.Condition()
        self.inflight = 0
        self.bg_inflight = 0
        self.fg_waiting = 0
        self.top_waiting = 0
        self.top_served = 0
        self.peak = 0
        self.dropped = 0
        self.busy = 0
        self.trip_until = 0.0

    def tripped(self):
        return _clock() < self.trip_until

    def acquire(self, bg, top=False):
        shared = GATE_CAP - GATE_RESERVED            # what everything but the open ticket may use
        with self.cond:
            if bg:
                if (self.inflight >= shared or self.bg_inflight >= GATE_BG_CAP or self.fg_waiting or self.top_waiting
                        or self.tripped()):
                    self.dropped += 1
                    return False
                self.bg_inflight += 1
            elif top:
                self.top_waiting += 1
                try:
                    if not self.cond.wait_for(lambda: self.inflight < GATE_CAP, GATE_WAIT_S):
                        self.busy += 1
                        return False
                finally:
                    self.top_waiting -= 1
                    self.cond.notify_all()
                self.top_served += 1
            else:
                self.fg_waiting += 1
                try:
                    if not self.cond.wait_for(lambda: self.inflight < shared and not self.top_waiting, GATE_WAIT_S):
                        self.busy += 1
                        return False
                finally:
                    self.fg_waiting -= 1
            self.inflight += 1
            self.peak = max(self.peak, self.inflight)
            return True

    def try_hedge(self):
        """A second copy of an open-ticket read: only a free SHARED slot, nobody waiting, never the reserved one."""
        with self.cond:
            if self.inflight >= GATE_CAP - GATE_RESERVED or self.fg_waiting or self.top_waiting:
                return False
            self.inflight += 1
            self.peak = max(self.peak, self.inflight)
            self.hedges = getattr(self, "hedges", 0) + 1
            return True

    def release(self, bg, took_s, code, server_ms=None):
        """Coordinator, 2026-10-05: the breaker protects the ENGINE, so it trips on an error answer or on the engine's own
        work (serverMs) over BREAKER_SLOW_S — never on wall time. A slow wall time with a small serverMs is Google's
        gateway (302 queue), not engine load; the cap of 6 per brand and the reserved slot bound our load either way.
        A timeout carries no serverMs: it is wall time, so it does not trip it either."""
        with self.cond:
            self.inflight -= 1
            if bg:
                self.bg_inflight -= 1
            engine_slow = isinstance(server_ms, (int, float)) and not isinstance(server_ms, bool) and server_ms > BREAKER_SLOW_S * 1000
            if code in BREAKER_CODES or engine_slow:
                self.trip_until = _clock() + BREAKER_S
                self.trips = getattr(self, "trips", 0) + 1
            self.cond.notify_all()


_gates = {}
_gates_lock = threading.Lock()


def gate(brand):
    with _gates_lock:
        g = _gates.get(brand)
        if g is None:
            g = _gates[brand] = BrandGate()
        return g


def reset_gates():
    with _gates_lock:
        _gates.clear()


def _wire(args):
    return {k: v for k, v in args.items() if not k.startswith("_")}


def is_read(fn, args):
    return (fn in READ_FNS or (fn == "apiSettings" and isinstance(args, dict) and args.get("action") == "get")
            or (fn == "apiAdminRun" and isinstance(args, dict) and isinstance(args.get("job"), str) and args["job"] in INTERNAL_ADMIN_JOBS))


class ProxyError(Exception):
    def __init__(self, code, http=502):
        super().__init__(code)
        self.code = code
        self.http = http


def parse_engines(raw, url_re=ENGINE_URL_RE):
    """ENGINES_JSON -> {brand: url}. Invalid entries are dropped (fail closed) and reported."""
    engines, bad = {}, []
    if not raw:
        return engines, bad
    try:
        data = json.loads(raw)
    except ValueError:
        return {}, ["ENGINES_JSON is not valid JSON"]
    if not isinstance(data, dict):
        return {}, ["ENGINES_JSON must be an object"]
    for brand, url in data.items():
        b = str(brand).lower()
        if not re.match(r"^[a-z0-9][a-z0-9-]{1,29}$", b) or not isinstance(url, str) or not url_re.match(url):
            bad.append("ENGINES_JSON entry rejected: %s" % b[:30])
            continue
        engines[b] = url
    return engines, bad


AI_NOTE_ID_RE = re.compile(r"^[a-z0-9]{8,40}$")
AI_SUGG_ID_RE = re.compile(r"^s[0-9a-f]{16}$")
ATTACH_ID_RE = re.compile(r"^a[0-9a-f]{24}$")
TICKET_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")   # engine Api.gs idOk_
ATTACH_MAX_FILES = 10
# A write that is safe to repeat as it is (the same part again overwrites itself): a lost reply is retried by its caller, never resolved by apiResult.
IDEMPOTENT_WRITES = frozenset(("apiAttachPut",))


def _clean_attach_put(args):
    out = {}
    for k in ("part", "parts", "size"):
        v = args.get(k)
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            raise ProxyError("bad_request", 400)
        out[k] = v
    for k, cap in (("id", 25), ("sha256", 64), ("name", 120), ("mime", 100), ("data", 2_000_000)):
        v = args.get(k)
        if not isinstance(v, str) or not v or len(v) > cap:
            raise ProxyError("bad_request", 400)
        out[k] = v
    if not ATTACH_ID_RE.match(out["id"]):
        raise ProxyError("bad_request", 400)
    return out
AI_NOTE_MAX = 600
CANCEL_STATS_MAX_DAYS = 62
DAY_ARG_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CANCEL_KACHING_STATES = ("ok", "no_kaching", "no_subscriptions", "error")


def _clean_cancel_stats(out):
    """apiCancelStats: both days required, real calendar days, from <= to, at most CANCEL_STATS_MAX_DAYS days inclusive."""
    from datetime import date
    try:
        a, b = (date.fromisoformat(out[k]) for k in ("from", "to") if DAY_ARG_RE.match(out.get(k, "")))
    except (ValueError, KeyError):
        raise ProxyError("bad_request", 400)
    if a > b or (b - a).days + 1 > CANCEL_STATS_MAX_DAYS:
        raise ProxyError("bad_request", 400)
    return {"from": out["from"], "to": out["to"]}
# Save Lab (2026-11-28, spec §3): an arm id is the engine's own short id (engine/SaveLab.gs SAVE_LAB_ID_RE); the three actions are the whole
# control surface of the screen.
SAVE_LAB_ARM_RE = re.compile(r"^[a-z0-9_]{2,24}$")
SAVE_LAB_ACTIONS = ("pause", "resume", "activate")
LOOP_CONTRACT_RE = re.compile(r"^loop-[1-9][0-9]{0,11}$")
SAVE_LAB_STATUSES = ("live", "paused", "proposed", "retired", "default")
SALE_WRITE_FNS = frozenset(("apiSaleLog", "apiSaleDecide", "apiSaleSuggestCredit", "apiSaleSuggestDismiss"))


def clean_args(fn, args, table=None):
    _, keys = (table or FN_TABLE)[fn]
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ProxyError("bad_request", 400)
    if fn == "apiAttachPut":
        return _clean_attach_put(args)
    if fn == "apiAdminRun":
        if set(args) != {"job"} or not isinstance(args["job"], str) or args["job"] not in INTERNAL_ADMIN_JOBS:
            raise ProxyError("bad_request", 400)
        return {"job": args["job"]}
    out = {}
    for k in keys:
        if k in args:
            v = args[k]
            if k == "attachments":
                if (not isinstance(v, list) or len(v) > ATTACH_MAX_FILES or not all(isinstance(x, str) and ATTACH_ID_RE.match(x) for x in v)
                        or len(set(v)) != len(v)):
                    raise ProxyError("bad_request", 400)
                if v:
                    out[k] = list(v)
                continue
            if k in ("seen", "last") and fn in ("apiSend", "apiSendTemplate", "apiRedraftOne"):
                # a timestamp string ('' = never handled), not apiTicketLite's message count
                if not isinstance(v, str) or len(v) > 40 or not re.match(r"^[0-9T:.+Z-]*$", v):
                    raise ProxyError("bad_request", 400)
                out[k] = v
                continue
            if k in ("since", "seen", "cursor", "part"):
                if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                    raise ProxyError("bad_request", 400)
                out[k] = v
                continue
            if k == "version" and fn in ("apiBotReviewVersion", "apiBotReviewDecide"):
                # the engine's own version id, passed in the type the record gave it (int >= 0 or a short id string)
                if isinstance(v, bool) or not ((isinstance(v, int) and 0 <= v < 10 ** 12) or (isinstance(v, str) and BOT_REVIEW_VERSION_RE.match(v))):
                    raise ProxyError("bad_request", 400)
                out[k] = v
                continue
            if k == "before" and (not isinstance(v, str) or not re.match(r"^[0-9T:.+Z-]{10,40}$", v)):
                raise ProxyError("bad_request", 400)
            if k in ("override", "fresh", "followup", "undo", "unlink", "fileClaimOk", "fetch"):
                if v is True:
                    out[k] = True
                continue
            if k == "done" and fn in ("apiComplaintDone", "apiMedicalDone"):
                if not isinstance(v, bool):
                    raise ProxyError("bad_request", 400)
                out[k] = v
                continue
            if k == "ids":
                if not isinstance(v, list) or len(v) > 100 or not all(isinstance(x, str) for x in v):
                    raise ProxyError("bad_request", 400)
            elif not isinstance(v, str) or len(v) > 20000:
                raise ProxyError("bad_request", 400)
            out[k] = v
    if fn == "apiSettings":
        action = out.get("action")
        if action == "get":
            out = {"action": "get"}
        elif action == "set":
            key, val = out.get("key"), out.get("value")
            if key not in SETTINGS_VALUES or val not in SETTINGS_VALUES[key]:
                raise ProxyError("bad_request", 400)
            out = {"action": "set", "key": key, "value": val}
        else:
            raise ProxyError("bad_request", 400)
    if fn in ("apiAiNoteAdd", "apiAiNoteDelete", "apiAiNoteAttach", "apiAiNoteCheck"):
        if not AI_NOTE_ID_RE.match(out.get("id", "")):
            raise ProxyError("bad_request", 400)
        if fn == "apiAiNoteAttach" and not ATTACH_ID_RE.match(out.get("file", "")):
            raise ProxyError("bad_request", 400)
        if fn == "apiAiNoteAdd":
            text = out.get("text", "").strip()
            if out.get("scope") not in ("all", "brand"):
                raise ProxyError("bad_request", 400)
            if not (1 <= len(text) <= AI_NOTE_MAX):
                raise ProxyError("bad_ai_note", 400)
            out["text"] = text
    if fn == "apiAiNoteSuggestDecide":
        if not AI_SUGG_ID_RE.match(out.get("id", "")) or out.get("decision") not in ("approve", "reject"):
            raise ProxyError("bad_request", 400)
        if out["decision"] == "reject":
            out.pop("text", None)                   # a rejection carries no text
        elif "text" in out:                         # approve with the manager's edit; absent = the suggestion as it is
            text = out["text"].strip()
            if not (1 <= len(text) <= AI_NOTE_MAX):
                raise ProxyError("bad_ai_note", 400)
            out["text"] = text
    if fn == "apiKachingAction":
        if out.get("action") not in KACHING_ACTIONS:
            raise ProxyError("bad_request", 400)
        for k in KACHING_ACTION_FIELDS + ("contractId", "confirm"):
            if len(out.get(k, "")) > 200:
                raise ProxyError("bad_request", 400)
        if len(out.get("reason", "")) > 500:
            raise ProxyError("bad_request", 400)
    if fn in ("apiOrderEdit", "apiOrderEditState"):
        if not re.match(r"^gid://shopify/Order/[0-9]{1,20}$", out.get("orderId", "")):
            raise ProxyError("bad_request", 400)
    if fn == "apiOrderEdit":
        if (out.get("kind") not in ("address", "items") or out.get("mode") not in ("preview", "apply") or len(out.get("address", "")) > 1500
                or len(out.get("ops", "")) > 2500 or len(out.get("expectDelta", "")) > 12 or len(out.get("confirm", "")) > 12
                or len(out.get("reason", "")) > 500):
            raise ProxyError("bad_request", 400)
    if fn == "apiRedraftOne" and (not re.match(r"^[0-9a-f]{8}$", str(out.get("base", ""))) or len(out.get("hint", "")) > 200):
        raise ProxyError("bad_request", 400)
    if fn == "apiMergeTickets" and not (TICKET_ID_RE.match(out.get("id", "")) and TICKET_ID_RE.match(out.get("from", ""))):
        raise ProxyError("bad_request", 400)
    if fn == "apiLinkCustomer" and len(out.get("q", "")) > 100:
        raise ProxyError("bad_request", 400)
    if fn == "apiKachingContract" and len(out.get("contractId", "")) > 200:
        raise ProxyError("bad_request", 400)
    if fn in ("apiSubCancelPreview", "apiSubCancel") and (len(out.get("contractId", "")) > 200 or len(out.get("draft", "")) > 8000):
        raise ProxyError("bad_request", 400)
    if fn in ("apiSubPausePreview", "apiSubPause", "apiSubResume", "apiSubPostpone") and len(out.get("contractId", "")) > 200:
        raise ProxyError("bad_request", 400)
    if fn == "apiSubDiscount" and not LOOP_CONTRACT_RE.match(out.get("contractId", "")):
        raise ProxyError("bad_request", 400)       # a Loop subscription id only (engine LOOP_SUB_RE); the offer itself is never an argument
    if fn == "apiSubPause" and out.get("weeks") not in ("2", "4", "6", "8"):
        raise ProxyError("bad_request", 400)       # never an open-ended pause: the engine says the same
    if fn == "apiSubPostpone" and out.get("days") not in ("7", "15", "30", "45", "60"):
        raise ProxyError("bad_request", 400)       # only Loop's own delay options: the engine says the same
    if fn in SALE_WRITE_FNS:
        # Sales log (Sales.gs): short fields only; the engine validates the shapes again
        if (len(out.get("orderNo", "")) > 20 or len(out.get("note", "")) > 300 or len(out.get("agent", "")) > 60 or len(out.get("id", "")) > 80
                or out.get("decision", "approved") not in ("approved", "rejected", "clear")):
            raise ProxyError("bad_request", 400)
    if fn == "apiCancelStats":
        out = _clean_cancel_stats(out)
    if fn == "apiSaveLabArm" and (not SAVE_LAB_ARM_RE.match(out.get("armId", "")) or out.get("action") not in SAVE_LAB_ACTIONS):
        raise ProxyError("bad_request", 400)
    if fn in ("apiBotReviewVersion", "apiBotReviewDecide") and "version" not in out:
        raise ProxyError("bad_request", 400)
    if fn == "apiBotReviewDecide":
        # approved = "I pasted it into Dondy"; rejected must say why in a few words (the routine reads it the next morning)
        if out.get("decision") not in BOT_REVIEW_DECISIONS:
            raise ProxyError("bad_request", 400)
        note = out.get("note", "").strip()
        if len(note) > BOT_REVIEW_NOTE_MAX or (out["decision"] == "rejected" and len(note) < 2):
            raise ProxyError("bad_note", 400)
        if note:
            out["note"] = note
        else:
            out.pop("note", None)
    if fn == "apiBillingHealth" and "period" in out and out["period"] not in BILLING_PERIODS:
        raise ProxyError("bad_request", 400)
    if fn == "apiAutoCancelReject" and not (2 <= len(out.get("note", "").strip()) <= 300):
        raise ProxyError("bad_note", 400)
    if fn == "apiAutoReplyReview":
        if out.get("verdict") not in ("ok", "problem"):
            raise ProxyError("bad_request", 400)
        note = out.get("note", "").strip()
        if out["verdict"] == "problem" and not (2 <= len(note) <= 300):      # a problem must say what is wrong
            raise ProxyError("bad_note", 400)
        if len(note) > 300:
            raise ProxyError("bad_note", 400)
    return out


def pooled_session():
    """16 gunicorn threads + prefetch/hedged calls share one Session; requests' default pool keeps 10 connections per host, so the
    rest were opened and thrown away on every call ("Connection pool is full, discarding connection: cs-core", 2,117 times in
    7 days, the owner 2026-11-24): a new TLS handshake per engine call. Keep up to 48 alive."""
    s = requests.Session()
    adapter = requests.adapters.HTTPAdapter(pool_connections=8, pool_maxsize=48)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    return s


def http_transport(session=None):
    """Real engine call: POST, follow Apps Script's 302 to googleusercontent (requests turns it into GET)."""
    s = session or pooled_session()

    def call(url, body, timeout=None):
        try:
            r = s.post(url, data=json.dumps(body), headers={"Content-Type": "application/json"},
                       timeout=(CONNECT_TIMEOUT_S, timeout or READ_TIMEOUT_S), allow_redirects=True)
        except requests.Timeout:
            raise ProxyError("engine_timeout", 504)
        except requests.RequestException:
            raise ProxyError("engine_unreachable", 502)
        if r.status_code != 200:
            raise ProxyError("engine_bad_response", 502)
        # QA round 3 (B1): after a slow redirect the POST can end as a GET on /exec, which is doGet() -> a bare
        # {"ok":true} with no data. The real answer to a doPost always comes from the googleusercontent echo URL.
        if getattr(r, "request", None) is not None and r.request.method == "GET" and urlparse(r.url).path.endswith("/exec"):
            raise ProxyError("engine_bad_response", 502)
        if len(r.content) > MAX_RESPONSE_BYTES:
            raise ProxyError("engine_bad_response", 502)
        try:
            data = r.json()
        except ValueError:
            raise ProxyError("engine_bad_response", 502)       # e.g. a Google sign-in HTML page
        if not isinstance(data, dict) or "ok" not in data:
            raise ProxyError("engine_bad_response", 502)
        return data

    call.accepts_timeout = True
    return call


# ---------- reply schemas (QA round 3, B1) ----------
# Every engine reply is checked against the shape its fn must have BEFORE anything uses or caches it. A bare
# {"ok":true} (doGet) once rendered "no tickets" over ~280 open ones, cached empty knowledge, and would have shown
# "sent" for a send that never happened. An invalid reply is treated exactly like Google's HTML page.
LEGIT_BARE = frozenset(("apiMarkHandled", "apiClose", "apiNote", "apiAutoReplyReview", "apiAiNoteDelete", "apiSaleSuggestDismiss",
                        "apiBotReviewDecide"))   # their real reply IS {ok:true}


def _tid_ok(r, key, tid):
    t = r.get(key)
    return isinstance(t, dict) and t.get("id") == tid


def _count_ok(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def _sugg_decided_ok(r, a):
    """The decision on THIS suggestion; an approval that was not a no-op carries the note the engine made (id = the suggestion's
    id without its 's'). A no-op (decided before, maybe the other way) only has to name the suggestion and its final state."""
    s = r.get("suggestion")
    if not isinstance(s, dict) or s.get("id") != a.get("id") or s.get("state") not in ("approved", "rejected"):
        return False
    if r.get("noop") is True:
        return True
    if a.get("decision") == "reject":
        return s["state"] == "rejected"
    n = r.get("note")
    return s["state"] == "approved" and isinstance(n, dict) and n.get("id") == str(a.get("id", ""))[1:]


def _cancel_stats_ok(r, a):
    """apiCancelStats (2026-10-23): the envelope must be THIS brand's answer for THIS range — a bare {ok:true} or another range must never draw
    zeros on the board. The numbers inside are normalized by dashboard.cancel_norm (a field that is not an int becomes "—", never 0)."""
    if r.get("kaching") not in CANCEL_KACHING_STATES or not isinstance(r.get("days"), list):
        return False
    if r.get("brand") is not None and r.get("brand") != a.get("brand"):
        return False
    for k in ("month", "prev_month"):
        if r.get(k) is not None and not isinstance(r.get(k), dict):
            return False
    lo, hi = a.get("from", ""), a.get("to", "")
    return all(isinstance(x, dict) and isinstance(x.get("date"), str) and DAY_ARG_RE.match(x["date"]) and lo <= x["date"] <= hi for x in r["days"])


def _cancel_reasons_ok(r, a):
    """apiCancelReasons (2026-11-01): THIS brand's answer with its week list and taxonomy; a bare {ok:true} never draws an empty board as data."""
    if r.get("state") not in ("ok", "empty", "no_subscriptions") or not isinstance(r.get("weeks"), list) or not isinstance(r.get("taxonomy"), list):
        return False
    if r.get("brand") is not None and r.get("brand") != a.get("brand"):
        return False
    return all(isinstance(w, dict) and isinstance(w.get("week"), str) and DAY_ARG_RE.match(w["week"]) and isinstance(w.get("counts"), dict) for w in r["weeks"])


def _billing_health_ok(r, a):
    """apiBillingHealth (2026-11-09): a bare {ok:true} never draws an empty card as data. state ok needs the numbers; any other state is a plain message."""
    st = r.get("state")
    if st not in ("ok", "no_subscriptions", "no_token", "unavailable"):
        return False
    if st != "ok":
        return True
    return isinstance(r.get("billing"), dict) and isinstance(r.get("subscriptions"), dict) and isinstance(r.get("failureReasons"), list)


def _save_lab_ok(r, a):
    """apiSaveLab (2026-11-28, spec §3): THIS brand's lab with its switch and segment list; a bare {ok:true} never draws "no experiments" as data."""
    if not isinstance(r.get("on"), bool) or not isinstance(r.get("segments"), list):
        return False
    if r.get("brand") is not None and r.get("brand") != a.get("brand"):
        return False
    return all(isinstance(g, dict) for g in r["segments"])


def _bot_review_version_out_ok(v):
    """A version as the engine names it: int in range or a non-empty string of at most 80 characters (Codex 2026-12-18: bounded on the way out
    too; NOT the argument charset, so an unforeseen id format still shows the review and only the decision is refused)."""
    return not isinstance(v, bool) and ((isinstance(v, int) and 0 <= v < 10 ** 12) or (isinstance(v, str) and 1 <= len(v) <= 80))


def _bot_review_rec_ok(rec, brand):
    """One bot-review record (2026-12-18 contract): never another brand's, and the fields the card draws have their types."""
    if not isinstance(rec, dict) or not _bot_review_version_out_ok(rec.get("version")):
        return False
    if rec.get("brand") is not None and rec.get("brand") != brand:
        return False
    return (isinstance(rec.get("changes", []), list) and all(isinstance(c, dict) for c in rec.get("changes", []))
            and isinstance(rec.get("promptText", ""), str))


def _bot_review_ok(r, a):
    """apiBotReview {ok, latest, history}: latest is null (no review yet) or a record of THIS brand; a bare {ok:true} is never "no review"."""
    if "latest" not in r or not isinstance(r.get("history"), list):
        return False
    if not all(isinstance(x, dict) and _bot_review_version_out_ok(x.get("version")) and x.get("brand") in (None, a.get("brand")) for x in r["history"]):
        return False                                # Codex 2026-12-18: every history row typed, never another brand's
    return r["latest"] is None or _bot_review_rec_ok(r["latest"], a.get("brand"))


def _bot_review_version_ok(r, a):
    """apiBotReviewVersion: the record of exactly the version asked for (as {record}, {latest} or the record's fields at the top level)."""
    rec = r.get("record") if isinstance(r.get("record"), dict) else r.get("latest") if isinstance(r.get("latest"), dict) else r
    return _bot_review_rec_ok(rec, a.get("brand")) and str(rec.get("version")) == str(a.get("version")) and isinstance(rec.get("promptText"), str)


def _save_lab_arm_ok(r, a):
    """apiSaveLabArm {ok, armId, status} (engine/SaveLab.gs): never "paused" / "live" on the screen without the engine naming THIS arm and its status."""
    return r.get("armId") == a.get("armId") and r.get("status") in SAVE_LAB_STATUSES


SCHEMAS = {
    "apiBoot": lambda r, a: isinstance(r.get("tickets"), list) and isinstance(r.get("counts"), dict),
    "apiChanges": lambda r, a: isinstance(r.get("tickets"), list) and "version" in r,
    "apiTicket": lambda r, a: _tid_ok(r, "ticket", a.get("id")),
    "apiTicketFull": lambda r, a: _tid_ok(r, "ticket", a.get("id")) and isinstance(r.get("extras"), dict),
    "apiTicketLite": lambda r, a: (isinstance(r.get("v"), int) and isinstance(r.get("changed"), bool)
                                   and (r["changed"] is False or isinstance(r.get("newMessages"), list))),
    "apiDayStats": lambda r, a: isinstance(r.get("received"), dict) and isinstance(r.get("answered"), dict),
    "apiTicketExtras": lambda r, a: isinstance(r.get("extras"), dict) and r.get("id") == a.get("id"),
    "apiTickets": lambda r, a: isinstance(r.get("tickets"), list),
    "apiSearch": lambda r, a: isinstance(r.get("tickets"), list),
    "apiStatus": lambda r, a: isinstance(r.get("counts"), dict) or "dryRun" in r,
    "apiKnowledge": lambda r, a: (bool(str(r.get("knowledge") or "").strip()) or bool(str(r.get("ownerKnowledge") or "").strip())
                                  or bool(r.get("policy"))),
    "apiCustomerLookup": lambda r, a: isinstance(r.get("orders"), list) or isinstance(r.get("tickets"), list),
    "apiAutoReplyList": lambda r, a: isinstance(r.get("items"), list),
    "apiAutoCancelList": lambda r, a: isinstance(r.get("items"), list),
    "apiSettings": lambda r, a: isinstance(r.get("settings"), dict) if a.get("action") == "get" else ("key" in r or "to" in r),
    # A ticket id alone is not delivery evidence; sent and queued are distinct outcomes.
    "apiSend": lambda r, a: (r.get("sent") is True) != (r.get("queued") is True),
    "apiSaveDraft": lambda r, a: "problem" in r,
    "apiRedraftOne": lambda r, a: isinstance(r.get("draft"), str) and bool(r["draft"].strip()),     # never "replaced" without the new draft
    "apiKachingCancel": lambda r, a: "status" in r or "message" in r,
    "apiKachingAction": lambda r, a: "message" in r and r.get("action") == a.get("action"),
    "apiKachingContract": lambda r, a: isinstance(r.get("contract"), dict) and r["contract"].get("id") == a.get("contractId"),
    "apiKachingVariants": lambda r, a: isinstance(r.get("variants"), list),
    "apiOrderEditState": lambda r, a: isinstance(r.get("order"), dict) and r["order"].get("id") == a.get("orderId"),
    "apiOrderEdit": lambda r, a: r.get("kind") == a.get("kind") and ("message" in r or r.get("mode") == "preview"),
    "apiSubCancelPreview": lambda r, a: isinstance(r.get("contracts"), list) and r.get("id") == a.get("id"),
    "apiSubPausePreview": lambda r, a: isinstance(r.get("contracts"), list) and r.get("id") == a.get("id"),
    # never "paused" / "resumed" without the read-back verdict for THIS contract
    "apiSubPause": lambda r, a: isinstance(r.get("verified"), bool) and r.get("contractId") == a.get("contractId"),
    "apiSubResume": lambda r, a: isinstance(r.get("verified"), bool) and r.get("contractId") == a.get("contractId"),
    "apiSubPostpone": lambda r, a: isinstance(r.get("verified"), bool) and r.get("contractId") == a.get("contractId"),
    # the save discount: the preview names THIS ticket and says whether the switch is on; the apply never reads as done without verified for THIS subscription
    "apiSubDiscountPreview": lambda r, a: isinstance(r.get("contracts"), list) and r.get("id") == a.get("id") and isinstance(r.get("switchOn"), bool),
    "apiSubDiscount": lambda r, a: isinstance(r.get("verified"), bool) and r.get("contractId") == a.get("contractId"),
    "apiLinkCustomer": lambda r, a: r.get("id") == a.get("id") and "linked" in r and isinstance(r.get("extras"), dict),
    "apiComplaintDone": lambda r, a: r.get("id") == a.get("id") and r.get("done") is a.get("done"),
    "apiMedicalDone": lambda r, a: r.get("id") == a.get("id") and r.get("done") is a.get("done"),
    "apiReviewDecide": lambda r, a: r.get("id") == a.get("id"),
    "apiReviewOpen": lambda r, a: isinstance(r.get("items"), list),
    "apiReviewEscalations": lambda r, a: isinstance(r.get("items"), list),
    "apiMergeTickets": lambda r, a: r.get("id") == a.get("id") and r.get("from") == a.get("from") and isinstance(r.get("threads"), int),
    # never "cancelled" without the read-back verdict for THIS contract
    "apiSubCancel": lambda r, a: isinstance(r.get("verified"), bool) and r.get("contractId") == a.get("contractId"),
    "apiAutoCancelApprove": lambda r, a: r.get("id") == a.get("id") or "state" in r,
    "apiAutoCancelReject": lambda r, a: r.get("id") == a.get("id"),
    "apiWaTakeOver": lambda r, a: r.get("id") == a.get("id") or "status" in r,
    "apiWaHistory": lambda r, a: (r.get("id") == a.get("id") and isinstance(r.get("messages"), list) and all(isinstance(m, dict) for m in r["messages"])
                                  and isinstance(r.get("more"), bool) and isinstance(r.get("complete"), bool) and isinstance(r.get("state"), str)),
    "apiTemplates": lambda r, a: isinstance(r.get("templates"), list),
    "apiSendTemplate": lambda r, a: r.get("queued") is True and r.get("template") == a.get("template"),
    "apiAiNotes": lambda r, a: isinstance(r.get("notes"), list),
    "apiAiNoteAdd": lambda r, a: isinstance(r.get("note"), dict) and r["note"].get("id") == a.get("id"),
    "apiAiNoteAttach": lambda r, a: isinstance(r.get("note"), dict) and r["note"].get("id") == a.get("id") and (r["note"].get("file") or {}).get("id") == a.get("file"),
    "apiAiNoteCheck": lambda r, a: isinstance(r.get("note"), dict) and r["note"].get("id") == a.get("id") and isinstance(r["note"].get("check"), dict),
    "apiAiNoteSuggestions": lambda r, a: isinstance(r.get("suggestions"), list) and _count_ok(r.get("corrections")),
    "apiAiNoteSuggestDecide": lambda r, a: _sugg_decided_ok(r, a),
    # sales log (2026-10-14): a bare {ok:true} (the doGet answer) must never look like "your sale was logged"
    "apiSaleCandidates": lambda r, a: isinstance(r.get("orders"), list) and r.get("ticket") == a.get("id"),
    "apiSaleLog": lambda r, a: isinstance(r.get("sale"), dict) and r["sale"].get("ticket") == a.get("id"),
    "apiSaleMine": lambda r, a: isinstance(r.get("sales"), list) and isinstance(r.get("summary"), list),
    "apiSaleProof": lambda r, a: r.get("id") == a.get("id") and "proof" in r,
    "apiSaleList": lambda r, a: isinstance(r.get("sales"), list) and isinstance(r.get("summary"), list),
    "apiSaleDecide": lambda r, a: isinstance(r.get("sale"), dict) and r["sale"].get("id") == a.get("id"),
    "apiSaleSuggestions": lambda r, a: isinstance(r.get("items"), list),
    "apiSaleSuggestCredit": lambda r, a: isinstance(r.get("sale"), dict),
    "apiSaleScan": lambda r, a: isinstance(r.get("result"), dict),
    "apiCancelStats": _cancel_stats_ok,
    "apiCancelReasons": _cancel_reasons_ok,
    "apiBillingHealth": _billing_health_ok,
    "apiSaveLab": _save_lab_ok,
    "apiSaveLabArm": _save_lab_arm_ok,
    "apiBotReview": _bot_review_ok,
    "apiBotReviewVersion": _bot_review_version_ok,
}


# Brands whose engine has been seen echoing rid/fn. From then on a reply WITHOUT the echo is not an answer (QA round 4:
# ~10% of calls came back as a 404 page, or a POST turned into GET -> {ok:false, error:'get_not_supported'}, no rid).
# Per brand so a brand whose engine is not redeployed yet keeps working on the schema check alone.
ECHO_SEEN = set()
ECHO_LOCK = threading.Lock()      # check-and-add of a brand (Codex round 2, 2026-11-09)


def reply_problem(fn, args, rid, r, brand=None):
    """None when the reply may be used, else a short reason (logged, never shown)."""
    if not isinstance(r, dict) or "ok" not in r:
        return "no ok field"
    if r.get("error") == "get_not_supported":
        return "a GET reached the engine (the POST was lost on the redirect)"
    if "rid" in r or "fn" in r:
        if r.get("rid") != rid:
            return "rid mismatch"                   # a reply to ANOTHER call
        if r.get("fn") != fn:
            return "fn mismatch"
        if brand:
            with ECHO_LOCK:
                first = brand not in ECHO_SEEN
                if first:
                    ECHO_SEEN.add(brand)
            if first:
                log.warning("engine %s echoes rid/fn: replies without the echo are rejected from now on", brand)
    elif brand in ECHO_SEEN:
        return "no rid/fn echo"                     # this engine always echoes: an answer without it is not ours
    if r.get("ok") is not True:
        if r.get("ok") is False and isinstance(r.get("error"), str) and r["error"]:
            return None
        if fn in ("apiKachingCancel", "apiKachingAction", "apiSubCancel", "apiOrderEdit") and r.get("ok") is False and isinstance(r.get("message"), str):
            return None                             # the gate's refusal: {ok:false, status, message}
        return "refusal without an error code"
    check = SCHEMAS.get(fn)
    if check is not None:
        return None if check(r, args) else "reply does not match the %s schema" % fn
    if fn in LEGIT_BARE:
        return None                                 # verified by the transport (no doGet) and, once echoed, by rid
    return None


# ---------- lost write replies (QA round 4) ----------
WRITE_UNKNOWN_CODES = ("engine_bad_response", "engine_timeout", "engine_unreachable")
RESULT_POLL_DELAYS_S = (1.0, 2.0, 3.0, 4.0, 5.0)        # ~15 s in total
RESEND_MIN_AGE_S = 40.0      # QA round 5: never resend while the original may still be running inside Apps Script
ALREADY_CODES = ("already_handled", "already_sent", "already")


def _result_lookup(engines, transport, secret, user, brand, rid, lang):
    """('found', reply) | ('missing', None) | ('unsupported', None) | ('error', None)."""
    st, out = call(engines, transport, secret, user, brand, "apiResult", {"rid": rid}, lang, internal=True, retry=False)
    if out.get("ok") is True:
        stored = out.get("reply") if isinstance(out.get("reply"), dict) else out.get("result")
        if isinstance(stored, dict):
            return "found", stored
        if out.get("found") is False or out.get("pending"):
            return "missing", None
        return "error", None
    err = out.get("error")
    if err in ("not_found", "no_result", "unknown_rid", "result_not_found", "pending"):
        return "missing", None
    if err == "rid_reuse":
        return "error", None                        # same rid, different call: never treat as an answer
    if err in ("unauthorized", "forbidden_fn", "unknown_fn", "bad_fn"):
        # NOT narrowed (Codex round 2 rejected with evidence): an engine without apiResult answers a dispatched unknown fn with "unauthorized"
        # (Api.gs apiDispatch_), tests/test_lost_reply.py pins that. Logged so an auth mismatch is visible instead of silent.
        log.warning("engine %s apiResult answered %s: treated as 'no apiResult'", brand, err)
        return "unsupported", None                  # an engine without apiResult answers like any unknown fn
    return "error", None


def _effect_visible(engines, transport, secret, user, brand, fn, clean, lang):
    """Read the ticket: did THIS user's write already take effect? Returns a reply to use, or None."""
    if fn not in ("apiSend", "apiMarkHandled", "apiClose") or not clean.get("id"):
        return None
    st, out = call(engines, transport, secret, user, brand, "apiTicket", {"id": clean["id"]}, lang, internal=True, retry=False)
    t = out.get("ticket") if out.get("ok") else None
    if not isinstance(t, dict) or t.get("handled_by") != user.get("username"):
        return None
    if fn == "apiSend":
        # Closing a ticket is not sending. Likewise this user's previous reply is
        # not proof that the CURRENT text was delivered after a lost response.
        channel = t.get("channel") or clean.get("_channel") or "email"
        field = "wa_out" if channel == "whatsapp" else "draft_text"
        if not isinstance(clean.get("text"), str) or not clean["text"].strip() or t.get(field) != clean["text"]:
            return None
        if channel == "whatsapp":
            state = str(t.get("wa_send") or "").split(":", 1)[0]
            if state == "sent":
                return {"ok": True, "sent": True, "recovered": "ticket"}
            if state in ("pending", "claimed"):
                return {"ok": True, "queued": True, "recovered": "ticket"}
        elif t.get("status") == "sent":
            return {"ok": True, "sent": True, "recovered": "ticket"}
    elif t.get("status") == "done":
        return {"ok": True, "recovered": "ticket"}
    return None


def resolve_write(engines, transport, secret, user, brand, fn, clean, lang, rid, token, url, gate_, bg, started=None):
    """The reply to a write was lost (HTML page, GET turned from POST, timeout). The engine stores the final reply of
    every write by rid and treats a repeated rid as the same call. So: ask for the stored reply; if it never appears,
    send the SAME call with the SAME rid once (idempotent); if that is lost too, say so plainly — never "refused"."""
    t0 = _clock()
    started = started if started is not None else t0
    supported = None
    delays = list(RESULT_POLL_DELAYS_S)
    while _clock() - started + sum(delays) < RESEND_MIN_AGE_S:
        delays.append(5.0)                          # keep asking until the original cannot still be running
    for delay in delays:
        _sleep(delay)
        state, stored = _result_lookup(engines, transport, secret, user, brand, rid, lang)
        if state == "unsupported":
            supported = False
            break
        supported = True
        if state == "found":
            why = reply_problem(fn, clean, rid, stored, None)
            if not why:
                log.warning("engine %s %s reply recovered via apiResult after %d ms", brand, fn, int((_clock() - t0) * 1000))
                out = localize(fn, stored, lang)
                out["recovered"] = "apiResult"
                return 200, out
    seen = _effect_visible(engines, transport, secret, user, brand, fn, clean, lang)
    if seen:
        log.warning("engine %s %s outcome read from the ticket (already done by this user)", brand, fn)
        return 200, localize(fn, seen, lang)
    if supported is False:
        log.warning("engine %s %s reply lost; engine has no apiResult yet", brand, fn)
        return 502, {"ok": False, "error": "engine_bad_response", "msg": messages.proxy_msg("engine_bad_response_write", lang),
                     "refresh": True}
    if fn == "apiSend" and clean.get("_channel") == "whatsapp":
        pass                                        # a WhatsApp send is NEVER resent: a second queue entry is a second message
    # not found: one resend with the same rid — the engine returns the stored reply or runs it exactly once
    elif gate_.acquire(bg):
        err = None
        resp = None
        try:
            resp = transport(url, {"fn": fn, "args": _wire(clean), "token": token, "rid": rid})
            if reply_problem(fn, clean, rid, resp, brand):
                err = "invalid"
        except ProxyError as x:
            err = x.code
        finally:
            gate_.release(bg, 0, None if err is None else "engine_bad_response")
        if err is None and not isinstance(resp, dict):
            err = "invalid"                         # never read .get on a non-dict (Codex round 2)
        if err is None and resp.get("error") in ALREADY_CODES:
            seen = _effect_visible(engines, transport, secret, user, brand, fn, clean, lang)
            if seen:                                # "someone already handled it" — and that someone is us
                return 200, localize(fn, dict(seen, recovered="resend"), lang)
        if err is None:
            log.warning("engine %s %s resolved by a same-rid resend after %d ms", brand, fn, int((_clock() - t0) * 1000))
            out = localize(fn, resp, lang)
            out["recovered"] = "resend"
            return 200, out
    log.warning("engine %s %s outcome unknown after apiResult + resend (%d ms)", brand, fn, int((_clock() - t0) * 1000))
    return 502, {"ok": False, "error": "write_unknown", "msg": messages.proxy_msg("write_unknown", lang), "refresh": True}


# Who wrote each message of ours (engine/MsgAuthors.gs, the owner 2026-12-03). Every reply that can carry a conversation passes here.
AUTHOR_FNS = frozenset(("apiTicketFull", "apiTicketExtras", "apiLinkCustomer", "apiMergeTickets"))


def _scrub_authors(msgs):
    """Drops `by` / `byKind` from a message written by an OWNER account (owners.py): an owner is counted in the brand totals and
    is NEVER a per-person row on any screen. Done here — the one door every ticket read goes through, the cache included — so a
    copy another user warmed can never carry the name. A message with no `by` is left exactly as it came: we never guess an author."""
    if not isinstance(msgs, list):
        return msgs, False
    out, hit = [], False
    for m in msgs:
        if isinstance(m, dict) and ("by" in m or "byKind" in m) and owners.is_hidden(m.get("by")):
            m = {k: v for k, v in m.items() if k not in ("by", "byKind")}
            hit = True
        out.append(m)
    return (out, True) if hit else (msgs, False)


def localize(fn, resp, lang):
    """Adds `msg` (and `problem_msg`) in the user's language; never removes the engine's own fields (bar an owner's name, below)."""
    out = dict(resp)
    if fn in AUTHOR_FNS and isinstance(resp.get("extras"), dict) and isinstance(resp["extras"].get("conversation"), list):
        conv, hit = _scrub_authors(resp["extras"]["conversation"])
        if hit:
            out["extras"] = dict(resp["extras"], conversation=conv)
    elif fn == "apiTicketLite" and isinstance(resp.get("newMessages"), list):
        conv, hit = _scrub_authors(resp["newMessages"])
        if hit:
            out["newMessages"] = conv
    if fn == "apiOrderEditState" and isinstance(resp.get("order"), dict) and isinstance(resp["order"].get("can"), dict):
        out["order"] = dict(resp["order"], canMsg={k: messages.order_edit_msg(v, lang) for k, v in resp["order"]["can"].items() if v})
    if fn == "apiOrderEdit" and resp.get("message"):
        out["msg"] = messages.order_edit_msg(resp.get("message"), lang)
    elif fn in ("apiKachingCancel", "apiKachingAction", "apiSubCancel") and resp.get("message"):
        out["msg"] = messages.kaching_msg(resp.get("message"), lang)
    elif not resp.get("ok"):
        out["msg"] = messages.engine_error_msg(resp, fn, lang)
    if resp.get("problem"):
        out["problem_msg"] = messages.draft_problem_msg(resp.get("problem"), lang)
    return out


CLIENT_RID_RE = re.compile(r"^[A-Za-z0-9_.:-]{16,64}$")


def _attempt(g, bg, transport, url, wire, kw, fn, clean, rid, brand, hedge=False):
    """One engine round-trip on a slot the caller already holds -> (reply, ProxyError|None, seconds). With hedge=True a
    second identical request (same rid) starts after HEDGE_AFTER_S if a shared slot is free; the first VALID answer wins,
    the other finishes in the background and gives its slot back when done (so the cap always counts it)."""
    def one():
        t0 = _clock()
        err, resp = None, None
        try:
            resp = transport(url, wire, **kw)
            why = reply_problem(fn, clean, rid, resp, brand)
            if why:
                log.warning("engine %s %s invalid reply: %s (keys: %s)", brand, fn, why, ",".join(sorted(resp)[:8]) if isinstance(resp, dict) else type(resp).__name__)
                raise ProxyError("engine_bad_response", 502)
        except ProxyError as x:
            err = x
        finally:
            took = _clock() - t0
            g.release(bg, took, err.code if err else None,
                      resp.get("serverMs") if err is None and isinstance(resp, dict) else None)
        return resp, err, took
    if not hedge:
        return one()
    import queue as _q
    box = _q.Queue()
    t_start = _clock()
    threading.Thread(target=lambda: box.put(one()), daemon=True).start()
    try:
        return box.get(timeout=HEDGE_AFTER_S)
    except _q.Empty:
        pass
    n = 1
    if g.try_hedge():
        n = 2
        log.warning("engine %s %s no answer after %.0f s: hedged with a second request", brand, fn, HEDGE_AFTER_S)
        threading.Thread(target=lambda: box.put(one()), daemon=True).start()
    first = None
    for _ in range(n):
        res = box.get()
        if res[1] is None:
            return res[0], None, _clock() - t_start
        first = first or res
    return first[0], first[1], _clock() - t_start


def authorize(user, brand, fn, lang, internal=False):
    """The walls before an engine call (fn table, the user's brands, role, viewer list) -> None when allowed, else (http_status, json).
    2026-11-17: also used by the photo route, which reads a stored photo straight from Postgres without an engine slot."""
    roles = user.get("roles", [])
    table = dict(FN_TABLE, **INTERNAL_FNS) if internal else FN_TABLE
    if fn not in table:
        return 404, {"ok": False, "error": "forbidden_fn", "msg": messages.proxy_msg("forbidden_fn", lang)}
    if brand not in user.get("brands", []) and brand not in (user.get("view_brands") or []):
        return 403, {"ok": False, "error": "forbidden_brand", "msg": messages.proxy_msg("forbidden_brand", lang)}
    role = security.brand_role(user, brand)          # a view-only brand (2026-12-17) -> "viewer": the viewer walls below apply
    if role is None:
        return 403, {"ok": False, "error": "forbidden_role", "msg": messages.proxy_msg("forbidden_role", lang)}
    if role not in table[fn][0] or (role == "viewer" and fn not in VIEWER_FNS):      # viewer: the table AND the literal list must both say yes
        return 403, {"ok": False, "error": "forbidden_role", "msg": messages.proxy_msg("forbidden_role", lang)}
    return None


def call(engines, transport, secret, user, brand, fn, args, lang, now=None, internal=False, retry=True, bg=False, rid=None,
         top=False):
    """Returns (http_status, json). Raises nothing for expected failures.
    internal=True is used ONLY by server code (assistant.py) to reach INTERNAL_FNS; the browser route never sets it."""
    denied = authorize(user, brand, fn, lang, internal)
    if denied:
        return denied
    table = dict(FN_TABLE, **INTERNAL_FNS) if internal else FN_TABLE
    role = security.brand_role(user, brand)          # the token carries the role IN THIS BRAND ("viewer" on a view-only brand)
    url = engines.get(brand)
    if not url:
        return 503, {"ok": False, "error": "brand_not_connected", "msg": messages.proxy_msg("brand_not_connected", lang)}
    try:
        clean = clean_args(fn, args, table)
    except ProxyError as e:
        return e.http, {"ok": False, "error": e.code, "msg": messages.proxy_msg(e.code, lang)}
    clean["brand"] = brand
    if fn == "apiSend" and isinstance(args, dict) and args.get("channel") == "whatsapp":
        clean["_channel"] = "whatsapp"          # local only: stripped before the engine sees it
    try:
        token = security.mint_engine_token(secret, user["username"], role, [brand], user.get("lang", "he"), now=now)
    except ValueError:
        return 500, {"ok": False, "error": "server_misconfigured", "msg": messages.proxy_msg("server_misconfigured", lang)}
    started = _clock()
    # background sends (Owner, 2026-10-05): the browser makes the rid so a reloaded page can still ask apiResult about it
    rid = rid if (isinstance(rid, str) and CLIENT_RID_RE.match(rid)) else secrets.token_hex(8)
    delays = READ_RETRY_DELAYS_S if (retry and is_read(fn, clean)) else ()
    attempt = 0
    g = gate(brand)
    while True:
        attempt += 1
        w0 = _clock()
        if not g.acquire(bg, not bg and (fn == "apiSend" or (top and is_read(fn, clean)))):
            if bg:
                return 200, {"ok": False, "error": "dropped", "background": True}       # quietly: the next tick retries
            log.warning("engine %s %s busy: no slot within %.0f s (in flight %d)", brand, fn, GATE_WAIT_S, g.inflight)
            return 503, {"ok": False, "error": "busy", "msg": messages.proxy_msg("busy", lang)}
        waited = _clock() - w0
        if waited > 1:
            log.warning("engine %s %s waited %.1f s for a slot", brand, fn, waited)
        fast = fn in FAST_READS and is_read(fn, clean)
        kw = {"timeout": FAST_READ_TIMEOUT_S} if fast and getattr(transport, "accepts_timeout", False) else {}
        wire = {"fn": fn, "args": _wire(clean), "token": token, "rid": rid}
        resp, err, took = _attempt(g, bg, transport, url, wire, kw, fn, clean, rid, brand,
                                   hedge=top and fast and not bg)
        if err is None:
            break
        e = err
        if e:
            # timing line: brand, fn, attempt, duration, outcome — never args, never customer data
            log.warning("engine %s %s attempt=%d ms=%d -> %s", brand, fn, attempt, int(took * 1000), e.code)
            if (fast and retry and not bg and attempt == 1
                    and e.code in ("engine_timeout", "engine_bad_response", "engine_unreachable")
                    and (_clock() - started) + FAST_READ_TIMEOUT_S <= FAST_RETRY_BUDGET_S):
                continue                                    # at once, same rid: the front door, not the engine, failed
            if (not fast and e.code == "engine_bad_response" and attempt <= len(delays) and took < RETRY_FAST_FAIL_S
                    and (_clock() - started) + delays[attempt - 1] < RETRY_TOTAL_BUDGET_S):
                _sleep(delays[attempt - 1])
                continue
            code = e.code
            if not is_read(fn, clean) and fn != "apiResult" and fn not in IDEMPOTENT_WRITES and code in WRITE_UNKNOWN_CODES:
                # the write may well have run: find out instead of guessing (QA round 4)
                return resolve_write(engines, transport, secret, user, brand, fn, clean, lang, rid, token, url, g, bg, started)
            return e.http, {"ok": False, "error": e.code, "msg": messages.proxy_msg(code, lang)}
    if attempt > 1:
        log.warning("engine %s %s recovered on attempt=%d total_ms=%d", brand, fn, attempt, int((_clock() - started) * 1000))
    if fn == "apiSend" and isinstance(resp, dict) and resp.get("ok") is False and resp.get("error") in ALREADY_CODES:
        # a repeat click after an unconfirmed send: if the ticket shows OUR send, say "sent", not "someone else"
        seen = _effect_visible(engines, transport, secret, user, brand, fn, clean, lang)
        if seen:
            resp = dict(seen, already=True)
    out = localize(fn, resp, lang)
    out["_ms"] = int((_clock() - started) * 1000)
    if attempt > 1:
        out["_attempts"] = attempt
    return 200, out
