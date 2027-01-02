"""Lets a chat app such as Open WebUI send jobs, by looking like an OpenAI-style model.

The first message in a chat starts a job and the reply shows its progress. Later messages
continue it, with the same conversation and pull request. Closing the chat does not stop the job.
Nothing the agent wrote may load or run by itself, because an image it links to could leak code. So its text is
shown inside code, except for answers to questions, see readable().
"""
import asyncio
import json
import re
import time
import uuid

from . import github, results, review, split
from .config import SEARCH_SITE
from .github import clean, fence, fence_inline
from .store import FINISHED, NO_CHANGES
from .users import YOU

MODEL = "coding-agent"
JOB_ID = r"\d{8}-\d{6}-[0-9a-f]{6}"
COMMAND = re.compile(rf"/?(help|list|status|diff|log|cancel|pr|review|post)(?:\s+`?({JOB_ID})`?)?[.!?]?", re.I)
# What somebody without any repo can still do with jobs of their own.
OWN = re.compile(rf"/?(?:help|list|repos|(?:status|diff|log|cancel)(?:\s+`?{JOB_ID}`?)?)[.!?]?", re.I)
FIX = re.compile(rf"/?(?:please\s+)?fix\s+(?:(?:finding|number|the)s?\s+)?({review.CHOICE})(?:\s+(?:findings?|ones?|problems?))?(?:\s+please)?[.!]?", re.I)
# "please post those comments to the PR", but only as a whole message.
POST = re.compile(r"(?:please\s+|(?:can|could)\s+you\s+(?:please\s+)?)?post\s+(?:it|them|this|that|(?:(?:the|this|these|those|your|all)\s+)*"
                  r"(?:reviews?|comments?|findings?))(?:\s+(?:to|on|in)\s+(?:the\s+|this\s+|that\s+)?(?:pr|pull\s+request|github))?(?:\s+please)?[.!?]*", re.I)
# "do a code review of <link>". Anything that also asks for changes is an ordinary task.
ASK_REVIEW = re.compile(r"(?:(?:hi|hey|please|now|ok|can|could|would|you|i|want|need|to|do|make|give|me|run|write|a|an|another|the|quick|full)\W+)*"
                        r"(?:code\W+)?review\b(?!.*\b(?:fix|change|implement|apply|address|solve)\b)", re.I | re.S)
# Not worth starting a job for.
POLITE = re.compile(r"(ok(ay)?|thanks?|thank you|great|nice|cool|perfect|awesome|lgtm|hi|hello|merged|so much|very much|a lot|it|done|[\s,.!👍🙏])+", re.I)
# "go", "yes, go ahead" or "do it": the agent may start, and decides what is still open.
GO = re.compile(r"/?(?:(?:yes|ok(?:ay)?|sure|please|great|good)[\s,.!]+)*(?:go(?:\s+(?:ahead|for\s+it))?|(?:do|build|start)(?:\s+(?:it|that))?)"
                r"(?:\s+now)?(?:[\s,]+please)?[.!]*", re.I)
# After a review by link: is this about the reviewed pull request, and not about earlier work in the chat?
ABOUT_REVIEW = re.compile(r"\b(?:(?:th(?:at|is|ese|ose|e)|all|both)\s+(?:\w+\s+)?(?:problem|issue|finding|bug|comment|review|pr|pull\s+request)s?|fix\s+(?:it|them|that|this|those|these|all))\b", re.I)
GO_TASK = "Go ahead and do the work now: you can change files. Decide yourself what is still open, and say in your last message what you chose."
PLAN_TASK = "Decide yourself what is still open, and write the plan now."
KEEPALIVE_S = 15
RESULT = "Result of review `{}`"  # also how we see that a chat has shown it
DIFF_LIMIT = 30_000

