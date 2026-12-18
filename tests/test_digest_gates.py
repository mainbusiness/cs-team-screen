"""Gates of the end-of-day team message (brief 2026-12-17_B). The failing cases first: each is a way the 04.12 false scolding could repeat."""
from datetime import date

import pytest

import digest_gates as G

DAY = date(2026, 12, 17)                     # a Thursday
S = G.schedule(DAY)
NOW = S["run_at"]


def iso(h, m, day=DAY):
    return "%sT%02d:%02d:00+02:00" % (day.isoformat(), h, m)


def ticket(status="ready", **kw):
    t = {"id": "w1abcdefghijklmnop", "status": status, "channel": "whatsapp", "name": "Dana Levi", "phone": "+972501234821",
         "handled_at": "", "handled_by": "", "wa_send": "", "wa_sig": ""}
    t.update(kw)
    return t


def conv(*msgs, **kw):
    ex = {"conversation": [dict(sig="s%d" % i, who=w, at=a, text=x) for i, (w, a, x) in enumerate(msgs)]}
    ex.update(kw)
    return ex


def V(t, ex):
    return G.verify(t, ex, S["window_lo"], S["cutoff"], NOW)


# ---------------------------------------------------------------- the brief's mandatory failing cases

def test_answered_directly_in_dondy_is_not_scolded():
    """A person answered in Dondy by hand (the reply is in the conversation, author human, no screen send) -> no scolding."""
    ex = conv(("customer", iso(11, 40), "מתי זה מגיע?"), ("us", iso(12, 5), "מחר בבוקר"))
    ex["conversation"][1].update(author="human", by="")            # Dondy by hand: no screen author
    item, why = V(ticket("done"), ex)
    assert item is None and why == "answered_in_conversation"


def test_thanks_as_last_message_is_not_scolded():
    for last in ("תודה", "תודה רבה!", "👍", "🙏🙏", "אוקי סבבה", "thanks!", "ok"):
        item, why = V(ticket("done"), conv(("us", iso(10, 0), "שלחנו"), ("customer", iso(11, 0), last)))
        assert item is None and why == "no_reply_needed", last


def test_screen_reply_whose_echo_is_missing_is_not_scolded():
    """The real 17.12 rozela row w1xberzt0y0h2akgy1zcjqm: mark sent at 10:46 (wa_sig = the customer's message, sent:vps-rozela),
    the chat closed at 10:48, the stored conversation still ends on the customer. The engine's dayStats listed it as closed with no reply."""
    ex = conv(("us", iso(9, 0), "בדרך"), ("customer", iso(11, 14), "אז מתי זה קורה כי המשלוח לוקח חודש"),
              dondy_close={"state": "closed", "rid": "close-x", "at": iso(12, 48), "claimer": "vps-rozela"})
    t = ticket("done", wa_sig="s1", wa_send="sent:vps-rozela", handled_by="mark", handled_at=iso(12, 46))
    item, why = V(t, ex)
    assert item is None and why == "answered_by_screen_send"


def test_agent_answered_but_the_send_failed_is_not_the_agents_fault():
    """Real 17.12 rozela row (…2mph38): the agent answered, wa_send = failed:vps-rozela. A system problem, not a scolding."""
    t = ticket("done", wa_sig="s0", wa_send="failed:vps-rozela", handled_by="mark", handled_at=iso(9, 22))
    item, why = V(t, conv(("customer", iso(9, 5), "אני רוצה החזר"), dondy_close={"rid": "c", "at": iso(9, 23)}))
    assert item is None and why == "screen_send_failed"


def test_message_after_the_cutoff_is_not_counted():
    item, why = V(ticket(), conv(("customer", iso(16, 31), "איפה ההזמנה שלי?")))
    assert item is None and why == "outside_window"


def test_friday_cutoff_is_1230():
    fri = G.schedule(date(2026, 12, 18))
    assert G.il(fri["cutoff"]).strftime("%H:%M") == "12:30" and G.il(fri["run_at"]).strftime("%H:%M") == "13:05"
    assert G.schedule(date(2026, 12, 19)) is None                 # Saturday: no run
    sun = G.schedule(date(2026, 12, 20))
    assert G.il(sun["window_lo"]).strftime("%a %H:%M") == "Fri 12:30"   # Sunday picks up what came in after Friday's cutoff


