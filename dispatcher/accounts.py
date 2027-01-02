"""The GitHub accounts of other users. Each connects their own in the chat, with /connect.

This uses a GitHub App with GitHub's device flow: the user enters a short code on github.com, and we get a token that can do only
what both the user and the app may do, in the repos that the user chose. It lasts 8 hours and is renewed with a second token,
which changes each time. Everything of a user is in data/users/<id>/: account.json with the tokens, and their copies of code.
"""
import asyncio
import json
import logging
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .config import Repo
from .github import GitHub, GitHubError

log = logging.getLogger("dispatcher")
RENEW_S = 900       # renew a token that has less time left. git may take 5 minutes
LOOK_S = 60         # how often to ask for a user's repos
CODE = re.compile(r"[A-Z0-9]{4}-[A-Z0-9]{4}")
DEVICE = "urn:ietf:params:oauth:grant-type:device_code"
AGAIN = "Your GitHub connection has ended. Send `/connect` to connect again"


def as_repos(found, internet, allowed=lambda r: True):
    """{name: Repo} for repos from GitHub, as if each had a section in the config with nothing but its name."""
    repos = {}
    for r in found:
        try:
            if allowed(r):
                repos[r["name"]] = Repo(test_command="", github=r["name"], branch=r["branch"], about=str(r.get("about") or "")[:200],
                                        found=True, internet=internet)
        except (ValueError, KeyError, TypeError, AttributeError):
            continue  # say a branch name that we do not accept
    return repos


