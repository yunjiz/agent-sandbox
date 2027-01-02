"""The job queue: one SQLite table, so jobs survive restarts.

Jobs can be linked. A follow-up names the job before it (parent_id), and all jobs that
grew out of the same first job share its id as their thread_id. They also share its owner.
"""
import json
import os
import re
import sqlite3
import statistics
import time
import uuid
from contextlib import contextmanager

ACTIVE = ("running", "verifying", "publishing")
NO_CHANGES = "the agent finished without changing anything"
FINISHED = ("succeeded", "tests_failed", "no_changes", "needs_input", "failed", "timed_out", "stuck", "cancelled")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  repo TEXT NOT NULL,
  task TEXT NOT NULL,
  timeout_s INTEGER NOT NULL,
  idempotency_key TEXT UNIQUE,
  status TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  cancel_requested INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL,
  started_at REAL,
  finished_at REAL,
  detail TEXT,
  summary TEXT,
  warnings TEXT NOT NULL DEFAULT '[]',
  files_changed INTEGER, lines_added INTEGER, lines_removed INTEGER,
  steps INTEGER, tool_calls INTEGER, input_tokens INTEGER, output_tokens INTEGER,
  agent_seconds REAL, verify_seconds REAL
);
CREATE INDEX IF NOT EXISTS jobs_by_status ON jobs(status, created_at);
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,  -- from Open WebUI
  name TEXT NOT NULL,
  added_at REAL NOT NULL,
  seen_at REAL NOT NULL
);
"""

# Columns added since the first version, for databases that already exist.
ADDED = {
    "pr_url": "TEXT", "pr_error": "TEXT", "pr_number": "INTEGER",
    "parent_id": "TEXT", "thread_id": "TEXT",
    "kind": "TEXT NOT NULL DEFAULT 'code'",  # one of KINDS
    "base_commit": "TEXT",                   # the original code, which results are checked against
    "pr_branch": "TEXT",                     # set if this job adds to a pull request that was already open
    "repair": "INTEGER NOT NULL DEFAULT 0",  # 0: you asked for it. 1, 2...: automatic repair of its parent
    "old_tests_failed": "INTEGER NOT NULL DEFAULT 0",  # 1: the repo's tests from before this change fail on it
    "tests_note": "TEXT",                    # set if the agent changed existing tests: which, and what came of it
    # Only for reviews:
    "pr_repo": "TEXT",                       # owner/name on GitHub, which may be a repo that is not in the config
    "review_commit": "TEXT",
    "findings": "TEXT",                      # what is left after our checks, see review.judge
    "post_review": "INTEGER NOT NULL DEFAULT 0",  # 1: post it when done. 0: only show it
    "review_url": "TEXT",                    # set once it is on GitHub
    "background": "INTEGER NOT NULL DEFAULT 0",  # 1: nobody asked for it, so it lets other jobs go first
    "restarts": "INTEGER NOT NULL DEFAULT 0",    # times it began again because of new commits or a reboot
    "title": "TEXT",                         # what the agent calls its change, for the pull request. Untrusted
    "via": "TEXT",                           # "page" if you sent it from the admin page, so that the chat can follow
    "dismissed": "INTEGER NOT NULL DEFAULT 0",  # 1: no longer listed under "Needs you" on the admin page
    "start_note": "TEXT",                    # for you: why a follow-up did not build on the earlier work
    "owner": "TEXT NOT NULL DEFAULT ''",     # whose job it is: "" for you, or an Open WebUI user. See users.py
}
KINDS = ("code", "plan", "review")


def outcome(job, repaired=False):
    """How a coding job counts: "succeeded", "failed", "other" or None while it runs.

    Other are cancelled jobs, questions to you, and answers, which change nothing. So a coding job where the agent gave up
    without changing anything is not counted as failed either.
    """
    if job["status"] not in FINISHED:
        return None
    if job["status"] in ("cancelled", "needs_input") or job["status"] == "no_changes" and not repaired:
        return "other"
    return "succeeded" if job["status"] == "succeeded" else "failed"


class Conflict(Exception):
    pass


def pr_number(url):
    found = re.search(r"/(\d+)$", url or "")
    return int(found[1]) if found else None


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        have = {r["name"] for r in self.db.execute("PRAGMA table_info(jobs)")}
        for column, kind in ADDED.items():
            if column not in have:
                self.db.execute(f"ALTER TABLE jobs ADD COLUMN {column} {kind}")
        # Fill in jobs from before these columns existed.
        self.db.execute("UPDATE jobs SET thread_id=id WHERE thread_id IS NULL")
        for r in self.db.execute("SELECT id, pr_url FROM jobs WHERE pr_url IS NOT NULL AND pr_number IS NULL").fetchall():
            self.update(r["id"], pr_number=pr_number(r["pr_url"]))
        self.db.execute("CREATE INDEX IF NOT EXISTS jobs_by_thread ON jobs(thread_id, created_at)")

    @contextmanager
    def together(self):
        """Saves several changes at once, so a crash keeps all of them or none."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    @staticmethod
    def _dict(row):
        if row is None:
            return None
        job = dict(row)
        job["warnings"] = json.loads(job["warnings"])
        job["findings"] = json.loads(job["findings"]) if job["findings"] else None
        job["cancel_requested"] = bool(job["cancel_requested"])
        return job

    def add(self, repo, task, timeout_s, key=None, parent_id=None, kind="code", repair=0, owner=None, **more):
        """Returns (job, created). A repeated key returns the first job instead. A follow-up belongs to the owner of its parent."""
        if kind not in KINDS:
            raise ValueError(f"unknown kind of job: {kind}")
        parent = self.get(parent_id) if parent_id else None
        if parent_id and (not parent or owner not in (None, parent["owner"])):
            raise ValueError(f"no such job: {parent_id}")
        owner = parent["owner"] if parent else owner or ""
        if key:
            if old := self.by_key(key):
                if tuple(old[k] for k in ("repo", "task", "timeout_s", "parent_id", "kind", "owner")) != (
                        repo, task, timeout_s, parent_id, kind, owner):
                    raise Conflict("this idempotency key was already used for a different job")
                return old, False
        job_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        self.db.execute(
            "INSERT INTO jobs(id,repo,task,timeout_s,idempotency_key,status,created_at,parent_id,thread_id,kind,repair,owner) "
            "VALUES(?,?,?,?,?,'queued',?,?,?,?,?,?)",
            (job_id, repo, task, timeout_s, key, time.time(), parent_id, parent["thread_id"] if parent else job_id, kind, repair, owner))
        if more:
            self.update(job_id, **more)
        return self.get(job_id), True

    def get(self, job_id, owner=None):
        """With an owner, somebody else's job looks just like one that does not exist."""
        job = self._dict(self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())
        return job if job and owner in (None, job["owner"]) else None

    def by_key(self, key):
        return self._dict(self.db.execute("SELECT * FROM jobs WHERE idempotency_key=?", (key,)).fetchone())

    def list(self, status=None, limit=50, owner=None):
        wanted = {k: v for k, v in (("status", status or None), ("owner", owner)) if v is not None}
        where = "WHERE " + " AND ".join(f"{k}=?" for k in wanted) if wanted else ""
        rows = self.db.execute(f"SELECT * FROM jobs {where} ORDER BY created_at DESC LIMIT ?", (*wanted.values(), limit))
        return [self._dict(r) for r in rows]

    def thread(self, thread_id):
        """All jobs that grew out of the same first job, oldest first."""
        rows = self.db.execute("SELECT * FROM jobs WHERE thread_id=? ORDER BY created_at, rowid", (thread_id,))
        return [self._dict(r) for r in rows]

    def threads(self, limit=100):
        """The newest conversations, each as a list of its jobs, oldest first."""
        rows = self.db.execute(
            "SELECT * FROM jobs WHERE thread_id IN (SELECT thread_id FROM jobs GROUP BY thread_id ORDER BY MAX(created_at) DESC "
            "LIMIT ?) ORDER BY created_at, rowid", (limit,))
        found = {}
        for job in map(self._dict, rows):
            found.setdefault(job["thread_id"], []).append(job)
        return sorted(found.values(), key=lambda jobs: -jobs[-1]["created_at"])

    def followed_on_page(self, job):
        """The newest job that continues this one, as far as you did that on the admin page."""
        while more := self._dict(self.db.execute(
                "SELECT * FROM jobs WHERE parent_id=? AND via='page' ORDER BY created_at DESC, rowid DESC LIMIT 1", (job["id"],)).fetchone()):
            job = self.latest(more)
        return job

    def repaired_by(self, job):
        """The automatic repair of this job, if there is one."""
        return self._dict(self.db.execute("SELECT * FROM jobs WHERE parent_id=? AND repair>0", (job["id"],)).fetchone())

    def latest(self, job):
        """The newest attempt at the same request: the last automatic repair, or the job itself."""
        while following := self.repaired_by(job):
            job = following
        return job

    def request(self, job):
        """The job you asked for, which this one may be an automatic repair of."""
        while job["repair"]:
            job = self.get(job["parent_id"])
        return job

    def asked(self, job):
        """Everything you wrote to get this: "1" or "go" means little without the request before the question or plan."""
        job = self.request(job)
        said = [job["task"]]
        while (job := self.get(job["parent_id"])) and (job["status"] == "needs_input" or job["kind"] == "plan"):
            said.append(job["task"])
        return "\n\n".join(reversed(said))

    def by_pull(self, repo, number, owner=""):
        """The owner's newest coding job on a pull request, if this system made it."""
        return self._dict(self.db.execute(
            "SELECT * FROM jobs WHERE kind='code' AND repo=? AND pr_number=? AND owner=? AND pr_url IS NOT NULL "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1", (repo, number, owner)).fetchone())

    def unfinished_reviews(self, pr_repo, number):
        """At most one for each owner."""
        return [self._dict(r) for r in self.db.execute(
            "SELECT * FROM jobs WHERE kind='review' AND pr_repo=? COLLATE NOCASE AND pr_number=? AND finished_at IS NULL",
            (pr_repo, number))]

    def reviewed_by(self, job):
        """The automatic review of the pull request that this job opened, if there is one."""
        return self._dict(self.db.execute(
            "SELECT * FROM jobs WHERE parent_id=? AND kind='review' AND background=1", (job["id"],)).fetchone())

    def next_queued(self):
        return self._dict(self.db.execute(
            "SELECT * FROM jobs WHERE status='queued' ORDER BY background, created_at, rowid LIMIT 1").fetchone())

    def unfinished(self, owner):
        return [self._dict(r) for r in self.db.execute("SELECT * FROM jobs WHERE owner=? AND finished_at IS NULL", (owner,))]

    def active(self):
        return [self._dict(r) for r in self.db.execute("SELECT * FROM jobs WHERE status IN (?,?,?)", ACTIVE)]

    def update(self, job_id, **values):
        if "warnings" in values:
            values["warnings"] = json.dumps(values["warnings"])
        columns = ",".join(f"{k}=?" for k in values)
        self.db.execute(f"UPDATE jobs SET {columns} WHERE id=?", (*values.values(), job_id))

    def saw_user(self, user_id, name):
        now = time.time()
        self.db.execute("INSERT INTO users(id,name,added_at,seen_at) VALUES(?,?,?,?) "
                        "ON CONFLICT(id) DO UPDATE SET name=excluded.name, seen_at=excluded.seen_at", (user_id, name, now, now))

    def users(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM users ORDER BY added_at, rowid")]

    def backup(self, folder, keep=7):
        """Saves today's copy of the database, unless there is one, and deletes the oldest."""
        folder.mkdir(mode=0o700, exist_ok=True)
        today = folder / time.strftime("jobs-%Y-%m-%d.db")
        if today.exists():
            return
        partial = today.with_suffix(".tmp")
        partial.unlink(missing_ok=True)
        copy = sqlite3.connect(partial)
        try:
            self.db.backup(copy)
        finally:
            copy.close()
        os.replace(partial, today)
        for old in sorted(folder.glob("jobs-????-??-??.db"))[:-keep]:
            old.unlink()

    def finished_before(self, cutoff):
        return [r["id"] for r in self.db.execute("SELECT id FROM jobs WHERE finished_at < ?", (cutoff,))]

    def stats(self, since=0):
        """Counts coding jobs, and requests: a request succeeds if the last of its attempts does."""
        jobs = [self._dict(r) for r in self.db.execute("SELECT * FROM jobs WHERE kind='code' AND created_at>=?", (since,))]
        repairs = {j["parent_id"]: j for j in jobs if j["repair"]}

        def last(job):
            while job["id"] in repairs:
                job = repairs[job["id"]]
            return job

        def summarise(group):
            ended = lambda j: outcome(j, j["repair"])
            judged = [j for j in group if ended(j) in ("succeeded", "failed")]
            won = [j for j in judged if j["status"] == "succeeded"]
            seconds = [j["agent_seconds"] for j in judged if j["agent_seconds"] is not None]
            counts = {}
            for j in group:
                counts[j["status"]] = counts.get(j["status"], 0) + 1
            ends = [last(j) for j in group if not j["repair"]]
            results = {k: sum(ended(j) == k for j in ends) for k in ("succeeded", "failed", "other")}
            ends = [j for j in ends if ended(j) in ("succeeded", "failed")]
            good = [j for j in ends if j["status"] == "succeeded"]
            return {
                "requests": sum(not j["repair"] for j in group),
                "request_success_rate": round(len(good) / len(ends), 3) if ends else None,
                "request_results": results,
                "requests_repaired": sum(j["repair"] > 0 for j in good),
                "jobs": len(group), "by_status": counts,
                "success_rate": round(len(won) / len(judged), 3) if judged else None,
                "median_agent_seconds": round(statistics.median(seconds), 1) if seconds else None,
                "input_tokens": sum(j["input_tokens"] or 0 for j in group),
                "output_tokens": sum(j["output_tokens"] or 0 for j in group),
            }
        def split(name):
            groups = {}
            for j in jobs:
                groups.setdefault(name(j), []).append(j)
            return {k: summarise(groups[k]) for k in sorted(groups)}

        day = lambda j: time.strftime("%Y-%m-%d", time.localtime(self.request(j)["created_at"]))
        return {**summarise(jobs), "by_repo": split(lambda j: j["repo"]), **({"by_day": split(day)} if since else {})}
