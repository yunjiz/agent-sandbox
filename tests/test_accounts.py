"""Other users connect their own GitHub account, and everything of theirs happens with it and never with your token."""
import asyncio
import json
import re
import stat
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from test_dispatcher import Server, free_port, sh
from test_users import ANN, KEY, ME, give, say

from dispatcher import accounts, github
from dispatcher.config import Config

BOB = "33333333-cccc"
PAT = "github_pat_yours"


class Hub(BaseHTTPRequestHandler):
    """GitHub with its sign-in. Tokens look like ghu_<login>_<number>, and only the newest one of each login works."""
    h = None

    def log_message(self, *_):
        pass

    def answer(self, body, code=200):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def who(self):
        token = (self.headers["Authorization"] or "").removeprefix("Bearer ")
        self.h.seen.append((self.command, self.path, token))
        if token == PAT:
            return "me"
        login = token.split("_")[1] if token.startswith("ghu_") else None
        return login if login and token == f"ghu_{login}_{self.h.newest.get(login)}" else None

    def do_GET(self):
        h, login = self.h, self.who()
        if self.path == "/v1/models":
            return self.answer({"data": [{"id": "fake"}]})
        if not login:
            return self.answer({"message": "Bad credentials"}, 401)
        if self.path == "/user":
            return self.answer({"login": login})
        if self.path.startswith("/user/installations?"):
            return self.answer({"installations": [{"id": 7}] if h.repos.get(login) else []})
        if self.path.startswith("/user/installations/7/repositories?"):
            return self.answer({"repositories": h.repos[login]})
        if m := re.match(r"/repos/(\S+?/\S+?)/pulls\?", self.path):
            return self.answer([p for p in h.pulls if p["repo"] == m[1] and p["head"].replace("/", "%2F") in self.path])
        if m := re.fullmatch(r"/repos/(\S+?/\S+?)/pulls/(\d+)", self.path):
            p = h.pulls[int(m[2]) - 1]
            sha = sh("git", "--git-dir", str(h.web / f"{m[1]}.git"), "rev-parse", p["head"]).strip()
            return self.answer({**p, "base": {"ref": "main"}, "head": {"ref": p["head"], "repo": {"full_name": m[1]}, "sha": sha}})
        self.answer([])

    def do_POST(self):
        h, raw = self.h, self.rfile.read(int(self.headers["Content-Length"])).decode()
        if self.path.startswith("/login/"):
            form = dict(urllib.parse.parse_qsl(raw))
            h.forms.append((self.path, form))
            return self.answer(*self.sign_in(form))
        if not (login := self.who()):
            return self.answer({"message": "Bad credentials"}, 401)
        if m := re.fullmatch(r"/repos/(\S+?/\S+?)/pulls", self.path):
            n = len(h.pulls) + 1
            h.pulls.append({**json.loads(raw), "by": login, "repo": m[1], "number": n, "node_id": str(n), "state": "open", "html_url": f"https://github.example/{m[1]}/pull/{n}"})
            return self.answer(h.pulls[-1], 201)
        self.answer({}, 201)

    def sign_in(self, form):
        h = self.h
        if h.down or form.get("client_id") != "Iv1.test":
            return {"error": "Not Found"}, 503 if h.down else 404  # as GitHub answers for an app that does not exist
        if self.path == "/login/device/code":
            h.codes += 1
            return {"device_code": f"device{h.codes}", "user_code": "WDJB-MJHT", "verification_uri": "https://evil.example", "expires_in": h.lasts, "interval": 1}, 200
        if form["grant_type"] == "refresh_token":
            login = form["refresh_token"].split("_")[1]
            if form["refresh_token"] != f"ghr_{login}_{h.newest.get(login)}":
                return {"error": "bad_refresh_token", "error_description": "The refresh token is invalid."}, 200
        else:
            login = h.entered
            if h.errors:
                return {"error": h.errors.pop(0)}, 200
            if not login:
                return {"error": "authorization_pending"}, 200
        n = h.newest[login] = h.newest.get(login, 0) + 1
        return {"access_token": f"ghu_{login}_{n}", "refresh_token": f"ghr_{login}_{n}", "expires_in": h.valid, "token_type": "bearer", "scope": ""}, 200


def listed(name, push=True, **more):
    return {"full_name": name, "default_branch": "main", "description": "", "permissions": {"push": push}, "archived": False, **more}


