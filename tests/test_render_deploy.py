"""deploy/render_deploy.py `push` may say "live" only when the pushed build is really being served.

2026-12-21/22: pushes 64f3030 and 5231189 were reported "live and answering" while the previous app.js was still served. The tool
believed Render's status plus a 200 from the login page, and the OLD instance answers 200 too. Render, the clock and the
served site are faked here; the pushed repo is a real temporary git repo."""
import hashlib
import io
import os
import subprocess
import sys
import urllib.error

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "deploy"))
import render_deploy as rd  # noqa: E402

OLD_JS, NEW_JS = b"var build = 'old';\n", b"var build = 'new';\n"
CSS = b"body{}\n"
OTHER = "f" * 40


class Clock:
    def __init__(self):
        self.t = 1000.0

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def strftime(self, *a):
        return "2026-12-22 00:00"


class World:
    """deploys: [(appears_at, id, commit, [(from_t, status), ...])], times are seconds since the start of the watch."""

    def __init__(self, clock):
        self.clock, self.t0 = clock, clock.t
        self.deploys, self.posts, self.cancels = [], [], []
        self.on_post = None
        self.serve = lambda t: {"app.js": OLD_JS, "app.css": CSS}
        self.page = lambda t: 200

    @property
    def now(self):
        return self.clock.t - self.t0

    def view(self, d):
        at, did, commit, steps = d
        return {"id": did, "commit": {"id": commit}, "status": [s for t, s in steps if t <= self.now][-1]}

    def render(self, method, path, body=None):
        if path.endswith("/cancel"):
            self.cancels.append(path.split("/")[-2])
            return {}
        if method == "PUT":
            return {}
        if method == "POST":
            self.posts.append(body)
            if self.on_post:
                self.on_post()
            return {}                      # the real API answers a queued deploy with no body: this is the "started None"
        if "/deploys?" in path:
            return [{"deploy": self.view(d)} for d in sorted(self.deploys, reverse=True) if d[0] <= self.now]
        return self.view(next(d for d in self.deploys if d[1] == path.split("/")[-1]))

    def urlopen(self, req, timeout=None):
        url = getattr(req, "full_url", req).split("?")[0]
        code = self.page(self.now)
        name = url.rsplit("/", 1)[-1]
        body = self.serve(self.now).get(name) if "/cs/static/" in url else b"login"
        if code != 200 or body is None:
            raise urllib.error.HTTPError(url, code if code != 200 else 404, "x", {}, io.BytesIO(b""))
        r = io.BytesIO(body)
        r.status = 200
        return r


@pytest.fixture
def w(monkeypatch, tmp_path):
    repo = tmp_path / "repo"
    (repo / "static").mkdir(parents=True)
    (repo / "static" / "app.js").write_bytes(NEW_JS)
    (repo / "static" / "app.css").write_bytes(CSS)
    (repo / "static" / "app.js.bak-20261201-x").write_bytes(b"not served, not checked")

    def git(*a):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a], cwd=repo, check=True,
                              capture_output=True, text=True).stdout.strip()
    git("init", "-q")
    git("add", "-A")
    git("commit", "-q", "-m", "x")
    clock = Clock()
    world = World(clock)
    world.repo, world.sha = repo, git("rev-parse", "HEAD")
    monkeypatch.setattr(rd, "REPO_DIR", str(repo))
    monkeypatch.setattr(rd, "time", clock)
    monkeypatch.setattr(rd, "render", world.render)
    monkeypatch.setattr(rd, "find_service", lambda: {"id": "srv-1"})
    monkeypatch.setattr(rd, "kc_get", lambda a: "https://screen.example.invalid")
    monkeypatch.setattr(rd.urllib.request, "urlopen", world.urlopen)
    world.deploys.append((-9999, "dep-old", OTHER, [(-9999, "live")]))
    return world


def serve_new_from(t):
    return lambda now: {"app.js": NEW_JS if now >= t else OLD_JS, "app.css": CSS}


def fails(w, capsys):
    with pytest.raises(SystemExit) as e:
        rd.watch_deploy(w.sha[:7])
    assert isinstance(e.value.code, str) and e.value.code          # a text SystemExit = exit code 1
    assert "live and answering" not in capsys.readouterr().out
    return e.value.code


def test_regression_no_deploy_of_the_commit_then_live_while_the_old_build_is_served(w, capsys):
    """The logged case: no deploy of the commit yet, the POST returns no id, Render says live, the old app.js is still served."""
    def queued():
        w.deploys.append((w.now + 1, "dep-api", w.sha, [(0, "build_in_progress"), (w.now + 40, "live")]))
        w.serve = serve_new_from(w.now + 100)                      # the new build is really served 60 s after "live"
        w.real = w.now + 100
    w.on_post = queued
    assert rd.watch_deploy(w.sha[:7]) == "live"
    assert w.now >= w.real, "reported live while the previous build was still served"
    out = capsys.readouterr().out
    assert "None" not in out and "SHA-256" in out


