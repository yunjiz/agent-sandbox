"""Loads config.toml into typed settings."""
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


LEVELS = ("packages", "allowlist", "full")
SITE = re.compile(r"(\*\.)?([a-z0-9_-]+\.)+[a-z][a-z0-9-]*")


@dataclass(frozen=True)
class Repo:
    path: Path
    test_command: str
    tests_path: str = ""
    setup_command: str = ""
    internet: str = "packages"
    allowed_sites: tuple[str, ...] = ()

    def __post_init__(self):
        if self.internet not in LEVELS:
            raise ValueError(f"internet must be one of {', '.join(LEVELS)}, not '{self.internet}'")
        if bool(self.allowed_sites) != (self.internet == "allowlist"):
            raise ValueError('allowed_sites and internet = "allowlist" must be used together')
        for site in self.allowed_sites:
            if not SITE.fullmatch(site):
                raise ValueError(f"'{site}' is not a site name like github.com or *.github.com")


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
    keep_days: float = 30
    instance: str = "agent"
    image: str = "agent-sandbox:latest"
    network: str = "agent-net"
    check_network: str = "agent-check-net"
    proxy: str = "agent-llm-proxy"
    package_proxy: str = "agent-package-proxy"
    internet_proxy: str = "agent-internet-proxy"
    internet_dir: Path = Path("data/internet")
    model_url: str = "http://127.0.0.1:8000/v1/models"
    repos: dict[str, Repo] = field(default_factory=dict)


def load(path) -> Config:
    path = Path(path).resolve()
    raw = tomllib.loads(path.read_text())
    values = {**raw.get("server", {}), **raw.get("limits", {}), **raw.get("sandbox", {})}
    # Relative paths are relative to the config file, not the current folder.
    values["data_dir"] = path.parent / values.get("data_dir", "data")
    values["internet_dir"] = path.parent / values.get("internet_dir", "data/internet")
    values["repos"] = {
        name: Repo(**{**r, "path": path.parent / Path(r["path"]).expanduser()})
        for name, r in raw.get("repos", {}).items()
    }
    return Config(**values)
