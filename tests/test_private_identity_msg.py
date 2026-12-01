# Owner, 2026-12-01: the engine refuses a message that names the owner / the team / another brand (engine Safety.gs PRIVATE IDENTITY,
# error private_identity, message "... המילה: <word>"). The screen tells the agent WHICH word, in Hebrew and on the English desk.
import messages


def test_private_identity_names_the_word_he_and_en():
    r = {"ok": False, "error": "private_identity", "message": "לא נשלח: ההודעה מזכירה... המילה: רוזלה"}
    he = messages.engine_error_msg(r, "apiSend", "he")
    en = messages.engine_error_msg(r, "apiSend", "en")
    assert "רוזלה" in he and "לא נשלחה" in he
    assert "רוזלה" in en and en.startswith("Not sent")


def test_private_identity_without_message_still_explains():
    out = messages.engine_error_msg({"ok": False, "error": "private_identity"}, "apiSend", "he")
    assert "הצוות" in out and "?" in out
