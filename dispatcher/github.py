"""Fetches code from GitHub and turns checked results into pull requests.

This runs outside the sandbox and is the only code that uses a GitHub token: yours, or for jobs of other users theirs (accounts.py).
"""
import asyncio
import base64
import json
import os
import re
import shutil
import stat
import time
import urllib.error
import urllib.parse
import urllib.request

PATCH_LIMIT = 1_000_000  # characters a reviewer has to read
AUTHOR = ("agent-sandbox", "agent-sandbox@users.noreply.invalid")


class GitHubError(Exception):
    def __init__(self, text, code=None):
        super().__init__(text)
        self.code = code


def read_token(path):
    """The token, or None if there is none. Refuses a file other users can read."""
    try:
        mode = os.stat(path).st_mode
    except FileNotFoundError:
        return None
    if stat.S_IMODE(mode) & 0o077:
        raise GitHubError(f"{path} can be read by other users; run: chmod 600 {path}")
    return path.read_text().strip() or None


# What a secret looks like, in the syntax that git and Python share. The character before keeps "task-..." out.
SECRETS = {
    "a private key": r"-----BEGIN [A-Z ]*PRIVATE KEY",
    "a GitHub token": r"(^|[^A-Za-z0-9_])(gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{50})",
    "a Hugging Face token": r"(^|[^A-Za-z0-9_])hf_[A-Za-z0-9]{30}",
    "an API key": r"(^|[^A-Za-z0-9_-])(sk-(ant|proj|svcacct|or)-[A-Za-z0-9_-]{20}|sk-[A-Za-z0-9]{40}|sk_live_[A-Za-z0-9]{20}|AIza[A-Za-z0-9_-]{35})",
    "an AWS key": r"(^|[^A-Za-z0-9])(AKIA|ASIA)[A-Z0-9]{16}([^A-Za-z0-9]|$)",
    "a Slack token": r"(^|[^A-Za-z0-9])xox[abprs]-[A-Za-z0-9-]{20}",
    "a GitLab, npm or PyPI token": r"(^|[^A-Za-z0-9_])(glpat-[A-Za-z0-9_-]{20}|npm_[A-Za-z0-9]{36}|pypi-[A-Za-z0-9_-]{50})",
}


def secret_in(text):
    """What kind of secret a text seems to contain, or None. Never the secret itself."""
    return next((kind for kind, looks in SECRETS.items() if re.search(looks, text, re.M)), None)


def redact(text):
    """For what a pull request says: the task and the summary may quote a secret as well."""
    ends = {"a private key": r"[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|\Z)", "an AWS key": ""}
    for kind, looks in SECRETS.items():
        rest = ends.get(kind, r"[A-Za-z0-9_-]*")
        text = re.sub(f"(?:{looks}){rest}", f" [removed: {kind}] ", text, flags=re.M)
    return text


