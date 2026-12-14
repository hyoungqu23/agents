# Orca panel adapter

Use this with the [Orca adapter](orca.md) for shared worker setup, finishing and recovery.

## Panels

A panel runs one worker per seat of a role: `arena runners` for `arena`, `interrogate reviewers` for `interrogate`. Every seat, `claude` seats included, runs as an Orca worker through `start`, so one record, one resume and one cleanup cover the whole panel. These rules replace arena Phase A steps 3 and 4 and Phase B.

### Seats

For Interrogate, repeat the review purpose and all author flags from the Orca adapter on every preflight and start. Exclude every contributor from independent review. For Arena use a fresh judge with `--purpose judge`. Its vendor may match a candidate, but the judge must never have contributed to any candidate.


1. Run `python3 <hstack>/scripts/hstack_seats.py preflight --role <role>` before anything else. If it exits nonzero, report the problems and stop. On exit 0, report each `dropout:` and omit its index from panel setup and launch.
2. Start one worker per available seat, in the order `seats` prints them. Pass its original zero-based `--index <n>`, including when an earlier seat dropped out. Do not add or repeat seats. Keep at most four open: when a role has more seats, start the rest as earlier workers report and are released.
3. A seat that `start` refuses or fails to start is a dropout, and so is a seat that drops out later as Dropouts says. Go on while two seats remain and the same eligibility rules still hold. Otherwise end the skill unfinished: release the workers that have finished, and stop the ones still running with `orca orchestration worker-stop --dispatch <dispatch id> --environment local`.

### Worktrees

Each seat works in its own worktree, which you create before the start so the worker finds the changes in its own workspace. An agy worker then needs no `--reads`.

Freeze the scope once, before the first seat, so every seat starts from the same code even when a seat waits for a free slot. For `interrogate` the scope is the changes under review. For `arena` it is your checkout as it is, `<paths>` is `.`, and the base is the saved commit, so each candidate starts from your uncommitted work too.

1. Write `<paths>` relative to the top of your checkout: for `interrogate`, the paths the user named, each prefixed with `git rev-parse --show-prefix` when you are in a subfolder, or `.` when the scope is the whole branch. Use the same `<paths>` in the spec.
2. Freeze the scope under the run record's absolute path without `.json`, followed by `-scope`. Use a new directory outside the checkout. Pass each top-relative pathspec as a separate quoted argument after `--`, or use `.` for the whole checkout. For a branch review, add `--base-branch "<base branch>"` before `--` to record its merge base. Otherwise the base is the current commit. The snapshot reads tracked files from disk, including files Git marks assume-unchanged. It reads through a private index and preserves the checkout's flags. The command prints the saved HEAD.

   ```sh
   python3 "<hstack>/scripts/hstack_panel.py" snapshot --snapshot "<snapshot>" -- "<path>"
   ```

   If the snapshot fails, report the command and error and stop before starting a seat. It refuses a directory inside the checkout that Git does not ignore, and an untracked folder in the scope that is a Git repository of its own. A failed snapshot removes the directory it created.

Then, for each seat:

1. Name its worktree `<slug>-<label>-<letter>`, such as `login-retry-adversary-a`: `candidate` for `arena`, `adversary` for `interrogate`, and letters in seat order. Never put a CLI, vendor or model in the name. Which seat has which letter is written only in the run record.
2. Create it from the saved commit:

   ```sh
   orca worktree create --environment local --name "<name>" --base-branch "<saved HEAD>" --parent-worktree current --json
   ```

3. Stage the frozen scope in the fresh worktree. The command checks the staged paths, file modes and Git object IDs against the snapshot, including when the only changes are untracked. After the comparison succeeds, it records the starting tree and binds the seat letter to that worktree. Use that same worktree for `changed` and `patch`. Only one letter can use each worktree in a snapshot. A path to a subdirectory selects the whole Git worktree for all seat commands. Snapshots that predate coordinator or seat binding need a fresh snapshot and seed before applying a patch. It refuses a worktree at another commit, a seat it already seeded, and a worktree that holds an unstaged edit or an untracked file the snapshot lacks, because Verify would report those as the worker's. It also refuses a change staged outside the paths, which would enter the saved tree unseen by Verify and Phase E. Ignored files may stay.

   ```sh
   python3 "<hstack>/scripts/hstack_panel.py" seed "<letter>" --snapshot "<snapshot>" --worktree "<worktree>"
   ```

   A copy refuses a symbolic link in a destination file's parent directories. If the copy fails, report the error. To repair the seat, fix the paths the error names in its worktree, stage them, and run the same command again. It then checks the worktree as it is, with the same checks, and saves the tree only when they pass. Otherwise count the seat as a dropout. Do not start a seat until the command succeeds. A rename that changes only letter case fails on a case-insensitive file system, and the error names it.

