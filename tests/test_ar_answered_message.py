"""The auto-reply review card shows the customer message THAT reply answered (2026-11-26, the owner's CS team: two auto-replies of one
ticket both showed its newest message, so a reply to "thanks" looked like a reply to a later medical update). Runs the real function
from static/app.js under node."""
import json
import os
import re
import shutil
import subprocess

import pytest

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "app.js")
CONV = [  # Hana's real ticket shape (texts shortened)
    {"id": "m1", "who": "customer", "at": "2026-11-22T06:45:47.000Z", "text": "זכיתי בעוד מתנה"},
    {"id": "u1", "who": "us", "at": "2026-11-22T06:52:47.000Z", "text": "בוקר טוב, שמח לשמוע"},
    {"id": "m2", "who": "customer", "at": "2026-11-22T07:03:06.000Z", "text": "טרם קיבלתי את ההזמנה"},
    {"id": "u2", "who": "us", "at": "2026-11-22T07:10:51.000Z", "text": "הזמנת רק אמש"},
    {"id": "m3", "who": "customer", "at": "2026-11-22T17:28:05.000Z", "text": "שוחחתי עם הרופא", "sig": "s3"},
]


def run(items):
    src = open(APP, encoding="utf-8").read()
    m = re.search(r"function arAnsweredMessage\(conv, it\) \{.*?\n    \}\n", src, re.S)
    assert m, "arAnsweredMessage not found in app.js"
    js = m.group(0) + "\nconst conv=%s;\nconsole.log(JSON.stringify(%s.map(function(it){ const r=arAnsweredMessage(conv,it); return r ? r.text : null; })));" % (
        json.dumps(CONV, ensure_ascii=False), json.dumps(items, ensure_ascii=False))
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_each_auto_reply_card_shows_the_message_it_answered():
    got = run([
        {"answeredId": "m1"},                                                    # new engine: by message id
        {"answeredId": "m2"},
        {"answeredSig": "s3"},                                                   # WhatsApp: by signature
        {"queuedAt": "2026-11-22T06:46:20.557Z", "dueAt": "2026-11-22T06:52:17.991Z"},   # older record: by time
        {"dueAt": "2026-11-22T07:09:38.475Z"},
        {},                                                                      # nothing to go by: the latest
    ])
    assert got == ["זכיתי בעוד מתנה", "טרם קיבלתי את ההזמנה", "שוחחתי עם הרופא", "זכיתי בעוד מתנה", "טרם קיבלתי את ההזמנה", "שוחחתי עם הרופא"]
