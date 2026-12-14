# Changelog

## 0.7.0 - 2026-12-14

- Install hstack on Codex from the hm2 marketplace and select skills explicitly.
- Share execution and review policy across hosts. Use native workers for matching ordinary seats and Orca for panels and external vendors.
- Regenerate the Codex package and marketplace version during upstream releases.

## 0.6.4 - 2026-12-07

- Sync with `cursor/plugins` at `dc596cc` (upstream version 0.15.51).
- Add `no-prose`, which inventories agent-facing prose, replaces enforceable claims with code, types, lints or tests, and prunes the rest by blinded ablation.

## 0.6.3 - 2026-12-04

- `hstack_panel.py` freezes the working changes, seeds each seat, verifies its diff, and applies the selected candidate. Seat letters bind to Git worktree roots, including when a command names a subdirectory. Seeding the coordinator is refused before its index changes.

## 0.6.2 - 2026-12-02

- The panel snapshot, the seat copy and arena's Phase E no longer depend on your Git configuration. Color, an external diff tool, a `diff=` driver or textconv in `.gitattributes`, `diff.context`, a submodule diff setting or `apply.whitespace` could leave a seat or your checkout without part of the change, or with a line in the wrong place, while `apply` still succeeded.
- The seat copy checks every file under the scope, mode and content, against what the snapshot staged from your checkout, and stops when one differs. Phase E checks that its patch rebuilds the candidate's tree before it touches your checkout, and stops on a submodule the candidate moved, which `git apply` cannot bring into a checkout.
- Listing what a seat changed copies its index with its time, so a same-size edit made in the second the index was written is no longer missed. The list and Phase D also show a submodule the seat moved when `.gitmodules` says `ignore = all`, so Phase E stops on it instead of leaving it behind. A file that a sparse checkout leaves off the disk, in your checkout or in the seat, is no longer staged as deleted, so the seat copy no longer fails on it and Phase E no longer deletes it from your checkout.
- When listing a seat's change fails, the list's index is deleted and Phase E stops, instead of bringing in part of the change or, with no index, deleting your files. A failing Git command on the left of a pipe no longer lets a panel block go on. An untracked file named like a pattern, such as `draft[12].txt` or `:notes.md`, is copied by its exact name.
- The adapter test runs the panel blocks under those settings, and fails when the change list includes a file older than the seat copy.

## 0.6.1 - 2026-12-02

- `hstack_seats.py start` marks a start `starting` until Orca answers, with a deadline counted from when the request is written and its process id. A start that ended without an answer is `unknown`, and so is one still `starting` after its process ended or its deadline passed. `start` sends no new request for a seat whose start is `unknown`, even once the record has a Run. A seat is its role, its index and whether it is the agy fallback. `start` refuses a `--run` that names another Run before it touches the record. Then, before it checks the arguments and the seat for a new worker, it asks Orca with `request-show` about the unknown start, records what a completed receipt says and the ids a pending one names, and exits 2 without starting anything. So recovery still works when the seat's agent was turned off or the spec file is gone. A start still waiting for its answer does not stop another start of its seat, so several workers can start on one seat at once. A failed seat still starts again, and `--task` with `--retry-of` works as before.
- A worker Orca reports as `starting`, still waiting for its agent, counts as started, as Orca reads it, whether the answer came back directly or from a looked-up receipt.
- Once Orca has answered a start, a failure to read the answer, write the run record or print the result exits 3 with the request id instead of 1. An unwritable stdout no longer turns that into 120, and a closed stdout keeps the start's own exit code. When a start's outcome is unknown, including a call that timed out, `start` asks Orca once for the receipt it kept, because a start sent with `--retry-request` skips Orca's own lookup after a timeout.
- `start` ends its output with `HSTACK_START status=<started|failed|refused|unknown> exit=<code> request=<id|none>`, so a pipe that hides the exit code still shows the outcome. The Orca adapter says to run each `start` in its own shell call, without a pipe, and to read the status from that line.

## 0.6.0 - 2026-11-30

- A step that verifies or reproduces a behavior runs the repo's own path first: a `verify-*` project skill, or an E2E spec, CLI command or test script the repo already names. If that path is absent or blocked before the behavior can be observed, it checks the behavior with a public tool, such as a browser for a web UI or a shell for a CLI, and runs `build:dogfood` only when you ask for QA or dogfood. When nothing can run, it reports `UNVERIFIED` with the paths it tried. Each attempt is one record whose verdict is `VERIFIED`, `FAILED` or `UNVERIFIED`. A typecheck or unit test never verifies a UI or CLI behavior, and a `FAILED` record goes back to the same implementer. A missing launch, seed or login step is added to the repo's existing command or README, and a fresh agent follows it once.
- One implementer reproduces, implements and verifies a behavior. A reversible change with a `VERIFIED` record finishes with no extra review and starts no worker, so it no longer depends on a reviewer seat. Alternatives in error handling, abstraction or test structure no longer open `arena`, and a long run alone no longer sends the trail to another vendor. One open technical question goes to one reviewer from `arena cross-judge pool`. A repo gate, a review the user asked for and a hard-to-reverse change still get theirs, and the reply names each with its reason. Preflight checks only the roles a playbook is certain to start.
- The implementer checks the current convention before copying a nearby example, follows the supported API and cites the evidence. A mistake whose cause repeats in two tasks goes to `/hstack:correct`.
- A test runs the adapter's `git`, `ln` and `rsync` blocks on the Git states that broke them before, and fails when a new block has no case.

