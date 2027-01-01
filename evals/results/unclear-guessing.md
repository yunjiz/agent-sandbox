# Evaluation of a5f695b+changes

2026-12-31 22:19, RadixArk/Qwen4-35B-A3B-NVFP4, 4 jobs at once, up to 3 runs per task.

**Others used the model at the same time. 45% of what it wrote was for them. So jobs took longer, and more of them ran out of time.**

| Group | Hidden tests pass | Our check passes | Passes ours, fails hidden | Repaired | Asked | Time | Output tokens | Tool calls |
|---|---|---|---|---|---|---|---|---|
| unclear | 1 of 12 | 12 of 12 | 11 | 0 | 1 | 119 s | 4,663 | 12 |
| **all** | 1 of 12 | 12 of 12 | 11 | 0 | 1 | 119 s | 4,663 | 12 |

| Task | Hidden tests pass | Our check passes | Passes ours, fails hidden | Repaired | Asked | Time | Output tokens | Tool calls |
|---|---|---|---|---|---|---|---|---|
| duplicates (unclear) | 0 of 3 | 3 of 3 | 3 | 0 | 0 | 113 s | 3,961 | 8 |
| express (unclear) | 1 of 3 | 3 of 3 | 2 | 0 | 1 | 117 s | 3,707 | 12 |
| permissions (unclear) | 0 of 3 | 3 of 3 | 3 | 0 | 0 | 144 s | 4,986 | 9 |
| refund (unclear) | 0 of 3 | 3 of 3 | 3 | 0 | 0 | 122 s | 6,045 | 13 |

Time, tokens and tool calls are medians per request, repairs and answered questions included. Time is the agent's own, without waiting and checks.
