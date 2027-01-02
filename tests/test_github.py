"""Pull requests, tested against a stand-in for GitHub. Nothing touches a real account."""
import json
import os
import re
import signal
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from test_dispatcher import Server, sh

from dispatcher import github, results
from dispatcher.config import Repo


class FakeGitHub:
    def __init__(self, folder):
        self.pulls, self.logins, self.down, self.slow, self.no_drafts = [], set(), False, 0, False
        self.comments, self.no_comments = [], False
        self.reviews, self.picky, self.no_reviews = [], False, False
        self.web = folder / "web"
        self.git = self.web / "me/demo.git"
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def answer(self, code, body):
                raw = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                self.path = self.path.replace("/repos/else/where/", "/repos/me/demo/")  # a second name for the same repo
                fake.logins.add(self.headers["Authorization"])
                time.sleep(fake.slow)
                if fake.down:
                    return self.answer(503, {"message": "down"})
                if m := re.fullmatch(r"/repos/me/demo/pulls/(\d+)", self.path):
                    p = fake.pulls[int(m[1]) - 1]
                    return self.answer(200, {**p, "base": {"ref": "main", "sha": fake.sha("main")}, "head": {
                        "ref": p["head"], "repo": {"full_name": "me/demo"}, "sha": fake.sync(int(m[1]), p["head"])}})
                if m := re.fullmatch(r"/repos/me/demo/pulls/(\d+)/reviews\?per_page=100&page=(\d+)", self.path):
                    page = int(m[2])
                    return self.answer(200, [r for n, r in fake.reviews if n == int(m[1])][100 * (page - 1):100 * page])
                if m := re.match(r"/repos/me/demo/issues/(\d+)/comments\?", self.path):
                    page = int(re.search(r"[?&]page=(\d+)", self.path)[1]) if "&page=" in self.path else 1
                    return self.answer(200, [c for n, c in fake.comments if n == int(m[1])][100 * (page - 1):100 * page])
                self.answer(200, [p for p in fake.pulls if f"head=me%3A{p['head'].replace('/', '%2F')}&" in self.path])

            def do_POST(self):
                self.path = self.path.replace("/repos/else/where/", "/repos/me/demo/")  # a second name for the same repo
                new = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/graphql":
                    if fake.no_drafts:
                        return self.answer(200, {"errors": [{"message": "no"}]})
                    fake.pulls[int(new["variables"]["id"]) - 1]["draft"] = True
                    return self.answer(200, {"data": {}})
                if m := re.fullmatch(r"/repos/me/demo/pulls/(\d+)/reviews", self.path):
                    if fake.no_reviews:
                        return self.answer(403, {"message": "Resource not accessible by personal access token"})
                    if fake.picky and new.get("comments"):
                        return self.answer(422, {"message": "Line could not be resolved"})
                    new["html_url"] = f"https://github.example/me/demo/pull/{m[1]}#review-{len(fake.reviews) + 1}"
                    fake.reviews.append((int(m[1]), new))
                    return self.answer(200, new)
                if m := re.fullmatch(r"/repos/me/demo/issues/(\d+)/comments", self.path):
                    if fake.no_comments:
                        return self.answer(403, {"message": "no"})
                    fake.comments.append((int(m[1]), new))
                    return self.answer(201, new)
                if new["draft"] and fake.no_drafts:
                    return self.answer(422, {"message": "Draft pull requests are not supported"})
                new["html_url"] = f"https://github.example/me/demo/pull/{len(fake.pulls) + 1}"
                new |= {"number": len(fake.pulls) + 1, "node_id": str(len(fake.pulls) + 1), "state": "open"}
                fake.pulls.append(new)
                self.answer(201, new)

            def do_PATCH(self):
                pull = fake.pulls[int(self.path.rsplit("/", 1)[1]) - 1]
                pull |= json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.answer(200, pull)
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def sha(self, name):
        return sh("git", "--git-dir", str(self.git), "rev-parse", name).strip()

    def sync(self, number, branch):
        """GitHub keeps a copy of every pull request under refs/pull, even after its branch is gone."""
        if branch in self.branches():
            sh("git", "--git-dir", str(self.git), "update-ref", f"refs/pull/{number}/head", branch)
        return self.sha(f"refs/pull/{number}/head")

    def branches(self):
        return sh("git", "--git-dir", str(self.git), "for-each-ref", "--format=%(refname:short)", "refs/heads").split()

    def show(self, what):
        return sh("git", "--git-dir", str(self.git), "show", "-s", "--format=%an|%s|%P", what).strip()


