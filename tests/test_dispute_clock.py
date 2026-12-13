"""CS manager request #6 (Agent Two, 2026-12-13): the managers' board marks the open tickets past the 72 hours since the customer mentioned a dispute / the credit
card company (engine row field dispute_at). sla.disputes() / sla.build()["disputes"]: ids, brands and times only."""
import json
from datetime import datetime

import sla

TZ = sla.TZ


def iso(t):
    return datetime.fromtimestamp(t, sla.ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def row(i, st="action", disp=None, ch="email"):
    r = {"id": i, "status": st, "channel": ch, "name": "SECRET NAME", "summary": "SECRET TEXT", "email": "x@y.z", "waiting_since": iso(NOW - 3600)}
    if disp is not None:
        r["dispute_at"] = iso(disp)
    return r


NOW = datetime(2026, 12, 13, 12, tzinfo=TZ).timestamp()
H = 3600


def test_overdue_is_open_and_past_72_hours_the_latest_first_closed_ones_never_count():
    rows = {"rozela": [row("a", disp=NOW - 80 * H), row("b", disp=NOW - 10 * H), row("c", "done", disp=NOW - 100 * H), row("d"), row("e", "sent", disp=NOW - 90 * H)],
            "celesta": [row("f", "ready", disp=NOW - 150 * H, ch="whatsapp"), row("g", "health", disp=NOW - 72 * H)]}
    dz = sla.disputes(rows, NOW)
    assert dz["hours"] == 72 and dz["open"] == 4 and dz["overdue_n"] == 3
    assert [(a["id"], a["brand"], a["ch"]) for a in dz["overdue"]] == [("f", "celesta", "whatsapp"), ("a", "rozela", "email"), ("g", "celesta", "email")]
    assert dz["overdue"][0]["over_h"] == 78.0 and dz["overdue"][2]["over_h"] == 0.0
    out = sla.build(rows, NOW, sla.config({}))
    assert out["disputes"] == dz
    blob = json.dumps(out)
    for secret in ("SECRET NAME", "SECRET TEXT", "x@y.z"):
        assert secret not in blob


def test_a_bad_or_missing_dispute_at_is_ignored_and_the_list_is_capped():
    rows = {"rozela": [dict(row("x"), dispute_at="not a date"), row("y")] + [row("o%d" % i, disp=NOW - (73 + i) * H) for i in range(sla.ALERT_MAX + 3)]}
    dz = sla.disputes(rows, NOW)
    assert dz["open"] == sla.ALERT_MAX + 3 and dz["overdue_n"] == sla.ALERT_MAX + 3
    assert len(dz["overdue"]) == sla.ALERT_MAX and dz["overdue_more"] == 3
