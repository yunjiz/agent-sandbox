"""Linked jobs: the database, and conversations that continue in a new sandbox."""
import json
import os
import signal
import sqlite3
import urllib.error

import pytest

from test_dispatcher import limits, server  # noqa: F401 (server is a fixture)

from dispatcher import results
from dispatcher.store import Conflict, Store

# The table as the first version made it.
FIRST = """CREATE TABLE jobs (id TEXT PRIMARY KEY, repo TEXT NOT NULL, task TEXT NOT NULL, timeout_s INTEGER NOT NULL,
  idempotency_key TEXT UNIQUE, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
  cancel_requested INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, started_at REAL, finished_at REAL,
  detail TEXT, summary TEXT, warnings TEXT NOT NULL DEFAULT '[]', files_changed INTEGER, lines_added INTEGER,
  lines_removed INTEGER, steps INTEGER, tool_calls INTEGER, input_tokens INTEGER, output_tokens INTEGER,
  agent_seconds REAL, verify_seconds REAL{more});"""


@pytest.mark.parametrize("more", ["", ", pr_url TEXT, pr_error TEXT"])
def test_older_databases_still_open(tmp_path, more):
    db = sqlite3.connect(tmp_path / "jobs.db")
    db.executescript(FIRST.format(more=more))
    db.execute("INSERT INTO jobs(id,repo,task,timeout_s,status,created_at) VALUES('old','demo','t',9,'succeeded',1)")
    if more:
        db.execute("UPDATE jobs SET pr_url='https://github.com/me/demo/pull/17'")
    db.commit()
    db.close()
    for _ in range(2):  # opening it again changes nothing
        job = Store(tmp_path / "jobs.db").get("old")
        assert (job["thread_id"], job["kind"], job["parent_id"]) == ("old", "code", None)
        assert job["pr_number"] == (17 if more else None)


def test_threads(tmp_path):
    store = Store(tmp_path / "jobs.db")
    first, other = store.add("demo", "a", 9)[0], store.add("demo", "x", 9)[0]
    second = store.add("demo", "b", 9, "k", parent_id=first["id"])[0]
    third = store.add("demo", "c", 9, parent_id=second["id"], kind="review")[0]
    assert [j["id"] for j in store.thread(first["id"])] == [first["id"], second["id"], third["id"]]
    assert (third["parent_id"], third["kind"], other["thread_id"]) == (second["id"], "review", other["id"])
    assert store.add("demo", "b", 9, "k", parent_id=first["id"]) == (second, False)
    for different in ({}, {"parent_id": other["id"]}, {"parent_id": first["id"], "kind": "plan"}):
        with pytest.raises(Conflict):
            store.add("demo", "b", 9, "k", **different)
    for wrong in ({"parent_id": "nope"}, {"kind": "nope"}):
        with pytest.raises(ValueError):
            store.add("demo", "b", 9, **wrong)


def follow(server, parent, task, kind="code"):
    """Adds a follow-up straight to the queue, because the API does not offer them yet."""
    store = Store(server.folder / "data/jobs.db")
    job = store.add("demo", task, 60, parent_id=parent, kind=kind)[0]
    store.db.close()
    return server.wait(job["id"])


def out(server, job):
    return server.folder / f"data/jobs/{job['id']}/attempt-{job['attempts']}/out"


def test_a_conversation_continues_in_a_new_sandbox(server):
    first = server.wait(server.submit("good"))
    assert first["thread_id"] == first["id"] and len(first["base_commit"]) == 40
    second = follow(server, first["id"], "recall")
    assert second["status"] == "succeeded" and second["thread_id"] == first["id"], second
    assert "good,recall args:" in second["summary"] and "-s ses_fake1" in second["summary"]
    server.stop(signal.SIGKILL)
    server.start()
    third = follow(server, second["id"], "recall", kind="plan")
    assert "good,recall,recall args:" in third["summary"] and "--agent plan" in third["summary"], third
    # A new job knows nothing about the others.
    alone = server.wait(server.submit("recall"))
    assert alone["summary"].startswith("recall args:") and "ses_" not in alone["summary"]


def test_a_session_that_cannot_be_loaded_is_skipped(server):
    first = server.wait(server.submit("broken session"))
    assert (out(server, first) / "session.json").exists()
    second = follow(server, first["id"], "recall")
    assert second["status"] == "succeeded" and second["summary"].startswith("recall args:"), second
    assert json.loads((out(server, second) / "result.json").read_text())["session_resumed"] is False


def test_the_conversation_is_saved_after_a_timeout(server):
    job = server.wait(server.submit("busy", timeout_s=10))
    assert job["status"] == "timed_out" and (out(server, job) / "session.json").read_text() == "busy\n"


def test_unsafe_sessions_are_not_copied(tmp_path, monkeypatch):
    source, target = tmp_path / "out", tmp_path / "in"
    source.mkdir(), target.mkdir()
    name, data = source / "session-id", source / "session.json"

    def refused():
        return not results.copy_session(source, target) and not list(target.iterdir())
    assert refused(), "there is no session"
    data.write_text("{}")
    for bad in ("", "../../etc", "ses_a b", "ses_a\nses_b", "--help", "ses_" + "a" * 500):
        name.write_text(bad)
        assert refused(), bad
    name.write_text("ses_abc\n")
    data.unlink()
    data.symlink_to("/etc/hostname")
    assert refused(), "a link to a private file"
    data.unlink()
    os.mkfifo(data)
    assert refused(), "a pipe that never ends"
    data.unlink()
    data.write_text("x" * 101)
    monkeypatch.setattr(results, "SESSION_LIMIT", 100)
    assert refused(), "too large"
    data.write_text("x" * 100)
    assert results.copy_session(source, target) and (target / "session-id").read_text() == "ses_abc\n"


def test_the_api_does_not_accept_follow_ups_yet(server):
    def code(parent):
        with pytest.raises(urllib.error.HTTPError) as e:
            server.submit("good", parent_id=parent)
        return e.value.code
    first = server.submit("slowgood")
    assert (code("nope"), code(first)) == (404, 409)
    server.wait(first)
    assert code(first) == 501
    assert len(server.call("/jobs")) == 1
