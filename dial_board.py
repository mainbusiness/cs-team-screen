"""DISPUTE DIAL on the managers' board (Owner, 2027-01-01: "שזה גם יופיע לי בלוח מנהלים"). Pure functions, no I/O - dashboard.py
serves GET /api/dash/dial from them.

Sources (all read-only; the engine's scoring is never recomputed here):
  - level + ratios: the brand's cached apiBoot `dial` (engine ddBrief_), or the fresher admin job dialBoard (engine ddBoard_) when an admin asked;
  - top risk segments: dialBoard `top` (monthly model, dispute_dial/score.py) - shown to admins only;
  - segment leniency now: the cached list rows' risk_prio / risk_segs (engine Api.gs, DisputeDial.gs ddPrioOf_), open tickets only;
  - "not answered in time": ONLY the engine's own verdict - `dial.sla` {business_hours, shift_he} and the row flag `risk_late` (the owner 2027-01-01: 3 BUSINESS
    hours on each brand's real shift clock, DisputeDial.gs ddBusinessHours_). Nothing is computed here: an engine that does not send `sla` yet = "no data yet"."""
import re

OPEN_ST = ("ready", "action", "health", "delay")
TOP_N = 3                       # rule 32: a data screen = one level; the rest of the model lives in the weekly report
SEG_CODES = ("amex", "cal", "segment", "dispute_words", "not_ordered", "charge2", "seg_charge2", "seg_isracard_c2", "seg_kaching2")


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf") else None


def brief(x):
    """The engine's dial (ddBrief_ or ddBoard_) -> {level, total_pct, fraud_pct, at (day), stale[, orders, disputes, fraud]} or None (no check yet)."""
    if not isinstance(x, dict) or not x.get("at"):
        return None
    lvl = x.get("level")
    if not isinstance(lvl, int) or isinstance(lvl, bool) or not 0 <= lvl <= 3:
        return None
    o = {"level": lvl, "total_pct": _num(x.get("total_pct")), "fraud_pct": _num(x.get("fraud_pct")), "at": str(x["at"])[:10], "stale": bool(x.get("stale"))}
    for k in ("orders", "disputes", "fraud"):
        if _num(x.get(k)) is not None:
            o[k] = int(x[k])
    # third engine pass (2027-01-01): the level is on Shopify's rolling 90 days; the last 30 days are the trend and the early alarm only.
    # The window is shown only when the engine states it: apiBoot.dial (ddBrief_) carries no window_days even on the 90-day engine, so a
    # default would label 90-day numbers "30 days" (live 2027-01-01, a manager who is not admin).
    w = x.get("window_days")
    if isinstance(w, int) and not isinstance(w, bool) and 1 <= w <= 365:
        o["window_days"] = w
    w30 = x.get("w30")
    if isinstance(w30, dict) and (_num(w30.get("total_pct")) is not None or _num(w30.get("fraud_pct")) is not None):
        o["w30"] = {"total_pct": _num(w30.get("total_pct")), "fraud_pct": _num(w30.get("fraud_pct"))}
    if x.get("trend") in ("up", "down", "flat"):
        o["trend"] = x["trend"]
    if "alarm" in x:
        o["alarm"] = bool(x.get("alarm"))
    s = sla(x.get("sla"))
    if s:
        o["sla"] = s
    return o


def sla(x):
    """The engine's SLA for this brand: {business_hours: 1-240, shift_he: the shift in words} or None (the engine does not send it yet)."""
    if not isinstance(x, dict):
        return None
    bh = x.get("business_hours")
    if not isinstance(bh, int) or isinstance(bh, bool) or not 1 <= bh <= 240:
        return None
    return {"business_hours": bh, "shift_he": str(x.get("shift_he") or "")[:80]}


