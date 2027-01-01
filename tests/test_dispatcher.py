"""End-to-end tests: a real dispatcher and real containers, with a scripted agent.

Run: docker build -t agent-sandbox:fake tests/fake-agent && .venv/bin/pytest -n 6 tests
To test from another folder or with another image, see "Tests" in the README.
"""
import json
import os
import random
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
IMAGE = os.environ.get("TEST_IMAGE", "agent-sandbox:fake")
# Must be the folder that the running internet proxy uses.
INTERNET_DIR = Path(os.environ.get("TEST_INTERNET_DIR", ROOT / "data/internet"))


def sh(*args, **kw):
    return subprocess.run(args, check=True, capture_output=True, text=True, **kw).stdout


def free_port():
    """A port that stays free until the server starts, also when a test restarts it.

    Not one that the system chooses: those come from the range for outgoing connections (32768 and up on Linux), so any
    connection on this computer could take it in between.
    """
    while True:
        port = random.randrange(20000, 32000)
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                pass


class Server:
    def __init__(self, folder, **limits):
        self.folder, self.instance = folder, "test-" + uuid.uuid4().hex[:8]
        self.port = free_port()
        repo = folder / "repo"
        (repo / "tests").mkdir(parents=True)
        (repo / "app.txt").write_text("broken\n")
        (repo / "tests/check.sh").write_text("grep -qx fixed app.txt && test ! -e tests/extra\n")
        sh("git", "init", "-q", "-b", "main", cwd=repo)
        sh("git", "add", "-A", cwd=repo)
        sh("git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "start", cwd=repo)
        self.configure(**limits)
        self.start()

    def configure(self, model_url="http://127.0.0.1:8000/v1/models", test_command="sh tests/check.sh",
                  setup_command="", repo="", source='path = "repo"', sandbox="", **limits):
        limits = {"max_running": 2, "memory": "256m", "cpus": 1, "min_free_memory_gb": 1, "max_repairs": 0, **limits}
        text = f'[server]\nport = {self.port}\n[limits]\n'
        text += "".join(f"{k} = {json.dumps(v)}\n" for k, v in limits.items())
        text += (f'[sandbox]\ninstance = "{self.instance}"\nimage = "{IMAGE}"\ninternet_dir = "{INTERNET_DIR}"\nmodel_url = "{model_url}"\n'
                 f'{sandbox}\n[repos.demo]\n{source}\ntest_command = {json.dumps(test_command)}\ntests_path = "tests"\n'
                 f'setup_command = {json.dumps(setup_command)}\n{repo}\n')
        (self.folder / "config.toml").write_text(text)

    def start(self):
        self.log = open(self.folder / "server.log", "a")
        self.proc = subprocess.Popen([sys.executable, "-m", "dispatcher", str(self.folder / "config.toml")],
                                     cwd=ROOT, stdout=self.log, stderr=self.log)
        for _ in range(100):
            try:
                self.token = (self.folder / "data/token").read_text().strip()
                return self.call("/health")
            except (OSError, urllib.error.URLError):
                time.sleep(0.1)
        raise AssertionError((self.folder / "server.log").read_text())

    def stop(self, sig=signal.SIGTERM):
        self.proc.send_signal(sig)
        self.proc.wait(15)

    def containers(self):
        return sh("docker", "ps", "-aq", "--filter", f"name=^{self.instance}-").split()

    def call(self, path, body=None, method=None, token=None):
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method,
                                   data=json.dumps(body).encode() if body is not None else None,
                                   headers={"Authorization": f"Bearer {token or self.token}",
                                            "Content-Type": "application/json"})
        with urllib.request.urlopen(r, timeout=70) as f:
            raw = f.read().decode()
            return json.loads(raw) if f.headers.get_content_type() == "application/json" else raw

    def submit(self, task, **kw):
        return self.call("/jobs", {"repo": "demo", "task": task, **kw})["id"]

    def wait(self, job_id):
        return self.call(f"/jobs/{job_id}?wait_s=45")

    def until(self, job_id, status):
        for _ in range(150):
            if (j := self.call(f"/jobs/{job_id}"))["status"] == status:
                return j
            time.sleep(0.1)
        raise AssertionError(f"never reached {status}: {j}")


@pytest.fixture
def server(tmp_path, request):
    s = Server(tmp_path, **getattr(request, "param", {}))
    yield s
    if s.proc.poll() is None:
        s.stop()
    left = s.containers()
    if left:
        subprocess.run(["docker", "rm", "-f", *left], capture_output=True)
    assert not left, "sandboxes were left behind"


def limits(**kw):
    return pytest.mark.parametrize("server", [kw], indirect=True)


