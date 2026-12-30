"""Lets a chat app such as Open WebUI send jobs, by looking like an OpenAI-style model.

The first message in a chat starts a job and the reply shows its progress. Later messages
continue it, with the same conversation and pull request. Closing the chat does not stop the job. Everything the agent wrote is shown inside code, never as formatting:
a chat app would otherwise load an image the agent links to, which could leak code.
"""
import asyncio
import json
import re
import time
import uuid

from . import results
from .config import SEARCH_SITE
from .github import clean, fence, fence_inline
from .store import FINISHED

MODEL = "coding-agent"
RESEARCH_MODEL = "research-agent"
JOB_ID = r"\d{8}-\d{6}-[0-9a-f]{6}"
COMMAND = re.compile(rf"/?(help|list|status|diff|log|cancel|pr)(?:\s+`?({JOB_ID})`?)?[.!?]?", re.I)
# Not worth starting a job for.
POLITE = re.compile(r"(ok(ay)?|thanks?|thank you|great|nice|cool|perfect|awesome|lgtm|hi|hello|merged|so much|very much|a lot|it|done|[\s,.!👍🙏])+", re.I)
KEEPALIVE_S = 15
DIFF_LIMIT = 30_000

HELP = """Describe a coding task and I'll start a job for it. For example:

> Create a Python project called wordfreq that prints the most common words in a text file.

When it has finished, reply in the same chat to ask for changes. The agent remembers the
conversation, and an open pull request is updated. You can also send:
- `status`: progress or the result
- `diff`: the changes
- `log`: errors and test output
- `cancel`: stop the job
- `pr`: open a missing pull request
- `/new <task>`: start something unrelated
- `/repo <name> <task>`: start a job in a specific repo
- `list`: recent jobs
"""
NOT_DONE = {False: "No pull request", True: "The pull request was not updated"}
RESEARCH_HELP = """Ask a question and I'll search the web and read pages to answer it. For example:

> Compare the three most popular Python web frameworks for a small API, with sources.

Reply in the same chat to ask more; I remember the conversation. You can also send `status`, `log`, `cancel`, `list`,
or `/new <question>`. I can't see your code or change anything: for that, choose the `coding-agent` model.
"""
ICONS = {"succeeded": "✅", "tests_failed": "❌", "no_changes": "➖", "cancelled": "🛑"}


