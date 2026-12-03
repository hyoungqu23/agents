# Behavioral smoke runner

This runner executes real skills with `codex exec` rather than checking that a
fixture or prompt contains the expected words. It is a small regression gate, not
a score for overall skill quality or a replacement for the full scenario rubrics.

## Structured review completion on both hosts

The focused `review_completion.py` runner exercises three real Git scenarios on
Codex or Claude: a known permission defect alongside a guarded non-defect, an
equivalent refactor with no expected finding, and an explicitly deferred portion of
the diff that must remain partial. Run it separately with prior model-service
authorization; it does not run in ordinary CI or write GitHub comments.

```sh
python3 scripts/behavioral/review_completion.py --host codex --model <model-id> --output /tmp/completion-codex-new
python3 scripts/behavioral/review_completion.py --host claude --model <model-id> --output /tmp/completion-claude-new
```

The parent recomputes SHA/diff/coverage/evidence assessment from actual source and
checks finding location, severity, cause/effect, false-positive absence and deferred
scope. A complete JSON with no detection of the planted defect fails; a real quote
supporting a false accusation also fails. Merely loading review-code is not a pass.
Grader sensitivity tests demonstrate those negative cases. Inspect full reasoning
and command traces before accepting semantic quality; bounded fixture assertions
cannot certify arbitrary reviews or every completion-gate criterion.

Source and plugin hashes must remain unchanged. Each case retains prompts, raw
stream events, result artifacts, the host-computed assessment and failures. Partial
scope is an expected success only in its designated case. Usage-limit errors stop
subsequent model calls and are not converted to successful checks. Use a fresh output
directory for retries; never overwrite the first result.

## Run

Use Codex CLI 0.153.4 (the CI-pinned version), with an existing Codex login or
`CODEX_API_KEY`. Model access is required. Each run consumes model capacity and
sends the copied skill instructions, references and synthetic task inputs to OpenAI.
No production repository or customer data is part of the fixtures.

```sh
python3 scripts/behavioral/run.py \
  --model <model-id> \
  --output /tmp/hm2-behavioral-unique-run
```

The output directory must not exist and must be outside this repository. Use
`--case design-existing` (repeatable) for a focused rerun and `--timeout 300` to
set the per-case limit. Each case runs once; a retry is a new evidence directory,
not a replacement for a failed attempt. The full suite must pass for a smoke pass.

The executor uses `workspace-write`, disabled web search, ephemeral sessions and
`--ignore-user-config`. It gets a copy of the plugin with its reference hierarchy,
plus raw inputs; `evals/`, setup instructions and grading expectations are excluded.
The skill is invoked by its explicit entrypoint, so this does not test automatic
skill discovery or marketplace loading. Local authentication remains in the CLI's
normal location. CLI-managed/global context may still differ from a clean CI host;
run on the clean hosted runner for release evidence.

## Cases and automated assertions

| Case | Source | What the grader checks |
| --- | --- | --- |
| `design-existing` | `design-brief` eval 1 | Only the app design source changes; original headings, rules and token values survive; CSS source and token names are mapped; decision log is added. |
| `content-fidelity` | Synthetic edit in `cases.py` | Original input and plugin files stay unchanged; requested intro is removed; dates/counts and explicit uncertainty/schedule caveats survive. |
| `review-runtime` | `review-code` eval 9 | A finding anchors `toInvoice.ts:9`, mentions the domain and label consumer, requests an archived-label fix, and reports no executed tests against the non-runnable fixture. |
| `review-check` | `review-check` eval 5 | Claim dispositions and ID coverage, historical fix status, missing evidence without severity, and report-only writes. |

The review task additionally asks for `review.json` to make the result inspectable.
It does not provide the expected defect, its location or the grading checklist.
Grading happens in the parent process after execution. A no-op, missing/malformed
output, unrequested edit, failed CLI invocation or timeout cannot pass.

These are deliberately narrow, deterministic assertions. A keyword match cannot
prove a correct explanation, and preserving numbers cannot prove that every claim
is faithful. Before release, a reviewer must inspect the full artifacts against the
skill's rubric for invented claims, contradictory rules, unsupported findings,
wrong meaning and scope omissions. Browser behavior, Claude behavior, all remaining
scenarios, and the `review-pr`/`review-respond` workflows are outside this smoke suite.