@pytest.mark.parametrize("task", ["good", "branch"])
def test_good_work_succeeds(server, task):
    job = server.wait(server.submit(task))
    assert job["status"] == "succeeded", job
    assert (job["files_changed"], job["lines_added"], job["lines_removed"], job["warnings"]) == (1, 1, 1, [])
    assert "+fixed" in server.call(f"/jobs/{job['id']}/diff")
    assert (job["input_tokens"], job["output_tokens"]) == (105, 11)
    assert (server.folder / "repo/app.txt").read_text() == "broken\n", "your own repo must not change"
    assert server.call("/stats")["success_rate"] == 1


@pytest.mark.parametrize("task,status,detail", [
    ("lie", "tests_failed", "code 1"), ("nothing", "no_changes", "without changing"),
    ("crash", "failed", "model exploded"), ("memory", "failed", "out of memory"),
    ("forge", "failed", "could not be read")])
def test_bad_endings_are_reported(server, task, status, detail):
    job = server.wait(server.submit(task))
    assert job["status"] == status and detail in job["detail"], job


def test_edited_tests_that_pass_are_accepted_but_always_mentioned(server):
    changed, cheated = (server.submit(t) for t in ("breaking", "cheat"))
    job = server.wait(changed)
    assert (job["status"], job["old_tests_failed"], job["warnings"], job["detail"]) == ("succeeded", 1, [], None), job
    assert "original tests FAIL" in job["tests_note"] and job["tests_note"].endswith("Edited: tests/check.sh.")
    assert "agent's own tests" in server.call(f"/jobs/{changed}/log")
    job = server.wait(cheated)
    assert (job["status"], job["old_tests_failed"]) == ("succeeded", 1) and "tests/check.sh" in job["tests_note"], job
    [warning] = job["warnings"]
    assert "conftest.py" in warning


def test_new_settings_in_a_test_folder_are_flagged_if_the_old_tests_fail(server):
    [warning] = server.wait(server.submit("sneaky settings"))["warnings"]
    assert "tests/conftest.py" in warning


def test_edited_tests_must_pass(server):
    job = server.wait(server.submit("half breaking"))
    assert job["status"] == "tests_failed" and "passes neither" in job["tests_note"], job


def test_new_tests_are_welcome_but_edits_are_flagged(server):
    added, edited = (server.submit(t) for t in ("newtests", "badtests"))
    job = server.wait(added)
    assert (job["status"], job["warnings"], job["tests_note"]) == ("succeeded", [], None), job
    assert "agent's own tests" in server.call(f"/jobs/{added}/log")
    job = server.wait(edited)
    assert (job["status"], len(job["warnings"]), job["old_tests_failed"]) == ("succeeded", 1, 0), job
    assert "original ones pass" in job["tests_note"]
    job = server.wait(server.submit("one more test"))
    assert (job["status"], job["tests_note"]) == ("succeeded", None), "adding to a test file needs no notice"


@limits(setup_command="pip install -q six", test_command="python3 -c 'import six' && sh tests/check.sh")
def test_packages_are_installed_for_the_check(server):
    job = server.wait(server.submit("good"))
    assert (job["status"], job["files_changed"]) == ("succeeded", 1), job


@limits(setup_command="echo no such package; exit 7")
def test_failed_setup_is_explained(server):
    job = server.wait(server.submit("good"))
    assert job["status"] == "failed" and "no such package" in job["detail"] and not job["steps"], job


@limits(repo='internet = "allowlist"\nallowed_sites = ["example.com"]')
def test_allowed_sites(server):
    job = server.wait(server.submit("online"))
    assert job["status"] == "succeeded", job
    assert job["warnings"] == ["The agent tried sites that were blocked: example.org"]
    sites = server.call(f"/jobs/{job['id']}/sites")
    assert (sites["allowed"], sites["blocked"]) == ({"example.com": 1}, {"example.org": 1})
    assert not list(INTERNET_DIR.glob(f"*/{job['id']}*")), "access must end with the job"


def test_no_internet_by_default(server):
    job = server.wait(server.submit("online"))
    assert job["status"] in ("no_changes", "tests_failed"), job
    assert server.call(f"/jobs/{job['id']}/sites")["allowed"] == {}


def test_hostile_result_files(server):
    job = server.wait(server.submit("steal"))
    secret = Path("/etc/hostname").read_text().strip()
    assert job["status"] == "failed" and secret not in json.dumps(job)
    assert secret not in server.call(f"/jobs/{job['id']}/log")
    assert server.call(f"/jobs/{job['id']}/progress")["steps"] == 0


@pytest.mark.parametrize("server,given", [({"coding_thinking": 1234}, "[1234]"), ({"coding_thinking": 0}, "[null]")], indirect=["server"])
def test_thinking_is_limited_as_set(server, given):
    assert server.wait(server.submit("thinker"))["summary"] == f"budget {given}"


@limits(stuck_s=4)
def test_stuck(server):
    assert server.wait(server.submit("silent"))["status"] == "stuck"


@limits(max_output_mb=10)
def test_output_limit(server):
    job = server.wait(server.submit("flood"))
    assert job["status"] == "failed" and "10 MB" in job["detail"]