def risk_counts(rows, has_sla):
    """Open tickets of customers in a risk segment, per segment code, and how many the ENGINE marks late (row `risk_late`). Without the engine's
    SLA (has_sla False) `late` is None everywhere: unknown, never 0. A ticket in two segments counts once in `open` / `late` and once under each
    of its codes. An unknown code is counted as "other" (an engine newer than this screen)."""
    out = {"open": 0, "late": 0 if has_sla else None, "by": {}}
    for r in rows or []:
        if not isinstance(r, dict) or r.get("status") not in OPEN_ST or not r.get("risk_prio"):
            continue
        late = (1 if r.get("risk_late") else 0) if has_sla else None
        out["open"] += 1
        if has_sla:
            out["late"] += late
        codes = [c.strip() for c in str(r.get("risk_segs") or "").split(",") if c.strip()]
        for c in dict.fromkeys((c if c in SEG_CODES else "other") for c in codes) or ["other"]:
            b = out["by"].setdefault(c, {"open": 0, "late": 0 if has_sla else None})
            b["open"] += 1
            if has_sla:
                b["late"] += late
    return out


# The model's segment names (dispute_dial/score.py label(): "cs never & funding credit") in spoken Hebrew. ONE copy: the board gets `label_he`
# from here and the Sunday report (tools/driver.py) prints it. An unknown part stays as it came.
_SEG_PART = [
    (r"cs never", "לא פנו לשירות"), (r"cs (.+)", r"פנייה לשירות: \1"), (r"funding credit", "כרטיס אשראי"), (r"funding debit", "כרטיס דביט"),
    (r"funding prepaid", "כרטיס נטען"), (r"card country IL", "כרטיס ישראלי"), (r"card country (\w+)", r"כרטיס מ-\1"),
    (r"country_card_vs_ship card:IL\|same", "כרטיס ישראלי"), (r"country_card_vs_ship card:(\w+)\|ship:(\w+)", r"כרטיס מ-\1, משלוח ל-\2"),
    (r"cust_orders 1", "הזמנה ראשונה של הלקוח"), (r"cust_orders 2", "הזמנה שנייה של הלקוח"), (r"cust_orders (\d+)\+?", r"הזמנה מס׳ \1 של הלקוח"),
    (r"charge # 1", "חיוב ראשון"), (r"charge # 2", "חיוב שני במנוי"), (r"charge # (\d+)\+?", r"חיוב מס׳ \1 במנוי"),
    (r"since_prev first_in_90d", "ראשונה ב-90 יום"), (r"amount (\d+)-(\d+)", r"סכום מ-\1 עד \2 ₪"), (r"units (\d+)", r"\1 יחידות"),
    (r"deliv_days unknown", "זמן משלוח לא ידוע"), (r"deliv_days (.+)", r"משלוח \1 ימים"), (r"network amex", "אמקס"), (r"network visa", "ויזה"),
    (r"network mastercard", "מאסטרקארד"), (r"issuer isracard", "ישראכרט"), (r"issuer israel_credit_cards", "כאל"), (r"issuer (.+)", r"מנפיק \1"),
    (r"plan (.+)", r"תוכנית \1"), (r"city (.+)", r"עיר \1"), (r'tag "(.+)"', r"תגית \1")]
_SEG_RE = [(re.compile("^" + a + "$"), b) for a, b in _SEG_PART]


def seg_label_he(label):
    parts = []
    for p in str(label or "").split(" & "):
        p = p.strip()
        for rx, rep in _SEG_RE:
            if rx.match(p):
                p = rx.sub(rep, p)
                break
        if p and p not in parts:
            parts.append(p)
    return " + ".join(parts)


def clean_top(top, n=TOP_N):
    """The model's top list (already ordered by share of harm minus share of orders). The same orders under two names (same n and k: e.g.
    "card country IL" and "country_card_vs_ship card:IL|same") are ONE segment - the shortest name is kept. Only rows with both shares."""
    keep = {}
    order = []
    for t in top or []:
        if not isinstance(t, dict):
            continue
        so, sh = _num(t.get("share_orders_pct")), _num(t.get("share_harm_pct"))
        lab = str(t.get("label") or "").strip()[:160]
        if so is None or sh is None or not lab:
            continue
        key = (t.get("n"), t.get("k"))
        row = {"label": lab, "label_he": seg_label_he(lab), "share_orders_pct": so, "share_harm_pct": sh, "n": _num(t.get("n")), "lift": _num(t.get("lift"))}
        if key not in keep:
            keep[key] = row
            order.append(key)
        elif len(lab) < len(keep[key]["label"]):
            keep[key] = row
    return [keep[k] for k in order][:n]
