# Evaluation of 59e0d9f

2026-12-31 15:48, RadixArk/Qwen4-35B-A3B-NVFP4, 4 jobs at once, up to 3 runs per task.

**Others used the model at the same time. So jobs took longer, and more of them ran out of time.**

| Group | Hidden tests pass | Our check passes | Passes ours, fails hidden | Repaired | Asked | Time | Output tokens | Tool calls |
|---|---|---|---|---|---|---|---|---|
| easy | 12 of 12 | 12 of 12 | 0 | 0 | 0 | 113 s | 7,446 | 12 |
| medium | 12 of 12 | 12 of 12 | 0 | 0 | 0 | 131 s | 9,350 | 15 |
| hard | 4 of 12 | 5 of 12 | 1 | 0 | 0 | 1502 s | 65,748 | 13 |
| vague requests | 6 of 6 | 6 of 6 | 0 | 0 | 0 | 97 s | 5,336 | 15 |
| **all** | 28 of 36 | 29 of 36 | 1 | 0 | 0 | 186 s | 11,574 | 14 |

| Task | Hidden tests pass | Our check passes | Passes ours, fails hidden | Repaired | Asked | Time | Output tokens | Tool calls |
|---|---|---|---|---|---|---|---|---|
| cli-json (easy) | 3 of 3 | 3 of 3 | 0 | 0 | 0 | 68 s | 4,456 | 11 |
| rename (easy) | 3 of 3 | 3 of 3 | 0 | 0 | 0 | 114 s | 8,331 | 19 |
| roman (easy) | 3 of 3 | 3 of 3 | 0 | 0 | 0 | 96 s | 6,534 | 10 |
| slug-length (easy) | 3 of 3 | 3 of 3 | 0 | 0 | 0 | 116 s | 7,715 | 14 |
| export (medium, vague) | 3 of 3 | 3 of 3 | 0 | 0 | 0 | 96 s | 4,753 | 14 |
| invoice (medium) | 3 of 3 | 3 of 3 | 0 | 0 | 0 | 126 s | 8,526 | 11 |
| one-formatter (medium) | 3 of 3 | 3 of 3 | 0 | 0 | 0 | 439 s | 28,969 | 19 |
| search (medium, vague) | 3 of 3 | 3 of 3 | 0 | 0 | 0 | 229 s | 13,768 | 16 |
| cron (hard) | 0 of 3 | 1 of 3 | 1 | 0 | 0 | 1801 s | 91,327 | 17 |
| json-patch (hard) | 1 of 3 | 1 of 3 | 0 | 0 | 0 | 1202 s | 48,111 | 4 |
| task-pool (hard) | 3 of 3 | 3 of 3 | 0 | 0 | 0 | 517 s | 32,914 | 14 |
| ttl-cache (hard) | 0 of 3 | 0 of 3 | 0 | 0 | 0 | 1801 s | 94,863 | 15 |

Time, tokens and tool calls are medians per request, repairs and answered questions included. Time is the agent's own, without waiting and checks.
