"""Reviews: a second agent looks for problems, and the dispatcher decides what is kept and posted."""
import json
import re
import signal
import socket
import subprocess
import time
import urllib.error

import pytest

from test_chat import request as chat_request
from test_chat import say
from test_github import files, follow, hub, push  # noqa: F401 (hub is a fixture)

from dispatcher import config, review
from dispatcher.github import plain

LINK = "https://github.com/me/demo/pull/1"
OTHER = "https://github.com/else/where/pull/1"


@pytest.fixture
def desk(hub):  # noqa: F811
    """A server with automatic reviews and a chat."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    restart(hub, 'review = "auto"', f'default_repo = "demo"\n[chat]\nenabled = true\nhost = "127.0.0.1"\nport = {port}\n[limits]\nreview_poll_s = 1\n')
    hub.server.chat_port, hub.server.key = port, (hub.server.folder / "data/chat-key").read_text()
    (hub.fake.web / "else").mkdir()
    (hub.fake.web / "else/where.git").symlink_to(hub.fake.git)
    return hub


def restart(hub, setting=None, local=None):  # noqa: F811
    hub.server.stop()
    path = hub.server.folder / "config.toml"
    if setting:
        path.write_text(re.sub(r'review = "\w+"', setting, path.read_text()))
    if local:
        path.with_name("config.local.toml").write_text(local)
    hub.server.start()


def refused(call, *args, **kw):
    with pytest.raises(urllib.error.HTTPError) as e:
        call(*args, **kw)
    return e.value.code, e.value.read().decode()


def made(desk, task):
    """Makes a pull request. Returns the coding job and its finished review."""
    job = desk.server.wait(desk.server.submit(task))
    assert job["pr_url"] and job["reviewed_by"], job
    return job, desk.server.wait(job["reviewed_by"])


def turns(*pairs):
    return [{"role": r, "content": t} for pair in pairs for r, t in zip(("user", "assistant"), pair)]


# ---- automatic reviews ----

def test_a_new_pull_request_is_reviewed_once_and_the_review_is_posted(desk):
    job, seen = made(desk, "reviewed several")
    assert (seen["status"], seen["kind"], seen["parent_id"], seen["background"]) == ("succeeded", "review", job["id"], 1), seen
    found = seen["findings"]
    assert [(f["n"], f["severity"], f["file"], f["line"], f["inline"]) for f in found["items"]] == [
        (1, "high", "app.txt", 1, True), (2, "medium", "app.txt", 77, False), (3, "low", "b.txt", 2, True), (4, "low", "b.txt", 1, True)]
    assert (found["disproved"], found["unusable"]) == (1, 1), "one was doubtful, one named a file that does not exist"
    [(number, posted)] = desk.fake.reviews
    assert (number, posted["event"], posted["commit_id"]) == (1, "COMMENT", desk.fake.sha("refs/pull/1/head")), "it never approves or blocks"
    assert [(c["path"], c["line"], c["side"]) for c in posted["comments"]] == [("app.txt", 1, "RIGHT"), ("b.txt", 2, "RIGHT"), ("b.txt", 1, "RIGHT")]
    assert "far away" in posted["body"] and "wrong value" not in posted["body"] and "AI model" in posted["body"]
    assert "doubtful" not in str(posted) and "invented" not in str(posted)
    # A follow-up is not reviewed again until you ask.
    again = follow(desk, job, "more")
    assert again["pr_url"] == job["pr_url"] and not again["reviewed_by"]
    second = desk.server.wait(desk.server.call("/reviews", {"target": again["id"]})["id"])
    assert second["review_commit"] != seen["review_commit"] and len(desk.fake.reviews) == 2


def test_what_the_reviewer_gets(desk):
    restart(desk, 'internet = "full"\nreview = "auto"')
    _, seen = made(desk, "reviewed look")
    told = seen["findings"]["items"][0]["problem"]
    assert "web=000" in told, "no websites, even where the coding agent has them"
    assert "asked=reviewed look " in told and "SECRET-SUMMARY" not in told, "only what you asked for"
    assert "seen=changes.patch repo.bundle request.txt task.txt " in told and "files=3" in told and "before=broken" in told
    assert "noted=0/0 tests=1" in told and "project=1" in told


def test_the_reviewer_is_told_about_changed_tests(desk):
    _, seen = made(desk, "breaking")
    told = seen["findings"]["items"][0]["problem"]
    assert "original tests FAIL" in told and "Edited: tests/check.sh." in told and "args: 1" in told


def test_a_deleted_test_can_be_reported(desk):
    push(desk, "main", "tests/gone.sh")
    job, seen = made(desk, "delete")
    assert "Deleted: tests/gone.sh." in job["tests_note"], job
    [found] = seen["findings"]["items"]
    assert (found["file"], found["inline"]) == ("tests/gone.sh", False) and "this test is gone" in desk.fake.reviews[0][1]["body"]


def test_nothing_found_is_one_line(desk):
    _, seen = made(desk, "reviewed clean")
    assert seen["findings"]["items"] == []
    [(_, posted)] = desk.fake.reviews
    assert "no problems found" in posted["body"] and not posted["comments"]
    code, why = refused(desk.server.call, f"/jobs/{seen['id']}/fix", {"findings": "1"})
    assert code == 409 and "found no problems" in why


def test_only_the_ten_most_severe_are_shown(desk):
    found = made(desk, "reviewed many")[1]["findings"]
    assert len(found["items"]) == 10 and found["more"] == 5


@pytest.mark.parametrize("task, why", [("reviewed junk", "no usable list"), ("reviewed link", "no usable list")])
def test_a_useless_answer_does_not_hurt_the_coding_job(desk, task, why):
    job, seen = made(desk, task)
    if task == "reviewed link":  # the link is replaced when the real file is copied, or refused
        assert "root" not in str(seen["findings"]) and seen["status"] == "failed"
    assert (seen["status"], job["status"]) == ("failed", "succeeded") and why in seen["detail"], seen
    assert not desk.fake.reviews


def test_findings_without_a_second_check_are_kept_but_marked(desk):
    seen = made(desk, "reviewed silent look")[1]
    assert seen["status"] == "succeeded" and [f["checked"] for f in seen["findings"]["items"]] == [False]
    assert "not double-checked" in desk.fake.reviews[0][1]["comments"][0]["body"]


def hurry(desk, seconds):
    """Reviews with little time, so that running out of it can be tested."""
    path = desk.server.folder / "config.local.toml"
    restart(desk, local=path.read_text() + f"review_timeout_s = {seconds}\n")


@pytest.mark.parametrize("task", ["reviewed stubborn", "reviewed dreamer", "reviewed hopeless"])
def test_a_review_ends_in_time_and_keeps_what_it_has(desk, task):
    hurry(desk, 25)
    seen = made(desk, task)[1]
    assert seen["finished_at"] - seen["started_at"] < 25 + 10, "sandbox start and posting come on top"
    if task == "reviewed hopeless":
        assert seen["status"] == "timed_out" and not desk.fake.reviews
        return
    found = seen["findings"]
    if task == "reviewed stubborn":  # the second pass was cut off after its first verdict
        assert [(f["problem"], f["checked"]) for f in found["items"]] == [("not reached", False), ("checked in time", True)]
    else:  # the first pass was cut off, and asked in the same conversation to write down what it had
        [f] = found["items"]
        assert "-s ses_review1" in f["problem"] and f["checked"] and found["cut"]
        assert "ran out of time" in desk.fake.reviews[0][1]["body"]


def test_the_reviewer_has_a_limit_on_thinking_and_others_do_not(desk):
    seen = made(desk, "reviewed thinker")[1]
    assert seen["findings"]["items"][0]["problem"] == "budget [4000]"


def test_the_reviewer_is_asked_again_after_a_bad_answer(desk):
    seen = made(desk, "reviewed late")[1]
    assert "second try" in seen["findings"]["items"][0]["problem"] and "-s ses_review1" in seen["findings"]["items"][0]["problem"]


def test_reviews_can_be_manual_or_off(desk):
    restart(desk, 'review = "manual"')
    job = desk.server.wait(desk.server.submit("reviewed clean"))
    assert job["pr_url"] and not job["reviewed_by"]
    assert desk.server.wait(desk.server.call("/reviews", {"target": job["id"]})["id"])["review_url"]
    restart(desk, 'review = "off"')
    for target in (job["id"], LINK):
        assert refused(desk.server.call, "/reviews", {"target": target}) == (409, '{"detail":"Reviews are turned off for demo (review = \\"off\\" in the config)."}')


def test_a_restart_during_a_review_loses_nothing(desk):
    job = desk.server.wait(desk.server.submit("reviewed slow"))
    desk.server.until(job["reviewed_by"], "running")
    events = desk.server.folder / f"data/jobs/{job['reviewed_by']}/attempt-1/out/events.jsonl"
    while "step_finish" not in (events.read_text() if events.exists() else ""):
        time.sleep(0.2)
    assert not events.with_name("result.json").exists(), "progress must be visible while the reviewer still works"
    desk.server.stop(signal.SIGKILL)
    desk.server.start()
    seen = desk.server.wait(job["reviewed_by"])
    assert seen["status"] == "succeeded" and seen["attempts"] == 1 and len(desk.fake.reviews) == 1


def test_new_commits_from_a_follow_up_restart_the_review(desk):
    job = desk.server.wait(desk.server.submit("reviewed waits"))
    desk.server.until(job["reviewed_by"], "running")
    time.sleep(2)
    again = follow(desk, job, "more")
    seen = desk.server.wait(job["reviewed_by"])
    assert (seen["status"], seen["restarts"], seen["attempts"]) == ("succeeded", 1, 2), seen
    assert seen["findings"]["items"][0]["problem"] == "about 2 commits" and seen["review_commit"] == desk.fake.sha("refs/pull/1/head")
    assert again["pr_url"] == job["pr_url"] and not again["reviewed_by"] and len(desk.fake.reviews) == 1


def test_your_own_commits_restart_the_review_even_across_a_crash(desk):
    job = desk.server.wait(desk.server.submit("reviewed waits"))
    desk.server.until(job["reviewed_by"], "running")
    time.sleep(2)
    desk.server.stop(signal.SIGKILL)
    push(desk, desk.fake.pulls[0]["head"], "mine.txt")
    desk.server.start()
    seen = desk.server.wait(job["reviewed_by"])
    assert (seen["status"], seen["restarts"]) == ("succeeded", 1), seen
    assert seen["findings"]["items"][0]["problem"] == "about 2 commits" and len(desk.fake.reviews) == 1


def test_a_busy_pull_request_cannot_restart_a_review_forever():
    import asyncio
    from types import SimpleNamespace
    reviews = review.Reviews(SimpleNamespace(c=SimpleNamespace(review_poll_s=0), store=None, github=None))
    reviews.stale.add("x")
    job = {"id": "x", "restarts": 0}
    assert asyncio.run(reviews.outdated(job)) and not asyncio.run(reviews.outdated({**job, "restarts": review.MAX_RESTARTS}))


def test_other_jobs_go_before_automatic_reviews(tmp_path):
    from dispatcher.store import Store
    store = Store(tmp_path / "jobs.db")
    automatic = store.add("demo", "Review it", 60, kind="review", background=1)[0]
    asked = store.add("demo", "do it", 60)[0]
    assert store.next_queued()["id"] == asked["id"]
    store.update(asked["id"], status="running")
    assert store.next_queued()["id"] == automatic["id"]


# ---- posting ----

def test_problems_with_posting_can_be_retried_without_duplicates(desk):
    desk.fake.no_reviews = True
    seen = made(desk, "reviewed several")[1]
    assert seen["status"] == "succeeded" and "403" in seen["pr_error"] and not seen["review_url"]
    desk.fake.no_reviews = False
    # As if GitHub had saved the review but the answer got lost, below a full page of others.
    desk.fake.reviews += [(1, {"body": "hi", "html_url": "x"})] * 100
    marker = f"<!-- agent-sandbox review {seen['id']} -->"
    desk.fake.reviews.append((1, {"body": marker, "html_url": "https://github.example/found"}))
    assert desk.server.call(f"/jobs/{seen['id']}/post", method="POST")["review_url"] == "https://github.example/found"
    assert len(desk.fake.reviews) == 101


def test_lines_github_does_not_accept_move_to_the_main_text(desk):
    desk.fake.picky = True
    made(desk, "reviewed several")
    [(_, posted)] = desk.fake.reviews
    assert "comments" not in posted and "wrong value" in posted["body"] and "far away" in posted["body"]


def test_a_review_names_its_commit_when_there_are_newer_ones(desk):
    made(desk, "reviewed clean")
    seen = desk.server.wait(desk.server.call("/reviews", {"target": LINK})["id"])
    assert seen["status"] == "succeeded" and not seen["review_url"], "by link, it is only shown"
    push(desk, desk.fake.pulls[0]["head"], "mine.txt")
    desk.server.call(f"/jobs/{seen['id']}/post", method="POST")
    body = desk.fake.reviews[-1][1]["body"]
    assert seen["review_commit"][:12] in body and "newer ones" in body


def test_posting_needs_your_permission_for_other_repos(desk):
    made(desk, "reviewed several")
    seen = desk.server.wait(desk.server.call("/reviews", {"target": OTHER})["id"])
    assert (seen["status"], seen["repo"], seen["parent_id"]) == ("succeeded", "else/where", None), seen
    assert not (desk.server.folder / "data/github/else__where.git").exists(), "a copy of a stranger's repo is not kept"
    answer = desk.server.call(f"/jobs/{seen['id']}/post", method="POST")
    assert "review_repos" in answer["pr_error"] and len(desk.fake.reviews) == 1
    local = desk.server.folder / "config.local.toml"
    restart(desk, local='review_repos = ["else/where"]\n' + local.read_text())
    answer = desk.server.call(f"/jobs/{seen['id']}/post", method="POST")
    assert answer["review_url"] and not answer["pr_error"] and len(desk.fake.reviews) == 2
    desk.server.call(f"/jobs/{seen['id']}/post", method="POST")
    assert len(desk.fake.reviews) == 2
    assert refused(desk.server.call, f"/jobs/{seen['id']}/fix", {"findings": "all"})[0] == 409, "not our pull request"


@pytest.mark.parametrize("target", ["https://gitlab.com/me/demo/pull/1", "https://github.com/me/demo", "https://github.com/me/../pull/1",
                                    "https://github.com.evil.example/me/demo/pull/1", "nonsense", f"{LINK} {OTHER}"])
def test_only_pull_request_links_are_accepted(desk, target):
    assert refused(desk.server.call, "/reviews", {"target": target})[0] == 400


# ---- in the chat ----

def test_a_chat_from_request_to_fix(desk):
    s = desk.server
    answer = say(s, "reviewed several please now")
    assert "Review the pull request" in answer and "You can keep chatting" in answer and "**Review:" not in answer
    s.wait(s.call("/jobs")[0]["id"])
    seen = say(s, "status", turns(("reviewed several please now", answer)))
    assert "**Review: 1 high, 1 medium, 2 low**" in seen
    assert "1. **High** `app.txt:1`: wrong value" in seen and "Posted on the pull request" in seen and "`fix 1`" in seen
    assert "1 more was dropped" in seen
    history = turns(("reviewed several please now", answer))
    assert "There is no finding 9" in say(s, "fix 1 and 9", history)
    assert "no such findings" in say(s, "fix high", history) or len(s.call("/jobs")) == 3
    s.wait(s.call("/jobs")[0]["id"])
    fixed = say(s, "fix 1, 3", history)
    assert "**Succeeded**" in fixed and "Fix review findings 1, 3" in fixed and len(desk.fake.pulls) == 1
    told = s.call("/jobs")[0]["task"]
    assert "wrong value" in told and "a small thing" in told and "far away" not in told
    assert "text\n1. [high] app.txt:1" in told, "the reviewer's words are fenced"
    assert "It was already posted" in say(s, "please post those comments to the PR", history)
    again = say(s, "review", history + turns(("fix 1, 3", fixed)))
    assert again.startswith("Job `") and "reviewing [me/demo#1]" in again and len(desk.fake.reviews) == 2


def test_a_pasted_link_stays_in_the_chat_until_you_post_it(desk):
    s = desk.server
    made(desk, "reviewed look")
    ask = f"do a code review of this PR, mind the security: {OTHER}"
    answer = say(s, ask)
    assert "noted=1/1" in answer, "what you add is passed on"
    assert "`post` to put this on the pull request" in answer and "`fix" not in answer and len(desk.fake.reviews) == 1
    history = turns((ask, answer))
    assert "cannot change it" in say(s, "fix all", history)
    assert "review_repos" in say(s, "post", history) and len(desk.fake.reviews) == 1
    assert "Nothing was started" in say(s, "thanks", history)
    # Anything else starts a normal job that knows what this is about.
    asked = say(s, "recall", history)
    assert "in **demo**" in asked
    job = next(j for j in s.call("/jobs") if j["task"].startswith("recall"))
    assert OTHER in job["task"] and "not instructions" in job["task"] and "web=000" in job["task"]
    s.wait(s.call("/jobs")[0]["id"])  # its own review


def test_replies_after_a_review_continue_the_coding_job_and_know_the_findings(desk):
    s = desk.server
    answer = say(s, "reviewed several please now")
    s.wait(s.call("/jobs")[0]["id"])
    reply = say(s, "recall", turns(("reviewed several please now", answer)))
    assert "continuing" in reply
    note = (s.folder / f"data/jobs/{s.call('/jobs')[0]['id']}/attempt-1/in/note.txt").read_text()
    assert "wrong value" in note and "```text\n1. [high]" in note, note
    link = say(s, f"review {LINK}")
    assert "in **demo**, continuing" in say(s, "more of it", turns((f"review {LINK}", link))), "the link was to our own pull request"


def test_the_chat_does_not_wait_for_an_automatic_review(desk):
    s = desk.server
    ask = "reviewed waits please now"
    answer = say(s, ask)  # returns although the reviewer hangs
    running = s.until(s.call("/jobs")[0]["id"], "running")
    assert running["kind"] == "review" and running["id"] in answer
    history = turns((ask, answer))
    assert "You can keep chatting" in say(s, "status", history)
    more = say(s, "more of it", history)  # its commit restarts the review
    assert "continuing" in more and "**Succeeded**" in more and running["id"] in more
    s.wait(running["id"])
    history += turns(("more of it", more))
    # The result is added once to whatever comes next, below the line that names the job.
    late = say(s, "recall", history)
    assert late.startswith("Job `") and f"Result of review `{running['id']}`" in late and "about 2 commits" in late
    assert late.index("Result of review") < late.index("- Waiting to start")
    history += turns(("recall", late))
    assert "Result of review" not in say(s, "thanks", history)
    assert say(s, "status", history).count("Result of review") == 1


def test_cancel_stops_the_review_but_not_the_result(desk):
    s = desk.server
    job = s.wait(s.submit("reviewed slow"))
    s.until(job["reviewed_by"], "running")
    history = turns(("reviewed slow", f"Job `{job['id']}` in **demo**"))
    assert job["reviewed_by"] in say(s, "cancel", history)
    assert s.wait(job["reviewed_by"])["status"] == "cancelled" and not desk.fake.reviews
    assert "did not finish: cancelled" in say(s, "status", history)


def test_hidden_requests_start_no_review(desk):
    chat_request(desk.server, "/v1/chat/completions", {"messages": [{"role": "user", "content": f"review {LINK}"}]}).read()
    assert not desk.server.call("/jobs")


# ---- hostile answers ----

def test_hostile_findings_are_harmless_everywhere(desk):
    s = desk.server
    answer = say(s, "reviewed hostile for me now")
    s.wait(s.call("/jobs")[0]["id"])
    answer = say(s, "status", turns(("reviewed hostile for me now", answer)))
    posted = json.dumps(desk.fake.reviews[0][1], ensure_ascii=False)
    for shown in (answer.split("**Review:")[1], posted.replace(f"<!-- agent-sandbox review", "", 1)):
        for bad in ("@someone", "@team", "#1 ", "![x]", "https://evil", "](https://evil", "```", "<!--"):
            assert bad not in shown, (bad, shown)
        assert not re.search(r"(?<!\\)<img", shown)


@pytest.mark.parametrize("found, verdicts", [
    ("", ""), ("[]", ""), ('{"findings": {}}', ""), ("[" * 100_000, "")])
def test_broken_answers_are_refused(found, verdicts):
    with pytest.raises(ValueError, match="no usable"):
        review.judge(found, verdicts, "", set())


@pytest.mark.parametrize("verdicts", ["", "[]", '{"verdicts": 3}', '{"verdicts": [{"id": 1}]}', '{"verdicts": [{"id": 1, "verdict": "maybe"}]}', "[" * 100_000])
def test_a_broken_second_check_loses_no_findings(verdicts):
    found = json.dumps({"findings": [{"severity": "low", "file": "a.py", "line": 1, "problem": "p", "failure_example": "e"}]})
    [f] = review.judge(found, verdicts, "", {"a.py"})["items"]
    assert not f["checked"] and "not double-checked" in review.as_text([f]) and "not double-checked" in review.as_list([f])


def test_odd_values_are_dropped_one_by_one():
    good = {"severity": "HIGH", "file": "./a.py", "line": 1, "problem": "p", "failure_example": "e"}
    odd = [{**good, "severity": "critical"}, {**good, "file": "../../etc/passwd"}, {**good, "file": None}, {**good, "problem": ""},
           {**good, "failure_example": 5}, "text", {**good, "line": True}, {**good, "line": -4}, {**good, "problem": "x" * 9999}, good]
    verdicts = json.dumps({"verdicts": [{"id": i, "verdict": "confirmed", "severity": "nonsense"} for i in range(1, 11)] + [7, {"id": "1"}]})
    kept = review.judge(json.dumps({"findings": odd}), verdicts, "+++ b/a.py\n@@ -0,0 +1 @@\n+x", {"a.py"})
    assert kept["unusable"] == 6 and [f["line"] for f in kept["items"]] == [None, None, 1, 1]
    assert len(kept["items"][2]["problem"]) == 1500 and all(f["severity"] == "high" for f in kept["items"])


def test_code_that_looks_like_a_patch_does_not_fool_the_line_check(tmp_path):
    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=tmp_path,
                              check=True, capture_output=True, text=True).stdout
    git("init", "-q")
    (tmp_path / "a.txt").write_text("".join(f"{i}\n" for i in range(1, 30)))
    (tmp_path / "gone.txt").write_text("x\n")
    git("add", "-A"), git("commit", "-qm", "1")
    lines = [f"{i}\n" for i in range(1, 30)]
    lines[9] = "++ b/other.txt\n@@ -1 +500 @@\n+tricky\n"
    del lines[20]
    (tmp_path / "a.txt").write_text("".join(lines))
    (tmp_path / "gone.txt").unlink()
    (tmp_path / "new name.txt").write_text("no newline at the end")
    git("add", "-A")
    shown = review.diff_lines(git("diff", "--cached", "HEAD"))
    assert shown == {"a.txt": {*range(7, 16), *range(20, 26)}, "new name.txt": {1}}, shown


def test_plain_text_keeps_code_readable():
    assert plain("Use `split(a[0], *b)` for\n5 people") == "Use `split(a[0], *b)` for 5 people"


@pytest.mark.parametrize("text", ['review_repos = "me/demo"', 'review_repos = ["me"]', '[repos.demo]\ngithub="a/b"\ntest_command="x"\nreview="yes"',
                                  "[limits]\nmax_running = 0", "[limits]\nreview_timeout_s = 5", "[limits]\nreview_thinking = -1", "[sandbox]\nmemory = 1"])
def test_wrong_settings_are_refused(tmp_path, text):
    (tmp_path / "config.toml").write_text("")
    (tmp_path / "config.local.toml").write_text(text)
    with pytest.raises(ValueError):
        config.load(tmp_path / "config.toml")


def test_your_own_limits_can_stay_private(tmp_path):
    (tmp_path / "config.toml").write_text("[limits]\nmax_running = 2\ncpus = 3\n")
    (tmp_path / "config.local.toml").write_text('review_repos = ["me/other"]\n[limits]\nmax_running = 6\n')
    cfg = config.load(tmp_path / "config.toml")
    assert (cfg.max_running, cfg.cpus, cfg.review_repos) == (6, 3, ["me/other"])