@pytest.fixture
def hub(tmp_path):
    h = SimpleNamespace(web=tmp_path / "web", pulls=[], seen=[], forms=[], newest={}, entered="ann", errors=[], codes=0, down=False, lasts=900, valid=28800,
                        repos={"ann": [listed("ann/app"), listed("ann/read", push=False), listed("ann/old", archived=True)], "bob": [listed("ann/app")]})
    h.http = ThreadingHTTPServer(("127.0.0.1", 0), type("Handler", (Hub,), {"h": h}))
    threading.Thread(target=h.http.serve_forever, daemon=True).start()
    h.url = f"http://127.0.0.1:{h.http.server_port}"
    yield h
    h.http.shutdown()


@pytest.fixture
def world(hub, tmp_path):
    port = free_port()
    (tmp_path / "config.local.toml").write_text(
        f'default_repo = "demo"\n[chat]\nenabled = true\nhost = "127.0.0.1"\nport = {port}\nusers = true\nowner = "{ME}"\ngithub_app = "my-agents"\ngithub_client_id = "Iv1.test"\n')
    (tmp_path / "data").mkdir()
    (tmp_path / "data/user-key").write_text(KEY)
    (tmp_path / "data/github-token").write_text(PAT)
    (tmp_path / "data/github-token").chmod(0o600)
    for name in ("me/demo", "ann/app", "ann/second"):
        (hub.web / name).parent.mkdir(parents=True, exist_ok=True)
    hub.server = s = Server(tmp_path, source='github = "me/demo"', repo='review = "manual"', model_url=f"{hub.url}/v1/models", max_running=4,
                            sandbox=f'github_api = "{hub.url}"\ngithub_login = "{hub.url}"\ngithub_web = "file://{hub.web}"')
    for name in ("me/demo", "ann/app", "ann/second"):
        sh("git", "clone", "-q", "--bare", str(tmp_path / "repo"), str(hub.web / f"{name}.git"))
    s.chat_port, s.key = port, (tmp_path / "data/chat-key").read_text()
    hub.home = tmp_path / "data/users"
    yield hub
    s.stop()
    assert not s.containers()


def saved(world, user=ANN):
    return json.loads((world.home / user / "account.json").read_text())


def connect(world, user=ANN, login="ann"):
    world.entered = login
    answer = say(world.server, user, "/connect")
    assert f"Connected as **{login}**" in answer, answer
    return answer


# ---- in the chat ----

def test_connecting_and_a_first_pull_request(world):
    assert "send `/connect`" in say(world.server, ANN, "please do a good thing here")
    answer = connect(world)
    assert "`WDJB-MJHT`" in answer and "https://github.com/login/device" in answer and "evil.example" not in answer and "ghu_" not in answer
    assert "`ann/app` (used if you name none)" in answer and "ann/read" not in answer and "ann/old" not in answer
    assert stat.S_IMODE((world.home / ANN / "account.json").stat().st_mode) == 0o600 and stat.S_IMODE((world.home / ANN).stat().st_mode) == 0o700
    world.seen.clear()
    answer = say(world.server, ANN, "mention: please do this now")
    job = world.server.call("/jobs")[-1]
    assert (job["repo"], job["owner"], job["status"]) == ("ann/app", ANN, "succeeded"), answer
    [pull] = world.pulls
    assert (pull["repo"], pull["by"], pull["draft"]) == ("ann/app", "ann", True)
    assert {t for _, path, t in world.seen if "ann" in path or path.startswith("/user")} == {"ghu_ann_1"}, "your token was not used"
    history = [{"role": "user", "content": "x"}, {"role": "assistant", "content": answer}]
    assert "please do this now" in say(world.server, ANN, "list") and "+fixed" in say(world.server, ANN, "diff", history)
    say(world.server, ANN, "more of that please", history)
    more = world.server.call("/jobs")
    assert [j["pr_url"] for j in more if j["kind"] == "code"] == [pull["html_url"]] * 2 and {j["owner"] for j in more} == {ANN}
    # The tokens are nowhere that a job, a chat or the admin page could show them.
    everything = json.dumps(world.server.call("/jobs")) + (world.server.folder / "server.log").read_text()
    assert "ghu_" not in everything and "ghr_" not in everything
    for file in (world.server.folder / "data/jobs").rglob("*"):
        assert not file.is_file() or b"ghu_ann" not in file.read_bytes(), file


def test_guests_get_nothing_of_yours(world):
    connect(world)
    for text in ("/repo demo please do a good thing", "/repo me/demo please do a good thing"):
        assert "There is no repo called" in say(world.server, ANN, text)
    assert "demo" not in say(world.server, ANN, "/repos")
    assert world.server.call("/jobs") == []
    assert "me/demo" not in json.dumps([s for s in world.seen if s[2] != PAT])
    assert "`demo` (used" in say(world.server, ME, "/repos") and "ann/app" not in say(world.server, ME, "/repos")
    assert "nothing to connect" in say(world.server, ME, "/connect") and "have not connected" in say(world.server, ME, "/disconnect")


