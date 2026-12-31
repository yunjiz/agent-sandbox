"""Shutdowns, reboots, pauses and updates: no work may get lost, and nothing may run twice."""
import os
import signal
import sqlite3
import subprocess
import time
from datetime import date

import pytest

from test_chat import request
from test_chat import server as chat_server  # noqa: F401 (a fixture)
from test_dispatcher import ROOT, limits, server, sh  # noqa: F401 (server is a fixture)
from test_github import files, follow, hub  # noqa: F401 (hub is a fixture)

from dispatcher import github
from dispatcher.store import Store

saving = limits(checkpoint_s=1)


def saved(server, job_id):
    """Waits until the running sandbox has saved something, and returns its job."""
    job = server.until(job_id, "running")
    out = server.folder / f"data/jobs/{job_id}/attempt-{job['attempts']}/out"
    for _ in range(150):
        if list(out.glob("checkpoint-*.bundle")):
            return job
        time.sleep(0.1)
    raise AssertionError(f"no checkpoint: {sorted(p.name for p in out.glob('*'))}")


def running(server, job_id):
    server.until(job_id, "running")
    while not server.containers():
        time.sleep(0.1)
    time.sleep(0.5)


def forget(server, job_id):
    """Makes the job look as if it had started before the computer did."""
    with sqlite3.connect(server.folder / "data/jobs.db") as db:
        db.execute("UPDATE jobs SET started_at=1 WHERE id=?", (job_id,))


def reboot(server, job_id):
    """A power cut: everything stops at once, and the sandboxes are still there but dead."""
    server.stop(signal.SIGKILL)
    if left := server.containers():
        sh("docker", "kill", *left)
    forget(server, job_id)
    server.start()


# ---- continuing ----

@saving
def test_a_job_continues_after_a_reboot(server):
    job_id = server.submit("long haul")
    saved(server, job_id)
    told = server.call(f"/jobs/{job_id}/progress")["progress"][-1]
    reboot(server, job_id)
    job = server.wait(job_id)
    assert (job["status"], job["attempts"], job["restarts"]) == ("succeeded", 2, 1), job
    assert job["summary"] == "found part one staged memory=long haul,long haul", "with its files and its conversation"
    assert "continues from the last saved copy" in job["start_note"]
    diff = server.call(f"/jobs/{job_id}/diff")
    assert "+part one" in diff and "+staged" in diff and "+fixed" in diff
    assert "index=A  c.txt,?? b.txt," in told and "commits=1" in told, "saving does not touch the agent's repo"
    assert not list(server.folder.glob("data/jobs/*/attempt-2/out/checkpoint-*")), "not needed any more"


@saving
def test_a_second_reboot_right_after_the_first_loses_nothing(server):
    job_id = server.submit("long haul")
    saved(server, job_id)
    server.configure(checkpoint_s=600, test_command="sleep 1; sh tests/check.sh", setup_command="sleep 3")
    reboot(server, job_id)
    running(server, job_id)
    reboot(server, job_id)
    job = server.wait(job_id)
    assert (job["status"], job["attempts"]) == ("succeeded", 3) and job["summary"].startswith("found part one"), job


@limits(checkpoint_s=600)
def test_without_a_checkpoint_it_starts_again(server):
    job_id = server.submit("slowgood")
    running(server, job_id)
    reboot(server, job_id)
    job = server.wait(job_id)
    assert (job["status"], job["attempts"]) == ("succeeded", 2) and "before anything was saved" in job["start_note"], job


def test_reboots_do_not_count_as_attempts_but_are_limited(server):
    job_id = server.submit("busy")
    for n in range(1, 7):
        running(server, job_id)
        assert server.call(f"/jobs/{job_id}")["attempts"] == n
        reboot(server, job_id)
    job = server.wait(job_id)
    assert job["status"] == "failed" and "5 restarts" in job["detail"], job


