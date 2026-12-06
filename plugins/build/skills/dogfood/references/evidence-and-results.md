# Evidence and result records

Keep artifacts outside the source in one run folder: run.json, target-before.json,
target-after.json, report.md, assessment.json and evidence/. Preserve earlier attempts.
Start with this compact run shape; replace examples with actual values:

```json
{
  "schema_version": 1,
  "target": {"url":"actual URL","environment":"test","role":"actual role","backend":"actual API or not_applicable","served_build":"actual observed build or unknown","local_root":"optional absolute source root"},
  "journeys": [{"id":"J-1","goal":"Actual requested outcome"}],
  "checks": [{"id":"C-1","journey":"J-1","required":true,"axis":"visual","purpose":"Relevant screen visibility","expectation":{"source":"actual request/AC/design anchor","text":"Actual expected outcome","certainty":"confirmed"},"status":"blocked","reason":"Not executed yet","detail":"Pending actual observation"}],
  "issues": [],
  "data_operations": []
}
```

Omit local_root for remote-only work. `desired_revision` is optional in target; when
set, record the actual `served_revision` independently of the opaque deployment
`served_build` ID. Missing/unknown served_revision is a gap; a known mismatch is
invalid. Resolve requested branch/tag/PR references to the exact intended commit
before capture. For a cumulative set of PRs, identify the intended combined target
and retain how those PRs map to it instead of claiming one PR's exact head was served.
Optional `commit:` prefixes and full Git hash casing are normalized for comparison.
Target claims are externally observed;
this helper cannot authenticate a URL, role or served bundle. Record tool/version,
session identities, capabilities and charter in additional fields/report as needed.
Do not add secrets. Preserve initial check/journey definitions; exploration may add
checks but cannot weaken or erase existing ones.

For each invocation, resolve the directory of the active SKILL.md supplied by
the host (Claude Code can expand `${CLAUDE_SKILL_DIR}` in the skill entry point).
Bind `skill_dir` to that actual absolute directory in the same shell call, or pass
the absolute helper path as one argument directly. Reuse the same resolved
installation and module versions for the run. If the helper is missing, report
the incomplete installation. Replace example input/output paths with actual paths.

```text
python3 -B "${skill_dir:?set skill_dir to the active skill directory}/scripts/dogfood_result.py" capture --run /state/run.json --output /state/target-before.json
python3 -B "${skill_dir:?set skill_dir to the active skill directory}/scripts/dogfood_result.py" capture --run /state/run.json --output /state/target-after.json
python3 -B "${skill_dir:?set skill_dir to the active skill directory}/scripts/dogfood_result.py" assess --run /state/run.json --before /state/target-before.json --after /state/target-after.json --output /state/assessment.json
```

Record the original binding in `run.json.browser` before the first browser
capture. Version 2 snapshots bind driver and ownership plus the Orca page ID,
or the agent-browser session, tab ID, target ID and dedicated endpoint fingerprint.
For a borrowed agent-browser session include the fingerprint only if already recorded.
Additional notes about the same tab can change during the run. Start a new run
with fresh evidence when the binding changes. API-only runs can omit `browser`.
Version 1 snapshots remain readable; their evidence cannot verify a subsequently
declared browser binding. The recorder reports `browser_identity_unverified`
in that case. A version 2 snapshot also reports this gap when a passed or
failed visual check has no recognized browser binding.
A recorded agent-browser endpoint fingerprint must be the wrapper's 64-character
lowercase SHA-256 hex digest. A visual failure with an unverified binding remains
in the issue record. Only an independently verified failure can establish
`issues_found` in that run.

Capture before and after execution. `digest` identifies the entire scope snapshot.
Use `observation_target` for run-level target evidence and `check_targets[check_id]`
for each completed check and its issues. These bind observations to the actual
source/target, check expectation and journey without including unrelated checks.
If exploration adds definitions, recapture and execute the added checks; retain
unchanged observations, issues and target evidence verbatim. A changed check or
journey needs fresh evidence under its new check target. Never reassign old
observations to a new target. Legacy full-snapshot targets remain readable for
their captured definitions; a new check cannot borrow an earlier scope's digest.
For changed source/target begin a new attempt,
retain old records and revalidate affected assumptions. The helper does not execute
commands, apps, URLs, browser input, install, authenticate or write external systems.
Its only writes are explicitly requested new output files.

