# Agent sandbox
[![Tests](https://github.com/yunjiz/agent-sandbox/actions/workflows/tests.yml/badge.svg)](https://github.com/yunjiz/agent-sandbox/actions/workflows/tests.yml)

Sends coding tasks to OpenCode and a local Qwen4 model. Every job runs in its own
disposable container, and its result is re-tested before it counts as a success.

```
agentctl / Open WebUI -> dispatcher -> SQLite queue -> sandbox (OpenCode) -> model proxy -> vLLM
                      |                                         '-> package proxy -> npm, PyPI, ...
                      |                                         '-> internet proxy -> websites (optional)
                      '-> clean sandbox, packages only: original tests -> verdict -> GitHub pull request (optional)
```

For the architecture, workflow diagrams and design decisions, read the [deep dive](docs/deep-dive.md).
For what was added since, such as follow-ups, repairs, web research and reviews, read [the new features](docs/features.md).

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
After the first installation, update with `./update.sh`: it lets running jobs finish, starts no new ones meanwhile, gets the
newest version and restarts the dispatcher. `./agentctl pause` and `resume` do only that part.

To ask for changes to a finished job, continue it: `./agentctl submit --follow ID "Also add a --json option"`.
The agent keeps the conversation and its earlier work, including work that failed its tests or was cut off.

If something important is unclear, the agent asks instead of guessing, and the job ends as `needs_input`. Your reply continues it,
also days later. In a chat, answer with a number such as `2`, in your own words, or with `go` to let the agent decide.
For larger work, `/plan <task>` (or `submit --plan`) gives you a plan first. Reply to change it, and send `go` to have it built.
`ask_first = false` turns the questions off for a repo.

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
request; if anything looks doubtful, such as a changed `conftest.py`, it is opened as a draft. For work that
failed the tests, or after an error, `./agentctl pr ID` opens one. Nothing is merged for you.
The agent writes the title from what it changed.

**Breaking changes.** If the original tests fail, but the agent changed existing tests and its versions pass, the pull request
opens as usual. It and the chat say that the original tests fail, and name the tests that were edited or deleted. The reviewer
is told as well and checks whether your request called for it. It can miss things, so look at those tests before you merge.

A follow-up adds one commit and a comment to the open pull request, and keeps any commits you
pushed to it. If its result is doubtful, the pull request becomes a draft until you mark it ready
(or, where GitHub has no drafts, its title starts with "[Check carefully]" until you remove that). After
a merge or close, a follow-up starts from the newest code and opens a new pull request. If its
tests fail, the pull request is left alone, and the next follow-up continues from the failed attempt.

The task and the agent's summary are shown in the pull request, so on a public repo anyone can read them.

**Before using a repo that has GitHub Actions secrets:** the pull request's branch is in your own
repo, so workflows triggered by pushes or pull requests run the agent's code with those secrets.
Remove the secrets or limit those workflows first.

### Reviews
A second agent reviews every new pull request once. It never sees the coding agent's conversation, looks for what tests
miss, and then tries to disprove its own findings. It does not run the tests: the check and your CI do that. What survives is posted on the pull request, with an example of what
goes wrong. A review never blocks, approves, merges or fixes anything: you decide.

| In the chat | On the command line | What it does |
|---|---|---|
| `fix 1 3`, `fix high` or `fix all` | `./agentctl fix ID 1 3` | The coding agent checks and fixes these findings in the same pull request |
| `review` | `./agentctl review ID` | Reviews the newest version, for example after a fix |
| `review <link>` | `./agentctl review LINK` | Reviews any pull request your token can read, and shows the result only to you |
| `post` | `./agentctl post ID` | Puts that review on GitHub |

You can keep chatting during an automatic review. Its result goes on the pull request and into the next reply in that chat,
and `status` shows it too. If new commits arrive during a review, it begins again on the newest version.

A review takes at most 10 minutes. Findings that could not be checked a second time by then are kept, and marked "not
double-checked". Under `[limits]`, `review_timeout_s` changes the time, and `review_thinking` how long the model may think
before each step. `coding_thinking` does the same for coding jobs.

Set `review = "manual"` for a repo to review only when you ask, or `"off"`. `post` works for the repos in your config. To
allow more, add `review_repos = ["owner/name"]` at the top of `config.local.toml`, and give your GitHub token access to them.

**Reviews appear under your GitHub account**, because they use your token. Each one says that an AI wrote it.
The reviewer gets no websites, whatever the repo's `internet` setting, as the code may come from a stranger.

### A default repo for new projects
Jobs that name no repo go to `default_repo`, so one shared repo can hold everything your agents make:
```
./agentctl submit "Create a Python project called wordfreq that ..."
```
To set this up, copy `monorepo-template/` into a new GitHub repo, then create `config.local.toml`
(git ignores it, so your settings stay yours; it can also hold your own `[limits]`):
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

### Work in several repos
One message can ask for work in more than one repo: "fix the login bug in webshop, meanwhile add a --json option to tools". The
model splits it, and each repo gets its own job, sandbox and pull request. They run at the same time and do not see each other's
work. To go on with one of them, name it: `webshop: also log the failures`. Without a name, `status`, `diff` and `cancel` are about all.

To let jobs change any of your GitHub repos, set this at the top of `config.local.toml` and restart:
```toml
more_repos = ["your-name/*"]     # or single ones: "your-name/webshop"
```
Your GitHub token must have access to them as well: edit it at https://github.com/settings/personal-access-tokens. These repos need
no section of their own. Forks are left out unless you list them by name, and a one-word name needs a clear form, such as
`you/go`, `go: ...` or "the go repo". Nothing is tested here for them, so their pull requests are drafts that wait for the repo's own CI and for you.
Add a section with a `test_command` for the repos you use often.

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

**Without the next step, anyone who can use this model in Open WebUI counts as you** and can start jobs and open pull requests. Keep
the model private. If Open WebUI is on the internet, put a second login in front of it.

### Several users
Open WebUI can tell the dispatcher who sent a message, in a signed header. Then every job has an owner, and nobody can see, continue
or stop the jobs of somebody else. Guests connect their own GitHub account. Their jobs use only that account, never yours.

1. In `config.local.toml`, add `users = true` under `[chat]` and restart the dispatcher. It creates the secret `data/user-key`. Until
   step 2 is done, the chat answers with an error, because nobody is signed.
2. Create the Open WebUI container again with the options it had before, including its data volume, and these two more:
   ```sh
   -e ENABLE_FORWARD_USER_INFO_HEADERS=true -e FORWARD_USER_INFO_HEADER_JWT_SECRET="$(cat data/user-key)"
   ```
3. Send any message to `coding-agent`. The reply shows your Open WebUI id. Add `owner = "<that id>"` under `[chat]` and restart the
   dispatcher. You have all your repos and earlier jobs again, and everybody else is a guest.
4. Register a GitHub App, so that guests can connect their accounts: open https://github.com/settings/apps/new and fill in
   - **Name:** anything that is free, for example `yourname-agents`. **Homepage URL:** the address of your project.
   - **Expire user authorization tokens:** on. **Enable Device Flow:** on. **Webhook > Active:** off.
   - **Repository permissions:** `Contents` and `Pull requests`, both "Read and write". Nothing else.
   - **Where can this app be installed:** "Any account".

   It needs no client secret and no private key. Put its name, as in its address `github.com/apps/<name>`, and its Client ID under
   `[chat]`, and restart the dispatcher:
   ```toml
   github_app = "yourname-agents"
   github_client_id = "Iv23..."
   ```

A guest then sends `/connect`, enters the code it shows on github.com, and chooses the repos that the app may use. `/repos` lists them,
`/repo <name>` chooses the one to use if a message names none, and `/disconnect` deletes their tokens and copies of code here. These
repos have no `test_command`, so their pull requests are drafts that wait for the repo's own CI. Their agents have full internet access.

**Do not invite anybody yet.** Limits for each user and a way to block one are still missing.

`agentctl` and the admin page are for you, who run the machine. They show the jobs of all users. You can stop a guest's job there, but not
go on with it, because that would act in their name on GitHub. Tell guests that you can see their jobs and code. Open WebUI sends the signed header
to all its model connections, so only add connections you trust while this is on.

### Admin page
`./agentctl admin` shows the address and the token to sign in with. The page lists what needs you (questions, plans, failures and
review findings), what is running, and the last 30 days. You can start, stop, continue and answer jobs there, and it warns two
weeks before the GitHub token expires.

![The admin page with made-up jobs](docs/admin-page.png)

It is only served on 127.0.0.1, never on the chat's address. From another computer, use `ssh -L 8090:127.0.0.1:8090 you@this-computer`.
To try it with made-up jobs and no Docker: `.venv/bin/python -m dispatcher.demo`.

### Shutdowns, reboots and backups
While an agent works, its files and conversation are saved every 2 minutes (`checkpoint_s`). If its sandbox is cut off, by a reboot
or a power failure, the same job goes on from there in a new sandbox. After 5 reboots it is given up. A review simply begins again.

For this to happen by itself after a reboot, three things must start with the computer:
- **The dispatcher:** `sudo loginctl enable-linger $USER`. Otherwise it waits until you log in.
- **The proxies:** they do, unless you stopped them.
- **The model:** if it runs in Docker, `docker update --restart unless-stopped <container>`. Until it answers, jobs wait.

The job database is copied to `data/backups/` once a day, and the newest 7 copies are kept. They are on the same disk, so
they help against mistakes but not against a broken disk. Copy the folder elsewhere if the history matters to you.

### Questions and web research
Ask `coding-agent` a question instead of describing a change, and it replies with a formatted answer and opens no
pull request. If the repo has `internet = "full"`, it can also search the web and open pages first. For example:

> Compare gVisor and Firecracker on ARM64, with sources.

Under the answer you see which websites it really opened. A source that is not listed there was only seen in search
results. Searches go to [Exa](https://exa.ai), an outside company, without an account or key; it may limit heavy use.

### Internet access
Set `internet` for a repo in `config.toml`. `agentctl sites ID` lists the sites a job used or tried.

| Level | The agent can reach | Use for |
|---|---|---|
| `"packages"` (default) | Packages from npm, PyPI, Maven, Go and crates.io | Private code |
| `"allowlist"` | Also the sites in `allowed_sites`, e.g. `["github.com", "*.github.com"]` | Specific downloads or docs |
| `"full"` | Web search and any public website | Code that is already public |

A site that accepts uploads, such as GitHub, can be used to leak code even from an allowlist. A web page can also
contain text that tricks the agent into doing that, so do not paste secrets into a chat that can reach the web.
Python, Node, Go, Rust, Java (Maven and Gradle), C and C++ are installed in the sandbox. Others are not, and an agent that installs
one itself gains nothing: the check runs in a new sandbox that does not have it.

The check never gets this access, so tests that need a live website will fail there.

## Code, in reading order
| File | What it does |
|---|---|
| `dispatcher/store.py` | The queue: one SQLite table, so jobs survive restarts |
| `dispatcher/engine.py` | Schedules, runs, watches and checks jobs |
| `dispatcher/results.py` | Reads the sandbox's files, which are never trusted |
| `dispatcher/__main__.py` | The HTTP API |
| `dispatcher/review.py` | Reviews: which findings to keep, how to show, post and fix them |
| `dispatcher/github.py` | Fetches code and opens pull requests; the only user of GitHub tokens |
| `dispatcher/accounts.py` | The GitHub accounts of other users: connecting, renewing tokens, their repos |
| `proxy/packages.conf` | Read-only mirrors of npm, PyPI, Maven, Go and crates.io |
| `image/languages/` | Settings that make Maven, Gradle and Cargo use those mirrors |
| `proxy/internet.py` | Optional access to websites, per job |
| `dispatcher/chat.py` | Makes jobs available as a chat model |
| `dispatcher/users.py` | Who is asking: checks the user that Open WebUI signed |
| `dispatcher/split.py` | Which repos a message is about, and what to do in each |
| `dispatcher/admin.py`, `dispatcher/static/` | The admin page: signing in, what it shows, and the page itself |
| `image/run-task.sh` | What happens inside a sandbox |
| `image/run-review.sh` | The same for a review: find problems, then try to disprove them |
| `image/instructions.md` | What every agent is told about how its work is checked |
| `image/ask.md`, `image/plan.md` | When to ask you something, and how to write a plan |

## How a job ends
| Status | Meaning |
|---|---|
| `succeeded` | The original tests pass on the agent's changes, or the agent changed existing tests and its versions pass (you are told) |
| `tests_failed` | It made changes, but the tests fail |
| `needs_input` | The agent asked you something. Reply, and it goes on |
| `no_changes` | It finished without changing anything, for example because it answered a question |
| `failed` | Crash, out of memory, too much output, or a lost sandbox |
| `timed_out` / `stuck` | Used all its time / showed no activity |
| `cancelled` | You stopped it |

## Design decisions
- **The container is the safety boundary.** OpenCode approves its own actions, so the
  sandbox has no general internet by default, no host access, no secrets, and limits on memory, CPU and processes.
- **The dispatcher decides success, not the agent.** The original tests run in a second container,
  and so do the agent's versions if it changed any. The names of changed tests come from the dispatcher's own diff. Code under test could still fool its own tests, so review the diff.
- **Package mirrors, not an internet proxy.** Sandboxes can only download from npm, PyPI, Maven Central,
  Gradle's plugin site, Go's mirror and crates.io.
  Uploads, query strings and credentials are dropped, so a tricked agent has little way to
  leak code. npm also skips releases under 3 days old, as hijacked packages are often caught by then.
- **Internet access belongs to one job.** Each job gets its own password for the proxy, which
  stops working when the job ends. The proxy refuses private addresses, checking the address a
  name really points to, so even `"full"` cannot reach your home network or this machine.
- **Result files are hostile input.** The agent could replace one with a link to a private
  file, so links and pipes are refused and sizes are capped.
- **A failing original test does not block a breaking change.** Only a person or a reviewer can tell an intended change from
  a weakened test, so the dispatcher reports it instead of guessing. A script that your `test_command` starts and that
  `tests_path` names, such as `check.sh`, is not a test: the original is always used.
- **Repairs change nothing about the check.** The agent may try again, but the dispatcher still decides, in the same
  way. Each retry and its place in the queue are saved together with the failed result, so a crash
  neither loses nor repeats one.
- **The reviewer is not trusted either.** Its findings must name a real file and survive a second look in a new conversation. Their
  text is disarmed before it is shown or posted, and reaches the coding agent only when you send `fix`, or as a note marked as
  unverified. The repo's own `AGENTS.md` is ignored in a review, because the pull request could have changed it.
- **Follow-ups are checked against the original code**, not the previous turn. Otherwise an agent could
  weaken a test in one turn, and nobody would be told in the next. Tests you edit yourself in an open pull request
  are therefore listed as changed too, until you merge them.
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
  them. If one is gone, the job goes on from its last checkpoint, up to `max_attempts` times, not counting reboots. A
  checkpoint comes from the sandbox, so it is treated like any other result: opened only by git and OpenCode, and checked at the end.
- **Secrets are looked for before anything is pushed.** If the changes seem to contain a private key or a well-known kind
  of token, nothing is sent, and you are told the file but not the secret. In the task and the summary it is cut out. This
  finds known formats, not passwords in general.
- **Jobs wait instead of failing** when memory is low or the model is down.
- **SQLite, not Redis:** one machine and two jobs at a time do not need another server.

## Known limits
- A `setup_command` must work with only the package mirrors, because the check repeats it. Packages that
  fetch files from elsewhere (GitHub, browser downloads, apt) fail, as do lockfiles with direct file links, such as those from uv or Yarn 1.
- Package names an agent requests are visible to the package sites. Only npm has a minimum release age.
- Go modules that Google's mirror does not know yet cannot be used, see `proxy/packages.conf`. Maven and Gradle wrappers
  (`mvnw`, `gradlew`) do not work, because they download Maven or Gradle again.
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

### How good is it?
`evals/` holds 16 tasks with tests that the agent never sees. Run them before and after a change of the model, the
instructions or the limits, and compare: see [evals/README.md](evals/README.md).

## License
MIT, see [LICENSE](LICENSE).
