"""Lets a chat app such as Open WebUI send jobs, by looking like an OpenAI-style model.

The first message in a chat starts a job and the reply shows its progress. Closing the chat
does not stop the job. Everything the agent wrote is shown inside code, never as formatting:
a chat app would otherwise load an image the agent links to, which could leak code.
"""
import asyncio
import json
import re
import time
import uuid

from . import results
from .github import clean, fence, fence_inline
from .store import ACTIVE, FINISHED

MODEL = "coding-agent"
JOB_ID = r"\d{8}-\d{6}-[0-9a-f]{6}"
COMMAND = re.compile(rf"/?(help|list|status|diff|log|cancel|pr)(?:\s+`?({JOB_ID})`?)?[.!?]?", re.I)
KEEPALIVE_S = 15
DIFF_LIMIT = 30_000

HELP = """Describe a coding task and I'll start a job for it. For example:

> Create a Python project called wordfreq that prints the most common words in a text file.

Each chat follows one job. In that chat you can send:
- `status`: progress or the result
- `diff`: the changes
- `log`: errors and test output
- `cancel`: stop the job
- `pr`: open a missing pull request
- `/new <task>`: start another job
- `/repo <name> <task>`: start a job in a specific repo
- `list`: recent jobs
"""
ICONS = {"succeeded": "✅", "tests_failed": "❌", "no_changes": "➖", "cancelled": "🛑"}


