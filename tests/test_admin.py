"""The admin page: who gets in, what it shows and what its buttons do."""
import http.client
import json
import re
import time
from pathlib import Path

import pytest

from test_chat import request as chat_request
from test_chat import say
from test_chat import server as chat  # noqa: F401 (a fixture)
from test_dispatcher import limits, server  # noqa: F401 (server is a fixture)
from test_github import hub  # noqa: F401 (a fixture)

from dispatcher import admin
from dispatcher.store import Store

STATIC = Path(admin.__file__).with_name("static")


class Page:
    """What a browser does: it keeps the cookie and says where a request comes from."""

    def __init__(self, server, sign_in=True):
        self.server, self.cookie, self.home = server, "", f"http://127.0.0.1:{server.port}"
        if sign_in:
            assert self.send("/admin/login", {"token": server.token})[0] == 200

    def send(self, path, body=None, **headers):
        """Returns (status, body, headers)."""
        c = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=30)
        headers = {"Cookie": self.cookie, "Content-Type": "application/json", **({"Origin": self.home} if body is not None else {}), **headers}
        c.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), {k: v for k, v in headers.items() if v})
        r = c.getresponse()
        raw = r.read().decode()
        if r.headers.get("set-cookie"):
            self.set_cookie = r.headers["set-cookie"]
            self.cookie = self.set_cookie.split(";")[0]
        return r.status, json.loads(raw) if r.headers.get_content_type() == "application/json" else raw, r.headers

    def get(self, path):
        code, body, _ = self.send("/admin/api" + path)
        assert code == 200, body
        return body

    def post(self, path, body=None, code=None):
        got, answer, _ = self.send("/admin/api" + path, body or {})
        assert got == code if code else got in (200, 202), answer
        return answer

    def row(self, job_id):
        return next(t for t in self.get("/overview")["threads"] if t["id"] == job_id)


def test_only_you_get_in(server):
    page = Page(server, sign_in=False)
    for path in ("/admin", "/admin/admin.js", "/admin/admin.css", "/admin/icon.svg"):
        code, text, headers = page.send(path)
        assert code == 200 and server.token not in text
        assert "default-src 'none'" in headers["content-security-policy"] and "unsafe" not in headers["content-security-policy"]
    for path in ("/admin/api/overview", "/admin/api/jobs", "/admin/api/health", "/jobs"):
        assert page.send(path)[0] == 401
    for path in ("/admin/config.toml", "/admin/..%2fadmin.py", "/admin/../../config.toml"):
        assert page.send(path)[0] in (401, 404)
    assert page.send("/admin/login", {"token": "wrong"})[0] == 401 and not page.cookie
    assert page.send("/admin/login", {"token": server.token})[0] == 200
    assert "HttpOnly" in page.set_cookie and "SameSite=strict" in page.set_cookie and "Path=/admin" in page.set_cookie
    assert server.token not in page.set_cookie, "other programs on this computer may see cookies"
    assert page.get("/overview")["ok"]
    assert page.send("/jobs")[0] == 401, "the cookie is only for the page"
    good = page.cookie
    name, value = good.split("=")
    until, mark = value.split(".")
    for bad in ("", "x", f"{int(until) + 1}.{mark}", f"{until}.", f"1.{mark}", f"{'9' * 5000}.{mark}", f"²{until}.{mark}".encode().decode("latin-1")):
        page.cookie = f"{name}={bad}"
        assert page.send("/admin/api/overview")[0] == 401, bad
    page.cookie = good
    server.stop()
    server.start()
    assert page.get("/overview")["ok"], "a restart does not sign you out"
    page.send("/admin/logout", {})
    assert page.send("/admin/api/overview")[0] == 401


def test_an_old_sign_in_ends():
    a = object.__new__(admin.Admin)
    a.token = "t"
    from types import SimpleNamespace as N
    a.cookie = "c"
    ask = lambda until: a.check(N(method="GET", scope={"path": "/admin/api/jobs"}, cookies={"c": a._sign(until)}), N(headers={}))
    ask(int(time.time()) + 60)
    with pytest.raises(admin.HTTPException):
        ask(int(time.time()) - 1)


def test_other_websites_cannot_press_a_button(server):
    page = Page(server)
    for origin in ("https://evil.example", "http://127.0.0.1:3000", "null", "", f"ftp://127.0.0.1:{server.port}"):
        for path in ("/admin/api/pause", "/admin/login", "/admin/api/jobs"):
            assert page.send(path, {"task": "good", "token": server.token}, Origin=origin)[0] == 403, (origin, path)
    assert not page.get("/health")["paused"] and page.get("/jobs") == []