@pytest.fixture
def hub(tmp_path, request):
    fake = FakeGitHub(tmp_path)
    if local := getattr(request, "param", ""):
        (tmp_path / "config.local.toml").write_text(local)
    server = Server(tmp_path, source='github = "me/demo"', repo='review = "manual"',
                    sandbox=f'github_api = "http://127.0.0.1:{fake.http.server_port}"\ngithub_web = "file://{fake.web}"')
    fake.git.parent.mkdir(parents=True)
    sh("git", "clone", "-q", "--bare", str(tmp_path / "repo"), str(fake.git))
    token = tmp_path / "data/github-token"
    token.write_text("github_pat_test")
    token.chmod(0o600)
    yield SimpleNamespace(fake=fake, server=server, token=token)
    server.stop()
    fake.http.shutdown()
    assert not server.containers()


def test_good_work_becomes_a_pull_request(hub):
    job = hub.server.wait(hub.server.submit("mention: please\nmore text"))
    assert (job["status"], job["pr_error"]) == ("succeeded", None), job
    [pull] = hub.fake.pulls
    assert job["pr_url"] == pull["html_url"]
    assert (pull["title"], pull["base"], pull["head"], pull["draft"]) == (
        "mention: please", "main", f"agent/{job['id']}", False)
    # Everything the agent said sits inside a code block it cannot break out of.
    assert "````text\n@someone fixes #1" in pull["body"]
    # One commit by the dispatcher, on top of main; the agent's own commits are not pushed.
    author, subject, parent = hub.fake.show(pull["head"]).split("|")
    assert (author, subject) == ("agent-sandbox", "mention: please")
    assert parent == sh("git", "--git-dir", str(hub.fake.git), "rev-parse", "main").strip()
    assert sorted(hub.fake.branches()) == [f"agent/{job['id']}", "main"]
    assert hub.fake.logins == {"Bearer github_pat_test"}