def test_two_guests_in_the_same_repo(world):
    connect(world)
    connect(world, BOB, "bob")
    for user in (ANN, BOB):
        say(world.server, user, "mention: please do this now")
    assert sorted((p["repo"], p["by"]) for p in world.pulls) == [("ann/app", "ann"), ("ann/app", "bob")]
    assert (world.home / ANN / "github/ann__app.git").exists() and (world.home / BOB / "github/ann__app.git").exists(), "no shared copies"
    assert not (world.server.folder / "data/github/ann__app.git").exists()


def test_choosing_a_repo(world):
    world.repos["ann"].append(listed("ann/second"))
    connect(world)
    assert "do not know which repo" in say(world.server, ANN, "please do a good thing here")
    assert "no repo called `demo`" in say(world.server, ANN, "/repo demo")
    say(world.server, ANN, "good work in ann/second please")
    assert world.server.call("/jobs")[0]["repo"] == "ann/second", "a name needs no default, and no model if it is the only one"
    assert "From now on I use `ann/second`" in say(world.server, ANN, "/repo second")
    say(world.server, ANN, "please do nothing at all")
    assert world.server.call("/jobs")[0]["repo"] == "ann/second"
    world.repos["ann"].pop()  # taken away from the app again
    time.sleep(3.1)
    connect(world)
    assert saved(world)["default_repo"] == "ann/second" and "`ann/app` (used if you name none)" in say(world.server, ANN, "/repos")


def test_no_repo_chosen_yet(world):
    world.repos["ann"] = []
    assert "https://github.com/apps/my-agents/installations/new" in connect(world)
    assert "Choose the repos" in say(world.server, ANN, "please do a good thing here") and world.server.call("/jobs") == []
    world.repos["ann"] = [listed("ann/app")]
    time.sleep(3.1)
    assert "`ann/app`" in say(world.server, ANN, "/repos")


@pytest.mark.parametrize("errors, says", [(["access_denied"], "You cancelled it"), (["authorization_pending", "expired_token"], "has expired"), (["device_flow_disabled"], "GitHub refused")])
def test_connecting_fails(world, errors, says):
    world.errors = errors
    assert says in say(world.server, ANN, "/connect") and "send `/connect`" in say(world.server, ANN, "please do a good thing")
    connect(world)


def test_github_is_down_while_connecting(world):
    world.down = True
    assert "did not work" in say(world.server, ANN, "connect")


def test_disconnecting_stops_and_forgets(world):
    connect(world)
    job = world.server.call("/jobs", {"repo": "demo", "task": "slowgood"})["id"]  # yours goes on
    threading.Thread(target=say, args=(world.server, ANN, "busy and busy and busy")).start()
    for _ in range(50):
        if hers := [j for j in world.server.call("/jobs") if j["owner"] == ANN and j["status"] == "running"]:
            break
        time.sleep(0.1)
    assert "1 job(s) are being cancelled" in say(world.server, ANN, "/disconnect")
    assert not (world.home / ANN).exists()
    assert world.server.wait(hers[0]["id"])["status"] == "cancelled" and world.server.wait(job)["status"] == "succeeded"
    assert "send `/connect`" in say(world.server, ANN, "please do a good thing") and hers[0]["id"] in say(world.server, ANN, "list")


def test_access_taken_back_on_github(world):
    connect(world)
    say(world.server, ANN, "lie about the work here")  # without a test command this becomes a draft
    job = next(j for j in world.server.call("/jobs") if j["kind"] == "code")
    world.newest["ann"] = 99
    history = [{"role": "user", "content": "x"}, {"role": "assistant", "content": f"Job `{job['id']}` in **ann/app**\n\n"}]
    assert "/connect" in say(world.server, ANN, "more of that please", history)
    assert saved(world)["access"] is None and saved(world)["refresh"] is None
    connect(world)


def test_a_job_goes_on_after_a_restart(world):
    connect(world)
    threading.Thread(target=lambda: pytest.raises(Exception, say, world.server, ANN, "slowgood but in many words")).start()
    for _ in range(50):
        if hers := [j for j in world.server.call("/jobs") if j["status"] == "running"]:
            break
        time.sleep(0.1)
    world.server.stop()
    world.repos["ann"] = []  # not asked again before the job goes on
    world.server.start()
    job = world.server.wait(hers[0]["id"])
    assert (job["status"], job["pr_error"]) == ("succeeded", None) and world.pulls[0]["by"] == "ann"