def text_of(message):
    content = message.get("content") or ""
    if isinstance(content, list):
        content = "\n".join(str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") == "text")
    return str(content).strip()


def background_reply(text):
    """Chat apps ask the model for titles, tags and so on. Those must never start a job."""
    if '"title"' in text:
        return '{"title": "Coding job"}'
    for key in ("tags", "follow_ups", "queries"):
        if f'"{key}"' in text:
            return json.dumps({key: []})
    return "Coding jobs only start from a chat with streaming turned on."


class Chat:
    def __init__(self, cfg, engine):
        self.c, self.engine, self.store = cfg, engine, engine.store

    async def reply(self, messages):
        """Yields the answer to a conversation, piece by piece."""
        asked = [m for m in messages if m.get("role") == "user"]
        text = text_of(asked[-1]) if asked else ""
        current = self._job_in(messages)

        if m := COMMAND.fullmatch(text):
            name, job = m[1].lower(), self.store.get(m[2]) if m[2] else current
            if name == "help":
                yield HELP
            elif name == "list":
                yield self._list()
            elif not job:
                yield "I don't know which job you mean. Send `list` to see recent jobs, then for example `status <job id>`."
            else:
                async for piece in getattr(self, "_" + name)(job):
                    yield piece
            return

        repo, task = self.c.default_repo, text
        fresh = not current
        if m := re.match(r"/new\s+(.+)", text, re.S):
            fresh, task = True, m[1]
        elif m := re.match(r"/repo\s+(\S+)\s+(.+)", text, re.S):
            fresh, repo, task = True, m[1], m[2]
        if not fresh:
            yield (f"This chat belongs to job `{current['id']}` ({current['status']}), and I can't change a job "
                   "after it starts yet. Nothing new was started.\n\nSend `status` or `diff` to see it, or "
                   "`/new <task>` to start another job. A new job starts from the code on the main branch, so "
                   "merge the earlier pull request first if you want to build on it.")
        elif repo not in self.c.repos:
            yield f"There is no repo called {fence_inline(repo)}. Choose one of: {', '.join(f'`{r}`' for r in self.c.repos)}."
        elif len(task.split()) < 4:
            yield HELP
        elif len(task) > 50_000:
            yield "That task is too long. Please keep it under 50,000 characters."
        else:
            # Sending the same message twice follows the first job instead of starting another.
            same = [j for j in self.store.list(limit=100)
                    if (j["repo"], j["task"]) == (repo, task) and j["status"] in ("queued", *ACTIVE)]
            job = same[0] if same else self.engine.submit(repo, task, self.c.timeout_s, None)[0]
            async for piece in self._status(job):
                yield piece

    def _job_in(self, messages):
        """The job this chat is about: the latest one named at the start of a reply."""
        for m in reversed(messages):
            if m.get("role") == "assistant" and (found := re.match(rf"Job `({JOB_ID})`", text_of(m))):
                if job := self.store.get(found[1]):
                    return job
        return None

    def _list(self):
        rows = [f"- `{j['id']}` {j['status']}, {j['repo']}: {fence_inline(j['task'][:80])}"
                + (f" [pull request]({j['pr_url']})" if j["pr_url"] else "") for j in self.store.list(limit=10)]
        return "\n".join(rows) or "No jobs yet."

    async def _status(self, job):
        """Follows a job until it ends."""
        job_id, shown, last, quiet = job["id"], 0, None, time.monotonic()
        yield f"Job `{job_id}` in **{job['repo']}**\n\n"
        while True:
            job = self.store.get(job_id)
            new = ""
            if job["status"] != last:
                last = job["status"]
                new += {"queued": "- Waiting to start\n", "running": "- Working\n", "verifying": "- Checking the result in a clean sandbox\n",
                        "publishing": "- Opening a pull request\n"}.get(last, "")
                if last == "queued" and self.engine.waiting_reason:
                    new += f"- On hold: {fence_inline(self.engine.waiting_reason)}\n"
            if job["status"] != "queued":
                raw = results.read_untrusted(self.engine.folder(job) / "out/events.jsonl", 20_000_000)
                progress = results.parse_events(raw)["progress"]
                new += "".join(f"  - {fence_inline(p[:160])}\n" for p in progress[shown:])
                shown = len(progress)
            if job["status"] in FINISHED:
                yield new + "\n" + self._result(job)
                return
            if new or time.monotonic() - quiet > KEEPALIVE_S:
                quiet = time.monotonic()
                yield new
            await asyncio.sleep(1)

    @staticmethod
    def _result(job):
        parts = [f"{ICONS.get(job['status'], '⚠️')} **{job['status'].replace('_', ' ').capitalize()}**"]
        if job["pr_url"]:
            parts.append(f"**[Review the pull request]({job['pr_url']})**")
        elif job["pr_error"]:
            parts.append(f"No pull request: {fence_inline(job['pr_error'])}\n\nSend `pr` to try again.")
        if job["files_changed"]:
            parts.append(f"{job['files_changed']} file(s) changed, +{job['lines_added']} -{job['lines_removed']}. "
                         "Send `diff` to see them.")
        parts += [f"⚠️ {fence_inline(w)}" for w in job["warnings"]]
        if job["detail"]:
            parts.append(fence(clean(job["detail"])))
        if job["summary"]:
            parts.append("The agent's own summary, not verified:\n\n" + fence(clean(job["summary"])))
        return "\n\n".join(parts) + "\n"

    async def _diff(self, job):
        patch = clean(results.read_untrusted(self.engine.folder(job) / "changes.patch", DIFF_LIMIT).decode(errors="replace"))
        cut = "\n\nThe rest is too long to show here." if len(patch) >= DIFF_LIMIT - 10 else ""
        shown = fence(patch).replace("text\n", "diff\n", 1) + cut if patch else "There are no checked changes yet."
        yield f"Job `{job['id']}`\n\n{shown}"

    async def _log(self, job):
        folder, parts = self.engine.folder(job), []
        for name, file in (("Setup", "out/setup.log"), ("Agent errors", "out/agent.log"), ("Tests", "tests.log")):
            if text := clean(results.read_untrusted(folder / file, 6000, tail=True).decode(errors="replace")).strip():
                parts.append(f"{name}:\n\n{fence(text)}")
        yield f"Job `{job['id']}`\n\n" + ("\n\n".join(parts) or "There is no output yet.")

    async def _cancel(self, job):
        if job["status"] in FINISHED:
            yield f"Job `{job['id']}` had already finished: {job['status']}."
        else:
            self.engine.cancel(job["id"])
            yield f"Job `{job['id']}` is being cancelled."

    async def _pr(self, job):
        yield f"Job `{job['id']}`\n\n"
        if not job["pr_url"]:
            if job["status"] not in ("succeeded", "tests_failed"):
                yield f"It is '{job['status']}', so there is nothing to publish."
                return
            await self.engine.publish(job, passed=job["status"] == "succeeded")
            job = self.store.get(job["id"])
        yield (f"**[Review the pull request]({job['pr_url']})**" if job["pr_url"]
               else f"No pull request: {fence_inline(job['pr_error'] or 'unknown error')}")


async def as_stream(pieces):
    """The OpenAI streaming format."""
    head = {"id": "chatcmpl-" + uuid.uuid4().hex, "object": "chat.completion.chunk", "created": int(time.time()), "model": MODEL}

    def event(delta, end=None):
        return f"data: {json.dumps({**head, 'choices': [{'index': 0, 'delta': delta, 'finish_reason': end}]})}\n\n"
    yield event({"role": "assistant", "content": ""})
    async for piece in pieces:
        yield event({"content": piece})
    yield event({}, "stop") + "data: [DONE]\n\n"


def as_message(text):
    return {"id": "chatcmpl-" + uuid.uuid4().hex, "object": "chat.completion", "created": int(time.time()), "model": MODEL,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}