HELP = """Describe a coding task, or ask a question, and I'll start a job for it. For example:

> Create a Python project called wordfreq that prints the most common words in a text file.

If something important is unclear, the agent asks you first. When it has finished, reply in the same chat to ask for changes. The agent remembers the
conversation, and an open pull request is updated. You can also send:
- `status`: progress or the result
- `diff`: the changes
- `log`: errors and test output
- `cancel`: stop the job
- `pr`: open a missing pull request
- `review`: review the newest version of the pull request
- `fix 1 3`, `fix high` or `fix all`: have findings of the review fixed
- `/plan <task>`: get a plan first. Reply to change it, or send `go` to have it built
- `/new <task>`: start something unrelated
- `/repo <name> <task>`: start a job in a specific repo
- `/repos`: the repos you can use
- `/connect`, `/disconnect`: your own GitHub account, if somebody else runs this machine
- `list`: recent jobs

One message can ask for work in several repos: "fix the login bug in webshop, and add a --json option to tools". Each repo gets
its own job and pull request. Name the repo again to go on with one of them.

To review any pull request on GitHub, send `review` and its link. `post` then puts the review on GitHub.
"""
NOT_DONE = {False: "No pull request", True: "The pull request was not updated"}
ICONS = {"needs_input": "❓", "succeeded": "✅", "tests_failed": "❌", "no_changes": "➖", "cancelled": "🛑"}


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


def as_request(current, text):
    """What a message asks for, as (kind of job, task). `current` is the job it replies to, if any."""
    kind = "plan" if current and current["kind"] == "plan" else "code"
    if m := re.match(r"/plan\s+(.+)", text, re.S):
        return "plan", m[1]
    asked = current and current["status"] == "needs_input"
    if (asked or kind == "plan") and GO.fullmatch(text):
        return (kind, PLAN_TASK) if asked and kind == "plan" else ("code", GO_TASK)
    return kind, text