def test_closed_in_dondy_by_hand_is_dropped_not_scolded():
    item, why = V(ticket("done"), conv(("customer", iso(11, 0), "תבטל לי את המנוי")))
    assert item is None and why == "closed_in_dondy_unverifiable"


def test_bot_still_holding_the_chat_is_not_scolded():
    item, why = V(ticket(), conv(("customer", iso(11, 0), "מתי זה מגיע?"), dondy={"assignee": "bot", "status": "open"}))
    assert item is None and why == "bot_handling"


def test_queued_reply_is_not_scolded():
    item, why = V(ticket("wa_queued", handled_at=iso(11, 5)), conv(("customer", iso(11, 0), "מתי זה מגיע?")))
    assert item is None


def test_photo_or_sticker_only_is_not_judged():
    item, why = V(ticket(), conv(("customer", iso(11, 0), "")))
    assert item is None and why == "no_reply_needed"


# ---------------------------------------------------------------- the real cases that DO go through

def test_open_unanswered_question_is_an_item():
    item, why = V(ticket(), conv(("us", iso(9, 0), "היי"), ("customer", iso(11, 40), "מתי זה מגיע?")))
    assert why is None and item["kind"] == "open"


def test_closed_by_screen_on_a_real_question_is_an_item():
    ex = conv(("customer", iso(11, 0), "איפו כותבים ביטול מנוי"), dondy_close={"rid": "close-1", "at": iso(11, 30), "claimer": "vps-rozela"},
              _snapshotAt=iso(11, 30))
    item, why = V(ticket("done", handled_by="paula", handled_at=iso(11, 30)), ex)
    assert why is None and item["kind"] == "closed"


def test_snapshot_older_than_the_close_is_dropped():
    ex = conv(("customer", iso(11, 0), "יש לכם טלפון?"), dondy_close={"rid": "close-1", "at": iso(11, 30)}, _snapshotAt=iso(11, 1))
    item, why = V(ticket("done", handled_at=iso(11, 30)), ex)
    assert item is None and why == "snapshot_older_than_close"


# ---------------------------------------------------------------- promises

def test_promise_not_kept_is_an_item_for_its_author():
    ex = conv(("customer", iso(10, 0, date(2026, 12, 16)), "איפה ההחזר?"),
              ("us", iso(11, 0, date(2026, 12, 16)), "אני בודקת ואחזור אלייך"))
    ex["conversation"][1].update(by="paula", byKind="agent")
    item, why = G.verify_promise(ticket("sent"), ex, NOW)
    assert why is None and item["by"] == "paula"


def test_promise_kept_or_recent_is_not_an_item():
    ex = conv(("us", iso(15, 0), "אני בודקת ואחזור אלייך"))
    ex["conversation"][0].update(by="paula", byKind="agent")
    assert G.verify_promise(ticket("sent"), ex, NOW)[1] == "too_recent"
    ex = conv(("us", iso(9, 0, date(2026, 12, 15)), "אני בודקת ואחזור אלייך"), ("us", iso(9, 0, date(2026, 12, 16)), "ההחזר בוצע"))
    assert G.verify_promise(ticket("sent"), ex, NOW)[1] == "no_promise"


# ---------------------------------------------------------------- fairness + attribution

USERS = [{"username": "mark", "roles": ["agent"], "brands": ["rozela", "selera"]},
         {"username": "lyra", "roles": ["agent"], "brands": ["rozela", "velora"], "view_brands": ["celesta"]},
         {"username": "paula", "roles": ["agent"], "brands": ["celesta"]},
         {"username": "amit", "roles": ["agent"], "brands": ["celesta"]}]


def ev(u, k, b, t, h, m):
    return {"u": u, "k": k, "b": b, "t": t, "ts": G.parse_ts(iso(h, m))}


