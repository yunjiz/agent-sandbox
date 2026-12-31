"""The shared repo for new projects: monorepo-template and the default_repo setting."""
import shutil

import pytest

from test_dispatcher import ROOT, Server, sh

from dispatcher import config

LOCAL = """default_repo = "playground"
[repos.playground]
path = "mono"
setup_command = "./check.sh --setup"
test_command = "./check.sh --test"
tests_path = ["check.sh", "projects/*/tests/**"]
own_tests = "required"
"""


@pytest.fixture
def server(tmp_path):
    mono = tmp_path / "mono"
    shutil.copytree(ROOT / "monorepo-template", mono)
    old = mono / "projects/old"
    (old / "tests").mkdir(parents=True)
    (old / "requirements.txt").write_text("")
    (old / "app.py").write_text("x = 1\n")
    (old / "tests/test_old.py").write_text("import pathlib\ndef test(): assert 'x = 1' in pathlib.Path('app.py').read_text()\n")
    sh("git", "init", "-q", "-b", "main", cwd=mono)
    sh("git", "add", "-A", cwd=mono)
    sh("git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "start", cwd=mono)
    (tmp_path / "config.local.toml").write_text(LOCAL)
    s = Server(tmp_path)
    yield s
    s.stop()
    assert not s.containers()


def run(server, task):
    job = server.call("/jobs", {"task": task})
    assert job["repo"] == "playground", "the default repo is used"
    return server.wait(job["id"]), server.call(f"/jobs/{job['id']}/log")


def test_new_project_with_good_tests(server):
    job, log = run(server, "project True")
    assert (job["status"], job["warnings"]) == ("succeeded", []), (job, log)
    assert "new project, no earlier tests" in log and "1 passed" in log
    assert "== old" not in log, "unchanged projects are not tested again"


@pytest.mark.parametrize("task,reason", [("project False", "FAILED: new-one"), ("project untested", "there are no tests")])
def test_new_project_needs_passing_tests(server, task, reason):
    job, log = run(server, task)
    assert job["status"] == "tests_failed" and reason in job["detail"], (job, log)


def test_check_script_cannot_be_loosened(server):
    job, log = run(server, "loosen")
    assert job["status"] == "tests_failed" and "FAILED: old" in job["detail"], (job, log)
    assert "check.sh" in job["warnings"][0] and not job["tests_note"], "it decides how tests run, but is no test itself"


@pytest.mark.parametrize("task,status", [("retest", "succeeded"), ("retest and loosen", "tests_failed")])
def test_a_project_test_may_change_but_not_with_a_looser_check_script(server, task, status):
    job, log = run(server, task)
    assert job["status"] == status and "projects/old/tests/test_old.py" in job["tests_note"], (job, log)
    assert "FAILED: old" in log and len(job["warnings"]) == int(status == "tests_failed")


@pytest.mark.parametrize("text", ['default_repo = "nope"', "[server]\nport = 1"])
def test_mistakes_in_local_settings_are_caught(tmp_path, text):
    (tmp_path / "config.toml").write_text("")
    (tmp_path / "config.local.toml").write_text(text)
    with pytest.raises(ValueError):
        config.load(tmp_path / "config.toml")
