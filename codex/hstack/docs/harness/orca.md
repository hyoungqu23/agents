# Orca adapter

Use this after the [shared policy](common.md) and your host adapter.
For every command in this file and the panel guide, put `--host codex` or `--host claude`
between `hstack_seats.py` and the subcommand. Use Orca for another vendor, panel seats,
judges and model races. A direct implementation needs no Orca session.
Before Arena or Interrogate, read the [panel adapter](orca-panels.md).

## Seats

Pass `--host claude` or `--host codex` before each subcommand (legacy default: Claude).
For implementation or design reviews, pass `--purpose implementation` or `--purpose design`
and repeat `--author <cli>` for every contributing vendor on preflight and start.
If the authors are unknown, hold the review. Skip contributor indices entirely in
Interrogate. Require two remaining reviewers. For ordinary work, use the host's
native agent on a matching seat. External seats, panels and judges use Orca.
An explicit seat always wins over a host default.


hstack keeps pstack's role names and gives each role seats instead of model slugs. A seat is a CLI and, for most CLIs, a model:

| Seat | Runs on |
| --- | --- |
| `claude <model> [<effort>]`, such as `claude claude-opus-5-5 xhigh` | Claude Code. `<model>` is a full Claude model id |
| `codex [<model> [<effort>]]` | A bare Codex seat selects the vendor. Native workers request parent settings. An Orca worker uses its own CLI configuration. |
| `agy <model>`, such as `agy gemini-4-neon-xhigh` | agy. Only `gemini-*` ids without `orchestrator`. The effort is part of the id |

The seats live in `~/.config/hstack/seats.md`, one `role: seat, seat` line per role. A role without a line takes its default. Neither `~/.claude/rules/pstack-models.md` nor `~/.cursor/rules/pstack-models.mdc` is read or written. To see every role's seats, run:

```sh
python3 <hstack>/scripts/hstack_seats.py seats
```

`agy fallback` is hstack's own role: the agy seat to use when an agy seat stopped on its usage limit. It starts as another attempt at the same Task, in the same run record:

```sh
python3 <hstack>/scripts/hstack_seats.py start --role <role> --worktree <selector> --fallback --task <task> --retry-of <failed dispatch> --record <record> --unit <original-unit>
```

Reuse the original `--unit` and seat index, including on Arena retries. Omit `--unit` only for a legacy attempt that had none. Add `--index` when the role has more than one agy seat.

## Models

Use the selected host for native workers. For Orca workers, use the CLI in the seat file.