def test_on_shift_needs_presence_and_uses_working_brands_only():
    sh = G.on_shift(USERS, [ev("mark", "open", "rozela", "t1", 9, 0)], [{"u": "lyra", "m": 1}])
    assert sh == {"mark": {"rozela", "selera"}, "lyra": {"rozela", "velora"}}
    assert not G.fair("lyra", "celesta", sh)                       # a view-only brand is never hers to answer
    # the shape ActivityLog.presence(day) really returns: {user: set(minutes)}
    assert G.on_shift(USERS, [], {"paula": {540, 541}, "amit": set()}) == {"paula": {"celesta"}}


def test_opened_and_left_is_personal_last_opener():
    sh = {"mark": {"rozela"}, "lyra": {"rozela"}}
    item = {"kind": "open", "at": G.parse_ts(iso(11, 0))}
    evs = [ev("mark", "open", "rozela", "t1", 11, 5), ev("lyra", "open", "rozela", "t1", 12, 0), ev("mark", "open", "rozela", "t2", 13, 0)]
    assert G.attribute(item, "rozela", "t1", evs, sh) == {"mode": "personal", "agents": ["lyra"]}


def test_opened_before_the_message_does_not_count():
    sh = {"mark": {"rozela"}, "lyra": {"rozela"}}
    item = {"kind": "open", "at": G.parse_ts(iso(11, 0))}
    evs = [ev("mark", "open", "rozela", "t1", 10, 0)]
    assert G.attribute(item, "rozela", "t1", evs, sh) == {"mode": "shared", "agents": ["lyra", "mark"]}


def test_nobody_opened_is_shared_by_the_brand_on_shift():
    sh = {"mark": {"rozela"}, "lyra": {"rozela"}, "paula": {"celesta"}}
    item = {"kind": "open", "at": G.parse_ts(iso(11, 0))}
    assert G.attribute(item, "rozela", "t1", [], sh) == {"mode": "shared", "agents": ["lyra", "mark"]}


def test_closed_goes_to_the_closer_and_only_if_on_shift():
    item = {"kind": "closed", "at": G.parse_ts(iso(11, 0))}
    evs = [ev("paula", "close", "celesta", "t9", 11, 30)]
    assert G.attribute(item, "celesta", "t9", evs, {"paula": {"celesta"}}) == {"mode": "personal", "agents": ["paula"]}
    assert G.attribute(item, "celesta", "t9", evs, {"amit": {"celesta"}})["mode"] is None


# ---------------------------------------------------------------- text gate

CITED = [{"first": "Dana", "last4": "4821"}, {"first": "Yossi", "last4": "1190"}]
GOOD = ("Hey Mark, quick one before you log off. 2 Rozela chats were left with no reply today: Dana (…4821) and Yossi (…1190).\n"
        "Please answer both first thing tomorrow. On the good side, you saved 2 subscriptions today, nice work 👏")


def test_text_gate_accepts_a_good_message():
    assert G.check_text(GOOD, "en", CITED) == []


@pytest.mark.parametrize("bad,problem", [
    (GOOD.replace("Yossi (…1190)", "Yossi (…1190) and Rina (…7733)"), "unverified_chat:7733"),
    (GOOD.replace(" and Yossi (…1190)", ""), "missing_chat:1190"),
    (GOOD.replace("Dana", "the customer"), "missing_name:4821"),
    (GOOD.replace(", nice", " — nice"), "dash"),
    (GOOD + " ticket w1xberzt0y0h2akgy1zcjqm", "internal_id"),
    ("1. Dana (…4821)\n2. Yossi (…1190)", "list"),
    ("\n".join(["Dana …4821 Yossi …1190"] + ["line"] * 6), "too_long"),
])
def test_text_gate_refuses(bad, problem):
    assert any(p.startswith(problem) for p in G.check_text(bad, "en", CITED))


def test_text_gate_language_by_desk():
    he = "פאולה היי, לפני שאת סוגרת: בסלסטה נשארו 2 שיחות בלי מענה, Dana …4821 ו-Yossi …1190. מחר בבוקר זה הדבר הראשון."
    assert G.check_text(he, "he", CITED) == []
    assert "language" in G.check_text(he, "en", CITED)


def test_last4():
    assert G.last4("+972-50-123-4821") == "4821" and G.last4("") == "" and G.last4("12") == ""


# ---------------------------------------------------------------- the owner's correction 2026-12-18 (failing cases first)