4. Start the seat in it with `--worktree path:<worktree>`. A panel seat takes no other selector. `start` refuses with exit 2, before it starts anything:

   - a panel seat whose path is in the Orca coordinator terminal's worktree or the Git worktree the shell runs in.
   - a `path:` start in a Git worktree that another seat already uses in the same run record, when either of the two is a panel seat. A seat is its role, its index and whether it is a race arm. A retry or agy fallback of the same seat can reuse its worktree only for the same unit. Repeat the original `--unit`.

   `start` compares the tops of the Git worktrees, so a subfolder, a symbolic link or another spelling of a path counts as the same worktree. A path outside Git is compared as itself. For an ordinary seat, an existing-worktree selector such as `name:`, `branch:` or `active` is resolved with local Orca first. The start uses the exact path it checked. If the lookup fails, the start is refused. It checks the recorded root under the record's lock, including folders Orca assigned to earlier race arms. When an older selector has no saved root, the receipt must identify it before a panel can use the folder. Neither check looks at other run records.

   An arm of swarm's model race also takes an `arena runners` seat, but `start` reads it as a race arm only with `--race`. A race arm is not a panel seat. It may start on `current` or `new-child` and may share a worktree with another race arm or with a seat outside a panel, but not with a panel seat. The record marks it with `"race": true`.

### Spec

Write the spec as Workers says. Leave out `--instructions`: a panel worker follows its own brief, not `worker.md`. For `arena`, give every candidate the same spec: the task, the shared grounding written into the spec itself, since an agy worker reads nothing outside its worktree, and instructions to leave the artifact in its worktree and to report a short rationale naming the alternatives it considered and what it rejected. Never name a seat, vendor or model in it. For `interrogate`, give it `<paths>` and the base commit saved in `<snapshot>/base`, the same for every seat. Tell it that the commits and the copied changes are already in its worktree, so `git diff --cached <base commit> -- <paths>` shows the whole scope. Tell it to report with `worker_done`.

### Verify

Rerun each reported command yourself in that seat's worktree, where its repros are, after the worker reports. Read the output yourself; a worker's description of its output is not evidence.

List changes against the tree the seat received. Run this after the worker finishes. The command uses a separate index and also lists newer files, including ignored configuration files. It preserves the worker's index. A failed comparison invalidates the index for Phase D and Phase E.

```sh
python3 "<hstack>/scripts/hstack_panel.py" changed "<letter>" --snapshot "<snapshot>" --worktree "<worktree>"
```

If the comparison fails, report the error. Mark that seat's findings unverified in `interrogate`, or exclude its candidate from the judge and the pick in `arena`.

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
  python3 <hstack>/scripts/hstack_seats.py start --role "arena cross-judge pool" --purpose judge --index <n> --worktree current --read-only \
    --spec-file <judge spec> --task-title <title> --record <record> --unit <judge-unit> --revision <digest> --reads <each candidate worktree>
  ```

  Check judges separately from runners with `preflight --purpose judge --role "arena cross-judge pool" --judge-index <n>`, including before the first step. Try indices in pool order and pass the first passing index to `start`. The judge spec gives the rubric, and for each candidate its worktree path and the files it changed, so the judge reads those files there. It names candidates only by their worktree, never by seat, and tells the judge not to edit anything. When `start` refuses or the judge drops out, preflight the next seat before starting it with `--index`. When none is left, skip the judge and say so.
- Phase D. Read each candidate's change with `python3 "<hstack>/scripts/hstack_panel.py" changed "<letter>" --snapshot "<snapshot>" --worktree "<worktree>" --diff` and read the rationales from the reports.
- Phase E. From your checkout, apply the selected candidate after its successful comparison. The command verifies that the patch reproduces the candidate's tree in a scratch index before applying it. If the candidate moved a submodule, the patch differs from the verified tree, or it no longer applies to your checkout, report the error and stop. Fold grafts in by hand as the skill says.

  ```sh
  python3 "<hstack>/scripts/hstack_panel.py" patch "<letter>" --snapshot "<snapshot>" --worktree "<worktree>"
  ```

- Phase F runs in your checkout.
- The synthesis note names candidates by letter and adds each letter's seat from the run record, so the reader learns which vendor wrote what only after the pick.

After the judge reports, record its result and release it as Workers' Finishing says. Ask before deleting the candidate worktrees; an unpicked candidate's work lives only there.