| pstack | Here |
| --- | --- |
| The role lines in `pstack-models.mdc` or `pstack-models.md`, and the skill's default slug for a role | The role's seats from `hstack_seats.py seats`. There is no `# defaults` line, so never tell the user to rerun `setup-pstack` for one |
| An ordinary seat on the current host | Use native delegation as the host adapter describes |
| An ordinary seat on a different vendor | Use an Orca worker on that seat |
| A panel seat of `arena runners` or `interrogate reviewers`, whatever its CLI | One Orca worker on that seat. See [Panels](orca-panels.md#panels) |
| A second opinion "on another vendor's model", and the cross-model review in `show-me-your-work` | One Orca worker from the `arena cross-judge pool` role. `start` without `--index` picks the first eligible reviewer |
| `-fast`, and "use the nearest valid slug of the same family" when a slug is rejected | Do not apply. When `start` refuses a seat, report the refusal. Never fall back to the session model |
| `reviewed by <model>` | The seat as the seats file writes it, such as `reviewed by codex` or `reviewed by agy gemini-4-neon-xhigh` |

## Verification handoff

When the [shared verification policy](common.md#fill-a-missing-step) requires a fresh handoff, use the `swarm workers` role. Give an Orca worker `--worktree new-child --name <slug>-handoff --base-branch <commit>`. For native verification, prepare and reserve the exact checkout with `--verify-commit SHA` as in [native delegation](common.md#native-delegation). Give Agent that path and commit without automatic worktree isolation.

## One open question

For a single reviewer under the [shared review policy](common.md#one-open-question), use these steps only with an eligible seat. Exclude all contributors’ vendors before choosing an index.

1. List the pool with `seats --role "arena cross-judge pool"`. In file order, preflight each eligible seat until one passes. Keep its index for the start:

   ```sh
   python3 <hstack>/scripts/hstack_seats.py preflight --role "arena cross-judge pool" --judge-index <n> --purpose <purpose> --author <vendor>
   ```

2. Write a spec that holds only the existing evidence (the commands, their output and the paths), the expected behavior and the question. Tell the reviewer to edit nothing.
3. Start one worker as Workers says, with `--role "arena cross-judge pool"`, `--worktree current --read-only` and the same `--index <n>`. If all eligible seats fail preflight, follow Before the first step for an unavailable review.
4. When the answer changes code, re-verify each affected behavior on the path that verified it before. Put the new verdict in the entry's outcome.

## Workers

Follow Orca's own guide for everything after a worker starts: ending your turn, being woken, reading messages, answering questions and handling escalations. Run `orca skills get orchestration` once per session before the first worker and follow it, except where this section says otherwise.

### Before the first step

After deciding which work to delegate, check every role that the playbook will run through Orca. Check implementation seats only for delegated units. Check required reviewers when their gate is reached:

```sh
python3 <hstack>/scripts/hstack_seats.py preflight --role <role> [--role <role> ...] [--reads <path> ...]
```

Check Arena judges separately from runners, even before the first step. Use `preflight --purpose judge --role "arena cross-judge pool" --judge-index <n>` in pool order. Use the passing index and purpose at start.

For an arena or interrogate panel, use preflight's exit status. Exit 0 means the shared Orca checks passed and at least two seats can start, including a seat outside the excluded vendor set. A `dropout:` line on success identifies a seat to omit from panel setup and launch. Show the dropout in the report and keep the other seats' original indices. A nonzero exit is a problem: show it and stop before starting the panel.

For an explicit second opinion, use the indexed pool selection in One open question here. If a required seat is unavailable, report the blocker and pause only the step requiring that seat. A playbook that starts no worker needs no preflight, and the [default review](common.md#default-no-extra-review) starts none.

For a review discovered during the run, check its seats when the branch is reached. For a panel, follow the panel adapter’s [Seats](orca-panels.md#seats) step 1. If an explicit user request or repo gate cannot run, report the blocker and pause the step that requires it. A hard-to-reverse change waits for its design review before proceeding and for its pre-PR review before opening the PR. For an optional technical question with no available reviewer, record `unreviewed: <the problem>` and report the open question with the evidence.

### Starting

Use the [execution record](common.md#execution-record) for all hosts. Keep one stable
`--unit` across host or seat changes. For concurrent attempts on separate panel seats,
use distinct unit IDs and a shared `--subject`. Pass the reviewed content digest via
`--revision` on a review or judge start. Supply `--actual-vendor` and that digest when
finishing it. To check coverage after integration use `review-status` with the final
subject, purpose, digest and complete list of author flags. A matching attempt is
evidence of execution. Read its decision and recheck panel quorum before accepting it.

Start every worker with `hstack_seats.py start`. Never call `orca orchestration worker-start` yourself, because only `start` checks the seat and records the request first.

```sh
python3 <hstack>/scripts/hstack_seats.py start --role <role> --worktree <selector> \
  --spec-file <spec> --instructions <hstack>/skills/poteto-mode/worker.md \
  --task-title <title> --record <record> --unit <stable-unit>
```

- Write the spec to a file first, under the run record's folder, not the repository. Make it stand alone: the goal, the scope, what the worker may edit, and the evidence that proves it is done.
- `--instructions` replaces the kickoff line `Read <path>/worker.md before anything else.` that `poteto-mode` asks for. Do not also write that line into the spec.
- `--worktree current --read-only` for ordinary reads shared with other readers. Omit the sharing flag for any write or commit-specific check. A worker that writes gets its own: `--worktree new-child --name <short-name>`. Its spec tells it to commit there and to report the worktree path, branch and commits. Its changes are not in your checkout, so before a later step reproduces, checks, stages or commits them, bring the commits in with `git cherry-pick`, or run that step in the worker's worktree.
- Use one `--record` file for the whole run. A new run gets a path that does not exist yet, such as `~/.local/state/hm2/hstack/runs/<date>-<HHMMSS>-<slug>.json`. `start` joins the Run an existing record names, so reuse a path only to resume that run. Add `--run <run id>` only when this session is bound to another Run.
- The run's `base_commit` records the coordinator's HEAD when the record was created. Each existing-worktree seat's `worktree_head` records its HEAD before dispatch, using the coordinator terminal's checkout for `current` even after a shell directory change. For a new worktree, pass a full Git object ID with `--base-branch` to record its commit once Orca identifies the worktree. An unpinned or unreadable starting commit is `null`. The record keeps the resolved `worktree_root` for collision checks. Direct and recovered starts both use the receipt's workspace path to resolve the pinned object. The worker may have committed by the time either answer arrives. A `path:` seat's `worktree` names the resolved directory. When an older record contains relative `path:` selectors, resume it from the original coordinator directory.
- An agy worker reads nothing outside its own workspace without asking. Pass every other path it must read with `--reads`. When `start` refuses those reads, start another seat of the role with `--index` or report that the step did not run.
- Keep at most four workers open at once.
- Run each `start` as its own shell call and read all of its output. Do not pipe it into `tail`, `head` or `grep`, and do not put several starts in one shell call: the shell then reports only the last command's exit code.

The last line `start` prints gives its outcome, so read the status from it:

```text
HSTACK_START status=<started|failed|refused|unknown> exit=<code> request=<request id|none>
```

When that line is missing, treat the start as `unknown`.

| `start` exit code | `status` | Meaning | Do |
| --- | --- | --- | --- |
| 0 | `started` | Started | End your turn. Orca wakes you |
| 1 | `failed` | Did not start | Report the stage and error it printed |
| 2 | `refused` | Refused before starting anything | Fix the arguments, or report what it named. Do not try another way. When it names an earlier start with an unknown outcome, see Resuming |
| 3 | `unknown` | Unknown whether it started | Do not start it again. See Resuming |

### Dropouts

- When an agy worker stops on its usage limit, confirm that its Dispatch failed, record its outcome and release it as Finishing says, then start the `agy fallback` seat once as another attempt at the same Task. A second failure on the same seat is a dropout. A `claude` or `codex` seat has no fallback, so its usage limit is a dropout.
- A worker waiting for its quota window is not a dropout. Tell the user.
- When a seat drops out and another vendor's seat still reports, go on and name the dropped seat in the result.
- When every other vendor's seat drops out, end the step unfinished. Never report a review or a cross-check that did not run as done.

### Finishing

When a worker has settled and you have read its report and usage, record its result, including for a worker Orca already closed:

```sh
python3 <hstack>/scripts/hstack_seats.py finish --record <record> --dispatch <dispatch id> \
  --accepted <count> --rejected <count> --reason "<which findings or contributions were used or dropped, and why>"
```

Add `--usage '{"input_tokens":1800,"output_tokens":320,"cost_usd":0.03}'` with the figures the CLI or transcript reports for that Dispatch. Omit unreported metrics. If none are available, omit `--usage` and the record stores `null`. For a settled worker without a result, pass `--dropout --accepted 0 --rejected 0` and the cause in `--reason`. A completed review with no findings uses the same counts without `--dropout`.

A start that failed before Orca gave it a Dispatch has no Dispatch id. Name it with `--request <request id>` instead of `--dispatch`, taking the id from its `HSTACK_START` line or the record. A seat that `start` refused has no entry in the record, so name it only in the report.

When verification or the arena pick is still pending, omit both counts and say what is pending in `--reason`. Run `finish` again with both counts and the decision once known. The first call records the UTC finish time in `finished`. Completing a pending decision or repeating a call keeps that time and the measured usage. Each retry has its own Dispatch.

- Release a settled worker that is still open with `orca orchestration worker-release --dispatch <dispatch id> --environment local`.
- Ask the user before deleting a worker's worktree. An unpicked candidate's changes live only there.
- List the released workers and the kept worktrees in the final report.

After the final report, when all workers have settled and every decision has been recorded, run `hstack_seats.py close-run --record <record>`. Keep the record open between batches, during review, or while waiting for a user decision.

### Resuming

Resolve native attempts through the originating host as the shared policy describes.
The Orca request lookup below applies only to Orca attempts. Keep each provider's IDs
with its original attempt even when switching hosts.

The run record holds each start's request id, Task id, Dispatch id and status. A start reads `starting` while it waits for Orca's answer. One still `starting` after its `start` process ended, or after the `deadline` it records, stopped before it could write the answer, so it counts as `unknown`.

`start` sends no new request for a seat whose start is `unknown`, or for any seat while the record has no Run and holds an `unknown` start. A seat is its role, its index and whether it is the agy fallback. Instead, `start` runs step 1's `request-show` for each such start before it checks the arguments and the seat for a new worker, so it also works when that seat's agent can no longer start or its spec file is gone. A `--run` that names another Run is refused first, and the record stays as it is. It records what a `completed` answer says and the ids a `pending` one names, prints what it found and exits 2. It starts nothing in that call, even when the answer settles the seat. Run `start` again only when you want another worker on that seat. Its last line names the request it asked about. A start that is still `starting` stops no other start of its seat. While the record has no Run, the next start waits for it.

When you come back to a run:

1. For each seat whose status is `unknown`, or `starting` while no `start` for it still runs, run `orca orchestration request-show --request <request id> --environment local --json`. `start` runs on the local Orca, so ask the same one. This needs no Run, so it works when the first start lost its response and the record's `run_id` is still empty.
   - `completed`: Orca recorded an outcome, which may be a failure. Read its `receipt`. Fill the record with it: started when `state` is `ready` or `starting`, which Orca reads as a live worker whose agent it still waits for, otherwise failed or unknown as the outcome says. Keep the Dispatch and Task ids it names even when the outcome stays unknown. Take the Run from `runId` when the record has none.
   - `pending`: the start is still running or was cut off. When its `receipt` names `accepted.dispatchId`, Orca accepted that Dispatch: keep the id in the record and check it with `orca orchestration worker-show --dispatch <dispatch id> --environment local --json`. Wait for the start if it runs. Otherwise follow Orca's recovery steps with that request id. `start` refuses the seat while its status stays `unknown`.
   - `absent`: not proof that nothing started. A first start has a `task_title` in the record: look for that Task in the record's Run with `task-list`, or, when the record has no Run, in each recent Run from `run-list`. A fallback start reuses the Task, so its title proves nothing: run `dispatch-show --task <task id> --environment local --json` and take its `dispatch` only when its `retry_of_dispatch_id` is the record's `retry_of`. Any other Dispatch, or none, does not identify this attempt. If you find the worker, fill the record. Otherwise keep the seat `unknown`, report it as unconfirmed and do not start it again.
2. Bind to the record's Run: `orca orchestration run-use --id <run id> --environment local`. When no Run was found, skip this step only. A seat that is still `unknown` stays unconfirmed in the record and in your report.
3. Match the other seats with the Run's workers and your messages.

## swarm

- Phase A step 3. The worker seat is the `swarm workers` line from `hstack_seats.py seats`. A matching seat runs natively. For other seats use `start --role "swarm workers"`. A model race takes its arms from the seats of `arena runners`, one arm per seat with `start --role "arena runners" --index <n> --race`, and names each arm's seat up front. Without `--race`, `start` reads the arm as an arena panel seat and refuses `current` and `new-child`. A retry or agy fallback of an arm keeps `--race`. Before the first Orca worker, run `preflight` for its role as [Before the first step](#before-the-first-step) describes.
- Phase B. With Orca workers, start at most four at a time. When a batch has reported, read the results, record each worker's result and release it as Workers' Finishing says, then start the next. Their worktrees stay.
  - A worker that writes gets `--worktree new-child --name <slug>-<n>`, plus `--base-branch <ref>` when the brief names a branch or commit, which is what `environment: "cloud"` and `cloud_base_branch` map to.
  - A worker that verifies or measures named SHAs, or must read another branch, gets its own worktree at that ref with `--worktree new-child --name <slug>-<n> --base-branch <ref>`, so your uncommitted changes never reach a result that names a commit. Any other worker that only reads gets `--worktree current`, and its brief forbids `git checkout` and `git switch`, so it never moves your checkout. This replaces the Claude Code adapter's "Tell the worker to check out `<b>` first" for Orca workers.
- Phase C. A worker that reported but left out its SHAs or method finished its Task, so it is not retried. Ask again once the way it first ran. An Orca worker, a `claude` arm of a model race included, gets a new Task on the same seat: `start` with the same `--role` and `--index`, and `--race` for an arm, a spec that names what was missing, and the same worktree (`path:<worktree>`, or `current`). A worker that first ran as a native agent gets a new native call. `--task` with `--retry-of` is only for a Dispatch that failed or was lost.
- Every worker that started has its result recorded and is released before the report, as Workers' Finishing says. The report lists them and the kept worktrees.

## setup-pstack

Follow the skill with these changes. They replace the Claude Code adapter's section on it.

- Detect. Claude seats take full model ids that this Claude Code can run, such as `claude-opus-5-5` and `claude-fable-5-2`. agy seats take the ids `agy models` lists, and only `gemini-*` ids without `orchestrator`. Leave Codex seats without a model unless the user names one. The aliases `inherit-parent` and `auto` are not seats: do not offer or write them.
- Load. Read `~/.config/hstack/seats.md` if it exists. There are no old defaults to replace and no `# defaults` line. Report unknown roles and keep the file intact until the user resolves them.
- Defaults. Use `seats --defaults` for this host only on missing roles. Preserve every explicit line, including defaults written by older setup versions. To follow each host’s default for a role, the user can remove just that role’s line. A panel requires at least two seats. Check reviewer eligibility at execution time.
- Budget. Adjust only explicit effort values and the suffixes of explicit agy models using IDs from `agy models`. Keep omitted roles absent. A `# budget:` comment describes configured seats only. It cannot limit inherited effort. Never write a bare `claude` line. To change inherited effort, change the parent session or explicitly configure the role.
- Validate. Write the file, then run `python3 <hstack>/scripts/hstack_seats.py validate`. Fix every line it reports and run it again until it passes.
- Write. Save only changes the user confirms. Preserve untouched lines and comments. Changing host does not rewrite seats.md. Leave unspecified roles absent.
- Steps 7 and 8. Offer step 7. Skip step 8: hstack does not include `create-formal-verification-skill`.
