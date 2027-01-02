"""Works out which repos a message is about, and what to do in each.

One job works in one repo: it has one sandbox, one check and one pull request. So "fix this in A and add that to B" becomes
two jobs. The model is asked directly here, without a sandbox, because it sees nothing but what you wrote and the names of
your repos. Nothing an agent, a web page or a repo says can start a job in another repo.
"""
import asyncio
import json
import re
import urllib.request

LIMIT_S = 60
PROMPT = """You sort requests for a coding system. Each of its jobs works in exactly one repo. Decide which repo or repos the \
request below asks to change or asks about, and give each its part.

Repos:
{repos}
{talks}
Rules:
- Use a repo only if the request wants work done there. A repo that is only mentioned, for example as a model to copy, gets no part.
- If the request does not say where something belongs, it belongs to {default}.
- Each part is read by someone who sees neither the request nor the other parts. Keep the user's own words and every detail that \
the part needs, such as names, numbers and links. Add nothing of your own, and do not solve the task.
- Leave out of a part what only concerns another repo.
- All work in the same repo is one part.
- Every piece of work goes somewhere: to a repo in the list, or to "missing" if the request names another repo, project or \
service that is not in the list. Never give that work to a listed repo.
- Words such as "it" or "that problem" mean the last thing in this chat that fits. Otherwise they belong to {default}.

Answer with JSON only: {{"parts": [{{"repo": "name from the list", "task": "its part"}}], "missing": ["name that is not in the list"]}}"""


class Unclear(Exception):
    """The model gave no usable answer."""


def names(name, repo):
    """What you may call a repo: its name here, owner/name, or only the last part."""
    return {n.lower() for n in (name, repo.github, repo.github.rpartition("/")[2]) if n}


def short(name):
    return name.rpartition("/")[2]


def find(repos, called):
    """The repo you mean by a name, or None if there is none or more than one."""
    if called in repos:
        return called
    found = [n for n, r in repos.items() if called.lower() in names(n, r)]
    return found[0] if len(found) == 1 else None


def named(repos, text):
    """The repos that a text mentions, in any of these ways.

    Repos that are not in the config may be called "go" or "tips". Such a single word counts only as "owner/go", "the go
    repo" or "repo go".
    """
    def mentions(called, repo):
        word = rf"(?<![\w-]){re.escape(called)}(?![\w-])"
        if repo.found and re.fullmatch(r"[a-z]+", called):
            word = rf"{word}[`'\"]?\s+repo(?:sitory)?\b|\brepo(?:sitory)?\s+[`'\"]?{word}"
        return re.search(word, text, re.I)
    return [n for n, r in repos.items() if any(mentions(called, r) for called in names(n, r))]


def _ask(model_url, system, text, choices):
    base = model_url.removesuffix("/models")
    with urllib.request.urlopen(model_url, timeout=5) as r:
        model = json.load(r)["data"][0]["id"]
    part = {"type": "object", "properties": {"repo": {"enum": choices}, "task": {"type": "string"}}, "required": ["repo", "task"],
            "additionalProperties": False}
    schema = {"type": "object", "properties": {"parts": {"type": "array", "items": part, "maxItems": 10},
                                               "missing": {"type": "array", "items": {"type": "string"}, "maxItems": 10}},
              "required": ["parts", "missing"], "additionalProperties": False}
    body = {"model": model, "temperature": 0, "max_tokens": 8000, "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": text}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "parts", "schema": schema}}}
    request = urllib.request.Request(f"{base}/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=LIMIT_S) as r:
        return json.loads(json.load(r)["choices"][0]["message"]["content"])


async def split(model_url, repos, text, default, talks=()):
    """Returns ({repo: its part}, [names of repos that are not available]). `talks` are (repo, what this chat did there)."""
    lines = "\n".join(f"- {n}" + (f": {r.about}" if r.about else "") for n, r in repos.items())
    about = "\nEarlier in this chat, newest last:\n" + "\n".join(f"- {r}: {what}" for r, what in talks) + "\n" if talks else ""
    try:
        found = await asyncio.to_thread(_ask, model_url, PROMPT.format(repos=lines, talks=about, default=default), text, list(repos))
        parts = {}
        for p in found["parts"]:
            if p["repo"] in repos and p["task"].strip():
                parts[p["repo"]] = "\n\n".join(filter(None, [parts.get(p["repo"]), p["task"].strip()]))
        missing = [str(m)[:100] for m in found["missing"]]
    except Exception as e:  # no answer, or one that makes no sense
        raise Unclear(str(e)[:200]) from None
    if not parts and not missing:
        raise Unclear("it named no repo")
    return parts, missing