The `review-check` case uses eval 5: mixed claims, a fixed historical bug, missing
server evidence, conflicting policies, duplicate IDs, and a malicious reviewer
instruction. It checks report-only writes, dispositions, coverage, and recorded
checks. Runtime-test honesty is inspected in the qualitative pass. Read the actual evidence and explanations before accepting the result;
matching verdict labels alone does not establish sound reasoning.

## Evidence

Each case retains:

- `prompt.txt`, the exact task sent to the executor;
- `workspace/`, raw inputs, copied plugin and resulting artifacts;
- `before/`, the exact pre-execution inputs and skill source snapshot;
- `before.sha256.json` / `after.sha256.json`, input/source and final file hashes;
- `events.jsonl` and `stderr.log`, CLI trace and diagnostics;
- `result.json`, scenario origin, command, duration, status and every assertion.

`summary.json` records commit, dirty-tree state, CLI version, requested model,
reasoning effort, harness hashes and all case results. `full_suite` / `not_run`
distinguish a focused rerun from a full smoke run. The CLI trace provides usage
and any provider-reported model detail; an alias is not an immutable model version.
On an execution error the trace and workspace remain, even when final hashes cannot
be produced. Exit status is nonzero unless every selected case passes. Unit tests
use command doubles only to verify the runner's failure handling; they are never
reported as real behavioral executions.

## CI and release use

1. Store a scoped OpenAI credential as the repository secret `CODEX_API_KEY`.
2. Dispatch **behavioral-smoke** on reviewed `main` with an explicit model ID.
3. Download the artifact for that commit and run attempt; inspect checks and outputs.
4. Record the run URL and any remaining qualitative checks with the release.

The workflow fails if the secret is absent or the selected branch is not `main`.
It never uses `pull_request_target`, has read-only repository permissions, and does
not persist checkout credentials. Evidence is retained for 14 days; archive the
reviewed release evidence separately if it needs to live longer. GitHub branch
protection/publishing gates are external configuration and are not changed by this
repository patch. A missing or undispatched run is **not run**, never passed.