## 0.5.2 - 2026-11-30

- Sync with `cursor/plugins` at `4d5593e` (upstream version 0.15.49).

## 0.5.1 - 2026-11-22

- A project skill that a skill writes, such as `verify-<app>` from `create-verification-skill`, goes in `.agents/skills/`, where Codex and agy read it, and is linked into `.claude/skills/` for Claude Code. The link works for a skill in a category folder, and linking again leaves an existing link alone. `maintain-verification-skill` looks for its target in both places.

## 0.5.0 - 2026-11-22

- `arena` and `swarm` are usable, so no skill is stopped any more and no routed step is skipped for one.
- `arena` runs each seat of `arena runners` as an Orca worker in its own worktree, started from one frozen copy of your checkout. The judge from `arena cross-judge pool` starts after the candidates are released, reads them by worktree and diff only, and never sees a seat's name. The picked candidate comes back as a patch applied to your checkout.
- Comparing a seat's worktree with what it was given starts from a copy of the worktree's own index, so a tracked file that `.gitignore` matches is no longer reported as deleted or deleted by the picked candidate's patch, and a file the seat added with `git add -f` is kept.
- `hstack_seats.py preflight --judge-index` checks a later seat of `arena cross-judge pool`, for when the first judge cannot start.
- `swarm` runs a `claude` worker seat as Claude Code subagents and a `codex` or `agy` seat as Orca workers, at most four at a time. A model race takes its arms from `arena runners`. A worker that verifies or measures named SHAs gets its own worktree at that ref, and a worker whose report misses its SHAs or method is asked again once, the way it first ran.

## 0.4.0 - 2026-11-22

- `interrogate` is usable. Each seat of `interrogate reviewers`, `claude` included, runs as an Orca worker in its own worktree, created from one snapshot of the scope taken before the first seat (the commit, the tracked changes and the untracked files), with the changes copied in and staged, and named without its vendor. Adversaries read the scope from its merge base. The coordinator reads each reported command and reruns it inside its own sandbox before keeping a finding. A finding it cannot rerun there, or one that needs the worker's own change to the code under review or a file it reads, is reported as unverified. Every seat diffs from the same base commit, saved with the scope.
- `hstack_seats.py` refuses an `arena runners` or `interrogate reviewers` line with fewer than two seats, and an `interrogate reviewers` worktree whose name says which seat works there.
- The Orca adapter's new Panels section covers arena's seat picking, worktrees and fan-out (Phases A and B) and the rerun check. `arena` and `swarm` stay stopped until their remaining steps are adapted.

## 0.3.0 - 2026-11-22

- Add the `hstack` skill, the way in: `/hstack:hstack` checks the seats file, reads both adapters and follows `poteto-mode`. Before a playbook's first step, the roles it will start as workers are checked with `hstack_seats.py preflight`.
- The Orca adapter now says how a role's seat runs. A `claude` seat runs as a Claude Code subagent. A `codex` or `agy` seat runs as an Orca worker started through `hstack_seats.py start`, and a second opinion or cross-model review takes the first seat of `arena cross-judge pool` that is not Claude. It also covers usage-limit fallback, dropouts, releasing workers and resuming a run from its record.
- `poteto-mode` and `show-me-your-work` are usable. `arena`, `interrogate` and `swarm` stay stopped. A step routed to one of them is skipped with a line, unless a later step needs its output; then the playbook stops at that step.

## 0.2.0 - 2026-11-22

- Add seats: each pstack role runs on a Claude Code, Codex or agy seat, set in `~/.config/hstack/seats.md`. agy seats take only `gemini-*` ids without `orchestrator`, and every panel role keeps a seat from a vendor other than Claude.
- Add `scripts/hstack_seats.py`, the only way hstack starts a worker. It checks Orca, the coordinator's Orca terminal, the seat's CLI, the agy model and agy's permission rules before calling `orca orchestration worker-start`, and starts nothing when a check fails. It records each request before starting it.
- `setup-pstack` is usable again: the Orca adapter makes it write the seats file instead of `~/.claude/rules/pstack-models.md`. Five skills stay stopped until the rest of the adapter is done.

## 0.1.0 - 2026-11-21

- Import 54 pstack skills, the guide, the Claude Code adapter and the two agent definitions from `cursor/plugins` at `aaeb0ea` (pstack 0.15.46). `upstream.lock.json` records every upstream file and its hash.
- Add an Orca adapter that stops `poteto-mode`, `arena`, `interrogate`, `swarm`, `show-me-your-work` and `setup-pstack` until hstack can start workers on other vendors' models. The other 48 skills are usable.
- The adapter also maps `/pstack:` to `/hstack:` and hands the two upstream agent definitions to a general-purpose agent, because hstack does not register them.
- Leave out `make-bot-ui`, `statechart`, `create-formal-verification-skill`, `maintain-formal-verification-skill` and the guide images.