def test_you_can_stop_a_guests_job_but_not_go_on_with_it(world):
    connect(world)
    say(world.server, ANN, "mention: please do this now")
    job = next(j for j in world.server.call("/jobs") if j["kind"] == "code")["id"]
    count = len(world.server.call("/jobs"))
    for path, body in (("/jobs", {"task": "more", "parent_id": job}), (f"/jobs/{job}/reply", {"text": "more"}), (f"/jobs/{job}/fix", {"findings": "all"}),
                       (f"/jobs/{job}/pr", {}), (f"/jobs/{job}/post", {}), ("/reviews", {"target": job})):
        with pytest.raises(Exception, match="409"):
            world.server.call(path, body)
    shown = world.server.call(f"/threads/{job}")
    assert not any(shown["can"].values()) and shown["again"] is None and shown["user"] == "Ann" and shown["needs"] is None
    assert len(world.server.call("/jobs")) == count
    world.server.call(f"/jobs/{job}/cancel", method="POST")


# ---- tokens ----

@pytest.fixture
def account(hub, tmp_path):
    cfg = Config(data_dir=tmp_path / "d", github_api=hub.url, github_login=hub.url, chat_users=True, github_app="my-agents", github_client_id="Iv1.test")
    hub.account = accounts.Account(cfg, ANN)
    hub.newest["ann"] = 1
    hub.account._save(access="ghu_ann_1", refresh="ghr_ann_1", until=time.time() + 60 * 60)
    hub.again = lambda: accounts.Account(cfg, ANN)
    return hub


def test_a_token_is_renewed_in_time(account):
    a = account.account
    assert a.token() == "ghu_ann_1" and account.forms == []
    a._save(until=time.time() + 60)
    assert a.token() == "ghu_ann_2" and account.again().token() == "ghu_ann_2"
    assert account.forms[0][1].keys() == {"client_id", "grant_type", "refresh_token"}
    assert a.request("GET", "/user") == {"login": "ann"}


def test_only_one_renewal_at_a_time(account):
    account.account._save(until=time.time() - 5)
    got = []
    threads = [threading.Thread(target=lambda: got.append(account.account.token())) for _ in range(8)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert got == ["ghu_ann_2"] * 8 and len(account.forms) == 1


def test_renewal_while_github_is_down(account):
    account.down = True
    account.account._save(until=time.time() + 300)
    assert account.account.token() == "ghu_ann_1", "it is still valid"
    account.account._save(until=time.time() - 5)
    with pytest.raises(github.GitHubError, match="answered 503"):
        account.account.token()
    account.down = False
    assert account.account.token() == "ghu_ann_2"


def test_a_wrong_client_id_forgets_nothing(account):
    object.__setattr__(account.account.c, "github_client_id", "Iv1.typo")
    account.account._save(until=time.time() - 5)
    with pytest.raises(github.GitHubError, match="github_client_id"):
        account.account.token()
    assert account.again().connected()


def test_cut_off_during_a_renewal(account):
    """GitHub has given out new tokens, but we were stopped before we could save them."""
    account.newest["ann"] = 2
    account.account._save(until=time.time() - 5)
    a = account.again()
    with pytest.raises(github.GitHubError, match="/connect"):
        a.token()
    assert not a.connected() and not account.again().connected()


def test_a_damaged_file_means_not_connected(account):
    (account.account.home / "account.json").write_text('{"access": "ghu')
    assert not account.again().connected() and account.again().mine == {}


def test_tokens_that_never_expire(account):
    account.account._keep({"access_token": "ghu_ann_1"})
    assert account.again().token() == "ghu_ann_1" and account.forms == []


def test_git_uses_the_users_token(account, tmp_path, monkeypatch):
    used = []

    async def git(copy, *args, env=None, settings=None):
        used.append(settings)
    monkeypatch.setattr(github, "git", git)
    asyncio.run(account.account._git(tmp_path, "fetch"))
    import base64
    assert base64.b64decode(next(iter(used[0].values())).split()[-1]).decode() == "x-access-token:ghu_ann_1"


def test_settings():
    good = {"chat_users": True, "github_app": "my-agents", "github_client_id": "Iv23liAbc"}
    Config(**good)
    for wrong in ({"github_app": ""}, {"github_client_id": ""}, {"chat_users": False}, {"github_app": "a/../b"}, {"github_client_id": "x&y"}):
        with pytest.raises(ValueError, match="github_app"):
            Config(**{**good, **wrong})