def test_timeout(server):
    job = server.wait(server.submit("busy", timeout_s=10))
    assert job["status"] == "timed_out" and job["agent_seconds"] < 25, job


@limits(max_running=1)
def test_queue_order_and_cancel(server):
    first, second, third = (server.submit(t) for t in ("busy", "good", "good"))
    server.until(first, "running")
    time.sleep(1)
    assert [server.call(f"/jobs/{j}")["status"] for j in (second, third)] == ["queued", "queued"]
    assert server.call(f"/jobs/{second}/cancel", method="POST")["status"] == "cancelled"
    server.call(f"/jobs/{first}/cancel", method="POST")
    assert server.wait(first)["status"] == "cancelled"
    assert server.wait(third)["status"] == "succeeded"
    assert server.call(f"/jobs/{second}")["attempts"] == 0


def test_two_jobs_run_together(server):
    ids = [server.submit("slowgood") for _ in range(3)]
    server.until(ids[1], "running")
    assert server.call(f"/jobs/{ids[0]}")["status"] == "running"
    assert server.call(f"/jobs/{ids[2]}")["status"] == "queued"
    assert [server.wait(i)["status"] for i in ids] == ["succeeded"] * 3


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGKILL])
def test_restart_keeps_the_running_job(server, sig):
    job_id = server.submit("slowgood")
    server.until(job_id, "running")
    while not server.containers():
        time.sleep(0.1)
    time.sleep(0.5)
    server.stop(sig)
    server.start()
    job = server.wait(job_id)
    assert (job["status"], job["attempts"]) == ("succeeded", 1), job


@limits(test_command="sleep 4; sh tests/check.sh")
@pytest.mark.parametrize("task,wait", [("good", 1), ("cheat", 6)])  # 6: while the agent's version of the tests runs
def test_restart_while_checking(server, task, wait):
    job_id = server.submit(task)
    server.until(job_id, "verifying")
    time.sleep(wait)
    server.stop(signal.SIGKILL)
    server.start()
    job = server.wait(job_id)
    assert (job["status"], job["old_tests_failed"], len(job["warnings"])) == ("succeeded", int(task == "cheat"), int(task == "cheat")), job


@limits(test_command="sleep 60")
def test_cancel_while_checking(server):
    job_id = server.submit("good")
    server.until(job_id, "verifying")
    time.sleep(1)
    server.call(f"/jobs/{job_id}/cancel", method="POST")
    assert server.wait(job_id)["status"] == "cancelled"


@pytest.mark.parametrize("how", [["rm", "-f"], ["kill"]])
def test_lost_sandbox_is_retried_then_given_up(server, how):
    job_id = server.submit("busy")
    for attempt in (1, 2):
        while server.until(job_id, "running")["attempts"] != attempt or not server.containers():
            time.sleep(0.1)
        time.sleep(0.5)
        server.stop(signal.SIGKILL)
        sh("docker", *how, *server.containers())
        server.start()
    job = server.wait(job_id)
    assert (job["status"], job["attempts"]) == ("failed", 2), job


@limits(model_url="http://127.0.0.1:9/none")
def test_waits_while_the_model_is_down(server):
    job_id = server.submit("good")
    time.sleep(2)
    assert "model server" in server.call("/health")["waiting_reason"]
    assert server.call(f"/jobs/{job_id}")["status"] == "queued"
    server.stop()
    server.configure()
    server.start()
    assert server.wait(job_id)["status"] == "succeeded"


def test_api_rules(server):
    def code(*a, **kw):
        with pytest.raises(urllib.error.HTTPError) as e:
            server.call(*a, **kw)
        return e.value.code
    assert code("/jobs", token="wrong") == 401
    assert code("/jobs", {"repo": "/etc", "task": "x"}) == 400
    assert code("/jobs", {"task": "x"}) == 400, "there is no default repo here"
    assert code("/jobs", {"repo": "demo", "task": ""}) == 422
    assert code("/jobs/nope") == 404
    first = server.submit("nothing", idempotency_key="k")
    assert server.submit("nothing", idempotency_key="k") == first
    assert code("/jobs", {"repo": "demo", "task": "other", "idempotency_key": "k"}) == 409
    assert len(server.call("/jobs")) == 1
    assert oct(os.stat(server.folder / "data/token").st_mode)[-3:] == "600"
    # A second dispatcher is refused, on the same port or on another one with the same data.
    other = server.folder / "other.toml"
    other.write_text((server.folder / "config.toml").read_text().replace(f"port = {server.port}", "port = 0"))
    for path in (server.folder / "config.toml", other):
        second = subprocess.run([sys.executable, "-m", "dispatcher", str(path)],
                                cwd=ROOT, capture_output=True, text=True, timeout=20)
        assert second.returncode and "another dispatcher" in second.stderr
    server.wait(first)
