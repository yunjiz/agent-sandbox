r"""Runs queued jobs in sandboxes and decides how each one ended.

queued -> running -> verifying -> (publishing ->) succeeded | tests_failed
                 \-> no_changes | needs_input | failed | timed_out | stuck | cancelled
A review skips the checks: running -> (publishing ->) succeeded.
"""
import asyncio
import fcntl
import hashlib
import json
import logging
import os
import secrets
import shutil
import time
import urllib.request
from pathlib import Path

from . import accounts, github, results, review
from .config import SEARCH_SITE, Config
from .store import NO_CHANGES, Store, pr_number

log = logging.getLogger("dispatcher")
GRACE_S = 180         # extra time around the agent's own timeout to load its session and export its work
VERIFY_TIMEOUT_S = 600
PATCH_LIMIT = 5_000_000
REPAIR = """The tests failed after your changes. Find the cause and fix it, then run them again. Do not weaken the tests.
If the request changes what an old test checks, update that test and explain why. If a test is wrong for another reason, or the
cause is outside this repo, change nothing and explain it.

Command: {command}
The end of its output:
{output}"""
SEPARATOR = b"\n---PATCH---\n"

LOAD_RESULT = """set -euo pipefail
git clone -q /in/repo.bundle /workspace/v; cd /workspace/v; base=$(git rev-parse HEAD)
git -c transfer.fsckObjects=true fetch -q /out/result.bundle "refs/heads/$BRANCH"
git checkout -q --detach FETCH_HEAD
"""
# TESTS holds the repo's tests_path patterns, one per line.
FIND_TESTS = LOAD_RESULT + """specs=()
while IFS= read -r s; do if [ -n "$s" ]; then specs+=(":(glob)${s%/}"); fi; done <<<"$TESTS"
tests() {  # lists changed test files: tests <kinds of change> [options]
  if [ ${#specs[@]} -gt 0 ]; then
    git diff --name-only --no-renames --diff-filter="$1" "${@:2}" "$base" HEAD -- "${specs[@]}"
  fi
}
"""
# Runs none of the agent's code, so the diff it prints can be trusted.
EXPORT = FIND_TESTS + """tests MT | sed 's/^/EDITED_TEST /'
tests D | sed 's/^/DELETED_TEST /'
tests A | sed 's/^/NEW_TEST /'
# Files that can change how tests run. In a brand-new folder they affect nothing older.
git diff --name-only --no-renames -z "$base" HEAD | while IFS= read -r -d '' f; do
  case "${f##*/}" in
    conftest.py|pytest.ini|pyproject.toml|setup.cfg|tox.ini|package.json|Makefile) ;;
    *) continue ;;
  esac
  d=$(dirname "$f")
  if [ "$d" = . ] || git cat-file -e "$base:$d" 2>/dev/null; then printf 'SETTINGS %s\\n' "${f//[[:cntrl:]]/?}"; fi
done
git diff --numstat --no-renames "$base" HEAD
printf '\\n---PATCH---\\n'
git diff --binary "$base" HEAD
"""
SETUP = """if [ -n "$SETUP_CMD" ]; then
  timeout -k 10 "$SETUP_TIMEOUT" bash -c "$SETUP_CMD" </dev/null >/tmp/setup.log 2>&1 || {
    tail -c 3000 /tmp/setup.log; echo "SETUP FAILED"; exit 91; }
fi
"""
VERIFY = FIND_TESTS + """tests A -z | xargs -0 -r rm -rf --
tests MDT -z | xargs -0 -r git --literal-pathspecs checkout -q "$base" --
""" + SETUP + """exec 2>&1; bash -c "$TEST_CMD"
"""
# The agent's version of the tests. RUNNERS are scripts that decide how tests run, so those stay the original ones.
VERIFY_OWN = LOAD_RESULT + """if [ -n "$RUNNERS" ]; then
  xargs -d '\\n' git --literal-pathspecs checkout -q "$base" -- <<<"$RUNNERS"
fi
""" + SETUP + """exec 2>&1; bash -c "$TEST_CMD"
"""


MAX_REBOOTS = 5       # after that, a job is given up: it may be what brings the computer down
LOOK_FOR_REPOS_S = 600
NOT_TESTED = ("Nothing was tested here, because this repo has no test_command in the config. Wait for its own CI, "
              "and read the changes with more care.")
PAUSED = "paused; ./agentctl resume lets jobs start again"
LOST = ("lost", None)  # not a status: the sandbox was cut off, so the job goes on in a new one


def boot_time():
    with open("/proc/stat") as f:
        return next(int(line.split()[1]) for line in f if line.startswith("btime"))


def free_memory_gb():
    with open("/proc/meminfo") as f:
        return next(int(l.split()[1]) for l in f if l.startswith("MemAvailable")) / 1024**2


class Cancelled(Exception):
    pass


class NotAllowed(Exception):
    """Somebody else's job in a repo that only you may use."""


