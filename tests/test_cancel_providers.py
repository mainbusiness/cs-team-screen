"""Cancellations per provider (Owner, 2026-12-03, from the CS team call - the number Lihi reads).

The bug: apiCancelStats counted Kaching cancels only, so celesta and rozela - which run on Loop - showed 0 subscription
cancels EVERY day while the agents were cancelling all week. The engine now sends `subs_by_provider` per day; the board
has to carry it through cancel_norm (filtered like every other count) and add it up over the brands.

⛔ The rule being pinned: an engine that does not send the field shows NOTHING here. Three zeros would repeat the very
lie we are fixing, and a brand that does not know its split must be named, not silently added as 0.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as D                                              # noqa: E402
import owners                                                      # noqa: E402

DATES = ["2026-12-02", "2026-12-03"]


def _raw(days, kaching="ok"):
    return {"ok": True, "kaching": kaching, "days": days, "month": None, "prev_month": None,
            "sources": {"subs_by_provider": "אותו מספר (נציגים + בוט) מפולח לפי הספק"}}


def _day(date, team=2, bot=1, prov=("prov",)):
    row = {"date": date, "subs_team": team, "subs_team_by": {"lyra": team}, "subs_bot": bot,
           "subs_all_kaching": 1, "orders_cancelled": 0}
    if prov and prov[0] == "prov":
        row["subs_by_provider"] = {"kaching": 0, "loop": team + bot, "reign": 0}
    elif prov:
        row["subs_by_provider"] = prov[0]
    return row


def _view(per_brand, day="2026-12-03"):
    return D.cancel_view(per_brand, [{"username": "lyra", "display_name": "Lyra"}], DATES, day)


def test_the_provider_split_reaches_the_board_per_brand_and_in_total():
    """Loop cancels are finally visible: the brand row and the day's total both carry them."""
    n = D.cancel_norm(_raw([_day("2026-12-03", team=2, bot=1)]))
    assert n["days"]["2026-12-03"]["prov"] == {"kaching": 0, "loop": 3, "reign": 0}
    v = _view({"celesta": {"state": "ok", "data": n},
               "apexmen": {"state": "ok", "data": D.cancel_norm(_raw([{"date": "2026-12-03", "subs_team": 1, "subs_bot": 0,
                                                                      "subs_by_provider": {"kaching": 1, "loop": 0, "reign": 0},
                                                                      "subs_all_kaching": 1, "orders_cancelled": 0}]))}})
    assert v["brands"]["celesta"]["rows"]["2026-12-03"]["prov"] == {"kaching": 0, "loop": 3, "reign": 0}
    assert v["total"]["2026-12-03"]["prov"] == {"kaching": 1, "loop": 3, "reign": 0}
    assert v["total"]["2026-12-03"]["prov_missing"] == []
    assert v["providers"] == ["kaching", "loop", "reign"]
    assert "ספק" in v["sources"]["subs_by_provider"]                 # the engine's own Hebrew explanation reaches the card


def test_an_engine_without_the_field_shows_nothing_rather_than_three_zeros():
    n = D.cancel_norm(_raw([_day("2026-12-03", prov=None)]))
    assert n["days"]["2026-12-03"]["prov"] is None
    assert n["days"]["2026-12-03"]["subs_team"] == 2                  # every other number is unaffected
    v = _view({"celesta": {"state": "ok", "data": n}})
    assert v["brands"]["celesta"]["rows"]["2026-12-03"]["prov"] is None
    assert v["total"]["2026-12-03"]["prov"] is None and v["total"]["2026-12-03"]["prov_missing"] == []


