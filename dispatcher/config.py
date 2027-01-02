"""Loads config.toml into typed settings."""
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


NAME = r"[A-Za-z0-9-]+/(?!\.{1,2}$)[A-Za-z0-9._-]+"  # owner/name on GitHub
LEVELS = ("packages", "allowlist", "full")
PATTERN = r"[A-Za-z0-9-]+/\*"  # owner/*, for more_repos
SITE = re.compile(r"(\*\.)?([a-z0-9_-]+\.)+[a-z][a-z0-9-]*")


@dataclass(frozen=True)
class Repo:
    test_command: str
    path: Path | None = None
    github: str = ""
    branch: str = "main"
    tests_path: str | tuple[str, ...] = ()
    own_tests: str = "optional"
    setup_command: str = ""
    internet: str = "packages"
    allowed_sites: tuple[str, ...] = ()
    review: str = "auto"
    ask_first: bool = True  # whether the agent may ask you something instead of guessing
    about: str = ""         # one line, to help tell which repo a request is about
    found: bool = False     # not in the config, but allowed by more_repos. See Engine.find_repos

    def __post_init__(self):
        paths = [self.tests_path] if isinstance(self.tests_path, str) else self.tests_path
        object.__setattr__(self, "tests_path", tuple(p for p in paths if p))
        if self.own_tests not in ("optional", "required"):
            raise ValueError(f"own_tests must be optional or required, not '{self.own_tests}'")
        if bool(self.path) == bool(self.github):
            raise ValueError("a repo needs either path or github, not both")
        if self.github and not re.fullmatch(NAME, self.github):
            raise ValueError(f"github must look like owner/name, not '{self.github}'")
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._/-]*", self.branch):
            raise ValueError(f"'{self.branch}' is not a branch name")
        if self.review not in ("auto", "manual", "off"):
            raise ValueError(f"review must be auto, manual or off, not '{self.review}'")
        if type(self.ask_first) is not bool:
            raise ValueError(f"ask_first must be true or false, not {self.ask_first!r}")
        if not self.test_command and not self.found:
            raise ValueError("test_command must not be empty")
        if self.internet not in LEVELS:
            raise ValueError(f"internet must be one of {', '.join(LEVELS)}, not '{self.internet}'")
        if bool(self.allowed_sites) != (self.internet == "allowlist"):
            raise ValueError('allowed_sites and internet = "allowlist" must be used together')
        for site in self.allowed_sites:
            if not SITE.fullmatch(site):
                raise ValueError(f"'{site}' is not a site name like github.com or *.github.com")


SEARCH_SITE = "mcp.exa.ai"  # used by OpenCode's websearch, see image/opencode.jsonc


