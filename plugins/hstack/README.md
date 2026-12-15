# Hstack

Hstack adapts [pstack](https://github.com/cursor/plugins/tree/main/pstack) for Claude Code and Codex. Lauren Tan wrote pstack and published it under the MIT license. See [LICENSE](LICENSE) and the original [README](UPSTREAM-README.md).

With the hm2 marketplace registered, run `codex plugin add hstack@hm2` and start a fresh Codex session. Select `$hstack:hstack` before the brief or choose a specific skill such as `$hstack:why`. All Codex entries require explicit selection.

For Claude Code, install from this marketplace and call a skill with the plugin prefix:

```text
/plugin install hstack@hm2
/hstack:how
```

In Claude Code, type `/hstack:hstack` and a space, paste the brief after it, then submit. Pasting the command and brief together can turn them into a plain text block and leave the skill unopened. It follows the shared policy and `poteto-mode`. Direct work runs locally. Use an Orca terminal for panels and workers on another vendor.

Installing the `skills/` folder by itself is not supported. The skills link `docs/` in the plugin folder, and their short names (`how`, `why`, `tdd`) would be installed without a prefix.

## Fresh-session verification

On 2026-12-14, the integrated 0.6.4 candidate at `69db0b1` passed all eight workflow sessions.
Both hosts also selected hstack and why by name from a temporary marketplace.
Claude Code needed one retry to read the fixture commit body with an allowed Git command.
See `reports/hstack-multihost-2026-12-14/` in the source repository for the evidence and earlier trials.

| Workflow | Claude Code | Codex |
| --- | --- | --- |
| Arena | Selected A and passed all four checks | Selected A and passed all four checks |
| Interrogate | Reproduced the whitespace defect | Reproduced the whitespace defect |
| Swarm via Orca | Integrated two Codex patches and passed the pair test | Integrated two Claude patches and passed the pair test |
| Native Swarm | Collected both findings and closed the run | Collected both findings and closed the run |

## What is imported

Files come from `harness/pstack/claude-code/` in `cursor/plugins`, the Claude Code bundle that repository generates from pstack. [`upstream.lock.json`](upstream.lock.json) records the commit, every upstream file, and what was done with it.

| Status | Meaning |
| --- | --- |
| `verbatim` | Byte-for-byte the upstream file |
| `injected` | The upstream file plus one generated line that links the [shared policy](docs/harness/common.md) and [Claude host adapter](docs/harness/claude.md), below the first line that links the Claude Code adapter |
| `patched` | Imported file edited here. Record its contents with the `patch` command below so later syncs merge the edit |
| `skipped` | Not imported |
| `local` | Written in this repository |

Two things are placed differently from upstream. `agents/` is imported as `upstream-agents/`, so Claude Code does not register the two definitions as agents. The upstream `README.md` is imported as `UPSTREAM-README.md`, because this file takes its place.

To read a file as upstream has it, open `https://github.com/cursor/plugins/blob/<commit>/<upstream path>` with the commit and path from the lock, or replace the commit with `main` for the latest text.

## Seats

Omitted ordinary roles request the parent session's current model and effort at
each native spawn, including Swarm. A high-effort session can increase the cost
of parallel work. A budget comment applies only to configured seats. If a native
tool cannot honor an explicit model or effort, delegation now stops. Remove the
role line to inherit, or select an available supported route explicitly.

Each pstack role runs on a seat: Claude Code, Codex or agy, with a model. `/hstack:setup-pstack` writes your choices to `~/.config/hstack/seats.md`; roles you leave out keep the defaults. [`scripts/hstack_seats.py`](scripts/hstack_seats.py) reads that file, and selects direct, native or Orca execution with `route`. For host-native agents follow [Native delegation](docs/harness/common.md#native-delegation). Before each Orca start it checks that Orca is reachable, that this session runs in an Orca terminal, that the seat's CLI is installed, that an agy model is one `agy models` offers, and that agy may report and read without asking. When a check fails it starts nothing. It writes each request to a run record under `~/.local/state/hm2/hstack/runs/` before starting, so a lost response can be looked up instead of starting the worker twice.

Keep run records for 30 days after the coordinator closes the run. For manual cleanup, run `python3 <hstack>/scripts/hstack_seats.py prune --older-than 30`. This removes the closed record, the generated worker specs it owns and its panel snapshot from the standard runs directory. Records still in use, unknown starts, pending decisions and legacy records without a close time stay available for resuming. Custom record locations and original input briefs remain under their owner's control.

## Not imported

| Upstream | Why |
| --- | --- |
| `skills/make-bot-ui` | It drives Cursor Automations, which Claude Code does not have |
| `skills/statechart`, `skills/create-formal-verification-skill`, `skills/maintain-formal-verification-skill` | They need the TLA+ model checker. The three refer to each other and will be imported together |
| `docs/guide/images/` | Six illustrations, 2.2 MB. The guide reads without them |
| `plugin.json`, `.claude-plugin/` | The upstream manifests name the plugin `pstack` |

`poteto-help` still lists the four skipped skills. Invoking one reports that the skill does not exist.

## Before accepting a new skill

Check whether the skill depends on host tools, worker execution or verification policy.
An existing Claude Code adapter link receives the shared policy and host mapping on sync.
For an unanchored skill that needs host instructions, add the two links in that order
and record the patch. Add a name to `host_neutral_skills` only after reviewing a
host-independent skill. The Codex generator always inserts the two Codex entry links.
The Codex package in `codex/hstack` derives its version from this plugin after the
Claude marketplace and changelog agree. Edit the source here and regenerate the Codex copy.

## Updating

Every Monday the `hstack-upstream-sync` workflow compares `cursor/plugins` `main` with the commit in the lock. A change to an imported or unclassified path opens a pull request that re-imports the files, bumps this plugin's patch version and lists what needs a decision. If only skipped paths changed, the lock and version stay at the last import. It never merges. While a pull request is open, later runs leave it as it is and add a comment when an imported or unclassified path has changed beyond what it covers.

The pull request is opened by the workflow token, so its `validate` run waits for approval. Approve it first. `validate` then compares the lock with the upstream commit itself, which is what catches an upstream file the lock does not mention.

For a manual release, use the same PR preparation command as the scheduled workflow. Run from the repository root, with the upstream checkout at the intended commit:

```sh
python3 scripts/sync_upstream_pr.py --plugin plugins/hstack --source "$UPSTREAM_CHECKOUT" \
  --date "$(date +%F)" --body-file "${TMPDIR:-/tmp}/hstack-sync-pr.md"
```

The command updates the lock, increments the patch version in both manifests and adds the newest `CHANGELOG.md` entry. Exit 3 means there is no release to prepare. Resolve and record any conflicts, classify the files listed in the generated PR body, then run:

```sh
python3 scripts/import_upstream.py check --plugin plugins/hstack --source "$UPSTREAM_CHECKOUT"
python3 scripts/hstack_codex_preview.py --hm2
./scripts/validate.sh
```

Include the plugin, its changelog and `.claude-plugin/marketplace.json` in the PR. If another hstack release reaches `main` first, update the PR branch with `main` and choose a fresh patch version in both manifests and the changelog. The `validate / hstack sync version` status on the sync PR rechecks the version when either branch advances.

`sync` reads the checkout's `HEAD` commit, rewrites the imported files and inserts the generated line again. To classify new files in a sync pull request, check out the upstream commit named in its lock. Put the paths to leave out in `skip` first. Folder prefixes need a trailing slash, such as `skills/statechart/`. `sync --accept-new` rejects unmatched new exclusions. A rule that previously skipped files stays valid if upstream removes them, and skips them again if they return. Without `--accept-new`, such a prefix and a prefix that matches files already imported get a warning. Existing imports keep their classification.

The pull request lists new hooks, MCP and LSP configuration, commands, settings, files under `bin/` and files with the Git executable bit in a separate section. Review the contents of each one you want to import, then add its exact path relative to `upstream_root` to the lock's `include` array, for example `"include": ["bin/tool"]`. Run `sync --accept-new` to import those paths and the remaining ordinary files. A successful `sync` clears `include`, including any paths it warned were absent. A file that appears or returns later needs a new review. When a deleted component returns while its entry is still in the lock, sync marks it with `needs_include` and keeps the previously approved file across retries until a reviewer decides. An exact `include` admits the return. An exact `skip` marks the upstream file as skipped and keeps the approved copy as a local file. To retire that copy too, remove it and its local lock entry after syncing. `sync` reads the lock's commit to find such a component, so the checkout needs that commit. Another section lists the components a sync imported or changed, including files whose executable bit changed. Changed skipped files are listed apart from imported ones. New symbolic links must be skipped.

The generated line goes below the first line that contains `inject.anchor` from the lock, the link `(../../docs/harness/claude-code.md)`. A reworded sentence or CRLF line endings upstream do not lose it. When upstream drops that link from a file that has the line, `sync` writes nothing, so the weekly workflow fails at its sync step and opens no pull request. Change `inject.anchor` if upstream moved the link. To drop the generated line, restore the plugin file from its recorded `upstream_blob`, set its status to `verbatim` and remove `applied_blob`. Then run `sync` and `check` as above.

A file deleted upstream is reported and kept. Delete the file together with its entry in the lock, or keep it by removing `upstream`, `upstream_blob` and `applied_blob` from the entry and setting its `status` to `local`.

Do not edit an imported file by hand without recording it: `check` fails when a file differs from the hash in the lock. When an upstream skill has to change to run here, edit it and record the patch:

```sh
python3 scripts/import_upstream.py patch --plugin plugins/hstack --path skills/<name>/SKILL.md
```

From then on `sync` merges upstream changes into that file instead of replacing it. A change it cannot merge is left with conflict markers, and `check` fails until they are resolved and the file is recorded with `patch` again. Before writing, `sync` checks the recorded contents and executable bit of every imported file, including files deleted upstream. Restore any changed mode and record or undo edits first. If a merge would drop the generated line, `sync` also stops. Remove the line and record the file with `patch` to drop it on purpose.

`check` fails when an imported file links the Claude Code adapter but lacks the generated line. After a change to `inject.line`, that includes each patched file with the link, because the merge keeps the old line there. Replace it and record the file with `patch`.

A sync pull request's body lists the checks the workflow ran on the imported files. One compares each quote in the shared policy’s [Steps this replaces](docs/harness/common.md#steps-this-replaces) and [Overrides](docs/harness/common.md#overrides) tables with the step it cites. When it fails, upstream reworded, moved or removed a quoted sentence. Point the row's link, step and quote at the new text. Then read the row's Here column against that text, and change or remove the row when it no longer fits. `validate` runs the same test, `scripts/tests/test_hstack_step_quotes.py`, so it fails until the rows match.
