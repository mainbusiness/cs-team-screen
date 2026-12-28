"""complaints.py — customers who complained about us to SHOPIFY: who may end a case, and the reminder to the service manager (Owner, 2026-12-28).

The case itself lives in the engine (engine/ShopifyComplaint.gs): open until apiComplaintDone, whatever happens to the ticket. Here:
  * may_end(user): only the handler named in SOCIAL_HANDLERS and the owner end a case; the agents answer, they cannot close it;
  * reminder(): ONE text with every open case of every brand, read live from the engines. The Mac sender (digest_sender/sender.py) asks for it through
    POST /api/digest/complaints and sends it to the service manager on WhatsApp every few days; no open case = no message.
Built in code from the engine's rows, never by a model. No phone, email or internal id in the text.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

import owners
import social

TZ = ZoneInfo("Asia/Jerusalem")
OPEN = ("ready", "action", "health", "delay")
BRAND_HE = {"rozela": "רוזלה", "celesta": "סלסטה", "velora": "ולורה", "apexmen": "אפקסמן", "selera": "סלרה", "revora": "רבורה"}
SUMMARY_MAX = 220


def may_end(user):
    return social.can_see((user or {}).get("username"))


def is_open(row):
    """Same rule as the screen's shcAt: the case is open, or the customer of a finished one is waiting for an answer again."""
    return bool(row.get("shopify_complaint")) and (row.get("shopify_case") == "open" or row.get("status") in OPEN)


def _dt(v):
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).astimezone(TZ)
    except ValueError:
        return None


def ago(v, now):
    d = _dt(v)
    n = (now.date() - d.date()).days if d else None
    return "" if n is None else "היום" if n <= 0 else "אתמול" if n == 1 else "לפני יומיים" if n == 2 else "לפני %d ימים" % n


def _short(s):
    s = " ".join(str(s or "").split())
    return s if len(s) <= SUMMARY_MAX else s[:SUMMARY_MAX].rsplit(" ", 1)[0] + "…"


def case_lines(i, row, names, now):
    at = _dt(row.get("shopify_complaint"))
    out = ["%d. %s, תלונה מ-%s" % (i, _short(row.get("name")) or "ללא שם" + (" (הזמנה %s)" % row["order_no"] if row.get("order_no") else ""), "%d.%d" % (at.day, at.month) if at else "?")]
    if row.get("summary"):
        out.append("במה מדובר: " + _short(row["summary"]))
    if row.get("status") in OPEN:
        w = ago(row.get("waiting_since"), now)
        out.append("מצב: מחכה לתשובה שלנו" + (", הודעה אחרונה מהלקוח " + w if w else "") + ".")
    else:
        who, when = names.get(str(row.get("handled_by") or "").lower(), ""), ago(row.get("handled_at"), now)
        out.append("מצב: טופל לאחרונה" + (" " + when if when else "") + (" (%s)" % who if who else "") + ". לוודא שהבעיה נפתרה, ואז לסמן שהטיפול הושלם.")
    return out


def reminder(rows_by_brand, names, now_ts, missing=()):
    """rows_by_brand: {brand: the engine's list rows}. -> (text, number of open cases); ("", 0) when nothing is open."""
    now, n, body = datetime.fromtimestamp(now_ts, TZ), 0, []
    for b in sorted(rows_by_brand, key=lambda x: list(BRAND_HE).index(x) if x in BRAND_HE else 99):
        rows = sorted((r for r in rows_by_brand[b] if is_open(r)), key=lambda r: (r.get("status") not in OPEN, str(r.get("shopify_complaint"))))
        if not rows:
            continue
        body += ["", BRAND_HE.get(b, b) + ":"]
        for r in rows:
            n += 1
            body += case_lines(n, r, names, now)
    if not n:
        return "", 0
    head = "ליהי, %s ועדיין לא נסגר. כדאי לעבור על זה עם הנציגים." % ("לקוח אחד התלונן עלינו לשופיפיי" if n == 1 else "%d לקוחות התלוננו עלינו לשופיפיי" % n)
    if n > 1:
        head = head.replace("ועדיין לא נסגר", "והטיפול בהם עדיין פתוח").replace("לעבור על זה", "לעבור עליהם")
    tail = ["", "הכל נמצא בטאב «תלונות לשופיפיי» של כל מותג. הנציגים לא יכולים לסגור את הפניות האלה, רק את, בכפתור «הטיפול הושלם» בתוך הפנייה."]
    if missing:
        tail.append("לא הצלחתי לקרוא היום את: %s." % ", ".join(BRAND_HE.get(b, b) for b in missing))
    return "\n".join([head] + body + tail), n


def collect(engine, brands, users, now_ts, partial=False):
    """engine(brand, fn, args) -> reply. A brand that cannot be read = no text now (the sender asks again), unless partial."""
    rows, missing = {}, []
    for b in brands:
        out = engine(b, "apiBoot", {})
        if out.get("ok") and isinstance(out.get("tickets"), list):
            rows[b] = out["tickets"]
        else:
            missing.append(b)
    if missing and not partial:
        return {"ok": False, "error": "engine", "missing": missing}
    names = {u["username"].lower(): str(u.get("display_name") or u["username"]) for u in users if not owners.is_hidden(u["username"])}
    text, n = reminder(rows, names, now_ts, missing)
    return {"ok": True, "text": text, "count": n, "missing": missing}
