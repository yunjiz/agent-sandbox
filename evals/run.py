#!/usr/bin/env python3
"""Measures how well the whole system does on a fixed set of tasks, with tests that the agent never sees.

  evals/run.py --check                       prove that the hidden tests work; needs no model
  evals/run.py --name baseline               run every task 3 times and save evals/results/baseline.json and .md
  evals/run.py --name try --tasks cron roman --repeat 1
  evals/run.py --compare a.json b.json       what changed, and whether that could be chance
  evals/run.py --rejudge baseline            after a change to hidden tests: run them on the saved results again

Start it with the project's Python (.venv/bin/python). It uses a dispatcher of its own, with its own queue and container
names, so your live one is not touched. Anything else that uses the model meanwhile makes the jobs slower, so that more of them
run out of time. The results say how much of the model's work was for others.
"""
import argparse
import hashlib
import json
import math
import os
import random
import re
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from dispatcher.store import FINISHED  # noqa: E402

PATCH_LIMIT = 100_000  # of a saved result
LEVELS = ("easy", "medium", "hard", "unclear")
# What the agent hears if it asks something: the task's own answer if it has one, then only encouragement.
NO_ANSWER = "Please decide that yourself, and do the task now."
GO = "Yes, go ahead and do it now."
# Applies the agent's changes to the starting code, adds the hidden tests, and runs them.
JUDGE = """set -e
cp -r /start /workspace/repo; cd /workspace/repo; git init -q .
[ ! -s /changes.patch ] || git apply --binary --whitespace=nowarn /changes.patch
if [ -d /solution ]; then cp -rT /solution .; fi
rm -rf hidden; cp -r /hidden hidden
exec bash -c "$COMMAND" 2>&1"""


def sh(*args, **kw):
    return subprocess.run(args, check=True, capture_output=True, text=True, **kw).stdout.strip()


def load_tasks(folder, only=()):
    """{name: its task.toml, plus where its files are}"""
    tasks = {}
    for path in sorted((folder / "tasks").iterdir()):
        if not only or path.name in only:
            tasks[path.name] = {**tomllib.loads((path / "task.toml").read_text()), "repo": path / "repo",
                                "hidden": folder / "hidden" / path.name / "tests", "solution": folder / "hidden" / path.name / "solution"}
    if missing := set(only) - tasks.keys():
        sys.exit(f"there is no task called {', '.join(sorted(missing))}")
    return tasks


def fingerprint(task, given_only=False):
    """Changes whenever the task or its tests do. Results with another fingerprint cannot be compared.

    given_only: leaves out the hidden tests, so it changes only with what the agent gets to see.
    """
    seen = hashlib.sha256(json.dumps([task[k] for k in ("task", "test_command", *(["answer"] if "answer" in task else []), *([] if given_only else ["hidden_command"]))]).encode())
    for folder in [task["repo"]] + ([] if given_only else [task["hidden"]]):
        for file in sorted(f for f in folder.rglob("*") if f.is_file() and "__pycache__" not in f.parts):
            seen.update(str(file.relative_to(folder)).encode() + b"\0" + file.read_bytes() + b"\0")
    return seen.hexdigest()[:12]


def judge(image, task, patch=None, solved=False, command=None, name=None):
    """Runs the hidden tests in a container without any network. Returns (passed, the end of the output)."""
    mounts = ["-v", f"{task['repo']}:/start:ro", "-v", f"{task['hidden']}:/hidden:ro"]
    mounts += ["-v", f"{patch}:/changes.patch:ro"] if patch else []
    mounts += ["-v", f"{task['solution']}:/solution:ro"] if solved else []
    name = name or f"eval-judge-{uuid.uuid4().hex[:8]}"
    try:
        done = subprocess.run(
            ["docker", "run", "--rm", "--name", name, "--network", "none", "--memory", "2g", "--memory-swap", "2g", "--cpus", "2",
             "--pids-limit", "256", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--init", "--log-driver", "none",
             "-e", f"COMMAND={command or task['hidden_command']}", *mounts, "--entrypoint", "bash", image, "-c", JUDGE],
            capture_output=True, text=True, errors="replace", timeout=120)
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        return False, "the hidden tests did not finish in 2 minutes"
    if done.returncode == 125:
        raise RuntimeError(f"docker failed: {done.stderr[-500:]}")
    return done.returncode == 0, (done.stdout + done.stderr)[-1500:]


