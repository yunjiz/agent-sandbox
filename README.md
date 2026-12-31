# Agent sandbox
[![Tests](https://github.com/yunjiz/agent-sandbox/actions/workflows/tests.yml/badge.svg)](https://github.com/yunjiz/agent-sandbox/actions/workflows/tests.yml)

Sends coding tasks to OpenCode and a local Qwen4 model. Every job runs in its own
disposable container, and its result is re-tested before it counts as a success.

```
agentctl / Open WebUI -> dispatcher -> SQLite queue -> sandbox (OpenCode) -> model proxy -> vLLM
                      |                                         '-> package proxy -> npm, PyPI
                      |                                         '-> internet proxy -> websites (optional)
                      '-> clean sandbox, packages only: original tests -> verdict -> GitHub pull request (optional)
```

For the architecture, workflow diagrams and design decisions, read the [deep dive](docs/deep-dive.md).

## Requirements
Linux, Docker 28+, Python 3.12+, [OpenCode](https://opencode.ai), and a model called
`qwen4-35b` served by vLLM on port 8000. For another model, edit `image/opencode.jsonc`
and `config.toml`. Built and tested on an NVIDIA DGX Spark (ARM64).

## Use
```
./setup.sh                                   # once: image, network, proxies, example repos
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m dispatcher               # or ./install-service.sh for the background
./agentctl submit durations "Fix the failing tests" --watch
./agentctl list | status ID | diff ID | log ID | cancel ID | stats | health
```
To ask for changes to a finished job, continue it: `./agentctl submit --follow ID "Also add a --json option"`.
The agent keeps the conversation and its earlier work, including work that failed its tests or was cut off.

If the tests fail, the agent gets their output and tries again, up to `max_repairs` times per request
(2 by default, 0 turns this off). Each try is a job of its own, and only a result that passes becomes a
pull request. `cancel` stops the whole request.

Add your own repos in `config.toml`, then restart the dispatcher. Only committed code is
used, and your repo is never changed: read the result with `agentctl diff ID`.

If a repo needs packages, give it a `setup_command` such as `npm ci` or
`pip install -r requirements.txt`. To see what was downloaded: `docker logs agent-package-proxy`.

### GitHub pull requests
```
./agentctl github-token        # once: explains which token to create, then saves it
```
```toml
[repos.myproject]
github = "owner/name"          # instead of path
test_command = "npm test"
```
Each job starts from the newest code on GitHub. Work that passes the tests becomes a pull
request; if anything looks doubtful, such as edited tests, it is opened as a draft. For work that
failed the tests, or after an error, `./agentctl pr ID` opens one. Nothing is merged for you.

A follow-up adds one commit and a comment to the open pull request, and keeps any commits you
pushed to it. If its result is doubtful, the pull request becomes a draft until you mark it ready
(or, where GitHub has no drafts, its title starts with "[Check carefully]" until you remove that). After
a merge or close, a follow-up starts from the newest code and opens a new pull request. If its
tests fail, the pull request is left alone, and the next follow-up continues from the failed attempt.

The task and the agent's summary are shown in the pull request, so on a public repo anyone can read them.

**Before using a repo that has GitHub Actions secrets:** the pull request's branch is in your own
repo, so workflows triggered by pushes or pull requests run the agent's code with those secrets.
Remove the secrets or limit those workflows first.

### A default repo for new projects
Jobs that name no repo go to `default_repo`, so one shared repo can hold everything your agents make:
```
./agentctl submit "Create a Python project called wordfreq that ..."
```
To set this up, copy `monorepo-template/` into a new GitHub repo, then create `config.local.toml`
(git ignores it, so your settings stay yours):
```toml
default_repo = "playground"

[repos.playground]
github = "owner/agent-playground"
setup_command = "./check.sh --setup"
test_command = "./check.sh --test"
tests_path = ["check.sh", "projects/*/tests/**"]
own_tests = "required"
```
Each project lives in `projects/<name>/`. Agents get their rules from the template's `AGENTS.md`, and
`check.sh` tests only the projects a job changed. A new project has no earlier tests to protect it, so
`own_tests = "required"` makes the job fail unless the agent wrote tests and they pass.

### Open WebUI
Turn it on in `config.local.toml`, then restart the dispatcher:
```toml
[chat]
enabled = true
```
In Open WebUI, go to Admin Panel > Settings > Connections and add an OpenAI-compatible connection:
- URL: `http://host.docker.internal:8091/v1`
- Key: the contents of `data/chat-key`

Then choose the `coding-agent` model and describe a task. When it has finished, reply in the same chat to ask for changes. Send `help` to see the other commands.
Closing the chat, or pressing stop, does not stop the job; send `cancel` for that.

**Anyone who can use this model in Open WebUI can start jobs and open pull requests.** Keep the model
private to people you trust. If Open WebUI is on the internet, put a second login in front of it.

### Research
Choose the `research-agent` model in the same connection and ask a question, or use the command line:
```bash
./agentctl research --watch "Compare gVisor and Firecracker on ARM64"
```
The agent searches the web, opens pages and answers with its sources. Reply in the same chat to ask more.
It can reach any public website, so it never gets a repo: a web page could trick it into leaking one.
Everything in that chat could leak the same way, so do not paste secrets into it.

Searches go to [Exa](https://exa.ai), an outside company, without an account or key; it may limit heavy use.
The answer ends with the websites the agent really opened. If a source is not among them, the agent only
saw it in search results. `research = false` under `[sandbox]` turns research off.

### Internet access
Set `internet` for a repo in `config.toml`. `agentctl sites ID` lists the sites a job used or tried.

| Level | The agent can reach | Use for |
|---|---|---|
| `"packages"` (default) | Downloads from npm and PyPI | Private code |
| `"allowlist"` | Also the sites in `allowed_sites`, e.g. `["github.com", "*.github.com"]` | Specific downloads or docs |
| `"full"` | Web search and any public website | Code that is already public |

A site that accepts uploads, such as GitHub, can be used to leak code even from an allowlist.
The check never gets this access, so tests that need a live website will fail there.

## Code, in reading order
| File | What it does |
|---|---|
| `dispatcher/store.py` | The queue: one SQLite table, so jobs survive restarts |
| `dispatcher/engine.py` | Schedules, runs, watches and checks jobs |
| `dispatcher/results.py` | Reads the sandbox's files, which are never trusted |
| `dispatcher/__main__.py` | The HTTP API |
| `dispatcher/github.py` | Fetches code and opens pull requests; the only user of the GitHub token |
| `proxy/packages.conf` | Read-only npm and PyPI mirrors |
| `proxy/internet.py` | Optional access to websites, per job |
| `dispatcher/chat.py` | Makes jobs available as a chat model |
| `image/run-task.sh` | What happens inside a sandbox |
| `image/instructions.md` | What every agent is told about how its work is checked |

## How a job ends
| Status | Meaning |
|---|---|
| `succeeded` | The original tests pass on the agent's changes |
| `tests_failed` | It made changes, but the tests fail |
| `no_changes` | It finished without changing anything |
| `failed` | Crash, out of memory, too much output, or a lost sandbox |
| `timed_out` / `stuck` | Used all its time / showed no activity |
| `cancelled` | You stopped it |

## Design decisions
- **The container is the safety boundary.** OpenCode approves its own actions, so the
  sandbox has no general internet by default, no host access, no secrets, and limits on memory, CPU and processes.
- **The dispatcher decides success, not the agent.** Tests are restored to the originals and
  run in a second container. Code under test could still fool its own tests, so review the diff.
- **Package mirrors, not an internet proxy.** Sandboxes can only download from npm and PyPI.
  Uploads, query strings and credentials are dropped, so a tricked agent has little way to
  leak code. npm also skips releases under 3 days old, as hijacked packages are often caught by then.
- **Internet access belongs to one job.** Each job gets its own password for the proxy, which
  stops working when the job ends. The proxy refuses private addresses, checking the address a
  name really points to, so even `"full"` cannot reach your home network or this machine.
- **Result files are hostile input.** The agent could replace one with a link to a private
  file, so links and pipes are refused and sizes are capped.
- **Repairs change nothing about the check.** The agent may try again, but the dispatcher still decides, with
  the original tests. Each retry and its place in the queue are saved together with the failed result, so a crash
  neither loses nor repeats one.
- **Follow-ups are checked against the original code**, not the previous turn. Otherwise an agent could
  weaken a test in one turn and be judged by it in the next. This also means tests you edit yourself in an
  open pull request are put back for the check; merge them to `main` first if a follow-up needs them.
- **Saved conversations are only read inside a sandbox.** The dispatcher just copies the file.
- **The agent never sees the GitHub token.** The dispatcher pushes exactly the files that were tested,
  as one commit per job on a branch of its own. It never forces a push, never touches `main`, and refuses changes
  to `.github/`, because workflows run with the repo's secrets.
- **Agent text is shown, not trusted.** In pull requests and chats it is shown as code, so it
  cannot mention people, close issues or load images.
- **The chat has its own key and address.** They only allow chatting, and the address is reachable by
  containers on this machine, not by your network. The hidden requests chat apps send for titles and
  tags never start a job.
- **Restarts do not lose work.** Sandboxes run apart from the dispatcher, which reconnects to
  them. If one is gone, the job is retried up to `max_attempts`.
- **Jobs wait instead of failing** when memory is low or the model is down.
- **SQLite, not Redis:** one machine and two jobs at a time do not need another server.

## Known limits
- A `setup_command` must work with only npm and PyPI, because the check repeats it. Packages that
  fetch files from elsewhere (GitHub, browser downloads, apt) fail, as do lockfiles with direct file links, such as those from uv or Yarn 1.
- Package names an agent requests are visible to npm and PyPI. pip has no minimum release age.
- The internet proxy only sees site names, not what is sent over HTTPS. Programs that ignore
  proxy settings cannot connect, and only ports 80 and 443 work (so git needs `https://`).
- A job's disk use is only partly limited, and containers share the host's kernel.
- Anyone who controls the dispatcher effectively controls this machine, because it uses Docker.
  Keep it on 127.0.0.1 and keep `data/token` private.

## Tests
```
.venv/bin/pip install -r requirements-dev.txt
docker build -t agent-sandbox:fake tests/fake-agent && .venv/bin/pytest -n 6
```
GitHub runs all tests for every pull request, with the scripted agent and a stand-in for the model
(`tests/fake-model.py`), on its own machines.

To test a change without touching a running dispatcher, work in a separate git worktree and build
images under other names. Do not run `setup.sh` there: it would point the shared proxies at that folder.
```
cp <main folder>/image/opencode image/
docker build -t agent-sandbox:mine image
docker build -t agent-sandbox:mine-fake --build-arg BASE=agent-sandbox:mine tests/fake-agent
export TEST_INTERNET_DIR=<main folder>/data/internet   # the folder the running proxy uses
TEST_IMAGE=agent-sandbox:mine-fake .venv/bin/pytest -n 4 --ignore tests/test_internet.py --ignore tests/test_packages.py
TEST_IMAGE=agent-sandbox:mine .venv/bin/pytest -n 4 tests/test_internet.py tests/test_packages.py
```

## License
MIT, see [LICENSE](LICENSE).