def test_the_chat_address_does_not_serve_it(chat):  # noqa: F811
    for path in ("/admin", "/admin/admin.js", "/admin/api/overview"):
        for key in (chat.key, chat.token):
            with pytest.raises(Exception, match="404"):
                chat_request(chat, path, key=key)


def test_what_needs_you(server):
    page = Page(server)
    ids = {t: server.submit(t, **more) for t, more in {"ask me": {}, "lie": {}, "good": {}, "nothing": {}, "plan it": {"plan": True}, "crash": {}}.items()}
    for job in ids.values():
        server.wait(job)
    needs = {t: page.row(i)["needs"] for t, i in ids.items()}
    assert needs == {"ask me": "asked you a question", "lie": "the tests failed", "good": None, "nothing": None, "plan it": "the plan is ready", "crash": "failed"}
    page.post(f"/jobs/{ids['lie']}/dismiss")
    page.post(f"/jobs/{ids['lie']}/dismiss")
    assert page.row(ids["lie"])["needs"] is None
    # It comes back when something new happens.
    again = page.post(f"/jobs/{ids['lie']}/reply", {"text": "crash"})
    server.wait(again["id"])
    assert page.row(again["id"])["needs"] == "failed"
    o = page.get("/overview")
    assert o["proxies"].keys() == {"agent-llm-proxy", "agent-package-proxy"} and o["free_memory_gb"] > 0 and o["github_token"] is None
    [day] = o["stats"]["by_day"].values()
    assert day["request_results"] == {"succeeded": 1, "failed": 3, "other": 2} and "by_day" not in server.call("/stats")


def test_answers_plans_and_going_on(server):
    page = Page(server)
    asked = server.wait(server.submit("ask me"))
    seen = page.get(f"/threads/{asked['id']}")
    assert seen["can"] == {"reply": True, "go": True, "pr": False, "review": False, "fix": False, "post": False}
    done = server.wait(page.post(f"/jobs/{asked['id']}/reply", {"text": "answer 1"})["id"])
    assert (done["status"], done["parent_id"]) == ("succeeded", asked["id"])
    plan = server.wait(server.submit("plan it", plan=True))
    changed = server.wait(page.post(f"/jobs/{plan['id']}/reply", {"text": "plan it smaller"})["id"])
    assert changed["kind"] == "plan", "a reply to a plan changes the plan"
    built = server.wait(page.post(f"/jobs/{plan['id']}/reply", {"text": "go"})["id"])
    assert (built["kind"], built["status"], built["parent_id"]) == ("code", "succeeded", changed["id"]), "it goes on from the newest"
    seen = page.get(f"/threads/{plan['id']}")
    assert [j["kind"] for j in seen["jobs"]] == ["plan", "plan", "code"] and not seen["can"]["go"]
    assert seen["again"] == {"repo": "demo", "task": f"plan it\n\nplan it smaller\n\n{built['task']}", "plan": False}


def test_every_button_twice(server):
    page = Page(server)
    new = {"repo": "demo", "task": "busy", "idempotency_key": "k"}
    job = page.post("/jobs", new)
    assert page.post("/jobs", new)["id"] == job["id"]
    page.post(f"/jobs/{job['id']}/reply", {"text": "more"}, code=409)
    assert [j["id"] for j in page.get("/overview")["working"]] == [job["id"]]
    server.until(job["id"], "running")
    assert not any(page.get(f"/threads/{job['id']}")["can"].values())
    for path in ("/pause", "/pause", f"/jobs/{job['id']}/cancel", f"/jobs/{job['id']}/cancel"):
        page.post(path)
    assert server.wait(job["id"])["status"] == "cancelled" and page.get("/health")["paused"]
    page.post(f"/jobs/{job['id']}/cancel")
    first = page.post(f"/jobs/{job['id']}/reply", {"text": "good"})
    page.post(f"/jobs/{job['id']}/reply", {"text": "good"}, code=409)
    page.post("/resume"), page.post("/resume")
    assert server.wait(first["id"])["status"] == "succeeded"
    page.post(f"/jobs/{job['id']}/reply", {"text": "  "}, code=422)
    page.post("/jobs/nope/reply", {"text": "x"}, code=404)