class Account(GitHub):
    """One user's GitHub. Used exactly like yours, but nothing in it ever falls back to your token."""
    no_token = AGAIN

    def __init__(self, cfg, owner):
        self.home = cfg.data_dir / "users" / owner
        super().__init__(self.home / "github", None, cfg.github_api, cfg.github_web)
        self.c = cfg
        self.mutex = threading.RLock()  # also used in threads, where requests run
        self.saved = self._load()
        self.mine = as_repos(self.saved.get("repos", []), "full")
        self.looked, self.looking, self.starting = -1e9, asyncio.Lock(), asyncio.Lock()
        self.waiting = None             # the task that waits for the user to enter the code
        self.code = self.problem = ""

    # ---- what is saved ----

    def _load(self):
        try:
            saved = json.loads((self.home / "account.json").read_text())
            return saved if isinstance(saved, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, **values):
        """Writes all of it under another name first, so that a crash leaves the old or the new, never half."""
        with self.mutex:
            self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.saved = {**self.saved, **values}
            partial = self.home / "account.tmp"
            with os.fdopen(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                json.dump(self.saved, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(partial, self.home / "account.json")

    def connected(self):
        return bool(self.saved.get("access"))

    @property
    def login(self):
        return self.saved.get("login", "")

    @property
    def default_repo(self):
        chosen = self.saved.get("default_repo")
        return chosen if chosen in self.mine else next(iter(self.mine)) if len(self.mine) == 1 else ""

    async def choose(self, repo):
        await asyncio.to_thread(self._save, default_repo=repo)  # in a thread, as a renewal may be holding the lock

    # ---- tokens ----

    def token(self):
        """A token that is good for some minutes. May have to ask GitHub for one, so call it in a thread."""
        with self.mutex:  # one renewal at a time: the second would use up a token that is no longer valid
            if not self.connected():
                raise GitHubError(AGAIN)
            until = self.saved.get("until")
            if until and until - time.time() < RENEW_S:
                try:
                    self._keep(self._oauth("/login/oauth/access_token", grant_type="refresh_token", refresh_token=self.saved.get("refresh") or ""))
                except Refused as e:
                    log.warning("the GitHub connection of a user has ended: %s", e)
                    self._end()
                    raise GitHubError(AGAIN) from None
                except GitHubError:
                    if until < time.time() + 60:
                        raise  # otherwise the old one still works, and the next call tries again
            return self.saved["access"]

    def _keep(self, given):
        """Saves new tokens before anybody uses them, because the old ones have stopped working."""
        now, number = time.time(), lambda key: given[key] if type(given.get(key)) is int else None
        if not isinstance(given.get("access_token"), str):
            raise GitHubError("GitHub sent no token")
        self._save(access=given["access_token"], refresh=given.get("refresh_token"),
                   until=now + number("expires_in") if number("expires_in") else None)

    def _end(self):
        self._save(access=None, refresh=None, until=None)

    def _oauth(self, path, **values):
        """Asks GitHub's sign-in pages. An app needs no secret for the device flow, only its public client id."""
        request = urllib.request.Request(self.c.github_login + path, method="POST", headers={
            "Accept": "application/json", "User-Agent": "agent-sandbox"},
            data=urllib.parse.urlencode({"client_id": self.c.github_client_id, **values}).encode())
        try:
            with urllib.request.urlopen(request, timeout=30) as r:
                given = json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:  # no reason to forget anybody's tokens: it can be a typing mistake in the config
                raise GitHubError("GitHub does not know this app. Is github_client_id in the config right?", 404) from None
            raise GitHubError(f"GitHub's sign-in answered {e.code}", e.code) from None
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            raise GitHubError(f"could not reach GitHub's sign-in: {e}") from None
        if not isinstance(given, dict) or "error" in given:
            raise Refused(given if isinstance(given, dict) else {})
        return given

    def request(self, method, path, body=None):
        before = self.saved.get("access")
        try:
            return super().request(method, path, body)
        except GitHubError as e:
            with self.mutex:
                if e.code == 401 and before == self.saved.get("access"):  # the user has taken the access back on GitHub
                    self._end()
                    raise GitHubError(AGAIN, 401) from None
            raise

    # ---- connecting ----

    async def connect(self):
        """Gets a code for the user to enter on GitHub, and waits for that in the background. Returns the code."""
        async with self.starting:
            if self.waiting and not self.waiting.done():
                return self.code
            self.problem = ""
            given = await asyncio.to_thread(self._oauth, "/login/device/code")
            if not CODE.fullmatch(str(given.get("user_code"))) or not isinstance(given.get("device_code"), str):
                raise GitHubError("GitHub sent no code")
            self.code = given["user_code"]
            self.waiting = asyncio.create_task(self._wait(given["device_code"], given.get("interval"), given.get("expires_in")))
            return self.code

    async def _wait(self, device_code, interval, lasts):
        interval = interval if type(interval) is int and interval > 0 else 5
        until = time.monotonic() + (lasts if type(lasts) is int else 900)
        while time.monotonic() < until:
            await asyncio.sleep(interval)
            try:
                given = await asyncio.to_thread(self._oauth, "/login/oauth/access_token", device_code=device_code, grant_type=DEVICE)
            except Refused as e:
                if e.error == "slow_down":
                    interval = max(interval + 5, e.given["interval"] if type(e.given.get("interval")) is int else 0)
                elif e.error != "authorization_pending":
                    self.problem = {"expired_token": "The code has expired", "access_denied": "You cancelled it on GitHub"}.get(e.error, f"GitHub refused: {e}")
                    return
                continue
            except GitHubError:
                continue  # GitHub cannot be reached right now; the code is still good
            try:
                await asyncio.to_thread(self._keep, given)
                login = (await asyncio.to_thread(self.request, "GET", "/user"))["login"]
                await asyncio.to_thread(self._save, login=re.sub(r"[^A-Za-z0-9_-]", "", str(login))[:60])
                await self.find_repos(now=True)
            except Exception as e:
                self.problem = str(e)[:300]
            return
        self.problem = "The code has expired"

    async def disconnect(self):
        """Forgets everything of this user's GitHub, including the copies of their code."""
        if self.waiting:
            self.waiting.cancel()
        await asyncio.to_thread(self._forget)
        self.mine.clear()
        self.looked = -1e9

    def _forget(self):
        with self.mutex:
            self.saved = {}
            shutil.rmtree(self.home, ignore_errors=True)

    # ---- repos ----

    def repos(self):
        """The repos that the user gave the app and may change themselves."""
        found = []
        for installation in self._pages("/user/installations", "installations"):
            if type(installation.get("id")) is int:
                found += self._pages(f"/user/installations/{installation['id']}/repositories", "repositories")
        return [self.about(r) for r in found if self.usable(r)]

    def _pages(self, path, key):
        found = []
        for page in range(1, 11):
            some = self.request("GET", f"{path}?per_page=100&page={page}")[key]
            found += some
            if len(some) < 100:
                break
        return found

    async def find_repos(self, now=False):
        async with self.looking:
            if not self.connected() or time.monotonic() - self.looked < (3 if now else LOOK_S):
                return
            self.looked = time.monotonic()
            try:
                found = await asyncio.to_thread(self.repos)
            except Exception as e:  # then we go on with those we know
                log.warning("could not look for the repos of a user: %s", e)
                return
            if self.connected():  # not disconnected in the meantime
                repos = as_repos(found, "full")
                for name in self.mine.keys() - repos.keys():
                    del self.mine[name]
                self.mine.update(repos)
                await asyncio.to_thread(self._save_repos, [r for r in found if r["name"] in repos])

    def _save_repos(self, repos):
        with self.mutex:
            if self.connected():
                self._save(repos=repos)

    def no_access(self, repo):
        return f"the app may not change {repo}. Give it access at {self.install_url}"

    @property
    def install_url(self):
        return f"https://github.com/apps/{self.c.github_app}/installations/new"


class Refused(GitHubError):
    """GitHub's sign-in answered with an error, such as "not yet"."""
    def __init__(self, given):
        self.given, self.error = given, str(given.get("error", "unknown"))[:100]
        super().__init__(re.sub(r"[^\w .,()-]", "", f"{self.error} {given.get('error_description', '')}")[:200].strip())
