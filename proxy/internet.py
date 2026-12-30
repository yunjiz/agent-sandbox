"""The sandbox's way to websites, for repos that allow it.

Each job has its own name and password, which stop working when the job ends.
They select a policy file written by the dispatcher:
    policy/<job>.json   {"password_sha256": "...", "sites": ["github.com"]}   (null = any site)
Every attempt is recorded in log/<job>.jsonl.

HTTPS is passed through encrypted, so only the site name is visible here.
"""
import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import re
import socket
import sys
from pathlib import Path
from urllib.parse import urlsplit

PORTS = {80, 443}            # web only: no SSH, mail and so on
MAX_CONNECTIONS = 64         # per job
MAX_LOG_BYTES = 1_000_000    # per job
IDLE_S = 300
JOB = re.compile(r"[A-Za-z0-9-]{1,80}")
HOST = re.compile(r"(?=.{1,253}$)[a-z0-9_]([a-z0-9_-]{0,62})(\.[a-z0-9_]([a-z0-9_-]{0,62}))*")
DROP = {"connection", "keep-alive", "proxy-authorization", "proxy-connection", "host"}


class Refused(Exception):
    def __init__(self, status, reason, host=None):
        self.status, self.reason, self.host = status, reason, host


def allowed(host, sites):
    """'github.com' matches only itself; '*.github.com' matches its subdomains."""
    if sites is None:
        return True
    return any(host.endswith(s[1:]) if s.startswith("*.") else host == s for s in sites)


def is_public(address):
    ip = ipaddress.ip_address(address)
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def parse(head):
    """Returns (method, host, port, path, version, headers)."""
    try:
        first, *lines = head.decode("latin-1").split("\r\n")
        method, target, version = first.split(" ")
        headers = [tuple(p.strip() for p in line.split(":", 1)) for line in lines if line]
        if version not in ("HTTP/1.1", "HTTP/1.0") or any(len(h) != 2 or not h[0] for h in headers):
            raise ValueError
        if re.search(r"[\x00-\x1f\x7f]", "".join(a + b for a, b in headers) + target):
            raise ValueError
        if method == "CONNECT":
            host, port = target.rsplit(":", 1)
            path = None
        else:
            url = urlsplit(target)
            if url.scheme != "http" or "@" in url.netloc:
                raise ValueError
            host, port = url.hostname, url.port or 80
            path = (url.path or "/") + (f"?{url.query}" if url.query else "")
        host = host.lower().rstrip(".")
        if not HOST.fullmatch(host):
            raise ValueError
        return method, host, int(port), path, version, headers
    except (ValueError, AttributeError, UnicodeError):
        raise Refused(400, "request not understood") from None


class Proxy:
    def __init__(self, state: Path):
        self.state = state
        self.open = {}

    def sign_in(self, headers):
        """Returns (job, sites) for a valid name and password."""
        try:
            value = next(v for k, v in headers if k.lower() == "proxy-authorization")
            job, password = base64.b64decode(value.split(" ", 1)[1]).decode().split(":", 1)
            if not JOB.fullmatch(job):
                raise ValueError
            policy = json.loads((self.state / "policy" / f"{job}.json").read_text())
            digest = hashlib.sha256(password.encode()).hexdigest()
            if hmac.compare_digest(digest, policy["password_sha256"]):
                return job, policy["sites"]
        except (StopIteration, ValueError, IndexError, KeyError, OSError):
            pass
        raise Refused(407, "this job has no internet access")

    def record(self, job, host, result):
        path = self.state / "log" / f"{job}.jsonl"
        if not path.exists() or path.stat().st_size < MAX_LOG_BYTES:
            with path.open("a") as f:
                f.write(json.dumps({"site": host, "result": result}) + "\n")

    async def connect(self, host, port, sites):
        if port not in PORTS:
            raise Refused(403, f"port {port} is not allowed, only 80 and 443", host)
        if not allowed(host, sites):
            raise Refused(403, f"{host} is not in this repo's allowed_sites", host)
        try:
            found = await asyncio.get_running_loop().getaddrinfo(
                host, port, family=socket.AF_INET, type=socket.SOCK_STREAM)
        except (OSError, UnicodeError):
            raise Refused(502, f"{host} was not found", host) from None
        addresses = list(dict.fromkeys(a[4][0] for a in found))
        # Checked on the address itself, because any name can point to a private one.
        if not all(is_public(a) for a in addresses):
            raise Refused(403, f"{host} is a private address", host)
        for address in addresses[:3]:  # connect to exactly what was checked
            try:
                return await asyncio.wait_for(asyncio.open_connection(address, port), 10)
            except (OSError, TimeoutError):
                continue
        raise Refused(502, f"{host} did not answer", host)

    async def handle(self, reader, writer):
        job = upstream = None
        try:
            try:
                head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 15)
                method, host, port, path, version, headers = parse(head[:-4])
                name, sites = self.sign_in(headers)
                if self.open.get(name, 0) >= MAX_CONNECTIONS:
                    raise Refused(429, "too many connections")
                job = name
                self.open[job] = self.open.get(job, 0) + 1
                up_reader, upstream = await self.connect(host, port, sites)
                self.record(job, host, "allowed")
            except Refused as e:
                if job and e.host:
                    self.record(job, e.host, "blocked" if e.status == 403 else "failed")
                ask = 'Proxy-Authenticate: Basic realm="agent-sandbox"\r\n' if e.status == 407 else ""
                body = f"agent-sandbox: {e.reason}\n"
                writer.write(f"HTTP/1.1 {e.status} {e.reason}\r\n{ask}Content-Type: text/plain\r\n"
                             f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n{body}".encode())
                await writer.drain()
                return
            if method == "CONNECT":
                writer.write(b"HTTP/1.1 200 Connected\r\n\r\n")
            else:
                # The job's password must never reach the website.
                kept = "".join(f"{k}: {v}\r\n" for k, v in headers if k.lower() not in DROP)
                where = host if port == 80 else f"{host}:{port}"
                upstream.write(f"{method} {path} {version}\r\nHost: {where}\r\n{kept}Connection: close\r\n\r\n"
                               .encode("latin-1"))
            await asyncio.gather(self.copy(reader, upstream), self.copy(up_reader, writer))
        except (OSError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            if job:
                self.open[job] -= 1
                if not self.open[job]:
                    del self.open[job]
            for w in (writer, upstream):
                if w:
                    w.close()

    @staticmethod
    async def copy(source, target):
        while data := await asyncio.wait_for(source.read(65536), IDLE_S):
            target.write(data)
            await target.drain()
        if target.can_write_eof():
            target.write_eof()


async def main(state):
    server = await asyncio.start_server(Proxy(Path(state)).handle, "0.0.0.0", 3128, limit=32768)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
