# Orca adapter

Read this after [the Claude Code adapter](claude-code.md). Where the two disagree, this file wins.

hstack runs other vendors' models as Orca workers. It never runs a Codex or agy seat on the session model, so a review that should come from another vendor never comes from Claude.

## Names

This plugin is installed as `hstack`, not `pstack`.

| Claude Code adapter | Here |
| --- | --- |
| `/pstack:<name>` when you tell the user what to type | `/hstack:<name>` |
| `<pstack>`, the plugin folder | The hstack plugin folder, two levels above a skill's `SKILL.md`. `<hstack>` below is the same folder |
| Install with `/plugin marketplace add cursor/plugins` and `/plugin install pstack@cursor-plugins` | Never suggest it. hstack is already installed, and pstack would run without this file. |
| `pstack:poteto-agent`, `pstack:comment-sicko` as `subagent_type` | Neither is registered. `Read` `<pstack>/upstream-agents/<name>.md`, start a `general-purpose` agent, and put that file's body at the top of its brief. Ignore the file's `model:` line. |

## Project skills

Codex and agy read a project's skills from `.agents/skills/`, and Claude Code reads them from `.claude/skills/`. A project skill that a skill writes, such as the `verify-<app>` skill from `create-verification-skill`, lives in `.agents/skills/` and is linked into `.claude/skills/`, so every seat finds the same file. Claude Code follows the link.

| Claude Code adapter | Here |
| --- | --- |
| `.cursor/skills/<path>/` in a project, which the Claude Code adapter maps to `.claude/skills/<path>/`. `<path>` is the skill's folder under `skills/`, such as `verify-app` or `sam/sam-mode` | Write `.agents/skills/<path>/`, link it into `.claude/skills/<path>` as below, and commit both |
| Finding a project skill, such as `maintain-verification-skill`'s `.cursor/skills/verify-*/` | Look in `.agents/skills/` first, then `.claude/skills/`. A skill found only in `.claude/skills/` is still the target; offer to move it and link it |
| `~/.cursor/skills/`, the user's own skills | `~/.claude/skills/`, as the Claude Code adapter says |

Link from the top of the project. The link is relative to its own folder, so it works for a skill in a category folder, and running it again for a skill that is already linked changes nothing. When `.claude/skills/<path>` exists and is not that link, it stops; tell the user instead of replacing it:

```sh
src=.agents/skills/<path> dst=.claude/skills/<path>
if [ -L "$dst" ] && [ "$(cd "$dst" && pwd -P)" = "$(cd "$src" && pwd -P)" ]; then
  echo "already linked"
elif [ -e "$dst" ] || [ -L "$dst" ]; then
  echo "$dst exists and is not the link" >&2; false
else
  mkdir -p "$(dirname "$dst")" &&
  ln -s "$(python3 -c 'import os, sys; print(os.path.relpath(sys.argv[1], os.path.dirname(sys.argv[2])))' "$src" "$dst")" "$dst"
fi
```

## Following the repo's conventions

### Which example to copy

Before copying the nearest example, check it against the currently supported API and the repo’s conventions. A deprecated API, a forbidden dependency or a legacy wrapper can make a nearby example out of date.

1. Find the currently supported API or a representative call site. Look in recent commits to the same kind of code, the repo's agent instructions, the lint configuration and the package's public exports.
2. Write the change against it.
3. In the report, give the `file:line` of the call site you copied and of the rule that makes it current. When a recent commit is the evidence, give its SHA.

Leave legacy code outside the change's scope as it is.

| pstack | Here |
| --- | --- |
| `poteto-mode`'s Migrate Callers Then Delete Legacy APIs, "Migrate and delete in one wave." | It applies to an API that this change adds or reshapes. Following an API that already exists does not make the old API's other callers part of the change |

### Mistakes that repeat

During implementation or reflection, when the same cause makes a mistake in two different tasks, read `<hstack>/skills/correct/SKILL.md` and follow it for that cause. Do not add another instruction to a review, a skill or a prompt. Several comments in one review count as one task. `correct` fixes the mistake class at the highest level that works: the code's structure, then types, then a lint or CI check whose error names the fix, then a test, and docs last.

| pstack | Here |
| --- | --- |
| `correct`'s "A class counts once it has happened twice." | Twice means two different tasks. Several comments in one review count once |
| `correct`'s "Prove each new check fails on a real past mistake." | Also show that it passes on the allowed normal case. Paste both outputs |
| `reflect`'s "What a lint, script or check could enforce goes to the backlog, not into prose." | When its cause made the same mistake in two different tasks, follow `<hstack>/skills/correct/SKILL.md` as described above |

## Skills that are not installed

`make-bot-ui`, `statechart`, `create-formal-verification-skill` and `maintain-formal-verification-skill` are not part of hstack. Where a skill offers or calls one of them, say that hstack does not include it and continue without it.

| Skill named | Here |
| --- | --- |
| `/deslop` from `cursor-team-kit` | Skip with the line `Skipped in hstack: /deslop. hstack has no equivalent.` |
| `control-ui` or `control-cli` from `cursor-team-kit` | Follow Verification |

## Verification

hstack picks the path that runs a behavior, runs it and reports the result. The product repo owns its seed data, user journeys and domain rules.

Every step that verifies or reproduces a behavior writes one record per behavior in its reply or report:

| Field | Holds |
| --- | --- |
| Behavior | The user action and the result it should produce |
| Path | `project`, `public-tool` or `none`, and the skill, spec, command or tool that ran |
| Start state | The commit, and the setup, seed data and account the run used |
| Steps | The command that ran, or the user actions in order |
| Expected | What the user should see. For a CLI, the exit code, the output and the files it writes |
| Observed | What the run showed, in the same terms |
| Evidence | Where the result files, terminal output or screenshots are kept |
| Verdict | `VERIFIED` when observed matches expected, `FAILED` when it does not, `UNVERIFIED` when no path ran to the end |

### Pick the path

Try these in order for the behavior you change or reproduce:

