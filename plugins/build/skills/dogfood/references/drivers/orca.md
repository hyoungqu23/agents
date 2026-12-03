# Orca embedded browser

Record `orca --version`, the bundled agent-browser version and
`orca worktree current --json`. Use the cwd match in `orca ports --json` to
identify a local server, then verify the build actually served. Read installed
command help. Bind every page command to its original `--page`. Use `--focus`
only when requested. Use `--value-stdin` for passwords.

Open an owned tab with `orca tab create --url about:blank --json` and store
`result.browserPageId`. In run.json record `browser` with `driver: orca`,
`ownership: own`, `browserPageId` and `orcaVersion`. Start observation before
the first navigation:

```sh
orca capture start --page "$page_id" --json
orca console --page "$page_id" --json
orca exec --page "$page_id" --command "errors" --json
orca network --page "$page_id" --json
orca goto --page "$page_id" --url "$app_url" --json
```

For a user-named tab, find that ID in `orca tab list --json`, record
`ownership: borrowed` and observe its current state in place. Preserve unsaved
edits and position. Leave earlier loads unverified. Do not start or stop HAR:
starting on a recording tab discards its earlier entries. Body checks stay
unverified. Do not reload to reconstruct the missing interval.

Before a write get a fresh `snapshot --interactive` on the fixed page. Pass the
exact observed absolute URL as `--expect-url` on the write, for example:

```sh
orca click --page "$page_id" --expect-url "$expected_url" --element "$ref" --json
orca wait --page "$page_id" --text "$expected_text" --json
```

Inspect action effects (page, URL, consoleErrors), wait for meaningful content
and requery saved data. After URL mismatch or stale references, resnapshot the
same page and check delivery before retrying. Read console, errors and network
before and after each action using the [interval rules](../evidence-and-results.md).
Use the same rules for response excerpts and raw HAR cleanup.

On an owned tab reapply device/viewport emulation after navigation and measure
the actual viewport and DPR. Copy the file returned by
`orca screenshot --page "$page_id" --json` to the run folder before it expires,
hash it and open the image. If capture fails, try [CDP shot](../cdp-helper.md) on the same eligible tab.
If both fail, block the visual check and continue independent checks. Record
per-channel observation gaps after direct CDP. At teardown stop only your recording with
`orca capture stop --page "$page_id" --json`. Clean up the exact returned HAR.
Close only your own tab with `orca tab close --page "$page_id" --json`.
