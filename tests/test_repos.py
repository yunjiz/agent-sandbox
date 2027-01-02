"""Work in several repos: which ones may be used, which ones a message means, and a job for each."""
import asyncio
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from test_chat import say
from test_dispatcher import Server, free_port, sh

from dispatcher import config, github, split
from dispatcher.config import Repo

NAMES = ("me/shop", "me/tools", "me/fixed", "other/thing")


class World(BaseHTTPRequestHandler):
    """GitHub and the model server in one. `world` holds what they say."""
    world = None

    def log_message(self, *_):
        pass

    def answer(self, body, code=200):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        w = self.world
        if self.path == "/v1/models":
            return self.answer({"data": [{"id": "fake"}]})
        if self.path.startswith("/user/repos"):
            w.looked += 1
            return self.answer(w.listed) if not w.down else self.answer({}, 503)
        if m := re.match(r"/repos/(\S+?/\S+?)/pulls\?", self.path):
            return self.answer([p for p in w.pulls if p["repo"] == m[1] and f"%3A{p['head'].replace('/', '%2F')}&" in self.path])
        if m := re.fullmatch(r"/repos/(\S+?/\S+?)/pulls/(\d+)", self.path):
            p = w.pulls[int(m[2]) - 1]
            sha = sh("git", "--git-dir", str(w.web / f"{m[1]}.git"), "rev-parse", p["head"]).strip()
            return self.answer({**p, "base": {"ref": "main"}, "head": {"ref": p["head"], "repo": {"full_name": m[1]}, "sha": sha}})
        self.answer([])

    def do_POST(self):
        w, body = self.world, json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/v1/chat/completions":
            w.asked.append(body)
            return self.answer({"choices": [{"message": {"content": w.says if isinstance(w.says, str) else json.dumps(w.says)}}]})
        if m := re.fullmatch(r"/repos/(\S+?/\S+?)/pulls", self.path):
            n = len(w.pulls) + 1
            w.pulls.append({**body, "repo": m[1], "number": n, "node_id": str(n), "state": "open", "html_url": f"https://github.example/{m[1]}/pull/{n}"})
            return self.answer(w.pulls[-1], 201)
        self.answer({}, 201)


def listed(name, push=True, **more):
    return {"full_name": name, "default_branch": "main", "description": f"About {name}", "permissions": {"push": push}, "archived": False, **more}


@pytest.fixture
def world(tmp_path):
    w = SimpleNamespace(web=tmp_path / "web", listed=[listed(n) for n in NAMES], pulls=[], asked=[], says={}, down=False, looked=0)
    http = ThreadingHTTPServer(("127.0.0.1", 0), type("Handler", (World,), {"world": w}))
    threading.Thread(target=http.serve_forever, daemon=True).start()
    port, url = free_port(), f"http://127.0.0.1:{http.server_port}"
    (tmp_path / "config.local.toml").write_text(
        'default_repo = "demo"\nmore_repos = ["me/*"]\n[repos.fixed]\ngithub = "me/fixed"\ntest_command = "sh tests/check.sh"\ntests_path = "tests"\nreview = "manual"\n'
        f'[chat]\nenabled = true\nhost = "127.0.0.1"\nport = {port}\n')
    (tmp_path / "data").mkdir()
    (tmp_path / "data/github-token").write_text("github_pat_test")
    (tmp_path / "data/github-token").chmod(0o600)
    w.server = s = Server(tmp_path, model_url=f"{url}/v1/models", max_running=4, sandbox=f'github_api = "{url}"\ngithub_web = "file://{w.web}"')
    for name in NAMES:
        git = w.web / f"{name}.git"
        git.parent.mkdir(parents=True, exist_ok=True)
        sh("git", "clone", "-q", "--bare", str(tmp_path / "repo"), str(git))
    s.chat_port, s.key = port, (tmp_path / "data/chat-key").read_text()
    w.history = []

    def talk(text):
        answer = say(s, text, w.history)
        w.history += [{"role": "user", "content": text}, {"role": "assistant", "content": answer}]
        return answer
    w.say = talk
    for _ in range(100):
        if "me/shop" in s.call("/repos"):
            break
        time.sleep(0.1)
    yield w
    s.stop()
    http.shutdown()
    assert not s.containers()


def coding(world):
    """The jobs you asked for, newest first, without the automatic reviews."""
    return [j for j in world.server.call("/jobs") if j["kind"] != "review"]


def parts(**found):
    return {"parts": [{"repo": {"shop": "me/shop", "tools": "me/tools"}.get(r, r), "task": t} for r, t in found.items()], "missing": []}


def test_only_allowed_repos_can_be_used(world):
    repos = world.server.call("/repos")
    assert set(repos) == {"demo", "fixed", "me/shop", "me/tools"}, "other/thing is not allowed, and me/fixed has its own section"
    assert repos["me/shop"]["internet"] == "packages" and repos["fixed"]["test_command"]
    with pytest.raises(Exception, match="400"):
        world.server.call("/jobs", {"repo": "other/thing", "task": "good"})
    assert "no repo called `other/thing`" in world.say("/repo other/thing please do this now")