def test_message_language_is_guys_fact_not_the_screen_ui_language():
    """Mark's SCREEN is Hebrew, he reads only English (Guy: 'רק עמית הוא בעברית')."""
    assert G.msg_lang("mark") == "en" and G.msg_lang("paula") == "en" and G.msg_lang("cris") == "en"
    assert G.msg_lang("amit") == "he"


TEAM = {"per_hour": 22.0, "aht_s": 40.0, "untouched_pct": 55, "sends": 150, "active_h": 7.0}


def test_39_replies_is_not_praise_it_is_low_output():
    """17.12 live: Amit got 'יפה מאוד 👏' for 39 replies while the team median is ~22/h."""
    probs, good = G.verdicts(pace=True, m={"sends": 39, "active_h": 3.8, "per_hour": 10.3}, team=TEAM)
    assert probs == ["low_output"] and good == []


def test_high_volume_of_untouched_drafts_is_clicking_not_praise():
    """the owner's suspicion about 423 replies: when the numbers show the drafts went out unread, it is a problem, never praise."""
    probs, good = G.verdicts(pace=True, m={"sends": 423, "active_h": 8, "per_hour": 53, "untouched_pct": 92, "aht_s": 9, "handled": 380}, team=TEAM)
    assert "sends_drafts_unread" in probs and "too_fast_to_read" in probs and good == []


def test_high_volume_that_was_read_and_edited_is_earned_praise():
    probs, good = G.verdicts(pace=True, m={"sends": 300, "active_h": 8, "per_hour": 37.5, "untouched_pct": 40, "aht_s": 35, "handled": 250}, team=TEAM)
    assert probs == [] and good == ["high_output"]


def test_average_work_gets_no_praise_at_all():
    assert G.verdicts(pace=True, m={"sends": 150, "active_h": 7, "per_hour": 21.4, "untouched_pct": 50, "aht_s": 42, "handled": 140}, team=TEAM) == ([], [])


def test_low_quality_score_blocks_praise():
    probs, good = G.verdicts(pace=True, m={"active_h": 8, "per_hour": 40, "quality_avg": 3.0, "quality_n": 3}, team=TEAM)
    assert probs == ["low_quality"] and good == []


def test_a_short_shift_is_not_judged_on_rate():
    assert G.verdicts(pace=True, m={"sends": 3, "active_h": 0.4, "per_hour": None}, team=TEAM) == ([], [])


def _ev(u, h, m, k="send", day="2026-12-17"):
    return {"u": u, "k": k, "ts": G.parse_ts("%sT%02d:%02d:00+02:00" % (day, h, m))}


def test_cris_night_shift_is_an_evening_shift_and_lihi_staying_late_is_not():
    cut, end = G.parse_ts("2026-12-17T16:30:00+02:00"), G.parse_ts("2026-12-18T00:00:00+02:00")
    ev = [_ev("cris", 17, 48 + i) for i in range(10)] + [_ev("agent-two", 9, i) for i in range(20)] + [_ev("agent-two", 21, i) for i in range(6)]
    assert G.evening_agents(ev, cut, end) == {"cris"}


def test_team_baseline_ignores_agent_days_under_an_hour():
    b = G.team_baseline([{"active_h": 8, "per_hour": 20}, {"active_h": 6, "per_hour": 30}, {"active_h": 0.3, "per_hour": 200}])
    assert b["per_hour"] == 25 and b["n"] == 2


def test_pace_never_judges_anyone_until_proven():
    # 2026-12-18: replies/hour and open-to-send seconds are not proven -> no verdict, no praise, not in the packet
    assert G.PACE_PROVEN is False
    assert G.verdicts({"sends": 39, "active_h": 3.8, "per_hour": 10.3, "aht_s": 2, "handled": 300}, TEAM) == ([], [])
    probs, _ = G.verdicts({"active_h": 3, "per_hour": 10, "untouched_pct": 92}, TEAM)
    assert probs == ["sends_drafts_unread"]
    import digest as D
    nums = D.numbers_for({"sends": 39, "per_hour": 10.3, "aht_s": 9, "untouched_pct": 50, "quality_avg": None, "quality_n": 0, "active_h": 3}, TEAM)
    assert not any("hour" in k or "second" in k for k in nums)
