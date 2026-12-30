"""Pull requests, tested against a stand-in for GitHub. Nothing touches a real account."""
import json
import os
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from test_dispatcher import Server, sh

from dispatcher import github
from dispatcher.config import Repo


class FakeGitHub:
    def __init__(self, folder):
        self.pulls, self.logins, self.down, self.slow, self.no_drafts = [], set(), False, 0, False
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
                fake.logins.add(self.headers["Authorization"])
                time.sleep(fake.slow)
                if fake.down:
                    return self.answer(503, {"message": "down"})
                self.answer(200, [p for p in fake.pulls if f"head=me%3A{p['head'].replace('/', '%2F')}&" in self.path])

            def do_POST(self):
                new = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if new["draft"] and fake.no_drafts:
                    return self.answer(422, {"message": "Draft pull requests are not supported"})
                new["html_url"] = f"https://github.example/me/demo/pull/{len(fake.pulls) + 1}"
                fake.pulls.append(new)
                self.answer(201, new)
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def branches(self):
        return sh("git", "--git-dir", str(self.git), "for-each-ref", "--format=%(refname:short)").split()

    def show(self, what):
        return sh("git", "--git-dir", str(self.git), "show", "-s", "--format=%an|%s|%P", what).strip()


@pytest.fixture
def hub(tmp_path):
    fake = FakeGitHub(tmp_path)
    server = Server(tmp_path, source='github = "me/demo"',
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