@saving
def test_a_hostile_checkpoint_is_skipped(server):
    job_id = server.submit("saboteur")
    saved(server, job_id)
    out = server.folder / f"data/jobs/{job_id}/attempt-1/out"
    while not (out / "checkpoint-91-id").exists():
        time.sleep(0.1)
    server.stop(signal.SIGKILL)
    sh("docker", "kill", *server.containers())
    forget(server, job_id)
    (out / "checkpoint-90.bundle").write_text("junk")  # in case the sandbox had just tidied up
    server.start()
    job = server.wait(job_id)
    assert job["status"] == "succeeded" and job["summary"].startswith("found part one"), job
    secret = open("/etc/hostname").read().strip()
    given = server.folder / f"data/jobs/{job_id}/attempt-2/in"
    assert "ses_evil" not in (given / "session-id").read_text() and secret not in (given / "session.json").read_text()


@saving
def test_a_question_is_still_an_answer_after_a_reboot(server):
    job_id = server.submit("ponder")
    saved(server, job_id)
    reboot(server, job_id)
    job = server.wait(job_id)
    assert (job["status"], job["summary"]) == ("no_changes", "it is 42") and "without changing" in job["detail"], job


@saving
def test_a_sandbox_lost_while_we_watch_is_continued(server):
    job_id = server.submit("long haul")
    saved(server, job_id)
    sh("docker", "kill", *server.containers())
    job = server.wait(job_id)
    assert (job["status"], job["attempts"], job["restarts"]) == ("succeeded", 2, 0), job


@saving
def test_a_reply_continues_from_the_checkpoint_of_a_cancelled_job(server):
    job_id = server.submit("long haul")
    saved(server, job_id)
    server.call(f"/jobs/{job_id}/cancel", method="POST")
    assert server.wait(job_id)["status"] == "cancelled"
    job = server.wait(server.submit("good", parent_id=job_id))
    assert job["status"] == "succeeded" and "+part one" in server.call(f"/jobs/{job['id']}/diff"), job


def test_pull_requests_survive_reboots(hub):  # noqa: F811
    hub.server.stop()
    path = hub.server.folder / "config.toml"
    path.write_text(path.read_text().replace("[limits]\n", "[limits]\ncheckpoint_s = 1\n"))
    hub.server.start()
    first = hub.server.wait(hub.server.submit("good"))
    job_id = hub.server.submit("long haul", parent_id=first["id"])
    saved(hub.server, job_id)
    reboot(hub.server, job_id)
    job = hub.server.wait(job_id)
    assert job["pr_url"] == first["pr_url"] and len(hub.fake.pulls) == 1, job
    assert {"b.txt", "c.txt"} <= set(files(hub, hub.fake.pulls[0]["head"]))


@pytest.fixture
def shutdown(tmp_path, monkeypatch):
    """While this file exists, the computer says that it is shutting down."""
    stub, flag = tmp_path / "bin", tmp_path / "stopping"
    stub.mkdir()
    (stub / "systemctl").write_text(f"#!/bin/sh\n[ -e {flag} ] && echo stopping || echo running\n")
    (stub / "systemctl").chmod(0o755)
    monkeypatch.setenv("PATH", f"{stub}:{os.environ['PATH']}")
    return flag


@pytest.mark.parametrize("stage", ["running", "verifying"])
def test_an_orderly_shutdown_is_not_mistaken_for_a_result(shutdown, server, stage):
    server.stop()
    server.configure(checkpoint_s=1, test_command="sleep 4; sh tests/check.sh")
    server.start()
    job_id = server.submit("long haul" if stage == "running" else "good")
    if stage == "running":
        saved(server, job_id)
    else:
        server.until(job_id, "verifying")
        time.sleep(1.5)
    shutdown.touch()
    sh("docker", "stop", "-t", "2", *server.containers())
    time.sleep(3)
    assert server.call(f"/jobs/{job_id}")["status"] == stage
    server.stop()
    shutdown.unlink()
    forget(server, job_id)
    server.start()
    job = server.wait(job_id)
    assert (job["status"], job["attempts"]) == ("succeeded", 2 if stage == "running" else 1), job


# ---- pausing ----