@dataclass(frozen=True)
class Config:
    host: str = "127.0.0.1"
    port: int = 8090
    data_dir: Path = Path("data")
    max_running: int = 2
    memory: str = "4g"
    cpus: float = 4
    timeout_s: int = 1800
    stuck_s: int = 600
    setup_timeout_s: int = 600
    checkpoint_s: int = 120      # how often a sandbox saves its work so far; 0 means never
    coding_thinking: int = 4000  # tokens the agent may think before each step; 0 means no limit
    review_timeout_s: int = 600
    review_thinking: int = 4000  # tokens the reviewer may think before each step; 0 means no limit
    review_poll_s: int = 30      # how often to look for new commits during a review
    max_output_mb: int = 200
    min_free_memory_gb: float = 6
    max_attempts: int = 2
    max_repairs: int = 2
    keep_days: float = 30
    instance: str = "agent"
    image: str = "agent-sandbox:latest"
    network: str = "agent-net"
    check_network: str = "agent-check-net"
    proxy: str = "agent-llm-proxy"
    package_proxy: str = "agent-package-proxy"
    internet_proxy: str = "agent-internet-proxy"
    internet_dir: Path = Path("data/internet")
    github_api: str = "https://api.github.com"
    github_web: str = "https://github.com"
    github_login: str = "https://github.com"
    model_url: str = "http://127.0.0.1:8000/v1/models"
    chat_host: str = ""        # empty: no chat access
    chat_port: int = 8091
    chat_users: bool = False   # whether the chat app says who is asking, see users.py. Otherwise everybody there is you
    chat_owner: str = ""       # your own user id in the chat app
    github_app: str = ""       # the GitHub App that other users connect with, see accounts.py: its name in links
    github_client_id: str = ""  # and its public client id
    default_repo: str = ""
    review_repos: tuple[str, ...] = ()  # more GitHub repos where a review may be posted if you ask
    more_repos: tuple[str, ...] = ()    # GitHub repos that jobs may change without a section of their own
    repos: dict[str, Repo] = field(default_factory=dict)

    def __post_init__(self):
        if type(self.max_repairs) is not int or not 0 <= self.max_repairs <= 10:
            raise ValueError(f"max_repairs must be a number from 0 to 10, not {self.max_repairs!r}")
        if type(self.max_running) is not int or self.max_running < 1:
            raise ValueError(f"max_running must be a number from 1, not {self.max_running!r}")
        if type(self.checkpoint_s) is not int or self.checkpoint_s < 0:
            raise ValueError(f"checkpoint_s must be a number from 0, not {self.checkpoint_s!r}")
        if type(self.review_timeout_s) is not int or self.review_timeout_s < 10:
            raise ValueError(f"review_timeout_s must be a number from 10, not {self.review_timeout_s!r}")
        for name in ("coding_thinking", "review_thinking"):
            if type(n := getattr(self, name)) is not int or n < 0:
                raise ValueError(f"{name} must be a number from 0, not {n!r}")
        if type(self.chat_users) is not bool or not isinstance(self.chat_owner, str):
            raise ValueError("in [chat], users must be true or false, and owner an Open WebUI user id")
        if self.chat_owner and not self.chat_users:
            raise ValueError("in [chat], owner only works together with users = true")  # or everybody would still count as you
        if bool(self.github_app) != bool(self.github_client_id) or self.github_app and not self.chat_users:
            raise ValueError("in [chat], github_app and github_client_id only work together, and with users = true")
        if not re.fullmatch(r"[a-z0-9-]*", str(self.github_app)) or not re.fullmatch(r"[A-Za-z0-9._-]*", str(self.github_client_id)):
            raise ValueError("github_app must be as in https://github.com/apps/<name>, and github_client_id as on the app's page")
        if not isinstance(self.review_repos, (list, tuple)) or not all(re.fullmatch(NAME, str(r)) for r in self.review_repos):
            raise ValueError('review_repos must be a list like ["owner/name"]')
        if not isinstance(self.more_repos, (list, tuple)) or not all(re.fullmatch(f"{NAME}|{PATTERN}", str(r)) for r in self.more_repos):
            raise ValueError('more_repos must be a list like ["owner/*", "owner/name"]')


def load(path) -> Config:
    path = Path(path).resolve()
    raw = tomllib.loads(path.read_text())
    # Your own settings can live in config.local.toml, which git ignores.
    local = path.with_name(path.stem + ".local.toml")
    if local.exists():
        mine = tomllib.loads(local.read_text())
        if extra := mine.keys() - {"default_repo", "review_repos", "more_repos", "repos", "chat", "limits"}:
            raise ValueError(f"{local.name} may only set default_repo, review_repos, more_repos, repos, chat and limits, not {', '.join(sorted(extra))}")
        raw["default_repo"] = mine.get("default_repo", raw.get("default_repo", ""))
        raw["review_repos"] = mine.get("review_repos", raw.get("review_repos", ()))
        raw["more_repos"] = mine.get("more_repos", raw.get("more_repos", ()))
        raw["limits"] = {**raw.get("limits", {}), **mine.get("limits", {})}
        raw["chat"] = {**raw.get("chat", {}), **mine.get("chat", {})}
        raw["repos"] = {**raw.get("repos", {}), **mine.get("repos", {})}
    values = {**raw.get("server", {}), **raw.get("limits", {}), **raw.get("sandbox", {})}
    # Relative paths are relative to the config file, not the current folder.
    values["data_dir"] = path.parent / values.get("data_dir", "data")
    values["internet_dir"] = path.parent / values.get("internet_dir", "data/internet")
    values["repos"] = {
        name: Repo(**{**r, **({"path": path.parent / Path(r["path"]).expanduser()} if "path" in r else {})})
        for name, r in raw.get("repos", {}).items()
    }
    chat = raw.get("chat", {})
    if chat.get("enabled"):
        values |= {"chat_host": chat.get("host", "172.17.0.1"), "chat_port": chat.get("port", 8091),
                   "chat_users": chat.get("users", False), "chat_owner": chat.get("owner", ""),
                   "github_app": chat.get("github_app", ""), "github_client_id": chat.get("github_client_id", "")}
    values["default_repo"] = raw.get("default_repo", "")
    values["review_repos"] = raw.get("review_repos", ())
    values["more_repos"] = raw.get("more_repos", ())
    if values["default_repo"] and values["default_repo"] not in values["repos"]:
        raise ValueError(f"default_repo is '{values['default_repo']}', but there is no such repo")
    return Config(**values)
