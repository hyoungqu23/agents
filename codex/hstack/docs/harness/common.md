# Shared hstack policy

Apply these decisions in Claude Code and Codex before choosing tools or starting workers. They override playbook instructions to delegate every implementation or always start an extra reviewer. Use the current host adapter for execution details. Respect user constraints and required repository gates throughout.

## Decide before starting

1. Identify the behavior, success check, affected contracts and any required reviews under [Exceptions](#exceptions). Check these first even for a small fix. An authentication change, for example, waits for Arena during design and Interrogate before opening a PR.
2. Honor an explicit request for a panel. Before each external or paid action, check existing authorization, vendor restrictions and any budget. Use a previously agreed execution policy or explicit authorization for the requested vendor and cost. A generic hstack invocation alone grants no external spending authority. Proceed within the agreed scope without asking again. Ask only for missing permission or a budget decision that blocks required work. If forbidden, unavailable or declined, pause the affected required step and report what remains. For an optional review, record `unreviewed` and the reason, then continue.
3. Choose who implements each behavior using the table below. Reassess when the scope or risk changes. Keep required gates even on the direct path.

| Work | Execution |
| --- | --- |
| One clear bug or small change | The coordinator reproduces, fixes and verifies it on the same surface. Skip worker preflight for direct work. |
| Ordered writes to a shared file or contract | Keep one writer. Delegate independent investigation or verification only when useful. |
| Independently testable changes with disjoint writes | Give each worker a bounded scope, starting revision and success check. Use separate worktrees. If isolation is unavailable, serialize writes. |
| Explicitly requested delegation | Follow the requested mode within the available permissions. Report any unmet requirement. |

For each unit, record the decision and reason, actual contributors and vendors, affected files, revision, verification and gaps. Inspect each delegated diff and its evidence. After integrating, rerun the affected user journeys and normal controls. Recheck review coverage after edits, including conflict resolutions and borrowed candidate code. Report direct work from observed results.

For any cross-vendor review, exclude every contributing vendor for that unit. Count semantic integration edits and uncertain edits as contributions. Applying an unchanged patch preserves its authorship. For a design opinion, use the design authors. If authorship is unknown or no eligible reviewer remains, pause the required review. After any change to reviewed content, invalidate the affected review and repeat the required check. Keep Arena candidates anonymous until the pick. Its judge must be a separate agent who wrote none of the candidates. Ordinary verification has no vendor requirement. Never silently replace an unavailable vendor with the session model.

## Native delegation

Direct work needs no seat lookup, worker, Orca environment or agent startup. Reproduce,
implement and rerun the same check in this session. For delegation use the host's
actual tool list and permissions. A configuration flag alone proves no capability.
In these commands replace SEATS with the absolute path of `scripts/hstack_seats.py`
inside this plugin, and HOST with `claude` or `codex`.

These rules replace the upstream Task model defaults, effort adjustments and
Swarm fallback commands (see [Steps this replaces](#steps-this-replaces)).
For ordinary roles omitted from seats.md, request inheritance from the current
parent session at each new spawn. Omit both model and effort. Never copy settings
from disk or pass the parent's current values as overrides. Existing workers keep
their configuration. A file entry stays explicit even when it matches an old default.
An omitted Swarm seat can now run every worker at the parent's maximum effort.
Before fan-out report the worker count and possible cost increase. For #155 record
parent effort, worker count, total tokens and costs when available.

1. Call `python3 SEATS --host HOST route --role ROLE`. Add `--native-available` only if
   the host can start an independent worker and retrieve its result. For explicit
   choices, add `--native-model` and/or `--native-effort` only for fields the actual
   tool can honor for this seat. Repeat these flags on native-reserve. A missing
   required capability blocks delegation. Offer to remove that role's line to inherit
   or ask about a supported external route. Never switch vendors automatically.
   Ordinary same-vendor Orca starts are currently refused. Add `--required`
   for requested delegation. Use `--parallel` and either `--read-only` for readers or
   `--isolated` for workers with confirmed independent writable checkouts. With
   `parallel: false`, wait for the current writer before starting another. For direct
   fallback do the work yourself. For `orca` follow the Orca adapter after checking
   permission. If an explicit seat or required review cannot run, hold that step.
2. For `native`, prepare the checkout before launch. Run
   `python3 SEATS --host HOST native-reserve --record RECORD --unit UNIT --role ROLE --path CHECKOUT`.
   Run from the coordinator checkout. For verification at a particular commit,
   pass `--verify-commit SHA` (full ID) to both route and native-reserve, and
   `--isolated` to route. Prepare a clean sibling with
   `git worktree add --detach CHECKOUT SHA` before reservation. Never share it,
   even for reads. Use a full checkout without assume-unchanged or skip-worktree
   entries. If refused, prepare a fresh worktree without changing the user's index.
   Recheck HEAD and cleanliness on arrival before verification.
   Add `--read-only` only for a worker forbidden to write. On refusal stop. Save the
   returned attempt_id and request_id and include them in the worker brief.
3. Check that the reserved seat and source agree with route. Start a fresh non-fork
   host agent once. Require it to confirm its working directory and
   starting commit before edits. Collect the host ID and run
   `python3 SEATS --host HOST native-confirm --record RECORD --attempt ID --worker HOST_ID`.
   Use `--failed` instead of `--worker` only for proven failure to start. A timeout
   stays unknown. Resume by inspecting the original session and the checkout.
4. When evidence arrives, repeat native-confirm with the same attempt and worker,
   adding `--observed-model ID` and/or `--observed-effort LEVEL` with
   `--observed-from SOURCE`. Supply only observed fields. Preserve the raw effort
   even for minimal, max or ultra. A repeat fills missing fields and rejects conflicting
   observations. Report each unavailable value as UNVERIFIED. Compare observations
   with the parent at spawn for inheritance, or the explicit seat for fixed fields.
   Record a mismatch and hold any dependent result. Never restart a confirmed worker
   because of missing or conflicting evidence. Read the report, check the diff and run
   `python3 SEATS finish --record RECORD --attempt ID --accepted N --rejected M --reason REASON --evidence PATH`.
   Preserve the worker's checkout until its changes have been integrated and verified.
   When all attempts and decisions in this workflow are settled, run
   `python3 SEATS close-run --record RECORD` once after the final report.

If a native worker used a different explicit model or effort, do not accept its
contribution. Late evidence moves any prior acceptance to `invalidated_outcome`
and reopens the decision, even after close-run. Reassess dependent work and record
`finish --record RECORD --attempt ID --accepted 0 --rejected N --reason REASON`
before closing again. A previously closed run stays closed to new workers. Keep
the original evidence and use a new run for any required replacement.

## Execution record

Use a single absolute record path per workflow, including across sessions. Give each
independent task a stable `--unit` before dispatch. Never derive it from a seat index,
host or worktree. Keep it through retries and host changes. Use distinct IDs for
parallel candidates and separate review tasks. A new attempt and request get unique
IDs before dispatch. The record's workflow_id groups attempts. The run_id, task_id and
dispatch_id fields belong to Orca. Native attempts use their host worker ID.

A missing reply leaves the attempt unknown. Query the original provider or inspect
the originating session before any new request. A native worker ID confirms a start,
and only positive proof of nonexecution permits a failed-start confirmation. Never
restart an unresolved writer. Keep unrelated writes in distinct worktrees. Preserve
old records without unit IDs under the original seat recovery rules.

Use one revision format per review scope on both hosts. For a full commit use
`git rev-parse '<commit>^{tree}'` (substitute the commit). For a frozen working
tree use its saved tree ID. For a document or ordered candidate bundle use
`python3 -c "import hashlib,sys; print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest())" < file`
on the exact bytes reviewed. Recompute on the same scope before accepting coverage.

For reviews record the subject (the behavior ID), digest of the reviewed content,
purpose and every author vendor. After integration compare the digest and author set
again. Retain obsolete results as history and repeat any missing required review.
Record the worker report or transcript path with `finish --evidence`. Record each
candidate's vendor, selected letter and judge in the final decision after the pick.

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
| Verdict | `VERIFIED` when observed matches expected, `FAILED` when it does not, `UNVERIFIED` when no path ran to the end. For the [default review](#default-no-extra-review), the final report also uses `UNVERIFIED` until the coordinator can read the evidence for that run |

### Pick the path

Try these in order for the behavior you change or reproduce:

1. The repo's own path for this behavior: a `verify-*` project skill, found in the project skill directories for the current host, or an E2E spec, CLI invocation or test script that the repo already names in its package scripts, Makefile, README or CI workflow. Run it. Reading it is not running it. The path is `project`.
2. If the repo has no such path, or its path stops before the behavior can be observed, record what blocked it and use a public tool that fits the program: browser automation for a web UI, a shell or PTY run for a CLI, and HTTP requests for a service. Check a CLI by its exit code, its output and the files it writes. The path is `public-tool`. Run `build:dogfood` only when the user asks for QA or dogfood.
3. When no path can run because of the environment, a permission or the data, the path is `none` and the verdict is `UNVERIFIED`. Report each path you tried, the condition that blocked it and the behaviors left unconfirmed.

A path counts only when it runs the behavior where its user meets it: the screen for a UI, the command for a CLI, the request for a service. A passing typecheck, lint or unit test is not a UI or CLI verification. Report those checks beside the record. They never change its verdict.

### Act on the verdict

- On `FAILED`, the implementer that wrote the change fixes it and reruns the same path. Add no reviewer for it. An implementer that runs the path itself loops before it reports. When you find `FAILED` after it reported, return the record to that implementer through the host's messaging tool. When that implementer is gone, start a fresh one with its branch and the record.
- `UNVERIFIED` is never a pass. Report it as `UNVERIFIED` in the reply and the PR, never as done or passed.
- At the base commit, record a reproduction only when the observed failure matches the reported symptom. An unrelated failure or a run that never reaches the trigger leaves reproduction unconfirmed.

### Fill a missing step

When a missing setup step blocks the journey on either the project or public-tool path, first try to recover it from the repo. For a step you can establish, such as launching the app, seeding data, a test account, logging in, or reaching the screen or command, add only that step to the repo's existing command or README, in the same change. When the repo's description already reproduces the journey, add nothing. Do not add a profile or a `verify-*` skill. `create-verification-skill` is for a repo where several steps repeat across tasks.

After adding a step, verify the written procedure with a fresh worker in an isolated checkout of the commit containing the step. Give it no conversation history. If isolation or delegation is unavailable, report the handoff as unverified. The brief names only the behavior, the repo files that hold the steps, the record shape above and an evidence folder outside the worktree. The agent follows only the written steps and writes its own record. The handoff passes when both agents reached the target behavior and observed the same result with the same verdict. For a bug reproduction, both must observe the reported symptom. An `UNVERIFIED` record leaves the handoff incomplete. When they differ, the written steps still miss something. Add it and run the handoff again. Removing the worktree leaves the evidence folder, and the report names it.

### Steps this replaces

| pstack step | Here |
| --- | --- |
| [poteto-mode, Non-negotiables](../../skills/poteto-mode/SKILL.md#non-negotiables), "Shipping UI / IDE / CLI → `control-ui` or `control-cli`" | Write a record for each behavior the change ships, with a path from Pick the path |
| [poteto-mode, Subagents](../../skills/poteto-mode/SKILL.md#subagents), "Defaults for every `Task` call" and "an explicit model per role" | Use hstack seats. For omitted ordinary roles omit both model and effort at spawn. Preserve explicit selections. |
| [poteto-mode, Subagents](../../skills/poteto-mode/SKILL.md#subagents), "Match the model to the job" and "Verification always runs on the `swarm workers` model" | For omitted roles, including verification, omit both model and effort. Never raise, lower or cap the inherited effort by task or budget. Honor explicit seat fields without adjustment. |
| [swarm, Phase A](../../skills/swarm/SKILL.md#phase-a-frame) step 3, "Pick the worker model" and "If the rule or that line is missing" | For ordinary Swarm with no seat line, omit both model and effort. Ignore upstream fallback slugs. Keep the model race on its explicit panel seats. |
| [poteto-mode, Subagents](../../skills/poteto-mode/SKILL.md#subagents), "Give a fix round, a follow-up, a retry, or the next queue item to a fresh subagent" | For a `FAILED` record, Act on the verdict decides |
| [Bug fix](../../skills/poteto-mode/playbooks/bug-fix.md#bug-fix) step 1, "Reproduce it yourself on the matching surface via the control skill" | Reproduce with Pick the path. Ask the user to reproduce only after every path ends `UNVERIFIED`. The record's blocking condition is the stated reason |
| [Bug fix](../../skills/poteto-mode/playbooks/bug-fix.md#bug-fix) step 4, "Verify on the same surface" | Rerun the path that reproduced the bug, at the fix commit. The record turns from `FAILED` to `VERIFIED`. Paste both records in the reply |
| [Feature](../../skills/poteto-mode/playbooks/feature.md#feature) step 5, "Verify on the matching surface" | Write a record for each behavior the feature adds, at the head commit |
| [Refactoring](../../skills/poteto-mode/playbooks/refactoring.md#refactoring) step 6, "a smoke run on the matching surface via the relevant control skill" | Run the same path at the base commit and at the head. The base's observed is the head's expected |
| [Prototype](../../skills/poteto-mode/playbooks/prototype.md#prototype) step 5, "the control skill"<br>[Runtime forensics](../../skills/poteto-mode/playbooks/runtime-forensics.md#runtime-forensics) step 1, "the control skill"<br>[Perf issue](../../skills/poteto-mode/playbooks/perf-issue.md#perf-issue) step 1, "via the matching control skill"<br>[Visual parity](../../skills/poteto-mode/playbooks/visual-parity.md#visual-parity) step 4, "the control skill" | Reach and drive the app with Pick the path. The playbook still names what to capture. A scratch prototype has no repo path, so start at step 2 |
| [Autopilot-full](../../skills/poteto-mode/playbooks/autopilot-full.md#autopilot-full) step 4, "through its control skill"<br>[Shipping](../../skills/poteto-mode/playbooks/shipping.md#shipping) step 1, "with the matching control skill" | Each verifier writes a record for each load-bearing behavior with Pick the path. `PASS` and `PASS+NOTES` need `VERIFIED` records. A `FAILED` record posts `FAIL`. An `UNVERIFIED` record posts `UNVERIFIED`, which Shipping step 2 treats as no `PASS` |
| [figure-it-out, Phase C](../../skills/figure-it-out/SKILL.md#phase-c-run-the-loop), "VERIFIED, NOT VERIFIED, or INCONCLUSIVE" | `VERIFIED`, `FAILED` or `UNVERIFIED`. For a Phase C experiment that made no progress, record `FAILED`, revert it and test the next hypothesis. For an implementation defect, repair and rerun the same path. INCONCLUSIVE is `UNVERIFIED` |
| [figure-it-out, Phase E](../../skills/figure-it-out/SKILL.md#phase-e-verify-and-hand-back), "Check the whole against the Phase A predicate on the real product" | Write a record for each behavior in the predicate, at the final commit. An `UNVERIFIED` record leaves the predicate open |

## Reviews

Track each independently verifiable behavior through implementation and integration. Another seat reviews the work only when a branch below adds it. These rules replace the pstack steps in Overrides, which start a review or a panel on their own.

### What the run reports

Each run ends with the verification records that the Verification section asks for and a list of extra reviews. The list starts empty. Only a branch below adds an entry, and each entry has these fields:

| Field | Holds |
| --- | --- |
| `kind` | `single-reviewer`, `panel`, `repo-gate` or `trail-review` |
| `reason` | The branch that added the entry (`open question`, `repo gate`, `user asked` or `hard to reverse`) and the fact behind it, such as `hard to reverse: drops the sessions table` |
| `seat` | The seat as the seats file writes it, or the gate's name, such as `CODEOWNERS` |
| `question` | What the review was asked |
| `outcome` | What came back and what it changed: `no change`, `changed <files>, re-verified <verdict>`, `pending <owner>` or `unreviewed: <reason>` |

The final reply records each unit’s execution, then gives each behavior's verification path and verdict, then the count and one line per entry. `Extra reviews: 0` is a valid count.

```text
Execution of <unit>: <direct|delegated>, <reason>, by <contributors and vendors>
Native worker (if any): <requested>, <observed model and effort or UNVERIFIED>, <evidence and discrepancies>
Verification of <behavior>: <path>, <verdict>
Extra reviews: <n>
- <kind>, <seat>. Reason: <reason>. Question: <question>. Outcome: <outcome>.
```

### Default: no extra review

A change finishes with no extra review when all of these hold:

- Its success condition is clear.
- It is reversible. No hard-to-reverse case in Exceptions applies.
- Each user behavior it changes has a verification record whose verdict is `VERIFIED`.
- Before closing the change, the coordinator opens the Evidence for each changed behavior and checks that it shows the recorded start state, observed result and expected outcome. For inline terminal output, read the cited output in the transcript. If the evidence is missing, unreadable or for a different run, request evidence from the implementer and keep that behavior `UNVERIFIED` until it can be checked. A result that contradicts the expected outcome is `FAILED` and goes back to the implementer.
- The evidence leaves no open technical question.

This path adds no entry and starts no reviewer, so a reviewer seat that is missing or broken cannot stop it. A repo gate or a review the user asked for still adds its own entry, as Exceptions says. A `FAILED` record goes back to the same implementer, as the Verification section says. A behavior without a `VERIFIED` record does not finish on this path, and a review does not replace the missing record. Report it `UNVERIFIED`, as the Verification section says.

### One open question

When the evidence leaves one technical question that needs an independent answer, send that question to one reviewer. A question that a run could settle is not open. Run it first, as poteto-mode's Non-negotiables say for a fork.

Use the host adapter to select an eligible reviewer. Provide the evidence, expected behavior and question. Request a read-only answer. If it changes the implementation, verify the affected behavior again and record the outcome.

The entry's kind is `single-reviewer`. `interrogate` needs two seats at least and never runs for an open question. A second open question is a second entry with its own reviewer.

### Exceptions

Each of these applies in full. Its entry's reason names the exception, so a reader of the reply can tell it from a default run.

| Exception | Kind | What runs |
| --- | --- | --- |
| A gate the repo requires: a required review, `CODEOWNERS`, a CI gate, or a review rule in the repo's agent instructions | `repo-gate` | The gate as the repo writes it. Run the CI commands that can run here and follow the review rule. Record each required reviewer or code owner as `pending <owner>`. No hstack seat replaces a person the repo requires |
| A panel or review the user explicitly asked for, such as `/hstack:arena`, `/hstack:interrogate`, "get a second opinion" or a review of the trail | `panel`, `single-reviewer` or `trail-review` | What the user asked for, in full. Use the host adapter for panel setup or a single independent reviewer. A trail review is `show-me-your-work`'s cross-model review |
| A pre-review of a hard-to-reverse change: a data migration or deletion, a public API or schema contract, auth or permissions, or infra or deploy | `panel` | pstack's one-way-door routes. `architect` runs `arena` while the design is still open, and `interrogate` reviews the change before you open its PR |

### Product choices

When the expected behavior depends on a product choice, the owner makes it. Give the owner a demo (a screen capture, a recording or command output) and the options. No review panel decides product intent, and handing the choice to the owner adds no entry.

### Overrides

| pstack text or step | Here |
| --- | --- |
| [Bug fix](../../skills/poteto-mode/playbooks/bug-fix.md#bug-fix) step 3, "Delegate implementation to a subagent" | Apply Decide before starting to investigation and implementation. The coordinator may fix a single bug directly. |
| [Feature](../../skills/poteto-mode/playbooks/feature.md#feature) step 4, "Delegate code-writing to a subagent" | Choose the writer per independent behavior. Serialize shared writes. |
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
