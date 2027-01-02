"""Automatic repairs: the agent gets the output of failed tests and tries again."""
import signal
import time
import urllib.error

import pytest

from test_chat import say
from test_chat import server as chat_server  # noqa: F401 (a fixture)
from test_dispatcher import limits, server  # noqa: F401 (server is a fixture)
from test_github import follow, hub, log  # noqa: F401 (hub is a fixture)

from dispatcher import config
from dispatcher.store import Store

two = limits(max_repairs=2)


def chain(server, job_id):
    """Waits for a job and all its repairs."""
    jobs = [server.wait(job_id)]
    while jobs[-1]["repaired_by"]:
        jobs.append(server.wait(jobs[-1]["repaired_by"]))
    return jobs


@two
def test_a_failure_is_repaired(server):
    first, second = chain(server, server.submit("heals"))
    assert [(j["status"], j["repair"]) for j in (first, second)] == [("tests_failed", 0), ("succeeded", 1)]
    assert second["parent_id"] == first["id"] == second["thread_id"]
    stats = server.call("/stats")
    assert (stats["requests"], stats["request_success_rate"], stats["requests_repaired"]) == (1, 1, 1)
    assert (stats["jobs"], stats["success_rate"]) == (2, 0.5)


@limits(max_repairs=2, test_command="echo looking at app.txt; sh tests/check.sh")
def test_it_gives_up_after_the_limit_but_each_request_gets_its_own(server):
    jobs = chain(server, server.submit("lie"))
    assert [j["status"] for j in jobs] == ["tests_failed"] * 3 and [j["repair"] for j in jobs] == [0, 1, 2]
    assert "looking at app.txt" in jobs[1]["summary"] and "sh tests/check.sh" in jobs[1]["summary"], "it sees the output"
    again = chain(server, server.submit("more", parent_id=jobs[-1]["id"]))
    assert [j["repair"] for j in again] == [0, 1, 2]
    stats = server.call("/stats")
    assert (stats["requests"], stats["request_success_rate"], stats["jobs"]) == (2, 0, 6)


@two
def test_a_breaking_change_needs_no_repair_if_its_tests_pass(server):
    [job] = chain(server, server.submit("breaking"))
    assert job["status"] == "succeeded", job
    failed, repaired = chain(server, server.submit("heals by updating"))
    assert (failed["status"], repaired["status"], repaired["old_tests_failed"]) == ("tests_failed", "succeeded", 1), repaired


@two
def test_the_agent_sees_both_results_if_neither_version_passes(server):
    second = chain(server, server.submit("half breaking"))[1]
    assert "With the original tests:" in second["summary"] and "With your version of the tests:" in second["summary"], second


def test_repairs_can_be_turned_off(server):  # the other tests' servers have max_repairs = 0
    assert len(chain(server, server.submit("heals"))) == 1


@two
def test_it_stops_when_the_agent_changes_nothing(server):
    assert [j["status"] for j in chain(server, server.submit("gives up"))] == ["tests_failed", "no_changes"]
    assert server.call("/stats")["request_success_rate"] == 0


@pytest.mark.parametrize("server", [
    {"max_repairs": 2, "setup_command": "test ! -e /in/repo.bundle -o ! -e b.txt", "test_command": "false"}], indirect=True)
def test_failed_setup_is_not_repaired(server):
    [job] = chain(server, server.submit("more"))
    assert job["status"] == "tests_failed" and "SETUP FAILED" in job["detail"], job


@two
def test_other_endings_are_not_repaired(server):
    for task in ("crash", "nothing", "forge"):
        assert len(chain(server, server.submit(task))) == 1


@two
def test_cancelling_stops_the_repairs(server):
    first = server.wait(server.submit("heals slowly"))
    assert first["repaired_by"]
    with pytest.raises(urllib.error.HTTPError) as e:  # nor may the failed attempt be published meanwhile
        server.call(f"/jobs/{first['id']}/pr", method="POST")
    assert e.value.code == 409
    server.until(first["repaired_by"], "running")
    server.call(f"/jobs/{first['id']}/cancel", method="POST")
    assert [j["status"] for j in chain(server, first["id"])] == ["tests_failed", "cancelled"]
    assert server.call("/stats")["request_success_rate"] is None, "cancelled requests are not judged"