def test_never_served_fails_loudly(w, capsys):
    w.deploys.append((1, "dep-auto", w.sha, [(0, "live")]))
    why = fails(w, capsys)
    assert "app.js" in why and hashlib.sha256(NEW_JS).hexdigest()[:12] in why and hashlib.sha256(OLD_JS).hexdigest()[:12] in why


def test_a_changed_file_other_than_app_js_is_checked_too(w, capsys):
    w.deploys.append((1, "dep-auto", w.sha, [(0, "live")]))
    w.serve = lambda t: {"app.js": NEW_JS, "app.css": b"old css"}
    assert "app.css" in fails(w, capsys)


def test_no_deploy_ever_appears_fails(w, capsys):
    w.serve = serve_new_from(0)
    assert "no deploy" in fails(w, capsys)
    assert len(w.posts) == 1 and w.posts[0]["commitId"] == w.sha


def test_the_auto_deploy_is_awaited_and_not_duplicated(w):
    w.deploys.append((8, "dep-auto", w.sha, [(0, "queued"), (20, "build_in_progress"), (50, "live")]))
    w.serve = serve_new_from(50)
    assert rd.watch_deploy(w.sha[:7]) == "live"
    assert w.posts == [] and w.now >= 50


def test_old_and_new_instances_alternating_is_not_live_yet(w):
    w.deploys.append((1, "dep-auto", w.sha, [(0, "live")]))
    n = []

    def flap(now):
        if now >= 60:
            return {"app.js": NEW_JS, "app.css": CSS}
        n.append(1)
        return {"app.js": NEW_JS if len(n) % 4 < 2 else OLD_JS, "app.css": CSS}
    w.serve = flap
    assert rd.watch_deploy(w.sha) == "live"
    assert w.now >= 60


@pytest.mark.parametrize("status", ["build_failed", "update_failed", "canceled", "deactivated", "pre_deploy_failed"])
def test_a_deploy_that_ends_badly_fails(w, capsys, status):
    w.deploys.append((5, "dep-auto", w.sha, [(0, "build_in_progress"), (30, status)]))
    assert status in fails(w, capsys)


def test_a_duplicate_of_the_same_commit_replacing_the_first_is_fine(w):
    w.deploys.append((1, "dep-auto", w.sha, [(0, "build_in_progress"), (40, "live"), (60, "deactivated")]))
    w.deploys.append((2, "dep-api", w.sha, [(0, "queued"), (41, "build_in_progress"), (60, "live")]))
    w.serve = serve_new_from(90)
    assert rd.watch_deploy(w.sha) == "live"
    assert w.now >= 90


def test_a_cancelled_earlier_deploy_of_the_commit_is_started_again(w):
    w.deploys.append((-50, "dep-dead", w.sha, [(-50, "canceled")]))

    def queued():
        w.deploys.append((w.now + 1, "dep-api", w.sha, [(0, "live")]))
        w.serve = serve_new_from(0)
    w.on_post = queued
    assert rd.watch_deploy(w.sha) == "live" and len(w.posts) == 1


def test_the_screen_down_during_the_deploy_cancels_it(w, capsys):
    w.deploys.append((1, "dep-auto", w.sha, [(0, "update_in_progress")]))
    w.page = lambda t: 502
    assert "CANCELLED" in fails(w, capsys)
    assert w.cancels == ["dep-auto"]


def test_down_with_two_running_deploys_cancels_both(w, capsys):
    w.deploys.append((1, "dep-auto", w.sha, [(0, "update_in_progress")]))
    w.deploys.append((2, "dep-dup", w.sha, [(0, "queued")]))
    w.page = lambda t: 502
    assert "CANCELLED" in fails(w, capsys)
    assert sorted(w.cancels) == ["dep-auto", "dep-dup"]


def test_stuck_deploy_fails_at_the_timeout(w, capsys):
    w.deploys.append((1, "dep-auto", w.sha, [(0, "build_in_progress")]))
    assert "build_in_progress" in fails(w, capsys)


def test_unknown_service_fails(w, capsys, monkeypatch):
    monkeypatch.setattr(rd, "find_service", lambda: None)
    fails(w, capsys)


def test_unchanged_static_files_do_not_claim_a_sha_proof(w, capsys):
    """A Python-only push: old and new app.js are identical, so the match cannot tell the builds apart, and the message says so."""
    w.serve = serve_new_from(0)
    w.deploys.append((1, "dep-auto", w.sha, [(0, "build_in_progress"), (40, "live")]))
    assert rd.watch_deploy(w.sha) == "live"
    assert w.now >= 40 and "same static files" in capsys.readouterr().out