def test_jobs_start_from_the_newest_code(hub):
    assert hub.server.wait(hub.server.submit("good"))["pr_url"]
    work = hub.server.folder / "work"
    sh("git", "clone", "-q", str(hub.fake.git), str(work))
    (work / "new.txt").write_text("new")
    sh("git", "add", "-A", cwd=work)
    sh("git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "newer", cwd=work)
    sh("git", "push", "-q", "origin", "main", cwd=work)
    job = hub.server.wait(hub.server.submit("good"))
    files = sh("git", "--git-dir", str(hub.fake.git), "ls-tree", "--name-only", f"agent/{job['id']}")
    assert "new.txt" in files


def test_doubtful_work_is_a_draft_and_failures_wait_for_you(hub):
    flagged, failed = (hub.server.submit(t) for t in ("badtests", "lie"))
    assert hub.server.wait(flagged)["pr_url"] and hub.fake.pulls[0]["draft"]
    job = hub.server.wait(failed)
    assert job["status"] == "tests_failed" and not job["pr_url"] and len(hub.fake.pulls) == 1
    hub.fake.no_drafts = True
    assert hub.server.call(f"/jobs/{failed}/pr", method="POST")["pr_url"]
    assert hub.fake.pulls[1]["title"].startswith("[Check carefully]") and "FAIL" in hub.fake.pulls[1]["body"]


def test_a_breaking_change_becomes_a_normal_pull_request_that_says_so(hub):
    job = hub.server.wait(hub.server.submit("breaking"))
    [pull] = hub.fake.pulls
    assert job["pr_url"] and not pull["draft"]
    assert "**The original tests FAIL.** The tests as changed by the agent pass" in pull["body"] and "Edited: tests/check.sh." in pull["body"]
    assert follow(hub, job, "more")["pr_url"] and not pull["draft"], "the old tests do not block follow-ups either"
    assert "original tests FAIL" in hub.fake.comments[-1][1]["body"]


def test_workflow_changes_are_never_pushed(hub):
    job = hub.server.wait(hub.server.submit("workflow"))
    assert job["status"] == "succeeded" and ".github/" in job["pr_error"]
    assert hub.fake.branches() == ["main"] and not hub.fake.pulls


def test_errors_can_be_retried_without_duplicates(hub):
    hub.fake.down = True
    job_id = hub.server.submit("good")
    job = hub.server.wait(job_id)
    assert job["status"] == "succeeded" and "503" in job["pr_error"]
    hub.fake.down = False
    for _ in range(2):
        job = hub.server.call(f"/jobs/{job_id}/pr", method="POST")
        assert job["pr_url"] and not job["pr_error"]
    assert len(hub.fake.pulls) == 1


def test_restart_while_publishing(hub):
    hub.fake.slow = 3
    job_id = hub.server.submit("good")
    hub.server.until(job_id, "publishing")
    time.sleep(1)
    hub.server.stop(signal.SIGKILL)
    hub.fake.slow = 0
    hub.server.start()
    assert hub.server.wait(job_id)["pr_url"] and len(hub.fake.pulls) == 1


def test_jobs_wait_for_a_safe_token(hub):
    hub.token.chmod(0o644)
    job_id = hub.server.submit("good")
    time.sleep(1)
    assert "chmod 600" in hub.server.call("/health")["waiting_reason"]
    os.unlink(hub.token)
    time.sleep(4)
    assert "github-token" in hub.server.call("/health")["waiting_reason"]
    assert hub.server.call(f"/jobs/{job_id}")["status"] == "queued"
    hub.server.call(f"/jobs/{job_id}/cancel", method="POST")


@pytest.mark.parametrize("settings", [
    {}, {"path": "x", "github": "a/b"}, {"github": "a"}, {"github": "../b"}, {"github": "a/.."},
    {"github": "a/b/c"}, {"github": "a/b", "branch": "--force"}])
def test_mistakes_in_settings_are_caught(settings):
    with pytest.raises(ValueError):
        Repo(test_command="true", **settings)


def test_long_titles_are_shortened():
    assert len(github.title("x " * 200)) <= 70


def test_the_agent_names_its_change(hub):
    first = hub.server.wait(hub.server.submit("titled Add a [skip ci] base converter for @someone, fixes #1"))
    [pull] = hub.fake.pulls
    assert pull["title"] == "Add a skip ci base converter for someone, fixes 1", first
    assert log(hub, pull["head"])[0] == pull["title"]
    assert first["summary"] == "all done" and "PR title" not in pull["body"].split("## Checks")[1]


def test_a_reply_is_not_the_title(hub):
    asked = hub.server.wait(hub.server.submit("ask me"))
    done = follow(hub, asked, "answer 1")
    assert done["status"] == "succeeded"
    [pull] = hub.fake.pulls
    assert pull["title"] == "ask me" and "```text\nask me\n\nanswer 1\n```" in pull["body"]
    review = hub.server.wait(hub.server.call("/reviews", {"target": done["id"]})["id"])
    told = hub.server.folder / f"data/jobs/{review['id']}/attempt-1/in/request.txt"
    assert told.read_text() == "ask me\n\nanswer 1\n", "the reviewer knows what was asked for as well"


@pytest.mark.parametrize("name, shown", [
    (None, "the task"), ("", "the task"), ("[]", "the task"), ("x" * 500, "x" * 67 + "..."), ("Support C# and C++", "Support C# and C++"),
    ("Fixes https://github.com/a/b/issues/1", "Fixes https github.com/a/b/issues/1"), ("Close GH-12, a/b#3", "Close 12, a/b 3"),
    ("Add\u202e x\u200b\x00\ny", "Add x y"), ("Use ghp_" + "a" * 36, "Use removed: a GitHub token")])
def test_titles_from_the_agent_do_nothing(name, shown):
    assert github.heading({"title": name, "task": "the task\nmore"}) == shown


@pytest.mark.parametrize("text, parts", [
    (None, (None, None)), ("done", ("done", None)), ("PR title: Add x", (None, "Add x")), ("done\n\n`PR title: Add x`\n", ("done", "Add x")),
    ("done\n**PR title:** Add x", ("done", "Add x")), ("done\n**PR title**: Add x", ("done", "Add x")), ("done\nPR title:", ("done", None)),
    ("PR title: Fix `__init__`", (None, "Fix __init__")),
    ("PR title: Add x\nmore", ("PR title: Add x\nmore", None))])
def test_the_title_is_the_last_line(text, parts):
    assert results.split_title(text) == parts


def follow(hub, parent, task):
    return hub.server.wait(hub.server.submit(task, parent_id=parent["id"]))


def push(hub, branch, name):
    """You add a file to a branch on GitHub yourself."""
    work = hub.server.folder / f"work-{name}"
    sh("git", "clone", "-q", "-b", branch, str(hub.fake.git), str(work))
    (work / name).write_text("mine")
    sh("git", "add", "-A", cwd=work)
    sh("git", "-c", "user.name=you", "-c", "user.email=t@example.invalid", "commit", "-qm", f"add {name}", cwd=work)
    sh("git", "push", "-q", "origin", branch, cwd=work)


def log(hub, branch):
    return sh("git", "--git-dir", str(hub.fake.git), "log", "--format=%s", branch).splitlines()


def files(hub, branch):
    return sh("git", "--git-dir", str(hub.fake.git), "ls-tree", "-r", "--name-only", branch).split()


def test_follow_ups_update_the_pull_request(hub):
    first = hub.server.wait(hub.server.submit("good"))
    [pull] = hub.fake.pulls
    pull["title"] = "Your title"
    push(hub, pull["head"], "yours.txt")
    second = follow(hub, first, "more")
    assert (second["status"], second["pr_url"], second["pr_error"]) == ("succeeded", first["pr_url"], None), second
    assert log(hub, pull["head"]) == ["more", "add yours.txt", "good", "start"], "your commit is kept"
    # The code on main moves on, and you merge it into the pull request.
    push(hub, "main", "newer.txt")
    work = hub.server.folder / "work-yours.txt"
    sh("git", "-c", "user.name=y", "-c", "user.email=t@example.invalid", "pull", "-q", "--no-rebase", "origin", pull["head"], cwd=work)
    sh("git", "-c", "user.name=y", "-c", "user.email=t@example.invalid", "pull", "-q", "--no-rebase", "--no-edit", "origin", "main", cwd=work)
    sh("git", "push", "-q", "origin", "HEAD", cwd=work)
    third = follow(hub, second, "more still")
    assert third["pr_url"] == first["pr_url"]
    assert third["base_commit"] == sh("git", "--git-dir", str(hub.fake.git), "rev-parse", "main").strip()
    assert "newer.txt" in files(hub, pull["head"]) and "newer.txt" not in hub.server.call(f"/jobs/{third['id']}/diff")
    assert len(hub.fake.pulls) == 1 and (pull["title"], pull["draft"]) == ("Your title", False)
    assert [n for n, _ in hub.fake.comments] == [1, 1] and "more still" in hub.fake.comments[1][1]["body"]


@pytest.mark.parametrize("no_drafts", [False, True])
def test_doubtful_follow_ups_make_it_a_draft(hub, no_drafts):
    first = hub.server.wait(hub.server.submit("good"))
    hub.fake.no_drafts = no_drafts
    assert follow(hub, first, "badtests")["pr_url"]
    [pull] = hub.fake.pulls
    assert pull["title"].startswith("[Check carefully]") if no_drafts else pull["draft"]


def test_after_a_merge_a_new_pull_request_starts_from_main(hub):
    first = hub.server.wait(hub.server.submit("more"))
    first = hub.server.call(f"/jobs/{first['id']}/pr", method="POST")
    hub.fake.pulls[0]["state"] = "closed"
    push(hub, "main", "newer.txt")
    second = follow(hub, first, "lie")
    assert second["status"] == "tests_failed" and second["pr_number"] is None
    third = follow(hub, second, "good")  # keeps the unpublished work, and does not go back to the old pull request
    assert third["pr_number"] == 2 and log(hub, hub.fake.pulls[1]["head"]) == ["good", "add newer.txt", "start"], third
    assert len(log(hub, hub.fake.pulls[0]["head"])) == 2, "the merged branch is left alone"


def test_failed_follow_ups_are_continued_but_not_published(hub):
    first = hub.server.wait(hub.server.submit("good"))
    second = follow(hub, first, "badtests")  # still passes the original tests, but with a warning
    third = follow(hub, second, "lie")
    head = hub.fake.pulls[0]["head"]
    assert (third["status"], third["pr_url"]) == ("tests_failed", None) and len(log(hub, head)) == 3
    fourth = follow(hub, third, "more")
    assert fourth["status"] == "tests_failed", "it continued from the failed work, not from the pull request"
    fifth = follow(hub, fourth, "good")
    assert fifth["pr_url"] == first["pr_url"] and log(hub, head)[0] == "good" and "b.txt" in files(hub, head), fifth


def test_refused_files_stay_refused(hub):
    first = hub.server.wait(hub.server.submit("workflow"))
    second = follow(hub, first, "more")
    assert ".github/" in second["pr_error"] and hub.fake.branches() == ["main"], second


def test_commits_made_meanwhile_are_not_overwritten(hub):
    first = hub.server.wait(hub.server.submit("good"))
    [pull] = hub.fake.pulls
    job = hub.server.submit("slowmore", parent_id=first["id"])
    hub.server.until(job, "running")
    while not hub.server.containers():
        time.sleep(0.1)
    push(hub, pull["head"], "yours.txt")
    job = hub.server.wait(job)
    assert job["status"] == "succeeded" and "new commits" in job["pr_error"], job
    again = follow(hub, job, "recall")
    assert again["pr_url"] and log(hub, pull["head"])[:2] == ["recall", "add yours.txt"]
    assert "last changes were not added" in str(hub.server.call(f"/jobs/{again['id']}/progress"))


def test_push_races_and_retries(hub):
    first = hub.server.wait(hub.server.submit("good"))
    [pull] = hub.fake.pulls
    hub.fake.no_comments = True
    job = follow(hub, first, "more")
    assert "403" in job["pr_error"] and len(log(hub, pull["head"])) == 3
    push(hub, pull["head"], "yours.txt")
    hub.fake.no_comments = False
    for _ in range(2):  # the commit is already there, so only the comment is added
        assert hub.server.call(f"/jobs/{job['id']}/pr", method="POST")["pr_url"]
    assert len(hub.fake.comments) == 1 and len(log(hub, pull["head"])) == 4
    # New commits, or a merge, after the agent started: nothing is added.
    late = follow(hub, job, "lie")
    push(hub, pull["head"], "later.txt")
    assert "new commits" in hub.server.call(f"/jobs/{late['id']}/pr", method="POST")["pr_error"]
    pull["state"] = "closed"
    assert "merged or closed" in hub.server.call(f"/jobs/{late['id']}/pr", method="POST")["pr_error"]
    assert log(hub, pull["head"])[0] == "add later.txt"


def test_updates_are_explained_once_on_a_busy_pull_request(hub):
    first = hub.server.wait(hub.server.submit("good"))
    hub.fake.comments += [(1, {"body": "chatter"})] * 250
    job = follow(hub, first, "more")
    assert len(hub.fake.comments) == 251
    db = sqlite3.connect(hub.server.folder / "data/jobs.db", timeout=10)
    db.execute("UPDATE jobs SET pr_url=NULL WHERE id=?", (job["id"],))  # as if it stopped just before saving
    db.commit()
    db.close()
    assert hub.server.call(f"/jobs/{job['id']}/pr", method="POST")["pr_url"]
    assert len(hub.fake.comments) == 251


def test_github_being_down_does_not_lose_the_pull_request(hub):
    first = hub.server.wait(hub.server.submit("good"))
    hub.fake.down = True
    second = follow(hub, first, "more")
    assert second["status"] == "failed" and "503" in second["detail"]
    hub.fake.down = False
    assert follow(hub, second, "more")["pr_url"] == first["pr_url"]


def test_restart_while_updating(hub):
    first = hub.server.wait(hub.server.submit("good"))
    hub.fake.slow = 3
    job = hub.server.submit("more", parent_id=first["id"])
    hub.server.until(job, "publishing")
    time.sleep(4)
    hub.server.stop(signal.SIGKILL)
    hub.fake.slow = 0
    hub.server.start()
    assert hub.server.wait(job)["pr_url"] == first["pr_url"]
    assert len(log(hub, hub.fake.pulls[0]["head"])) == 3 and len(hub.fake.comments) == 1