def test_a_pause_survives_a_restart(server):
    busy = server.submit("slowgood")
    server.until(busy, "running")
    assert server.call("/pause", method="POST")["paused"]
    waiting = server.submit("good")
    assert server.wait(busy)["status"] == "succeeded", "running jobs finish"
    server.stop()
    server.start()
    time.sleep(1)
    health = server.call("/health")
    assert health["paused"] and "paused" in health["waiting_reason"] and server.call(f"/jobs/{waiting}")["status"] == "queued"
    assert not server.call("/resume", method="POST")["paused"]
    assert server.wait(waiting)["status"] == "succeeded"


def test_the_chat_says_that_the_queue_is_paused(chat_server):  # noqa: F811
    chat_server.call("/pause", method="POST")
    heard = b""
    with request(chat_server, "/v1/chat/completions", {
            "stream": True, "messages": [{"role": "user", "content": "good work please, thank you"}]}) as r:
        while b"On hold" not in heard:
            heard += r.readline()
    assert b"agentctl resume" in heard


# ---- secrets ----

KEY = "gh" + "p_" + "a" * 36


def test_a_secret_is_never_published(hub):  # noqa: F811
    job = hub.server.wait(hub.server.submit("leak"))
    assert job["status"] == "succeeded" and not job["pr_url"] and hub.fake.branches() == ["main"]
    assert "b.txt" in job["pr_error"] and "GitHub token" in job["pr_error"] and KEY not in job["pr_error"]
    job = follow(hub, job, "leak removed")
    assert job["pr_url"] and KEY not in hub.fake.pulls[0]["body"] and "[removed: a GitHub token]" in hub.fake.pulls[0]["body"]


def test_removing_a_secret_is_allowed(hub):  # noqa: F811
    work = hub.server.folder / "work"
    sh("git", "clone", "-q", str(hub.fake.git), str(work))
    (work / "key.txt").write_text(KEY)
    sh("git", "add", "-A", cwd=work)
    sh("git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "oops", cwd=work)
    sh("git", "push", "-q", "origin", "main", cwd=work)
    assert hub.server.wait(hub.server.submit("drop key"))["pr_url"]


@pytest.mark.parametrize("text", [
    KEY, "github" + "_pat_" + "1A" * 30, "x = 'hf" + "_" + "b" * 34 + "'", "sk-" + "ant-api03-" + "c" * 40, "AK" + "IA" + "Z" * 16,
    "xox" + "b-" + "1" * 24, "-----BEGIN " + "OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----"])
def test_secrets_are_recognised_and_removed(text):
    assert github.secret_in(f"one\n+ {text}\ntwo")
    assert not github.secret_in(github.redact(f"one {text} two")) and github.redact(f"one {text} two").endswith("two")
    assert text[-12:] not in github.redact(text)


@pytest.mark.parametrize("text", [
    "task-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "sk-learn", "-----BEGIN PUBLIC KEY-----", "ghp_short",
    "0123456789abcdef0123456789abcdef01234567", "github_pat_test"])
def test_ordinary_text_is_not_a_secret(text):
    assert github.secret_in(text) is None and github.redact(text) == text


# ---- copies of the queue ----

def test_the_queue_is_copied_daily(server):
    job_id = server.submit("good")
    copy = server.folder / f"data/backups/jobs-{date.today()}.db"
    for _ in range(50):
        if copy.exists():
            break
        time.sleep(0.1)
    with sqlite3.connect(copy) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert server.wait(job_id)["status"] == "succeeded"


def test_old_copies_are_deleted(tmp_path):
    folder = tmp_path / "backups"
    folder.mkdir()
    for day in range(1, 10):
        (folder / f"jobs-2020-01-0{day}.db").touch()
    (folder / "mine.db").touch()
    store = Store(tmp_path / "jobs.db")
    job, _ = store.add("demo", "x", 60)
    store.backup(folder)
    store.backup(folder)
    assert sorted(f.name for f in folder.iterdir()) == [
        *(f"jobs-2020-01-0{d}.db" for d in range(4, 10)), f"jobs-{date.today()}.db", "mine.db"]
    assert Store(folder / f"jobs-{date.today()}.db").get(job["id"])["task"] == "x"


# ---- scripts ----

@pytest.mark.parametrize("force", [False, True])
def test_setup_does_not_cut_off_running_jobs(tmp_path, force):
    log = tmp_path / "log"
    (tmp_path / "docker").write_text(f'#!/bin/sh\necho "$@" >>{log}\n[ "$1" != ps ] || echo agent-job-1\n')
    (tmp_path / "docker").chmod(0o755)
    (tmp_path / "work/image").mkdir(parents=True)
    (tmp_path / "work/setup.sh").write_text((ROOT / "setup.sh").read_text())
    (tmp_path / "work/example-src").symlink_to(ROOT / "example-src")
    done = subprocess.run(["bash", tmp_path / "work/setup.sh", *["--force"] * force], capture_output=True, text=True,
                          env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "OPENCODE_BIN": "/bin/true"})
    assert ("rm -f agent-llm-proxy" in log.read_text()) == force and (done.returncode == 0) == force, done.stderr
    assert force or "agent-job-1" in done.stderr and "update.sh" in done.stderr


