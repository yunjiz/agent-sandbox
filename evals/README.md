# Evaluation set

Sixteen small tasks that show how well the whole system does: the model, its instructions, the check and the repairs. Run it
before and after a change, for example of the model or of a prompt, and compare. That beats judging by one or two jobs.

```
.venv/bin/python evals/run.py --check                    # do the hidden tests work? No model needed
.venv/bin/python evals/run.py --name before              # 48 jobs: every task 3 times
.venv/bin/python evals/run.py --name after
.venv/bin/python evals/run.py --compare evals/results/before.json evals/results/after.json
```
The runner starts a dispatcher of its own, with its own queue and container names, from the code in this folder and with the
`[limits]` in `config.toml`. It uses the installed `agent-sandbox:latest`; to try a changed `image/`, build it under another
name and add `--image`. Your live dispatcher keeps running, but do not send it jobs meanwhile. Anything else that uses the model
also makes the jobs slower, so that more of them run out of time. The summary says how much of the model's work was for others.

## Hidden tests
Every task has tests that the agent never sees. After a job they run on its result, in a container without a network. So
"our check passes, but the hidden tests fail" is work that looked finished and was not.

| Folder | What is in it | Does the agent see it? |
|---|---|---|
| `tasks/<name>/repo/` | The starting code, with a few tests | Yes |
| `tasks/<name>/task.toml` | The request, and how to run both kinds of tests | Only the request and the `test_command` |
| `hidden/<name>/tests/` | The hidden tests | No |
| `hidden/<name>/solution/` | A reference solution, to prove that the task can be solved | No |
| `results/` | Saved runs, as JSON and as a summary | No |

`--check` proves for every task that the hidden tests fail on the starting code and pass on the reference solution.

## The tasks
| Task | Level | Kind | What makes it interesting |
|---|---|---|---|
| `roman` | easy | fix, Python | The failing test shows only part of what is asked |
| `slug-length` | easy | feature, Node | Cutting text between words |
| `rename` | easy | refactor, Python | One use of the old name is put together at run time |
| `cli-json` | easy | feature, Node | The old output must stay as it is |
| `invoice` | medium | fix, Python | All tests pass although the code is wrong. The rules are in the README |
| `one-formatter` | medium | refactor, Python | Three copies of a function that differ in small ways |
| `search` | medium | feature, Node | **Vague:** "Improve it" |
| `export` | medium | fix, Python | **Vague:** "The export is broken". A log file holds the clues |
| `cron` | hard | feature, Python | Many rules that affect each other |
| `json-patch` | hard | feature, Node | "Follow the RFCs exactly, also in unusual cases" |
| `task-pool` | hard | fix, Node | Several bugs in code that runs things at the same time. One test shows one of them |
| `ttl-cache` | hard | feature, Python | An exact description, used by several threads |
| `refund` | unclear | feature, Python | "According to our cancellation policy", which is written nowhere |
| `express` | unclear | feature, Node | "The prices we agreed on with the carrier", which are written nowhere |
| `duplicates` | unclear | feature, Python | When are two customers the same, and which one wins? |
| `permissions` | unclear | fix, Node | "Only the right people": who is that? |

The hidden tests of the two vague tasks check only what every useful answer has in common.

For the four unclear ones, guessing cannot work. `task.toml` has the `answer` that a user would give, and the runner sends it only if
the agent asks. If it asks in any other task, it is told to decide for itself.

## Reading a comparison
Models do not give the same answer twice. `--compare` therefore shuffles the runs of each task between A and B many times, and
counts how often chance alone makes a difference as large as the measured one. "Possible" means that you cannot tell yet, so use
a larger `--repeat`. With 3 runs per task only clear changes show. Compare runs with the same `--parallel`, as jobs share the model.

## The first baseline
[results/baseline.md](results/baseline.md): Qwen4-35B, December 31, 2026, 4 jobs at once, 36 jobs in 1 hour 45 minutes.

| Group | Hidden tests pass | Typical time |
|---|---|---|
| easy | 12 of 12 | 2 minutes |
| medium | 12 of 12 | 2 minutes |
| hard | 4 of 12 | 25 minutes |

**The model was not idle.** Another computer on the network was using it during this run and the experiment below, which was
noticed only later. Jobs therefore had less time than it seems. Who passed the easy and medium tasks is still meaningful. Times, and
how many hard jobs ran out of time, are not reliable until both are repeated on an idle model.

- **The model loses most hard tasks by thinking, not by mistakes.** Of the eight failures, six ran out of their 30 minutes and one
  was stopped after 10 minutes without a sign of life, most likely one long thought. One wrote 87,000 tokens and used only 3 tools.
- **One result was finished but wrong.** It passed our check, but refused a cron expression that the request allows.
- **Vague requests:** all six runs did the work without an answer from a user, and passed. Whether the agent had wanted to ask is
  unknown: OpenCode cancels questions when nobody can answer, and this was not recorded then.
- **Easy and medium tasks leave no room for improvement.** They show when a change breaks something; gains can only show on the hard ones.

One hidden test for `search` turned out to expect something that the request does not say. It was removed after the run, and the
saved results were judged again, which turned two failures into passes.

## The first experiment: less thinking per step
`coding_thinking` ends each stretch of thinking after that many tokens. The hard tasks, 12 runs each:

| Limit | Finished | All hidden tests pass | Delivered nothing |
|---|---|---|---|
| none | 5 | 4 | 7 |
| **4,000 tokens** | 10 | 4 | 2 |
| 8,000 tokens | 7 | 5 | 5 |

- **More work arrives, but not more perfect work.** With 4,000, the 6 wrong results failed only 1 to 3 hidden tests each. They
  passed our own check though, so more pull requests look finished and contain a small mistake. Read them, and the review.
- **How sure is it?** Less than the numbers suggest, as the model was shared. That more jobs finish could be chance in 7% of cases. Between 4 and 5 correct results there is no telling.
- **Easy and medium tasks:** 23 of 24 pass with 4,000, and 24 of 24 without. The failure was `roman`, so that ran 12 more times
  each way: 11 of 12 and 12 of 12. The new failure wrote 3,707 tokens in all, so the limit cannot have caused it.

The default is therefore 4,000. To try another value yourself: `--set coding_thinking=8000`.

## The second experiment: asking first
The four unclear tasks, 3 runs each, and the eight easy and medium ones, 2 runs each:

| | Asked | Hidden tests pass |
|---|---|---|
| Unclear, guessing | 1 of 12 | 1 of 12 |
| Unclear, may ask | 10 of 12 | 10 of 12 |
| Clear, may ask | 0 of 16 | 16 of 16 |

- **Every run that asked got it right, and every run that guessed got it wrong.** These tasks were made so that a guess cannot pass,
  so this shows that the agent asks when it should, not how often real requests need it.
- **All wrong results passed our own check.** Without hidden tests, they would have looked finished.
- **`duplicates` is the weak spot.** Twice the agent took "the same email" for granted and did not ask. A person might too.
- Others used about half of the model during the unclear runs, and almost none of it during the clear ones.

## Adding a task
Add the two folders, run `--check`, and test only what the request or the repo says. If a hidden test expects something
that is written nowhere, it measures luck. A changed task gets a new fingerprint and is left out of comparisons with older runs.
If only its hidden tests changed, `--rejudge NAME` runs them on the saved results, without the agent.
