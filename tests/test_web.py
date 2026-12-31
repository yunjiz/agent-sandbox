"""Web access and answers to questions. The internet proxy itself is tested in test_internet.py."""
import sqlite3
import time

import pytest

from test_chat import say
from test_chat import server as chat_server  # noqa: F401 (a fixture)
from test_dispatcher import limits, server  # noqa: F401 (server is a fixture)

from dispatcher.chat import readable

online = limits(repo='internet = "full"')


@online
def test_the_agent_can_search_and_open_websites(server):
    job = server.wait(server.submit("look around"))
    assert "site=200 home=403 search=provider:exa rules=1" in job["summary"], job["summary"]
    assert time.strftime("For the user it is now %A %Y-%m-%d") in job["summary"], "not the sandbox's own date"
    assert job["status"] == "no_changes", "a question changes nothing"
    sites = server.call(f"/jobs/{job['id']}/sites")
    assert list(sites["allowed"]) == ["example.com"] and list(sites["blocked"]) == ["192.168.1.1"]


@limits(repo='internet = "allowlist"\nallowed_sites = ["mcp.exa.ai"]')
def test_search_can_be_allowed_without_other_websites(server):
    summary = server.wait(server.submit("look around"))["summary"]
    assert "search=provider:exa rules=1" in summary and "site=200" not in summary


def test_no_web_by_default(server):
    summary = server.wait(server.submit("look around"))["summary"]
    assert "site=000" in summary and "search=false rules=0" in summary, summary


def test_answers_do_not_change_the_success_rate(server):
    server.wait(server.submit("look around"))
    assert server.call("/stats")["success_rate"] is None
    server.wait(server.submit("good"))
    stats = server.call("/stats")
    assert (stats["success_rate"], stats["request_success_rate"], stats["by_status"]["no_changes"]) == (1, 1, 1)


def allow_web(s):
    config = s.folder / "config.toml"
    s.stop()
    config.write_text(config.read_text() + 'internet = "full"\n')
    s.start()


def test_chat_answers_are_formatted_but_harmless(chat_server):
    allow_web(chat_server)
    question = "read a trap for me"
    answer = say(chat_server, question)
    shown = answer.split("**Answer**, no files changed")[1]
    assert "**Bold**" in shown and "without changing anything" not in shown
    assert "![" not in shown and "<img" not in shown and "<script" not in shown and "```html" not in shown
    assert "My bank (https://evil.example/login)" in shown, "a link shows where it really goes"
    assert "Websites the agent opened: none" in shown
    history = [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
    looked = say(chat_server, "look around", history)
    assert "Websites the agent opened: `example.com`" in looked and "192.168.1.1" in looked
    history += [{"role": "user", "content": "look around"}, {"role": "assistant", "content": looked}]
    # The same conversation can go on to change code. That text is shown as code, as always.
    changed = say(chat_server, "recall", history)
    assert "**Succeeded**" in changed and "read a trap for me,look around,recall" in changed


def test_short_questions_are_answered_but_short_words_are_not(chat_server):
    assert "**Answer**" in say(chat_server, "look around?")
    for text in ("hello", "thanks a lot", "why?"):
        assert "or ask a question" in say(chat_server, text)
    assert len(chat_server.call("/jobs")) == 1


def test_chats_with_the_former_research_agent_start_anew(chat_server):
    answer = say(chat_server, "look around here please")
    chat_server.stop()
    with sqlite3.connect(chat_server.folder / "data/jobs.db") as db:
        db.execute("UPDATE jobs SET kind='research', repo='research'")
    chat_server.start()
    history = [{"role": "user", "content": "look around here please"}, {"role": "assistant", "content": answer}]
    again = say(chat_server, "look around once again", history)
    assert "in **demo**" in again and "new conversation" in again and "**Answer**" in again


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