1. The repo's own path for this behavior: a `verify-*` project skill, found as Project skills says, or an E2E spec, CLI invocation or test script that the repo already names in its package scripts, Makefile, README or CI workflow. Run it. Reading it is not running it. The path is `project`.
2. If the repo has no such path, or its path stops before the behavior can be observed, record what blocked it and use a public tool that fits the program: browser automation for a web UI, a shell or PTY run for a CLI, and HTTP requests for a service. Check a CLI by its exit code, its output and the files it writes. The path is `public-tool`. Run `build:dogfood` only when the user asks for QA or dogfood.
3. When no path can run because of the environment, a permission or the data, the path is `none` and the verdict is `UNVERIFIED`. Report each path you tried, the condition that blocked it and the behaviors left unconfirmed.

A path counts only when it runs the behavior where its user meets it: the screen for a UI, the command for a CLI, the request for a service. A passing typecheck, lint or unit test is not a UI or CLI verification. Report those checks beside the record. They never change its verdict.

### Act on the verdict

- On `FAILED`, the implementer that wrote the change fixes it and reruns the same path. Add no reviewer for it. An implementer that runs the path itself loops before it reports. When you find `FAILED` after it reported, send it the record: `SendMessage` to an `Agent`, or a message to an Orca worker as Orca's guide says. When that implementer is gone, start a fresh one with its branch and the record.
- `UNVERIFIED` is never a pass. Report it as `UNVERIFIED` in the reply and the PR, never as done or passed.
- At the base commit, record a reproduction only when the observed failure matches the reported symptom. An unrelated failure or a run that never reaches the trigger leaves reproduction unconfirmed.

### Fill a missing step

When a missing setup step blocks the journey on either the project or public-tool path, first try to recover it from the repo. For a step you can establish, such as launching the app, seeding data, a test account, logging in, or reaching the screen or command, add only that step to the repo's existing command or README, in the same change. When the repo's description already reproduces the journey, add nothing. Do not add a profile or a `verify-*` skill. `create-verification-skill` is for a repo where several steps repeat across tasks.

After you add a step, run one handoff. Start a fresh agent for the `swarm workers` role, as Models says, with none of this conversation. An Orca worker gets `--worktree new-child --name <slug>-handoff --base-branch <commit>`, where `<commit>` holds the added step. An `Agent` call gets `isolation: "worktree"` and a brief that names that commit. The brief names only the behavior, the repo files that hold the steps, the record shape above and an evidence folder outside the worktree. The agent follows only the written steps and writes its own record. The handoff passes when both agents reached the target behavior and observed the same result with the same verdict. For a bug reproduction, both must observe the reported symptom. An `UNVERIFIED` record leaves the handoff incomplete. When they differ, the written steps still miss something. Add it and run the handoff again. Removing the worktree leaves the evidence folder, and the report names it.

### Steps this replaces