def test_a_repo_without_a_test_command_gets_a_draft(world):
    job = world.server.wait(world.server.call("/jobs", {"repo": "shop", "task": "lie"})["id"])
    assert (job["repo"], job["status"], job["pr_error"]) == ("me/shop", "succeeded", None), job
    [pull] = world.pulls
    assert pull["repo"] == "me/shop" and pull["draft"] and "Nothing was tested here" in pull["body"] and "tests pass" not in pull["body"].split("## The agent")[0]
    told = world.server.wait(world.server.call("/jobs", {"repo": "me/shop", "task": "instructions"})["id"])
    assert "Nobody has set up a check" in told["summary"] and "The check runs these commands" not in told["summary"]


def test_one_message_two_repos(world):
    world.says = parts(shop="good", tools="slowgood two")
    answer = world.say("Fix the bug in the shop repo, meanwhile create a new feature in me/tools")
    first, second = sorted(coding(world), key=lambda j: j["repo"])
    assert (first["repo"], first["task"], second["repo"], second["task"]) == ("me/shop", "good", "me/tools", "slowgood two")
    assert answer.startswith(f"Job `{first['id']}` in **me/shop**: `good`") and "### shop" in answer and "### tools" in answer
    assert {p["repo"] for p in world.pulls} == {"me/shop", "me/tools"}
    for p in world.pulls:  # a public repo's pull request must not tell what you do in a private one
        assert ("tools" in p["body"], "shop" in p["body"]) == (False, False)
    sent = world.asked[0]["messages"]
    assert "me/shop: About me/shop" in sent[0]["content"] and "other/thing" not in sent[0]["content"]
    choices = world.asked[0]["response_format"]["json_schema"]["schema"]["properties"]["parts"]["items"]["properties"]["repo"]["enum"]
    assert set(choices) == {"demo", "me/shop", "me/tools"}, "the model cannot choose one that was not named"
    # What now? Commands are about both, anything else needs a name.
    status = world.say("status")
    assert first["id"] in status and second["id"] in status
    assert "+fixed" in world.say("diff")
    world.history[-2:] = []
    count, models = len(coding(world)), len(world.asked)
    for vague in ("please also add a flag", "fix all", "review", "go"):
        assert "Begin with the repo you mean" in world.say(vague)
    assert len(coding(world)) == count
    world.say("shop: more")
    more = coding(world)[0]
    assert (more["task"], more["parent_id"], more["pr_url"]) == ("more", first["id"], first["pr_url"])
    # The other one is still there, although the last reply was not about it.
    world.say("tools: more of that")
    more = coding(world)[0]
    assert (more["task"], more["parent_id"]) == ("more of that", second["id"]) and len(world.asked) == models, "a name in front needs no model"


def test_going_on_in_both(world):
    world.says = parts(shop="good", tools="good")
    world.say("Do this in me/shop and that in me/tools")
    before = {j["repo"]: j["id"] for j in coding(world)}
    world.says = parts(shop="more a", tools="more b")
    world.say("Now add more to me/shop, and the same in me/tools")
    jobs = coding(world)[:2]
    assert {j["repo"]: j["parent_id"] for j in jobs} == before and len(world.pulls) == 2


def test_your_own_words_if_only_one_repo_is_meant(world):
    world.says = parts(shop="something else")
    world.say("good work in me/shop is needed")
    job = coding(world)[0]
    assert (job["repo"], job["task"]) == ("me/shop", "good work in me/shop is needed")
    world.history.clear()
    models = len(world.asked)
    world.say("please do a good thing here")
    assert coding(world)[0]["repo"] == "demo" and len(world.asked) == models, "no name, so the default repo"


def test_repos_it_does_not_have(world):
    world.says = {**parts(shop="good"), "missing": ["pay`ments"]}
    answer = world.say("Fix me/shop and also payments please")
    assert "no repo called `pay'ments`" in answer and coding(world)[0]["task"] == "good"
    world.says = {"parts": [], "missing": ["payments"]}
    assert "no repo called `payments`" in world.say("/new like me/shop but in payments")
    assert len(coding(world)) == 1


@pytest.mark.parametrize("says", ["nonsense", {"parts": []}, {"parts": [{"repo": "other/thing", "task": "good"}], "missing": []},
                                  {"parts": [{"repo": "me/shop", "task": " "}], "missing": []}, {"parts": 3, "missing": []}])
def test_a_useless_answer_starts_nothing(world, says):
    world.says = says
    assert "could not tell which repo" in world.say("Fix the bug in me/shop and me/tools")
    assert coding(world) == []