def test_a_brand_that_does_not_know_its_split_is_named_not_counted_as_zero():
    known = D.cancel_norm(_raw([_day("2026-12-03", team=2, bot=1)]))
    old = D.cancel_norm(_raw([_day("2026-12-03", team=5, bot=0, prov=None)]))
    v = _view({"celesta": {"state": "ok", "data": known}, "rozela": {"state": "ok", "data": old}})
    t = v["total"]["2026-12-03"]
    assert t["prov"] == {"kaching": 0, "loop": 3, "reign": 0}         # only the brand that knows is added
    assert t["prov_missing"] == ["rozela"]                            # and the other one is named on the card
    assert t["subs_team"] == 7                                        # the plain totals still cover both


def test_junk_from_the_engine_is_dropped_exactly_like_every_other_count():
    for junk in (None, [], "3", {"kaching": "x", "loop": -1, "reign": True}, {}):
        assert D.cancel_norm(_raw([_day("2026-12-03", prov=(junk,))]))["days"]["2026-12-03"]["prov"] is None
    # one unreadable provider does not throw the other two away; the bad one stays unknown ("—"), never 0
    mixed = D.cancel_norm(_raw([_day("2026-12-03", prov=({"kaching": 2, "loop": "x", "reign": 1},))]))
    assert mixed["days"]["2026-12-03"]["prov"] == {"kaching": 2, "loop": None, "reign": 1}


def test_a_provider_unknown_to_any_brand_stays_unknown_in_the_total():
    a = D.cancel_norm(_raw([_day("2026-12-03", prov=({"kaching": 2, "loop": 1, "reign": 0},))]))
    b = D.cancel_norm(_raw([_day("2026-12-03", prov=({"kaching": 1, "loop": "x", "reign": 2},))]))
    t = _view({"celesta": {"state": "ok", "data": a}, "rozela": {"state": "ok", "data": b}})["total"]["2026-12-03"]
    assert t["prov"] == {"kaching": 3, "loop": None, "reign": 2}      # a guessed 1 would under-report Lihi's number


def test_a_test_account_is_dropped_from_the_number_AND_from_the_split():
    """Engine 2026-12-03 (second pass): `subs_prov_by` sums exactly to `subs_by_provider`, so the strip can drop the same
    accounts `subs_team` drops, by the same rule. If only one of the two were filtered the split would stop adding up to
    the number printed above it - which is the whole reason the split is on the card."""
    day = {"date": "2026-12-03", "subs_team": 5, "subs_team_by": {"lyra": 3, "qa-check": 2}, "subs_bot": 1,
           "subs_by_provider": {"kaching": 1, "loop": 4, "reign": 1},
           "subs_prov_by": {"lyra": {"loop": 3}, "qa-check": {"kaching": 1, "loop": 1}, "auto": {"reign": 1}},
           "subs_all_kaching": 1, "orders_cancelled": 0}
    r = D.cancel_norm(_raw([day]))["days"]["2026-12-03"]
    assert r["subs_team"] == 3 and r["test_excluded"] == 2            # the number: qa-check gone (as before)
    assert r["prov"] == {"kaching": 0, "loop": 3, "reign": 1}         # the split: the SAME two gone, in their own providers
    assert sum(r["prov"].values()) == r["subs_team"] + r["subs_bot"]  # and the two reconcile, which is the point
    assert r["by"] == {"lyra": 3}


def test_an_owner_account_stays_in_the_split_exactly_as_it_stays_in_the_number():
    """⛔ Deliberate asymmetry with the per-agent table: owners.py hides an owner from per-PERSON rows (cancel_view does
    that), never from a brand total. `subs_team` keeps it, so the split must keep it too or the two stop reconciling."""
    owners.configure(hidden="guy")
    day = {"date": "2026-12-03", "subs_team": 4, "subs_team_by": {"lyra": 3, "guy": 1}, "subs_bot": 0,
           "subs_by_provider": {"kaching": 1, "loop": 3, "reign": 0},
           "subs_prov_by": {"lyra": {"loop": 3}, "guy": {"kaching": 1}},
           "subs_all_kaching": 1, "orders_cancelled": 0}
    r = D.cancel_norm(_raw([day]))["days"]["2026-12-03"]
    assert r["subs_team"] == 4                                        # the owner's cancel is in the brand total
    assert r["prov"] == {"kaching": 1, "loop": 3, "reign": 0}         # and in the split, for the same reason
    assert sum(r["prov"].values()) == r["subs_team"] + r["subs_bot"]
    # the per-PERSON row is where the owner disappears, and that is cancel_view's job, not the split's
    v = _view({"celesta": {"state": "ok", "data": D.cancel_norm(_raw([day]))}})
    assert [a["user"] for a in v["agents"]] == ["lyra"]


