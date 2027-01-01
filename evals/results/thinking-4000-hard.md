# Evaluation of 62bb8b2+changes

2026-12-31 17:35, RadixArk/Qwen4-35B-A3B-NVFP4, 4 jobs at once, up to 3 runs per task.

**Others used the model at the same time. So jobs took longer, and more of them ran out of time.**

| Group | Hidden tests pass | Our check passes | Passes ours, fails hidden | Repaired | Asked | Time | Output tokens | Tool calls |
|---|---|---|---|---|---|---|---|---|
| hard | 4 of 12 | 10 of 12 | 6 | 0 | 0 | 1497 s | 78,126 | 30 |
| **all** | 4 of 12 | 10 of 12 | 6 | 0 | 0 | 1497 s | 78,126 | 30 |

| Task | Hidden tests pass | Our check passes | Passes ours, fails hidden | Repaired | Asked | Time | Output tokens | Tool calls |
|---|---|---|---|---|---|---|---|---|
| cron (hard) | 0 of 3 | 2 of 3 | 2 | 0 | 0 | 1558 s | 90,659 | 33 |
| json-patch (hard) | 0 of 3 | 3 of 3 | 3 | 0 | 0 | 1504 s | 87,727 | 36 |
| task-pool (hard) | 3 of 3 | 3 of 3 | 0 | 0 | 0 | 459 s | 14,226 | 15 |
| ttl-cache (hard) | 1 of 3 | 2 of 3 | 1 | 0 | 0 | 1466 s | 80,748 | 24 |

Time, tokens and tool calls are medians per request, repairs and answered questions included. Time is the agent's own, without waiting and checks.