@pytest.mark.parametrize("problem", ["", "paused before", "own changes", "setup fails"])
def test_updating_waits_for_jobs_and_starts_again(server, tmp_path, monkeypatch, problem):
    """The dispatcher is real. Setting up and restarting are only noted down."""
    here, log = server.folder, tmp_path / "log"
    origin, there = tmp_path / "origin.git", tmp_path / "there"
    for name in ("update.sh", "agentctl"):
        (here / name).write_text((ROOT / name).read_text())
        (here / name).chmod(0o755)
    (here / "setup.sh").write_text(f"#!/bin/sh\necho setup >>{log}\nexit {int(problem == 'setup fails')}\n")
    (here / "setup.sh").chmod(0o755)
    for path, text in ((here / ".venv/bin/pip", ""), (tmp_path / "bin/systemctl", f"echo restart >>{log}")):
        path.parent.mkdir(parents=True)
        path.write_text(f"#!/bin/sh\n{text}\n")
        path.chmod(0o755)
    (here / ".gitignore").write_text("*\n!update.sh\n!setup.sh\n!.gitignore\n")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    who = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    sh("git", "init", "-q", "-b", "main", cwd=here)
    sh("git", "add", "-A", cwd=here)
    sh("git", *who, "commit", "-qm", "old", cwd=here)
    sh("git", "clone", "-q", "--bare", str(here), str(origin))
    sh("git", "remote", "add", "origin", str(origin), cwd=here)
    sh("git", "fetch", "-q", "origin", cwd=here)
    sh("git", "branch", "-q", "-u", "origin/main", cwd=here)
    sh("git", "clone", "-q", str(origin), str(there))
    (there / "update.sh").write_text("echo a newer version; exit 9\n")
    sh("git", *who, "commit", "-qam", "newer", cwd=there)
    sh("git", "push", "-q", cwd=there)

    if problem == "own changes":
        (here / "setup.sh").write_text("mine")
    if problem == "paused before":
        server.call("/pause", method="POST")
        job_id = None
    else:
        job_id = server.submit("slowgood")
        server.until(job_id, "running")
    done = subprocess.run(["./update.sh"], cwd=here, capture_output=True, text=True, timeout=60)
    health = server.call("/health")
    if problem == "own changes":
        assert done.returncode and "config.local.toml" in done.stderr and not log.exists() and not health["paused"]
        server.wait(job_id)
        return
    assert (here / "update.sh").read_text().startswith("echo a newer version"), done
    assert not job_id or server.call(f"/jobs/{job_id}")["status"] == "succeeded", "it waited"
    if problem == "setup fails":
        assert done.returncode and "stays paused" in done.stderr and log.read_text() == "setup\n" and health["paused"]
    else:
        assert done.returncode == 0 and log.read_text() == "setup\nrestart\n", done
        assert health["paused"] == (problem == "paused before")