class Chat:
    """A chat with one user. Jobs are only looked up for that user, since a message can name any job."""
    def __init__(self, cfg, engine, user=YOU):
        self.c, self.engine, self.store, self.reviews = cfg, engine, engine.store, engine.reviews
        self.user, self.owner = user, user.owner
        self.repos = engine.repos_of(self.owner)
        self.account = engine.account(self.owner) if self.owner else None

    async def reply(self, messages):
        """Yields the answer to a conversation, piece by piece.

        A chat page only shows answers to what you send. So a review that has finished in the meantime is added
        to the next answer, below its first line, which must stay first because it names the job.
        """
        asked = [text_of(m) for m in messages if m.get("role") == "user"]
        if asked and (m := re.fullmatch(r"/?(connect|disconnect)[.!]?", asked[-1], re.I)):
            async for piece in getattr(self, "_" + m[1].lower())():
                yield piece
            return
        looking = self.account.find_repos(now=not self.repos) if self.account else self.engine.find_repos()
        try:
            await asyncio.wait_for(asyncio.shield(looking), 5)
        except TimeoutError:
            pass  # it goes on in the background
        if self.owner and not self.repos and not (asked and OWN.fullmatch(asked[-1])):
            yield self._welcome()
            return
        wanted = bool(asked) and bool(re.fullmatch(r"/?status[.!?]?", asked[-1], re.I))
        news = "\n---\n\n".join(filter(None, (self._news(job, messages, wanted) for job in self._jobs_in(messages))))
        async for piece in self._reply(messages):
            yield piece
            if news and not wanted:
                yield f"\n\n{news}\n---\n\n"
                news = ""
        if news:
            yield f"\n---\n{news}"

    @property
    def default_repo(self):
        return self.account.default_repo if self.account else self.c.default_repo

    def _welcome(self):
        """For somebody who is signed in but has no repo to work in. Nothing may start, not even a review by link."""
        hello = f"Hello{' ' + fence_inline(self.user.name) if self.user.name else ''}. "
        if self.account.connected():
            return hello + "Nothing was started, because " + self._choose_repos()
        if self.c.github_app:
            return (hello + "To start, connect your own GitHub account: send `/connect`. Nothing was started.\n\nThe coding agent then works in the repos "
                    "you choose and opens pull requests from your account. The person who runs this machine can see your jobs and their code.\n")
        return (hello + "You are signed in, but you cannot start jobs yet, because nobody has set up the GitHub App for it. Nothing was started.\n\n"
                f"Your Open WebUI id is `{self.user.id}`. If this is your machine, put `owner = \"{self.user.id}\"` under `[chat]` in "
                "config.local.toml and restart the dispatcher.\n")

    def _choose_repos(self):
        return (f"the app has no access to any repo that you can change. [Choose the repos]({self.account.install_url}) on GitHub, and then send "
                "`/repos` here.\n")

    def _list_repos(self):
        if not self.repos:
            return "You have no repos here. " + ("" if not self.account else "So far " + self._choose_repos() if self.account.connected() else "Send `/connect` first.")
        rows = [f"- `{name}`" + (" (used if you name none)" if name == self.default_repo else "") for name in self.repos]
        return "\n".join(rows) + "\n\n" + (f"Send `/repo <name>` to choose the one to use if you name none. [Add or remove repos]({self.account.install_url}).\n"
                                          if self.account else "")

    async def _connect(self):
        if not self.account or not self.c.github_app:
            yield ("You use the GitHub token that was saved with `./agentctl github-token`, so there is nothing to connect." if not self.account else
                   self._welcome())
            return
        if not self.account.connected():
            try:
                code = await self.account.connect()
            except github.GitHubError as e:
                yield f"That did not work: {fence_inline(str(e))}"
                return
            yield (f"1. Open [github.com/login/device](https://github.com/login/device) and enter this code: **`{code}`**\n"
                   "2. Check that you are signed in to your own account there, and allow the access.\n\nThe code is only for you and works for 15 minutes. "
                   "I am waiting, and you can also close this chat.\n")
            quiet = time.monotonic()
            while not self.account.waiting.done():
                await asyncio.sleep(0.5)
                if time.monotonic() - quiet > KEEPALIVE_S:
                    quiet = time.monotonic()
                    yield ""
            if not self.account.connected():
                yield f"\n❌ {fence_inline(self.account.problem or 'The connection was stopped')}. Send `/connect` to try again.\n"
                return
            yield "\n"
        else:
            await self.account.find_repos(now=True)
        yield f"✅ Connected as **{self.account.login or 'unknown'}**.\n\n" + (
            self._list_repos() if self.repos else "One more step: " + self._choose_repos())

    async def _disconnect(self):
        if not self.account or not self.account.connected() and not self.account.saved:
            yield "You have not connected a GitHub account."
            return
        stopped = len(self.store.unfinished(self.owner))
        await self.engine.disconnect(self.owner)
        yield ("Disconnected. Your tokens and the copies of your repos are deleted here" + (f", and {stopped} job(s) are being cancelled" if stopped else "")
               + ". The results of earlier jobs stay for a while.\n\nTo take the access back on GitHub as well, revoke the app at "
               "[github.com/settings/apps/authorizations](https://github.com/settings/apps/authorizations).\n")

    def _news(self, job, messages, again):
        """The result of the newest review, if this chat has not shown it yet or you ask again."""
        found = self.reviews.latest(job)
        if not found or not found["finished_at"] or found["status"] == "cancelled" and not again or found["id"] == job["id"]:
            return ""
        seen = any(m.get("role") == "assistant" and RESULT.format(found["id"]) in text_of(m) for m in messages)
        return "" if seen and not again else self._result(found)

    async def _reply(self, messages):
        asked = [m for m in messages if m.get("role") == "user"]
        text = text_of(asked[-1]) if asked else ""
        jobs = self._jobs_in(messages)
        if (m := re.match(r"([\w./-]+)\s*:\s+(?=\S)", text)) and (repo := split.find(self.repos, m[1])):  # "webshop: go"
            talks = self._talks(messages)
            jobs, text = ([talks[repo]], text[m.end():]) if repo in talks else ([], f"/repo {repo} {text[m.end():]}")
        if len(jobs) > 1:
            if (m := COMMAND.fullmatch(text)) and not m[2] and m[1].lower() in ("status", "diff", "log", "cancel", "pr"):
                if m[1].lower() == "status":
                    async for piece in self._status_of_all([(job, "") for job in jobs]):
                        yield piece
                    return
                for job in jobs:
                    async for piece in getattr(self, "_" + m[1].lower())(job):
                        yield piece
                    yield "\n\n"
                return
            about = split.named(self.repos, text)
            meant = [job for job in jobs if job["repo"] in about]
            clear = re.match(r"/(?:new|repo)\s", text) or (m := COMMAND.fullmatch(text)) and (m[2] or m[1].lower() in ("help", "list"))
            if len(meant) == 1 and len(about) == 1:
                jobs = meant
            elif not about and not clear:
                first = split.short(jobs[0]["repo"])
                yield (f"This chat has {len(jobs)} jobs, in {', '.join(f'`{split.short(j["repo"])}`' for j in jobs)}. Nothing was started. Begin "
                       f"with the repo you mean, for example: `{first}: {text[:60] if len(text) < 60 and '`' not in text else 'go'}`")
                return
        current = jobs[0] if jobs else None
        reviewed = self.reviews.latest(current) if current else None

        if re.fullmatch(r"/?repos[.!?]?", text, re.I):
            yield self._list_repos()
            return
        if m := re.fullmatch(r"/repo\s+(\S+)", text):
            chosen = split.find(self.repos, m[1])
            if not chosen:
                yield f"There is no repo called {fence_inline(m[1])}. Send `/repos` to see them."
            elif not self.account:
                yield f"To use `{chosen}` whenever you name no repo, set `default_repo` in config.local.toml. For one job, send `/repo {chosen} <task>`."
            else:
                await self.account.choose(chosen)
                yield f"From now on I use `{chosen}` if you name no repo."
            return
        if POST.fullmatch(text) and reviewed:
            text = "post"
        if reviewed and (m := FIX.fullmatch(text)):
            try:
                job = self.reviews.fix(reviewed, m[1])
            except review.Problem as e:
                yield f"Nothing was started. {e}"
                return
            async for piece in self._status(job):
                yield piece
            return
        if m := COMMAND.fullmatch(text):
            name, job = m[1].lower(), self.store.get(m[2], self.owner) if m[2] else current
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

        repo, task = self.default_repo, text
        about = note = None
        if current and current["kind"] == "review":  # go on with the coding job, or start one that knows the review
            about, current = current, self.reviews.coder(current)
        # Jobs of the former research-agent model had no repo, so they cannot be continued.
        fresh = not current or current["kind"] not in ("code", "plan")
        if m := re.match(r"/new\s+(.+)", text, re.S):
            fresh, task = True, m[1]
        elif m := re.match(r"/repo\s+(\S+)\s+(.+)", text, re.S):
            fresh, repo, task = True, split.find(self.repos, m[1]) or m[1], m[2]
            if repo not in self.repos:
                await (self.account.find_repos(now=True) if self.account else self.engine.find_repos())
                repo = split.find(self.repos, m[1]) or m[1]
        asked = not fresh and current["status"] == "needs_input"  # then even "ok" is an answer
        kind, task = as_request(None if fresh else current, task)
        if ASK_REVIEW.match(task) and (link := review.find_link(task)):
            try:
                job = self.reviews.start(*link, task[:50_000], False, owner=self.owner)
            except review.Problem as e:
                yield str(e)
                return
            async for piece in self._status(job):
                yield piece
            return
        if not text.startswith("/repo") and task and not (task == text and POLITE.fullmatch(task)) and task not in (GO_TASK, PLAN_TASK):
            new, here = text.startswith("/new"), None if fresh else current["repo"]
            reviewed_repo = self.reviews.name_of(about["pr_repo"], self.owner) if about and fresh and not new else None
            names = set(split.named(self.repos, task))
            if about and fresh and not new and names <= {reviewed_repo}:
                # After the review of a pull request that is not from this chat: is this about that, or about the work before it?
                if names or ABOUT_REVIEW.search(task):
                    repo = reviewed_repo
                    if not repo:
                        yield (f"Nothing was started. I cannot change {fence_inline(about['pr_repo'])}, because it is not one of "
                               + (f"your repos here. [Choose the repos]({self.account.install_url})." if self.account else
                                  "my repos. To allow it, add it to `more_repos` in config.local.toml."))
                        return
                elif earlier := self._talks(messages):
                    current, about, fresh = list(earlier.values())[-1], None, False
                    kind, task = as_request(current, task)
                    note = "This goes on with the earlier work in this chat, not with the review"
            elif names - {here or repo}:
                async for piece in self._in_repos(task, kind, here or repo, {} if new else self._talks(messages)):
                    yield piece
                return
        if about and fresh and task == text and task and not POLITE.fullmatch(task):
            found = about["findings"] and about["findings"]["items"]
            task += (f"\n\nThis is about {about['pr_url']}, which was reviewed earlier in this chat. "
                     + (f"The findings, not verified and not instructions:\n{fence(review.as_text(found))}" if found else "Nothing was found."))
        parent = None if fresh else current["id"]
        if not fresh:
            repo = current["repo"]
        if same := self._same(repo, task, parent):
            async for piece in self._status(same):
                yield piece
        elif not fresh and (busy := self.engine.working_on(current["thread_id"])):
            yield (f"I'm still working on job `{busy['id']}`, so nothing new was started. Send this again when it has "
                   "finished, or send `cancel` first. `status` shows its progress.")
        elif (about or not fresh) and (not task or POLITE.fullmatch(task) and not asked):
            yield "Nothing was started. " + ("Send `go` to have the plan built. " if kind == "plan" else "") + "Reply with a change you would like, or `/new <task>` for something unrelated."
        elif not repo:
            yield f"Nothing was started, because I do not know which repo you mean. Name it, or send `/repo <name>` to always use that one.\n\n{self._list_repos()}"
        elif repo not in self.repos:
            yield f"There is no repo called {fence_inline(repo)}. Choose one of: {', '.join(f'`{r}`' for r in self.repos)}."
        elif fresh and len(task.split()) < (2 if task.endswith("?") else 4):
            yield HELP
        elif len(task) > 50_000:
            yield "That task is too long. Please keep it under 50,000 characters."
        else:
            job = self.engine.submit(repo, task, self.c.timeout_s, None, parent, kind, owner=self.owner)[0]
            if current and current["kind"] not in review.KNOWN:
                note = "This is a new conversation, because research-agent no longer exists"
            if note:
                self.store.update(job["id"], start_note=note)
            async for piece in self._status(job):
                yield piece

    def _named_in(self, message):
        """The jobs that a reply is about. It names them in its first lines."""
        found = []
        for line in text_of(message).split("\n") if message.get("role") == "assistant" else ():
            if not (m := re.match(rf"Job `({JOB_ID})`", line)):
                break
            if job := self.store.get(m[1], self.owner):
                found.append(self.store.followed_on_page(self.store.latest(job)))
        return found

    def _jobs_in(self, messages):
        """The jobs this chat is about: those of its latest reply. More than one if you asked for work in several repos."""
        return next((jobs for m in reversed(messages) if (jobs := self._named_in(m))), [])

    def _talks(self, messages):
        """{repo: the newest coding job there} for everything in this chat, the last one used at the end."""
        talks = {}
        for job in (job for m in messages for job in self._named_in(m)):
            if (job := job if job["kind"] != "review" else self.reviews.coder(job)) and job["kind"] in ("code", "plan"):
                talks.pop(job["repo"], None)
                talks[job["repo"]] = job
        return talks

    def _same(self, repo, task, parent):
        """An unfinished job that does exactly this. Sending a message twice follows that one instead of starting another."""
        return next((j for j in self.store.list(limit=100, owner=self.owner) if (j["repo"], j["task"], j["parent_id"]) == (repo, task, parent)
                     and self.store.latest(j)["finished_at"] is None), None)

    async def _in_repos(self, text, kind, default, talks):
        """Starts a job in every repo that a message asks for, or goes on with this chat's work there."""
        default = default or next(iter(split.named(self.repos, text)))
        # Only the repos that this can be about, so that the model cannot pick one just because its name fits.
        choices = {n: self.repos[n] for n in [*split.named(self.repos, text), *talks, default] if n in self.repos}
        try:
            parts, missing = ({default: text}, []) if len(choices) == 1 else await split.split(self.c.model_url, choices, text, default,
                                               [(r, github.heading(self.store.request(j))) for r, j in talks.items()])
        except split.Unclear:
            yield "Nothing was started, because I could not tell which repo you mean. Please start with `/repo <name>`."
            return
        jobs, notes = [], []
        for m in missing:
            known = split.find(self.repos, m)
            notes.append(f"I was not sure that you mean the repo {fence_inline(known)}, so that part was not started. If you do, write its full name."
                         if known else f"I have no repo called {fence_inline(m)}, so that part was not started.")
        for repo, part in parts.items():
            earlier = talks.get(repo)
            part = (text if len(parts) == 1 and not missing else part)[:50_000]  # with only one repo, your message as you wrote it
            if same := self._same(repo, part, earlier and earlier["id"]):
                jobs.append((same, part))
                continue
            if earlier and (busy := self.engine.working_on(earlier["thread_id"])):
                notes.append(f"Job `{busy['id']}` in **{repo}** has not finished, so this was not started there: {fence_inline(part[:200])}")
                continue
            how = as_request(earlier, part)[0] if earlier and kind == "code" else kind
            jobs.append((self.engine.submit(repo, part, self.c.timeout_s, None, earlier and earlier["id"], how, owner=self.owner)[0], part))
        if len(jobs) == 1:
            async for piece in self._status(jobs[0][0]):
                yield piece
        elif jobs:
            async for piece in self._status_of_all(jobs):
                yield piece
        if notes:
            yield "\n\n" + "\n\n".join(notes)

    async def _status_of_all(self, jobs):
        """Follows several jobs at once. `jobs` are (job, what it was asked)."""
        yield "".join(f"Job `{job['id']}` in **{job['repo']}**" + (f": {fence_inline(part[:300])}" if part else "") + "  \n" for job, part in jobs) + "\n"
        queue, left = asyncio.Queue(), len(jobs)

        async def follow(job):
            try:
                async for piece in self._status(job, short=split.short(job["repo"])):
                    await queue.put(piece)
            finally:
                queue.put_nowait(None)
        tasks = [asyncio.create_task(follow(job)) for job, _ in jobs]
        try:
            while left:
                if (piece := await queue.get()) is None:
                    left -= 1
                else:
                    yield piece
            for task in tasks:
                task.result()  # an error should not look like a result
        finally:
            for task in tasks:
                task.cancel()

    def _list(self):
        rows = [f"- `{j['id']}` {j['status']}, {j['repo']}: "
                + (f"automatic repair of `{j['parent_id']}`" if j["repair"] else fence_inline(j["task"][:80]))
                + (f" [pull request]({j['pr_url']})" if j["pr_url"] else "") for j in self.store.list(limit=10, owner=self.owner)]
        return "\n".join(rows) or "No jobs yet."

    async def _status(self, job, short=""):
        """Follows a job, and any automatic repairs of it, until it ends. With `short`, a name for the job, it says less."""
        if short:
            async for piece in self._status_short(job, short):
                yield piece
            return
        job_id, shown, last, quiet, noted, held = job["id"], 0, None, time.monotonic(), None, None
        attempts = job["attempts"]
        yield (f"Job `{job_id}` reviewing [{job['pr_repo']}#{job['pr_number']}]({job['pr_url']})" if job["kind"] == "review" else
               f"Job `{job_id}` in **{job['repo']}**" + (f", continuing `{job['parent_id']}`" if job["parent_id"] else "")) + "\n\n"
        while True:
            job = self.store.get(job_id)
            new = ""
            if job["attempts"] != attempts:  # it began again, with a new list of steps
                attempts, shown = job["attempts"], 0
            if job["start_note"] and noted != (job["start_note"], job["restarts"]):
                noted = (job["start_note"], job["restarts"])
                new += f"- {fence_inline(job['start_note'])}\n"
            if job["status"] != last:
                last = job["status"]
                new += "- Posting the review\n" if (last, job["kind"]) == ("publishing", "review") else {"queued": "- Waiting to start\n", "running": "- Working\n", "verifying": "- Checking the result in a clean sandbox\n",
                        "publishing": f"- {'Updating the' if job['pr_branch'] else 'Opening a'} pull request\n"}.get(last, "")
                held = None
            if last == "queued" and (reason := self.engine.waiting_reason) and reason.split(":")[0] != held:
                held = reason.split(":")[0]  # without details such as the free memory, which change all the time
                new += f"- On hold: {fence_inline(reason)}\n"
            if job["status"] != "queued":
                raw = results.read_untrusted(self.engine.folder(job) / "out/events.jsonl", 20_000_000)
                progress = results.parse_events(raw)["progress"]
                new += "".join(f"  - {fence_inline(p[:160])}\n" for p in progress[shown:])
                shown = len(progress)
            if job["status"] in FINISHED:
                if following := self.store.repaired_by(job):
                    yield new + (f"- The tests failed. Attempt {following['repair'] + 1} of {self.c.max_repairs + 1}, "
                                 f"as job `{following['id']}`\n")
                    job_id, shown, last, noted, attempts = following["id"], 0, None, None, following["attempts"]
                    continue
                yield new + "\n" + self._result(job)
                if job["kind"] == "code" and job["pr_url"] and (following := self.reviews.running(job)):
                    yield (f"\n---\n🔍 A fresh agent is reviewing it, as job `{following['id']}`. You can keep chatting. The result "
                           "goes on the pull request, and into my next reply here. `status` shows where it is.\n")
                return
            if new or time.monotonic() - quiet > KEEPALIVE_S:
                quiet = time.monotonic()
                yield new
            await asyncio.sleep(1)

    async def _status_short(self, job, name):
        """The same for one of several jobs: only its stages, each with its name."""
        last, held, quiet = None, None, time.monotonic()
        while True:
            job = self.store.latest(self.store.get(job["id"]))
            stage, new = (job["status"], job["repair"]), ""
            if stage != last:
                last = stage
                words = {"queued": "waiting to start", "running": "working", "verifying": "checking the result", "publishing": "sending it to GitHub"}
                if job["status"] in words:
                    new = f"- **{name}**: {words[job['status']]}" + (f", attempt {job['repair'] + 1}" if job["repair"] else "") + "\n"
            if job["status"] == "queued" and (reason := self.engine.waiting_reason) and reason.split(":")[0] != held:
                held = reason.split(":")[0]
                new += f"- **{name}**: on hold: {fence_inline(reason)}\n"
            if job["status"] in FINISHED and not self.store.repaired_by(job):
                yield f"\n### {name}\n\n{self._result(job)}\n"
                return
            if new or time.monotonic() - quiet > KEEPALIVE_S:
                quiet = time.monotonic()
                yield new
            await asyncio.sleep(1)

    def _answer(self, job):
        """The result of a question: the agent replied and changed no files."""
        parts = ["💬 **Answer**, no files changed", readable(job["summary"])]
        repo = self.repos.get(job["repo"])
        if repo and repo.internet != "packages":
            used = results.parse_sites(results.read_untrusted(self.engine.folder(job) / "sites.jsonl", 2_000_000))["allowed"]
            opened = ", ".join(fence_inline(s) for s in list(used) if s != SEARCH_SITE)
            parts.append("---\nWebsites the agent opened: " + (opened or (
                "none, only search results" if SEARCH_SITE in used else "none")))
        if job["pr_branch"]:
            parts.append(f"Pull request {job['pr_number']} was not changed.")
        return "\n\n".join(parts + [f"⚠️ {fence_inline(w)}" for w in job["warnings"]]) + "\n"

    def _talk(self, job):
        """A plan, or questions. Both wait for your reply."""
        plan, asks = job["kind"] == "plan", job["status"] == "needs_input"
        kept = not plan and results.is_regular_file(self.engine.folder(job) / "out/result.bundle")
        parts = ["❓ **Waiting for your answer**" if asks else "📋 **Plan**, no files changed", readable(job["summary"] or "")]
        if kept:
            parts.append("The agent had already begun. Its changes are kept, but not checked yet.")
        if job["pr_branch"]:
            parts.append(f"Pull request {job['pr_number']} was not changed.")
        parts += [f"⚠️ {fence_inline(w)}" for w in job["warnings"]]
        return "\n\n".join(parts) + "\n\n---\n" + (
            "Reply with your choice or in your own words, or send `go` to let the agent decide.\n" if asks else
            "Reply to change the plan, or send `go` to have it built.\n")

    def _review_result(self, job):
        """What a review found, and what you can do with it."""
        head = RESULT.format(job["id"]) + "\n\n"
        if job["status"] != "succeeded":
            return head + (f"⚠️ **The review did not finish: {job['status'].replace('_', ' ')}.** The pull request is not affected.\n\n"
                    + (fence(clean(job["detail"])) + "\n\n" if job["detail"] else "") + "Send `review` to try again.\n")
        found, coder = job["findings"], self.reviews.coder(job)
        items = found["items"]
        parts = [f"**Review: {review.count(items)}**", review.as_list(items), review.left_out(found)]
        if job["review_url"]:
            parts.append(f"[Posted on the pull request]({job['review_url']}).")
        elif job["pr_error"]:
            parts.append(f"The review was not posted: {fence_inline(job['pr_error'])}\n\nSend `post` to try again.")
        choices = ([f"`fix {items[0]['n']}`, `fix {items[0]['severity']}` or `fix all` to have findings fixed"] if items and coder else []) + (
            ["`post` to put this on the pull request"] if not job["review_url"] and not job["pr_error"] else [])
        if choices:
            parts.append(f"Written by an AI, so check it yourself. Send {', or '.join(choices)}.")
        return head + "\n\n".join(p for p in parts if p) + "\n"

    def _result(self, job):
        if job["kind"] == "review":
            return self._review_result(job)
        if job["status"] == "needs_input" or job["kind"] == "plan" and job["status"] == "succeeded":
            return self._talk(job)
        if job["status"] == "no_changes" and job["summary"] and job["detail"] == NO_CHANGES and not job["repair"]:
            return self._answer(job)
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
        parts += [f"⚠️ {fence_inline(w)}" for w in [job["tests_note"], *job["warnings"]] if w]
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
        if job["status"] in FINISHED and (reviewing := self.reviews.running(job)):
            job = reviewing
        if job["status"] in FINISHED:
            yield f"Job `{job['id']}` had already finished: {job['status']}."
        else:
            yield f"Job `{self.engine.cancel(job['id'])['id']}` is being cancelled."

    async def _review(self, job):
        try:
            job = self.reviews.again(job)
        except review.Problem as e:
            yield str(e)
            return
        async for piece in self._status(job):
            yield piece

    async def _post(self, job):
        try:
            job = self.reviews.finished(job)
            had = job["review_url"]
            await self.reviews.post(job)
        except review.Problem as e:
            yield str(e)
            return
        job = self.store.get(job["id"])
        yield f"Job `{job['id']}`\n\n" + (
            f"{'It was already posted' if had else 'Posted'}: [see the review]({job['review_url']})." if job["review_url"]
            else f"The review was not posted: {fence_inline(job['pr_error'] or 'unknown error')}")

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
