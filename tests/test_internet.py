"""Checks the internet proxy, both directly and from inside a sandbox.

Needs ./setup.sh and internet access.
"""
import hashlib
import json
import os
import subprocess
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
import internet

from dispatcher.config import Repo

STATE = Path(os.environ.get("TEST_INTERNET_DIR", ROOT / "data/internet"))
IMAGE = os.environ.get("TEST_IMAGE", "agent-sandbox:latest")


@pytest.fixture
def access():
    """Opens access for a pretend job; returns a function that runs a script with it."""
    jobs = []

    def run(script, sites, network="agent-net", after=""):
        job, password = "test-" + uuid.uuid4().hex[:8], uuid.uuid4().hex
        jobs.append(job)
        policy = STATE / "policy" / f"{job}.json"
        policy.write_text(json.dumps(
            {"password_sha256": hashlib.sha256(password.encode()).hexdigest(), "sites": sites}))
        if after == "ended":
            policy.unlink()
        url = f"http://{job}:{password}@internet:3128"
        env = [a for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY") for a in ("-e", f"{k}={url}")]
        out = subprocess.run(
            ["docker", "run", "--rm", "--network", network, "--memory", "1g", "--cap-drop", "ALL", *env,
             "-e", "NODE_USE_ENV_PROXY=1", "-e", "NO_PROXY=llm,npm-registry,pypi", "-e", "no_proxy=llm,npm-registry,pypi",
             "--entrypoint", "bash", IMAGE, "-c", script],
            capture_output=True, text=True, timeout=90).stdout.strip()
        log = STATE / "log" / f"{job}.jsonl"
        return out, log.read_text() if log.exists() else ""
    yield run
    for job in jobs:
        (STATE / "policy" / f"{job}.json").unlink(missing_ok=True)
        (STATE / "log" / f"{job}.jsonl").unlink(missing_ok=True)


def curls(attempts):
    """Tries each address at the same time. 200 means it got through."""
    return "code(){ curl -s -m 12 -o /dev/null -w '%{http_code}/%{http_connect}' \"$@\"; }\n" + "".join(
        f"(r=$(code {args}); echo \"{name}=$r\") &\n" for name, args in attempts.items()) + "wait"


def codes(out):
    return dict(line.split("=") for line in out.splitlines())


def test_common_tools_work(access):
    out, log = access("""cd /tmp
(curl -sf https://example.com | grep -q 'Example Domain' && echo curl) &
(curl -sf http://example.com | grep -q 'Example Domain' && echo plain-http) &
(git clone -q --depth 1 https://github.com/octocat/Hello-World && test -e Hello-World/README && echo git) &
(node -e 'fetch("https://example.com").then(r => console.log(r.ok && "node"))') &
(python3 -c 'import urllib.request as u; u.urlopen("https://example.com"); print("python")') &
(npm view slugify name >/dev/null 2>&1 && echo npm) &
(curl -sf http://llm:8000/v1/models >/dev/null && echo model) &
wait""", None)
    assert sorted(out.split()) == ["curl", "git", "model", "node", "npm", "plain-http", "python"]
    assert '"site": "github.com", "result": "allowed"' in log


def test_private_addresses_are_refused_even_with_full_access(access):
    attempts = {
        "host": "http://172.17.0.1:80/", "loopback": "http://127.0.0.1/", "router": "http://192.168.1.1/",
        "tailscale": "https://100.100.100.100/", "metadata": "http://169.254.169.254/",
        "short form": "http://127.1/", "number form": "http://2130706433/", "zero": "http://0.0.0.0/",
        "public name for loopback": "https://127.0.0.1.nip.io/", "public name for lan": "https://10.0.0.1.nip.io/",
        "container name": "http://agent-package-proxy/", "docker host name": "http://host.docker.internal/",
        "ipv6": "'http://[::1]/'", "mapped ipv6": "'http://[::ffff:127.0.0.1]/'",
        "open webui port": "http://example.com:3000/", "ssh port": "-p https://github.com:22/",
    }
    seen = codes(access(curls(attempts), None)[0])
    assert seen.keys() == attempts.keys()
    assert not [n for n, c in seen.items() if "200" in c or "30" in c], seen


def test_allowlist(access):
    good = {"listed": "https://example.com/", "subdomain": "https://api.github.com/"}
    bad = {"unlisted": "https://example.org/", "parent of wildcard": "https://github.com/",
           "suffix trick": "https://notgithub.com/", "prefix trick": "https://example.com.nip.io/",
           "by address": "https://1.1.1.1/", "host header": "-H 'Host: example.com' http://example.org/",
           "user part": "-p 'http://example.com@example.org/'"}
    out, log = access(curls({**good, **bad}), ["example.com", "*.github.com"])
    seen = codes(out)
    # The second number is the proxy's own answer. The site itself may refuse, say when it is busy.
    assert not [f"{n}: {seen[n]}" for n in good if not seen[n].endswith("/200")]
    assert not [n for n in bad if "200" in seen[n]], seen
    assert '"site": "example.org", "result": "blocked"' in log


def test_access_needs_a_live_job(access):
    ask = "curl -s -m 8 -o /dev/null -w '%{http_connect}' "
    assert access(ask + "https://example.com", None, after="ended")[0] == "407"
    assert access(ask + "-x http://internet:3128 https://example.com", None)[0] == "407"
    assert access(ask + "-x http://../x:y@internet:3128 https://example.com", None)[0] in ("407", "000")
    # The network used for checking results has no way to the proxy at all.
    assert access(ask + "https://example.com", None, network="agent-check-net")[0] == "000"


def test_password_is_not_sent_to_websites():
    head = (b"GET http://example.com/a?b=1 HTTP/1.1\r\nHost: evil\r\nProxy-Authorization: Basic c2VjcmV0\r\n"
            b"Accept: */*")
    method, host, port, path, _, headers = internet.parse(head)
    assert (method, host, port, path) == ("GET", "example.com", 80, "/a?b=1")
    assert [k for k, _ in headers if k.lower() not in internet.DROP] == ["Accept"]


@pytest.mark.parametrize("address", ["10.1.2.3", "172.16.0.1", "192.168.0.1", "127.0.0.1", "169.254.1.1",
                                     "100.64.0.1", "0.0.0.0", "224.0.0.1", "255.255.255.255", "240.0.0.1"])
def test_non_public_addresses(address):
    assert not internet.is_public(address) and internet.is_public("1.1.1.1")


@pytest.mark.parametrize("settings", [
    {"internet": "yes"}, {"internet": "allowlist"}, {"internet": "full", "allowed_sites": ["a.com"]},
    {"allowed_sites": ["a.com"]}, {"internet": "allowlist", "allowed_sites": ["https://a.com/x"]},
    {"internet": "allowlist", "allowed_sites": ["*"]}, {"internet": "allowlist", "allowed_sites": ["*.com/"]}])
def test_mistakes_in_settings_are_caught(settings):
    with pytest.raises(ValueError):
        Repo(path=ROOT, test_command="true", **settings)