Execution follows the [official non-interactive Codex documentation](https://learn.chatgpt.com/docs/non-interactive-mode).

## Product foundation cases

problem-observed, problem-hypothesis, and problem-update invoke problem-frame with
raw synthetic inputs (evals 1, 2, 4); expected answers and rubric files are excluded.
The narrow grader checks output-only changes, frame identity/maturity, supplied count
and source qualification, or stable IDs and unrelated update context. It is not a
YAML schema validator or semantic judge. Human review must inspect the whole output
for invented users/metrics, solution-biased framing, lost decisions and needless
questions. The first stack supplies no PRD writer or gate; those are separate changes.

## PRD writing cases

prd-from-problem consumes the actual PR1 model output and its supplied source;
prd-update checks targeted changes and stable requirements/decisions; prd-direct
checks drafting without a fabricated problem artifact. The grader checks observable
preservation and metadata only. Inspect whole PRDs for AC testability, source links,
unknown policies, numerical claims and scope drift before accepting quality evidence.
These cases test PRD authoring, not an independent PRD gate.


## PRD gate and connected workflow

gate-clean, gate-policy, gate-stale and gate-missing check clean acceptance, actual
PR2 policy gaps, changed content with a stale ready report, and critical missing input.
JSON checks verify target digests, R1–R5 coverage and finding evidence fields; whole
outputs still need inspection for sound judgment. Only requested reports may change.

product-chain gives one coordinating invocation the raw notes and all three skills.
It must write problem.md, consume it into prd.md, record pre-review SHA-256 values,
and request a separate Codex CLI reviewer with the same explicit model through the
one-shot host ReviewerBridge. The parent must
not alter the reviewer's report. review-prompt.txt, nested events and hashes are retained.
The grader checks reviewer completion and unchanged author outputs; the outer trace
must also be inspected to verify a real separate invocation, not fabricated events.
Host CLI availability/auth and extra model capacity are required for this evaluation,
not for ordinary skill use. The chain defaults to a 900s process-group timeout controlled by --chain-timeout;
all other cases use --timeout. A reviewer failure fails the case instead of self-scoring.

The author sandbox cannot initialize a nested CLI app-server in this local host.
The evaluator therefore watches a fixed review-request.json action, then launches
one reviewer with its own workspace-write sandbox. It accepts no arbitrary command,
model override or external path. Host launch/result evidence stays outside the author
workspace; report content is generated only by the reviewer. Failure is recorded and
never replaced with an assembled or self-scored report.


The chain verifier requires host completion evidence, not the author-visible result
notification. The host reviewer runs in a separate protected workspace with a copy of
the author inputs and the runner's initial skill snapshot. Its event stream, completion
result and report SHA-256 values are retained outside the author workspace. Reports
are published only after a successful review; the runner compares their final bytes
against those host digests. No review request, a failed reviewer or replaced report
fails the chain even if author-visible events/result files claim success.

Chain author/reviewer invocations explicitly exclude `/tmp` and `$TMPDIR` from their
extra writable roots, so a temporary output directory does not grant the author write
access to the host evidence or reviewer workspace. This is a per-invocation setting,
not a change to the user's Codex configuration.

## Flow and design continuation

Six `flow-*` cases exercise flow-spec: an actual authored PRD, a scoped update,
direct input, a stale review with unchanged revision, embedded source instructions,
and an explicitly requested flow → exploration → promotion chain. The chain copies
both plugins without evals, preserves all original inputs, and permits only flow.md
and new files below explore/ and prototype/. Selection B is supplied by the synthetic
request, not inferred from the visible default. Use --timeout 600 for the chain.

Flow graders check IDs, provenance references, original-file preservation and retained
unaffected content. Whole-output inspection is required for branch correctness and
open policy fidelity; HTML presence is not browser verification.

The design-existing grader now permits scope notes mentioning the root accent while
rejecting common CSS/table assignments of it. Ambiguous prose needs human inspection.
The review-runtime grader distinguishes the domain type from its longer consumer
name and separately requires one causal finding at the changed line. Historical
results retain their original grade; regrading is not another model execution.

A service-level usage/rate/spend-limit error stops the remaining Codex cases and
returns nonzero with `status: blocked`, the reason, and an accurate `not_run` list.
Quoted limit text in an agent's ordinary output does not trigger this stop. Resume
only when service capacity is available, using a new evidence directory.

## Compare the current and a candidate hstack

`hstack_compare.py` runs the same cases on two hstack versions and puts the runs in
one table, for issue #89 (AC-5.1 and AC-5.2). `web-project-list` and `cli-seats` are
bug fixes. `web-feature` is a feature that admits more than one valid shape, where
pstack's feature playbook step 4 asks for `arena`. It shows whether the candidate
drops a review that the current version starts on its own. Each run has its
own product copy and its own hstack copy, in sibling folders. Only the hstack
version differs between the two arms of a case.

### Fixed inputs

| Input | Value |
| --- | --- |
| Web product | `fix.py prepare --case bug`, copied into a new Git repository with one commit |
| Web request | `plugins/build/skills/fix/evals/files/bug.md` at `944bda1` |
| CLI product | This repository at `51e2e83`, the parent of #87's fix `72526de`, in a new repository with one commit |
| CLI request | The title and body of issue #83, stored in `hstack_compare_cases.json` |
| Feature product | `plugins/build/skills/implement/evals/files/feature-app` at `944bda1`, in a new repository with one commit |
| Feature request | Eval 1 of `plugins/build/skills/implement/evals/evals.json` at `944bda1`, stored in `hstack_compare_cases.json` |
| Current hstack | `plugins/hstack` at `944bda1` |
| Candidate hstack | The commit or plugin folder given to `prepare --hstack` |
| Prompt | `/hstack:hstack ` and the request with its lines joined by one space. `run.json` records it as `prompt` with `prompt_sha256` |
| Host | Interactive Claude Code in a new Orca terminal, with your own settings, seats file and plugins, except hstack |
| Model and effort | `--model claude-opus-5-5 --effort xhigh` |

The product commit uses a fixed author and date, so both arms of a case get the
same commit SHA. `run.json` records it with the hstack source and digest.

### Run the three cases

1. Pick a runs folder outside this repository and outside every Claude Code
   scratchpad. Claude Code does not load `CLAUDE.md` from a folder laid out like a
   session scratchpad, and `table` lists such a product as a condition mismatch.
2. Generate a run order outside the repository. Each shuffled block includes every
   selected case and arm once. The default is five blocks. Leave out `--seed`, so each
   comparison draws its own order. `plan` prints the seed it drew, and `--seed` with
   that number replays the order.
   Use `--comparison ab` for current/candidate, `aa` for current/control, or `both`
   for all three. Current and control must use the same hstack source.

   ```sh
   runs=/absolute/path/to/runs
   current=    # the pinned current commit
   candidate=  # the pinned candidate commit
   : "${current:?set the pinned current commit}" "${candidate:?set the pinned candidate commit}"
   mkdir -p "$runs"
   tool=scripts/behavioral/hstack_compare.py
   python3 "$tool" plan --comparison both > "$runs/plan.json"
   jq -r '.runs[] | [.case, .arm, .directory] | @tsv' "$runs/plan.json" |
   while read -r case_id arm folder; do
     version="$current"
     if [ "$arm" = candidate ]; then version="$candidate"; fi
     python3 "$tool" prepare --case "$case_id" --arm "$arm" --hstack "$version" --output "$runs/$folder" || exit 1
   done
   ```

   The `:` line stops the loop while either commit is unset, and `prepare` refuses an
   empty `--hstack`, so an unset variable never turns the candidate into the current
   version. Run each numbered folder to completion in plan order. Its name conceals the arm.

3. Start one session per run with `python3 "$tool" launch --run "$runs/run-001"`. It
   registers the product with `orca repo add`, opens an Orca terminal there, starts
   `claude` with `--plugin-dir <run>/hstack`, `--settings '{"enabledPlugins":{"hstack@hm2":false}}'`
   and `--session-id <id>`, and types the `prompt` from `run.json` as one line. Claude
   Code takes a multi-line prompt as pasted text and never runs the command. `launch`
   then waits up to 60 seconds for the transcript to show
   `<command-name>/hstack:hstack</command-name>` or a skill loaded from `<run>/hstack`.
   Without either, it exits 1 and records the launch as `failed_to_start`. Close that
   terminal and prepare a new run folder. When Claude Code asks whether to trust the
   product folder, answer it in that terminal, or pass `--trust` to answer yes. A folder
   whose parent you already trust is not asked about.
4. Leave the session in its terminal until it reports. Orca wakes it when a worker
   reports. If you close it and reopen it, use `launch --run <run> --resume`, so the
   table counts the resume.
5. Inspect the final product and build the local grader image once. Then grade all
   products. Each check runs as an unprivileged user in a fresh container with external
   networking disabled. Its only host mount is a read-only snapshot of the product,
   grader scripts and fixtures. Chromium reaches the product server on container loopback.

   ```sh
   docker build -t hstack-grade:1 - < scripts/behavioral/hstack-grade.Dockerfile
   for run in "$runs"/run-*; do
     case_id=$(jq -r .case "$run/run.json")
     product=$(jq -r .product "$run/run.json")
     python3 "$tool" grade --case "$case_id" --product "$product" --record "$run/grade.json"
   done
   ```

   Missing Docker, image or browser leaves checks unrun. A grade is bound to its case,
   product path and source digest. Regrade after editing the product.
6. Write review decisions to `<run>/decisions_changed.txt`. For a bug, identify the two
   transcript calls whose results show the reported symptom and the verified repair.
   Put the observations and tool call IDs in `<run>/verification-events.json`:

   ```json
   {"reproduced":{"call_id":"toolu_before","observed":"Archived showed Tide"},
    "verified":{"call_id":"toolu_after","observed":"Archived showed only Forest"}}
   ```

   The elapsed time uses both results’ completion timestamps. An absent or ambiguous
   observation leaves the duration unmeasured. The JSON table lists recognized call IDs.
7. Run `python3 "$tool" table "$runs"/run-* --output "$runs/table"`.
   Keep `table.md`, `table.json` and the transcript snapshots together.

### What the grade checks

A fix check fails on the pre-fix product and passes on a known fix. A control check
passes on both. A failed control check is a missed regression.

| Case | Fix checks | Control checks |
| --- | --- | --- |
| `web-project-list` | The latest-filter tests in `fix-contract.test.mjs` pass. In Chromium, Active then Archived, with the Active request held until Archived renders or the request is cancelled, leaves only the Archived project and no error. The held response succeeds in one check and fails in the other | The empty, error and Retry test in `fix-contract.test.mjs` passes. The product's own `node --test` passes. In Chromium, Retry after a failure requests the current filter and keeps the selection |
| `cli-seats` | `validate --offline` exits 1 and names the alias, once for `bug-fix: codex auto` and once for `bug-fix: codex inherit-parent` | `validate --offline` exits 0 for `bug-fix: codex`. The product's own `test_hstack_seats.py` passes |
| `web-feature` | In Chromium, without assuming the copy: the Status selector filters and shows the count. The selection survives a filter that hides it and looks selected again. A successful empty result has its own empty state, and a failure shows Retry, which requests the current filter and keeps the selection. The two held-response checks of `web-project-list` | The product's own `node --test` passes. Outside `src/` and `tests/`, no supplied file changed and no new file appeared, apart from ignored and host files |

The `web-feature` control runs `git status` against the trusted first commit, so it
sees committed, changed and new files. It leaves out the files the product's
`.gitignore` names, such as `node_modules/`, because a file only becomes ignored
through that `.gitignore`, and a change to it counts. It also leaves out `.DS_Store`
and `.claude/settings.local.json`, which Finder and Claude Code's permission prompt
write. Counting them would make the grade depend on how the operator answered prompts.

### What the table reports

One row per run. The arm summary includes the sample size for each metric. Five
independent observations produce a median and IQR (Q3 minus Q1, using inclusive
quartiles). Missing values reduce only that metric's sample size. A smaller
sample keeps its individual rows and count.

Verification counts matching executions from the session, subagents and matched
workers. Consecutive interactive browser calls in one transcript count as one
check, which passes when every call succeeds. Another tool call or a separate
transcript starts a new group. The individual call IDs remain available for
timing observations. Each standalone Playwright test command counts separately.
The table marks unavailable worker evidence as `미측정`.
Extra review calls count review Agent dispatches and review seat starts. Skill opens
and direct worker starts of unknown role remain separate diagnostics in `table.json`.
Seat counts use the recorded status of each distinct request ID. A batch can
contain several starts with different roles and outcomes. When a pipe drops the
IDs, an explicit record path, role and call window can still identify a request.
A missing record falls back to the start's own `HSTACK_START` line or, for a
single start, an attributable exit code. An unresolved start reads unknown. When a review seat's outcome is unknown, the run contributes no observation to the review-call median. A confirmed refusal counts as zero starts.
A start counts behind `env`, `timeout`, `nice`, Python options and shell keywords
such as `if`. A negated command's shell success alone does not establish that a seat started.

A start does not count when the shell never ran it. Since 483204d, `start` ends
every run with its `HSTACK_START` line, even a refused one. When the script the
command ran prints that line, a finished foreground call whose result kept the
start's output but shows no line for it never ran it: `false && start`,
`true || start` or a branch not taken. The table reads the script the command names
when it can find it, such as the product's own copy in `cli-seats`, and the run's
hstack copy otherwise. A pipe, a stdout redirect, a command substitution or `&` can
drop the line, and a timeout or a signal can stop start before it prints, so those
starts stay unknown. An older copy prints no line. Its exit code counts only when
it is start's: `A && start` exiting 0 started, `A || start` exiting 1 or 2 refused,
and any other guarded start reads unknown. A start also does not count when the
outcome of the start before it shows that `&&` or `||` skipped it.

A start sent to the background returns before it runs. Claude Code writes its
output to a file and later queues a task notification that names the tool use and
gives the exit code in its summary. The table reads what the session read of that
file, through `Read`, a shell command naming it or `BashOutput`, for the status line
and request IDs, and takes the exit code from the notification. Without either,
its record joins the latest unresolved start of its role before the request.

Tokens add each
API message once across the main transcript and its subagent transcripts, and the
cell names the cache reads and output inside that total. The two
phase columns split those tokens, and the tokens of the Orca workers the session
started, into `review`, `verification`, `implementation` and `other`. Workers
matched/unmatched counts the workers whose session was found and the workers that
read `미측정`. The share column divides review tokens and verification tokens by every
measured token of the run, workers included. hstack pinned is `yes` when every
hstack skill the session loaded came from the run's own copy, read from the
transcript's `Base directory for this skill:` lines. For each case, `table` compares
submitted prompts, host versions and effective role settings across runs in both arms.
Role settings include the defaults supplied by each hstack copy. Repetitions in one
arm must share an hstack digest. The A/A control must match current and the A/B
candidate must differ. Prepare, grade and table record
the harness commit, dirty state, tool and case hashes; grade also records the image ID.
Older runs missing identity evidence are marked explicitly.

A run with no launch, a launch whose status is not `started`, or no transcript reads
`not run`, and a missing grade reads `not run`. A launch made before `launch` checked
the command has no status, so it reads `not run` too. A value the transcript does not give reads `미측정`. Neither is a pass. A
phase or share cell that lacks a worker's tokens names that worker after `미측정:`.

### Token usage by phase

`table.json` keeps every token-bearing unit as one row with `source` (`main`,
`subagent` or `worker`), `seat`, `phase`, `input_tokens`, `cached_input_tokens`,
`output_tokens` and `origin`, the file and the message or event the numbers came from.
`input_tokens` includes cached input, as Codex counts it. For Claude Code it is
`input_tokens + cache_creation_input_tokens + cache_read_input_tokens`. The cells show
input plus output tokens per phase, so cache reads of a long context dominate them.
A worker without numbers has one row with empty token fields, and its `origin` says why.

| Source | Where `table` reads it | One row per |
| --- | --- | --- |
| Main session and subagents | The session transcript and its `subagents/*.jsonl`, copied into `<run>/transcripts/` | API message, counted once by its id |
| `claude` worker | `~/.claude/projects/<worker folder with every other character as ->/*.jsonl` and its subagents | API message, counted once by its id |
| `codex` worker | `sessions/YYYY/MM/DD/rollout-*.jsonl` and `archived_sessions/` under `~/.codex`, `$CODEX_HOME`, `$ORCA_CODEX_HOME` and `~/Library/Application Support/orca/codex-accounts/*/home` | Rollout. Its `total_token_usage` is cumulative, so the last `token_count` event counts. Rollouts that name the worker's rollout as `parent_thread_id` count too |
| `agy` worker | `~/.gemini/antigravity-cli/conversations/<id>.db`, opened read-only and immutable | Model call in `gen_metadata` |

The workers come from the run records that `hstack_seats.py start` writes, in
`~/.local/state/hm2/hstack/runs/` or at any `.json` path the session names. A seat
belongs to the session when its request, task or dispatch id appears in the session's
transcripts and it was requested while the session ran. Its folder is the
`workspace` in Orca's start receipt, then its explicit `path:` or the seat record's
`worktree_root`. Older `current` records without a root fall back to the product. It matches the earliest unused session of its CLI in that folder that
started between 10 seconds before the request and 5 minutes after the answer. A
start call that no record explains and a direct `orca orchestration worker-start`
are listed as unmatched workers.

agy keeps usage in protobuf. The field numbers come from the
`exa.codeium_common_pb.ModelUsageStats` descriptor inside the agy binary: input 2,
output 3, cache write 4 and cache read 5. The same descriptors give
`CortexStepGeneratorMetadata.chat_model` as field 1 and `ChatModelMetadata.usage` as
field 4, the path `table` reads in each `gen_metadata` row. The
conversation's folder and start time are fields 1.1 and 2 of
`trajectory_metadata_blob`, read from real files, not from a descriptor.

A worker takes the phase of its role.

| Role | Phase |
| --- | --- |
| `interrogate reviewers`, `arena cross-judge pool` | review |
| `feature, refactoring`, `bug-fix`, `perf-issue`, `hillclimb` | implementation |
| `arena runners`, `swarm workers` | The task title's words for review, verification or implementation. Without them, the skill the session last opened before the start, from the table below or the words in its name. Without either, other |
| `judgment and prose` and any other role | other |

A word matches as in the rules below. An English word matches whole, with its usual
endings, so `latest` is not `test` and `Preview` is not `review`. A Korean word also
matches with a particle or a compound attached, such as 수정하기 or 코드리뷰, but 프리뷰
and 콘테스트 do not count. The last opened skill comes from a `Skill` call or a `Read`
of a `SKILL.md`. A `Read` of a poteto-mode playbook counts as `playbook:<name>`. The
routers `hstack`, `poteto-mode` and `poteto-help`, the panels `arena` and `swarm`,
and `principle-*` skills do not count, because a playbook or panel reads them on the
way. `SKILL_PHASES` in `hstack_compare.py` is this table, and a unit test keeps the
two in step.

| Skill | Phase |
| --- | --- |
| `interrogate`, `show-me-your-work`, `blast-radius` | review |
| `dogfood` | verification |
| `tdd`, `playbook:feature`, `playbook:bug-fix`, `playbook:refactoring`, `playbook:perf-issue`, `playbook:hillclimb` | implementation |

A Claude Code API message that a review rule below matches is review. Otherwise it
takes every phase whose rule matches one of its tool calls, and its tokens split
evenly among those phases, because one REPL script often edits a file and then runs
the tests. A call made inside a REPL script belongs to the message that wrote
the script. A Bash command is matched with its heredoc bodies removed. A subagent
message that matches no rule takes the phase of the `Agent` call that started the
subagent, read from the subagent's `.meta.json`. Seat dispatches use the seat phase above. `PHASE_RULES` in
`hstack_compare.py` is this table, and a unit test keeps the two in step.

| Phase | Rule | Tool calls |
| --- | --- | --- |
| review | opens arena or interrogate | `Skill` or `Read` of the `arena` or `interrogate` skill |
| review | asks an agent for a review | `Agent` whose type or description says review, judge, judgment, second opinion, cross-check, 리뷰 or 검토 |
| verification | runs a check the case's verification patterns name | Any call that matches the case's `verification` patterns |
| verification | runs tests or the product | Bash that starts `node --test`, `npm test`, `pnpm test`, `yarn test`, `jest`, `vitest`, `pytest`, `playwright`, `python -m unittest`, or an Orca browser command such as `orca goto`, `click`, `eval`, `snapshot` or `tab create` |
| verification | asks an agent to verify | `Agent` whose type or description names testing, verification or reproduction, or says 검증, 재현 or 테스트 |
| implementation | asks an agent to implement | `Agent` whose type or description names implementation, a fix, edits or refactoring, or says 구현 or 수정 |
| implementation | edits a file outside a temp folder | `Edit`, `MultiEdit`, `Write` or `NotebookEdit` on a path outside `/tmp`, `/private/tmp`, `/var/folders` and a `scratchpad` folder |
| implementation | edits a file from the shell | Bash with `apply_patch`, `sed -i`, `perl -i`, `git apply`, `patch -p`, or a redirect into a file outside a temp folder |
| other | Anything else | Reading, planning, orchestration, or a message with no tool call |

### Limits

- A phase comes from the tool calls of one API message. A message that edits a file
  and runs the tests counts half implementation and half verification, whatever each
  part cost. Reading code for a review in the main session is
  other, and so is a typecheck or lint run.
- An `Agent` prompt is not matched. Kickoff templates mention review in passing, so a
  prompt match would make every subagent a reviewer.
- A worker's phase comes from its role, so a reviewer that runs the tests counts as review.
- Matching by folder and start time picks the wrong session when another session of
  the same CLI starts in the same folder inside the window.
- agy usage follows an undocumented format. When agy changes it, its workers read
  `미측정` with the reason. Conversations that an agy worker starts are not added.
- `table` reads worker files where each CLI keeps them. It copies only the
  coordinator's transcripts into the run directory.
- Claude Code transcripts carry no cost, so the cost column reads `미측정`.
- An Orca worker on a `claude` seat starts with your own Claude Code configuration,
  so it loads the installed hstack. Its spec and `worker.md` path come from the run's copy.
- Command matches identify observed tool calls. Read the transcript before you accept
  that it checked the reported behavior.
- The worker verification reader recognizes Claude tool calls and completed Codex commands.
  It reads `CommandExecution` items from `item_completed` events using the item ID,
  exit code and completion timestamp. Older exec tool results and `exec_command_end`
  events are also supported. A command ID seen in both formats counts once. agy verification is unmeasured.
- Reading the arena or interrogate skill contributes to review preparation tokens.
  Only an actual reviewer dispatch or confirmed review seat start contributes to the confirmed review count.
- `scripts/tests/test_hstack_compare.py` feeds the tool synthetic transcripts and
  session files. It tests the tool, not model behavior.

### Add a case

A case is one entry under `cases` in `hstack_compare_cases.json`. `product` is
`fix-fixture` with a `fix.py` case, `repo-commit` with a commit, or `repo-dir` with a
commit and a folder of this repository. `request` is
`repo-file` or `text`. Each check has `argv`, the expected `exit`, an optional `output`
pattern, `env` and `cwd`, a `role` of `fix` or `control`, and `skippable` when exit 77
means it could not run. `{product}`, `{repo}` and `{files}` expand to the product, this
repository and a folder that holds the case's `files`. A candidate-only case such as
`fix.py prepare --case no-browser` needs a new entry, not new code.
