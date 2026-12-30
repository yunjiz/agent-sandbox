"""Checks the package mirrors from inside a sandbox. Needs ./setup.sh and internet access."""
import os
import subprocess

import pytest

IMAGE = os.environ.get("TEST_IMAGE", "agent-sandbox:latest")


def sandbox(script, network="agent-check-net"):
    return subprocess.run(
        ["docker", "run", "--rm", "--network", network, "--memory", "1g", "--cap-drop", "ALL",
         "--entrypoint", "bash", IMAGE, "-c", script],
        capture_output=True, text=True, timeout=90).stdout.strip()


def test_npm_and_pip_can_install():
    out = sandbox("cd /tmp; (npm install slugify >/dev/null 2>&1; node -p 'require(\"slugify\")(\"a b\")') &"
                  "(pip install -q six 2>/dev/null; python3 -c 'import six; print(\"six\")') & wait")
    assert sorted(out.split()) == ["a-b", "six"]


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
