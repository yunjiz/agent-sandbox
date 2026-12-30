# Agent sandbox

Sends coding tasks to OpenCode and a local Qwen4 model. Every job runs in its own
disposable container, and its result is re-tested before it counts as a success.

```
agentctl / API -> dispatcher -> SQLite queue -> sandbox (OpenCode) -> model proxy -> vLLM
                      '-> clean offline sandbox: original tests -> verdict
```

## Requirements
Linux, Docker 28+, Python 3.12+, [OpenCode](https://opencode.ai), and a model called
`qwen4-35b` served by vLLM on port 8000. For another model, edit `image/opencode.jsonc`
and `config.toml`. Built and tested on an NVIDIA DGX Spark (ARM64).

## Use
```
./setup.sh                                   # once: image, network, proxy, example repo
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m dispatcher               # or ./install-service.sh for the background
./agentctl submit durations "Fix the failing tests" --watch
./agentctl list | status ID | diff ID | log ID | cancel ID | stats | health
```
Add your own repos in `config.toml`, then restart the dispatcher. Only committed code is
used, and your repo is never changed: read the result with `agentctl diff ID`.

## Code, in reading order
| File | What it does |
|---|---|
| `dispatcher/store.py` | The queue: one SQLite table, so jobs survive restarts |
| `dispatcher/engine.py` | Schedules, runs, watches and checks jobs |
| `dispatcher/results.py` | Reads the sandbox's files, which are never trusted |
| `dispatcher/__main__.py` | The HTTP API |
| `image/run-task.sh` | What happens inside a sandbox |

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
  sandbox has no internet, no host access, no secrets, and limits on memory, CPU and processes.
- **The dispatcher decides success, not the agent.** Tests are restored to the originals and
  run in a second container. Code under test could still fool its own tests, so review the diff.
- **Result files are hostile input.** The agent could replace one with a link to a private
  file, so links and pipes are refused and sizes are capped.
- **Restarts do not lose work.** Sandboxes run apart from the dispatcher, which reconnects to
  them. If one is gone, the job is retried up to `max_attempts`.
- **Jobs wait instead of failing** when memory is low or the model is down.
- **SQLite, not Redis:** one machine and two jobs at a time do not need another server.

## Known limits
- Sandboxes cannot download packages; needed libraries must already be in the image.
- A job's disk use is only partly limited, and containers share the host's kernel.
- Anyone who controls the dispatcher effectively controls this machine, because it uses Docker.
  Keep it on 127.0.0.1 and keep `data/token` private.

## Tests
```
.venv/bin/pip install -r requirements-dev.txt
docker build -t agent-sandbox:fake tests/fake-agent && .venv/bin/pytest -n 6 tests
```

## License
MIT, see [LICENSE](LICENSE).
