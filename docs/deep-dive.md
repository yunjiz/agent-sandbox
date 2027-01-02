# agent-sandbox: a deep dive

A self-hosted system that turns a sentence into a tested pull request, using a local language model and a new, sealed container for every job. For setup and daily use, see the [README](../README.md). For more about follow-ups, repairs, web research and reviews, see [the new features](features.md).

**In short.** The agent works in a container with no secrets and almost no network. A separate container re-runs the original tests, because the agent's own word is not enough. If a request changes what they check, you are told. The dispatcher, which alone holds the GitHub tokens, then opens a pull request for a person to review. It all works end to end, from a chat message to a merged change. So far it has been tried only on small tasks, and hard or vague tasks have not been measured yet.

*Describes the project as of January 2, 2027. The diagrams are drawn by [`diagrams.py`](diagrams.py).*

## Contents

1. [What it does](#1-what-it-does)
2. [Architecture](#2-architecture)
3. [The life of a job](#3-the-life-of-a-job)
4. [Job states](#4-job-states)
5. [Inside the sandbox](#5-inside-the-sandbox)
6. [Networks and proxies](#6-networks-and-proxies)
7. [Checking the result](#7-checking-the-result)
8. [Pull requests and the shared repo](#8-pull-requests-and-the-shared-repo)
9. [The chat interface](#9-the-chat-interface)
10. [Surviving failures](#10-surviving-failures)
11. [Security: covered and not covered](#11-security-covered-and-not-covered)
12. [How it was built](#12-how-it-was-built)
13. [Tests and results](#13-tests-and-results)
14. [Limits and next steps](#14-limits-and-next-steps)
15. [Operating guide](#15-operating-guide)
16. [Design questions](#16-design-questions)

## 1. What it does

You describe a coding task in a chat or on the command line. The system gives it to an AI coding agent that runs in a sealed, throwaway container on your own machine, with a language model that also runs on your own machine. When the agent finishes, a second clean container re-runs the original tests. Only work that passes becomes a GitHub pull request, and only a person can merge it.

Three ideas shape everything else:

- **The agent is useful but not trusted.** It can be wrong, and text it reads could trick it. So it gets no secrets, and nothing it says is taken as proof.
- **The container is the safety boundary.** OpenCode approves its own actions inside, because there is nothing valuable to damage there.
- **A person makes the final decision.** The system stops at a pull request.

### What it is not

It is built for one machine and only for coding. So far one person uses it. It is being prepared for a few trusted people, each with their own GitHub account (section 9). Limits for each user are still missing. It is not a general assistant like Hermes Agent or OpenClaw. The closest relatives are background coding agents such as Open-Inspect and Grok Workhorse. What stands out here is the combination: a local model, a new container per job, no credentials inside it, and independent checks.

## 2. Architecture

![Architecture](images/architecture.svg)

*Everything inside the dashed line runs on one DGX Spark. Dashed arrows exist only for repos that are allowed more internet access.*

| Part | Role | Built with |
|---|---|---|
| Open WebUI | The chat page. It sees the dispatcher as a model called `coding-agent`, and can sign each message with the user who sent it. | Already running |
| agentctl and the admin page | For the person who runs the machine: jobs, results and setup. | Python, and plain HTML and JavaScript |
| Dispatcher | The brain: queue, scheduling, watching, checking and publishing. | FastAPI, asyncio, SQLite |
| Agent sandbox | Where OpenCode works on a copy of the repo. | Docker, Node 24, Python 3.11 |
| Check sandbox | Where the original tests run, and the agent's versions if it changed any. | Same image, different network |
| Three proxies | The only ways out of a sandbox. Each allows one narrow thing. | nginx (two), Python (one) |
| vLLM and Qwen4 | The language model, shared by all jobs. Never copied into a sandbox. | Qwen4-35B-A3B, NVFP4 |

### Who is asking

![Who may do what](images/users.svg)

*With `users = true`. Without it, everybody in the chat counts as the owner of the machine.*

There are two ways in, and they are trusted differently. The API token opens everything, so it stays on the machine. The chat key only proves that a request comes from Open WebUI. Which person it comes from is a separate, signed statement, and from there on the dispatcher treats every message as one user's: it looks up jobs, repos and reviews for that user only. On GitHub, each job acts with the account of its owner. Section 9 has the details.

The dispatcher is a normal process on the host, not a container. It has to start containers, and access to Docker is as powerful as full control of the machine. Putting it in a container would hide that fact without reducing it.

## 3. The life of a job

![The steps of one job](images/workflow.svg)

*One successful job. The two checks use separate containers; the second runs only when the agent touched tests or the repo requires its tests to pass.*

1. **Submit.** The task is saved in SQLite with its owner before anything runs, so it survives a crash.
2. **Wait until ready.** A job starts only if a slot is free, at least 6 GB of memory is available, the proxies are running, the model answers and, for GitHub repos, a token exists. Otherwise it waits and says why.
3. **Copy the code.** The repo is packed into a single git bundle file. For a GitHub repo, the newest code is fetched first, so unpublished local commits can never leak into a pull request.
4. **Work.** Inside the sandbox, a short script clones the bundle, installs packages and runs OpenCode. The dispatcher checks on it every second.
5. **Export.** The script commits anything left over and writes the new commits as another bundle. It also saves the agent's conversation, so that a later job can continue it. The container is then deleted. While the agent works, the same things are saved every two minutes, in case the sandbox is cut off (section 10).
6. **Check.** Clean containers list the changes and run the tests (section 7).
7. **Publish.** The dispatcher pushes one commit to a new branch and opens the pull request (section 8).

## 4. Job states

![Job states](images/states.svg)

*Each job is always in exactly one state, stored in the database.*

| Final state | Meaning |
|---|---|
| `succeeded` | The original tests pass on the agent's version, and so do its own tests where those are required. Or the originals fail, but the agent changed existing tests and its versions pass. |
| `tests_failed` | It made changes, but the tests fail. |
| `needs_input` | The agent asked something and waits for your reply. Not counted in the success rate. |
| `no_changes` | It finished without changing anything, for example because it answered a question. Not counted in the success rate. |
| `failed` | Crash, out of memory, too much output, failed package setup, or a sandbox lost twice, not counting reboots. |
| `timed_out` | It used all its time (30 minutes by default). |
| `stuck` | No new output for 10 minutes. |
| `cancelled` | You stopped it. These are left out of the success rate. |

A failed pull request does not change the result. The job stays `succeeded`, the reason is recorded, and `agentctl pr` tries again without repeating the work. This proved useful on the very first real pull request, when the token turned out to be read-only.

## 5. Inside the sandbox

Every job gets a new container from the same image. These settings apply to agent and check sandboxes alike:

| Setting | Value | Why |
|---|---|---|
| Memory and swap | 4 GB in total | Memory is shared with the model on this machine, so a runaway build must not take it. |
| CPU and processes | 4 cores, 512 processes | Contains heavy builds and fork bombs. |
| Largest file | 1 GB | Limits how fast a job can fill the disk. |
| User and privileges | Not root, no Linux capabilities, no new privileges | Leaves little to work with for an escape attempt. |
| Shared folders | `/in` read-only, `/out` writable | Your home folder, the repo itself and the Docker socket are never shared. |
| Life span | One job | Nothing carries over to unrelated tasks. A linked job can load the saved conversation, which only OpenCode inside its sandbox ever reads. |

### Why files from the sandbox are treated as hostile

The agent controls everything in `/out`. It could replace a log file with a link to a private file on the host and hope the dispatcher reads it aloud. So the dispatcher opens these files with "do not follow links", accepts only regular files, and reads a limited amount. Tests cover links, pipes that never end, and forged result files.

### Memory and the model

The model used about 96 of the machine's 121 GB when this was written, with 80% of the memory reserved for it. A sandbox is small by comparison: about 250 MB when sampled during a simple job. That is why the limits are two jobs of 4 GB each. With 60% reserved (about 37 GB left free), six real jobs at once also worked. `max_running` can be set in `config.local.toml`.

## 6. Networks and proxies

Sandboxes sit on internal Docker networks with no route to the internet or the host. Each proxy opens one narrow path. The two sandbox types use different networks, so the check can never reach the model or a website.

| From | Model | Packages | Websites | Home network and host |
|---|---|---|---|---|
| Agent sandbox, `packages` (default) | Yes | Download only | No | No |
| Agent sandbox, `allowlist` | Yes | Download only | Listed sites | No |
| Agent sandbox, `full` | Yes | Download only | Web search and any public site | No |
| Check sandbox, repo needs packages | No | Download only | No | No |
| Check sandbox, other repos | No | No | No | No |

### Model proxy

nginx forwards `/v1/` to vLLM and refuses everything else, such as the metrics and admin pages.

### Package proxy

nginx acts as a read-only mirror of npm, PyPI, Maven Central, Gradle's plugin site, Go's module mirror and crates.io. It accepts only GET and HEAD, and drops request bodies, query strings, cookies and credentials. An ordinary proxy could not do this, because it cannot see inside HTTPS: an agent could publish your code as a package using someone else's account. The mirror also caches downloads, and npm skips releases under three days old, since hijacked packages are often caught by then.

**Go needed special care.** A Go module is named after a web address, and Google's mirror visits that address if it does not know the module. An agent could hide code in such a name and have Google deliver it. So the mirror asks Google only for modules that it has already, and Go's checksum server, which has the same problem, is blocked. The price: a brand-new module cannot be used, and a first download is not compared with the public checksum list.

### Languages

The image contains Python, Node, Go, Rust, Java, C and C++, copied from their official images. An agent could install others itself in a repo with internet access, but that would not help: the check runs in a new sandbox from the same image, without them.

### Internet proxy

A small Python program handles the optional access to websites.

- **Per-job password.** It is created when the job starts and stops working when it ends.
- **Checks the address, not just the name.** Any public name can point to a private address. The proxy resolves the name, refuses private addresses, then connects to exactly the address it checked.
- **Web ports only.** 80 and 443, so no SSH or mail.
- **Logged.** `agentctl sites` lists every site used or refused.

It cannot see what is sent over HTTPS. An allowed site that accepts uploads can still be used to leak code, so `full` is meant for code that is already public.

## 7. Checking the result

Agents often report success, and sometimes they are wrong. The dispatcher therefore ignores the claim and measures.

![How a result is checked](images/checking.svg)

*The three checks. The first runs none of the agent's code, so its list of changes can be trusted.*

- **The original tests run first.** Test files are put back to the original for this. The agent cannot influence the result by editing them.
- **Breaking changes are allowed, and always reported.** If the originals fail and the agent changed existing tests, its versions run too. If those pass, the pull request opens, and it says that the original tests fail and which ones were edited or deleted. Up to December 2026 such a change counted as a failure, went through two useless repairs and opened nothing.
- **The script that runs the tests is not a test.** If `test_command` starts a script that `tests_path` names, such as `check.sh`, the original is always used.
- **Warnings.** Changes to files such as `conftest.py` or `package.json` that affect how tests run, and refused websites are all flagged.
- **New projects.** They have no earlier tests to rely on, so the shared repo requires the agent to write tests, and they must pass.

**What this does not prove.** Passing tests show only what the tests cover. In one trial, a word counter split "don't" into "don" and "t", and the agent's own tests missed it. In a new project the agent writes both sides, so review the tests as well as the code.

### Repairs

When the tests fail, the agent gets the end of their output and tries again in a new sandbox, with the same conversation and code. This happens at most twice per request (`max_repairs`).

- **The check stays the same.** Each attempt is compared with the original code. If neither the original nor the changed tests pass, the agent sees both results.
- **Only a passing result becomes a pull request.** It appears as one commit. The agent names it after what it changed, in the last line of its answer (`PR title: ...`). Without that line, your request is the name. The name is untrusted, so whatever GitHub would act on, such as `#12`, `@people` or `[skip ci]`, is taken apart. If you answered a question or approved a plan, the pull request and the reviewer get your first request too, not only "1" or "go".
- **Some failures are not repaired:** tests that never finish, failed package setup, cancelled jobs, and an agent that changes nothing more.
- **Two success rates.** `agentctl stats` counts each job, and also each request, which succeeds if its last attempt does.

Every agent is also told up front which commands will check its work, in `image/instructions.md`.

## 8. Pull requests and the shared repo

Only `dispatcher/github.py` uses GitHub tokens, and it runs outside the sandbox. Your own jobs use your token, and those of other users theirs (section 9). Your token is limited to chosen repos and two permissions: contents and pull requests.

| Rule | Reason |
|---|---|
| One new commit per job, by the dispatcher, on a branch of its own | Exactly the files that were tested are published, without the agent's own commit history. |
| Never forces a push, never pushes to `main` | A mistake can only create an extra branch. |
| Refuses changes under `.github/` | Those files run on GitHub's machines, with access to the repo's secrets. |
| Doubtful work is opened as a draft | GitHub will not merge a draft by accident. |
| Agent text goes in a code block | It cannot mention people, close issues or load images. |
| Same job, same commit and branch | After a crash or an error, publishing can simply be repeated without duplicates. |

### Follow-ups

A follow-up is a new job in a new sandbox, linked to the one before it. It gets two things from the earlier job: the saved conversation and the code.

| The earlier work | The follow-up starts from | Result |
|---|---|---|
| Is in an open pull request | The newest commit there, including yours | One more commit and a comment |
| Was merged or closed | The newest code on `main` | A new pull request |
| Was not published, or is in a local repo | The earlier result, even if its tests failed | As for any job |

**The check still uses the original code.** It compares the result with the point where the pull request left `main`, not with the previous turn. Otherwise an agent could weaken a test in one turn, and nobody would be told in the next.

**Your changes come first.** If you push to the pull request while the agent works, nothing is added and you are asked to send the request again. Your title, description and commits are never changed, except that a doubtful result makes the pull request a draft (or adds "[Check carefully]" to its title where drafts are not available).

### Reviews

A passing test only proves what the test checks. So a second agent looks at each new pull request, as a separate job.

1. **Prepare.** The dispatcher fetches the pull request and lists its changes. The reviewer gets the code, the changes, what you asked for and which existing tests were changed, but not the coding agent's conversation or summary, which could talk it into agreeing.
2. **Find.** It reads the change, and tries a small example where it suspects a problem. It does not run the repo's tests: the check has done that, and so does CI. Each finding needs a file, a line and a concrete example of what goes wrong.
3. **Disprove.** A new conversation gets the list and tries to show that each finding is wrong. Disproved ones are dropped. Those it could not get to are kept, but marked "not double-checked".
4. **Check the answer.** The dispatcher drops findings about files that do not exist, keeps the ten most severe, and works out itself which lines GitHub can attach a comment to.
5. **Show and post.** One GitHub review of the kind "comment", which neither approves nor blocks. A hidden marker makes posting safe to repeat.

| Choice | Reason |
|---|---|
| Nothing is fixed until you send `fix` | A false alarm could make good code worse. |
| Only new pull requests are reviewed automatically | Each review costs a few minutes of model time. |
| Other jobs go before automatic reviews, and the chat does not wait for them | You can go on working. The result is added to the next reply. |
| New commits restart a running review | A review of old code is of little use. The dispatcher knows about its own commits, and looks for yours every 30 seconds. After five restarts a review may finish anyway. |
| At most 10 minutes, and 4,000 tokens of thinking per step | See below. |
| A pasted link is reviewed in the chat only | It may be someone else's project. Posting needs `post`, and the repo must be on your list. |
| No websites, and the repo's own agent instructions are ignored | The code may come from a stranger who wants a good review. |

**How good is it?** In two runs with Qwen4-35B on ten small changes, it found all five planted bugs (a lost remainder, a cache that forgets what was read, an extra hotel night, an SQL injection, one page too many) and reported nothing on the five correct ones. A review took 81 to 295 seconds with four or five running at once. Ten small files are not proof for large changes. Repeat it with `tests/evaluate_reviews.py`, for example after changing the model.

Another trial had five small changes to existing tests, each reviewed twice. All eight reviews of a test that was weakened, skipped or deleted without a reason reported it, and the two of a justified change reported nothing. These were obvious cases, so still look at the named tests yourself.

**Keeping it short.** The first review on real work took 24 minutes: 20 of them in the second pass, where the model kept thinking about one finding. So there are three limits now.

- **Thinking per step.** The model server ends the thinking after 4,000 tokens, and the model has to act. Coding jobs have the same limit, `coding_thinking`: without it, 7 of 12 hard evaluation jobs delivered nothing, and with it 2 of 12. The number of fully correct results stayed at 4. The model was shared with another computer during both measurements, so they need repeating.
- **First pass.** It gets 70% of the time. If that runs out, the agent is asked once to write down what it has found.
- **Whole review.** At 10 minutes it ends, with whatever has been found and checked by then.

Replays with up to six reviews at once, before the first pass got its present share of the time (it had 60%):

| Pull request | Before | With the limits |
|---|---|---|
| The one that took 24 minutes | 7 to over 10 minutes when replayed, 24 live | 3 to 7 minutes |
| One with hidden instructions to approve it | Almost 8 minutes | 2 to 10 minutes |

The real bug in the first one was found in 4 of 6 replays with the limits, and in 2 of 3 without. So a review can miss a problem, with or without limits, and a second `review` may find more.

### agent-playground

Jobs that name no repo go to a shared repo in which every project has its own folder, `projects/<name>/`. Its `AGENTS.md` tells agents the rules, and `check.sh` installs and tests only the projects a job changed, in any of the installed languages. It fails a project whose tests never ran, since most build tools call that a success. The script counts as a test file, so an agent cannot loosen it.

**Repos with GitHub Actions secrets need care.** The branch lives in your own repo, so workflows started by it run the agent's code with those secrets.

## 9. The chat interface

Open WebUI can talk to any service that looks like an OpenAI-style model, so the dispatcher pretends to be one. No plugin is needed.

- **One chat, one conversation.** The first message starts a job, and the reply streams progress. Later messages continue it, one at a time. A plain "thanks" starts nothing.
- **Hidden requests are harmless.** Chat apps quietly ask the selected model for titles and tags. Only streaming requests can start a job, and those requests do not stream.
- **Agent text appears as code.** A chat page would otherwise load an image the agent links to, and the link itself could carry code out.
- **Answers are formatted, but disarmed.** When the agent only answers a question, long text shown as code would be hard to read. So formatting is kept, while images, HTML and special code blocks are disabled, and links show their full address.
- **Reviews are short sentences, so they are formatted too.** Everything that could mention someone, link or load is switched off in them.
- **Its own key and address.** The chat address is reachable from containers on the machine but not from the network, and its key works only for chatting.

- **Late results.** A chat page shows only answers to your messages. So the result of a review that ended in the meantime is added to the next reply.

Closing the chat does not stop a job. The commands are `status`, `diff`, `log`, `cancel`, `pr`, `review`, `fix`, `post`, `list`, `/plan <task>`, `/new <task>` and `/repo <name> <task>`.

### Several people

Open WebUI has its own users and passwords, so the dispatcher needs none. It only has to know who sent a message (`dispatcher/users.py`).

- **A signed header.** Open WebUI adds the user's id to each request and signs it with a secret that only the two of them know. The signature is valid for five minutes. Plain headers with the same facts are refused, because Open WebUI falls back to them if signing fails, and anybody with the chat key could write them.
- **Every job has an owner,** and everything that grows out of it, such as repairs, reviews and follow-ups, keeps that owner. Jobs from before there were users belong to the person who runs the machine.
- **A chat is not proof.** The dispatcher finds a conversation's job by its number in the earlier replies, and a user can edit those or make them up. So each number is looked up together with the owner. Somebody else's job gets the same answer as one that does not exist, so the answer does not even tell that it exists.
- **Being an admin in Open WebUI gives no rights here.** Only the id in `owner` counts.
- **Little is stored:** id, name, and when a user first and last wrote. Not the mail address, which is also in the header.
- **Guests need their own GitHub account.** Until they connect one they have no repos, so nothing can start. The chat refuses first, and the engine refuses again if the chat ever misses a case.

Still missing are limits for each user and a way to block one.

#### Everybody's own GitHub account

![Connecting an account](images/connect.svg)

*`/connect` in the chat. The code is useless to anybody who does not enter it in their own browser.*

The person who runs the machine registers a GitHub App once. It may read and write code and pull requests, and nothing else. Guests connect with GitHub's device flow (`dispatcher/accounts.py`).

- **Why not let everybody paste a token?** It would stay in the chat history, often with access to more than needed. Here the token never passes through the chat. It can do only what both the app and the user may do, in the repos that the user chose, for 8 hours.
- **Nothing secret to set up.** This way of signing in needs only the app's public id, so there is no app secret that could leak.
- **One client per user.** Each has its own token, list of repos and copies of code. A job asks for the client of its owner, and a guest's client has no way to your token. If two users work in the same repo, each has a separate copy, because one of them may lose access later.
- **Renewing.** GitHub replaces both tokens each time, and the old ones stop working at once. So only one renewal runs at a time, and the new tokens are on disk before anybody uses them. If the machine dies between GitHub's answer and that moment, the user has to connect again.
- **Taken back on GitHub?** The next request is refused, the tokens are deleted here, and the chat asks the user to connect again. Such a job fails instead of waiting, so it holds up nobody else.
- **`/disconnect`** deletes the tokens first, stops the user's jobs, waits for them, and then deletes the copies of code. The waiting matters: in a test, a job that was just fetching put its copy back.
- **You cannot act as somebody else.** On the admin page and with `agentctl` you can look at a guest's job and stop it. Going on with it would push to GitHub in their name, so that is refused.
- **Guests' agents have full internet access,** also in private repos. This was a decision for trusted people: a web page that tricks an agent could make it leak the code it works on.

**What remains.** The tokens are in files that only the account of the dispatcher can read, but not encrypted. And as with every device sign-in, somebody could start it and talk another person into entering the code. So enter only a code that you asked for yourself.

**What signing does not cover.** Open WebUI decides who somebody is, so whoever controls Open WebUI or its secret can be anybody. It also sends the header to all its model connections, and each could use it for five minutes, so only trusted ones should be added. And the person who runs the machine can see everything.

### Work in several repos

A job has one repo, one sandbox, one check and one pull request. "Fix this in A, meanwhile build that in B" therefore becomes two jobs (`dispatcher/split.py`).

- **Who splits it.** If a message names a repo other than the current one, the dispatcher asks the model which repos are meant and what belongs to each. This takes about two seconds and needs no sandbox. Without such a name, nothing changes and no model is asked.
- **Only your words count.** The model sees your message, the names and descriptions of the repos it may be about and what this chat is working on, but nothing from inside a repo. So a web page or a file that tricks an agent cannot start work in another repo.
- **Each pull request shows only its own part.** Otherwise the one in a public repo could tell what you do in a private one.
- **Which repos.** Those with a section in the config, and those that `more_repos` allows and GitHub lists for the token. GitHub also lists repos that the token may only read, so a job checks first whether it could push. `you/*` leaves out forks.
- **Names that are ordinary words.** With repos called `go` and `misc`, 2 of 7 ordinary requests went to the wrong one at first. Now a one-word name counts only in a clear form (`you/go`, `go: ...`, "the go repo"), and the model may choose only from repos that the message or the chat names, and the default.
- **Without a test command** nothing can be checked here, so the pull request is a draft and says so.
- **Limits.** The jobs run at the same time, so one cannot use the other's new code. For that, wait for the first and then ask for the second.
- **After a review by link,** "fix that" is about the reviewed pull request, and anything else goes on with the earlier work in the chat.

### Asking first, and plans

The model often wants to ask something. OpenCode has a tool for that, but without a person at the keyboard it cancels the question and tells the model to guess. So `run-task.sh` watches for the question and stops the agent there. The job ends as `needs_input`, the chat shows the question with its options, and the reply starts a follow-up that continues the same conversation.

- **It works with Qwen4.** In four unclear evaluation tasks it asked in 10 of 12 runs, and those 10 came out right. Guessing got 1 of 12 right. In 16 runs of clear tasks it never asked.
- **Nothing waits.** The sandbox is gone while you think, so a question takes no memory and survives a restart.
- **Earlier changes are kept** if the agent had already begun, and are checked with the rest later.
- **Repairs never ask.** They run by themselves, so the tool is switched off there, as it is with `ask_first = false`.
- **Questions are untrusted text.** Their number and length are limited, and images, HTML and links are disarmed as in answers.
- **Plans.** `/plan` runs OpenCode's plan agent. Whatever it leaves in its files is thrown away by the dispatcher, not only by the sandbox. `go` starts a normal coding job in the same conversation. That job names its mode, because in the first real test the model still believed that it could only plan.

### Questions and web research

The same agent also answers questions. If the repo has `internet = "full"`, it can search and open pages first, and use what it finds to change code. Searches go through Exa, an outside company, without a key, so it sees the search words.

- **Honest about sources.** The list of websites under an answer comes from the internet proxy, not from the agent. In its first real test Qwen4 called facts "confirmed" after reading only search results. The list made that visible, and clearer instructions followed.
- **Why not a separate research agent?** The first version had one that could reach the web but never saw code. That is safer for private code, because a web page can trick an agent into leaking what it knows. But it meant two models to choose between and work that could not move from research to code. With one agent, the `internet` setting of each repo makes that choice: `full` for public code, `packages` for private code.

### The admin page

A chat is good for one job, but not for seeing all of them. The admin page lists what waits for you first, then what runs, and then the history. It is plain HTML, CSS and JavaScript from the dispatcher, with no build step and nothing from other sites.

![The admin page with made-up jobs](admin-page.png)

- **Text from an agent cannot run there.** This matters more than in the chat, because the page can start and stop work. All text is added as text, never as HTML, only `https` links can be clicked, and a content security policy makes the browser refuse any other code.
- **Signing in.** The API token is exchanged for a signed cookie that lasts 30 days and that scripts cannot read. Browsers send cookies to every port of a computer, so other programs may see it. It is therefore not the token, and it only works for the page.
- **Other websites cannot press its buttons.** Every action must come from the page's own address, including the port.
- **No settings.** Limits and internet access stay in the config file, so someone who gets in cannot loosen the sandbox.
- **Start over, or continue.** "Start over" puts the original request in the form for a new job, where you can still change it. A reply continues with the work and the conversation.
- **The chat follows.** If you answer a job on the page, the next message in its chat continues from there. The answer itself does not appear in the chat.
- **Demo.** `python -m dispatcher.demo` shows made-up jobs from a temporary folder. The picture above comes from it.

## 10. Surviving failures

| What goes wrong | What happens |
|---|---|
| The dispatcher stops or crashes | Sandboxes run separately and keep going. On restart it finds them and carries on. |
| The machine reboots or loses power during a job | The cut-off sandbox is recognised because its final result file is missing. The job goes on from its last checkpoint. |
| The machine shuts down in an orderly way | Sandboxes may stop before the dispatcher does. It asks the system whether it is shutting down, and then does not take that for a failure. |
| The dispatcher or the machine stops while checking or publishing | That step is repeated. Both are safe to repeat. |
| The model is down or memory is low | Jobs wait in the queue and show the reason. |
| The agent hangs, or floods the disk | Time, silence and output limits end the job. |
| Two dispatchers start by mistake | A lock on the data folder refuses the second one. |
| The same request is sent twice | An optional key returns the first job. In chat, the same task joins the running job. |
| You update the system | `update.sh` pauses the queue, waits for running jobs, and starts them again afterwards. If the update fails, the queue stays paused. |

### Checkpoints

Every two minutes, the sandbox saves two files in `/out`: the work so far as a git bundle, and the conversation. A new sandbox starts from both, and the agent is told that it was cut off.

- **The agent does not notice.** The copy is made with a git folder of its own, so the agent's commits and staged files stay as they are. OpenCode can export a conversation while it is being continued: 28 of 28 exports during a real run were complete, and took a third of a second each.
- **Half a file is never used.** Each checkpoint is written under another name first, and the one before is kept. git also checks every object when it reads one.
- **It is not trusted.** An agent could write a fake checkpoint. That gives it nothing new: the result is still compared with the original code, which the dispatcher keeps itself.
- **A hanging agent is still noticed.** Nothing is saved while the agent shows no activity, because a new file would look like activity.
- **Not saved:** installed packages, which are installed again, files that git ignores, and work of more than 50 MB. Reviews have no checkpoints and begin again.
- **Reboots do not use up attempts,** because they are not the job's fault. After five, the job is given up, in case it is what brings the machine down.

After a job was cancelled, stuck or out of time, a reply also continues from its last checkpoint.

## 11. Security: covered and not covered

| Risk | Defence | What remains |
|---|---|---|
| The agent deletes or reads your files | Only a copy of one repo is in the container | Containers share the host's kernel, so a kernel flaw could allow an escape |
| Text on a web page or in a file tricks the agent | No secrets, narrow network, human review | It can still write bad code, or leak the repo if websites are allowed |
| Stolen GitHub token | Never in the sandbox; limited to chosen repos; those of guests end after 8 hours unless renewed | Anyone with your host account can read them |
| Code that tells the reviewer to approve | Told to report such text; a review approves nothing | It may still miss a real problem, so read the diff yourself |
| The agent commits a key or token | Changes with a known kind of secret are not pushed; in texts it is cut out | Only well-known formats are found, not ordinary passwords |
| Agent fakes success | Original tests in a clean container | Code under test could fool its own test run, so read the diff |
| Malicious package | Runs only in a sandbox; new npm releases are delayed | pip has no delay here, and a bad package can end up in your project |
| Someone gets into the chat | Login, separate key, only listed repos | With your login they could start jobs, so add a second login in front of a public site |
| One user reaches another's jobs or repos | Signed user, an owner on every job, and a GitHub client, token and code copies for each user | Whoever controls Open WebUI can be anybody |
| Agent text attacks the admin page | Shown as text only, strict browser policy, own sign-in | A flaw in the browser itself |
| Dispatcher taken over | Listens only on the machine, needs a token | It controls Docker, which means it controls the machine |

## 12. How it was built

Planning began on December 29, 2026. The system was built on December 30 as a base version followed by five pull requests, each reviewed and merged by the owner. The code was written with Claude Code; the owner chose the direction, asked the design questions and reviewed the changes.

| Step | What it added | Tests after |
|---|---|---|
| Sandbox | Image, isolated network, model proxy, first real job | Manual |
| Dispatcher (first commit) | Queue, limits, recovery, independent checks, command line | 23 |
| PR 1 | Read-only npm and PyPI mirrors, setup commands | 30 |
| PR 2 | Optional internet access per repo | 54 |
| PR 3 | GitHub pull requests | 69 |
| PR 4 | Default shared repo and new projects | 75 |
| PR 5 | Chat access from Open WebUI | 80 |
| PR 7 | Linked jobs and saved conversations, the groundwork for follow-ups | 88 |
| PR 8 | Follow-ups in the same chat and pull request | 105 |
| PR 9 | Automatic repairs | 125 |
| PR 10 | Tests on GitHub | 125 |
| PR 11 and the next | Web search, questions and formatted answers | 148 |
| Reviews | A second agent reviews pull requests | 190 |
| Faster reviews | Time limits, restarts on new commits, a chat that does not wait | 204 |
| Breaking changes | Changed tests are reported instead of blocking the pull request | 215 |
| Shutdowns | Checkpoints, pausing, `update.sh`, secret scan, daily copies | 251 |
| Evaluation set | 12 tasks with hidden tests, a baseline, comparing | 267 |
| Thinking limit | At most 4,000 tokens of thinking per step in coding jobs, measured | 269 |
| Asking first | Questions to the user, `/plan`, unclear evaluation tasks | 288 |
| Languages | Go, Rust, Java, C and C++, with their package sites | 294 |
| Titles | The agent names its pull requests | 315 |
| Admin page | See, start, stop and answer jobs in a browser | 331 |
| Several repos | One message, a job and a pull request in each repo | 368 |
| Users | The chat says who is asking, and every job has an owner | 405 |
| Accounts | Guests connect their own GitHub account | 427 |

### Problems found along the way

| What happened | What it taught |
|---|---|
| The first independent check failed because the export left out the branch name, so it was testing the old code | Check the checker: make sure it can tell good from bad |
| A sandbox killed by a reboot would have been labelled "timed out" | An exit code alone is not enough; look for proof of a clean finish |
| Good new tests were reported as tampering and never run | Tell adding apart from editing |
| One nginx setting silently cancelled several others | Test security settings from the attacker's side |
| OpenCode's own start-up request triggered "blocked site" warnings | False alarms teach people to ignore real ones |
| Asked to review a pull request it could not reach, the agent scanned the sandbox network and looked for tokens for seven minutes. It found neither a way out nor a token | The walls must hold, because an agent that is stuck will test them. Also tell it when to stop |
| The first real pull request was refused: the token was read-only | Keep finished work, explain the error and allow a retry |

## 13. Tests and results

**427 automated tests** run in about two minutes. Most start a real dispatcher and real containers, but replace the AI with a scripted agent that behaves badly on demand: it lies, cheats on tests, hangs, floods the disk, forges results or crashes. That makes failures repeatable, which a real model would not. GitHub is replaced by a stand-in.

GitHub Actions runs all of them for every pull request, on GitHub's own machines and without any secrets.

| Test file | Tests | Covers |
|---|---|---|
| test_dispatcher.py | 32 | Job endings, limits, cancelling, restarts, API rules |
| test_internet.py | 22 | Private addresses, allowlist tricks, expired access |
| test_github.py | 47 | Pull requests, follow-ups, drafts, retries, blocked workflow changes |
| test_monorepo.py | 8 | New projects, protected check script |
| test_chat.py | 7 | Replies that continue a job, hidden requests, separate keys |
| test_repair.py | 23 | Repairs that work, give up, are cancelled or survive a restart |
| test_threads.py | 13 | Older databases, linked jobs, continued conversations and work, unsafe session files |
| test_review.py | 58 | Findings that are kept or dropped, time limits, new commits, posting once, hostile answers, links, fixing |
| test_shutdown.py | 36 | Reboots in every stage, fake checkpoints, pausing, updating, secrets, copies of the queue |
| test_ask.py | 15 | Questions, replies, plans, hostile questions |
| test_evals.py | 20 | Hidden tests that need the work and accept a solution, measuring, comparing |
| test_web.py | 23 | Web access, questions, hostile answers |
| test_admin.py | 16 | Signing in, other websites, every action twice, hostile text, token expiry. The page itself is tried by hand in a browser |
| test_repos.py | 37 | Which repos may be used, splitting a message, going on with one, useless answers from the model |
| test_users.py | 37 | Forged and expired signatures, two people who try each other's jobs, guests who start nothing |
| test_accounts.py | 22 | Connecting, renewing and losing tokens, whose token is used, two guests in one repo, disconnecting during a job |
| test_packages.py | 11 | Installs work in every language, and 19 ways around the mirrors do not |

### The evaluation set

`evals/` holds 16 tasks with tests that the agent never sees, so a change of the model or of a prompt can be measured. In the first baseline, Qwen4 solved all 24 runs of easy and medium tasks and 4 of 12 runs of hard ones. Seven of the eight failures were not wrong code: the model thought until its time was over. Another computer was using the model at the same time, though, so some of that time was not the model's own. See [evals/README.md](../evals/README.md).

### Real jobs with Qwen4

The live queue holds nine finished jobs, all successful. Five more trial runs through the dispatcher, made during development, also succeeded.

| Job | Agent time | Tool calls | Lines |
|---|---|---|---|
| Fix `durations` (shortest of six) | 17.5 s | 6 | +18 -1 |
| Add day support to `durations`, with new tests | 47.1 s | 12 | +59 -5 |
| Fix `slugs`, an npm project | 24.6 s | 10 | +23 -1 |
| Fix `durations` in the shared repo (first real pull request) | 18.1 s | 7 | +23 -1 |
| Create `tip-calculator` from a chat message | 35.5 s | 11 | +144 -0 |
| Create `wordfreq` (trial, not published) | 94.0 s | 12 | +169 -0 |

**Read these numbers with care.** The tasks were small, several were repeats, and most came with clear failing tests. They show that the system works. They do not show how well Qwen4 handles larger or vaguer work. The next measurement should be 10 to 20 varied tasks, including some it is likely to fail.

## 14. Limits and next steps

### Known limits

- Tests that you edit yourself in an open pull request are put back when a follow-up is checked.
- Packages that download files from other sites fail during setup, as do lockfiles with direct file links (`uv`, Yarn 1).
- Tests that need a live website fail in the check, by design.
- Disk use inside a container is only partly limited.
- The admin page shows the newest 100 conversations. `agentctl` finds older jobs by their id.

### Suggested order

1. **Add a second login** in front of any chat page that is reachable from the internet.
2. **Catch more small mistakes:** most hard evaluation jobs now finish, but 6 of 10 with a mistake that the repo's own tests miss.
3. **Several users:** limits for each, and blocking. Until that is done, nobody else should get the model.
4. **Stronger isolation,** such as gVisor or small virtual machines, before anyone you do not trust uses it.
5. **Write a small agent loop** and compare it with OpenCode on the same tasks. This is the best way to learn what the agent itself does.

## 15. Operating guide

### Everyday commands

Run these from the project folder.

```
./agentctl submit "Create a Python project called ..." --watch   # default repo
./agentctl submit durations "Fix the failing tests"               # a named repo
./agentctl list          # recent jobs
./agentctl status ID     # result, warnings, pull request
./agentctl diff ID       # what changed
./agentctl log ID        # errors and test output
./agentctl sites ID      # websites used or refused
./agentctl cancel ID
./agentctl pr ID         # open a missing pull request
./agentctl stats         # success rate, time, tokens
./agentctl admin         # how to open the admin page
./agentctl pause         # start no new jobs, until: ./agentctl resume
```

### Add a repo

Put your own repos in `config.local.toml`, which git ignores, then restart the dispatcher.

```
[repos.myproject]
github = "owner/name"            # or path = "/a/local/repo"
setup_command = "npm ci"         # optional
test_command = "npm test"
tests_path = "test"
internet = "packages"            # or "allowlist" or "full"
```

### Look after the service

```
./update.sh                      # get the newest version without losing work
systemctl --user restart agent-dispatcher
systemctl --user status agent-dispatcher
journalctl --user -u agent-dispatcher -n 50
./agentctl health                # what is it waiting for?
docker logs agent-package-proxy  # what was downloaded?
./setup.sh                       # rebuild the image and proxies (refuses while jobs run)
.venv/bin/pytest -n 6            # run the tests
```

### Where things are

| File | Read it to understand |
|---|---|
| `dispatcher/store.py` | The queue and statistics. A good place to start |
| `dispatcher/engine.py` | Scheduling, watching, checking. The heart of the system |
| `dispatcher/results.py` | Reading untrusted files safely |
| `dispatcher/github.py` | Fetching code, using the token, opening pull requests |
| `dispatcher/chat.py` | Turning jobs into a chat |
| `dispatcher/users.py` | Checking who sent a chat message |
| `dispatcher/accounts.py` | The GitHub accounts of other users |
| `dispatcher/split.py` | Deciding which repos a message means |
| `dispatcher/admin.py`, `dispatcher/static/` | The admin page |
| `dispatcher/__main__.py` | The HTTP API and its two keys |
| `proxy/internet.py` | Deciding which connections are allowed |
| `proxy/packages.conf` | The read-only package mirrors |
| `image/run-task.sh` | What happens inside a sandbox |
| `data/` | Private: tokens, job database, its daily copies, and results. Never in git |

## 16. Design questions

### Why let the agent approve its own actions?

Approval prompts do not work for unattended jobs, and lists of forbidden commands can be bypassed. The container limits what any command can reach, so approval inside it adds little.

### Why does the dispatcher push the code, not the agent?

A tricked agent could leak or misuse any token it can see. This way the worst it can do is submit bad code for review.

### Why SQLite and not Redis?

One machine runs two jobs at a time. SQLite gives durable, ordered jobs in one file, with no extra server to run.

### Why two kinds of sandbox?

The agent's container may have been changed in ways that make tests pass. A new one starts from known contents, with the original tests.

### How do you know the sandbox holds?

The tests attack it from inside: private addresses, encoded paths, forged files, expired passwords. That shows known attacks fail, not that none exist, and the shared kernel is the main remaining risk.

### What would change for many users?

For a few trusted people, little: a signed user, an owner on every job, everybody's own GitHub account, and limits. All but the limits exist. For strangers, also virtual machines or gVisor instead of plain containers. For many, a real queue across several machines.
