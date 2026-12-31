"""Owner, 2026-12-31 (phase 2): what the service manager's daily message says about answers that need fixing, and who may see a finding's who / why."""
import review

ITEMS = {"rozela": [
    {"id": "t1", "name": "עמוס", "medical": True, "head": "לקוח סוכרתי דיווח על ירידות סוכר אחרי שימוש", "money": "ההחזר נפתח", "missing": ["להפסיק לקחת את המוצר", "לפנות לרופא"], "ready": True, "since": "2026-12-31T10:00:00Z"},
    {"id": "t2", "name": "דני", "medical": False, "head": "מחכה למענה", "money": "", "missing": ["לענות ללקוח"], "ready": False, "since": "2026-12-30T10:00:00Z"}],
    "celesta": [{"id": "t3", "name": "", "medical": True, "head": "סכנת חיים, דחוף!", "money": "אין החזר בשופיפיי", "missing": ["לבטל את המנוי"], "ready": True, "since": "2026-12-29T10:00:00Z"}]}


def test_nothing_open_says_nothing():
    assert review.block({}) == ("", 0)
    assert review.block({"rozela": []}) == ("", 0)


def test_health_first_calm_short_and_in_the_house_style():
    text, n = review.block(ITEMS)
    lines = text.split("\n")
    assert n == 3 and lines[0].startswith("ליהי,")
    assert lines[1].startswith("1. לקוח, סלסטה:"), "the oldest medical one first"
    assert lines[2] == "2. עמוס, רוזלה: לקוח סוכרתי דיווח על ירידות סוכר אחרי שימוש. ההחזר נפתח. חסר: להפסיק לקחת את המוצר ולפנות לרופא. יש תשובה מוכנה בפנייה."
    assert lines[3].startswith("3. דני, רוזלה:")


def test_no_alarm_words_anywhere_even_when_the_summary_has_them():
    text, _ = review.block(ITEMS)
    assert not review.ALARM_RE.search(text), text
    assert "פנייה על תסמינים אחרי שימוש במוצר" in text, "an alarming summary is replaced by a plain one"


def test_at_most_a_few_lines_and_a_count_of_the_rest():
    many = {"rozela": [dict(ITEMS["rozela"][0], id="t%d" % i, since="2026-12-%02dT10:00:00Z" % (i + 1)) for i in range(7)]}
    text, n = review.block(many)
    assert n == 7 and len(text.split("\n")) == 1 + review.MAX_LINES + 1
    assert "ועוד 4" in text.split("\n")[-1]


def test_the_message_carries_no_phone_email_or_internal_id():
    text, _ = review.block(ITEMS)
    assert "@" not in text and "t1" not in text and "t2" not in text and "t3" not in text


def test_an_unreadable_brand_never_holds_the_message_back():
    def engine(b, fn, a):
        if b == "celesta":
            raise RuntimeError("down")
        return {"ok": True, "items": ITEMS["rozela"]}
    text, n = review.collect(engine, ["rozela", "celesta"])
    assert n == 2 and "עמוס" in text


def test_who_and_why_of_a_finding_go_to_the_service_manager_only():
    ex = {"review": [{"k": "refund_claim", "todo": "x", "fix": "y"}], "review_lead": [{"k": "refund_claim", "why": "z", "cause": "agent"}], "orders": []}
    agent = review.scrub_extras(ex, False)
    assert "review_lead" not in agent and agent["review"] == ex["review"] and "review_lead" in ex, "the original is untouched"
    assert review.scrub_extras(ex, True) is ex
    assert review.scrub_extras({"orders": []}, False) == {"orders": []}


def test_the_mac_routine_may_reach_the_escalation_route_without_a_session():
    import digest
    assert digest.MACHINE_PATH_RE.match("/api/digest/review-escalations")
    assert not digest.MACHINE_PATH_RE.match("/api/digest/review-escalations/x")


def test_a_cut_summary_does_not_end_in_dots_before_the_full_stop():
    it = dict(ITEMS["rozela"][0], head="לקוח " + "מילה " * 40)
    text, _ = review.block({"rozela": [it]})
    assert "…." not in text and "..." not in text
