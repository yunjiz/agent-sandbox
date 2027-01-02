"""The admin page with made-up jobs, to try it or to take pictures: python -m dispatcher.demo

It uses a temporary folder and its own port, and starts no sandboxes. Your real jobs are not touched or shown.
"""
import asyncio
import json
import random
import sys
import tempfile
import time
from pathlib import Path

import uvicorn

from . import admin
from .__main__ import create_app
from .config import Config, Repo
from .engine import Engine

PORT = 8099
TOKEN = "demo"
HOUR, DAY = 3600, 86400
REPOS = {n: Repo(test_command="./check.sh --test", github=f"example/{n}") for n in ("playground", "webshop")}
PATCH = """diff --git a/shipping.js b/shipping.js
--- a/shipping.js
+++ b/shipping.js
@@ -1,6 +1,8 @@
 export function shipping(total, method) {
   if (method === "standard") return total >= 5000 ? 0 : 495;
-  throw new Error("unknown method");
+  if (method === "express") return 995;
+  throw new Error(`unknown method: ${method}`);
 }
"""
QUESTION = """**Which refund rule should apply when a customer cancels?**

1. Full refund up to 7 days before (Recommended): then half until 48 hours before, and nothing after that
2. Full refund at any time: the simplest rule
3. No refunds: only the booking fee is returned"""
PLAN = """## Plan
1. Add an `export` command to `cli.py` that writes the report as CSV.
2. Quote fields that contain commas or line breaks with the standard `csv` module.
3. Add tests for empty reports, quotes and non-English text.

**Not included:** Excel files. They would need a new package."""
PAST = ["Add a number base converter", "Sort contacts by last name", "Fix rounding in invoice totals", "Add dark mode to the settings page",
        "Retry failed downloads", "Show file sizes in the list", "Speed up the search index", "Validate email addresses", "Add a word counter",
        "Cache exchange rates for an hour", "Group log lines by request", "Support durations like 1h30m"]


class DemoEngine(Engine):
    """Keeps the queue and the buttons, but runs nothing."""

    async def start(self):
        self._loop_task = asyncio.create_task(asyncio.sleep(0))
        fill(self)

    async def stop(self):
        pass

    def pause(self, on):
        super().pause(on)
        self._wake.clear()

    def cancel(self, job_id):
        self._finish(job_id, "cancelled")
        self.tasks.pop(job_id, None)
        return self.store.get(job_id)

    async def publish(self, job, passed):
        self.store.update(job["id"], pr_error="this is only a demo")


class DemoAdmin(admin.Admin):
    async def _around(self):
        names = (self.c.proxy, self.c.package_proxy, self.c.internet_proxy)
        return {"proxies": dict.fromkeys(names, True), "model": {"running": 2, "waiting": 0},
                "github_token": {"expires": time.strftime("%Y-%m-%d", time.localtime(time.time() + 12 * DAY)), "days": 12, "warn": True}}