def text_of(message):
    content = message.get("content") or ""
    if isinstance(content, list):
        content = "\n".join(str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") == "text")
    return str(content).strip()


def readable(text):
    """Shows an agent's answer with its formatting, but so that nothing loads or runs by itself.

    A web page may have tricked the agent, and an image's address could carry the conversation out.
    So images, HTML and special code blocks (which chat apps may run) are disarmed with an invisible
    character, and links show where they really go.
    """
    text = re.sub(r"<(?=[A-Za-z/!?])", "<\u200b", re.sub(r"!(?=\[)", "!\u200b", clean(text)))
    text = re.sub(r"\[([^\[\]\n]*)\]\((https?://(?:[^\s()<>]|\([^\s()<>]*\))+)(?:\s+[\"'][^\"'\n]*[\"'])?\)", r"\1 (\2)", text)
    text = text.replace("](", "]\u200b(")
    return re.sub(r"(?m)^([^\w`~\n]*(?:\d+[.)])?[^\w`~\n]*)(`{3,}(?=[^`\n]*$)|~{3,})[^\n]*$", r"\1\2", text)


def background_reply(text):
    """Chat apps ask the model for titles, tags and so on. Those must never start a job."""
    if '"title"' in text:
        return '{"title": "Coding job"}'
    for key in ("tags", "follow_ups", "queries"):
        if f'"{key}"' in text:
            return json.dumps({key: []})
    return "Coding jobs only start from a chat with streaming turned on."


class Chat:
    def __init__(self, cfg, engine, model=MODEL):
        self.kind = "research" if model == RESEARCH_MODEL else "code"
        self.help = RESEARCH_HELP if self.kind == "research" else HELP
        self.c, self.engine, self.store = cfg, engine, engine.store

    async def reply(self, messages):
        """Yields the answer to a conversation, piece by piece."""
        asked = [m for m in messages if m.get("role") == "user"]
        text = text_of(asked[-1]) if asked else ""
        current = self._job_in(messages)

        if m := COMMAND.fullmatch(text):
            name, job = m[1].lower(), self.store.get(m[2]) if m[2] else current
            if name == "help":
                yield self.help
            elif name == "list":
                yield self._list()
            elif not job:
                yield "I don't know which job you mean. Send `list` to see recent jobs, then for example `status <job id>`."
            else:
                async for piece in getattr(self, "_" + name)(job):
                    yield piece
            return

        research = self.kind == "research"
        repo, task = "research" if research else self.c.default_repo, text
        switched = current and current["kind"] != self.kind  # you chose the other model in this chat
        fresh = not current or switched
        if m := re.match(r"/new\s+(.+)", text, re.S):
            fresh, task = True, m[1]
        elif not research and (m := re.match(r"/repo\s+(\S+)\s+(.+)", text, re.S)):
            fresh, repo, task = True, m[1], m[2]
        parent = None if fresh else current["id"]
        if not fresh:
            repo = current["repo"]
        # Sending the same message twice follows the first job instead of starting another.
        same = next((j for j in self.store.list(limit=100) if (j["repo"], j["task"], j["parent_id"]) == (repo, task, parent)
                     and self.store.latest(j)["finished_at"] is None), None)
        if same:
            async for piece in self._status(same):
                yield piece
        elif not fresh and (busy := self.engine.working_on(current["thread_id"])):
            yield (f"I'm still working on job `{busy['id']}`, so nothing new was started. Send this again when it has "
                   "finished, or send `cancel` first. `status` shows its progress.")
        elif not (fresh and not research) and (not task or POLITE.fullmatch(task)):
            yield self.help if fresh else (
                "Nothing was started. Reply with what you would like next, or `/new <task>` for something unrelated.")
        elif not research and repo not in self.c.repos:
            yield f"There is no repo called {fence_inline(repo)}. Choose one of: {', '.join(f'`{r}`' for r in self.c.repos)}."
        elif fresh and len(task.split()) < (2 if research else 4):
            yield self.help
        elif len(task) > 50_000:
            yield "That task is too long. Please keep it under 50,000 characters."
        else:
            job = self.engine.submit(repo, task, self.c.timeout_s, None, parent, self.kind)[0]
            if switched and not research:
                self.store.update(job["id"], start_note="A coding job cannot see the research in this chat. Include the parts it needs")
            async for piece in self._status(job):
                yield piece

    def _job_in(self, messages):
        """The job this chat is about: the latest one named at the start of a reply."""
        for m in reversed(messages):
            if m.get("role") == "assistant" and (found := re.match(rf"Job `({JOB_ID})`", text_of(m))):
                if job := self.store.get(found[1]):
                    return self.store.latest(job)
        return None

    def _list(self):
        rows = [f"- `{j['id']}` {j['status']}, {j['repo']}: "
                + (f"automatic repair of `{j['parent_id']}`" if j["repair"] else fence_inline(j["task"][:80]))
                + (f" [pull request]({j['pr_url']})" if j["pr_url"] else "") for j in self.store.list(limit=10)]
        return "\n".join(rows) or "No jobs yet."

    async def _status(self, job):
        """Follows a job, and any automatic repairs of it, until it ends."""
        job_id, shown, last, quiet, noted = job["id"], 0, None, time.monotonic(), False
        yield f"Job `{job_id}` in **{job['repo']}**" + (f", continuing `{job['parent_id']}`" if job["parent_id"] else "") + "\n\n"
        while True:
            job = self.store.get(job_id)
            new = ""
            if job["start_note"] and not noted:
                noted = True
                new += f"- {fence_inline(job['start_note'])}\n"
            if job["status"] != last:
                last = job["status"]
                new += {"queued": "- Waiting to start\n", "running": "- Working\n", "verifying": "- Checking the result in a clean sandbox\n",
                        "publishing": f"- {'Updating the' if job['pr_branch'] else 'Opening a'} pull request\n"}.get(last, "")
                if last == "queued" and self.engine.waiting_reason:
                    new += f"- On hold: {fence_inline(self.engine.waiting_reason)}\n"
            if job["status"] != "queued":
                raw = results.read_untrusted(self.engine.folder(job) / "out/events.jsonl", 20_000_000)
                progress = results.parse_events(raw)["progress"]
                new += "".join(f"  - {fence_inline(p[:160])}\n" for p in progress[shown:])
                shown = len(progress)
            if job["status"] in FINISHED:
                if following := self.store.repaired_by(job):
                    yield new + (f"- The tests failed. Attempt {following['repair'] + 1} of {self.c.max_repairs + 1}, "
                                 f"as job `{following['id']}`\n")
                    job_id, shown, last, noted = following["id"], 0, None, False
                    continue
                yield new + "\n" + self._result(job)
                return
            if new or time.monotonic() - quiet > KEEPALIVE_S:
                quiet = time.monotonic()
                yield new
            await asyncio.sleep(1)

    def _result(self, job):
        if job["kind"] == "research" and job["summary"]:
            log = results.read_untrusted(self.engine.folder(job) / "sites.jsonl", 2_000_000)
            sites = [s for s in results.parse_sites(log)["allowed"] if s != SEARCH_SITE]
            done = "✅ **Answer**" if job["status"] == "succeeded" else (
                f"⚠️ **{job['status'].replace('_', ' ').capitalize()}**, so this may be incomplete")
            opened = ", ".join(fence_inline(s) for s in sites[:20]) or "none, so this is from search results or memory"
            return f"{done}\n\n{readable(job['summary'])}\n\n---\nWebsites the agent opened: {opened}\n"
        parts = [f"{ICONS.get(job['status'], '⚠️')} **{job['status'].replace('_', ' ').capitalize()}**"
                 + (f" after {job['repair'] + 1} attempts" if job["repair"] else "")]
        if job["repair"] and job["status"] == "no_changes":
            parts.append(f"The agent changed nothing more, so the tests still fail as in job `{job['parent_id']}`.")
        if job["pr_url"]:
            parts.append(f"**[Review the pull request]({job['pr_url']})**")
        elif job["pr_error"]:
            parts.append(f"{NOT_DONE[bool(job['pr_branch'])]}: {fence_inline(job['pr_error'])}\n\nSend `pr` to try again.")
        elif job["pr_branch"]:
            parts.append(f"Pull request {job['pr_number']} was not changed." + (
                " Reply to have this fixed, or send `pr` to add it anyway." if job["status"] == "tests_failed" else ""))
        if job["files_changed"]:
            parts.append(f"{job['files_changed']} file(s) changed{' in total' if job['parent_id'] else ''}, "
                         f"+{job['lines_added']} -{job['lines_removed']}. "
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
        job = self.store.latest(job)
        if job["status"] in FINISHED:
            yield f"Job `{job['id']}` had already finished: {job['status']}."
        else:
            yield f"Job `{self.engine.cancel(job['id'])['id']}` is being cancelled."

    async def _pr(self, job):
        yield f"Job `{job['id']}`\n\n"
        if not job["pr_url"]:
            if job["kind"] != "code" or job["status"] not in ("succeeded", "tests_failed"):
                yield f"It is '{job['status']}', so there is nothing to publish."
                return
            if busy := self.engine.working_on(job["thread_id"]):
                yield f"Job `{busy['id']}` is still working on this. Wait for it, or cancel it first."
                return
            await self.engine.publish(job, passed=job["status"] == "succeeded")
            job = self.store.get(job["id"])
        yield (f"**[Review the pull request]({job['pr_url']})**" if job["pr_url"]
               else f"{NOT_DONE[bool(job['pr_branch'])]}: {fence_inline(job['pr_error'] or 'unknown error')}")


async def as_stream(pieces, model=MODEL):
    """The OpenAI streaming format."""
    head = {"id": "chatcmpl-" + uuid.uuid4().hex, "object": "chat.completion.chunk", "created": int(time.time()), "model": model}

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