Checks use passed/failed/blocked/skipped plus concrete detail; blocked/skipped need
reason and required ones remain gaps. Completed observations need `target` equal
to their captured `check_targets[check_id]` and nonempty `evidence: [{path, sha256}]` relative to the run
folder. Evidence cannot traverse symlinks or escape the folder. Preserve actual
tool output/trace, captures and only necessary logs. `target_evidence: {target,
evidence}` at run level uses `observation_target` and records actual URL/role/environment/build observations.
Missing target evidence leaves a gap even if check records look complete.

For visual completed checks add `visual`: `image` (PNG/JPEG evidence path), `inspected:
true`, `inspection_trace` (actual image delivery/reading tool trace path in evidence),
`observation`, `pixels: [width,height]`, `css_viewport: [width,height]`, positive
`dpr`, `scale`, `capture: viewport/full_page/region`, `comparison_scope` (actual area,
reference version/method/masks/limits). The helper reads PNG/JPEG dimensions only; a
matching header/inspection record cannot prove correct visual judgment or full
image decoding. Copy the original into the run folder, hash it with SHA-256 and open that file
in an image viewer. Scale is image pixels per CSS pixel across the same captured
area. Record DPR separately. When the default fails, try the eligible same-tab CDP fallback and open its
image. If no usable image remains, block that visual check. Continue
independent requery and cleanup checks. Other image formats
need an actual disclosed conversion or a blocked metadata check, never a fake image extension.

For persistence add `persistence: {mode: real_api, requery_trace: evidence-path}`.
Retain actual observed requery/backend/UI evidence. Merely choosing real_api in JSON
is not proof of communication. Real Service Workers and fake-response mocking are
different. No internal state injection or response replacement by default.

Issues need stable `id`, `check`, current `target`, `expected`, `actual`, `steps`
(including data/preconditions), `impact`, positive integer `attempts`, `evidence`
and `classification: reproduced/observed_once/intermittent/unverified/needs_intent`.
A failed check requires an observed issue. Conversely, an observed failure issue
must reference a failed check; a passed/blocked/skipped check cannot simultaneously
claim that same confirmed failure. Give a different outcome its own check ID.
Keep hypotheses and uncertain intent
separate from observed confirmed-expectation failures. An observation need not
reproduce twice to be reported accurately.

Data operations need stable `id`, exact `created_ids` array, concrete `detail`,
`outcome: confirmed/unknown/failed`, `cleanup: done/not_needed/pending/failed`.
Done cleanup needs actual evidence. Unknown delivery and pending/failed cleanup
remain gaps. Requery before retries and clean only exact own-created IDs.

Assessment is complete when required scope/evidence/target/data work is recorded
consistently, partial with gaps, blocked when no required check could run, invalid
for stale/contradictory records or broken evidence. Product result is independently
issues_found/no_issues_observed/undetermined. Complete may include product defects.
Exit 0 = capture/complete; 2 = partial/blocked/invalid; 1 = tool/input/output error.
The recorder fingerprints local regular file bytes/modes and symlink identities;
.git/node_modules/.next/dist/__pycache__ are excluded runtime directories. Remote
state and generated bundles need separate observation, not claims from this hash.

## Observing an action

Read console, uncaught errors and requests immediately before input and after
the expected outcome on the same tab. Match agent-browser request IDs, or Orca
method + URL + start timestamp. Preserve pending requests across actions. Record
first-seen and completion/failure intervals separately. Ambiguous matches stay
unresolved. Attribute a request to an input only with independent evidence,
such as its unique input value matched to a server record. Compare an idle
interval for periodic traffic. If A's marked request remains pending before B
and becomes 503 after B, record cause A and failure observed during B. B's own
200 and background ticks are separate observations.

For console and errors, verify the previous list remains an intact prefix of
the new one before counting appended entries. Record tab, channel and interval
for zero counts. A truncated/reset list, time before attachment, or disconnected
observer leaves a gap. The request timestamp describes its start. Use HAR timing
or server observations when a completion time matters.

Only start/stop HAR on a dedicated target owned by this run. From the resulting
file extract the necessary method, path, status and specific response value;
hash that excerpt. Missing body leaves the body check unverified. Raw HARs may
contain cookies, headers, query strings and unrelated responses. Keep them out
of reports and evidence folders. On success or interruption remove only this
run's exact raw file. In `data_operations[]` record its path in `created_ids`
and `cleanup: done` after confirmed removal, `failed` for an observed failure,
or `pending` while unconfirmed. Borrowed tabs/sessions use list observations
only. Trace/profiler/heap data do not establish product outcomes. Video requires
an already available ffmpeg.
