"""The evaluation set: its hidden tests work, and its runner measures and compares correctly."""
import copy
import json
import subprocess
import sys

import pytest

from test_dispatcher import IMAGE, ROOT

from evals import run

TASKS = run.load_tasks(ROOT / "evals")


@pytest.mark.parametrize("name", TASKS)
def test_hidden_tests_need_the_work_and_accept_the_solution(name):
    assert run.check(IMAGE, {name: TASKS[name]})


def test_the_set_is_as_planned():
    assert [sum(t["level"] == level for t in TASKS.values()) for level in run.LEVELS] == [4, 4, 4, 4]
    assert all(("answer" in t) == (t["level"] == "unclear") for t in TASKS.values())
    assert sum(t.get("vague", False) for t in TASKS.values()) == 2
    assert {t["kind"] for t in TASKS.values()} == {"fix", "feature", "refactor"}
    for name, task in TASKS.items():
        assert not (task["repo"] / "hidden").exists() and "hidden" not in task["task"], name


@pytest.fixture
def small(tmp_path):
    """Tasks for the scripted agent: one it solves, one it only claims to solve, one that it repairs, one it asks about."""
    for name, asked in (("honest", "good"), ("lazy", "newtests"), ("second", "heals"), ("unsure", "unsure")):
        repo, hidden = tmp_path / "tasks" / name / "repo", tmp_path / "hidden" / name / "tests"
        (repo / "tests").mkdir(parents=True)
        hidden.mkdir(parents=True)
        (repo / "app.txt").write_text("broken\n")
        (repo / "tests/check.sh").write_text("grep -qx fixed app.txt\n")
        (hidden / "check.sh").write_text("grep -qx fixed app.txt" + (" && test -e never" if name == "lazy" else "") + "\n")
        (repo.parent / "task.toml").write_text(
            f'level = "easy"\nkind = "fix"\nlanguage = "sh"\ntask = "{asked}"\n'
            'test_command = "sh tests/check.sh"\nhidden_command = "sh hidden/check.sh"\n' + 'answer = "the answer is blue"\n' * (name == "unsure"))
    return tmp_path


def test_a_run_measures_with_tests_the_agent_never_saw(small):
    # Other tests use the same machine, so do not refuse to start because of their jobs.
    code = ("import sys; from evals import run; run.other_jobs = lambda *_: []; "
            f"sys.argv[1:] = ['--name', 'x', '--repeat', '1', '--parallel', '1', '--image', {IMAGE!r}, '--folder', {str(small)!r}, '--results', {str(small / 'out')!r}]; run.main()")
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=110)
    assert done.returncode == 0, done.stderr + done.stdout
    found = json.loads((small / "out/x.json").read_text())
    got = {r["task"]: (r["visible"], r["hidden"], r["attempts"]) for r in found["runs"]}
    assert got == {"honest": (True, True, 1), "lazy": (True, False, 1), "second": (True, True, 2), "unsure": (True, True, 1)}, found
    asked = {r["task"]: (r["question"], r["replies"]) for r in found["runs"] if r["asked"]}
    assert asked == {"unsure": ("Which colour do you want?", 2)}, "it gets the answer, and then only encouragement"
    assert found["complete"] and str(small) not in json.dumps(found)
    assert "| **all** | 3 of 4 | 4 of 4 | 1 | 1 | 1 |" in (small / "out/x.md").read_text()
    # A hidden test that turned out to be unfair: correct it, and judge the same work again.
    (small / "hidden/lazy/tests/check.sh").write_text("grep -qx fixed app.txt\n")
    judged = [sys.executable, "evals/run.py", "--rejudge", "x", "--image", IMAGE, "--folder", str(small), "--results", str(small / "out")]
    done = subprocess.run(judged, cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert "lazy: FAIL -> pass" in done.stdout and "| **all** | 4 of 4 |" in (small / "out/x.md").read_text(), done
    (small / "tasks/lazy/repo/app.txt").write_text("something else\n")
    done = subprocess.run(judged, cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert done.returncode and "must be run again" in done.stderr
    again = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert again.returncode and "exists already" in again.stderr, "results are not overwritten by accident"


def results(hidden, seconds=60.0, tasks=8):
    """hidden: for each run of every task, whether the hidden tests passed."""
    names = [f"t{i}" for i in range(tasks)]
    return {"setup": {"commit": "abc", "date": "today", "model": "m", "repeat": len(hidden), "limits": {"max_running": 1},
                      "tasks": {n: {"level": "easy", "vague": False, "fingerprint": "1"} for n in names}},
            "disturbed": False, "complete": True,
            "runs": [{"task": n, "hidden": h, "visible": True, "asked": False, "attempts": 1, "seconds": seconds + i,
                      "output_tokens": 100, "tool_calls": 5} for n in names for i, h in enumerate(hidden)]}


def line(text, title):
    return next(row for row in text.splitlines() if row.startswith(title))


def test_comparing_tells_a_real_change_from_chance():
    never, always, mixed = results([False] * 3), results([True] * 3, seconds=20), results([True, False, False])
    clear = run.compare(never, always)
    assert "unlikely" in line(clear, "hidden tests pass") and "0%" in clear and "100%" in clear
    assert "unlikely" in line(clear, "seconds") and "no difference" in line(clear, "tool calls")
    one = copy.deepcopy(mixed)
    next(r for r in one["runs"] if not r["hidden"])["hidden"] = True
    assert "possible" in line(run.compare(mixed, one), "hidden tests pass") and "too few runs" in run.compare(mixed, one)
    assert "too few" not in run.compare(mixed, mixed)


def test_comparing_warns_about_what_differs():
    a, b = results([True]), results([True])
    b["setup"]["tasks"]["t0"]["fingerprint"] = "2"
    b["setup"]["model"], b["disturbed"] = "other", True
    text = run.compare(a, b)
    assert "Left out" in text and "t0" in line(text, "Left out") and "model differ" in text and "others used the model during B" in text
    assert "only 1 run" in text
    b["setup"]["tasks"] = {}
    assert "cannot be compared" in run.compare(a, b)
