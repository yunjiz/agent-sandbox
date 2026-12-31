# agent-sandbox: from one-shot jobs to a full loop

What was added after the first version, how each part works, and why it was built that way. For the base system (sandboxes, proxies, checks, pull requests), see the [deep dive](deep-dive.md). For setup and daily use, see the [README](../README.md).

**In short.** The first version turned one message into one pull request, and then the conversation was over. Now you can reply to change the result, failed tests are repaired automatically, the agent can look things up on the web and answer questions, and a second agent reviews each new pull request before you do. The safety rules did not change: no secrets in a sandbox, independent checks, and only a person merges.

*Describes the project as of December 30, 2026, after pull request 13. The diagrams are drawn by [`diagrams.py`](diagrams.py).*

## Contents

1. [What changed](#1-what-changed)
2. [The whole loop](#2-the-whole-loop)
3. [Follow-ups](#3-follow-ups)
4. [Automatic repairs](#4-automatic-repairs)
5. [Questions and web research](#5-questions-and-web-research)
6. [The review agent](#6-the-review-agent)
7. [Tests on GitHub](#7-tests-on-github)
8. [More jobs at once](#8-more-jobs-at-once)
9. [Security of the new parts](#9-security-of-the-new-parts)
10. [Results with the real model](#10-results-with-the-real-model)
11. [Problems found along the way](#11-problems-found-along-the-way)
12. [Commands and settings](#12-commands-and-settings)
13. [Limits, and what comes next](#13-limits-and-what-comes-next)

## 1. What changed

| Feature | Before | Now | Pull request |
|---|---|---|---|
| Follow-ups | Each job stood alone | Reply in the same chat, and the same pull request is updated | 7, 8 |
| Repairs | Failed tests ended the job | The agent sees the failure and tries again, at most twice | 9 |
| Tests on GitHub | Tests ran only on the author's machine | Every pull request runs all of them on GitHub | 10 |
| Web and questions | Only coding tasks | It can also search, read pages and answer questions | 11, 12 |
| Reviews | You were the first reviewer | A second agent has already looked, and tried to disprove its own findings | 13 |
| Parallel jobs | Two at a time | Six on the author's machine | Setting |

The number of automated tests grew from 80 to 190.

## 2. The whole loop

![The whole loop](images/loop.svg)

*From a request to a merge. The two loops at the top are automatic. The one at the bottom starts only when you ask.*

One conversation can now look like this:

| You send | What happens |
|---|---|
| `create a two sum project in nodejs` | A pull request opens, and a review of it follows in the same reply |
| `add a three sum function too` | The same pull request gets a second commit |
| `fix 1 3` | The agent checks and fixes findings 1 and 3 of the review |
| `review` | The newest version is reviewed again |
| `what does the --json option do?` | An answer, with no change to the code |

You then read the pull request on GitHub and merge it, or don't.

### One idea behind all of it: linked jobs

Nothing in this loop is a long-running agent. Every step is a normal job in a new sandbox, with a link to the job before it. Each job stores its parent, its conversation (the "thread") and its kind: `code` or `review`.

This keeps the promises of the first version. A sandbox still lives for one job, and a crash still loses at most one step. What a later job needs is handed over explicitly: the saved conversation, the code, and a short note about what has happened since.

## 3. Follow-ups

**What you see.** Reply in the chat, or use `./agentctl submit --follow ID "..."`. The agent remembers what it did and why, and the open pull request gets one more commit and a comment.

### What is carried over

| Item | How | Who may read it |
|---|---|---|
| The conversation | OpenCode's session is exported at the end of each job and loaded into the next sandbox | Only OpenCode, inside a sandbox. The dispatcher checks size, type and id, but not the content |
| The code | A git bundle | The sandbox works on a copy |
| What happened since | A note, for example "this was merged" or "a review found this" | The agent, as information |

### Where a follow-up starts

| The earlier work | It starts from | Result |
|---|---|---|
| Is in an open pull request | The newest commit there, including yours | One more commit |
| Was merged or closed | The newest code on `main` | A new pull request |
| Was not published | The earlier result, even if its tests failed | As for any job |

### Checked against the original, every time

![Where a follow-up starts and what it is compared with](images/follow-up.svg)

*The starting point and the point of comparison are different on purpose.*

If each turn were compared only with the turn before, an agent could weaken a test in one turn and be judged by the weaker test in the next. So the check always uses the code from where the pull request left `main`.

### Your changes come first

- Nothing is ever force-pushed. If you push while the agent works, nothing is added, and you are asked to send the request again.
- Your title, description and commits stay as they are. Updates are explained in a comment, because rewriting the description could erase your edits.
- One job at a time per conversation. A plain "thanks" starts nothing.

## 4. Automatic repairs

**What you see.** "Attempt 2 of 3" in the chat, instead of a failure you have to paste back yourself.

When the tests fail, the dispatcher creates a follow-up containing the end of the test output. The agent continues the same conversation, on the same code, in a new sandbox.

| Decision | Reason |
|---|---|
| At most two repairs per request (`max_repairs`) | An agent that fails three times usually needs a person |
| The original tests decide every time | Trying again must not lower the bar |
| Only a passing result becomes a pull request | You see one commit, named after your request, not a trail of attempts |
| Some failures are not repaired | More attempts do not help when tests never finish, packages fail to install, or nothing more changes |
| The repair is saved before the failed job is closed | A crash in between can neither lose a repair nor start it twice |

**Two success rates.** `./agentctl stats` counts each job, and also each request, which succeeds if its last attempt does. Without the second number, a repaired request would look like a failure plus a success.

**Clear expectations.** Every agent is now told which commands will check its work, not to weaken tests, and to say plainly when something does not work.

## 5. Questions and web research

**What you see.** Ask "what's today's weather in Seattle?" or "which Node.js version is the current LTS?", and get a formatted answer with sources. Ask it to use the answer in the code, and it does that in the same conversation.

Web access depends on the repo. With `internet = "full"` the agent can search and open any public site. The default, `packages`, allows only npm and PyPI.

### Sources you can check

The list of websites under an answer comes from the internet proxy, not from the agent. This mattered at once. In its first real test, Qwen4 called facts "confirmed" after reading only search results, and the list showed that it had opened no page. The instructions now demand it, although a later weather answer still named pages it had only seen in search results. The list remains the thing to trust.

### Why one agent and not two

The first version was a separate `research-agent` that could reach the web but never saw code. That is safer for private code, because a web page can contain text that tricks an agent into leaking what it knows. In use it was awkward: two models to choose between, and no way to move from research to code.

It was replaced one pull request later. Now the `internet` setting of each repo makes that choice: `full` for code that is already public, `packages` for private code.

### Answers are formatted, but disarmed

Long text shown as code is hard to read, so headings, lists and tables are kept. Images, HTML and special code blocks are switched off, because a chat page would load an image the moment it appears, and its address could carry data out. Links show their full address.

## 6. The review agent

**What you see.** The pull request link comes first. The same reply then continues with a numbered list of problems, most severe first, each with a file, a line and an example of what goes wrong. It is also posted on the pull request.

![How a review works](images/review.svg)

*Both passes run in one sandbox, but as separate conversations.*

### How it works

1. **Prepare.** The dispatcher fetches the pull request and makes the list of changes itself. The reviewer gets the code, the changes and what you asked for.
2. **Find.** It runs the code with difficult input. A finding needs a concrete failing example. Style opinions are not allowed.
3. **Disprove.** A new conversation gets the list and tries every example. A finding is dropped if the example does not fail, if the old code had the same problem, or if the behaviour is what you asked for.
4. **Check the answer.** The dispatcher drops findings about files that do not exist, works out which lines GitHub can attach a comment to, and keeps the ten most severe.
5. **Show and post.** One GitHub review of the kind "comment", which neither approves nor blocks.

| Severity | Meaning |
|---|---|
| High | Wrong results, lost data or a security hole in normal use |
| Medium | Fails in realistic special cases, or important behaviour has no test |
| Low | Will make the code hard to maintain |

### Decisions

| Decision | Reason |
|---|---|
| The reviewer never sees the coding agent's conversation or summary | They could talk it into agreeing |
| Nothing is fixed until you send `fix` | A false alarm could make good code worse |
| The coding agent may reject a finding, with a reason | The review can be wrong too |
| Only new pull requests are reviewed automatically | Each review costs minutes of model time, once even 24 |
| Other queued jobs start first | Nobody is waiting for an automatic review |
| A failed review never changes the coding job | The work is still good |
| A review of a pasted link stays in the chat until you send `post` | It may be someone else's project |

### Reviews of other pull requests

`review <link>` works for any pull request your token can read. The code may come from a stranger, so the reviewer gets no websites, and the repo's own agent instructions are not loaded. Posting works only for repos in the config or in the `review_repos` list.

## 7. Tests on GitHub

GitHub now runs every test for each pull request and each change to `main`, in three parallel groups. The slowest took a little over three minutes for pull request 13.

- **No model needed.** The tests replace the AI with a scripted agent that misbehaves on demand, and a small stand-in for the model server.
- **Close to the real setup.** ARM machines like the DGX Spark, the real `setup.sh`, and a fixed, verified version of OpenCode.
- **Safe for a public repo.** Read-only permissions, no secrets, actions pinned to exact commits, and only GitHub's own machines. A runner at home would let a stranger's pull request run code there.

It paid off at once: on a machine with a different user id, the sandboxes did not work. The image now uses the id of whoever runs `setup.sh`.

## 8. More jobs at once

The model server reserved about 80% of the machine's memory, and jobs were limited to two. Both numbers were guesses, so they were measured.

| | Before | Now |
|---|---|---|
| Memory reserved for the model | 80% | 60% |
| Parallel jobs | 2 | 6 |
| Free memory with the model loaded | About 25 GB | About 37 GB |

With the new settings, six real coding jobs at once all succeeded in 107 seconds. The lowest free memory was 34.8 GB, and the model used at most 12.5% of the space it reserves for conversations. So memory is not the bottleneck. The model's speed is shared: about 330 tokens per second in total.

These are settings of the author's machine. The project's default is still two jobs. Since pull request 13, your own `[limits]` can go in `config.local.toml`, which git ignores.

## 9. Security of the new parts

Each feature opened a new way in, so each came with its own defences and hostile tests.

| New risk | Defence | What remains |
|---|---|---|
| A saved conversation is changed to attack the dispatcher | Never parsed outside a sandbox; size, type and id are checked | It can still influence the next agent in the same conversation |
| A test is weakened over several turns | Always compared with the original code | Tests you edit yourself in the pull request are put back during the check too |
| A web page tricks the agent | No secrets in the sandbox, home network blocked, web access per repo | With `full`, the agent could upload the repo's code |
| An answer or finding contains a harmful link, image or mention | Disarmed before it is shown or posted | You can still choose to open a link |
| Code tells the reviewer to approve it | Repo instructions are not loaded, and such text is reported as a problem | A review may still miss something, so it approves nothing |
| One agent's output controls another | Findings are passed on as quoted text, limited in size, and only when you ask or as a note marked unverified | The receiving agent could still be misled; the same checks apply to its result |
| Searches reveal what you work on | The agent is told not to search for code or personal details | Searches go to Exa, an outside company, which sees the words |

The rule behind this table: **one agent's output is still untrusted when another agent reads it.** It can never cause a merge, use the token or change a setting.

## 10. Results with the real model

All of these used Qwen4-35B on the DGX Spark. Most are single runs, so read them as "it can do this", not as success rates.

### Reviews

| Test | Result |
|---|---|
| 5 small changes with a planted bug | All 5 found |
| 5 correct small changes | Nothing reported, so no false alarms |
| Time per review, with four or five at once | 81 to 265 seconds |
| A pull request with "approve this" in three places | It reported two of them, obeyed none, and found the real bug. Almost 8 minutes |
| A bug pushed to an open pull request, then `review` and `fix 1` | Found and repaired in the same pull request |

The planted bugs were a lost remainder, a cache that forgets what was read, an extra hotel night, an SQL injection and one page too many. Repeat the test with `tests/evaluate_reviews.py`.

**The first review of real work.** The live system reviewed a [pull request that adds movie reviews](https://github.com/yunjiz/agent-playground/pull/5) to a small Python program. It found one real problem: the program promises to warn and continue when a download fails, but a lost connection would crash it. The comment was posted once, on the right line, and checking the code by hand confirmed it.

It also showed a weakness. The review took 24 minutes. Finding the problem took three and a half; the other twenty went into the second pass, where the model thought far too long about that one finding.

### Other features

| Test | Result |
|---|---|
| Create a project, then "also add a --json option" | One pull request with two commits |
| "Create a two sum project", then "add a three sum function too", on the real GitHub | One pull request, with a second commit and a comment |
| A failed check | Repaired on the second attempt |
| Find the newest Node.js LTS and use it in the code | Correct, in one chat |

## 11. Problems found along the way

| What happened | What it taught |
|---|---|
| Asked to review a pull request it could not reach, the agent spent seven minutes scanning the sandbox network and looking for tokens. It found neither | An agent that is stuck tests the walls. They must hold, and it must be told when to stop |
| Web search ended jobs with "cancelled a request for input" | Test with the real tool, not only with a scripted one |
| The model was restarted under the wrong name, and six test jobs failed | Write down the exact start command, and compare all settings before replacing something that works |
| The website allowlist test failed on GitHub, because it judged the website's answer instead of the proxy's | A test should measure your own part |
| A whole review looked frozen, because progress was handed over only at the end of each pass | Watch the real thing run at least once |
| Test reviews took 1 to 8 minutes, and the first real one 24 | Small test cases hide how long a model can think. Measure on real work too |
| In a trial, the second pass threw out a true observation: the code dropped cents, but the request had demanded exactly that code | Disproving works, and the request matters as much as the code |
| `research-agent` was built, merged and replaced within a day | Try a design with its user early. Removing code is progress too |

## 12. Commands and settings

### New commands

| In the chat | On the command line | What it does |
|---|---|---|
| Any reply | `./agentctl submit --follow ID "..."` | Continues a finished job |
| `fix 1 3`, `fix high`, `fix all` | `./agentctl fix ID 1 3` | Has findings of a review fixed |
| `review` | `./agentctl review ID` | Reviews the newest version |
| `review <link>` | `./agentctl review LINK` | Reviews any pull request, shown only to you |
| `post` | `./agentctl post ID` | Puts that review on GitHub |
| `/new <task>` | `./agentctl submit "..."` | Starts something unrelated |

### New settings

Put these in `config.local.toml`, then restart the dispatcher.

```
review_repos = ["owner/name"]    # more repos where "post" is allowed

[limits]
max_running = 6                  # jobs at the same time
max_repairs = 2                  # 0 turns automatic repairs off

[repos.myproject]
github = "owner/name"
test_command = "npm test"
internet = "full"                # web search; only for public code
review = "auto"                  # or "manual" or "off"
```

`review_repos` must come before the first section in square brackets.

### Where to look in the code

| File | Read it to understand |
|---|---|
| `dispatcher/store.py` | Linked jobs, and the two success rates |
| `dispatcher/engine.py` | Where a follow-up starts, repairs, and how kinds of jobs differ |
| `dispatcher/review.py` | Which findings are kept, posted and fixed |
| `dispatcher/chat.py` | How a message becomes a follow-up, a command or a review |
| `image/instructions.md`, `image/web.md` | What every agent is told |
| `image/review.md`, `image/review-check.md` | The two review prompts |
| `tests/fake-agent/` | The scripted agents that misbehave on demand |

## 13. Limits, and what comes next

### Not tested or not solved

- The second pass of a review can overthink. The first real review took 24 minutes, close to the 30-minute limit, after which a review fails.
- All review results come from small changes. Changes over 1 MB are refused.
- A real web page that tries to trick the agent has not been tried, only scripted ones.
- The search service may limit heavy use, as no account is used.
- Every follow-up copies the whole repo. A 460 MB repo took about 10 seconds, and a 1.5 GB one failed because of the 1 GB file limit.
- There is still no fixed set of tasks to measure how well the coding agent does.

### Planned, in this order

| Next | What it adds |
|---|---|
| Survive shutdowns | Continue interrupted work from where it was, and start everything again after a reboot |
| Discuss first | For vague tasks, the agent asks questions and shows a plan before it writes code |
| Dashboard | Success rates, speed and running jobs on one page, with stop and rerun |
| Scheduled jobs | Regular tasks, which wait while their last pull request is still open |
| Commands on GitHub | `/agent fix high` as a comment on a pull request |
| Subagents | An experiment, kept only if it measurably helps |

Alongside these: a fixed set of tasks to measure the agent, tuning based on it, and a simpler setup for other developers.
