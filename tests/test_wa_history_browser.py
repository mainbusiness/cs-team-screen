"""'הודעות קודמות' in a real browser (Owner, 2026-12-22, from Amit): older messages and pictures inside the ticket, nothing jumps, both desks."""
import pytest
from browser_server import start
from pw_launch import launch, pw

T = "w8ab77c2"
JPEG = bytes.fromhex("ffd8ffe000104a46494600010100000100010000ffdb004300" + "08" * 64 + "ffc0000b080001000101011100ffc4001400010000000000000000000000000000000affc40014100100000000000000000000000000000000ffda0008010100003f0037ffd9")


@pytest.fixture(scope='module')
def srv():
    base, pwd, proc = start(users=(("heb", ["agent"], ["rozela"], "he"), ("eng", ["agent"], ["rozela"], "en"), ("see", ["viewer"], ["rozela"], "he")))
    yield base, pwd
    proc.terminate()



def open_ticket(p, base, pwd, user, width=1280, path='/cs'):
    b = launch(p)
    pg = b.new_page(viewport={'width': width, 'height': 800})
    errors = []
    pg.on('pageerror', lambda e: errors.append(str(e)))
    pg.route('**/api/*/photo/*', lambda r: r.fulfill(status=200, content_type='image/jpeg', body=JPEG))
    pg.goto(base + '/cs/login')
    pg.fill('input[name=username]', user)
    pg.fill('input[name=password]', pwd)
    pg.click('button[type=submit]')
    pg.wait_for_load_state('load')
    pg.goto(base + path + '#/b/rozela/t/' + T)
    pg.wait_for_selector('#tk-conv .msg', timeout=15000)
    return b, pg, errors


@pytest.mark.parametrize('width', [390, 1280])
def test_history_and_photo_load_and_the_screen_does_not_jump(srv, width):
    base, pwd = srv
    with pw.sync_playwright() as p:
        b, pg, errors = open_ticket(p, base, pwd, 'heb', width)
        n = pg.locator('#tk-conv .msg').count()
        pg.locator('[data-test=hist-btn]').scroll_into_view_if_needed()
        first = pg.locator('#tk-conv .msg[data-i]').first
        y0 = first.bounding_box()['y']
        pg.click('[data-test=hist-btn]')
        pg.wait_for_selector('[data-test=hist-msg]', timeout=15000)
        y1 = first.bounding_box()['y']
        assert abs(y1 - y0) < 60, (y0, y1)                                    # what was being read stays in place
        rows = pg.locator('[data-test=hist-msg]')
        assert rows.count() == 60 and pg.locator('#tk-conv .msg').count() == n + 60
        assert pg.locator('[data-test=hist-msg][data-i]').count() == 0
        pg.wait_for_selector('[data-test=hist-msg] [data-test=photo-img] img', timeout=15000)
        assert pg.locator('[data-test=hist-media]').count() == 0
        assert rows.last.inner_text().find('הודעה ישנה מספר 69') >= 0           # oldest first, right above the open conversation
        pg.click('[data-test=hist-btn]')
        pg.wait_for_selector('[data-test=hist-start]', timeout=15000)
        assert rows.count() == 70 and 'הודעה ישנה מספר 0' in rows.first.inner_text()
        assert pg.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
        pg.screenshot(path='/tmp/wa-history-%s.png' % width)
        assert not errors, errors
        b.close()


def test_viewer_and_email_tickets_have_no_button(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        b, pg, errors = open_ticket(p, base, pwd, 'see')
        assert pg.locator('[data-test=hist-btn]').count() == 0
        b.close()
        b, pg, errors = open_ticket(p, base, pwd, 'heb')
        assert pg.locator('[data-test=hist-btn]').count() == 1
        pg.goto(base + '/cs#/b/rozela/t/t18f2a03')
        pg.wait_for_timeout(1500)
        assert pg.locator('#tk-conv .msg').count() and pg.locator('[data-test=hist-btn]').count() == 0
        b.close()


def test_a_reply_that_never_comes_says_so_and_can_be_retried():
    base, pwd, proc = start(extra_env={"MOCK_HISTORY": "fail"}, users=(("heb", ["agent"], ["rozela"], "he"),))
    try:
        with pw.sync_playwright() as p:
            b, pg, errors = open_ticket(p, base, pwd, 'heb')
            pg.click('[data-test=hist-btn]')
            pg.wait_for_selector('[data-test=hist-err]', timeout=10000)
            assert 'לא נטענו' in pg.inner_text('[data-test=hist-err]') and pg.inner_text('[data-test=hist-btn]') == 'לנסות שוב'
            b.close()
    finally:
        proc.terminate()


def test_english_desk_translations_are_painted_on_the_right_rows(srv):
    base, pwd = srv
    with pw.sync_playwright() as p:
        b, pg, errors = open_ticket(p, base, pwd, 'eng', path='/cs/en')
        pg.route('**/translate-history', lambda r: r.fulfill(json={"ok": True, "target": "en", "incomplete": 0, "messages": [{"sig": "hist0068", "text": "Where is my parcel?"}]}))
        pg.click('[data-test=hist-btn]')
        pg.wait_for_selector('[data-test=hist-msg][data-sig=hist0068] [data-test=show-original]', timeout=20000)
        row = pg.locator('[data-sig=hist0068]')
        assert 'Where is my parcel?' in row.inner_text()
        row.locator('[data-test=show-original]').click()
        assert 'посылка' in row.inner_text()
        assert not errors, errors
        b.close()
