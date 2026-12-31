"""review.py — what the daily message to the service manager says about answers that need fixing (Owner, 2026-12-31, phase 2).

The engine (engine/AgentReview.gs) finds them, in code, on the important tickets and keeps them open until they are fixed. This builds the few calm lines that
go INTO the message the service manager already gets from digest.py (never a message of its own, nothing per case): health first, at most MAX_LINES, nothing at all
when nothing is open. Text is built in code from the engine's fields, never by a model; no phone, email or internal id; no alarm words (tested).
"""
import re

BRAND_HE = {"rozela": "רוזלה", "celesta": "סלסטה", "velora": "ולורה", "apexmen": "אפקסמן", "selera": "סלרה", "revora": "רבורה"}
MAX_LINES = 3
HEAD_MAX = 80
ALARM_RE = re.compile(r"(דחוף|חמור|מסוכן|סכנ|מוות|קריטי|🔴|🚨|⚠)")
HEAD = "ליהי, כמה פניות שצריך לטפל בהן ולענות להן כמו שצריך (בריאות קודם):"
GENERIC = "פנייה על תסמינים אחרי שימוש במוצר"


def scrub_extras(extras, lead):
    """The ticket's extras for one viewer: who / why / the quotes of a finding (`review_lead`) go to the service manager and the owner only; everyone else gets what to do
    and the ready reply (`review`). Returns the same dict when nothing needs removing."""
    if lead or not isinstance(extras, dict) or "review_lead" not in extras:
        return extras
    return {k: v for k, v in extras.items() if k != "review_lead"}


def _head(s):
    s = " ".join(str(s or "").split())
    if not s or ALARM_RE.search(s):
        return GENERIC
    return s if len(s) <= HEAD_MAX else s[:HEAD_MAX].rsplit(" ", 1)[0] + "…"


def line(brand, it):
    """One short calm line: who, what they wrote, the money, what is missing, that a reply is ready."""
    who = (it.get("name") or "לקוח").strip()
    parts = ["%s, %s: %s." % (who, BRAND_HE.get(brand, brand), _head(it.get("head")).rstrip(".…"))]
    if it.get("money"):
        parts.append(it["money"] + ".")
    miss = [m for m in (it.get("missing") or []) if m and not ALARM_RE.search(m)]
    if miss:
        parts.append("חסר: " + " ו".join(miss) + ".")
    if it.get("ready"):
        parts.append("יש תשובה מוכנה בפנייה.")
    return " ".join(parts)


def block(items_by_brand):
    """items_by_brand: {brand: [engine items]} -> ("", 0) when nothing is open, else (the text, how many are open). Medical first, then oldest."""
    rows = []
    for b, items in items_by_brand.items():
        for it in items or []:
            rows.append((0 if it.get("medical") else 1, str(it.get("since") or ""), b, it))
    if not rows:
        return "", 0
    rows.sort(key=lambda r: (r[0], r[1]))
    out = [HEAD] + ["%d. %s" % (i + 1, line(b, it)) for i, (_, _, b, it) in enumerate(rows[:MAX_LINES])]
    if len(rows) > MAX_LINES:
        out.append("ועוד %d בטאב «רפואי ושופיפיי» במסך." % (len(rows) - MAX_LINES))
    return "\n".join(out), len(rows)


def collect(engine, brands):
    """engine(brand, fn, args) -> reply. A brand that cannot be read is skipped (the block is best effort: it never holds the message back)."""
    got = {}
    for b in brands:
        try:
            out = engine(b, "apiReviewOpen", {})
        except Exception:                      # noqa: BLE001
            continue
        if isinstance(out, dict) and out.get("ok") and isinstance(out.get("items"), list):
            got[b] = out["items"]
    return block(got)


def escalations(engine, brands):
    """Medical findings still open 24 hours after they were found: [{brand, name, since}] — one line each for the HQ inbox (the Mac routine writes it)."""
    out = []
    for b in brands:
        try:
            r = engine(b, "apiReviewEscalations", {})
        except Exception:                      # noqa: BLE001
            continue
        for it in (r.get("items") or []) if isinstance(r, dict) and r.get("ok") else []:
            out.append({"brand": b, "id": it.get("id"), "name": it.get("name") or "", "since": it.get("since") or ""})
    return out
