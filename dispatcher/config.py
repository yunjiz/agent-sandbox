"""Loads config.toml into typed settings."""
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Repo:
    path: Path
    test_command: str
    tests_path: str = ""
    setup_command: str = ""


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
    model_url: str = "http://127.0.0.1:8000/v1/models"
    repos: dict[str, Repo] = field(default_factory=dict)


def load(path) -> Config:
    path = Path(path).resolve()
    raw = tomllib.loads(path.read_text())
    values = {**raw.get("server", {}), **raw.get("limits", {}), **raw.get("sandbox", {})}
    # Relative paths are relative to the config file, not the current folder.
    values["data_dir"] = path.parent / values.get("data_dir", "data")
    values["repos"] = {
        name: Repo(**{**r, "path": path.parent / Path(r["path"]).expanduser()})
        for name, r in raw.get("repos", {}).items()
    }
    return Config(**values)