class Engine:
    def __init__(self, config: Config):
        self.c = config
        config.data_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(config.data_dir, 0o700)
        # Two dispatchers sharing one queue would run every job twice.
        self._lock = open(config.data_dir / "lock", "w")
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit("another dispatcher is already using this data folder")
        self.github = github.GitHub(config.data_dir / "github", config.data_dir / "github-token",
                                    config.github_api, config.github_web)
        self.accounts = {}  # of other users, by their id
        self.publishing = set()
        self.store = Store(config.data_dir / "jobs.db")
        self.reviews = review.Reviews(self)
        self.tasks: dict[str, asyncio.Task] = {}
        self.repos_looked, self.looking_for_repos = -1e9, asyncio.Lock()
        self._use_found(self._saved_repos())
        self.waiting_reason = None
        self._wake = asyncio.Event()
        self._loop_task = None

    # ---- lifecycle ----

    async def start(self):
        self._repos_task = asyncio.create_task(self.find_repos())
        for job in self.store.active():
            await self._recover(job)
        self._loop_task = asyncio.create_task(self._schedule())

    async def stop(self):
        """Stops supervising. Sandboxes keep running and are picked up on restart."""
        tasks = [self._loop_task, self._repos_task, *self.tasks.values(), *(a.waiting for a in self.accounts.values() if a.waiting)]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _recover(self, job):
        state = await self._inspect(job["id"])
        # After a reboot the sandbox still exists but was cut off mid-job.
        if state and not state[0] and not self._completed(job):
            await self._remove(job["id"])
            state = None
        if job["status"] in ("verifying", "publishing") or state:
            log.info("job %s: resuming after restart", job["id"])
            self._supervise(job["id"])
        else:
            self._lost(job)

    def _lost(self, job):
        """Queues a job again after its sandbox was cut off. It goes on from its last checkpoint."""
        rebooted = (job["started_at"] or 0) < boot_time()
        restarts = job["restarts"] + rebooted
        if job["cancel_requested"]:
            self._finish(job["id"], "cancelled")
        elif rebooted and restarts > MAX_REBOOTS:
            self._finish(job["id"], "failed", detail=f"given up after {MAX_REBOOTS} restarts", restarts=restarts)
        elif rebooted or job["attempts"] - restarts < self.c.max_attempts:
            log.info("job %s: sandbox is gone, queueing again", job["id"])
            self.store.update(job["id"], status="queued", started_at=None, restarts=restarts)
        else:
            self._finish(job["id"], "failed", detail="the sandbox disappeared and no attempts are left")

    async def _hold_if_shutting_down(self):
        """When the computer shuts down, sandboxes may stop before we do. That is no result of the job, so
        leave everything as it is. Recovery continues it after the start."""
        try:
            _, state = await self._exec("systemctl", "is-system-running")
        except OSError:
            return
        if state.strip() == b"stopping":
            log.info("the computer is shutting down")
            await asyncio.sleep(600)

    # ---- repos that are not in the config ----

    def _saved_repos(self):
        """What we found last time, so that unfinished jobs can go on after a restart without asking GitHub first."""
        try:
            return json.loads((self.c.data_dir / "found-repos.json").read_text())
        except (OSError, ValueError):
            return []

    def _use_found(self, found):
        """Adds these repos to the ones from the config."""
        own = {r.github.lower() for r in self.c.repos.values() if r.github and not r.found}
        allowed = {p.lower() for p in self.c.more_repos}

        def wanted(r):
            name = r["name"].lower()
            # "you/*" leaves out forks: they are rarely what you mean, and often have names such as "go".
            return name not in own and bool(allowed & ({name} if r.get("fork") else {name, name.split("/")[0] + "/*"}))
        new = accounts.as_repos(found, "packages", wanted)
        for name in [n for n, r in self.c.repos.items() if r.found and n not in new]:
            del self.c.repos[name]
        self.c.repos.update(new)

    async def find_repos(self):
        """Looks up which of your GitHub repos more_repos allows. The token must also have been given access to them."""
        if not self.c.more_repos:
            return
        async with self.looking_for_repos:
            if time.monotonic() - self.repos_looked < LOOK_FOR_REPOS_S:
                return
            try:
                if not self.github.token():
                    return
                found = await asyncio.to_thread(self.github.repos)
                self._use_found(found)
                (self.c.data_dir / "found-repos.json").write_text(json.dumps(found))
                self.repos_looked = time.monotonic()
            except Exception as e:  # then we go on with those we know
                log.warning("could not look for repos on GitHub: %s", e)
                self.repos_looked = time.monotonic() - LOOK_FOR_REPOS_S + 30

    # ---- used by the API ----

    @property
    def paused(self):
        return (self.c.data_dir / "paused").exists()

    def pause(self, on):
        """Running jobs continue, but no new ones start, also after a restart of the dispatcher."""
        flag = self.c.data_dir / "paused"
        flag.touch() if on else flag.unlink(missing_ok=True)
        self.waiting_reason = PAUSED if on else None
        self._wake.set()

    def account(self, owner):
        """The GitHub account of a user other than you."""
        if owner not in self.accounts:
            self.accounts[owner] = accounts.Account(self.c, owner)
        return self.accounts[owner]

    def github_of(self, owner):
        """What a job may use on GitHub: with your token only for you, and for everybody else with their own."""
        return self.account(owner) if owner else self.github

    def repos_of(self, owner):
        """The repos somebody may work in."""
        return self.account(owner).mine if owner else self.c.repos

    def repo(self, job):
        """A job's repo, or None if its owner can no longer use it."""
        return self.repos_of(job["owner"]).get(job["repo"])

    async def disconnect(self, owner):
        """Stops the user's jobs, and forgets their GitHub account."""
        account, working = self.account(owner), []
        for job in self.store.unfinished(owner):
            working += filter(None, [self.tasks.get(job["id"])])
            self.cancel(job["id"])
        await account.disconnect()
        if working:  # one that was just getting the code would put its copy back
            await asyncio.wait(working, timeout=30)
            await account.disconnect()

    def submit(self, repo, task, timeout_s, key, parent_id=None, kind="code", **more):
        parent = self.store.get(parent_id) if parent_id else None
        owner = parent["owner"] if parent else more.get("owner") or ""
        if owner and repo not in self.repos_of(owner):  # the last line of defence: the chat has already said no
            raise NotAllowed(f"the owner of this job may not use the repo '{repo}'")
        job, created = self.store.add(repo, task, timeout_s, key, parent_id, kind, **more)
        self._wake.set()
        return job, created

    def _gone(self, job):
        if not job["owner"]:
            return f"repo '{job['repo']}' is no longer in config.toml"
        account = self.account(job["owner"])
        return account.no_access(job["repo"]) if account.connected() else accounts.AGAIN

    def working_on(self, thread_id):
        """The unfinished job in a thread, if any. Two at once would get in each other's way.

        Call this and submit() without an await or yield in between. The dispatcher is one process
        with one event loop, so no other request can then slip in.
        """
        return next((j for j in self.store.thread(thread_id) if j["finished_at"] is None and j["kind"] != "review"), None)

    def cancel(self, job_id):
        """Also stops an automatic repair of this job, and prevents further ones."""
        job = self.store.latest(self.store.get(job_id))
        if job["status"] == "queued":
            self._finish(job["id"], "cancelled")
        elif job["finished_at"] is None:
            self.store.update(job["id"], cancel_requested=1)  # noticed within a second
        return self.store.get(job["id"])

    def folder(self, job) -> Path:
        return self.c.data_dir / "jobs" / job["id"] / f"attempt-{max(job['attempts'], 1)}"

    def _completed(self, job):
        """run-task writes result.json last, so its absence means the sandbox was cut off."""
        return results.is_regular_file(self.folder(job) / "out/result.json")

    # ---- scheduling ----

    async def _schedule(self):
        last_cleanup = 0
        while True:
            try:
                while len(self.tasks) < self.c.max_running and (job := self.store.next_queued()):
                    self.waiting_reason = PAUSED if self.paused else await self._not_ready(job)
                    if self.waiting_reason:
                        break
                    # The job may have been cancelled, or the queue paused, while we were checking.
                    if self.paused or self.store.get(job["id"])["status"] != "queued":
                        continue
                    self.store.update(job["id"], status="running", started_at=time.time(),
                                      attempts=job["attempts"] + 1)
                    self._supervise(job["id"])
                if self.paused or not self.store.next_queued():
                    self.waiting_reason = PAUSED if self.paused else None
                if time.time() - last_cleanup > 3600:
                    last_cleanup = time.time()
                    self._delete_old_results()
                    self.store.backup(self.c.data_dir / "backups")
            except Exception:
                log.exception("scheduler error; retrying")
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), 3)
            except TimeoutError:
                pass

    async def _not_ready(self, job):
        """Why a job cannot start right now, or None. Waiting beats failing."""
        free = free_memory_gb()
        if free < self.c.min_free_memory_gb:
            return f"low memory: {free:.1f} GB available, {self.c.min_free_memory_gb} needed"
        proxies = [self.c.proxy, self.c.package_proxy]
        if (repo := self.repo(job)) and repo.internet != "packages" and job["kind"] != "review":
            proxies.append(self.c.internet_proxy)
        if repo and repo.github and not job["owner"]:  # a job of somebody else fails without one, so that it holds up nobody
            try:
                if not self.github.token():
                    return "there is no GitHub token (run ./agentctl github-token)"
            except github.GitHubError as e:
                return str(e)
        for proxy in proxies:
            code, out = await self._docker("inspect", "-f", "{{.State.Running}}", proxy)
            if code or out.strip() != b"true":
                return f"the proxy '{proxy}' is not running (run ./setup.sh)"

        def ask():
            with urllib.request.urlopen(self.c.model_url, timeout=5) as r:
                return r.status == 200
        try:
            ok = await asyncio.to_thread(ask)
        except Exception:
            ok = False
        return None if ok else "the model server is not answering"

    def _delete_old_results(self):
        if self.c.keep_days <= 0:
            return
        for job_id in self.store.finished_before(time.time() - self.c.keep_days * 86400):
            shutil.rmtree(self.c.data_dir / "jobs" / job_id, ignore_errors=True)

    # ---- one job ----

    def _supervise(self, job_id):
        task = asyncio.create_task(self._run(job_id))
        self.tasks[job_id] = task

        def done(_):
            if self.tasks.get(job_id) is task:
                del self.tasks[job_id]
            self._wake.set()
        task.add_done_callback(done)

    def _finish(self, job_id, status, **values):
        self._policy(job_id).unlink(missing_ok=True)  # in case it never got that far
        self.store.update(job_id, status=status, finished_at=time.time(), **values)
        log.info("job %s: %s %s", job_id, status, values.get("detail") or "")

    async def _run(self, job_id):
        try:
            if self.store.get(job_id)["status"] == "running":
                ending = await self._run_agent(self.store.get(job_id))
                await self._remove(job_id)
                self._close_internet(self.store.get(job_id))
                if ending == LOST:
                    return self._lost(self.store.get(job_id))
                if ending == review.OUTDATED:
                    return self.reviews.restart(self.store.get(job_id))
                is_review = self.store.get(job_id)["kind"] == "review"
                ending = ending or is_review and self.reviews.conclude(self.store.get(job_id))
                if ending:
                    return self._finish(job_id, ending[0], detail=ending[1])
                self.store.update(job_id, status="publishing" if is_review else "verifying")
            if self.store.get(job_id)["status"] == "verifying":
                await self._verify(self.store.get(job_id))
            if self.store.get(job_id)["status"] == "publishing":
                job = self.store.get(job_id)
                await (self.reviews.post(job) if job["kind"] == "review" else self.publish(job, passed=True))
                self._finish(job_id, "succeeded")
        except asyncio.CancelledError:
            raise  # the dispatcher is stopping; leave the sandbox alone
        except Cancelled:
            self._finish(job_id, "cancelled")
        except Exception as e:
            await self._hold_if_shutting_down()
            await self._remove(job_id)
            if self.store.get(job_id)["cancel_requested"]:
                return self._finish(job_id, "cancelled")
            log.error("job %s", job_id, exc_info=e)
            what = "" if isinstance(e, github.GitHubError) else "dispatcher error: "
            self._finish(job_id, "failed", detail=f"{what}{e}"[:1000])

    async def _run_agent(self, job):
        """Runs the agent. Returns (status, detail) if the job is over, else None."""
        job_id, folder = job["id"], self.folder(job)
        if not await self._inspect(job_id):
            await self._start_sandbox(job, folder)

        is_review = job["kind"] == "review"  # its time includes the setup
        deadline = job["started_at"] + job["timeout_s"] + (60 if is_review else self.c.setup_timeout_s + GRACE_S)
        seen, last_activity, ending = -1, time.monotonic(), None
        while True:
            state = await self._inspect(job_id)
            if not state:
                ending = LOST
                break
            running, exit_code, oom = state
            if not running:
                break
            size = results.folder_size(folder / "out")
            if size != seen:
                seen, last_activity = size, time.monotonic()
            if self.store.get(job_id)["cancel_requested"]:
                ending = ("cancelled", None)
            elif is_review and await self.reviews.outdated(self.store.get(job_id)):
                ending = review.OUTDATED
            elif time.time() > deadline:
                ending = ("timed_out", "did not stop in time")
            elif time.monotonic() - last_activity > self.c.stuck_s:
                ending = ("stuck", f"no activity for {self.c.stuck_s} seconds")
            elif size > self.c.max_output_mb * 1024**2:
                ending = ("failed", f"wrote more than {self.c.max_output_mb} MB of output")
            if ending:
                break
            await asyncio.sleep(1)

        if not ending and exit_code in (137, 143) and not oom and not self._completed(job):
            ending = LOST  # stopped from outside
        if ending == LOST:
            await self._hold_if_shutting_down()
        seen = results.parse_events(results.read_untrusted(folder / "out/events.jsonl", 20_000_000))
        if job["kind"] == "code":
            seen["summary"], title = results.split_title(seen["summary"])
            self.store.update(job_id, title=title)
        self.store.update(job_id, agent_seconds=round(time.time() - job["started_at"], 1),
                          **{k: seen[k] for k in ("summary", "steps", "tool_calls", "input_tokens", "output_tokens")})
        if ending:
            return ending
        if exit_code == 91:
            text = results.read_untrusted(folder / "out/setup.log", 1000, tail=True).decode(errors="replace")
            return "failed", f"setup_command failed, so the agent was not started: {text.strip()}"
        if exit_code == 124 or exit_code == 137 and not oom:
            return "timed_out", f"the agent used all of its {job['timeout_s']} seconds"
        if exit_code:
            text = results.read_untrusted(folder / "out/agent.log", 1000, tail=True).decode(errors="replace")
            reason = "ran out of memory" if oom else seen["error"] or text.strip() or "no error message"
            return "failed", f"agent exited with code {exit_code}: {reason}"
        if job["kind"] == "review":
            return None
        if seen["questions"]:  # changes it made already are kept for the follow-up
            self.store.update(job_id, summary=seen["questions"])
            return "needs_input", None
        if job["kind"] == "plan":
            return ("succeeded", None) if seen["summary"] else ("failed", seen["error"] or "the agent wrote no plan")
        if not results.is_regular_file(folder / "out/result.bundle"):
            return "no_changes", seen["error"] or NO_CHANGES
        return None

    async def _start_sandbox(self, job, folder):
        repo, is_review = self.repo(job), job["kind"] == "review"
        if not repo and not is_review:
            raise github.GitHubError(self._gone(job))
        shutil.rmtree(folder, ignore_errors=True)
        (folder / "in").mkdir(parents=True)
        (folder / "out").mkdir()
        (folder / "in/task.txt").write_text(job["task"])
        extra = []
        if is_review:  # no websites, whatever the repo's setting: the code may be a stranger's
            await self.reviews.prepare(job, folder)
            extra = ["-e", f"THINKING={self.c.review_thinking}"]
            if not job["background"]:
                extra += ["-e", f"NOTE={job['task'][:2000]}"]
        else:
            await self._prepare_code(job, repo, folder)
            extra = ["-e", f"THINKING={self.c.coding_thinking}"]
            if (repo.ask_first or job["kind"] == "plan") and not job["repair"]:
                extra += ["-e", "ASK=1"]
            if repo.internet != "packages":
                extra += self._open_internet(job["id"], repo)
            if repo.internet == "full" or SEARCH_SITE in repo.allowed_sites:
                extra += ["-e", "SEARCH=1"]
        code, out = await self._docker(
            "run", "-d", "--name", self._name(job["id"]), "--network", self.c.network,
            *self._limits(), "--log-opt", "max-size=1m",
            "-e", f"JOB_ID={job['id']}", "-e", f"MODE={job['kind']}", "-e", time.strftime("NOW=%A %Y-%m-%d %H:%M (UTC%z)"), "-e", f"AGENT_TIMEOUT={job['timeout_s']}",
            "-e", f"SETUP_CMD={repo.setup_command if repo else ''}", "-e", f"TEST_CMD={repo.test_command if repo else ''}",
            "-e", f"SETUP_TIMEOUT={self.c.setup_timeout_s}", "-e", f"CHECKPOINT_S={self.c.checkpoint_s}", *extra,
            "-v", f"{folder}/in:/in:ro", "-v", f"{folder}/out:/out", self.c.image)
        if code:
            raise RuntimeError(f"could not start the sandbox: {out.decode(errors='replace')[-500:]}")

    # ---- the code a job starts from ----

    async def _prepare_code(self, job, repo, folder):
        """Puts a copy of the committed code in the job's folder, never the repo itself.

        A follow-up also gets the earlier conversation and work. Two commits matter then: the
        agent starts from the earlier work, but its result is checked against the original
        code (base_commit). Otherwise it could weaken a test now and be judged by it later.
        """
        if job["attempts"] > 1 and await self._resume(job, repo, folder):
            return
        bundle, earlier, continued = folder / "in/repo.bundle", self._earlier(job), False
        if earlier:
            results.copy_session(self.folder(earlier) / "out", folder / "in")
            (folder / "in/history.txt").write_text(self._history(job))
            continued, note = await self._continue_code(job, repo, folder, earlier)
            if earlier["status"] == "needs_input":
                note += f" You asked the user:\n\n{earlier['summary']}\n\nThe new request below is the reply to that.\n\n"
            (folder / "in/note.txt").write_text(note + self.reviews.note(job, earlier))
        if continued:
            return
        if repo.github:
            base = await self.github_of(job["owner"]).prepare(repo.github, repo.branch, bundle)
            if repo.found:  # GitHub also lists repos that the token may only read. Better to know that before the work
                await self.github_of(job["owner"]).check_access(repo.github, job["id"])
            (folder / "base").write_text(base)
        else:
            _, branch = await self._exec("git", "-C", str(repo.path), "branch", "--show-current")
            refs = ["HEAD", *branch.decode().split()]
            code, out = await self._exec("git", "-C", str(repo.path), "bundle", "create", "-q", str(bundle), *refs)
            if code:
                raise RuntimeError(f"could not copy the repo: {out.decode(errors='replace')[-500:]}")
            _, heads = await self._exec("git", "bundle", "list-heads", str(bundle), "HEAD")
            base = heads.decode().split()[0]
        self.store.update(job["id"], base_commit=base, pr_branch=None, pr_number=None)

    async def _resume(self, job, repo, folder):
        """Continues this job from what its cut-off sandboxes saved. Returns False if there is nothing usable."""
        work = folder / "work.git"
        for n in range(job["attempts"] - 1, 0, -1):
            old = folder.with_name(f"attempt-{n}")
            if not (old / "in/repo.bundle").exists():
                continue
            try:
                base, before = await self._unpack(work, old)
                start = await self._saved_work(work, old, job, before)
                # An attempt that saved nothing itself may have been given earlier work, which is still good.
                given = (old / "in/resumed").exists()
                if not start and not given:
                    continue
                await github.pack(work, repo.branch, base, start or before, folder / "in/repo.bundle")
            except github.GitHubError as e:
                log.info("job %s: attempt %s is not usable: %s", job["id"], n, e)
                continue
            finally:
                shutil.rmtree(work, ignore_errors=True)
            talked = results.copy_session(old / "out", folder / "in") or results.copy_session(old / "in", folder / "in")
            if (old / "base").exists():
                shutil.copyfile(old / "base", folder / "base")
            told = [(old / f"in/{name}.txt").read_text() for name in ("history", "note") if (old / f"in/{name}.txt").exists()]
            (folder / "in/history.txt").write_text("\n\n".join(told) or "(Your earlier conversation could not be loaded.)")
            (folder / "in/note.txt").write_text(
                "You were cut off while you worked on the request below, for example by a restart of the computer. "
                f"The files{' and this conversation' if talked else ''} are as they were a few minutes before that at most. "
                "Look at what is already done, and then finish the rest.")
            if start and start != before or (old / "in/unchecked").exists():
                (folder / "in/unchecked").touch()
            self.store.update(job["id"], start_note="Interrupted, so it continues from the last saved copy of its work")
            (folder / "in/resumed").touch()
            return True
        self.store.update(job["id"], start_note="Interrupted before anything was saved, so it starts again")
        return False

    async def _unpack(self, work, old):
        """Opens what an earlier sandbox was given. Returns its original code, and where its agent started from."""
        shutil.rmtree(work, ignore_errors=True)
        await github.git(work, "init", "-q", "--bare")
        await github.git(work, "fetch", "-q", "--no-tags", str(old / "in/repo.bundle"),
                         "HEAD:refs/old/base", "+refs/heads/*:refs/old/heads/*")
        base = await github.git(work, "rev-parse", "refs/old/base")
        try:
            return base, await github.git(work, "rev-parse", "-q", "--verify",
                                          "refs/old/heads/" + github.START.removeprefix("refs/heads/"))
        except github.GitHubError:
            return base, base

    async def _saved_work(self, work, old, job, before):
        """The newest usable commit that a sandbox left behind, or None. It made this file, so it may be anything.

        That is its result or else a checkpoint. Without any changes, it is the commit the agent started from.
        """
        for file, branch in [("result", f"agent/{job['id']}"), *((c, "checkpoint") for c in results.checkpoints(old / "out"))]:
            if not results.copy_untrusted(old / f"out/{file}.bundle", work / "saved.bundle", self.c.max_output_mb * 1024**2):
                continue
            try:
                await github.git(work, "fetch", "-q", "--no-tags", str(work / "saved.bundle"), f"+refs/heads/{branch}:refs/old/saved")
                trees = [await github.git(work, "rev-parse", f"{c}^{{tree}}") for c in ("refs/old/saved", before)]
                return before if trees[0] == trees[1] else await github.git(work, "rev-parse", "refs/old/saved")
            except github.GitHubError:
                continue

    def _earlier(self, job):
        """The job this one continues, skipping any whose agent never ran, say because GitHub was down."""
        while job := self.store.get(job["parent_id"]):
            if job["agent_seconds"] is not None:
                return job

    def _history(self, job):
        """Earlier requests and answers, for when the conversation itself cannot be loaded."""
        parts = []
        while (job := self.store.get(job["parent_id"])) and len(parts) < 10:
            parts.append(f"Request: {job['task'][:4000]}\nYour answer: {(job['summary'] or '(none)')[:2000]}\nResult: {job['status']}")
        return "Earlier in this conversation:\n\n" + "\n\n".join(reversed(parts))

    async def _continue_code(self, job, repo, folder, earlier):
        """Continues from the earlier work if possible. Returns whether it did, and a note for the agent."""
        bundle, work = folder / "in/repo.bundle", folder / "work.git"
        number, pull, head = earlier["pr_number"], None, None
        if repo.github and number:
            pull = await self.github_of(job["owner"]).pull(repo.github, number)
            if not self.github_of(job["owner"]).may_add_to(repo.github, pull):  # start a new one from the newest code
                fresh = "You are now on the newest version of the main branch."
                if pull.get("merged_at"):
                    self.store.update(job["id"], start_note=f"Pull request {number} was merged, so this starts from the newest code")
                    return False, fresh + " Your earlier pull request was merged into it."
                self.store.update(job["id"], start_note=f"Pull request {number} was closed without merging, so this starts "
                                                        "from the newest code, without those changes")
                return False, fresh + (" Your earlier pull request was closed without being merged, so those changes are not "
                                       "in it and may not be wanted. Repeat them only if the new request needs them.")
        try:
            if pull:
                branch = pull["head"]["ref"]
                base, head = await self.github_of(job["owner"]).prepare_pull(repo.github, repo.branch, branch, bundle, work)
                self.store.update(job["id"], base_commit=base, pr_branch=branch, pr_number=number)
                (folder / "base").write_text(head)
                note = "You are on the branch of the open pull request, which may have new commits by others."
            # Work that was not published, for example because its tests failed.
            old = self.folder(earlier)
            old_head = (old / "base").read_text() if (old / "base").exists() else None
            if earlier["pr_url"] or pull and old_head != head or not (old / "in/repo.bundle").exists():
                if pull:
                    return True, note if earlier["pr_url"] else (
                        note + " Your last changes were not added to it, so make them again if they are still needed.")
                self.store.update(job["id"], warnings=[
                    "The earlier result is no longer available, so this started from the newest code."])
                return False, "You are now on the newest version of the main branch, without your earlier changes."
            base, before = await self._unpack(work, old)
            # A plan changes nothing, whatever its sandbox left behind.
            start = earlier["kind"] != "plan" and await self._saved_work(work, old, earlier, before) or before
            stopped = earlier["status"] in ("timed_out", "failed", "stuck", "cancelled", "needs_input")
            if start != before and stopped or (stopped or earlier["kind"] == "plan") and (old / "in/unchecked").exists():
                # Never checked, so check it now even if the agent finds nothing left to do.
                (folder / "in/unchecked").touch()
            bundle.unlink(missing_ok=True)
            await github.pack(work, repo.branch, base, start, bundle)
            self.store.update(job["id"], base_commit=base)
            if repo.github and not pull:
                (folder / "base").write_text(old_head or base)
            return True, "Your earlier changes are in place."
        finally:
            shutil.rmtree(work, ignore_errors=True)

    # ---- internet access ----

    def _policy(self, job_id):
        return self.c.internet_dir / "policy" / f"{job_id}.json"

    def _open_internet(self, job_id, repo):
        """Gives one job a password for the internet proxy. Returns its docker options."""
        password = secrets.token_hex(24)
        sites = None if repo.internet == "full" else list(repo.allowed_sites)
        self._policy(job_id).parent.mkdir(parents=True, exist_ok=True)
        self._policy(job_id).write_text(json.dumps(
            {"password_sha256": hashlib.sha256(password.encode()).hexdigest(), "sites": sites}))
        url = f"http://{job_id}:{password}@internet:3128"
        env = {"NO_PROXY": "llm,npm-registry,pypi,maven,goproxy,crates,localhost,127.0.0.1", "HTTP_PROXY": url, "HTTPS_PROXY": url}
        env |= {k.lower(): v for k, v in env.items()} | {"NODE_USE_ENV_PROXY": "1"}
        return [a for k, v in env.items() for a in ("-e", f"{k}={v}")]

    def _close_internet(self, job):
        """Ends the job's access and keeps a list of the sites it used."""
        self._policy(job["id"]).unlink(missing_ok=True)
        log_file = self.c.internet_dir / "log" / f"{job['id']}.jsonl"
        if not log_file.exists():
            return
        shutil.move(log_file, self.folder(job) / "sites.jsonl")
        blocked = results.parse_sites((self.folder(job) / "sites.jsonl").read_bytes())["blocked"]
        if blocked:
            names = ", ".join(list(blocked)[:10])
            self.store.update(job["id"], warnings=[
                *job["warnings"], f"The agent tried sites that were blocked: {names}"])

    async def _verify(self, job):
        """Re-tests the result in clean sandboxes. The agent's word is not enough."""
        job_id, folder, started = job["id"], self.folder(job), time.time()
        repo = self.repo(job)
        if not repo:
            raise github.GitHubError(self._gone(job))
        code, out, _ = await self._check(job, folder, EXPORT, {"TESTS": "\n".join(repo.tests_path)}, PATCH_LIMIT, tail=False)
        if code:
            return self._finish(job_id, "failed", detail="the agent's commits could not be read")
        numstat, _, patch = out.partition(SEPARATOR)
        (folder / "changes.patch").write_bytes(patch)
        rows = [r.split("\t", 2) for r in numstat.decode(errors="replace").splitlines() if r.count("\t") >= 2]
        if not rows:
            return self._finish(job_id, "no_changes", detail="the result is the same as the original code"
                                + (". To drop the earlier work, close the pull request" if job["pr_branch"] else ""))

        notes = [n.split(" ", 1) for n in numstat.decode(errors="replace").splitlines() if "\t" not in n and " " in n]
        edited, deleted, added, settings = ([n[1] for n in notes if n[0] == kind]
                                            for kind in ("EDITED_TEST", "DELETED_TEST", "NEW_TEST", "SETTINGS"))
        # A script such as check.sh, which tests_path protects by name and which our own command starts, is not a test.
        runners = [f for f in edited + deleted if f in repo.tests_path and f in f"{repo.test_command} {repo.setup_command}"]
        edited, deleted = ([f for f in names if f not in runners] for names in (edited, deleted))
        warnings = job["warnings"]

        def warn(text):
            if text not in warnings:  # it may be there already, if we were restarted during this check
                warnings.append(text)
                self.store.update(job_id, warnings=warnings)
        if len(patch) >= PATCH_LIMIT - len(numstat) - len(SEPARATOR):
            warn("The diff is too large to show in full.")
        self.store.update(job_id, files_changed=len(rows),
                          lines_added=sum(int(r[0]) for r in rows if r[0].isdigit()),
                          lines_removed=sum(int(r[1]) for r in rows if r[1].isdigit()))

        env = {"TESTS": "\n".join(repo.tests_path), "CHECK": "original", "TEST_CMD": repo.test_command,
               "SETUP_CMD": repo.setup_command, "RUNNERS": "\n".join(runners), "SETUP_TIMEOUT": self.c.setup_timeout_s}
        # Only repos that need packages get a network here, and it reaches nothing else.
        net = self.c.check_network if repo.setup_command else "none"
        if repo.test_command:
            code, out, timed_out = await self._check(job, folder, VERIFY, env, 100_000, tail=True, network=net)
        else:
            code, out, timed_out = 0, NOT_TESTED.encode(), False
            warn(NOT_TESTED)
        (folder / "tests.log").write_bytes(out)
        shown, changed = out, edited or deleted
        # 91: the setup failed. 125: docker itself did. Neither says anything about the tests.
        old_failed = bool(code) and (timed_out or code not in (91, 125))
        if old_failed and changed or not code and (changed or added or repo.own_tests == "required"):
            own_code, own_out, own_late = await self._check(
                job, folder, VERIFY_OWN, {**env, "CHECK": "own"}, 100_000, tail=True, network=net)
            (folder / "tests.log").write_bytes(out + b"\n== with the agent's own tests ==\n" + own_out)
            if old_failed and own_code:
                shown = (b"With the original tests:\n" + out[-2500:] + b"\n\nWith your version of the tests:\n" + own_out[-2500:])
            elif old_failed:  # a breaking change, or a weakened test: the reviewer and you judge which
                code, timed_out = 0, False
            elif own_code and repo.own_tests == "required":
                code, out, timed_out = own_code, own_out, own_late
                shown = out
            elif own_code:
                warn("The original tests pass, but the agent's own tests fail.")
        # New settings inside a test folder are normal, unless the result depends on the agent's version of the tests.
        if odd := runners + [f for f in settings if f not in runners and (f not in added or old_failed)]:
            warn(f"The agent changed files that can affect how tests run: {', '.join(odd[:5])}")
        if not old_failed:  # then a file that only got new lines, such as one more test, is not worth a notice
            edited = [f for f in edited if [r[1] for r in rows if r[2] == f] != ["0"]]
        self.store.update(job_id, old_tests_failed=int(old_failed), tests_note=results.tests_note(
            edited, deleted, old_failed, not code) if edited or deleted else None)
        detail = None
        if timed_out:
            detail = "the tests did not finish in time"
        elif code:
            detail = f"tests exited with code {code}: " + out.decode(errors="replace").strip()[-600:]
        self.store.update(job_id, detail=detail, verify_seconds=round(time.time() - started, 1))
        if repo.github and not detail:
            return self.store.update(job_id, status="publishing")
        if code and not timed_out and code not in (91, 125) and job["repair"] < self.c.max_repairs:
            if self.store.get(job_id)["cancel_requested"]:
                raise Cancelled
            task = REPAIR.format(command=repo.test_command, output=github.clean(shown.decode(errors="replace")).strip()[-6000:])
            with self.store.together():
                self.store.add(job["repo"], task, job["timeout_s"], f"repair:{job_id}", job_id, repair=job["repair"] + 1)
                self._finish(job_id, "tests_failed", detail=detail)
            return
        self._finish(job_id, "tests_failed" if detail else "succeeded", detail=detail)

    # ---- pull requests ----

    async def publish(self, job, passed):
        """Opens the pull request. A problem here is recorded but does not undo the result."""
        job_id, folder, repo = job["id"], self.folder(job), self.repo(job)
        if job_id in self.publishing:
            return
        self.publishing.add(job_id)
        try:
            # An automatic repair is published as what you asked for, not as "the tests failed".
            job = {**job, "task": self.store.asked(job), "title": self.store.request(job)["title"] or job["title"]}
            if not repo:
                raise github.GitHubError(self._gone(job))
            if not repo.github:
                raise github.GitHubError("this repo has no github setting in config.toml")
            if not (folder / "base").exists():
                raise github.GitHubError("this job did not start from GitHub, or its files were deleted")
            # The sandbox is gone, so this is exactly the file that was tested.
            if not results.copy_untrusted(folder / "out/result.bundle", folder / "result.bundle",
                                          self.c.max_output_mb * 1024**2):
                raise github.GitHubError("the agent's commits could not be read")
            # Anything doubtful becomes a draft, which GitHub will not merge by accident.
            base, bundle = (folder / "base").read_text(), folder / "result.bundle"
            body, doubtful = github.describe(job, repo.test_command, passed), not passed or bool(job["warnings"])
            if job["pr_branch"]:
                url = await self.github_of(job["owner"]).add_to_pull(repo.github, job["pr_number"], base, bundle, job, body, doubtful)
            else:
                url = await self.github_of(job["owner"]).publish(repo.github, repo.branch, base, bundle, job, body, doubtful)
            with self.store.together():
                self.store.update(job_id, pr_url=url, pr_number=pr_number(url), pr_error=None)
                if passed and not job["pr_branch"]:  # a new pull request; later versions are reviewed if you ask
                    self.reviews.published(job, url, pr_number(url))
            if job["pr_branch"]:
                self.reviews.pushed(repo.github, job["pr_number"])
        except Exception as e:
            await self._hold_if_shutting_down()
            log.warning("job %s: no pull request: %s", job_id, e)
            self.store.update(job_id, pr_error=str(e)[:1000])
        finally:
            self.publishing.discard(job_id)

    async def _check(self, *args, **options):
        """Runs a script against the result. Returns (exit code, output, timed out)."""
        for _ in range(3):
            done = await self._check_once(*args, **options)
            if done[0] in (125, 137, 143):
                await self._hold_if_shutting_down()
            if done[0] != 125:
                break
            await asyncio.sleep(2)  # docker itself failed, say because it was being restarted
        return done

    async def _check_once(self, job, folder, script, env, limit, tail, network="none"):
        name = self._name(job["id"]) + "-check"
        await self._docker("rm", "-f", name)
        env = {"BRANCH": f"agent/{job['id']}", **env}
        proc = await asyncio.create_subprocess_exec(
            "docker", "run", "--rm", "--name", name, "--network", network, *self._limits(),
            "--log-driver", "none", *[a for k, v in env.items() for a in ("-e", f"{k}={v}")],
            "-v", f"{folder}/in:/in:ro", "-v", f"{folder}/out:/out:ro",
            "--entrypoint", "bash", self.c.image, "-c", script,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        kept = bytearray()

        async def read():  # keep only `limit` bytes, however much is printed
            while chunk := await proc.stdout.read(65536):
                if tail:
                    kept.extend(chunk)
                    del kept[:-limit]
                elif len(kept) < limit:
                    kept.extend(chunk[:limit - len(kept)])
            return await proc.wait()

        reader, deadline = asyncio.create_task(read()), time.monotonic() + VERIFY_TIMEOUT_S + (
            self.c.setup_timeout_s if network != "none" else 0)
        try:
            while True:
                done, _ = await asyncio.wait({reader}, timeout=1)
                if done:
                    return reader.result(), bytes(kept), False
                if self.store.get(job["id"])["cancel_requested"]:
                    raise Cancelled
                if time.monotonic() > deadline:
                    return -1, bytes(kept), True
        finally:
            if not reader.done():
                await asyncio.shield(self._docker("rm", "-f", name))
                reader.cancel()

    # ---- docker ----

    def _name(self, job_id):
        return f"{self.c.instance}-job-{job_id}"

    def _limits(self):
        return ["--memory", self.c.memory, "--memory-swap", self.c.memory, "--cpus", str(self.c.cpus),
                "--pids-limit", "512", "--ulimit", "fsize=1073741824", "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges", "--init"]

    async def _inspect(self, job_id):
        """(running, exit code, out of memory), or None if there is no such sandbox."""
        for tries_left in range(100, -1, -1):  # docker may be restarting, or still starting after a boot
            code, out = await self._docker(
                "inspect", "-f", "{{.State.Status}} {{.State.ExitCode}} {{.State.OOMKilled}}", self._name(job_id))
            if not code:
                break
            if b"no such" in out.lower():
                return None
            if not tries_left:
                raise RuntimeError(f"docker is not responding: {out.decode(errors='replace')[-300:]}")
            await asyncio.sleep(3)
        status, exit_code, oom = out.decode().split()[:3]
        return status not in ("exited", "dead"), int(exit_code), oom == "true"

    async def _remove(self, job_id):
        await self._docker("rm", "-f", self._name(job_id))

    async def _docker(self, *args):
        return await self._exec("docker", *args)

    @staticmethod
    async def _exec(*args):
        proc = await asyncio.create_subprocess_exec(
            *args, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        out, _ = await proc.communicate()
        return proc.returncode, out
