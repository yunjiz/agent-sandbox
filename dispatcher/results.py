"""Reads files that a sandbox wrote. Everything here is untrusted.

The agent controls its /out folder, so a "result file" might be a symlink to one
of your private files, a pipe that never ends, or enormous.
"""
import json
import os
import re
import stat

SESSION_LIMIT = 20_000_000  # the same number is in image/run-task.sh


def read_untrusted(path, limit=1_000_000, tail=False) -> bytes:
    """Reads a regular file only, never following a symlink, up to `limit` bytes."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return b""
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return b""
        if tail and info.st_size > limit:
            f.seek(info.st_size - limit)
        return f.read(limit)


def copy_untrusted(source, target, limit) -> bool:
    """Copies a regular file of at most `limit` bytes. Returns False if it is anything else."""
    data = read_untrusted(source, limit + 1)
    if not data or len(data) > limit:
        return False
    with open(target, "wb") as f:
        f.write(data)
    return True


def checkpoints(out) -> list[str]:
    """Names of what the sandbox saved while it worked, newest first. See image/run-task.sh."""
    found = [int(m[1]) for f in out.glob("checkpoint-*.bundle") if (m := re.fullmatch(r"checkpoint-([1-9]\d{0,5})\.bundle", f.name))]
    return [f"checkpoint-{n}" for n in sorted(found, reverse=True)[:5]]


def copy_session(source, target) -> bool:
    """Copies a saved conversation between two jobs' folders. Returns False if there is no usable one.

    Its content is not read here: only OpenCode, inside the next sandbox, does that.
    """
    for file in ("session", *checkpoints(source)):
        name = read_untrusted(source / f"{file}-id", 200).decode(errors="replace").strip()
        if re.fullmatch(r"ses_[A-Za-z0-9]{1,100}", name) and copy_untrusted(
                source / f"{file}.json", target / "session.json", SESSION_LIMIT):
            (target / "session-id").write_text(name + "\n")
            return True
    return False


def is_regular_file(path) -> bool:
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def folder_size(path) -> int:
    total = 0
    for root, _, files in os.walk(path, followlinks=False):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def parse_sites(raw: bytes) -> dict:
    """Counts the internet proxy's log by result and site."""
    out = {"allowed": {}, "blocked": {}, "failed": {}}
    for line in raw.splitlines():
        try:
            entry = json.loads(line)
            sites = out[entry["result"]]
            sites[entry["site"]] = sites.get(entry["site"], 0) + 1
        except (ValueError, KeyError, TypeError):
            continue
    return out


def as_questions(given) -> str:
    """What the agent asked with its question tool, as a list to choose from: "1", or "2b" if there are several questions."""
    asked = []
    some = lambda items: items if isinstance(items, list) else []
    for q in [q for q in some(given.get("questions")) if isinstance(q, dict) and str(q.get("question") or "").strip()][:4]:
        options = [o for o in some(q.get("options")) if isinstance(o, dict) and o.get("label")][:8]
        asked.append((" ".join(str(q["question"]).split())[:1000],
                      [" ".join(f"{o['label']}: {o.get('description') or ''}".split()).rstrip(":")[:300] for o in options]))
    if len(asked) == 1:
        return "\n".join([f"**{asked[0][0]}**", "", *(f"{n}. {o}" for n, o in enumerate(asked[0][1], 1))]).strip()
    return "\n\n".join("\n".join([f"**{n}. {text}**", "", *(f"- {n}{'abcdefgh'[i]}: {o}" for i, o in enumerate(options))]).strip()
                       for n, (text, options) in enumerate(asked, 1))


def split_title(text):
    """Takes the line "PR title: ..." off the end of the agent's last message. Returns (the rest, the title or None)."""
    rest, _, last = (text or "").rstrip().rpartition("\n")
    found = re.match(r"[\s*_`]*PR title[*_`]*:(.*)", last, re.I)
    return (rest.rstrip() or None, found[1].replace("`", "").strip("* ") or None) if found else (text, None)


def parse_events(raw: bytes) -> dict:
    """Turns OpenCode's JSON event stream into counts and readable progress."""
    out = {"steps": 0, "tool_calls": 0, "input_tokens": 0, "output_tokens": 0,
           "summary": None, "error": None, "progress": [], "questions": None}  # questions: if it stopped to ask
    for line in raw.splitlines():
        try:
            event = json.loads(line)
            part = event.get("part") or {}
            kind = event.get("type")
            if kind == "step_finish":
                tokens = part.get("tokens") or {}
                cache = tokens.get("cache") or {}
                out["steps"] += 1
                out["input_tokens"] += int(tokens.get("input", 0)) + int(cache.get("read", 0))
                out["output_tokens"] += int(tokens.get("output", 0)) + int(tokens.get("reasoning", 0))
            elif kind == "tool_use":
                state = part.get("state") or {}
                given = state.get("input") or {}
                what = next((given[k] for k in ("command", "filePath", "path", "pattern", "url") if given.get(k)),
                            state.get("title") or "")
                what = " ".join(str(what).replace("/workspace/repo/", "").split())
                out["tool_calls"] += 1
                out["questions"] = None
                if part.get("tool") == "question" and (asked := as_questions(given)):
                    out["questions"], what = asked, "asks you something"
                out["progress"].append(f"[{part.get('tool', 'tool')}] {str(what)[:200]}")
            elif kind == "text" and part.get("text"):
                out["summary"] = str(part["text"])[:20_000]
                out["questions"] = None
                out["progress"].append(str(part["text"])[:500])
            elif kind == "error":
                out["error"] = json.dumps(event.get("error") or event)[:1000]
                out["progress"].append(f"[error] {out['error'][:300]}")
        except (ValueError, TypeError, AttributeError):
            continue  # a half-written or malformed line
    return out


def tests_note(edited, deleted, old_failed, passed):
    """What to tell people and the reviewer when the agent changed existing tests. The names come from our own diff."""
    said = {(True, True): "The original tests FAIL on this code. The agent changed them, and its versions pass. "
                          "Check that the request called for that.",
            (True, False): "The agent changed existing tests. The code passes neither the original tests nor the changed ones.",
            (False, True): "The agent changed existing tests. The original ones pass.",
            (False, False): "The agent changed existing tests."}[bool(old_failed), bool(passed)]
    for word, names in (("Edited", edited), ("Deleted", deleted)):
        if names:
            more = f" and {len(names) - 10} more" if len(names) > 10 else ""
            said += f" {word}: {', '.join(n[:200] for n in names[:10])}{more}."
    return said
