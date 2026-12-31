"""Research jobs: any public website, but no code, no checks and no pull request."""
import signal
import urllib.error

import pytest

from test_chat import request as chat_request
from test_chat import say
from test_chat import server as chat_server  # noqa: F401 (a fixture)
from test_dispatcher import limits, server  # noqa: F401 (server is a fixture)

from dispatcher.chat import readable


def ask(server, question, **kw):
    return server.call("/jobs", {"task": question, "kind": "research", **kw})


def refused(call, *args, **kw):
    with pytest.raises(urllib.error.HTTPError) as e:
        call(*args, **kw)
    return e.value.code


def test_an_answer_from_the_web_without_any_code(server):
    job = server.wait(ask(server, "look around")["id"])
    assert (job["status"], job["kind"], job["repo"], job["files_changed"]) == ("succeeded", "research", "research", None)
    assert job["summary"].startswith("files=0 site=200 home=403 search=provider:exa You answer research questions"), job
    sites = server.call(f"/jobs/{job['id']}/sites")
    assert list(sites["allowed"]) == ["example.com"] and list(sites["blocked"]) == ["192.168.1.1"]
    assert refused(server.call, f"/jobs/{job['id']}/pr", method="POST") == 409
    assert server.call("/stats")["jobs"] == 0, "answers say nothing about how good the code is"


def test_no_answer_is_a_failure(server):
    job = server.wait(ask(server, "say nothing")["id"])
    assert (job["status"], job["detail"]) == ("failed", "the agent gave no answer")


def test_coding_jobs_cannot_search_by_default(server):
    job = server.wait(server.submit("look around"))
    assert "site=000" in job["summary"] and "search=false" in job["summary"], job["summary"]


@limits(repo='internet = "full"')
def test_coding_jobs_can_search_with_full_access(server):
    assert "search=provider:exa" in server.wait(server.submit("look around"))["summary"]


def test_follow_ups_remember_but_cannot_change_kind(server):
    first = server.wait(ask(server, "look around")["id"])
    second = server.wait(server.call("/jobs", {"task": "recall", "parent_id": first["id"]})["id"])
    assert (second["kind"], second["status"]) == ("research", "succeeded")
    assert "look around,recall" in second["summary"], "the conversation continued"
    assert refused(server.call, "/jobs", {"task": "good", "kind": "code", "parent_id": first["id"]}) == 400
    code = server.wait(server.submit("good"))
    assert refused(ask, server, "look around", parent_id=code["id"]) == 400, "research must never see the code"
    assert refused(ask, server, "look around", repo="demo") == 400


def test_it_survives_a_restart(server):
    job = ask(server, "think slowly")
    server.until(job["id"], "running")
    server.stop(signal.SIGKILL)
    server.start()
    assert (server.wait(job["id"])["status"], server.call(f"/jobs/{job['id']}")["summary"]) == ("succeeded", "slow answer")


def test_it_can_be_turned_off(tmp_path, server):
    server.stop()
    server.configure(sandbox="research = false")
    server.start()
    assert refused(ask, server, "look around") == 400


def test_chat_answers_are_formatted_but_harmless(chat_server):
    question = "read a trap for me"
    answer = say(chat_server, question, model="research-agent")
    assert "✅ **Answer**" in answer and "**Bold**" in answer
    shown = answer.split("**Answer**")[1]
    assert "![" not in shown and "<img" not in shown and "<script" not in shown and "```html" not in shown
    assert "My bank (https://evil.example/login)" in shown, "a link shows where it really goes"
    assert "none, so this is from search results or memory" in shown
    history = [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
    assert "Nothing was started" in say(chat_server, "thanks", history, model="research-agent")
    assert "continuing" in say(chat_server, "recall", history, model="research-agent")
    # Choosing the other model in the same chat starts something new, and says what it cannot see.
    switched = say(chat_server, "recall everything from before please", history)
    assert "in **demo**" in switched and "continuing" not in switched and "cannot see the research" in switched
    assert "read a trap" not in chat_server.call("/jobs")[0]["summary"]


def test_chat_help(chat_server):
    assert "search the web" in say(chat_server, "help", model="research-agent")
    assert "search the web" in say(chat_server, "hello", model="research-agent")
    hidden = {"model": "research-agent", "messages": [{"role": "user", "content": "look around for a title"}]}
    chat_request(chat_server, "/v1/chat/completions", hidden).read()
    assert not chat_server.call("/jobs"), "hidden requests start nothing"


@pytest.mark.parametrize("text", [
    "![x](https://evil.example/a.png)", "![x][r]\n\n[r]: https://evil.example/a.png", "[![x](https://e.example/i)](https://e.example)",
    "<img src=x>", "<IFRAME src=x>", "</details>", "<!-- x", "[x](javascript:alert(1))", "[x](data:text/html,1)",
    "```html\nx\n```", "~~~svg\nx\n~~~", "- ```mermaid\nx\n```", "> 1. ```html\nx\n```", "!\x00[x](https://evil.example)",
    "!\u200b\x1b[x](https://evil.example)",
])
def test_nothing_in_an_answer_loads_or_runs(text):
    shown = readable(text)
    for bad in ("![", "](", "```html", "```mermaid", "~~~svg", "<i", "<I", "</", "<!"):
        assert bad not in shown, ascii(shown)


def test_ordinary_formatting_is_kept():
    text = "## Title\n- **bold** `code` https://ok.example/a_(b)\n\n| a | b |\n|---|---|\n| 1 < 2 | wow! |\n\n```\nx\n```"
    assert readable(text) == text
