"""The job queue: one SQLite table, so jobs survive restarts.

Jobs can be linked. A follow-up names the job before it (parent_id), and all jobs that
grew out of the same first job share its id as their thread_id.
"""
import json
import re
import sqlite3
import statistics
import time
import uuid

ACTIVE = ("running", "verifying", "publishing")
FINISHED = ("succeeded", "tests_failed", "no_changes", "failed", "timed_out", "stuck", "cancelled")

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
"""

# Columns added since the first version, for databases that already exist.
ADDED = {
    "pr_url": "TEXT", "pr_error": "TEXT", "pr_number": "INTEGER",
    "parent_id": "TEXT", "thread_id": "TEXT",
    "kind": "TEXT NOT NULL DEFAULT 'code'",  # one of KINDS
    "base_commit": "TEXT",                   # the original code, which results are checked against
    "pr_branch": "TEXT",                     # set if this job adds to a pull request that was already open
}
KINDS = ("code", "plan", "review")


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

    @staticmethod
    def _dict(row):
        if row is None:
            return None
        job = dict(row)
        job["warnings"] = json.loads(job["warnings"])
        job["cancel_requested"] = bool(job["cancel_requested"])
        return job

    def add(self, repo, task, timeout_s, key=None, parent_id=None, kind="code"):
        """Returns (job, created). A repeated key returns the first job instead."""
        if kind not in KINDS:
            raise ValueError(f"unknown kind of job: {kind}")
        if key:
            if old := self.by_key(key):
                if tuple(old[k] for k in ("repo", "task", "timeout_s", "parent_id", "kind")) != (
                        repo, task, timeout_s, parent_id, kind):
                    raise Conflict("this idempotency key was already used for a different job")
                return old, False
        parent = self.get(parent_id) if parent_id else None
        if parent_id and not parent:
            raise ValueError(f"no such job: {parent_id}")
        job_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        self.db.execute(
            "INSERT INTO jobs(id,repo,task,timeout_s,idempotency_key,status,created_at,parent_id,thread_id,kind) "
            "VALUES(?,?,?,?,?,'queued',?,?,?,?)",
            (job_id, repo, task, timeout_s, key, time.time(), parent_id, parent["thread_id"] if parent else job_id, kind))
        return self.get(job_id), True

    def get(self, job_id):
        return self._dict(self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())

    def by_key(self, key):
        return self._dict(self.db.execute("SELECT * FROM jobs WHERE idempotency_key=?", (key,)).fetchone())

    def list(self, status=None, limit=50):
        where, args = ("WHERE status=?", [status]) if status else ("", [])
        rows = self.db.execute(f"SELECT * FROM jobs {where} ORDER BY created_at DESC LIMIT ?", (*args, limit))
        return [self._dict(r) for r in rows]

    def thread(self, thread_id):
        """All jobs that grew out of the same first job, oldest first."""
        rows = self.db.execute("SELECT * FROM jobs WHERE thread_id=? ORDER BY created_at, rowid", (thread_id,))
        return [self._dict(r) for r in rows]

    def next_queued(self):
        return self._dict(self.db.execute(
            "SELECT * FROM jobs WHERE status='queued' ORDER BY created_at, rowid LIMIT 1").fetchone())

    def active(self):
        return [self._dict(r) for r in self.db.execute("SELECT * FROM jobs WHERE status IN (?,?,?)", ACTIVE)]

    def update(self, job_id, **values):
        if "warnings" in values:
            values["warnings"] = json.dumps(values["warnings"])
        columns = ",".join(f"{k}=?" for k in values)
        self.db.execute(f"UPDATE jobs SET {columns} WHERE id=?", (*values.values(), job_id))

    def finished_before(self, cutoff):
        return [r["id"] for r in self.db.execute("SELECT id FROM jobs WHERE finished_at < ?", (cutoff,))]

    def stats(self):
        jobs = [self._dict(r) for r in self.db.execute("SELECT * FROM jobs")]

        def summarise(group):
            # Cancelled jobs say nothing about the agent, so they are left out of the rate.
            judged = [j for j in group if j["status"] in FINISHED and j["status"] != "cancelled"]
            won = [j for j in judged if j["status"] == "succeeded"]
            seconds = [j["agent_seconds"] for j in judged if j["agent_seconds"] is not None]
            counts = {}
            for j in group:
                counts[j["status"]] = counts.get(j["status"], 0) + 1
            return {
                "jobs": len(group), "by_status": counts,
                "success_rate": round(len(won) / len(judged), 3) if judged else None,
                "median_agent_seconds": round(statistics.median(seconds), 1) if seconds else None,
                "input_tokens": sum(j["input_tokens"] or 0 for j in group),
                "output_tokens": sum(j["output_tokens"] or 0 for j in group),
            }
        repos = sorted({j["repo"] for j in jobs})
        return {**summarise(jobs), "by_repo": {r: summarise([j for j in jobs if j["repo"] == r]) for r in repos}}
