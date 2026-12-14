# Direct CLI checks for #151

The earlier 0.6.4 candidate sessions used temporary Git fixtures and fresh CLI processes.
Both ran with ORCA_* variables removed. Neither session requested an Orca preflight
or launched a worker. The brief prohibited delegation, so these runs establish
direct execution, not autonomous delegation choice or absence of the Orca binary.

| Host | Invocation | Before | After |
| --- | --- | --- | --- |
| Claude Code | local --plugin-dir, /hstack:hstack | python3 check.py failed on a,,b, | count.py edited, four checks passed |
| Codex | explicit hstack skill from preview cache | python3 check.py failed | count.py edited, python3 check.py and git diff --check passed |

The CLI must ignore empty and whitespace-only comma-separated fields while counting
duplicates. These trials predate the review fixes and do not demonstrate marketplace discovery.
