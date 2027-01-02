"""The admin page: who may use it, and what it shows.

The page itself is in static/. It can start and stop work, so text from an agent must never run in it: the page shows all
of it as text, and POLICY makes the browser refuse any code that is not ours.
"""
import asyncio
import hashlib
import hmac
import time
import urllib.request
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import HTTPException
from fastapi.responses import FileResponse

from . import github, results, review
from .engine import free_memory_gb
from .store import FINISHED

STATIC = Path(__file__).with_name("static")
FILES = {"admin.html": "text/html", "admin.js": "text/javascript", "admin.css": "text/css", "icon.svg": "image/svg+xml"}
POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; "
          "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
SAFE = {"Content-Security-Policy": POLICY, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
        "Cache-Control": "no-store"}
SIGNED_IN_S = 30 * 86400
WARN_DAYS = 14           # before the GitHub token expires
SHOWN = 100              # conversations
LOOK_S, TOKEN_LOOK_S = 5, 3600  # how long to keep what we found out about the proxies and the model, and the token
TROUBLE = {"failed": "failed", "timed_out": "ran out of time", "stuck": "got stuck"}


def file(name):
    if name not in FILES:
        raise HTTPException(404)
    return FileResponse(STATIC / name, media_type=FILES[name], headers=SAFE)


