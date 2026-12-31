"""Dispute dial on the managers' board (Owner, 2027-01-01): the pure counts (dial_board.py) and the one narrow engine channel (engine_proxy)."""
import time
from datetime import datetime, timezone

import pytest

import dial_board
import engine_proxy


def iso(h):
    return datetime.fromtimestamp(time.time() - h * 3600, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


ROWS = [{"id": "a", "status": "ready", "risk_prio": 1, "risk_segs": "seg_charge2,amex", "risk_late": 1, "waiting_since": iso(2)},   # late by the ENGINE
        {"id": "b", "status": "action", "risk_prio": 1, "risk_segs": "seg_kaching2", "waiting_since": iso(70)},                  # old, but the engine says on time
        {"id": "c", "status": "sent", "risk_prio": 1, "risk_segs": "amex", "risk_late": 1, "waiting_since": iso(90)},           # answered: not open
        {"id": "d", "status": "ready", "risk_late": 1, "waiting_since": iso(50)},                                               # not in a segment
        {"id": "e", "status": "delay", "risk_prio": 1, "risk_segs": "brand_new_code", "risk_late": 1, "created_at": iso(25)},
        "junk"]


def test_risk_counts_late_is_only_the_engines_flag_never_the_screens_clock():
    r = dial_board.risk_counts(ROWS, True)
    assert r["open"] == 3 and r["late"] == 2
    assert r["by"] == {"seg_charge2": {"open": 1, "late": 1}, "amex": {"open": 1, "late": 1}, "seg_kaching2": {"open": 1, "late": 0},
                       "other": {"open": 1, "late": 1}}
    assert not hasattr(dial_board, "SLA_H")             # no hours of its own (Guy: 3 BUSINESS hours on each brand's shift, the engine's clock)


def test_without_the_engines_sla_late_is_unknown_not_zero():
    r = dial_board.risk_counts(ROWS, False)
    assert r["open"] == 3 and r["late"] is None and all(v["late"] is None for v in r["by"].values())


def test_sla_is_read_from_the_engine_and_checked():
    assert dial_board.brief({"level": 2, "at": "2027-01-01", "sla": {"business_hours": 3, "shift_he": "א׳-ה׳ 09:00-23:00"}})["sla"] == {"business_hours": 3, "shift_he": "א׳-ה׳ 09:00-23:00"}
    for bad in (None, 3, {}, {"business_hours": 0}, {"business_hours": "3"}, {"business_hours": True}, {"business_hours": 999}):
        assert "sla" not in dial_board.brief({"level": 2, "at": "2027-01-01", "sla": bad}), bad


def test_segment_names_in_spoken_hebrew_one_copy_for_the_board_and_the_report():
    assert dial_board.seg_label_he("cs never & funding credit") == "לא פנו לשירות + כרטיס אשראי"
    assert dial_board.seg_label_he("country_card_vs_ship card:IL|same & card country IL") == "כרטיס ישראלי"      # the same words twice = once
    assert dial_board.seg_label_he("amount 200-300 & units 3") == "סכום מ-200 עד 300 ₪ + 3 יחידות"
    assert dial_board.seg_label_he("charge # 2") == "חיוב שני במנוי" and dial_board.seg_label_he("something new 7") == "something new 7"
    assert dial_board.clean_top([{"label": "cust_orders 2", "n": 1, "k": 1, "share_orders_pct": 31.6, "share_harm_pct": 63.2}])[0]["label_he"] == "הזמנה שנייה של הלקוח"


def test_the_sunday_report_lines_are_spoken_hebrew_with_the_engines_window():
    import os, sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
    import driver
    dd = {"ok": True, "level": 2, "name": "orange", "at": "2026-12-31T19:37:28Z", "orders": 15257, "disputes": 102, "fraud": 43, "total_pct": 0.67, "fraud_pct": 0.28,
          "window_days": 90, "w30": {"total_pct": 0.87, "fraud_pct": 0.25}, "trend_he": "עולה", "alarm": True,
          "top": [{"label": "cs never & funding credit", "n": 8144, "k": 76, "lift": 7.77, "share_orders_pct": 49.6, "share_harm_pct": 88.4},
                  {"label": "country_card_vs_ship card:IL|same & cs never", "n": 9061, "k": 78, "lift": 7.68, "share_orders_pct": 55.2, "share_harm_pct": 90.4},
                  {"label": "cs never & card country IL", "n": 9061, "k": 78, "lift": 7.68, "share_orders_pct": 55.2, "share_harm_pct": 90.4}]}
    text = "\n".join(driver._dial_lines(dd))
    assert "סיכון הכחשות: כתום (הקלה לכולם) · הכחשות 0.67% (102 מתוך 15257 הזמנות, 90 יום) · הונאה 0.28% (43)" in text, text
    assert "30 הימים האחרונים: הכחשות 0.87% · הונאה 0.25% · מגמה עולה" in text and "אזעקה מוקדמת" in text
    assert "איפה ההכחשות: לא פנו לשירות + כרטיס אשראי: 50% מההזמנות, 88% מההכחשות" in text
    assert text.count("איפה ההכחשות") == 2                                       # the same orders under two names = one line
    for bad in ("lift", "n=", "cs never", "funding", "→", "⇒", "←", "30 יום)"):
        assert bad not in text, bad
    assert "יום" not in driver._dial_lines(dict(dd, window_days=None))[0]          # no window from the engine: none is printed


def test_clean_top_merges_the_same_orders_under_two_names_and_keeps_the_order():
    top = [{"label": "cs never & funding credit", "n": 8144, "k": 76, "share_orders_pct": 49.6, "share_harm_pct": 88.4},
           {"label": "country_card_vs_ship card:IL|same & cs never", "n": 9061, "k": 78, "share_orders_pct": 55.2, "share_harm_pct": 90.4},
           {"label": "cs never & card country IL", "n": 9061, "k": 78, "share_orders_pct": 55.2, "share_harm_pct": 90.4},
           {"label": "no shares", "n": 5, "k": 1},
           {"label": "funding credit & cust_orders 2", "n": 2937, "k": 42, "share_orders_pct": 17.9, "share_harm_pct": 48.6},
           {"label": "amount 200-300 & units 3", "n": 1172, "k": 35, "share_orders_pct": 14.7, "share_harm_pct": 40.4}]
    got = dial_board.clean_top(top)
    assert [t["label"] for t in got] == ["cs never & funding credit", "cs never & card country IL", "funding credit & cust_orders 2"]
    assert dial_board.clean_top(None) == [] and dial_board.clean_top([None, "x"]) == []


def test_brief_takes_the_engine_level_and_refuses_anything_else():
    b = dial_board.brief({"level": 3, "name": "red", "total_pct": 0.87, "fraud_pct": 0.25, "at": "2026-12-31T19:14:21.000Z", "stale": False, "orders": 6773})
    assert b == {"level": 3, "total_pct": 0.87, "fraud_pct": 0.25, "at": "2026-12-31", "stale": False, "orders": 6773}
    for bad in (None, {}, {"level": 3}, {"level": 4, "at": "x"}, {"level": True, "at": "x"}, {"level": "3", "at": "x"}, {"ok": True, "skipped": "no_subscriptions"}):
        assert dial_board.brief(bad) is None, bad
    assert dial_board.brief({"level": 1, "at": "2027-01-01", "total_pct": float("nan")})["total_pct"] is None
    assert "window_days" not in b and "w30" not in b and "alarm" not in b                   # never a guessed window (apiBoot.dial carries none)


def test_brief_carries_the_third_pass_window_trend_and_alarm():
    b = dial_board.brief({"level": 2, "at": "2026-12-31T19:14:21.000Z", "total_pct": 0.669, "fraud_pct": 0.282, "window_days": 90,
                          "w30": {"total_pct": 0.871, "fraud_pct": 0.251, "orders": 6773}, "trend": "up", "trend_he": "עולה", "alarm": True})
    assert b["window_days"] == 90 and b["w30"] == {"total_pct": 0.871, "fraud_pct": 0.251} and b["trend"] == "up" and b["alarm"] is True
    junk = dial_board.brief({"level": 2, "at": "x", "window_days": "90", "w30": "x", "trend": "<b>", "alarm": 0})
    assert "window_days" not in junk and "w30" not in junk and "trend" not in junk and junk["alarm"] is False


def test_the_admin_job_is_server_only_and_only_dialboard():
    assert "apiAdminRun" not in engine_proxy.FN_TABLE                        # the browser can never name a job
    assert engine_proxy.INTERNAL_FNS["apiAdminRun"][0] == ("admin",)
    assert engine_proxy.clean_args("apiAdminRun", {"job": "dialBoard"}, engine_proxy.INTERNAL_FNS) == {"job": "dialBoard"}
    for bad in ({"job": "runAgent"}, {"job": "dialPut", "json": "{}"}, {"job": "dialBoard", "extra": 1}, {}, {"job": ["dialBoard"]}):
        with pytest.raises(engine_proxy.ProxyError):
            engine_proxy.clean_args("apiAdminRun", bad, engine_proxy.INTERNAL_FNS)
    assert engine_proxy.is_read("apiAdminRun", {"job": "dialBoard"}) and not engine_proxy.is_read("apiAdminRun", {"job": "runAgent"})
    admin = {"username": "guy", "roles": ["admin"], "brands": ["rozela"]}
    viewer = {"username": "v", "roles": ["viewer"], "brands": ["rozela"]}
    assert engine_proxy.authorize(admin, "rozela", "apiAdminRun", "he", internal=True) is None
    assert engine_proxy.authorize(admin, "rozela", "apiAdminRun", "he") is not None          # not from the browser route, even for an admin
    assert engine_proxy.authorize(viewer, "rozela", "apiAdminRun", "he", internal=True) is not None
