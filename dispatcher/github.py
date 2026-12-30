"""Fetches code from GitHub and turns checked results into pull requests.

This runs outside the sandbox and is the only code that uses the GitHub token.
"""
import asyncio
import base64
import json
import os
import re
import stat
import urllib.error
import urllib.parse
import urllib.request

AUTHOR = ("agent-sandbox", "agent-sandbox@users.noreply.invalid")


class GitHubError(Exception):
    pass


def read_token(path):
    """The token, or None if there is none. Refuses a file other users can read."""
    try:
        mode = os.stat(path).st_mode
    except FileNotFoundError:
        return None
    if stat.S_IMODE(mode) & 0o077:
        raise GitHubError(f"{path} can be read by other users; run: chmod 600 {path}")
    return path.read_text().strip() or None


def fence(text):
    """Shows text exactly as written, so it cannot mention people, close issues or load images."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}text\n{text}\n{ticks}"


def clean(text):
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text or "")


def title(task):
    line = " ".join(clean(task).strip().split("\n")[0].split())
    return line if len(line) <= 70 else line[:67].rstrip() + "..."


def describe(job, test_command, passed):
    parts = ["## Task", fence(clean(job["task"])[:10_000]), "## Checks"]
    parts.append(f"- {'The original tests pass' if passed else '**The original tests FAIL**'} "
                 f"in a clean sandbox: `{test_command.replace('`', chr(39))}`")
    parts += [f"- ⚠️ {fence_inline(w)}" for w in job["warnings"]]
    if job["summary"]:
        parts += ["## The agent's own summary", "Not verified.", fence(clean(job["summary"]))]
    parts.append(f"---\nOpened by agent-sandbox, job `{job['id']}`. Written by an AI agent: review before merging.")
    return "\n\n".join(parts)


def fence_inline(text):
    return "`" + clean(text).replace("`", "'").replace("\n", " ") + "`"


class GitHub:
    def __init__(self, folder, token_file, api="https://api.github.com", web="https://github.com"):
        self.folder, self.token_file, self.api, self.web = folder, token_file, api, web
        self.locks = {}

    def token(self):
        return read_token(self.token_file)

    def _lock(self, repo):
        return self.locks.setdefault(repo, asyncio.Lock())

    async def _git(self, copy, *args, env=None):
        token = self.token()
        # Settings go through the environment, so the token is not visible in the process list.
        # Your own git settings and saved logins are ignored: only this token is ever used.
        settings = {"credential.helper": "", "fetch.fsckObjects": "true", "core.hooksPath": "/dev/null"}
        if token:
            login = base64.b64encode(f"x-access-token:{token}".encode()).decode()
            settings[f"http.{self.web}/.extraHeader"] = f"Authorization: Basic {login}"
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

    async def publish(self, repo, branch, base, bundle, job, body, draft):
        """Pushes the result as one commit on a new branch and opens a pull request.

        Safe to repeat: the same job always gives the same commit, branch and pull request.
        """
        if not self.token():
            raise GitHubError("there is no GitHub token; run ./agentctl github-token")
        copy, name, ref = self._copy(repo), f"agent/{job['id']}", f"refs/agent/{job['id']}"
        async with self._lock(repo):
            await self._git(copy, "fetch", "-q", "--no-tags", str(bundle), f"+refs/heads/{name}:{ref}")
            try:
                changed = (await self._git(copy, "diff", "--name-only", "--no-renames", "-z", base, ref)).split("\0")
                # These run on GitHub's machines, with access to the repo's secrets.
                if any(f.lower().startswith(".github/") for f in changed):
                    raise GitHubError("the agent changed files in .github/, so no pull request was opened. "
                                      "Review the diff and apply it yourself if it is right")
                when = f"{int(job['created_at'])} +0000"
                who = {f"GIT_{role}_{k}": v for role in ("AUTHOR", "COMMITTER")
                       for k, v in (("NAME", AUTHOR[0]), ("EMAIL", AUTHOR[1]), ("DATE", when))}
                commit = await self._git(copy, "commit-tree", f"{ref}^{{tree}}", "-p", base, "-m",
                                         f"{title(job['task'])}\n\nWritten by an AI agent (agent-sandbox job {job['id']}).",
                                         env=who)
                # Not forced, and only ever to this job's own branch.
                await self._git(copy, "push", "-q", f"{self.web}/{repo}.git", f"{commit}:refs/heads/{name}")
            finally:
                await self._git(copy, "update-ref", "-d", ref)
        return await asyncio.to_thread(self._open, repo, branch, name, title(job["task"]), body, draft)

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
            "Authorization": f"Bearer {self.token()}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "agent-sandbox"},
            data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(request, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            text = e.read(2000).decode(errors="replace")
            hint = {401: " (is the token still valid?)", 403: " (does the token allow pull requests?)",
                    404: " (does the token include this repo?)"}.get(e.code, "")
            raise GitHubError(f"GitHub answered {e.code}{hint}: {text[:400]}") from None
        except (urllib.error.URLError, TimeoutError) as e:
            raise GitHubError(f"could not reach GitHub: {e}") from None
