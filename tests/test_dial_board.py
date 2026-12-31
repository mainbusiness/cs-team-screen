"""Dispute dial on the managers' board (Owner, 2027-01-01): the pure counts (dial_board.py) and the one narrow engine channel (engine_proxy)."""
import time
from datetime import datetime, timezone

import pytest

import dial_board
import engine_proxy


def iso(h):
    return datetime.fromtimestamp(time.time() - h * 3600, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def test_risk_counts_open_only_late_past_the_engine_sla_and_per_segment():
    rows = [{"id": "a", "status": "ready", "risk_prio": 1, "risk_segs": "seg_charge2,amex", "waiting_since": iso(30)},
            {"id": "b", "status": "action", "risk_prio": 1, "risk_segs": "seg_kaching2", "waiting_since": iso(2)},
            {"id": "c", "status": "sent", "risk_prio": 1, "risk_segs": "amex", "waiting_since": iso(90)},      # answered: not open
            {"id": "d", "status": "ready", "waiting_since": iso(50)},                                          # not in a segment
            {"id": "e", "status": "delay", "risk_prio": 1, "risk_segs": "brand_new_code", "created_at": iso(25)},
            "junk"]
    r = dial_board.risk_counts(rows, time.time())
    assert r["open"] == 3 and r["late"] == 2
    assert r["by"] == {"seg_charge2": {"open": 1, "late": 1}, "amex": {"open": 1, "late": 1}, "seg_kaching2": {"open": 1, "late": 0},
                       "other": {"open": 1, "late": 1}}
    assert dial_board.SLA_H == 24                       # the engine's DD_SLA_HOURS: the weekly mail and the board count the same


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
    assert b == {"level": 3, "total_pct": 0.87, "fraud_pct": 0.25, "at": "2026-12-31", "stale": False, "orders": 6773, "window_days": 30}
    for bad in (None, {}, {"level": 3}, {"level": 4, "at": "x"}, {"level": True, "at": "x"}, {"level": "3", "at": "x"}, {"ok": True, "skipped": "no_subscriptions"}):
        assert dial_board.brief(bad) is None, bad
    assert dial_board.brief({"level": 1, "at": "2027-01-01", "total_pct": float("nan")})["total_pct"] is None
    assert b["window_days"] == 30 and "w30" not in b and "alarm" not in b                   # an engine before the third pass measured 30 days


def test_brief_carries_the_third_pass_window_trend_and_alarm():
    b = dial_board.brief({"level": 2, "at": "2026-12-31T19:14:21.000Z", "total_pct": 0.669, "fraud_pct": 0.282, "window_days": 90,
                          "w30": {"total_pct": 0.871, "fraud_pct": 0.251, "orders": 6773}, "trend": "up", "trend_he": "עולה", "alarm": True})
    assert b["window_days"] == 90 and b["w30"] == {"total_pct": 0.871, "fraud_pct": 0.251} and b["trend"] == "up" and b["alarm"] is True
    junk = dial_board.brief({"level": 2, "at": "x", "window_days": "90", "w30": "x", "trend": "<b>", "alarm": 0})
    assert junk["window_days"] == 30 and "w30" not in junk and "trend" not in junk and junk["alarm"] is False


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