def fill(engine):
    store, now, rnd = engine.store, time.time(), random.Random(4)

    def job(task, ago, status, repo="playground", parent=None, kind="code", steps=(), **values):
        made = store.add(repo, task, 1800, None, parent and parent["id"], kind, values.pop("repair", 0))[0]
        begun = now - ago
        ended = {} if status in ("queued", "running", "verifying") else {"finished_at": begun + values.get("agent_seconds", 90)}
        if status != "queued":
            values = {"started_at": begun, "attempts": 1, **values}
        if "agent_seconds" in values:
            values = {"steps": 14, "tool_calls": 19, "input_tokens": 212_000, "output_tokens": 7_400, **values}
        findings = values.pop("findings", None)
        store.update(made["id"], status=status, created_at=begun, **ended, **values, **({"findings": json.dumps(findings)} if findings else {}))
        made = store.get(made["id"])
        out = engine.folder(made) / "out"
        out.mkdir(parents=True)
        (out / "events.jsonl").write_text("".join(json.dumps(
            {"type": "tool_use", "part": {"tool": tool, "state": {"input": {"command": what}}}}) + "\n" for tool, what in steps))
        if values.get("files_changed"):
            (out.parent / "changes.patch").write_text(PATCH)
        if status in ("queued", "running", "verifying"):
            engine.tasks.update({made["id"]: None} if status != "queued" else {})
        return made

    def merged(number, **values):
        return {"pr_url": f"https://github.com/example/playground/pull/{number}", "pr_number": number, **values}

    for day in range(29, 0, -1):
        for _ in range(rnd.choice((0, 1, 1, 2, 3, 4))):
            name, how = rnd.choice(PAST), rnd.random()
            ago, seconds = day * DAY + rnd.randrange(8 * HOUR), rnd.randrange(30, 600)
            used = {"agent_seconds": seconds, "input_tokens": seconds * 1500, "output_tokens": seconds * 60}
            if how < .76:
                job(name + ", with tests", ago, "succeeded", rnd.choice(("playground", "playground", "webshop")), title=name, files_changed=3,
                    lines_added=rnd.randrange(8, 240), lines_removed=rnd.randrange(30), **merged(rnd.randrange(10, 60)), **used)
            elif how < .86:
                job(name, ago, rnd.choice(("tests_failed", "timed_out")), dismissed=1, **used)
            else:
                job("How does the build decide which tests to run?", ago, "no_changes", summary="It runs every folder that has changed.", **used)

    first = job("Add a CSV export to the report tool", 5 * HOUR, "succeeded", kind="plan", agent_seconds=48, summary=PLAN)
    store.update(first["id"], title="CSV export for the report tool")
    failing = job("Make the importer handle files of 10 GB", 4 * HOUR, "tests_failed", agent_seconds=610, title="Read large imports in parts",
                  files_changed=4, lines_added=121, lines_removed=38, detail="tests exited with code 1: FAILED tests/test_import.py::test_memory",
                  summary="I tried to fix the memory test, but it still uses 80 MB more than allowed.")
    job("The tests failed after your changes. Find the cause and fix it.", 3.8 * HOUR, "tests_failed", parent=failing, repair=1, agent_seconds=420,
        files_changed=4, lines_added=133, lines_removed=41, detail="tests exited with code 1: FAILED tests/test_import.py::test_memory",
        summary="The index is now written in parts. `test_memory` still fails: the parser keeps every row.")
    coded = job("We now also offer express shipping", 2 * HOUR, "succeeded", "webshop", title="Add flat-rate express shipping", agent_seconds=96, files_changed=2,
                lines_added=14, lines_removed=1, summary="`shipping()` now accepts **express**, at a flat 9.95. All 8 tests pass.",
                **merged(31), steps=[("read", "shipping.js"), ("edit", "shipping.js"), ("bash", "npm test")])
    job("Review", 1.9 * HOUR, "succeeded", "webshop", coded, "review", agent_seconds=140, pr_repo="example/webshop", background=1, review_commit="0" * 40,
        review_url="https://github.com/example/webshop/pull/31", findings={"disproved": 2, "unusable": 0, "more": 0, "items": [
            {"n": 1, "severity": "medium", "file": "shipping.js", "line": 3, "checked": True, "inline": True,
             "problem": "Express shipping also applies to an empty cart.", "failure_example": "`shipping(0, \"express\")` returns 995 instead of 0."}]}, **merged(31))
    job("Customers can now cancel a tour. Write the refund function.", 20 * 60, "needs_input", agent_seconds=34, summary=QUESTION)
    job("Add a search box to the order list", 4 * 60, "running", "webshop", title=None, steps=[("read", "orders.js"), ("edit", "orders.js"), ("bash", "npm test")])
    job("Translate the error messages to German", 70, "running", steps=[("grep", "raise ValueError"), ("read", "messages.py")])


def main():
    with tempfile.TemporaryDirectory() as folder:
        cfg = Config(port=PORT, data_dir=Path(folder) / "data", repos=REPOS, default_repo="playground", max_running=6)
        cfg.data_dir.mkdir()
        (cfg.data_dir / "token").write_text(TOKEN)
        print(f"Open http://127.0.0.1:{PORT}/admin and sign in with the token: {TOKEN}", file=sys.stderr)
        uvicorn.run(create_app(cfg, DemoEngine, DemoAdmin), host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
