"""Closed with NO reply, apart from "needed no answer" (Owner, 2026-12-03: "לסגור פניות בלי תשובה זה מאוד חמור").

Until today ONE bucket (`closed`) mixed a real customer question that was shut with nothing with noise the system filed as
needing no answer ("תודה"). The engine now splits them and sends the list behind the serious number.

⛔ The rule being pinned: on an engine that has NOT split them yet, `filed` is ABSENT (not 0) and `split` is False - so the
screen can refuse to paint `closed` red there, because the number still holds both and red would be a lie.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as D                                              # noqa: E402
import owners                                                      # noqa: E402

T0 = 1760000000
DAY = "2026-10-09"


def _b(total, email, wa):
    return {"total": total, "email": email, "whatsapp": wa}


SPLIT = {"closeHour": 17, "received": _b(9, 4, 5), "person": _b(4, 2, 2), "auto": _b(1, 0, 1),
         "closed": _b(2, 1, 1), "filed": _b(1, 1, 0), "unanswered": _b(1, 0, 1),
         "unansweredTickets": [{"id": "t9", "ch": "whatsapp", "at": "2026-10-09T13:00:00.000Z"}],
         "closedNoReplyTickets": [{"id": "t1", "ch": "email", "at": "2026-10-09T12:40:00.000Z", "by": "lyra"},
                                  {"id": "t2", "ch": "whatsapp", "at": "2026-10-09T12:50:00.000Z", "by": ""},
                                  {"id": "bad id!", "ch": "email", "at": "x", "by": "lyra"}]}
OLD = {k: v for k, v in SPLIT.items() if k not in ("filed", "closedNoReplyTickets")}


def test_the_two_buckets_are_separate_numbers_with_their_own_list():
    sv = D.service_hours({"serviceHours": SPLIT})
    assert sv["split"] is True
    assert (sv["closed"]["total"], sv["filed"]["total"]) == (2, 1)                 # the serious one and the legitimate one
    assert sv["closed"]["email"] == 1 and sv["closed"]["whatsapp"] == 1
    # the list behind the serious number: who had the ticket, and a malformed id never becomes a link
    assert sv["closed_tickets"] == [{"id": "t1", "ch": "email", "at": "2026-10-09T12:40:00.000Z", "by": "lyra"},
                                    {"id": "t2", "ch": "whatsapp", "at": "2026-10-09T12:50:00.000Z", "by": ""}]
    assert [t["id"] for t in sv["tickets"]] == ["t9"]                              # the "no answer" list is untouched


def test_an_older_engine_leaves_filed_absent_so_closed_is_never_painted_red():
    sv = D.service_hours({"serviceHours": OLD})
    assert sv is not None                                                          # the whole card must still work
    assert sv["split"] is False and sv["filed"] is None                            # absent, NOT zero
    assert sv["closed"]["total"] == 2 and sv["closed_tickets"] == []
    assert D.service_hours({"received": {"total": 1}}) is None                      # no serviceHours at all: as before


def test_an_owner_account_never_appears_as_the_person_who_held_the_ticket():
    """owners.py: an owner is in the brand total and is never a per-person row - including this list."""
    owners.configure(hidden="guy")
    sh = dict(SPLIT, closedNoReplyTickets=[{"id": "t1", "ch": "email", "at": "2026-10-09T12:40:00.000Z", "by": "guy"},
                                           {"id": "t2", "ch": "email", "at": "2026-10-09T12:41:00.000Z", "by": "lyra"}])
    tk = D.service_hours({"serviceHours": sh})["closed_tickets"]
    assert tk[0]["by"] == "" and tk[0]["id"] == "t1"                                 # the ticket is still listed, the name is gone
    assert tk[1]["by"] == "lyra"


def _build(tmp_path, per_brand):
    import test_dashboard as TD
    now = [T0 + 20 * 3600]
    log = TD.mklog(tmp_path, now)
    rows = {b: [{"id": "t1", "status": "done", "category": "shipping", "channel": "email", "created_at": TD.iso(T0 + 3600)}]
            for b in per_brand}
    ds = {b: {"data": {"received": {"total": 9}, "answered": {"total": 6}, "closedToday": {}, "awaitingNow": {"total": 2},
                       "serviceHours": sh}, "at": now[0]} for b, sh in per_brand.items()}
    return D.build(log, rows, [], sorted(per_brand), DAY, 1, now[0], ds)


def test_the_board_adds_both_buckets_and_names_the_brands_that_do_not_split(tmp_path):
    out = _build(tmp_path, {"rozela": SPLIT, "celesta": SPLIT})
    sv = out["service"]
    assert sv["total"] == {"received": 18, "person": 8, "auto": 2, "closed": 4, "filed": 2, "unanswered": 2}
    assert sv["split_missing"] == []
    # the status / category of a listed ticket is filled in from the live list, like the "no answer" list already was
    assert out["brands"]["rozela"]["service"]["closed_tickets"][0]["category"] == "shipping"

    mix = _build(tmp_path, {"rozela": SPLIT, "celesta": OLD})["service"]
    assert mix["split_missing"] == ["celesta"]                                       # said out loud on the card
    assert mix["total"]["filed"] == 1                                                # only the brand that knows is added
    assert mix["total"]["closed"] == 4                                               # both brands' closed still add up


def test_no_brand_splits_yet_so_the_key_is_absent_from_the_totals(tmp_path):
    """The screen keys the whole feature off "is `filed` there": absent = this deployment does not separate them yet."""
    sv = _build(tmp_path, {"rozela": OLD, "celesta": OLD})["service"]
    assert "filed" not in sv["total"]
    assert sv["total"]["closed"] == 4 and sv["split_missing"] == ["celesta", "rozela"]
    assert set(sv["total"]) == {"received", "person", "auto", "closed", "unanswered"}   # exactly the old shape


def test_the_screen_only_calls_it_serious_when_every_brand_splits():
    """The front-end rule, read off the built file: `serious` needs BOTH the filed key and an empty split_missing, and the
    red class is tied to `serious` - never to the raw number."""
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "app.js"), encoding="utf-8").read()
    blk = src[src.index("function serviceBlock("):]
    blk = blk[:blk.index("\n    function kpi(")]
    assert "const serious = hasFiled && !mixed.length;" in blk
    assert "const loud = k === 'unanswered' || (k === 'closed' && serious);" in blk
    assert "(k === 'closed' && o.split)" in blk                                      # the per-brand cell asks the same question
    assert "'data-test': 'service-closed-list'" in blk and "'data-test': 'service-filed-note'" in blk
    # the sentence that stops the number being misread sits next to it, not in a tooltip (the CS team, 2026-12-04)
    assert "'data-test': 'service-closed-note'" in blk and "L.sv_closed_note" in blk


def test_the_label_never_claims_the_customer_got_no_answer():
    """⛔ The wording defect the CS team caught: "נסגרו בלי תשובה" reads as "we never replied to this customer", and that is
    false - every one of those chats HAD our replies; what was left is the customer's LAST message before the close. The
    label must name the last message, in both languages, and the explanation must say the conversation was answered."""
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "app.js"), encoding="utf-8").read()
    i = src.index("sv_closed:")
    block = src[i - 4000:src.index("sv_all_ok", i) + 4000]
    assert "sv_closed: 'נסגרו בלי מענה להודעה האחרונה של הלקוח'" in src
    assert "sv_closed: 'Closed with no reply to the customer\\'s LAST message'" in src
    assert "sv_closed: 'נסגרו בלי תשובה'" not in src and "sv_closed: 'Closed with NO reply'" not in src
    for must in ("כן ענינו ללקוח", "ההודעה האחרונה", "The conversation WAS answered", "last message before the chat was closed"):
        assert must in src, must
    # and a close after a plain "thanks" is the OTHER row, which the filed label now says out loud
    assert 'sv_filed: \'לא דרשו מענה (כולל ״תודה״ בסוף)\'' in src
    # SAME defect class on the sibling counter: `unanswered` is keyed on the customer's LAST message too, so a bare
    # "בלי מענה" makes the identical false claim. Scanned the whole card; this was the only other one.
    assert "sv_unanswered: 'ההודעה האחרונה עוד בלי מענה'" in src and "sv_unanswered: 'בלי מענה'" not in src
    assert "sv_unanswered: 'Last message still unanswered'" in src and "sv_unanswered: 'No answer'" not in src
    assert block                                                      # the keys live in the service-hours dictionary