@limits(max_repairs=2, test_command="sleep 2; sh tests/check.sh")
@pytest.mark.parametrize("status", ["verifying", "running"])
def test_restarts_neither_lose_nor_repeat_a_repair(server, status):
    job_id = server.submit("heals slowly")
    if status == "verifying":
        server.until(job_id, "verifying")
    else:
        job_id = server.wait(job_id)["repaired_by"]
        server.until(job_id, "running")
    time.sleep(0.7)
    server.stop(signal.SIGKILL)
    server.start()
    assert chain(server, job_id)[-1]["status"] == "succeeded"
    assert len(server.call("/jobs")) == 2


def test_a_crash_while_saving_keeps_nothing(tmp_path):
    store = Store(tmp_path / "jobs.db")
    job = store.add("demo", "a", 9)[0]
    with pytest.raises(KeyboardInterrupt), store.together():
        store.add("demo", "b", 9, parent_id=job["id"], repair=1)
        raise KeyboardInterrupt
    assert store.repaired_by(job) is None and len(store.list()) == 1
    with store.together():
        store.add("demo", "b", 9, parent_id=job["id"], repair=1)
    assert store.latest(job)["repair"] == 1 and store.request(store.latest(job)) == job


@pytest.mark.parametrize("value", [-1, 11, "2", True, 1.5])
def test_mistakes_in_settings_are_caught(value):
    with pytest.raises(ValueError):
        config.Config(max_repairs=value)


def test_the_agent_is_told_how_it_is_checked(server):
    job = server.wait(server.submit("instructions"))
    assert "clean copy" in job["summary"] and "sh tests/check.sh" in job["summary"], job


def restart_with_repairs(server):
    """Turns repairs on for a server that another file's fixture made."""
    path = server.folder / "config.toml"
    server.stop()
    path.write_text(path.read_text().replace("max_repairs = 0", "max_repairs = 2"))
    server.start()


def test_only_the_repaired_result_becomes_a_pull_request(hub):
    restart_with_repairs(hub.server)
    first, second, third = chain(hub.server, hub.server.submit("heals late"))
    [pull] = hub.fake.pulls
    assert third["pr_url"] == pull["html_url"] and not first["pr_url"] and not second["pr_url"]
    assert pull["title"] == "heals late" and "3 attempts" in pull["body"] and "The tests failed" not in pull["body"]
    assert log(hub, pull["head"]) == ["heals late", "start"]
    # The same for a follow-up: the open pull request gets one good commit.
    jobs = chain(hub.server, hub.server.submit("lie", parent_id=third["id"]))
    assert [j["status"] for j in jobs] == ["tests_failed", "succeeded"]
    assert log(hub, pull["head"]) == ["lie", "heals late", "start"] and len(hub.fake.pulls) == 1


@pytest.mark.parametrize("merged", [True, False])
def test_a_closed_pull_request_is_explained(hub, merged):
    first = hub.server.wait(hub.server.submit("good"))
    hub.fake.pulls[0] |= {"state": "closed", "merged_at": "2026-12-30T00:00:00Z" if merged else None}
    job = follow(hub, first, "recall")
    told = str(hub.server.call(f"/jobs/{job['id']}/progress"))
    assert ("was merged" in job["start_note"], "may not be wanted" in told) == (merged, not merged), job
    assert job["warnings"] == [] and len(hub.fake.pulls) == 2


def test_chat_follows_the_repairs(chat_server):
    restart_with_repairs(chat_server)
    task = "heals late"
    first = chat_server.submit(task)
    answer = say(chat_server, f"status {first}")
    assert "Attempt 2 of 3" in answer and "Attempt 3 of 3" in answer and "**Succeeded** after 3 attempts" in answer
    history = [{"role": "user", "content": task}, {"role": "assistant", "content": answer}]
    last = chat_server.call("/jobs")[0]
    assert "+fixed" in say(chat_server, "diff", history), "commands are about the newest attempt"
    say(chat_server, "nothing", history)
    assert chat_server.call("/jobs")[0]["parent_id"] == last["id"], "and so are replies"
    assert "automatic repair of" in say(chat_server, "list")


def test_a_repair_does_not_rename_the_change(hub):
    restart_with_repairs(hub.server)
    jobs = chain(hub.server, hub.server.submit("titled heals"))
    assert [j["title"] for j in jobs] == ["Make the app work", "Repair it"]
    assert hub.fake.pulls[0]["title"] == "Make the app work"
