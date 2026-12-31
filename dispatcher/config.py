"""Loads config.toml into typed settings."""
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


LEVELS = ("packages", "allowlist", "full")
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

    def __post_init__(self):
        paths = [self.tests_path] if isinstance(self.tests_path, str) else self.tests_path
        object.__setattr__(self, "tests_path", tuple(p for p in paths if p))
        if self.own_tests not in ("optional", "required"):
            raise ValueError(f"own_tests must be optional or required, not '{self.own_tests}'")
        if bool(self.path) == bool(self.github):
            raise ValueError("a repo needs either path or github, not both")
        if self.github and not re.fullmatch(r"[A-Za-z0-9-]+/(?!\.{1,2}$)[A-Za-z0-9._-]+", self.github):
            raise ValueError(f"github must look like owner/name, not '{self.github}'")
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._/-]*", self.branch):
            raise ValueError(f"'{self.branch}' is not a branch name")
        if self.internet not in LEVELS:
            raise ValueError(f"internet must be one of {', '.join(LEVELS)}, not '{self.internet}'")
        if bool(self.allowed_sites) != (self.internet == "allowlist"):
            raise ValueError('allowed_sites and internet = "allowlist" must be used together')
        for site in self.allowed_sites:
            if not SITE.fullmatch(site):
                raise ValueError(f"'{site}' is not a site name like github.com or *.github.com")


# Research jobs get websites but no code, so there is none that a web page could trick them into leaking.
RESEARCH = Repo(test_command="true", path=Path("/nonexistent"), internet="full")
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
    research: bool = True
    github_api: str = "https://api.github.com"
    github_web: str = "https://github.com"
    model_url: str = "http://127.0.0.1:8000/v1/models"
    chat_host: str = ""        # empty: no chat access
    chat_port: int = 8091
    default_repo: str = ""
    repos: dict[str, Repo] = field(default_factory=dict)

    def __post_init__(self):
        if type(self.max_repairs) is not int or not 0 <= self.max_repairs <= 10:
            raise ValueError(f"max_repairs must be a number from 0 to 10, not {self.max_repairs!r}")


def load(path) -> Config:
    path = Path(path).resolve()
    raw = tomllib.loads(path.read_text())
    # Your own repos and default can live in config.local.toml, which git ignores.
    local = path.with_name(path.stem + ".local.toml")
    if local.exists():
        mine = tomllib.loads(local.read_text())
        if extra := mine.keys() - {"default_repo", "repos", "chat"}:
            raise ValueError(f"{local.name} may only set default_repo, repos and chat, not {', '.join(sorted(extra))}")
        raw["default_repo"] = mine.get("default_repo", raw.get("default_repo", ""))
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
        values |= {"chat_host": chat.get("host", "172.17.0.1"), "chat_port": chat.get("port", 8091)}
    values["default_repo"] = raw.get("default_repo", "")
    if values["default_repo"] and values["default_repo"] not in values["repos"]:
        raise ValueError(f"default_repo is '{values['default_repo']}', but there is no such repo")
    return Config(**values)