class Admin:
    def __init__(self, cfg, engine, token):
        self.c, self.engine, self.store, self.token = cfg, engine, engine.store, token
        # Browsers send cookies to every port of a computer, so other programs here may see it. That is why it is not the
        # token, and why two dispatchers use different names.
        self.cookie = f"agent-admin-{cfg.port}"
        self.found, self.looked, self.looking = {}, -1e9, asyncio.Lock()
        self.token_state, self.token_looked = None, -1e9

    # ---- signing in ----

    def _sign(self, until):
        return f"{until}." + hmac.new(self.token.encode(), f"admin page until {until}".encode(), hashlib.sha256).hexdigest()

    def login(self, token, response):
        if not hmac.compare_digest(token.encode(), self.token.encode()):
            raise HTTPException(401, "That is not the token.")
        response.set_cookie(self.cookie, self._sign(int(time.time()) + SIGNED_IN_S), max_age=SIGNED_IN_S, path="/admin",
                            httponly=True, samesite="strict")

    def logout(self, response):
        response.delete_cookie(self.cookie, path="/admin", httponly=True, samesite="strict")

    def check(self, request, response):
        """Lets a request for the page or its data through, or raises an error."""
        for name, value in SAFE.items():
            response.headers[name] = value
        if request.method not in ("GET", "HEAD"):  # so that no other website, or program on another port, can press a button
            origin = urlsplit(request.headers.get("origin") or "")
            if origin.scheme not in ("http", "https") or origin.netloc != request.headers.get("host"):
                raise HTTPException(403, "this request did not come from the admin page")
        if not request.scope["path"].startswith("/admin/api/"):
            return  # the empty page and signing in
        given = request.cookies.get(self.cookie, "")
        until = given.partition(".")[0]
        if not (until.isascii() and until.isdigit() and len(until) < 12
                and hmac.compare_digest(given.encode(), self._sign(until).encode()) and int(until) > time.time()):
            raise HTTPException(401, "please sign in")

    # ---- what is going on ----

    async def _around(self):
        """The proxies, the model server and the GitHub token."""
        names = [self.c.proxy, self.c.package_proxy]
        if any(r.internet != "packages" for r in self.c.repos.values()):
            names.append(self.c.internet_proxy)
        _, out = await self.engine._docker("inspect", "-f", "{{.Name}} {{.State.Running}}", *names)
        up = {line.split()[0].lstrip("/") for line in out.decode(errors="replace").splitlines() if line.endswith(" true")}

        def ask():
            counts = {}
            with urllib.request.urlopen(f"{self.c.model_url.split('/v1/')[0]}/metrics", timeout=3) as r:
                for line in r.read(2_000_000).decode(errors="replace").splitlines():
                    for name in ("running", "waiting"):
                        if line.startswith(f"vllm:num_requests_{name}{{"):
                            counts[name] = counts.get(name, 0) + int(float(line.rsplit(" ", 1)[1]))
            return counts
        try:
            model = await asyncio.to_thread(ask)
        except Exception:
            model = None
        if time.monotonic() - self.token_looked > TOKEN_LOOK_S and any(r.github for r in self.c.repos.values()):
            self.token_state, self.token_looked = await asyncio.to_thread(self._token), time.monotonic()
        return {"proxies": {n: n in up for n in names}, "model": model, "github_token": self.token_state}

    def _token(self):
        """When the GitHub token expires. GitHub says so with every answer, and this request does not count for its limits."""
        try:
            if not self.engine.github.token():
                return {"problem": "there is no GitHub token (run ./agentctl github-token)"}
        except github.GitHubError as e:
            return {"problem": str(e)}
        try:
            self.engine.github.request("GET", "/rate_limit")
            expires = self.engine.github.expires
            days = (date.fromisoformat(expires) - date.today()).days if expires else None
            return {"expires": expires or None, "days": days, "warn": days is not None and days <= WARN_DAYS}
        except github.GitHubError as e:  # if GitHub is down, that says nothing about the token
            return {"problem": "the token is no longer accepted (run ./agentctl github-token)"} if e.code == 401 else None
        except ValueError:
            return None

    async def overview(self):
        async with self.looking:  # several open pages ask only once
            if time.monotonic() - self.looked > LOOK_S:
                self.found, self.looked = await self._around(), time.monotonic()
        threads = self.store.threads(SHOWN)
        rows = [self._row(jobs) for jobs in threads]
        return {**self.found, "free_memory_gb": round(free_memory_gb(), 1),
                "default_repo": self.c.default_repo, "repos": list(self.c.repos),
                "working": [self._working(j, jobs) for jobs in threads for j in jobs if j["status"] not in FINISHED],
                "threads": rows, "stats": self.store.stats(time.time() - 30 * 86400)}

    def _name(self, jobs):
        """What a conversation is called: as its pull request, or else what you first asked for."""
        named = next((j for j in jobs if j["title"]), jobs[0])
        return github.heading(named) or named["id"]

    def _user(self, job):
        """Whose job it is, or "" for yours."""
        return job["owner"] and next((u["name"] for u in self.store.users() if u["id"] == job["owner"]), "") or job["owner"]

    def _working(self, job, jobs):
        doing = None
        if job["status"] == "running":
            raw = results.read_untrusted(self.engine.folder(job) / "out/events.jsonl", 100_000, tail=True)
            doing = (results.parse_events(raw)["progress"] or [None])[-1]
        elif job["status"] == "queued":
            doing = self.engine.waiting_reason
        return {**{k: job[k] for k in ("id", "thread_id", "repo", "kind", "status", "created_at", "started_at", "repair",
                                       "pr_number", "cancel_requested")}, "name": self._name(jobs), "user": self._user(job), "doing": doing and doing[:300]}

    def _row(self, jobs):
        main = self.current(jobs[-1], jobs) or jobs[-1]
        return {**{k: main[k] for k in ("id", "thread_id", "repo", "kind", "status", "agent_seconds", "files_changed",
                                        "lines_added", "lines_removed", "pr_url", "pr_number")},
                "created_at": jobs[-1]["created_at"], "name": self._name(jobs), "user": self._user(main), "needs": self._needs(main, jobs),
                "busy": any(j["status"] not in FINISHED for j in jobs)}

    def _needs(self, main, jobs):
        """Why a conversation waits for you, or None."""
        last = jobs[-1]
        if last["owner"] or last["dismissed"] or any(j["status"] not in FINISHED for j in jobs):
            return None
        if last["kind"] == "review" and last["id"] != main["id"] or main["kind"] == "review":
            if last["pr_error"]:
                return "the review was not posted"
            if last["status"] in TROUBLE:
                return f"the review {TROUBLE[last['status']]}"
            if last["findings"] and last["findings"]["items"]:
                return f"the review found {review.count(last['findings']['items'])}"
        if main["kind"] == "review":
            return None
        if main["status"] == "needs_input":
            return "asked you a question"
        if main["kind"] == "plan" and main["status"] == "succeeded":
            return "the plan is ready"
        if main["pr_url"]:
            return None
        if main["pr_error"]:
            return "could not reach the pull request"
        if main["status"] == "tests_failed" or main["repair"] and main["status"] == "no_changes":
            return "the tests failed" + (f" after {main['repair'] + 1} attempts" if main["repair"] else "")
        return TROUBLE.get(main["status"])

    # ---- one conversation ----

    def current(self, job, jobs=None):
        """The newest job that you can go on with in a job's conversation, or None."""
        return next((j for j in reversed(jobs or self.store.thread(job["thread_id"])) if j["kind"] in ("code", "plan")), None)

    def thread(self, job):
        jobs = self.store.thread(job["thread_id"])
        main, seen = self.current(job, jobs), self.engine.reviews.latest(jobs[-1])
        repo = self.c.repos.get(main["repo"]) if main and not main["owner"] else None
        busy, reviewing = self.engine.working_on(job["thread_id"]), self.engine.reviews.running(job)
        findings = seen and seen["finished_at"] and seen["findings"]
        can = {
            "reply": bool(repo and not busy),
            "go": bool(repo and not busy and (main["status"] == "needs_input" or main["kind"] == "plan")),
            "pr": bool(repo and repo.github and not busy and main["kind"] == "code" and not main["pr_url"]
                       and main["status"] in ("succeeded", "tests_failed")),
            "review": bool(not jobs[0]["owner"] and not busy and not reviewing and any(j["pr_url"] for j in jobs)
                           and (main is None or repo and repo.github and repo.review != "off")),
            "fix": bool(findings and findings["items"] and repo and not busy),
            "post": bool(findings and not seen["owner"] and not seen["review_url"] and self.engine.reviews.may_post(seen["pr_repo"], "")),
        }
        row = self._row(jobs)
        return {"name": row["name"], "user": row["user"], "needs": row["needs"], "can": can, "main": main and main["id"], "review": seen and seen["id"],
                "again": {"repo": main["repo"], "task": self.store.asked(main), "plan": main["kind"] == "plan"} if repo else None,
                "jobs": [{k: v for k, v in j.items() if k != "idempotency_key"} for j in jobs]}