def test_after_a_review_by_link(world):
    first = world.server.wait(world.server.call("/jobs", {"repo": "fixed", "task": "good"})["id"])
    world.say(f"status {first['id']}")
    foreign = {"repo": "other/thing", "number": 2, "state": "open", "head": "theirs", "title": "x", "body": "", "html_url": "https://github.com/other/thing/pull/2"}
    world.pulls.append(foreign)
    git = str(world.web / "other/thing.git")
    sh("git", "--git-dir", git, "branch", "theirs", "main")
    sh("git", "--git-dir", git, "update-ref", "refs/pull/2/head", "theirs")
    assert "reviewing" in world.say("do a code review on https://github.com/other/thing/pull/2")
    count = len(coding(world))
    for about_it in ("fix that problem", "please fix them all now"):
        assert "cannot change `other/thing`" in world.say(about_it)
    assert len(coding(world)) == count
    world.say("more options for the thing we made")
    job = coding(world)[0]
    assert (job["repo"], job["parent_id"]) == ("fixed", first["id"]) and "not with the review" in job["start_note"]


def test_a_restart_remembers_the_repos(world):
    job = world.server.call("/jobs", {"repo": "me/shop", "task": "slowgood"})["id"]
    world.server.until(job, "running")
    world.server.stop()
    world.down = True
    world.server.start()
    assert world.server.wait(job)["status"] == "succeeded"
    assert "me/shop" in world.server.call("/repos")


def test_no_write_access_is_noticed_before_the_work(tmp_path, monkeypatch):
    hub, seen = github.GitHub(tmp_path, tmp_path / "token"), []

    async def git(copy, *args):
        seen.append(args)
        raise github.GitHubError("The requested URL returned error: 403")
    monkeypatch.setattr(hub, "_git", git)
    with pytest.raises(github.GitHubError, match="may not change me/shop. Give it access at"):
        asyncio.run(hub.check_access("me/shop", "j1"))
    assert "--dry-run" in seen[0], "nothing may be sent"


@pytest.mark.parametrize("text, found", [
    ("fix it in webshop", ["me/webshop"]), ("WEBSHOP: go", ["me/webshop"]), ("see https://github.com/me/webshop/pull/3", ["me/webshop"]),
    ("the webshop-old repo and mywebshop", []), ("play and me/webshop", ["play", "me/webshop"]), ("agent-playground", ["play"]), ("nothing", []),
    ("go ahead, write a go program", []), ("fix me/go", ["me/go"]), ("in the `go` repo", ["me/go"]), ("use repo go here", ["me/go"]), ("a go repository", ["me/go"]), ("play it", ["play"])])
def test_names_in_a_message(text, found):
    repos = {"play": Repo(test_command="x", github="me/agent-playground"), "me/webshop": Repo(test_command="x", github="me/webshop"), "me/go": Repo(test_command="", github="me/go", found=True)}
    assert split.named(repos, text) == found


def test_a_name_must_be_clear():
    repos = {n: Repo(test_command="", github=n, found=True) for n in ("a/x", "b/x", "a/y")}
    assert (split.find(repos, "x"), split.find(repos, "a/x"), split.find(repos, "Y"), split.find(repos, "z")) == (None, "a/x", "a/y", None)


@pytest.mark.parametrize("value", ["me/*", ["*"], ["*/*"], ["me"], ["me/.."], [3]])
def test_wrong_patterns_are_refused(value):
    with pytest.raises(ValueError, match="more_repos"):
        config.Config(more_repos=value)


def test_what_github_lists(tmp_path, monkeypatch):
    hub = github.GitHub(tmp_path, tmp_path / "token")
    monkeypatch.setattr(hub, "request", lambda *_: [listed("me/a"), listed("me/b", push=False), listed("me/c", archived=True), listed("me/d", description=None, fork=True)])
    assert hub.repos() == [{"name": "me/a", "branch": "main", "about": "About me/a", "fork": False}, {"name": "me/d", "branch": "main", "about": "", "fork": True}]


def test_forks_only_by_name(world):
    world.server.stop()
    world.listed += [listed("me/go", fork=True), listed("me/buck", fork=True)]
    path = world.server.folder / "config.local.toml"
    path.write_text(path.read_text().replace('["me/*"]', '["me/*", "me/buck"]'))
    world.server.start()
    for _ in range(50):
        if "me/buck" in (repos := world.server.call("/repos")):
            break
        time.sleep(0.1)
    assert "me/buck" in repos and "me/go" not in repos


def test_ordinary_words_go_to_the_default_repo(world):
    world.say("please write a tools shop for good")
    job = world.server.call("/jobs")[0]
    assert job["repo"] == "demo" and world.asked == []
    world.say("tools: please do some good")
    assert coding(world)[0]["repo"] == "me/tools"
    world.history.clear()
    world.says = {**parts(shop="good"), "missing": ["tools"]}
    assert "not sure that you mean the repo `me/tools`" in world.say("Do it in me/shop, and something with tools")
