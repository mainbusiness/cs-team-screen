"""DISPUTE DIAL on the managers' board (Owner, 2027-01-01: "שזה גם יופיע לי בלוח מנהלים"). Pure functions, no I/O - dashboard.py
serves GET /api/dash/dial from them.

Sources (all read-only; the engine's scoring is never recomputed here):
  - level + ratios: the brand's cached apiBoot `dial` (engine ddBrief_), or the fresher admin job dialBoard (engine ddBoard_) when an admin asked;
  - top risk segments: dialBoard `top` (monthly model, dispute_dial/score.py) - shown to admins only;
  - segment leniency now: the cached list rows' risk_prio / risk_segs (engine Api.gs, DisputeDial.gs ddPrioOf_), open tickets only, and how many
    waited past the engine's own DD_SLA_HOURS (the weekly "not answered in time" mail counts the same way)."""
from datetime import datetime

OPEN_ST = ("ready", "action", "health", "delay")
SLA_H = 24                      # engine DisputeDial.gs DD_SLA_HOURS
TOP_N = 3                       # rule 32: a data screen = one level; the rest of the model lives in the weekly report
SEG_CODES = ("amex", "cal", "segment", "dispute_words", "not_ordered", "charge2", "seg_charge2", "seg_isracard_c2", "seg_kaching2")


def _ts(v):
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() if v else None
    except ValueError:
        return None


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
    return o


def risk_counts(rows, now):
    """Open tickets of customers in a risk segment, per segment code, and how many have waited longer than SLA_H. A ticket in two segments counts
    once in `open` / `late` and once under each of its codes. An unknown code is counted as "other" (an engine newer than this screen)."""
    out = {"open": 0, "late": 0, "by": {}}
    for r in rows or []:
        if not isinstance(r, dict) or r.get("status") not in OPEN_ST or not r.get("risk_prio"):
            continue
        w = _ts(r.get("waiting_since")) or _ts(r.get("created_at"))
        late = 1 if (w is not None and now - w > SLA_H * 3600) else 0
        out["open"] += 1
        out["late"] += late
        codes = [c.strip() for c in str(r.get("risk_segs") or "").split(",") if c.strip()]
        for c in dict.fromkeys((c if c in SEG_CODES else "other") for c in codes) or ["other"]:
            b = out["by"].setdefault(c, {"open": 0, "late": 0})
            b["open"] += 1
            b["late"] += late
    return out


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
        row = {"label": lab, "share_orders_pct": so, "share_harm_pct": sh, "n": _num(t.get("n")), "lift": _num(t.get("lift"))}
        if key not in keep:
            keep[key] = row
            order.append(key)
        elif len(lab) < len(keep[key]["label"]):
            keep[key] = row
    return [keep[k] for k in order][:n]
