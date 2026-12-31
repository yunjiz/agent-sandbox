"""The chat connection, used the way Open WebUI uses it."""
import json
import re
import socket
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import pytest

from test_dispatcher import Server


@pytest.fixture
def server(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    (tmp_path / "config.local.toml").write_text(
        f'default_repo = "demo"\n[chat]\nenabled = true\nhost = "127.0.0.1"\nport = {port}\n')
    s = Server(tmp_path)
    s.chat_port, s.key = port, (tmp_path / "data/chat-key").read_text()
    yield s
    s.stop()
    assert not s.containers()


def request(s, path, body=None, key=None, port=None):
    r = urllib.request.Request(f"http://127.0.0.1:{port or s.chat_port}{path}", headers={
        "Authorization": f"Bearer {key or s.key}", "Content-Type": "application/json"},
        data=json.dumps(body).encode() if body is not None else None)
    return urllib.request.urlopen(r, timeout=60)


def say(s, text, history=()):
    """Sends a message and returns the whole streamed answer."""
    body = {"model": "coding-agent", "stream": True, "messages": [*history, {"role": "user", "content": text}]}
    raw = request(s, "/v1/chat/completions", body).read().decode()
    events = [line[6:] for line in raw.split("\n") if line.startswith("data: ")]
    assert events[-1] == "[DONE]"
    return "".join(json.loads(e)["choices"][0]["delta"].get("content", "") for e in events[:-1])


def test_a_chat_runs_one_job(server):
    models = json.load(request(server, "/v1/models"))
    assert [m["id"] for m in models["data"]] == ["coding-agent"]
    task = "mention: please do this now"
    answer = say(server, task)
    job = server.call("/jobs")[0]
    assert answer.startswith(f"Job `{job['id']}`") and "**Succeeded**" in answer
    # Everything the agent wrote must be inside code, so nothing of it is left once code is removed.
    assert answer.count("![x](") == 2, "once as progress, once as the summary"
    formatted = re.sub(r"`[^`\n]+`", "", re.sub(r"(?ms)^(`{3,})text\n.*?^\1$", "", answer))
    assert "![" not in formatted and "someone" not in formatted, formatted
    history = [{"role": "user", "content": task}, {"role": "assistant", "content": answer}]
    assert "+fixed" in say(server, "diff", history)
    assert "Succeeded" in say(server, "Status", history)
    assert "already finished" in say(server, "cancel", history)
    for polite in ("Thanks!", "ok, great 👍", "merged"):
        assert "Nothing was started" in say(server, polite, history)
    assert job["id"] in say(server, "list")
    assert len(server.call("/jobs")) == 1


def test_a_breaking_change_is_mentioned(server):
    answer = say(server, "breaking change, please do it now")
    assert "**Succeeded**" in answer and "⚠️ `The original tests FAIL" in answer and "Edited: tests/check.sh." in answer


def test_replies_continue_the_job(server):
    task = "/new good"  # too short on its own, so use a longer one
    assert "Describe a coding task" in say(server, task)
    task = "slowgood but in many words"
    answer = say(server, task)
    history = [{"role": "user", "content": task}, {"role": "assistant", "content": answer}]
    first = server.call("/jobs")[0]
    second = say(server, "recall", history)
    job = server.call("/jobs")[0]
    assert job["parent_id"] == first["id"] and f"continuing `{first['id']}`" in second
    assert "slowgood but in many words,recall args:" in second, "it remembers the conversation"
    # While a reply is being worked on, the same one joins it and another one waits.
    history += [{"role": "user", "content": "recall"}, {"role": "assistant", "content": second}]
    with ThreadPoolExecutor() as pool:
        a = pool.submit(say, server, "slowmore", history)
        time.sleep(2)
        b = pool.submit(say, server, "slowmore", history)
        assert "still working on job" in say(server, "something else entirely now", history)
        assert "in total" in a.result() and "in total" in b.result()
    assert len(server.call("/jobs")) == 3
    # Different replies at the same moment: one starts, the others are told to wait.
    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(lambda i: say(server, f"more {i}", history), range(8)))
    assert sum("still working on job" in a for a in answers) == 7 and len(server.call("/jobs")) == 4, answers
    say(server, "/new nothing at all, but unrelated", history)
    assert server.call("/jobs")[0]["parent_id"] is None


def test_background_requests_never_start_jobs(server):
    for key in ("title", "tags", "follow_ups", "queries"):
        body = {"model": "coding-agent", "stream": False, "messages": [
            {"role": "user", "content": f'### Task:\nGenerate something.\nJSON format: {{ "{key}": "..." }}'}]}
        reply = json.load(request(server, "/v1/chat/completions", body))["choices"][0]["message"]["content"]
        assert key in json.loads(reply)
    for text in ("hello", "", "thanks a lot", "help", "status", "/repo nope do a big thing", "status 20260101-000000-abcdef"):
        assert say(server, text)
    assert server.call("/jobs") == []


def test_closing_the_chat_keeps_the_job_and_repeats_join_it(server):
    task = "please be busy"  # too short: 3 words
    assert "Describe a coding task" in say(server, task)
    body = {"stream": True, "messages": [{"role": "user", "content": "/new slowgood but in many words"}]}
    first = request(server, "/v1/chat/completions", body)
    first.readline(), first.readline(), first.readline()
    first.close()
    time.sleep(1)
    answer = say(server, "/new slowgood but in many words")
    assert len(server.call("/jobs")) == 1 and "Succeeded" in answer


def test_cancel_from_chat(server):
    job_id = server.submit("busy")
    server.until(job_id, "running")
    assert "being cancelled" in say(server, f"cancel {job_id}")
    assert server.wait(job_id)["status"] == "cancelled"


def test_keys_are_separate(server):
    def code(*a, **kw):
        with pytest.raises(urllib.error.HTTPError) as e:
            request(server, *a, **kw)
        return e.value.code
    assert code("/v1/models", key="wrong") == 401
    assert code("/v1/models", key=server.token) == 401
    assert code("/jobs", key=server.token) == 404, "the chat address offers only the chat"
    assert code("/jobs", key=server.key, port=server.port) == 401