def check(image, tasks):
    """The hidden tests must fail on the starting code and pass on the reference solution, or they measure nothing."""
    def one(item):
        name, task = item
        problems = []
        if judge(image, task)[0]:
            problems.append("the hidden tests pass without any work")
        for what, command in (("hidden tests", None), ("repo's own tests", task["test_command"])):
            passed, output = judge(image, task, solved=True, command=command)
            if not passed:
                problems.append(f"the {what} fail on the reference solution:\n{output}")
        return name, problems
    with ThreadPoolExecutor(4) as pool:
        found = dict(pool.map(one, tasks.items()))
    for name, problems in found.items():
        print(f"{name}: {'; '.join(problems) or 'ok'}")
    return not any(found.values())


class Dispatcher:
    """A real dispatcher that shares nothing with the live one but the model, the image and the proxies."""

    def __init__(self, folder, tasks, image, limits):
        self.folder, self.instance = folder, f"eval-{uuid.uuid4().hex[:8]}"
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        text = f'[server]\nport = {self.port}\n[limits]\n' + "".join(f"{k} = {json.dumps(v)}\n" for k, v in limits.items())
        text += f'[sandbox]\ninstance = "{self.instance}"\nimage = "{image}"\n'
        for name, task in tasks.items():
            repo = folder / "repos" / name
            shutil.copytree(task["repo"], repo, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
            sh("git", "init", "-q", "-b", "main", cwd=repo)
            sh("git", "add", "-A", cwd=repo)
            sh("git", "-c", "user.name=eval", "-c", "user.email=eval@example.invalid", "commit", "-q", "-m", "Start", cwd=repo)
            text += (f'[repos.{name}]\npath = "repos/{name}"\ntest_command = {json.dumps(task["test_command"])}\n'
                     f'tests_path = {json.dumps(task.get("tests_path", "tests"))}\n')
        (folder / "config.toml").write_text(text)
        self.log = open(folder / "server.log", "a")
        # Not in our process group, so that Ctrl-C stops us first and we can clean up.
        self.process = subprocess.Popen([sys.executable, "-m", "dispatcher", str(folder / "config.toml")], cwd=ROOT,
                                        stdout=self.log, stderr=self.log, start_new_session=True)
        for _ in range(100):
            try:
                self.token = (folder / "data/token").read_text().strip()
                self.call("/health")
                return
            except (OSError, urllib.error.URLError):
                time.sleep(0.1)
        self.stop()
        raise SystemExit(f"the dispatcher did not start:\n{(folder / 'server.log').read_text()[-2000:]}")

    def call(self, path, body=None, method=None):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method, headers={
            "Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
            data=json.dumps(body).encode() if body is not None else None)
        with urllib.request.urlopen(request, timeout=60) as r:
            raw = r.read().decode()
            return json.loads(raw) if r.headers.get_content_type() == "application/json" else raw

    def stop(self):
        self.process.send_signal(signal.SIGTERM)
        try:
            self.process.wait(20)
        except subprocess.TimeoutExpired:
            self.process.kill()
        if left := sh("docker", "ps", "-aq", "--filter", f"name=^{self.instance}-").split():
            subprocess.run(["docker", "rm", "-f", *left], capture_output=True)
        self.log.close()


def asks(job):
    """Whether it answered with a question instead of doing the work. Read the summary to be sure."""
    return job["status"] == "needs_input" or job["status"] == "no_changes" and "?" in (job["summary"] or "")


def measure(server, image, name, task, jobs, replies):
    """Everything worth knowing about one finished request, which may have needed several jobs."""
    last = jobs[-1]
    patch = server.folder / f"{last['id']}.patch"
    # The last job may have changed nothing, but its diff is always against the original code.
    changed = [j for j in jobs if j["files_changed"]]
    patch.write_text(server.call(f"/jobs/{changed[-1]['id']}/diff") if changed else "")
    passed, output = judge(image, task, patch=patch, name=f"{server.instance}-judge-{last['id']}")
    total = lambda key: sum(j[key] or 0 for j in jobs)
    return {"task": name, "status": last["status"], "visible": last["status"] == "succeeded", "hidden": passed,
            "asked": asks(jobs[0]), "question": jobs[0]["summary"][:3000] if asks(jobs[0]) else "", "replies": replies,
            "attempts": len(jobs) - replies, "seconds": round(total("agent_seconds"), 1), "tool_calls": total("tool_calls"),
            "input_tokens": total("input_tokens"), "output_tokens": total("output_tokens"),
            "tests_note": last["tests_note"], "detail": last["detail"], "summary": (last["summary"] or "")[:3000],
            "hidden_output": "" if passed else output, "patch": patch.read_text()[:PATCH_LIMIT]}


def other_jobs(instance):
    """Containers of other dispatchers. They share the model, so times would mean little."""
    return [n for n in sh("docker", "ps", "--format", "{{.Names}}").split() if "-job-" in n and not n.startswith(instance)]


def written():
    """How many tokens the model server has written since it started, for anyone. None if it does not say."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/metrics", timeout=5) as r:
            found = re.findall(r"(?m)^vllm:generation_tokens_total\{.*\} (\S+)$", r.read().decode())
        return sum(float(n) for n in found) if found else None
    except OSError:
        return None


def describe_setup(args, tasks, limits):
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/v1/models", timeout=5) as r:
            model = json.load(r)["data"][0]
    except (OSError, ValueError, LookupError):
        sys.exit("the model server is not answering on port 8000")
    changed = bool(sh("git", "status", "--porcelain", "--", "dispatcher", "image", "config.toml", cwd=ROOT))
    return {"date": time.strftime("%Y-%m-%d %H:%M"), "commit": sh("git", "rev-parse", "--short", "HEAD", cwd=ROOT) + ("+changes" if changed else ""),
            "model": model.get("root") or model["id"], "image": sh("docker", "image", "inspect", "-f", "{{.Id}}", args.image)[7:19],
            "repeat": args.repeat, "limits": limits,
            "tasks": {n: {"level": t["level"], "kind": t["kind"], "language": t["language"], "vague": t.get("vague", False),
                          "given": fingerprint(t, True), "fingerprint": fingerprint(t)} for n, t in tasks.items()}}


def save(target, found):
    partial = target.with_suffix(".tmp")
    partial.write_text(json.dumps(found, indent=1, ensure_ascii=False) + "\n")
    os.replace(partial, target)
    target.with_suffix(".md").write_text(summary(found))


def rejudge(args):
    """Runs changed hidden tests on the saved results. The agent never saw them, so its work is still valid."""
    target = args.results / f"{args.rejudge}.json"
    found = json.loads(target.read_text())
    tasks = load_tasks(args.folder.resolve(), found["setup"]["tasks"])
    for name, known in found["setup"]["tasks"].items():
        if known["given"] != fingerprint(tasks[name], True):
            sys.exit(f"{name}: what the agent was given has changed since then, so this task must be run again")
    if cut := [r["task"] for r in found["runs"] if len(r["patch"]) >= PATCH_LIMIT]:
        sys.exit(f"the saved changes are not complete: {', '.join(cut)}")

    def one(r):
        with tempfile.NamedTemporaryFile("w", suffix=".patch") as f:
            f.write(r["patch"])
            f.flush()
            return judge(args.image, tasks[r["task"]], patch=f.name)
    with ThreadPoolExecutor(4) as pool:
        for r, (passed, output) in zip(found["runs"], list(pool.map(one, found["runs"]))):
            if passed != r["hidden"]:
                print(f"{r['task']}: {'FAIL -> pass' if passed else 'pass -> FAIL'}")
            r["hidden"], r["hidden_output"] = passed, "" if passed else output
    for name, known in found["setup"]["tasks"].items():
        known["fingerprint"] = fingerprint(tasks[name])
    save(target, found)
    print("\n" + summary(found))


def run(args, tasks):
    target = args.results / f"{args.name}.json"
    if target.exists() and not args.replace:
        sys.exit(f"{target} exists already. Choose another --name, or add --replace")
    if others := other_jobs("eval-none"):
        sys.exit(f"other jobs are running and would distort the times: {', '.join(others)}")
    limits = {**tomllib.loads((ROOT / "config.toml").read_text())["limits"], **dict(args.set), "max_running": args.parallel}
    found = {"setup": describe_setup(args, tasks, limits), "disturbed": False, "others_share": None, "complete": False, "runs": []}
    args.results.mkdir(parents=True, exist_ok=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("stopped"))
    server = None
    with tempfile.TemporaryDirectory(prefix="agent-evals-") as folder:
        try:
            server, before = Dispatcher(Path(folder), tasks, args.image, limits), written()
            # Round by round, so that a machine that gets slower does not count against single tasks.
            waiting = {server.call("/jobs", {"repo": name, "task": task["task"].strip()})["id"]: (name, [], 0)
                       for _ in range(args.repeat) for name, task in tasks.items()}
            total = len(waiting)
            while waiting:
                time.sleep(2)
                found["disturbed"] = found["disturbed"] or bool(other_jobs(server.instance))
                for job_id, (name, earlier, replies) in list(waiting.items()):
                    jobs = [server.call(f"/jobs/{job_id}")]
                    while jobs[-1]["repaired_by"]:
                        jobs.append(server.call(f"/jobs/{jobs[-1]['repaired_by']}"))
                    if jobs[-1]["status"] not in FINISHED:
                        continue
                    del waiting[job_id]
                    jobs = earlier + jobs
                    if asks(jobs[-1]) and replies < 2:
                        said = GO if replies else tasks[name].get("answer", NO_ANSWER).strip()
                        waiting[server.call("/jobs", {"task": said, "parent_id": jobs[-1]["id"]})["id"]] = (name, jobs, replies + 1)
                        continue
                    found["runs"].append(result := measure(server, args.image, name, tasks[name], jobs, replies))
                    save(target, found)
                    print(f"{len(found['runs'])}/{total} {name}: {result['status']}, hidden tests {'pass' if result['hidden'] else 'FAIL'}, "
                          f"{result['seconds']:.0f} s, {result['attempts']} attempt(s){', after a question' if result['asked'] else ''}", flush=True)
            found["complete"] = True
            if before is not None and (after := written()) is not None and after > before:
                # Ours are counted a little low, as a step that was cut off is not in them.
                found["others_share"] = round(max(0, 1 - sum(r["output_tokens"] for r in found["runs"]) / (after - before)), 2)
                found["disturbed"] = found["disturbed"] or found["others_share"] > 0.15
            save(target, found)
        finally:
            if server:
                server.stop()
    print("\n" + summary(found) + f"\nSaved to {target}")


# ---- reading results ----

def middle(runs, key):
    return statistics.median(r[key] for r in runs) if runs else 0


def summary(found):
    """The results as Markdown."""
    setup, runs = found["setup"], found["runs"]
    lines = [f"# Evaluation of {setup['commit']}", "",
             f"{setup['date']}, {setup['model']}, {setup['limits']['max_running']} jobs at once, up to {setup['repeat']} runs per task."]
    if not found["complete"]:
        lines.append("\n**Not complete:** the run was stopped, or is still going.")
    if found["disturbed"]:
        share = f" {found['others_share']:.0%} of what it wrote was for them." if found.get("others_share") else ""
        lines.append(f"\n**Others used the model at the same time.{share} So jobs took longer, and more of them ran out of time.**")
    row = lambda name, some: (f"| {name} | {sum(r['hidden'] for r in some)} of {len(some)} | {sum(r['visible'] for r in some)} of {len(some)} | "
                              f"{sum(r['visible'] and not r['hidden'] for r in some)} | {sum(r['attempts'] > 1 for r in some)} | {sum(r['asked'] for r in some)} | "
                              f"{middle(some, 'seconds'):.0f} s | {middle(some, 'output_tokens'):,.0f} | {middle(some, 'tool_calls'):.0f} |")
    head = ["Hidden tests pass | Our check passes | Passes ours, fails hidden | Repaired | Asked | Time | Output tokens | Tool calls |", "---|---|---|---|---|---|---|---|"]
    level = {n: t["level"] for n, t in setup["tasks"].items()}
    vague = {n for n, t in setup["tasks"].items() if t["vague"]}
    groups = [(l, [r for r in runs if level[r["task"]] == l]) for l in LEVELS] + [
        ("vague requests", [r for r in runs if r["task"] in vague]), ("**all**", runs)]
    lines += ["", "| Group | " + head[0], "|---|" + head[1], *(row(n, some) for n, some in groups if some),
              "", "| Task | " + head[0], "|---|" + head[1],
              *(row(f"{n} ({level[n]}{', vague' if n in vague else ''})", some) for n in sorted(level, key=lambda n: (LEVELS.index(level[n]), n))
                if (some := [r for r in runs if r["task"] == n])),
              "", "Time, tokens and tool calls are medians per request, repairs and answered questions included. Time is the agent's own, without waiting and checks."]
    return "\n".join(lines) + "\n"


def chance(a, b, tries=10_000):
    """How often a difference this large appears by chance, if A and B were the same system.

    a and b are {task: [number, ...]}. The runs of each task are shuffled between A and B, and the average difference
    per task is measured again. Tasks stay separate, because an easy and a hard one cannot stand in for each other.
    """
    def difference(x, y):
        return statistics.fmean(statistics.fmean(y[t]) - statistics.fmean(x[t]) for t in x)
    seen, dice, extreme = abs(difference(a, b)), random.Random(1), 0
    for _ in range(tries):
        x, y = {}, {}
        for t in a:
            mixed = a[t] + b[t]
            dice.shuffle(mixed)
            x[t], y[t] = mixed[:len(a[t])], mixed[len(a[t]):]
        extreme += abs(difference(x, y)) >= seen - 1e-12
    return (extreme + 1) / (tries + 1)


def compare(a, b):
    """Two results as text. Only tasks that are the same in both are compared."""
    tasks = [n for n, t in a["setup"]["tasks"].items() if b["setup"]["tasks"].get(n, {}).get("fingerprint") == t["fingerprint"]
             and all(any(r["task"] == n for r in x["runs"]) for x in (a, b))]
    if not tasks:
        return "These results have no task in common, so they cannot be compared.\n"
    lines = [f"A: {a['setup']['commit']}, {a['setup']['date']}", f"B: {b['setup']['commit']}, {b['setup']['date']}", ""]
    if left_out := sorted((a["setup"]["tasks"].keys() | b["setup"]["tasks"].keys()) - set(tasks)):
        lines += [f"Left out, because they are missing or changed in one of them: {', '.join(left_out)}", ""]
    for key in ("model", "limits"):
        if a["setup"][key] != b["setup"][key]:
            lines.append(f"NOTE: the {key} differ too: {a['setup'][key]} and {b['setup'][key]}")
    for name, x in (("A", a), ("B", b)):
        if x["disturbed"]:
            lines.append(f"NOTE: others used the model during {name}, so its times are not reliable, and more jobs may have run out of time.")
        if not x["complete"]:
            lines.append(f"NOTE: {name} is not complete.")
    fewest = min(sum(r["task"] == n for r in x["runs"]) for x in (a, b) for n in tasks)
    if fewest < 3:
        lines.append(f"NOTE: some tasks have only {fewest} run(s). With fewer than 3, only very large differences can be told from chance.")

    def values(x, read):
        return {n: [read(r) for r in x["runs"] if r["task"] == n] for n in tasks}
    lines += ["", f"{'':28}{'A':>10}{'B':>10}   by chance?"]
    unclear = False
    for title, key, share in (("hidden tests pass", "hidden", True), ("our check passes", "visible", True), ("asked a question", "asked", True),
                              ("seconds", "seconds", False), ("output tokens", "output_tokens", False), ("tool calls", "tool_calls", False)):
        read = (lambda r: float(r[key])) if share else (lambda r: math.log(max(r[key], 1)))  # so that twice as long counts the same everywhere
        x, y = values(a, read), values(b, read)
        average = [statistics.fmean(statistics.fmean(v) for v in side.values()) for side in (x, y)]
        shown = [f"{m:.0%}" if share else f"{math.exp(m):,.0f}" for m in average]
        if x == y:
            verdict = "no difference"
        else:
            p = chance(x, y)
            verdict = f"unlikely ({p:.1%})" if p < 0.05 else f"possible ({p:.0%})"
            unclear = unclear or p >= 0.05
        lines.append(f"{title:28}{shown[0]:>10}{shown[1]:>10}   {verdict}")
    lines += ["", "By task, hidden tests pass:"]
    for n in tasks:
        won = [[r["hidden"] for r in x["runs"] if r["task"] == n] for x in (a, b)]
        mark = "  <-" if sum(won[0]) / len(won[0]) != sum(won[1]) / len(won[1]) else ""
        lines.append(f"  {n:26}{sum(won[0])} of {len(won[0])}   {sum(won[1])} of {len(won[1])}{mark}")
    lines.append("\nAverages give each task the same weight; for time and tokens they are geometric.")
    if unclear:
        lines.append('"possible" means: too few runs to tell. Repeat with a larger --repeat before you decide anything.')
    return "\n".join(lines) + "\n"


def setting(text):
    key, _, value = text.partition("=")
    try:
        return key, json.loads(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not like max_repairs=1: {text}") from None


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--check", action="store_true", help="prove that the hidden tests work, without a model")
    p.add_argument("--compare", nargs=2, type=Path, metavar=("A", "B"), help="compare two saved results")
    p.add_argument("--rejudge", metavar="NAME", help="run changed hidden tests on saved results, without the agent")
    p.add_argument("--name", help="run the tasks and save the results under this name")
    p.add_argument("--tasks", nargs="+", default=(), help="only these")
    p.add_argument("--repeat", type=int, default=3)
    p.add_argument("--parallel", type=int, default=4, help="jobs at once; compare only results with the same number")
    p.add_argument("--set", nargs="+", type=setting, default=(), metavar="KEY=NUMBER", help="try other [limits], such as coding_thinking=4000")
    p.add_argument("--image", default="agent-sandbox:latest")
    p.add_argument("--replace", action="store_true", help="overwrite results of the same name")
    p.add_argument("--folder", type=Path, default=HERE, help="where tasks/ and hidden/ are")
    p.add_argument("--results", type=Path, default=HERE / "results")
    args = p.parse_args()
    if args.compare:
        print(compare(*(json.loads(f.read_text()) for f in args.compare)), end="")
    elif args.check:
        sys.exit(0 if check(args.image, load_tasks(args.folder.resolve(), args.tasks)) else 1)
    elif args.rejudge:
        rejudge(args)
    elif args.name:
        if args.repeat < 1 or args.parallel < 1 or "/" in args.name:
            p.error("--repeat and --parallel start at 1, and --name is a plain file name")
        run(args, load_tasks(args.folder.resolve(), args.tasks))
    else:
        p.error("choose --check, --name, --rejudge or --compare")


if __name__ == "__main__":
    main()