def test_the_chat_follows_what_you_did_on_the_page(chat):  # noqa: F811
    asked = chat.wait(chat.submit("ask me"))
    answer = say(chat, f"status {asked['id']}")
    done = chat.wait(Page(chat).post(f"/jobs/{asked['id']}/reply", {"text": "answer 1"})["id"])
    history = [{"role": "user", "content": "ask me"}, {"role": "assistant", "content": answer}]
    assert f"Job `{done['id']}`" in say(chat, "status", history)
    say(chat, "more of it", history)
    assert chat.call("/jobs")[0]["parent_id"] == done["id"], "otherwise the work from the page would be left behind"


def test_hostile_text_stays_data(server):
    page, evil = Page(server), "<script>alert(1)</script><img src=x onerror=alert(2)>"
    job = server.wait(server.submit(f"mention {evil}"))
    for path in ("/overview", f"/threads/{job['id']}", f"/jobs/{job['id']}/progress"):
        code, _, headers = page.send("/admin/api" + path)
        assert code == 200 and headers.get_content_type() == "application/json" and headers["x-content-type-options"] == "nosniff"
    for path in ("diff", "log"):
        code, _, headers = page.send(f"/admin/api/jobs/{job['id']}/{path}")
        assert (code, headers.get_content_type(), headers["x-content-type-options"]) == (200, "text/plain", "nosniff")
        assert "default-src 'none'" in headers["content-security-policy"]


def test_the_page_has_no_way_to_show_html():
    script, html = (STATIC / "admin.js").read_text(), (STATIC / "admin.html").read_text()
    assert not re.search(r"\.(inner|outer)HTML|insertAdjacent|document\.write|\beval\(|new Function|DOMParser|createContextualFragment|srcdoc", script)
    assert not re.search(r"<script>|<style|\son\w+=|https?://", html), "nothing inline, and nothing from other sites"
    assert not re.search(r"""["'`]https?://""", script)


def test_pull_requests_and_reviews(hub):  # noqa: F811
    page = Page(hub.server)
    job = hub.server.wait(hub.server.submit("titled Add a thing"))
    row, can = page.row(job["id"]), page.get(f"/threads/{job['id']}")["can"]
    assert (row["name"], row["pr_url"], row["needs"]) == ("Add a thing", job["pr_url"], None)
    assert can["review"] and not can["pr"] and not can["fix"]
    review = hub.server.wait(page.post("/reviews", {"target": job["id"]})["id"])
    seen = page.get(f"/threads/{review['id']}")
    assert seen["main"] == job["id"] and seen["review"] == review["id"]
    failed = hub.server.wait(hub.server.submit("lie"))
    assert page.get(f"/threads/{failed['id']}")["can"]["pr"]
    assert page.post(f"/jobs/{failed['id']}/pr")["pr_url"] and page.row(failed["id"])["needs"] is None


@pytest.mark.parametrize("header, seen", [
    ("2020-01-01 08:00:00 UTC", {"expires": "2020-01-01", "warn": True}), ("2099-01-01 08:00:00 -0800", {"expires": "2099-01-01", "warn": False}),
    (None, {"expires": None, "days": None, "warn": False}), ("soon", None)])
def test_when_the_github_token_expires(tmp_path, monkeypatch, header, seen):
    import io

    from dispatcher import github
    a = object.__new__(admin.Admin)
    token = tmp_path / "token"
    token.touch(0o600)
    a.engine = type("E", (), {"github": github.GitHub(tmp_path, token)})()
    assert "no GitHub token" in a._token()["problem"]
    token.write_text("github_pat_x")

    def answer(*_, **__):
        r = io.BytesIO(b"{}")
        r.headers = {"github-authentication-token-expiration": header} if header else {}
        return r
    monkeypatch.setattr(github.urllib.request, "urlopen", answer)
    found = a._token()
    assert found == seen if seen is None else seen.items() <= found.items()


def test_old_databases_get_the_new_columns(tmp_path):
    store = Store(tmp_path / "jobs.db")
    job = store.add("demo", "x", 10)[0]
    store.db.execute("ALTER TABLE jobs DROP COLUMN dismissed")
    store.db.execute("ALTER TABLE jobs DROP COLUMN via")
    job = Store(tmp_path / "jobs.db").get(job["id"])
    assert (job["dismissed"], job["via"]) == (0, None)