def test_a_missing_or_broken_subs_prov_by_leaves_the_split_alone():
    """An engine that sends the split but not the per-user breakdown (or junk) must not silently lose counts."""
    base = {"date": "2026-12-03", "subs_team": 2, "subs_team_by": {"qa-check": 2}, "subs_bot": 0,
            "subs_by_provider": {"kaching": 2, "loop": 0, "reign": 0}, "subs_all_kaching": 2, "orders_cancelled": 0}
    for junk in (None, [], "x", {"qa-check": "nope"}, {"qa-check": {"kaching": -1}}):
        r = D.cancel_norm(_raw([dict(base, subs_prov_by=junk)]))["days"]["2026-12-03"]
        assert r["prov"] == {"kaching": 2, "loop": 0, "reign": 0}, junk
    r = D.cancel_norm(_raw([dict(base, subs_prov_by={"qa-check": {"kaching": 9}})]))["days"]["2026-12-03"]
    assert r["prov"]["kaching"] == 0                                  # never below zero, whatever the engine claims


def test_the_mock_engine_puts_the_loop_brands_on_loop():
    """The mock is the engine the browser tests run against: celesta / rozela must land on Loop, apexmen on Kaching."""
    import mock_engine
    m = mock_engine.MockEngines("k" * 40, latency_ms=0)
    args = {"from": "2026-12-01", "to": "2026-12-03"}
    claims = {"user": "admin1", "role": "admin"}
    for brand, provider in (("celesta", "loop"), ("rozela", "loop"), ("apexmen", "kaching")):
        days = m.apiCancelStats(brand, args, claims)["days"]
        rows = [d for d in days if sum(d["subs_by_provider"].values())]
        assert rows, brand
        for d in rows:
            assert sum(d["subs_by_provider"].values()) == d["subs_team"] + d["subs_bot"], (brand, d["date"])
            assert d["subs_by_provider"][provider] == max(d["subs_by_provider"].values()), (brand, d["date"])
            # the contract the screen's one filter rule depends on: the per-user split sums EXACTLY to the day's split
            per = {p: sum(u.get(p, 0) for u in d["subs_prov_by"].values()) for p in d["subs_by_provider"]}
            assert per == d["subs_by_provider"], (brand, d["date"], per, d["subs_by_provider"])


def test_checkout_champ_is_shown_only_for_a_brand_that_has_it_and_never_hides_the_others():   # Owner, 2026-12-28
    a = D.cancel_norm(_raw([_day("2026-12-28", prov=({"kaching": 0, "loop": 1, "reign": 0, "cc": 2},))]))
    b = D.cancel_norm(_raw([_day("2026-12-28", prov=({"kaching": 1, "loop": 1, "reign": 0},))]))
    v = D.cancel_view({"celesta": {"state": "ok", "data": a}, "rozela": {"state": "ok", "data": b}}, [], ["2026-12-28"], "2026-12-28")
    assert v["total"]["2026-12-28"]["prov"] == {"kaching": 1, "loop": 2, "reign": 0, "cc": 2}
    assert v["total"]["2026-12-28"]["prov_missing"] == [] and v["providers"] == ["kaching", "loop", "reign", "cc"]
    assert a["days"]["2026-12-28"]["prov"] == {"kaching": 0, "loop": 1, "reign": 0, "cc": 2}
    assert "cc" not in b["days"]["2026-12-28"]["prov"]
