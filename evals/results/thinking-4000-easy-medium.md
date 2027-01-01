# Evaluation of 62bb8b2+changes

2026-12-31 20:11, RadixArk/Qwen4-35B-A3B-NVFP4, 4 jobs at once, up to 3 runs per task.

**Others used the model at the same time. So jobs took longer, and more of them ran out of time.**

| Group | Hidden tests pass | Our check passes | Passes ours, fails hidden | Repaired | Asked | Time | Output tokens | Tool calls |
|---|---|---|---|---|---|---|---|---|
| easy | 11 of 12 | 12 of 12 | 1 | 0 | 0 | 152 s | 8,027 | 12 |
| medium | 12 of 12 | 12 of 12 | 0 | 0 | 0 | 135 s | 6,952 | 14 |
| vague requests | 6 of 6 | 6 of 6 | 0 | 0 | 0 | 117 s | 5,858 | 14 |
| **all** | 23 of 24 | 24 of 24 | 1 | 0 | 0 | 136 s | 6,952 | 14 |

| Task | Hidden tests pass | Our check passes | Passes ours, fails hidden | Repaired | Asked | Time | Output tokens | Tool calls |
|---|---|---|---|---|---|---|---|---|
| cli-json (easy) | 3 of 3 | 3 of 3 | 0 | 0 | 0 | 89 s | 5,278 | 12 |
| rename (easy) | 3 of 3 | 3 of 3 | 0 | 0 | 0 | 248 s | 13,223 | 19 |
| roman (easy) | 2 of 3 | 3 of 3 | 1 | 0 | 0 | 105 s | 4,582 | 11 |
| slug-length (easy) | 3 of 3 | 3 of 3 | 0 | 0 | 0 | 200 s | 13,759 | 22 |
| export (medium, vague) | 3 of 3 | 3 of 3 | 0 | 0 | 0 | 112 s | 4,922 | 14 |
| invoice (medium) | 3 of 3 | 3 of 3 | 0 | 0 | 0 | 142 s | 7,065 | 13 |
| one-formatter (medium) | 3 of 3 | 3 of 3 | 0 | 0 | 0 | 210 s | 10,802 | 15 |
| search (medium, vague) | 3 of 3 | 3 of 3 | 0 | 0 | 0 | 127 s | 6,839 | 13 |

Time, tokens and tool calls are medians per request, repairs and answered questions included. Time is the agent's own, without waiting and checks.
