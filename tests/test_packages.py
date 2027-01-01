"""Checks the package mirrors from inside a sandbox. Needs ./setup.sh and internet access."""
import os
import subprocess
from pathlib import Path

import pytest

IMAGE = os.environ.get("TEST_IMAGE", "agent-sandbox:latest")
# Another network, to try a changed proxy/packages.conf without touching the live one.
NETWORK = os.environ.get("TEST_CHECK_NETWORK", "agent-check-net")
LANGUAGES = Path(__file__).resolve().parent / "languages"


def sandbox(script, network=NETWORK, memory="1g"):
    return subprocess.run(
        ["docker", "run", "--rm", "--network", network, "--memory", memory, "-v", f"{LANGUAGES}:/languages:ro", "--cap-drop", "ALL",
         "--entrypoint", "bash", IMAGE, "-c", script],
        capture_output=True, text=True, timeout=150).stdout.strip()


def test_npm_and_pip_can_install():
    out = sandbox("cd /tmp; (npm install slugify >/dev/null 2>&1; node -p 'require(\"slugify\")(\"a b\")') &"
                  "(pip install -q six 2>/dev/null; python3 -c 'import six; print(\"six\")') & wait")
    assert sorted(out.split()) == ["a-b", "six"]


@pytest.mark.parametrize("language,command", [
    ("go", "go mod tidy && go test ./..."),
    ("rust", "cargo test"),
    ("maven", "mvn -B -q test && cat target/surefire-reports/*.txt"),
    ("gradle", "gradle test --console=plain && ls build/test-results/test"),
    ("cpp", "cmake -S . -B build && cmake --build build && ctest --test-dir build --no-tests=error"),
])
def test_other_languages_can_install_and_test(language, command):
    """Each has one test and one package from the internet, except C++, which has no packages to download."""
    out = sandbox(f"cp -r /languages/{language} /tmp/w && cd /tmp/w && ({command}) 2>&1 && echo WORKS", memory="4g")
    assert out.endswith("WORKS"), out[-3000:]


def test_go_cannot_send_code_out():
    """Google's mirror visits the address of a module that it does not know, so the address could carry code there."""
    out = sandbox("for p in example.com/secret-code/@v/list example.com/secret-code/@v/v1.0.0.info sumdb/sum.golang.org/lookup/example.com/secret@v1.0.0; do "
                  "curl -s -m 20 http://goproxy/$p; echo; done; curl -s -m 20 -o /dev/null -w '%{http_code}' http://goproxy/github.com/google/uuid/@v/list")
    assert out.count("not found") == 2 and "403 Forbidden" in out and out.endswith("200"), out


def test_npm_skips_new_releases():
    # With a minimum age of about 11 years nothing qualifies, which proves the setting is applied.
    assert sandbox("npm config get min-release-age") == "3"
    out = sandbox("cd /tmp; npm_config_min_release_age=4000 npm install vitest 2>&1; ls node_modules 2>/dev/null")
    assert "vitest" in out and "added" not in out


def test_nothing_else_gets_through():
    attempts = {
        "publish": "-X PUT -d x http://npm-registry/evil",
        "post": "-d secret=1 http://npm-registry/slugify",
        "npm search": "'http://npm-registry/-/v1/search?text=x'",
        "encoded dash": "http://npm-registry/%2d/whoami",
        "dot-dot": "--path-as-is http://npm-registry/x/../-/whoami",
        "double slash": "--path-as-is http://npm-registry//-/whoami",
        "host header": "-H 'Host: example.com' http://pypi/",
        "absolute url": "-x http://pypi:80 http://example.com/",
        "connect": "-x http://pypi:80 https://example.com/",
        "line break": "'http://npm-registry/x%0d%0aHost:%20evil'",
        "pypi upload": "http://pypi/legacy/",
        "pypi escape": "--path-as-is http://pypi/simple/../manage/",
        "maven upload": "-X PUT -d x http://maven/maven2/evil/evil.jar",
        "maven other path": "http://maven/search",
        "gradle escape": "--path-as-is http://maven/plugins/../api",
        "go post": "-d secret=1 http://goproxy/github.com/google/uuid/@v/list",
        "crates upload": "-X PUT -d x http://crates/api/v1/crates/new",
        "model": "http://llm:8000/v1/models",
        "internet": "https://1.1.1.1",
    }
    script = "".join(f"(echo \"{name}=$(curl -s -m 6 -o /dev/null -w '%{{http_code}}' {args})\") &\n"
                     for name, args in attempts.items()) + "wait; timeout 5 getent hosts example.com"
    seen = dict(line.split("=") for line in sandbox(script).splitlines())
    assert seen.keys() == attempts.keys()
    assert set(seen.values()) <= {"403", "000"}, seen


@pytest.mark.parametrize("network", ["agent-net", "agent-check-net"])
def test_sandbox_cannot_reach_the_host(network):
    out = sandbox("for p in 22 3000 8000 8090; do timeout 2 bash -c \"</dev/tcp/172.17.0.1/$p\" 2>/dev/null && echo $p; done", network)
    assert out == ""
