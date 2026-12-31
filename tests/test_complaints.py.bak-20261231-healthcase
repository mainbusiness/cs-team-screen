"""complaints.py + the Mac sender's part (Owner, 2026-12-28): the service manager gets every open Shopify complaint, every few days, as one readable message."""
import importlib.util
import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import complaints as C
from test_digest_flow import env, post  # noqa: F401

TZ = ZoneInfo("Asia/Jerusalem")
NOW = datetime(2026, 12, 29, 9, 0, tzinfo=TZ)
ROWS = {"celesta": [{"id": "t3", "name": "Elena", "status": "done", "shopify_complaint": "2026-12-13T10:00:00Z", "shopify_case": "open", "summary": "קיבלה מוצר שגוי.",
                     "handled_by": "paula", "handled_at": "2026-12-28T10:00:00Z", "email": "e@x.com"},
                    {"id": "t4", "name": "סגור", "status": "done", "shopify_complaint": "2026-12-01T10:00:00Z", "shopify_case": "done"}],
        "rozela": [{"id": "t1", "name": "דן לוי", "status": "action", "shopify_complaint": "2026-12-19T10:00:00Z", "shopify_case": "open", "summary": "לא הגיע.",
                    "waiting_since": "2026-12-26T10:00:00Z", "phone": "+972501234567"}, {"id": "t2", "name": "רגיל", "status": "ready"}]}
NAMES = {"paula": "פאולה"}


def test_the_message_is_ordered_by_brand_and_says_where_each_case_stands():
    text, n = C.reminder(ROWS, NAMES, NOW.timestamp())
    assert n == 2 and text.startswith("ליהי, 2 לקוחות התלוננו עלינו לשופיפיי והטיפול בהם עדיין פתוח.")
    assert text.index("רוזלה:") < text.index("1. דן לוי, תלונה מ-19.12") < text.index("סלסטה:") < text.index("2. Elena, תלונה מ-13.12")
    assert "מחכה לתשובה שלנו, הודעה אחרונה מהלקוח לפני 3 ימים" in text and "טופל לאחרונה אתמול (פאולה)" in text
    for bad in ("סגור,", "רגיל", "0501234567", "972", "e@x.com", "t1", "*", "None"):
        assert bad not in text, bad
    one, n1 = C.reminder({"rozela": ROWS["rozela"]}, NAMES, NOW.timestamp())
    assert n1 == 1 and one.startswith("ליהי, לקוח אחד התלונן עלינו לשופיפיי ועדיין לא נסגר")
    nameless = dict(ROWS["celesta"][0], name="", order_no="#1506")
    assert "1. ללא שם (הזמנה #1506), תלונה מ-13.12" in C.reminder({"celesta": [nameless]}, NAMES, NOW.timestamp())[0]
    assert C.reminder({"rozela": [ROWS["rozela"][1]]}, NAMES, NOW.timestamp()) == ("", 0)


def test_a_brand_that_cannot_be_read_is_never_silently_left_out():
    eng = lambda b, fn, a: {"ok": True, "tickets": ROWS["rozela"]} if b == "rozela" else {"ok": False}      # noqa: E731
    assert C.collect(eng, ["celesta", "rozela"], [], NOW.timestamp())["ok"] is False
    out = C.collect(eng, ["celesta", "rozela"], [], NOW.timestamp(), partial=True)
    assert out["count"] == 1 and "לא הצלחתי לקרוא היום את: סלסטה" in out["text"]


def test_the_route_needs_the_token(env, monkeypatch):  # noqa: F811
    import digest
    monkeypatch.setattr(digest.Builder, "engine", lambda self, b, fn, a: {"ok": True, "tickets": ROWS.get(b, [])})
    c = env[0].test_client()
    assert c.post("/api/digest/complaints", json={}).status_code == 403
    assert post(c, "/api/digest/complaints", {})["count"] == 2


def _sender(tmp_path, monkeypatch):
    monkeypatch.setenv("CS_DIGEST_HOME", str(tmp_path))
    p = os.path.join(os.path.dirname(__file__), "..", "..", "digest_sender", "sender.py")
    spec = importlib.util.spec_from_file_location("cs_sender", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_the_sender_every_three_days_once_a_day_never_on_shabbat(tmp_path, monkeypatch):
    if not os.path.exists(os.path.join(os.path.dirname(__file__), "..", "..", "digest_sender", "sender.py")):
        import pytest
        pytest.skip("the Mac sender is not part of the screen repo")
    m = _sender(tmp_path, monkeypatch)
    sent, reply = [], {"ok": True, "text": "x", "count": 2}
    monkeypatch.setattr(m, "post", lambda cfg, path, body, tok: dict(reply))
    monkeypatch.setattr(m, "send_one", lambda phone, text: (sent.append(phone), ("delivered", "p.png"))[1])
    cfg, led = {"phones": {"lihi": "972500000000"}}, {}
    at = lambda d, h=9: datetime(2026, 12, d, h, 5, tzinfo=TZ)      # noqa: E731
    m.complaints(cfg, "t", led, at(26, 12))                        # Saturday
    m.complaints(cfg, "t", led, at(27, 8))                         # before 09:00
    assert sent == []
    for h in (9, 10):
        m.complaints(cfg, "t", led, at(27, h))
    assert len(sent) == 1
    m.complaints(cfg, "t", led, at(28)), m.complaints(cfg, "t", led, at(29))
    assert len(sent) == 1
    m.complaints(cfg, "t", led, at(30))
    assert len(sent) == 2 and json.load(open(m.LEDGER))["shc:2026-12-30"]["state"] == "delivered"
    monkeypatch.setattr(m, "send_one", lambda phone, text: (_ for _ in ()).throw(RuntimeError("x")))
    led2 = {}
    m.complaints(cfg, "t", led2, at(27))
    assert led2["shc:2026-12-27"]["state"] == "failed" and not m.complaints_due(led2, at(27, 11)) and m.complaints_due(led2, at(28)), "a failed one is tried the next day"
    reply.update(text="", count=0)
    led3 = {}
    m.complaints(cfg, "t", led3, at(27))
    assert not m.complaints_due(led3, at(27, 11)) and m.complaints_due(led3, at(28)), "nothing open: asked again the next day"
