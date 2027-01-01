# Evaluation of 62bb8b2+changes

2026-12-31 18:54, RadixArk/Qwen4-35B-A3B-NVFP4, 4 jobs at once, up to 3 runs per task.

**Others used the model at the same time. So jobs took longer, and more of them ran out of time.**

| Group | Hidden tests pass | Our check passes | Passes ours, fails hidden | Repaired | Asked | Time | Output tokens | Tool calls |
|---|---|---|---|---|---|---|---|---|
| hard | 5 of 12 | 7 of 12 | 2 | 0 | 0 | 1498 s | 80,170 | 17 |
| **all** | 5 of 12 | 7 of 12 | 2 | 0 | 0 | 1498 s | 80,170 | 17 |

| Task | Hidden tests pass | Our check passes | Passes ours, fails hidden | Repaired | Asked | Time | Output tokens | Tool calls |
|---|---|---|---|---|---|---|---|---|
| cron (hard) | 1 of 3 | 1 of 3 | 0 | 0 | 0 | 1801 s | 89,681 | 22 |
| json-patch (hard) | 0 of 3 | 1 of 3 | 1 | 0 | 0 | 1801 s | 87,068 | 14 |
| task-pool (hard) | 3 of 3 | 3 of 3 | 0 | 0 | 0 | 460 s | 25,613 | 13 |
| ttl-cache (hard) | 1 of 3 | 2 of 3 | 1 | 0 | 0 | 1672 s | 95,290 | 23 |

Time, tokens and tool calls are medians per request, repairs and answered questions included. Time is the agent's own, without waiting and checks.
