"""Who is asking. Open WebUI signs each chat request with the user who sent it, and this file checks that.

Every job has an owner. The owner is "" for you, who run this machine, so jobs from agentctl, the admin page and from
before there were users are all yours. For anybody else it is their Open WebUI id.
"""
import base64
import hashlib
import hmac
import json
import re
import time
from typing import NamedTuple

from .github import clean

HEADER = "X-OpenWebUI-User-Jwt"
ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
MAX_AGE_S = 3600  # Open WebUI's own limit is 5 minutes


class User(NamedTuple):
    owner: str      # what their jobs carry
    id: str = ""
    name: str = ""


YOU = User("")


class Unsigned(Exception):
    """The request does not prove who sent it. Says why, for the log and the chat."""


def read(token, key, now=None):
    """Returns (id, name) from a signed user header (a JWT), or raises Unsigned."""
    now = time.time() if now is None else now
    if not token:
        raise Unsigned("Open WebUI did not say who you are. It needs ENABLE_FORWARD_USER_INFO_HEADERS and FORWARD_USER_INFO_HEADER_JWT_SECRET")
    try:
        signed, _, signature = token.rpartition(".")
        head, body = signed.split(".")
        part = lambda text: base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
        # Only the one way of signing that we expect. The header must not choose, or it could choose "none".
        good = hmac.new(key.encode(), signed.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(part(signature), good) or json.loads(part(head))["alg"] != "HS256":
            raise Unsigned("the user header has a wrong signature. Is the secret in Open WebUI the one in data/user-key?")
        said = json.loads(part(body))
        user, until = said["sub"], said["exp"]
        if said["iss"] != "open-webui" or type(until) not in (int, float) or not isinstance(user, str) or not ID.fullmatch(user):
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise Unsigned("the user header could not be read") from None
    if not now < until < now + MAX_AGE_S:
        raise Unsigned("the user header has expired")
    return user, " ".join(clean(str(said.get("name") or "")).split())[:100]


class Users:
    def __init__(self, cfg, store, key):
        if cfg.chat_users and len(key) < 32:
            raise ValueError("data/user-key is too short, so anybody could sign as you. Delete it and restart to get a new one")
        self.c, self.store, self.key = cfg, store, key

    def signed_in(self, token):
        """The user a chat request comes from, or raises Unsigned. Without chat.users, everybody is you."""
        if not self.c.chat_users:
            return YOU
        user, name = read(token, self.key)
        self.store.saw_user(user, name)
        return User("" if user == self.c.chat_owner else user, user, name)