| pstack step | Here |
| --- | --- |
| [poteto-mode, Non-negotiables](../../skills/poteto-mode/SKILL.md#non-negotiables), "Shipping UI / IDE / CLI → `control-ui` or `control-cli`" | Write a record for each behavior the change ships, with a path from Pick the path |
| [poteto-mode, Subagents](../../skills/poteto-mode/SKILL.md#subagents), "Give a fix round, a follow-up, a retry, or the next queue item to a fresh subagent" | For a `FAILED` record, Act on the verdict decides |
| [Bug fix](../../skills/poteto-mode/playbooks/bug-fix.md#bug-fix) step 1, "Reproduce it yourself on the matching surface via the control skill" | Reproduce with Pick the path. Ask the user to reproduce only after every path ends `UNVERIFIED`. The record's blocking condition is the stated reason |
| [Bug fix](../../skills/poteto-mode/playbooks/bug-fix.md#bug-fix) step 4, "Verify on the same surface" | Rerun the path that reproduced the bug, at the fix commit. The record turns from `FAILED` to `VERIFIED`. Paste both records in the reply |
| [Feature](../../skills/poteto-mode/playbooks/feature.md#feature) step 5, "Verify on the matching surface" | Write a record for each behavior the feature adds, at the head commit |
| [Refactoring](../../skills/poteto-mode/playbooks/refactoring.md#refactoring) step 6, "a smoke run on the matching surface via the relevant control skill" | Run the same path at the base commit and at the head. The base's observed is the head's expected |
| [Prototype](../../skills/poteto-mode/playbooks/prototype.md#prototype) step 5, "the control skill"<br>[Runtime forensics](../../skills/poteto-mode/playbooks/runtime-forensics.md#runtime-forensics) step 1, "the control skill"<br>[Perf issue](../../skills/poteto-mode/playbooks/perf-issue.md#perf-issue) step 1, "via the matching control skill"<br>[Visual parity](../../skills/poteto-mode/playbooks/visual-parity.md#visual-parity) step 4, "the control skill" | Reach and drive the app with Pick the path. The playbook still names what to capture. A scratch prototype has no repo path, so start at step 2 |
| [Autopilot-full](../../skills/poteto-mode/playbooks/autopilot-full.md#autopilot-full) step 4, "through its control skill"<br>[Shipping](../../skills/poteto-mode/playbooks/shipping.md#shipping) step 1, "with the matching control skill" | Each verifier writes a record for each load-bearing behavior with Pick the path. `PASS` and `PASS+NOTES` need `VERIFIED` records. A `FAILED` record posts `FAIL`. An `UNVERIFIED` record posts `UNVERIFIED`, which Shipping step 2 treats as no `PASS` |
| [figure-it-out, Phase C](../../skills/figure-it-out/SKILL.md#phase-c-run-the-loop), "VERIFIED, NOT VERIFIED, or INCONCLUSIVE" | `VERIFIED`, `FAILED` or `UNVERIFIED`. For a Phase C experiment that made no progress, record `FAILED`, revert it and test the next hypothesis. For an implementation defect, repair and rerun the same path. INCONCLUSIVE is `UNVERIFIED` |
| [figure-it-out, Phase E](../../skills/figure-it-out/SKILL.md#phase-e-verify-and-hand-back), "Check the whole against the Phase A predicate on the real product" | Write a record for each behavior in the predicate, at the final commit. An `UNVERIFIED` record leaves the predicate open |

## Seats

hstack keeps pstack's role names and gives each role seats instead of model slugs. A seat is a CLI and, for most CLIs, a model:

| Seat | Runs on |
| --- | --- |
| `claude <model> [<effort>]`, such as `claude claude-opus-5-5 xhigh` | Claude Code. `<model>` is a full Claude model id |
| `codex [<model> [<effort>]]` | Codex. With no model, Codex's own configuration decides |
| `agy <model>`, such as `agy gemini-4-neon-xhigh` | agy. Only `gemini-*` ids without `orchestrator`. The effort is part of the id |

The seats live in `~/.config/hstack/seats.md`, one `role: seat, seat` line per role. A role without a line takes its default. Neither `~/.claude/rules/pstack-models.md` nor `~/.cursor/rules/pstack-models.mdc` is read or written. To see every role's seats, run:

```sh
python3 <hstack>/scripts/hstack_seats.py seats
```

`agy fallback` is hstack's own role: the agy seat to use when an agy seat stopped on its usage limit. It starts as another attempt at the same Task, in the same run record:

```sh
python3 <hstack>/scripts/hstack_seats.py start --role <role> --worktree <selector> --fallback --task <task> --retry-of <failed dispatch> --record <record>
```

Add `--index` when the role has more than one agy seat.

## Models

These rows replace the Claude Code adapter's Models table and every skill's rules for picking a slug.

| pstack | Here |
| --- | --- |
| The role lines in `pstack-models.mdc` or `pstack-models.md`, and the skill's default slug for a role | The role's seats from `hstack_seats.py seats`. There is no `# defaults` line, so never tell the user to rerun `setup-pstack` for one |
| A subagent for a role whose seat is `claude <model> <effort>`, outside a panel | An `Agent` call with `model` set to the id's family (`claude-opus-5-5` is `opus`, `claude-fable-5-2` is `fable`, and likewise `sonnet` and `haiku`) and `effort` set to the seat's effort. Raise or lower the effort for the job as the skill says. `start` refuses to launch this seat with exit 2 |
| A subagent for a role whose seat is `codex` or `agy` | One Orca worker on that seat. See Workers |
| A panel seat of `arena runners` or `interrogate reviewers`, whatever its CLI | One Orca worker on that seat. See Panels |
| A second opinion "on another vendor's model", and the cross-model review in `show-me-your-work` | One Orca worker from the `arena cross-judge pool` role. `start` without `--index` picks the pool's first seat that is not `claude` |
| `-fast`, and "use the nearest valid slug of the same family" when a slug is rejected | Do not apply. When `start` refuses a seat, report the refusal. Never fall back to the session model |
| `reviewed by <model>` | The seat as the seats file writes it, such as `reviewed by codex` or `reviewed by agy gemini-4-neon-xhigh` |

## Reviews

hstack's unit of work is one implementer who reproduces, implements and verifies one user behavior. Another seat reviews the work only when a branch below adds it. These rules replace the pstack steps in Overrides, which start a review or a panel on their own.

### What the run reports

Each run ends with the verification records that the Verification section asks for and a list of extra reviews. The list starts empty. Only a branch below adds an entry, and each entry has these fields:

| Field | Holds |
| --- | --- |
| `kind` | `single-reviewer`, `panel`, `repo-gate` or `trail-review` |
| `reason` | The branch that added the entry (`open question`, `repo gate`, `user asked` or `hard to reverse`) and the fact behind it, such as `hard to reverse: drops the sessions table` |
| `seat` | The seat as the seats file writes it, or the gate's name, such as `CODEOWNERS` |
| `question` | What the review was asked |
| `outcome` | What came back and what it changed: `no change`, `changed <files>, re-verified <verdict>`, `pending <owner>` or `unreviewed: <reason>` |

The final reply gives each behavior's verification path and verdict, then the count and one line per entry. `Extra reviews: 0` is a valid count.

```text
Verification of <behavior>: <path>, <verdict>
Extra reviews: <n>
- <kind>, <seat>. Reason: <reason>. Question: <question>. Outcome: <outcome>.
```

### Default: no extra review

A change finishes with no extra review when all of these hold:

- Its success condition is clear.
- It is reversible. No hard-to-reverse case in Exceptions applies.
- Each user behavior it changes has a verification record whose verdict is `VERIFIED`.
- The evidence leaves no open technical question.

This path adds no entry and starts no reviewer, so a reviewer seat that is missing or broken cannot stop it. A repo gate or a review the user asked for still adds its own entry, as Exceptions says. A `FAILED` record goes back to the same implementer, as the Verification section says. A behavior without a `VERIFIED` record does not finish on this path, and a review does not replace the missing record. Report it `UNVERIFIED`, as the Verification section says.

### One open question

When the evidence leaves one technical question that needs an independent answer, send that question to one reviewer. A question that a run could settle is not open. Run it first, as poteto-mode's Non-negotiables say for a fork.

1. List the pool with `seats --role "arena cross-judge pool"`. In file order, preflight each non-Claude seat until one passes. Keep its index for the start:

   ```sh
   python3 <hstack>/scripts/hstack_seats.py preflight --role "arena cross-judge pool" --judge-index <n>
   ```

2. Write a spec that holds only the existing evidence (the commands, their output and the paths), the expected behavior and the question. Tell the reviewer to edit nothing.
3. Start one worker as Workers says, with `--role "arena cross-judge pool"`, `--worktree current` and the same `--index <n>`. If all eligible seats fail preflight, follow Before the first step for an unavailable review.
4. When the answer changes code, re-verify each affected behavior on the path that verified it before. Put the new verdict in the entry's outcome.

The entry's kind is `single-reviewer`. `interrogate` needs two seats at least and never runs for an open question. A second open question is a second entry with its own reviewer.

### Exceptions

Each of these applies in full. Its entry's reason names the exception, so a reader of the reply can tell it from a default run.

| Exception | Kind | What runs |
| --- | --- | --- |
| A gate the repo requires: a required review, `CODEOWNERS`, a CI gate, or a review rule in the repo's agent instructions | `repo-gate` | The gate as the repo writes it. Run the CI commands that can run here and follow the review rule. Record each required reviewer or code owner as `pending <owner>`. No hstack seat replaces a person the repo requires |
| A panel or review the user explicitly asked for, such as `/hstack:arena`, `/hstack:interrogate`, "get a second opinion" or a review of the trail | `panel`, `single-reviewer` or `trail-review` | What the user asked for, in full. A panel runs as Panels says. A second opinion is one worker from the second-opinion row in Models. A trail review is `show-me-your-work`'s cross-model review |
| A pre-review of a hard-to-reverse change: a data migration or deletion, a public API or schema contract, auth or permissions, or infra or deploy | `panel` | pstack's one-way-door routes. `architect` runs `arena` while the design is still open, and `interrogate` reviews the change before you open its PR |

### Product choices

When the expected behavior depends on a product choice, the owner makes it. Give the owner a demo (a screen capture, a recording or command output) and the options. No review panel decides product intent, and handing the choice to the owner adds no entry.

### Overrides

| pstack text or step | Here |
| --- | --- |
| [Feature](../../skills/poteto-mode/playbooks/feature.md#feature) step 4, "When the implementation admits multiple valid shapes (error handling, abstraction layer, test structure), delegate via the **arena** skill instead" and "Mandatory: no skip-with-reason escape" | Alternatives of that kind do not open `arena`. The implementer picks one and records why, in the trail when there is one and in the reply's "what you chose and why" |
| [Feature](../../skills/poteto-mode/playbooks/feature.md#feature) step 7, "If the design is contested, `interrogate` before shipping" | Not automatic. A contested technical point is an open question for one reviewer. A split in product intent goes to the owner. `interrogate` runs only as an exception |
| [Bug fix](../../skills/poteto-mode/playbooks/bug-fix.md#bug-fix) step 2, "an `interrogate` fan-out" | Not automatic, as for feature step 7 |
| [poteto-mode, Non-negotiables](../../skills/poteto-mode/SKILL.md#non-negotiables), "Bakeoff → **arena**" | Only an exception opens `arena` |
| [poteto-mode, Non-negotiables](../../skills/poteto-mode/SKILL.md#non-negotiables), "Contested design → **interrogate**" | Only an exception runs `interrogate`. A contested technical point is an open question |
| [poteto-mode, Non-negotiables](../../skills/poteto-mode/SKILL.md#non-negotiables), "Long or unattended work → **show-me-your-work**" | Keep the trail. Its review follows the next row |
| [show-me-your-work](../../skills/show-me-your-work/SKILL.md#cross-model-review-of-the-trail), "Cross-model review of the trail" | Runs only as a `trail-review` exception, when the user or a repo rule asks for it. A long or unattended run alone is not a reason. The audit of the log against the transcript still runs |
| [show-me-your-work, Cross-model review of the trail](../../skills/show-me-your-work/SKILL.md#cross-model-review-of-the-trail), "Lead with the reviewer's model on its own line (`reviewed by <model>`)" | When no trail review ran, write `reviewed by none (<reason>)`, such as `reviewed by none (no exception applied)`. The flags under it come from your own audit |
| [poteto-mode, Subagents](../../skills/poteto-mode/SKILL.md#subagents), "A second opinion is the same prompt on another vendor's model" | Holds when the user asks for a second opinion. The reviewer for an open question gets only the evidence, the expected behavior and the question |
| [Architect](../../skills/architect/SKILL.md#architect), "For a large or contested design, run the **arena** skill" | Only for a hard-to-reverse design, as Exceptions says. Otherwise `architect` sketches two shapes and picks one, as its first paragraph says |
| [figure-it-out, Phase B](../../skills/figure-it-out/SKILL.md#phase-b-design-the-workflow), "For one-way-door design decisions, run the **architect** skill (it runs **arena**)" | Unchanged. A one-way door is the hard-to-reverse exception |
| [figure-it-out, Phase C](../../skills/figure-it-out/SKILL.md#phase-c-run-the-loop), "Pair delegated work with a judge" | The judge is the unit's verification record. A reviewer seat joins only through a branch above |

## Workers

Follow Orca's own guide for everything after a worker starts: ending your turn, being woken, reading messages, answering questions and handling escalations. Run `orca skills get orchestration` once per session before the first worker and follow it, except where this section says otherwise.

### Before the first step

Before the first step of a playbook, check every role that has a `codex` or `agy` seat and that the playbook is certain to start as a worker. These are the playbook's own role when its seat is `codex` or `agy`, and the role of a reviewer or panel that the user's request already asks for:

```sh
python3 <hstack>/scripts/hstack_seats.py preflight --role <role> [--role <role> ...] [--reads <path> ...]
```

For an explicit second opinion, use the indexed pool selection in One open question here. When no required seat can run, show the problem and stop before the first step. A playbook that starts no worker needs no preflight, and the default path in Reviews starts none.

For a review discovered during the run, check its seats when the branch is reached. For a panel use Panels’ Seats step 1. If an explicit user request or repo gate cannot run, report the blocker and pause the step that requires it. A hard-to-reverse change waits for its design review before proceeding and for its pre-PR review before opening the PR. For an optional technical question with no available reviewer, record `unreviewed: <the problem>` and report the open question with the evidence.

### Starting

Start every worker with `hstack_seats.py start`. Never call `orca orchestration worker-start` yourself, because only `start` checks the seat and records the request first.

```sh
python3 <hstack>/scripts/hstack_seats.py start --role <role> --worktree <selector> \
  --spec-file <spec> --instructions <hstack>/skills/poteto-mode/worker.md \
  --task-title <title> --record <record>
```

- Write the spec to a file first, under the run record's folder, not the repository. Make it stand alone: the goal, the scope, what the worker may edit, and the evidence that proves it is done.
- `--instructions` replaces the kickoff line `Read <path>/worker.md before anything else.` that `poteto-mode` asks for. Do not also write that line into the spec.
- `--worktree current` for a worker that only reads. A worker that writes gets its own: `--worktree new-child --name <short-name>`. Its spec tells it to commit there and to report the worktree path, branch and commits. Its changes are not in your checkout, so before a later step reproduces, checks, stages or commits them, bring the commits in with `git cherry-pick`, or run that step in the worker's worktree.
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

Add `--usage '{"input_tokens":1800,"output_tokens":320,"cost_usd":0.03}'` with the figures the CLI or transcript reports for that Dispatch. Omit unreported metrics. If none are available, omit `--usage` and the record stores `null`. A dropout with no contributions gets counts of zero and the cause in `--reason`.

A start that failed before Orca gave it a Dispatch has no Dispatch id. Name it with `--request <request id>` instead of `--dispatch`, taking the id from its `HSTACK_START` line or the record. A seat that `start` refused has no entry in the record, so name it only in the report.

When verification or the arena pick is still pending, omit both counts and say what is pending in `--reason`. Run `finish` again with both counts and the decision once known. The first call records the UTC finish time in `finished`. Completing a pending decision or repeating a call keeps that time and the measured usage. Each retry has its own Dispatch.

- Release a settled worker that is still open with `orca orchestration worker-release --dispatch <dispatch id> --environment local`.
- Ask the user before deleting a worker's worktree. An unpicked candidate's changes live only there.
- List the released workers and the kept worktrees in the final report.

### Resuming

The run record holds each start's request id, Task id, Dispatch id and status. A start reads `starting` while it waits for Orca's answer. One still `starting` after its `start` process ended, or after the `deadline` it records, stopped before it could write the answer, so it counts as `unknown`.

`start` sends no new request for a seat whose start is `unknown`, or for any seat while the record has no Run and holds an `unknown` start. A seat is its role, its index and whether it is the agy fallback. Instead, `start` runs step 1's `request-show` for each such start before it checks the arguments and the seat for a new worker, so it also works when that seat's agent can no longer start or its spec file is gone. A `--run` that names another Run is refused first, and the record stays as it is. It records what a `completed` answer says and the ids a `pending` one names, prints what it found and exits 2. It starts nothing in that call, even when the answer settles the seat. Run `start` again only when you want another worker on that seat. Its last line names the request it asked about. A start that is still `starting` stops no other start of its seat. While the record has no Run, the next start waits for it.

When you come back to a run:

1. For each seat whose status is `unknown`, or `starting` while no `start` for it still runs, run `orca orchestration request-show --request <request id> --environment local --json`. `start` runs on the local Orca, so ask the same one. This needs no Run, so it works when the first start lost its response and the record's `run_id` is still empty.
   - `completed`: Orca recorded an outcome, which may be a failure. Read its `receipt`. Fill the record with it: started when `state` is `ready` or `starting`, which Orca reads as a live worker whose agent it still waits for, otherwise failed or unknown as the outcome says. Keep the Dispatch and Task ids it names even when the outcome stays unknown. Take the Run from `runId` when the record has none.
   - `pending`: the start is still running or was cut off. When its `receipt` names `accepted.dispatchId`, Orca accepted that Dispatch: keep the id in the record and check it with `orca orchestration worker-show --dispatch <dispatch id> --environment local --json`. Wait for the start if it runs. Otherwise follow Orca's recovery steps with that request id. `start` refuses the seat while its status stays `unknown`.
   - `absent`: not proof that nothing started. A first start has a `task_title` in the record: look for that Task in the record's Run with `task-list`, or, when the record has no Run, in each recent Run from `run-list`. A fallback start reuses the Task, so its title proves nothing: run `dispatch-show --task <task id> --environment local --json` and take its `dispatch` only when its `retry_of_dispatch_id` is the record's `retry_of`. Any other Dispatch, or none, does not identify this attempt. If you find the worker, fill the record. Otherwise keep the seat `unknown`, report it as unconfirmed and do not start it again.
2. Bind to the record's Run: `orca orchestration run-use --id <run id> --environment local`. When no Run was found, skip this step only. A seat that is still `unknown` stays unconfirmed in the record and in your report.
3. Match the other seats with the Run's workers and your messages.

## Panels

A panel runs one worker per seat of a role: `arena runners` for `arena`, `interrogate reviewers` for `interrogate`. Every seat, `claude` seats included, runs as an Orca worker through `start`, so one record, one resume and one cleanup cover the whole panel. These rules replace arena Phase A steps 3 and 4 and Phase B.

### Seats

1. Run `python3 <hstack>/scripts/hstack_seats.py preflight --role <role>` before anything else. When it prints a problem, show it and stop.
2. Start one worker per seat, in the order `seats` prints them, with `--index <n>`. Do not add or repeat seats. Keep at most four open: when a role has more seats, start the rest as earlier workers report and are released.
3. A seat that `start` refuses or fails to start is a dropout, and so is a seat that drops out later as Dropouts says. Go on while two seats remain and one of them is `codex` or `agy`. Otherwise end the skill unfinished: release the workers that have finished, and stop the ones still running with `orca orchestration worker-stop --dispatch <dispatch id> --environment local`.

### Worktrees

Each seat works in its own worktree, which you create before the start so the worker finds the changes in its own workspace. An agy worker then needs no `--reads`.

Freeze the scope once, before the first seat, so every seat starts from the same code even when a seat waits for a free slot. For `interrogate` the scope is the changes under review. For `arena` it is your checkout as it is, `<paths>` is `.`, and the base is the saved commit, so each candidate starts from your uncommitted work too.

1. Write `<paths>` relative to the top of your checkout: for `interrogate`, the paths the user named, each prefixed with `git rev-parse --show-prefix` when you are in a subfolder, or `.` when the scope is the whole branch. Use the same `<paths>` in the spec.
2. Save the commit, the base commit the seats diff from, the tracked changes, the untracked files and the files the scope holds under `<snapshot>`: the run record's path without `.json`, plus `-scope`, as an absolute path. A new run's record is new, so `mkdir` without `-p` refuses a folder an earlier run left. The `&&` stops at the first command that fails:

   ```sh
   cd "$(git rev-parse --show-toplevel)" &&
   mkdir -p "$(dirname <snapshot>)" &&
   mkdir <snapshot> <snapshot>/files &&
   git rev-parse HEAD > <snapshot>/head &&
   <base> > <snapshot>/base &&
   git diff --no-ext-diff --no-textconv --no-color --submodule=short --ignore-submodules=dirty --unified=3 --src-prefix=a/ --dst-prefix=b/ --binary "$(cat <snapshot>/head)" -- <paths> > <snapshot>/tracked.patch &&
   git ls-files --others --exclude-standard -z -- <paths> > <snapshot>/untracked &&
   rsync -a --from0 --files-from=<snapshot>/untracked ./ <snapshot>/files/ &&
   cp -p "$(git rev-parse --path-format=absolute --git-path index)" <snapshot>/scope.index &&
   git ls-files -z -- <paths> > <snapshot>/tracked &&
   GIT_INDEX_FILE=<snapshot>/scope.index git update-index -z --add --remove --ignore-skip-worktree-entries --stdin < <snapshot>/tracked &&
   GIT_INDEX_FILE=<snapshot>/scope.index git --literal-pathspecs add -f --pathspec-from-file=<snapshot>/untracked --pathspec-file-nul &&
   GIT_INDEX_FILE=<snapshot>/scope.index git ls-files -s -z -- <paths> > <snapshot>/scope.files
   ```

   `<base>` is `git merge-base <base branch> "$(cat <snapshot>/head)"` when the scope is the branch, or `cat <snapshot>/head` when it is only uncommitted work. When the block fails, report the command and its output and start no seat. A symbolic link whose target is missing is known to fail here.

   Keep the diff options. Without them your Git configuration decides what the patch holds: color, an external diff tool, or a `diff=` driver or textconv in `.gitattributes` writes text that `apply` skips without an error, a `diff.context` of 0 makes `apply` put an added line at the end of its file, and a submodule setting can drop a submodule's new commit. `--ignore-submodules=dirty` leaves out uncommitted work inside a submodule, which a patch cannot carry. The last five lines stage the scope in a copy of your index, so your own index stays as it is, and save each file's mode and object in `scope.files`, which the seat copy checks against. The tracked files go to `update-index` through a file, not a pipe, because a pipe hides a failure of the command on its left. `cp -p` keeps the index's time, for the reason Verify gives. `update-index` stages a submodule's new commit even when `.gitmodules` tells `git add` to ignore it, as the patch does. `--ignore-skip-worktree-entries` keeps a file that a sparse checkout leaves off the disk from being staged as deleted; the patch leaves it alone too. `--literal-pathspecs` makes `add` take each untracked file's name as it is, so a name such as `draft[12].txt` or `:notes.md` is not read as a pattern. `<paths>` stays a pattern, read the same way by every command here.

Then, for each seat:

1. Name its worktree `<slug>-<label>-<letter>`, such as `login-retry-adversary-a`: `candidate` for `arena`, `adversary` for `interrogate`, and letters in seat order. Never put a CLI, vendor or model in the name. Which seat has which letter is written only in the run record.
2. Create it from the saved commit:

   ```sh
   orca worktree create --environment local --name <name> --base-branch "$(cat <snapshot>/head)" --parent-worktree current --json
   ```

3. Copy the saved changes in and stage them. `apply --index` stages the tracked changes, deletions and files added with `git add -f` included; `--whitespace=nowarn` keeps an `apply.whitespace` setting from changing their lines. The `add` line stages the untracked files, each by its exact name as the snapshot does; `-f` keeps a `.gitignore` change outside `<paths>` from blocking them. The `cmp` line compares the seat's staged files under `<paths>` with `scope.files`, mode and content, so a change the patch lost or put in the wrong place stops here instead of starting a seat on old code. When `ls-files` fails, `cmp` gets nothing and stops the block too. When only untracked files changed, the patch is empty and the check still passes. The last line saves what the seat was given, which Verify compares with:

   ```sh
   git -C <worktree> apply --index --allow-empty --whitespace=nowarn <snapshot>/tracked.patch &&
   rsync -a --from0 --files-from=<snapshot>/untracked <snapshot>/files/ <worktree>/ &&
   git -C <worktree> --literal-pathspecs add -f --pathspec-from-file=<snapshot>/untracked --pathspec-file-nul &&
   git -C <worktree> ls-files -s -z -- <paths> | cmp - <snapshot>/scope.files &&
   git -C <worktree> write-tree > <snapshot>/<letter>.tree
   ```

   When it fails, do not start the seat. Report the command and its output, then compare `git -C <worktree> status` with yours and fix the copy by hand, or treat the seat as a dropout. When `cmp` reports a difference, the seat's files differ from yours even though `apply` succeeded. A rename that changes only letter case, and an untracked folder that is a Git repository of its own, are known to fail here.

4. Start the seat in it with `--worktree path:<worktree>`. A panel seat takes no other selector. `start` refuses with exit 2, before it starts anything:

   - a panel seat whose path is in the Orca coordinator terminal's worktree or the Git worktree the shell runs in.
   - a `path:` start in a Git worktree that another seat already uses in the same run record, when either of the two is a panel seat. A seat is its role, its index and whether it is a race arm. A retry or agy fallback of the same seat can reuse its worktree.

   `start` compares the tops of the Git worktrees, so a subfolder, a symbolic link or another spelling of a path counts as the same worktree. A path outside Git is compared as itself. For an ordinary seat, an existing-worktree selector such as `name:`, `branch:` or `active` is resolved with local Orca first. The start uses the exact path it checked. If the lookup fails, the start is refused. It checks the recorded root under the record's lock, including folders Orca assigned to earlier race arms. When an older selector has no saved root, the receipt must identify it before a panel can use the folder. Neither check looks at other run records.

   An arm of swarm's model race also takes an `arena runners` seat, but `start` reads it as a race arm only with `--race`. A race arm is not a panel seat. It may start on `current` or `new-child` and may share a worktree with another race arm or with a seat outside a panel, but not with a panel seat. The record marks it with `"race": true`.

### Spec

Write the spec as Workers says. Leave out `--instructions`: a panel worker follows its own brief, not `worker.md`. For `arena`, give every candidate the same spec: the task, the shared grounding written into the spec itself, since an agy worker reads nothing outside its worktree, and instructions to leave the artifact in its worktree and to report a short rationale naming the alternatives it considered and what it rejected. Never name a seat, vendor or model in it. For `interrogate`, give it `<paths>` and the base commit saved in `<snapshot>/base`, the same for every seat. Tell it that the commits and the copied changes are already in its worktree, so `git diff --cached <base commit> -- <paths>` shows the whole scope. Tell it to report with `worker_done`.

### Verify

Rerun each reported command yourself in that seat's worktree, where its repros are, after the worker reports. Read the output yourself; a worker's description of its output is not evidence.

First list what the worker changed in its worktree since it was given the scope, without touching its Git state. The first five lines compare through a separate index, so the worktree's own index stays as the worker left it, and it covers commits, deletions and untracked files. The separate index starts as a copy of the worktree's own index, so a tracked file that `.gitignore` matches is not reported as deleted, and a file the worker added with `git add -f` is reported. `cp -p` keeps the index's time, without which Git misses a file edited in the same second as the index was written and left the same size. `update-index` stages a submodule's new commit that `.gitmodules` tells `git add` to ignore, and `--ignore-submodules=dirty` shows it, so the list and Phase E see it. `--ignore-skip-worktree-entries` keeps a file that the seat's sparse checkout leaves off the disk from being listed, and brought into your checkout, as deleted. The diff still compares with what the seat was given. The `find` line lists every file written since, ignored files such as `.env.local` included. When any line fails, the last line deletes `<letter>.index`, so Phase D and Phase E never read a list that misses part of the change:

```sh
cp -p "$(git -C <worktree> rev-parse --path-format=absolute --git-path index)" <snapshot>/<letter>.index &&
GIT_INDEX_FILE=<snapshot>/<letter>.index git -C <worktree> add -A &&
GIT_INDEX_FILE=<snapshot>/<letter>.index git -C <worktree> ls-files -z > <snapshot>/<letter>.tracked &&
GIT_INDEX_FILE=<snapshot>/<letter>.index git -C <worktree> update-index -z --add --remove --ignore-skip-worktree-entries --stdin < <snapshot>/<letter>.tracked &&
GIT_INDEX_FILE=<snapshot>/<letter>.index git -C <worktree> diff --cached --no-color --ignore-submodules=dirty --name-status "$(cat <snapshot>/<letter>.tree)" &&
find <worktree> -newer <snapshot>/<letter>.tree -type f -not -path '<worktree>/.git' ||
{ rm -f <snapshot>/<letter>.index; false; }
```

When the block fails, report the command and its output. You cannot tell what that worker changed, so treat its change as unknown: for `interrogate`, report the seat's findings as unverified; for `arena`, leave the candidate out of the judge and the pick, and say why.

A failure that needs one of those changes, to the code under review or to a file it reads such as configuration, is the worker's, not the scope's. Keep the finding only when the command runs the scope's code and files as they were given, plus repro scripts and tests the worker added. When you cannot tell what the command reads, report it as unverified.

The command and the files it runs were written by the worker, and a rerun runs them with your permissions. Before each rerun, read the command and every script, test or fixture it runs that the worker added or changed. Rerun only with your session's sandbox on. Never turn it off for a rerun. A finding whose command reaches the network, reads credentials, writes outside the worktree, or cannot run inside the sandbox stays unverified: report it as unverified, not as verified or dropped.

### Finishing

Run `hstack_seats.py finish` as Workers' Finishing describes when each panel worker reports or drops out, then release it. Its worktree stays for Verify. If you released it with a pending decision, complete the same Dispatch's outcome after Verify or the arena pick. Ask before deleting the worktrees, and list them in the report with each letter's seat.

## interrogate

Follow the skill with Panels. Its "Run Phase A steps 3 and 4 and Phase B of the **arena** skill" means Panels' Seats, Worktrees and Spec with `interrogate reviewers`. Copying the scope's uncommitted changes is the snapshot and the per-seat copy in Worktrees. "Spawn each adversary as `generalPurpose`" is the Orca worker. The brief goes in the spec word for word, after the scope and the intent.

Its Verify step reruns each finding as Panels' Verify says. Add an **Unverified** list to the output for the findings that Verify could not rerun, each with the reason. In the output, name each adversary by its seat as the seats file writes it, such as `codex` or `agy gemini-4-neon-xhigh`.

## arena

Follow the skill with Panels, `arena runners` as the role and `candidate` as the label. Panels' Seats, Worktrees and Spec replace Phase A steps 3 and 4 and Phase B. Spawning more runners for more design directions, or repeating a model, is not done: one worker per seat.

- After each candidate reports, list what it changed since it was given the scope, as Panels' Verify does, through `<snapshot>/<letter>.index`. Do not diff against its `HEAD`: a candidate may commit only its own files and leave the frozen scope staged, and that diff would show the scope reversed.
- Phase C. Start the judge after every candidate has reported and been released, so it fits under four open workers:

  ```sh
  python3 <hstack>/scripts/hstack_seats.py start --role "arena cross-judge pool" --worktree current \
    --spec-file <judge spec> --task-title <title> --record <record> --reads <each candidate worktree>
  ```

  `start` picks the pool's first seat that is not `claude`. When a playbook checked the judge before its first step and that seat failed, check the next one that is not `claude` with `preflight --role "arena cross-judge pool" --judge-index <n>` instead of stopping, and pass the `--index` that passed to `start`. The judge spec gives the rubric, and for each candidate its worktree path and the files it changed, so the judge reads those files there. It names candidates only by their worktree, never by seat, and tells the judge not to edit anything. When `start` refuses or the judge drops out, start the next seat of the pool that is not `claude` with `--index`. When none is left, skip the judge and say so.
- Phase D. Read each candidate's change with `GIT_INDEX_FILE=<snapshot>/<letter>.index git -C <worktree> diff --cached --ignore-submodules=dirty "$(cat <snapshot>/<letter>.tree)"` and read the rationales from the reports.
- Phase E. Bring the base in from your checkout, which still holds the frozen scope. The `test` line stops when Verify left no `<letter>.index`: Git reads a missing index as an empty one, and the patch would then delete every file. The next line saves the tree the candidate left. The `--raw` and `grep` lines stop on a submodule the candidate moved: `git apply` cannot move a submodule in a checkout and skips it with only a warning. The list goes through a file, so a failing `diff` stops the block instead of leaving `grep` nothing to find. The `--binary` line saves the candidate's change as a patch, with the snapshot's diff options and for the same reason. The next three apply the patch to a scratch index at what the candidate was given and check that it gives the candidate's tree, before anything touches your checkout. The last line applies it from the top of your checkout: from a subfolder, a plain `git apply` applies nothing and still succeeds.

  ```sh
  test -f <snapshot>/<letter>.index &&
  GIT_INDEX_FILE=<snapshot>/<letter>.index git -C <worktree> write-tree > <snapshot>/base.tree &&
  GIT_INDEX_FILE=<snapshot>/<letter>.index git -C <worktree> diff --cached --no-color --ignore-submodules=dirty --raw "$(cat <snapshot>/<letter>.tree)" > <snapshot>/base.raw &&
  ! grep -E '^:([0-7]+ )?160000 ' <snapshot>/base.raw &&
  GIT_INDEX_FILE=<snapshot>/<letter>.index git -C <worktree> diff --cached --no-ext-diff --no-textconv --no-color --submodule=short --ignore-submodules=dirty --unified=3 --src-prefix=a/ --dst-prefix=b/ --binary "$(cat <snapshot>/<letter>.tree)" > <snapshot>/base.patch &&
  GIT_INDEX_FILE=<snapshot>/base.index git -C <worktree> read-tree "$(cat <snapshot>/<letter>.tree)" &&
  GIT_INDEX_FILE=<snapshot>/base.index git -C <worktree> apply --cached --whitespace=nowarn <snapshot>/base.patch &&
  GIT_INDEX_FILE=<snapshot>/base.index git -C <worktree> write-tree | cmp - <snapshot>/base.tree &&
  git -C "$(git rev-parse --show-toplevel)" apply --whitespace=nowarn <snapshot>/base.patch
  ```

  When the `test` line fails, run Verify for that candidate first, and leave the candidate out when Verify fails, as it says. When the `grep` line prints a line, the candidate moved the submodule it names: report the submodule and the commit it moved to, and stop. When `cmp` reports a difference, the patch does not reproduce the candidate's change: report that and stop. When it does not apply because your checkout changed, report that and stop. Fold grafts in by hand as the skill says.
- Phase F runs in your checkout.
- The synthesis note names candidates by letter and adds each letter's seat from the run record, so the reader learns which vendor wrote what only after the pick.

After the judge reports, record its result and release it as Workers' Finishing says. Ask before deleting the candidate worktrees; an unpicked candidate's work lives only there.

## swarm

- Phase A step 3. The worker seat is the `swarm workers` line from `hstack_seats.py seats`. A `claude` seat runs as `Agent` calls, as Models says. A `codex` or `agy` seat runs each worker as an Orca worker through `start --role "swarm workers"`. A model race takes its arms from the seats of `arena runners`, one arm per seat with `start --role "arena runners" --index <n> --race`, and names each arm's seat up front. Without `--race`, `start` reads the arm as an arena panel seat and refuses `current` and `new-child`. A retry or agy fallback of an arm keeps `--race`. Before the first Orca worker, run `preflight` for the role, as Panels' Seats step 1 says.
- Phase B. With Orca workers, start at most four at a time. When a batch has reported, read the results, record each worker's result and release it as Workers' Finishing says, then start the next. Their worktrees stay.
  - A worker that writes gets `--worktree new-child --name <slug>-<n>`, plus `--base-branch <ref>` when the brief names a branch or commit, which is what `environment: "cloud"` and `cloud_base_branch` map to.
  - A worker that verifies or measures named SHAs, or must read another branch, gets its own worktree at that ref with `--worktree new-child --name <slug>-<n> --base-branch <ref>`, so your uncommitted changes never reach a result that names a commit. Any other worker that only reads gets `--worktree current`, and its brief forbids `git checkout` and `git switch`, so it never moves your checkout. This replaces the Claude Code adapter's "Tell the worker to check out `<b>` first" for Orca workers.
- Phase C. A worker that reported but left out its SHAs or method finished its Task, so it is not retried. Ask again once the way it first ran. An Orca worker, a `claude` arm of a model race included, gets a new Task on the same seat: `start` with the same `--role` and `--index`, and `--race` for an arm, a spec that names what was missing, and the same worktree (`path:<worktree>`, or `current`). A worker that first ran as an `Agent` call gets a new `Agent` call. `--task` with `--retry-of` is only for a Dispatch that failed or was lost.
- Every worker that started has its result recorded and is released before the report, as Workers' Finishing says. The report lists them and the kept worktrees.

## setup-pstack

Follow the skill with these changes. They replace the Claude Code adapter's section on it.

- Detect. Claude seats take full model ids that this Claude Code can run, such as `claude-opus-5-5` and `claude-fable-5-2`. agy seats take the ids `agy models` lists, and only `gemini-*` ids without `orchestrator`. Leave Codex seats without a model unless the user names one. The aliases `inherit-parent` and `auto` are not seats: do not offer or write them.
- Load. Read `~/.config/hstack/seats.md` if it exists. There are no old defaults to replace and no `# defaults` line. A line whose role `hstack_seats.py` does not know is dropped; tell the user.
- Defaults. The defaults are what `python3 <hstack>/scripts/hstack_seats.py seats --defaults` prints. On a later run, compare each role in the file with them to tell which roles the user changed. Every panel role (`arena runners`, `arena cross-judge pool`, `interrogate reviewers`) keeps at least one `codex` or `agy` seat, because the coordinator is a Claude session and its judge or reviewers must be another vendor. `arena runners` and `interrogate reviewers` keep at least two seats.
- Budget. Move the effort of each `claude` and `codex` seat that names one, and the effort suffix of each `agy` id to an id `agy models` lists. Families are CLIs.
- Validate. Write the file, then run `python3 <hstack>/scripts/hstack_seats.py validate`. Fix every line it reports and run it again until it passes.
- Write. No frontmatter. Comment lines first, then the `# budget` line, then one line per role in the order `seats` prints them. Leave out the `agy fallback` line when no other role has an `agy` seat, so a machine without agy can pass `validate`. Overwrite the whole file.
- Steps 7 and 8. Offer step 7. Skip step 8: hstack does not include `create-formal-verification-skill`.