def test_expected_hashes_come_from_the_pushed_commit_not_the_working_tree(w):
    (w.repo / "static" / "app.js").write_bytes(b"edited after the push")
    w.deploys.append((1, "dep-auto", w.sha, [(0, "live")]))
    w.serve = serve_new_from(0)
    assert rd.watch_deploy(w.sha) == "live"


# ---------- the other deploy commands (2026-12-22): the deploy THEY started, never "whichever is newest" ----------

import core_deploy as cd  # noqa: E402
import zipfix_deploy as zd  # noqa: E402


def queued_later(w, live_after=60, status="live"):
    def go():
        w.deploys.append((w.now + 10, "dep-new", OTHER, [(0, "build_in_progress"), (w.now + live_after, status)]))
    w.on_post = go


def test_start_deploy_without_an_id_finds_the_new_deploy_not_the_old_live_one(w):
    queued_later(w)
    did = rd.start_deploy("srv-1", {})
    assert did == "dep-new"
    rd.wait_live("srv-1", did)
    assert w.now >= 60


def test_start_deploy_fails_when_nothing_new_appears(w):
    with pytest.raises(SystemExit):
        rd.start_deploy("srv-1", {})


def test_wait_live_refuses_to_guess(w):
    with pytest.raises(SystemExit):
        rd.wait_live("srv-1", None)


def test_wait_live_fails_when_its_deploy_fails(w):
    queued_later(w, status="build_failed")
    with pytest.raises(SystemExit):
        rd.wait_live("srv-1", rd.start_deploy("srv-1", {}))


@pytest.fixture
def core(w, monkeypatch):
    """The core server: /health tells the running revision and its uptime."""
    w.main = "a1b2c3d" + "0" * 33
    monkeypatch.setattr(cd, "render", w.render)
    monkeypatch.setattr(cd, "find_service", lambda: {"id": "srv-1", "serviceDetails": {"url": "https://core.example.invalid"}})
    monkeypatch.setattr(cd, "secret_env", lambda: [])
    monkeypatch.setattr(cd, "time", w.clock, raising=False)
    monkeypatch.setattr(cd, "pushed_revision", lambda: w.main, raising=False)
    w.health = lambda t: {"up": 90000 + t, "revision": "0ld0000"}

    def urlopen(req, timeout=None):
        r = io.BytesIO(rd.json.dumps(w.health(w.now)).encode())
        r.status = 200
        return r
    monkeypatch.setattr(rd.urllib.request, "urlopen", urlopen)
    return w


@pytest.mark.parametrize("cmd", [lambda: cd.cmd_service(), lambda: cd.cmd_env(["CS_X=1"])])
def test_core_waits_until_the_new_process_with_the_pushed_revision_answers(core, cmd):
    queued_later(core)
    core.health = lambda t: {"up": t - 100, "revision": "a1b2c3d"} if t >= 100 else {"up": 90000 + t, "revision": "0ld0000"}
    cmd()
    assert core.now >= 100


def test_core_same_revision_but_the_old_process_fails(core):
    """An env change: the revision does not move, only the uptime shows that the old process still answers."""
    queued_later(core)
    core.health = lambda t: {"up": 90000 + t, "revision": "a1b2c3d"}
    with pytest.raises(SystemExit) as e:
        cd.cmd_env(["CS_X=1"])
    assert "NOT VERIFIED" in e.value.code


def test_core_new_process_with_another_revision_fails(core):
    queued_later(core)
    core.health = lambda t: {"up": max(0, t - 60), "revision": "0ld0000"}
    with pytest.raises(SystemExit) as e:
        cd.cmd_service()
    assert "NOT VERIFIED" in e.value.code


def test_zipfix_ship_watches_the_commit_it_pushed(w, monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(zd, "REPO", str(w.repo))
    monkeypatch.setattr(zd, "MINE", [])
    comp = tmp_path / "comp"
    comp.mkdir()
    (comp / "README.md").write_text("x")
    monkeypatch.setattr(zd, "COMP", str(comp))
    monkeypatch.setattr(zd, "time", w.clock)
    real = zd.git

    def git(*a, **k):
        if a[0] in ("fetch", "push"):
            return ""
        if a == ("rev-parse", "origin/main"):
            a = ("rev-parse", "HEAD")
        if a[0] == "status":
            return ""
        return real(*a, cwd=str(w.repo))
    monkeypatch.setattr(zd, "git", git)
    monkeypatch.setattr(zd, "live_state", lambda: ({"id": "srv-1"}, {"commit": {"id": w.sha}}))
    monkeypatch.setattr(rd, "watch_deploy", lambda c, *a, **k: seen.append(c))
    zd.cmd_ship()
    head = real("rev-parse", "HEAD", cwd=str(w.repo))
    assert head != w.sha and seen == [head]
