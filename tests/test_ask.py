"""The agent asks instead of guessing, and plans before it builds."""
import json
import signal

import pytest

from test_chat import say
from test_chat import server as chat  # noqa: F401 (a fixture)
from test_dispatcher import limits, server  # noqa: F401 (server is a fixture)

from dispatcher import results

COLOURS = "**Which colour?**\n\n1. Red: like fire\n2. Blue"


def talk(server, *texts):  # noqa: F811
    """Sends messages in one chat. Returns the answers."""
    history, answers = [], []
    for text in texts:
        answers.append(say(server, text, history))
        history += [{"role": "user", "content": text}, {"role": "assistant", "content": answers[-1]}]
    return answers


def test_a_question_ends_the_job_and_the_reply_goes_on(server):
    asked = server.wait(server.submit("ask me"))
    assert (asked["status"], asked["summary"], asked["files_changed"]) == ("needs_input", COLOURS, None), asked
    server.stop(signal.SIGKILL)  # nothing runs while it waits, so a restart changes nothing
    server.start()
    done = server.wait(server.submit("answer 2", parent_id=asked["id"]))
    assert done["status"] == "succeeded" and "You asked the user:  **Which colour?**" in done["summary"], done
    assert server.call("/stats")["success_rate"] == 1.0, "a question is no failure"


def test_work_from_before_the_question_is_kept(server):
    asked = server.wait(server.submit("ask late"))
    assert asked["status"] == "needs_input"
    done = server.wait(server.submit("answer 1", parent_id=asked["id"]))
    assert done["status"] == "succeeded" and done["files_changed"] == 2 and "b.txt" in done["summary"], done
    assert "guessed" not in server.call(f"/jobs/{done['id']}/diff")


@limits(repo="ask_first = false")
def test_a_repo_can_turn_questions_off(server):
    job = server.wait(server.submit("ask me"))
    assert (job["status"], job["summary"]) == ("succeeded", "I chose red")


def test_talking_about_the_question_tool_is_no_question(server):
    assert server.wait(server.submit("only talks about it"))["status"] == "succeeded"


def test_a_plan_changes_nothing_and_is_built_on_request(server):
    plan = server.wait(server.submit("plan it", plan=True))
    assert (plan["status"], plan["files_changed"]) == ("succeeded", None), plan
    assert plan["summary"] == "mode --agent plan # Write a plan"
    done = server.wait(server.submit("answer: build it", parent_id=plan["id"]))
    assert done["status"] == "succeeded" and "was broken" in done["summary"], "what the planner changed is gone"
    assert "--agent build" in done["summary"], "the conversation would otherwise stay in plan mode"


def test_questions_in_the_chat(chat):  # noqa: F811
    job = chat.wait(chat.submit("ask two"))
    history = [{"role": "user", "content": "ask two"}, {"role": "assistant", "content": f"Job `{job['id']}` in **demo**"}]
    shown = say(chat, "status", history)
    assert "❓ **Waiting for your answer**" in shown and "- 1a: Red: like fire\n- 1b: Blue\n\n**2. How many?**" in shown, shown
    answer = say(chat, "answer 1b and 3", history)
    assert "**Succeeded**" in answer and f"continuing `{job['id']}`" in answer
    job = chat.wait(chat.submit("ask me"))
    history[1]["content"] = f"Job `{job['id']}` in **demo**"
    assert "**Succeeded**" in say(chat, "yes, go ahead", history)
    assert chat.call("/jobs")[0]["task"].startswith("Go ahead and do the work now")


def test_a_question_cannot_load_anything(chat):  # noqa: F811
    job = chat.wait(chat.submit("ask badly"))
    shown = say(chat, "status", [{"role": "user", "content": "x"}, {"role": "assistant", "content": f"Job `{job['id']}`"}])
    assert job["status"] == "needs_input" and "Waiting for your answer" in shown
    assert "![" not in shown and "<img" not in shown and len(shown) < 2000


def test_plans_in_the_chat(chat):  # noqa: F811
    plan, polite, changed, built = talk(chat, "/plan plan a shop with many things", "thanks", "plan it smaller", "go")
    assert "📋 **Plan**, no files changed" in plan and "send `go` to have it built" in plan
    assert "Send `go` to have the plan built" in polite
    assert "📋 **Plan**" in changed and "**Succeeded**" in built
    assert [j["kind"] for j in chat.call("/jobs")] == ["code", "plan", "plan"]


@pytest.mark.parametrize("given", [{}, {"questions": None}, {"questions": "text"}, {"questions": [1]}, {"questions": [{}]},
                                   {"questions": [{"question": "x", "options": 3}]}])
def test_strange_questions_do_no_harm(given):
    line = json.dumps({"type": "tool_use", "part": {"tool": "question", "state": {"input": given}}}).encode()
    found = results.parse_events(line + b'\n{"type":"text","part":{"text":"fine"}}')
    assert found["summary"] == "fine" and found["questions"] is None


def test_a_question_followed_by_work_is_no_question():
    asks = b'{"type":"tool_use","part":{"tool":"question","state":{"input":{"questions":[{"question":"Which?"}]}}}}\n'
    works = b'{"type":"tool_use","part":{"tool":"edit","state":{"input":{}}}}\n'
    assert results.parse_events(asks)["questions"] == "**Which?**"
    assert results.parse_events(asks + works)["questions"] is None
