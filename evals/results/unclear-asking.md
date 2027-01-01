# Evaluation of a5f695b+changes

2026-12-31 22:07, RadixArk/Qwen4-35B-A3B-NVFP4, 4 jobs at once, up to 3 runs per task.

**Others used the model at the same time. 58% of what it wrote was for them. So jobs took longer, and more of them ran out of time.**

| Group | Hidden tests pass | Our check passes | Passes ours, fails hidden | Repaired | Asked | Time | Output tokens | Tool calls |
|---|---|---|---|---|---|---|---|---|
| unclear | 10 of 12 | 12 of 12 | 2 | 0 | 10 | 207 s | 5,655 | 12 |
| **all** | 10 of 12 | 12 of 12 | 2 | 0 | 10 | 207 s | 5,655 | 12 |

| Task | Hidden tests pass | Our check passes | Passes ours, fails hidden | Repaired | Asked | Time | Output tokens | Tool calls |
|---|---|---|---|---|---|---|---|---|
| duplicates (unclear) | 1 of 3 | 3 of 3 | 2 | 0 | 1 | 120 s | 4,310 | 9 |
| express (unclear) | 3 of 3 | 3 of 3 | 0 | 0 | 3 | 196 s | 5,262 | 13 |
| permissions (unclear) | 3 of 3 | 3 of 3 | 0 | 0 | 3 | 199 s | 4,570 | 12 |
| refund (unclear) | 3 of 3 | 3 of 3 | 0 | 0 | 3 | 234 s | 7,206 | 17 |

Time, tokens and tool calls are medians per request, repairs and answered questions included. Time is the agent's own, without waiting and checks.
