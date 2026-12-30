"""The HTTP API. Start with: python -m dispatcher [config.toml]"""
import asyncio
import logging
import os
import secrets
import sys
import time
from contextlib import asynccontextmanager

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from . import config, results
from .engine import Engine
from .store import FINISHED, Conflict


class NewJob(BaseModel):
    repo: str | None = None
    task: str = Field(min_length=1, max_length=50_000)
    timeout_s: int | None = Field(None, ge=10)
    idempotency_key: str | None = Field(None, min_length=1, max_length=200)


def load_token(path):
    if not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(32))
    return path.read_text().strip()


def create_app(cfg):
    state = {}

    @asynccontextmanager
    async def lifespan(_):
        state["engine"] = Engine(cfg)
        state["token"] = load_token(cfg.data_dir / "token")
        await state["engine"].start()
        yield
        await state["engine"].stop()

    async def signed_in(authorization: str = Header("")):
        if not secrets.compare_digest(authorization.encode(), f"Bearer {state['token']}".encode()):
            raise HTTPException(401, "missing or wrong token")

    # The interactive docs pages are off because they would not require the token.
    app = FastAPI(title="Agent dispatcher", lifespan=lifespan, dependencies=[Depends(signed_in)],
                  docs_url=None, redoc_url=None, openapi_url=None)

    def find(job_id):
        job = state["engine"].store.get(job_id)
        if not job:
            raise HTTPException(404, "no such job")
        return job

    @app.get("/health")
    async def health():
        e = state["engine"]
        return {"ok": True, "running": len(e.tasks), "max_running": cfg.max_running,
                "waiting_reason": e.waiting_reason}

    @app.get("/repos")
    async def repos():
        return {n: {"default": n == cfg.default_repo, "test_command": r.test_command, "tests_path": r.tests_path,
                    "github": r.github, "internet": r.internet, "allowed_sites": r.allowed_sites} for n, r in cfg.repos.items()}

    @app.get("/stats")
    async def stats():
        return state["engine"].store.stats()

    @app.post("/jobs", status_code=202)
    async def submit(new: NewJob, response: Response):
        repo = new.repo or cfg.default_repo
        if repo not in cfg.repos:
            raise HTTPException(400, f"unknown repo '{repo}'; choose one of: {', '.join(cfg.repos) or '(none)'}")
        timeout = min(new.timeout_s or cfg.timeout_s, cfg.timeout_s)
        try:
            job, created = state["engine"].submit(repo, new.task, timeout, new.idempotency_key)
        except Conflict as e:
            raise HTTPException(409, str(e))
        if not created:
            response.status_code = 200
        return job

    @app.get("/jobs")
    async def jobs(status: str | None = None, limit: int = Query(50, ge=1, le=500)):
        return state["engine"].store.list(status, limit)

    @app.get("/jobs/{job_id}")
    async def job(job_id: str, wait_s: float = Query(0, ge=0, le=60)):
        """With wait_s, answers when the job finishes or the wait is over. Never stops the job."""
        deadline = time.monotonic() + wait_s
        while (j := find(job_id))["status"] not in FINISHED and time.monotonic() < deadline:
            await asyncio.sleep(0.5)
        return j

    @app.post("/jobs/{job_id}/cancel")
    async def cancel(job_id: str):
        find(job_id)
        return state["engine"].cancel(job_id)

    @app.post("/jobs/{job_id}/pr")
    async def pull_request(job_id: str):
        """Opens a missing pull request: after an error, or for work that failed the tests."""
        job = find(job_id)
        if job["pr_url"]:
            return job
        if job["status"] not in ("succeeded", "tests_failed"):
            raise HTTPException(409, f"a job that is '{job['status']}' has nothing to publish")
        await state["engine"].publish(job, passed=job["status"] == "succeeded")
        return find(job_id)

    @app.get("/jobs/{job_id}/progress")
    async def progress(job_id: str):
        path = state["engine"].folder(find(job_id)) / "out/events.jsonl"
        return results.parse_events(results.read_untrusted(path, 20_000_000))

    @app.get("/jobs/{job_id}/sites")
    async def sites(job_id: str):
        """Websites the job used or tried, while it runs and afterwards."""
        live = cfg.internet_dir / "log" / f"{find(job_id)['id']}.jsonl"
        path = live if live.exists() else state["engine"].folder(find(job_id)) / "sites.jsonl"
        return results.parse_sites(results.read_untrusted(path, 2_000_000))

    @app.get("/jobs/{job_id}/diff", response_class=PlainTextResponse)
    async def diff(job_id: str):
        path = state["engine"].folder(find(job_id)) / "changes.patch"
        return results.read_untrusted(path, 5_000_000).decode(errors="replace")

    @app.get("/jobs/{job_id}/log", response_class=PlainTextResponse)
    async def log(job_id: str):
        folder = state["engine"].folder(find(job_id))
        agent = results.read_untrusted(folder / "out/agent.log", 100_000, tail=True).decode(errors="replace")
        tests = results.read_untrusted(folder / "tests.log", 100_000, tail=True).decode(errors="replace")
        setup = results.read_untrusted(folder / "out/setup.log", 100_000, tail=True).decode(errors="replace")
        return f"== setup ==\n{setup}\n== agent errors ==\n{agent}\n== test output ==\n{tests}"

    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = config.load(sys.argv[1] if len(sys.argv) > 1 else "config.toml")
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, access_log=False,
                timeout_graceful_shutdown=3)
