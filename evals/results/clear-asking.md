# Evaluation of a5f695b+changes

2026-12-31 22:27, RadixArk/Qwen4-35B-A3B-NVFP4, 4 jobs at once, up to 2 runs per task.

| Group | Hidden tests pass | Our check passes | Passes ours, fails hidden | Repaired | Asked | Time | Output tokens | Tool calls |
|---|---|---|---|---|---|---|---|---|
| easy | 8 of 8 | 8 of 8 | 0 | 0 | 0 | 104 s | 6,760 | 13 |
| medium | 8 of 8 | 8 of 8 | 0 | 0 | 0 | 134 s | 8,930 | 14 |
| vague requests | 4 of 4 | 4 of 4 | 0 | 0 | 0 | 72 s | 4,588 | 12 |
| **all** | 16 of 16 | 16 of 16 | 0 | 0 | 0 | 112 s | 7,434 | 14 |

| Task | Hidden tests pass | Our check passes | Passes ours, fails hidden | Repaired | Asked | Time | Output tokens | Tool calls |
|---|---|---|---|---|---|---|---|---|
| cli-json (easy) | 2 of 2 | 2 of 2 | 0 | 0 | 0 | 53 s | 3,530 | 8 |
| rename (easy) | 2 of 2 | 2 of 2 | 0 | 0 | 0 | 128 s | 8,496 | 17 |
| roman (easy) | 2 of 2 | 2 of 2 | 0 | 0 | 0 | 81 s | 5,115 | 8 |
| slug-length (easy) | 2 of 2 | 2 of 2 | 0 | 0 | 0 | 148 s | 12,782 | 19 |
| export (medium, vague) | 2 of 2 | 2 of 2 | 0 | 0 | 0 | 65 s | 4,035 | 12 |
| invoice (medium) | 2 of 2 | 2 of 2 | 0 | 0 | 0 | 153 s | 10,282 | 14 |
| one-formatter (medium) | 2 of 2 | 2 of 2 | 0 | 0 | 0 | 174 s | 11,836 | 18 |
| search (medium, vague) | 2 of 2 | 2 of 2 | 0 | 0 | 0 | 156 s | 10,025 | 16 |

Time, tokens and tool calls are medians per request, repairs and answered questions included. Time is the agent's own, without waiting and checks.
