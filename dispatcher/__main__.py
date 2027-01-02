"""The HTTP API. Start with: python -m dispatcher [config.toml]"""
import asyncio
import logging
import os
import secrets
import socket
import sys
import time
from contextlib import asynccontextmanager

import uvicorn
from fastapi import APIRouter, Body, Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import admin, chat, config, results, users
from .engine import Engine, NotAllowed
from .review import CHOICE, Problem, find_link
from .split import find as find_repo
from .store import FINISHED, Conflict


class NewJob(BaseModel):
    repo: str | None = None
    task: str = Field(min_length=1, max_length=50_000)
    timeout_s: int | None = Field(None, ge=10)
    idempotency_key: str | None = Field(None, min_length=1, max_length=200)
    parent_id: str | None = None
    plan: bool = False  # only write a plan


class NewReview(BaseModel):
    target: str = Field(min_length=1, max_length=500)  # a job id or a pull request link


class Choice(BaseModel):
    findings: str = Field(pattern=f"^({CHOICE})$")


class Reply(BaseModel):
    text: str = Field(min_length=1, max_length=50_000, pattern=r"\S")


class Login(BaseModel):
    token: str = Field(max_length=500)


def load_token(path):
    if not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(32))
    return path.read_text().strip()


def create_app(cfg, make_engine=Engine, make_admin=admin.Admin):
    state = {}

    @asynccontextmanager
    async def lifespan(_):
        state["engine"] = make_engine(cfg)
        state["token"] = load_token(cfg.data_dir / "token")
        # The chat app gets its own key, which only works for /v1.
        state["chat_key"] = load_token(cfg.data_dir / "chat-key") if cfg.chat_host else secrets.token_hex(32)
        state["users"] = users.Users(cfg, state["engine"].store, load_token(cfg.data_dir / "user-key") if cfg.chat_users else "")
        state["admin"] = make_admin(cfg, state["engine"], state["token"])
        await state["engine"].start()
        yield
        await state["engine"].stop()

    async def signed_in(request: Request, response: Response, authorization: str = Header("")):
        path = request.scope["path"]
        for_chat = path.startswith("/v1/")
        came_in_on = (request.scope.get("server") or ("", 0))[1]
        if cfg.chat_host and came_in_on == cfg.chat_port and not for_chat:
            raise HTTPException(404)
        if path == "/admin" or path.startswith("/admin/"):
            return state["admin"].check(request, response)
        key = state["chat_key"] if for_chat else state["token"]
        if not secrets.compare_digest(authorization.encode(), f"Bearer {key}".encode()):
            raise HTTPException(401, "missing or wrong token")

    # The interactive docs pages are off because they would not require the token.
    app = FastAPI(title="Agent dispatcher", lifespan=lifespan, dependencies=[Depends(signed_in)],
                  docs_url=None, redoc_url=None, openapi_url=None)
    api = APIRouter()

    @app.exception_handler(NotAllowed)
    async def not_allowed(_, e):
        return JSONResponse({"detail": str(e)}, 409)

    def find(job_id):
        job = state["engine"].store.get(job_id)
        if not job:
            raise HTTPException(404, "no such job")
        return job

    def own(job):
        """For what would act on GitHub, or go on with the work. That of other users needs their account, so only they can do it."""
        if job["owner"]:
            raise HTTPException(409, "this job belongs to another user. You can look at it and stop it, but only they can go on with it")
        return job

    @api.get("/health")
    async def health():
        e = state["engine"]
        return {"ok": True, "running": len(e.tasks), "max_running": cfg.max_running,
                "waiting_reason": e.waiting_reason, "paused": e.paused}

    @api.post("/pause")
    async def pause():
        """No new jobs start until /resume. Running ones continue."""
        state["engine"].pause(True)
        return await health()

    @api.post("/resume")
    async def resume():
        state["engine"].pause(False)
        return await health()

    @api.get("/repos")
    async def repos():
        await state["engine"].find_repos()
        return {n: {"default": n == cfg.default_repo, "test_command": r.test_command, "tests_path": r.tests_path,
                    "github": r.github, "internet": r.internet, "allowed_sites": r.allowed_sites, "review": r.review, "ask_first": r.ask_first} for n, r in cfg.repos.items()}

    @api.get("/stats")
    async def stats():
        return state["engine"].store.stats()

    @api.post("/jobs", status_code=202)
    async def submit(new: NewJob, response: Response):
        parent = own(find(new.parent_id)) if new.parent_id else None
        repo = new.repo or (parent["repo"] if parent else cfg.default_repo)
        if not find_repo(cfg.repos, repo):
            await state["engine"].find_repos()
        repo = find_repo(cfg.repos, repo) or repo  # also by owner/name, or only name
        if repo not in cfg.repos:
            raise HTTPException(400, f"unknown repo '{repo}'; choose one of: {', '.join(cfg.repos) or '(none)'}")
        if parent and parent["kind"] == "review":
            raise HTTPException(400, "a review cannot be continued; use /jobs/ID/fix, or continue the coding job")
        repeated = new.idempotency_key and state["engine"].store.by_key(new.idempotency_key)
        if parent and not repeated:
            if parent["repo"] != repo:
                raise HTTPException(400, f"job {parent['id']} is in another repo: '{parent['repo']}'")
            if busy := state["engine"].working_on(parent["thread_id"]):
                raise HTTPException(409, f"job {busy['id']} has not finished yet")
        timeout = min(new.timeout_s or cfg.timeout_s, cfg.timeout_s)
        try:
            job, created = state["engine"].submit(repo, new.task, timeout, new.idempotency_key, new.parent_id,
                                                    "plan" if new.plan else "code")
        except Conflict as e:
            raise HTTPException(409, str(e))
        if not created:
            response.status_code = 200
        return job

    @api.get("/jobs")
    async def jobs(status: str | None = None, limit: int = Query(50, ge=1, le=500)):
        return state["engine"].store.list(status, limit)

    @api.get("/jobs/{job_id}")
    async def job(job_id: str, wait_s: float = Query(0, ge=0, le=60)):
        """With wait_s, answers when the job finishes or the wait is over. Never stops the job."""
        deadline = time.monotonic() + wait_s
        while (j := find(job_id))["status"] not in FINISHED and time.monotonic() < deadline:
            await asyncio.sleep(0.5)
        following = state["engine"].store.repaired_by(j)
        review = state["engine"].store.reviewed_by(j)
        return {**j, "repaired_by": following and following["id"], "reviewed_by": review and review["id"]}

    @api.post("/reviews", status_code=202)
    async def review(new: NewReview):
        """Reviews a pull request. By link, the result is only shown; for a job's own, it is also posted."""
        reviews = state["engine"].reviews
        try:
            if job := state["engine"].store.get(new.target):
                return reviews.again(own(job))
            if not (link := find_link(new.target)):
                raise HTTPException(400, "give a job id, or a link like https://github.com/owner/name/pull/1")
            return reviews.start(*link, f"Review {new.target}", False)
        except Problem as e:
            raise HTTPException(409, str(e))

    @api.post("/jobs/{job_id}/post")
    async def post_review(job_id: str):
        reviews = state["engine"].reviews
        try:
            job = reviews.finished(own(find(job_id)))
            await reviews.post(job)
        except Problem as e:
            raise HTTPException(409, str(e))
        return find(job["id"])

    @api.post("/jobs/{job_id}/fix", status_code=202)
    async def fix(job_id: str, choice: Choice, request: Request):
        """Asks the coding agent to fix findings: "all", a severity, or numbers such as "1 3"."""
        try:
            job = state["engine"].reviews.fix(own(find(job_id)), choice.findings)
        except Problem as e:
            raise HTTPException(409, str(e))
        if request.scope["path"].startswith("/admin/"):
            state["engine"].store.update(job["id"], via="page")
        return job

    @api.post("/jobs/{job_id}/cancel")
    async def cancel(job_id: str):
        find(job_id)
        return state["engine"].cancel(job_id)

    @api.post("/jobs/{job_id}/pr")
    async def pull_request(job_id: str):
        """Opens a missing pull request: after an error, or for work that failed the tests."""
        job = own(find(job_id))
        if job["pr_url"]:
            return job
        if job["kind"] != "code" or job["status"] not in ("succeeded", "tests_failed"):
            raise HTTPException(409, f"a job that is '{job['status']}' has nothing to publish")
        if busy := state["engine"].working_on(job["thread_id"]):
            raise HTTPException(409, f"job {busy['id']} is still working on this")
        await state["engine"].publish(job, passed=job["status"] == "succeeded")
        return find(job_id)

    @app.get("/v1/models")
    async def models():
        return {"object": "list", "data": [
            {"id": chat.MODEL, "object": "model", "created": 0, "owned_by": "agent-sandbox"}]}

    @app.post("/v1/chat/completions")
    async def completions(request: Request, body: dict = Body()):
        try:
            user = state["users"].signed_in(request.headers.get(users.HEADER))
        except users.Unsigned as e:
            raise HTTPException(401, f"Nothing was started: {e}")
        messages = [m for m in body.get("messages") or [] if isinstance(m, dict)]
        if not body.get("stream"):
            return chat.as_message(chat.background_reply(chat.text_of(messages[-1]) if messages else ""))
        pieces = chat.Chat(cfg, state["engine"], user).reply(messages)
        return StreamingResponse(chat.as_stream(pieces), media_type="text/event-stream")

    @api.get("/jobs/{job_id}/progress")
    async def progress(job_id: str):
        path = state["engine"].folder(find(job_id)) / "out/events.jsonl"
        return results.parse_events(results.read_untrusted(path, 20_000_000))

    @api.get("/jobs/{job_id}/sites")
    async def sites(job_id: str):
        """Websites the job used or tried, while it runs and afterwards."""
        live = cfg.internet_dir / "log" / f"{find(job_id)['id']}.jsonl"
        path = live if live.exists() else state["engine"].folder(find(job_id)) / "sites.jsonl"
        return results.parse_sites(results.read_untrusted(path, 2_000_000))

    @api.get("/jobs/{job_id}/diff", response_class=PlainTextResponse)
    async def diff(job_id: str):
        path = state["engine"].folder(find(job_id)) / "changes.patch"
        return results.read_untrusted(path, 5_000_000).decode(errors="replace")

    @api.get("/jobs/{job_id}/log", response_class=PlainTextResponse)
    async def log(job_id: str):
        folder = state["engine"].folder(find(job_id))
        agent = results.read_untrusted(folder / "out/agent.log", 100_000, tail=True).decode(errors="replace")
        tests = results.read_untrusted(folder / "tests.log", 100_000, tail=True).decode(errors="replace")
        setup = results.read_untrusted(folder / "out/setup.log", 100_000, tail=True).decode(errors="replace")
        return f"== setup ==\n{setup}\n== agent errors ==\n{agent}\n== test output ==\n{tests}"

    # ---- for the admin page ----

    @api.get("/overview")
    async def overview():
        return {**await health(), **await state["admin"].overview()}

    @api.get("/threads/{job_id}")
    async def thread(job_id: str):
        """The whole conversation that a job belongs to, and what you can do with it."""
        return state["admin"].thread(find(job_id))

    @api.post("/jobs/{job_id}/reply", status_code=202)
    async def reply(job_id: str, new: Reply):
        """Goes on with a conversation, as a message in the chat would: "go" has a plan built."""
        current = state["admin"].current(own(find(job_id)))
        if not current:
            raise HTTPException(409, "there is no coding job to go on with")
        if busy := state["engine"].working_on(current["thread_id"]):
            raise HTTPException(409, f"job {busy['id']} has not finished yet")
        if current["repo"] not in cfg.repos:
            raise HTTPException(409, f"the repo '{current['repo']}' is no longer in the config")
        kind, task = chat.as_request(current, new.text.strip())
        return state["engine"].submit(current["repo"], task, cfg.timeout_s, None, current["id"], kind, via="page")[0]

    @api.post("/jobs/{job_id}/dismiss")
    async def dismiss(job_id: str):
        """Takes a conversation off the list of what needs you, until something new happens in it."""
        last = state["engine"].store.thread(find(job_id)["thread_id"])[-1]
        state["engine"].store.update(last["id"], dismissed=1)
        return find(last["id"])

    @app.get("/admin")
    async def page():
        return admin.file("admin.html")

    @app.get("/admin/{name}.{kind}")
    async def page_file(name: str, kind: str):
        return admin.file(f"{name}.{kind}")

    @app.post("/admin/login")
    async def login(given: Login, response: Response):
        state["admin"].login(given.token.strip(), response)
        return {"ok": True}

    @app.post("/admin/logout")
    async def logout(response: Response):
        state["admin"].logout(response)
        return {"ok": True}

    app.include_router(api)
    # The same again for the page, which signs in with a cookie. The cookie is good for nothing else.
    app.include_router(api, prefix="/admin/api")
    return app


def listen(host, port):
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    # Docker's address may not exist yet when this starts at boot.
    s.setsockopt(socket.IPPROTO_IP, 15, 1)  # IP_FREEBIND
    try:
        s.bind((host, port))
    except OSError as e:
        raise SystemExit(f"cannot use {host}:{port}: {e.strerror}. Is another dispatcher running?") from None
    return s


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = config.load(sys.argv[1] if len(sys.argv) > 1 else "config.toml")
    listeners = [listen(settings.host, settings.port)]
    if settings.chat_host:
        listeners.append(listen(settings.chat_host, settings.chat_port))
    server = uvicorn.Server(uvicorn.Config(create_app(settings), access_log=False, timeout_graceful_shutdown=3))
    asyncio.run(server.serve(sockets=listeners))