def fence(text):
    """Shows text exactly as written, so it cannot mention people, close issues or load images."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}text\n{text}\n{ticks}"


def clean(text):
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text or "")


def title(task):
    line = " ".join(redact(clean(task)).strip().split("\n")[0].split())
    return line if len(line) <= 70 else line[:67].rstrip() + "..."


def heading(job):
    """The agent's name for its change, or else the first line of what you asked for.

    It also becomes a commit message, where GitHub acts on @people, #12, links to issues and [skip ci].
    """
    name = "".join(c if c.isprintable() else " " for c in redact(clean(job["title"])))
    name = re.sub(r"[\[\]<>]|://|@(?=\w)|#(?=\d)|\bgh-(?=\d)", " ", name, flags=re.I)
    return title(name) or title(job["task"])


def describe(job, test_command, passed):
    parts = ["## Task", fence(redact(clean(job["task"]))[:10_000]), "## Checks"]
    # If it passed although the old tests fail, that was with the agent's version of them.
    result = ("The original tests pass" if passed and not job["old_tests_failed"] else
              "**The original tests FAIL.** The tests as changed by the agent pass" if passed else "**The tests FAIL**")
    if test_command:  # without one, a warning says that nothing was tested
        parts.append(f"- {result} "
                     f"in a clean sandbox: `{test_command.replace('`', chr(39))}`")
    if job["repair"]:
        parts.append(f"- It took {job['repair'] + 1} attempts: after each failed check, the agent got the test output and tried again")
    parts += [f"- ⚠️ {fence_inline(w)}" for w in [job["tests_note"], *job["warnings"]] if w]
    if job["summary"]:
        parts += ["## The agent's own summary", "Not verified.", fence(redact(clean(job["summary"]))[:4000])]
    parts.append(f"---\nOpened by agent-sandbox, job `{job['id']}`. Written by an AI agent: review before merging.")
    return "\n\n".join(parts)


def fence_inline(text):
    return "`" + clean(text).replace("`", "'").replace("\n", " ") + "`"


def plain(text):
    """Turns an agent's sentence into Markdown that is easy to read but does nothing.

    `code` stays code. Everywhere else, formatting is switched off, and an invisible character breaks up
    whatever GitHub or a chat app would act on: @people, #12, links and images.
    """
    def off(part):
        part = re.sub(r"([\\`*_\[\]<>~|!$&])", r"\\\1", part)
        part = re.sub(r"(?i)(@|#|://|\bwww\.|\bgh-)", "\\1\u200b", part)
        return re.sub(r"^(\s*)([-+=]|\d+[.)])", "\\1\u200b\\2", part)
    pieces = re.split(r"(`[^`]+`)", " ".join(clean(text).split()))
    return "".join(p if i % 2 else off(p) for i, p in enumerate(pieces))


async def git(copy, *args, env=None, settings=None):
    """Runs git on a bare repo of our own. Your git settings and saved logins are ignored."""
    # Settings go through the environment, so a token in them is not visible in the process list.
    settings = {"credential.helper": "", "fetch.fsckObjects": "true", "core.hooksPath": "/dev/null", **(settings or {})}
    full = {"PATH": os.environ["PATH"], "HOME": "/nonexistent", "LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_COUNT": str(len(settings)), **(env or {})}
    for i, (k, v) in enumerate(settings.items()):
        full |= {f"GIT_CONFIG_KEY_{i}": k, f"GIT_CONFIG_VALUE_{i}": v}
    proc = await asyncio.create_subprocess_exec(
        "git", "--git-dir", str(copy), *args, env=full, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), 300)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise GitHubError(f"git {args[0]} took too long") from None
    if proc.returncode:
        raise GitHubError(f"git {args[0]} failed: {err.decode(errors='replace').strip()[-500:]}")
    return out.decode(errors="replace").strip()


START = "refs/heads/agent-sandbox/start"  # the same name is in image/run-task.sh


async def pack(work, branch, base, start, bundle):
    """Writes a bundle for a follow-up. Its main branch is the original code, which results are
    checked against; the agent itself starts from START, which has the earlier work."""
    await git(work, "update-ref", f"refs/heads/{branch}", base)
    await git(work, "update-ref", START, start)
    await git(work, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
    await git(work, "bundle", "create", "-q", str(bundle), "HEAD", f"refs/heads/{branch}", START)


class GitHub:
    no_token = "there is no GitHub token; run ./agentctl github-token"

    def __init__(self, folder, token_file, api="https://api.github.com", web="https://github.com"):
        self.folder, self.token_file, self.api, self.web = folder, token_file, api, web
        self.locks = {}
        self.expires = ""  # the token's last day, if GitHub named one

    def token(self):
        return read_token(self.token_file)

    def connected(self):
        """Whether there is a token, without making sure that it works."""
        return bool(self.token())

    def _lock(self, repo):
        return self.locks.setdefault(repo, asyncio.Lock())

    async def _git(self, copy, *args, env=None):
        settings = {}
        if token := await asyncio.to_thread(self.token):
            login = base64.b64encode(f"x-access-token:{token}".encode()).decode()
            settings[f"http.{self.web}/.extraHeader"] = f"Authorization: Basic {login}"
        return await git(copy, *args, env=env, settings=settings)

    def _copy(self, repo):
        return self.folder / (repo.replace("/", "__") + ".git")

    async def prepare(self, repo, branch, bundle):
        """Gets the newest code from GitHub into `bundle`. Returns the commit it starts from."""
        copy = self._copy(repo)
        async with self._lock(repo):
            if not (copy / "HEAD").exists():
                copy.mkdir(parents=True, exist_ok=True)
                await self._git(copy, "init", "-q", "--bare")
            await self._git(copy, "fetch", "-q", "--no-tags", f"{self.web}/{repo}.git",
                            f"+refs/heads/{branch}:refs/heads/{branch}")
            await self._git(copy, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
            await self._git(copy, "bundle", "create", "-q", str(bundle), "HEAD", f"refs/heads/{branch}")
            return await self._git(copy, "rev-parse", "HEAD")

    def repos(self):
        """All repos that you can change, as far as this token can see them."""
        found, page = [], 1
        while page <= 10:
            some = self.request("GET", f"/user/repos?per_page=100&page={page}")
            found += [self.about(r) for r in some if self.usable(r)]
            if len(some) < 100:
                break
            page += 1
        return found

    @staticmethod
    def usable(r):
        return bool((r.get("permissions") or {}).get("push") and not r.get("archived"))

    @staticmethod
    def about(r):
        return {"name": r["full_name"], "branch": r["default_branch"], "about": " ".join(clean(r.get("description")).split()),
                "fork": bool(r.get("fork"))}

    def no_access(self, repo):
        return f"your GitHub token may not change {repo}. Give it access at https://github.com/settings/personal-access-tokens"

    async def check_access(self, repo, job_id):
        """Raises an error if the token may not push to a repo. Sends nothing."""
        try:
            await self._git(self._copy(repo), "push", "-q", "--dry-run", f"{self.web}/{repo}.git", f"HEAD:refs/heads/agent/{job_id}")
        except GitHubError as e:
            raise GitHubError(f"{self.no_access(repo)} ({str(e)[:200]})") from None

    async def pull(self, repo, number):
        return await asyncio.to_thread(self.request, "GET", f"/repos/{repo}/pulls/{number}")

    @staticmethod
    def may_add_to(repo, pull):
        """Only to open pull requests from this system's own branches."""
        head = pull["head"]
        ours = head["ref"].startswith("agent/") and (head.get("repo") or {}).get("full_name", "").lower() == repo.lower()
        return pull["state"] == "open" and ours

    async def prepare_pull(self, repo, branch, pull_branch, bundle, work):
        """Like prepare, for adding to an open pull request. Returns (original code, newest commit)."""
        copy, ref = self._copy(repo), f"refs/pulls/{pull_branch}"
        async with self._lock(repo):
            if not (copy / "HEAD").exists():
                copy.mkdir(parents=True, exist_ok=True)
                await self._git(copy, "init", "-q", "--bare")
            await self._git(copy, "fetch", "-q", "--no-tags", f"{self.web}/{repo}.git",
                            f"+refs/heads/{branch}:refs/heads/{branch}", f"+refs/heads/{pull_branch}:{ref}")
            head = await self._git(copy, "rev-parse", ref)
            # Not simply the first job's base: you may have merged newer code into the pull request.
            base = await self._git(copy, "merge-base", f"refs/heads/{branch}", ref)
            await git(work, "init", "-q", "--bare")
            (work / "objects/info/alternates").write_text(f"{copy.resolve()}/objects\n")
            await pack(work, branch, base, head, bundle)
        return base, head

    async def prepare_review(self, repo, pull, bundle, work, keep):
        """Gets a pull request's code, for reading only. Returns (its newest commit, the changes, all file names).

        The copy of a repo that is not in the config is not kept.
        """
        copy, base, ref = self._copy(repo) if keep else work, pull["base"]["ref"], f"refs/review/{pull['number']}"
        try:
            async with self._lock(repo):
                if not (copy / "HEAD").exists():
                    copy.mkdir(parents=True, exist_ok=True)
                    await self._git(copy, "init", "-q", "--bare")
                await self._git(copy, "fetch", "-q", "--no-tags", f"{self.web}/{repo}.git",
                                f"+refs/heads/{base}:refs/review/base", f"+refs/pull/{pull['number']}/head:{ref}")
                head = await self._git(copy, "rev-parse", ref)
                start = await self._git(copy, "merge-base", "refs/review/base", ref)
                if start == head:  # merged: compare with what the pull request was made from
                    start = await self._git(copy, "merge-base", pull["base"]["sha"], ref)
                patch = await self._git(copy, "-c", "core.quotePath=false", "diff", "-M", "--no-ext-diff", "--no-color", start, head)
                files = await self._git(copy, "ls-tree", "-r", "--name-only", "-z", head)
                # A deleted test may be the problem, so those files count as well.
                files += "\0" + await self._git(copy, "diff", "--name-only", "--no-renames", "--diff-filter=D", "-z", start, head)
                if keep:
                    work = work.with_name("pack.git")
                    await git(work, "init", "-q", "--bare")
                    (work / "objects/info/alternates").write_text(f"{copy.resolve()}/objects\n")
                await pack(work, "main", start, head, bundle)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        if not patch:
            raise GitHubError("this pull request changes nothing")
        if len(patch) > PATCH_LIMIT:
            raise GitHubError(f"this pull request is too large to review ({len(patch) // 1000} KB of changes)")
        return head, patch + "\n", files

    async def post_review(self, repo, number, commit, job_id, write):
        """Posts a review that neither approves nor blocks. Safe to repeat. Returns its address."""
        if not self.connected():
            raise GitHubError(self.no_token)
        return await asyncio.to_thread(self._post_review, repo, number, commit, job_id, write)

    def _post_review(self, repo, number, commit, job_id, write):
        marker, path = f"<!-- agent-sandbox review {job_id} -->", f"/repos/{repo}/pulls/{number}/reviews"
        page, found = 1, [None] * 100
        while len(found) == 100:
            found = self.request("GET", f"{path}?per_page=100&page={page}")
            for r in found:
                if marker in (r.get("body") or ""):
                    return r["html_url"]
            page += 1
        newer = self.request("GET", f"/repos/{repo}/pulls/{number}")["head"]["sha"] != commit
        body, comments = write(newer, True)
        new = {"event": "COMMENT", "commit_id": commit, "body": f"{marker}\n{body}", "comments": comments}
        try:
            return self.request("POST", path, new)["html_url"]
        except GitHubError as e:
            if e.code != 422:
                raise
            # GitHub did not accept a line or the commit, say after a forced push. Say it all in the main text.
            body, _ = write(newer, False)
            return self.request("POST", path, {"event": "COMMENT", "body": f"{marker}\n{body}"})["html_url"]

    async def _commit(self, copy, base, ref, job):
        """The agent's result as one commit by the dispatcher. The same job always gives the same commit."""
        changed = (await self._git(copy, "diff", "--name-only", "--no-renames", "-z", base, ref)).split("\0")
        # These run on GitHub's machines, with access to the repo's secrets.
        if any(f.lower().startswith(".github/") for f in changed):
            raise GitHubError("the agent changed files in .github/, so nothing was sent to GitHub. "
                              "Review the diff and apply it yourself if it is right")
        if not any(changed):
            raise GitHubError("there is nothing new to send to GitHub")
        await self._refuse_secrets(copy, base, ref)
        when = f"{int(job['created_at'])} +0000"
        who = {f"GIT_{role}_{k}": v for role in ("AUTHOR", "COMMITTER")
               for k, v in (("NAME", AUTHOR[0]), ("EMAIL", AUTHOR[1]), ("DATE", when))}
        return await self._git(copy, "commit-tree", f"{ref}^{{tree}}", "-p", base, "-m",
                               f"{heading(job)}\n\nWritten by an AI agent (agent-sandbox job {job['id']}).", env=who)

    async def _refuse_secrets(self, copy, base, ref):
        """A key that was pushed once must be replaced, even if the pull request is never merged."""
        compare = ("diff", "--no-ext-diff", "--no-textconv", "--text", "--no-renames")
        any_secret = "|".join(f"({looks})" for looks in SECRETS.values())
        suspects = (await self._git(copy, *compare, "--name-only", "-z", f"-G{any_secret}", base, ref)).split("\0")
        for file in filter(None, suspects):  # this includes files that only lost one, which is fine
            lines = (await self._git(copy, *compare, "-U0", base, ref, "--", f":(literal){file}")).split("\n")
            begin = next((i for i, line in enumerate(lines) if line.startswith("@@")), len(lines))
            if kind := secret_in("\n".join(line[1:] for line in lines[begin:] if line.startswith("+"))):
                raise GitHubError(f"{clean(file)[:200]} seems to contain {kind}, so nothing was sent to GitHub. "
                                  "Ask for it to be removed, or apply the diff yourself if it is only an example")

    async def publish(self, repo, branch, base, bundle, job, body, draft):
        """Pushes the result as one commit on a new branch and opens a pull request.

        Safe to repeat: the same job always gives the same commit, branch and pull request.
        """
        if not self.connected():
            raise GitHubError(self.no_token)
        copy, name, ref = self._copy(repo), f"agent/{job['id']}", f"refs/agent/{job['id']}"
        async with self._lock(repo):
            await self._git(copy, "fetch", "-q", "--no-tags", str(bundle), f"+refs/heads/{name}:{ref}")
            try:
                commit = await self._commit(copy, base, ref, job)
                # Not forced, and only ever to this job's own branch.
                await self._git(copy, "push", "-q", f"{self.web}/{repo}.git", f"{commit}:refs/heads/{name}")
            finally:
                await self._git(copy, "update-ref", "-d", ref)
        return await asyncio.to_thread(self._open, repo, branch, name, heading(job), body, draft)

    async def add_to_pull(self, repo, number, base, bundle, job, body, draft):
        """Adds the result to an open pull request as one commit, and explains it in a comment.

        Safe to repeat. Your own commits, title and description are never changed.
        """
        if not self.connected():
            raise GitHubError(self.no_token)
        pull = await self.pull(repo, number)
        if not self.may_add_to(repo, pull):
            raise GitHubError(f"pull request {number} was merged or closed while the agent worked. "
                              "Send your request again to start from the newest code")
        copy, ref = self._copy(repo), f"refs/agent/{job['id']}"
        name, url = pull["head"]["ref"], f"{self.web}/{repo}.git"
        async with self._lock(repo):
            await self._git(copy, "fetch", "-q", "--no-tags", str(bundle), f"+refs/heads/agent/{job['id']}:{ref}")
            try:
                commit = await self._commit(copy, base, ref, job)
                await self._git(copy, "fetch", "-q", "--no-tags", url, f"+refs/heads/{name}:refs/pulls/{name}")
                head = await self._git(copy, "rev-parse", f"refs/pulls/{name}")
                if head == base:
                    if draft and not pull.get("draft"):
                        await asyncio.to_thread(self._make_draft, repo, pull)  # first, so it is never mergeable by accident
                    await self._git(copy, "push", "-q", url, f"{commit}:refs/heads/{name}")  # not forced
                elif commit not in (await self._git(copy, "rev-list", f"{base}..{head}")).split():
                    raise GitHubError("the pull request got new commits while the agent worked, so nothing was added. "
                                      "Send your request again to start from them")
            finally:
                await self._git(copy, "update-ref", "-d", ref)
        await asyncio.to_thread(self._comment, repo, number, job, body)
        return pull["html_url"]

    def _make_draft(self, repo, pull):
        """GitHub offers this only through its other API, and not for every private repo."""
        try:
            answer = self.request("POST", "/graphql", {
                "query": "mutation($id: ID!) { convertPullRequestToDraft(input: {pullRequestId: $id}) { clientMutationId } }",
                "variables": {"id": pull["node_id"]}})
            if not answer.get("errors"):
                return
        except GitHubError:
            pass
        if not pull["title"].startswith("[Check carefully]"):
            self.request("PATCH", f"/repos/{repo}/pulls/{pull['number']}", {"title": f"[Check carefully] {pull['title']}"})

    def _comment(self, repo, number, job, body):
        marker = f"<!-- agent-sandbox job {job['id']} -->"
        since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(job["created_at"]))
        path = f"/repos/{repo}/issues/{number}/comments"
        page, found = 1, [None] * 100
        while len(found) == 100:
            found = self.request("GET", f"{path}?per_page=100&since={since}&page={page}")
            if any(marker in (c.get("body") or "") for c in found):
                return
            page += 1
        self.request("POST", path, {"body": f"{marker}\n{body}"})

    def _open(self, repo, branch, name, heading, body, draft):
        owner = repo.split("/")[0]
        query = urllib.parse.urlencode({"head": f"{owner}:{name}", "state": "all"})
        if found := self.request("GET", f"/repos/{repo}/pulls?{query}"):
            return found[0]["html_url"]
        new = {"title": heading, "head": name, "base": branch, "body": body, "draft": draft}
        try:
            return self.request("POST", f"/repos/{repo}/pulls", new)["html_url"]
        except GitHubError as e:
            if not draft or "draft" not in str(e).lower():
                raise
            # Some private repos have no draft pull requests.
            new |= {"draft": False, "title": f"[Check carefully] {heading}"}
            return self.request("POST", f"/repos/{repo}/pulls", new)["html_url"]

    def request(self, method, path, body=None):
        request = urllib.request.Request(self.api + path, method=method, headers={
            **({"Authorization": f"Bearer {token}"} if (token := self.token()) else {}), "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "agent-sandbox"},
            data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(request, timeout=30) as r:
                self.expires = (r.headers.get("github-authentication-token-expiration") or "")[:10]
                return json.load(r)
        except urllib.error.HTTPError as e:
            text = e.read(2000).decode(errors="replace")
            hint = {401: " (is the token still valid?)", 403: " (does the token allow pull requests?)",
                    404: " (does the token include this repo?)"}.get(e.code, "")
            raise GitHubError(f"GitHub answered {e.code}{hint}: {text[:400]}", e.code) from None
        except (urllib.error.URLError, TimeoutError) as e:
            raise GitHubError(f"could not reach GitHub: {e}") from None
