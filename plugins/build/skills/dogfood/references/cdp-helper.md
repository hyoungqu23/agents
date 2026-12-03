# CDP screenshots and browser information

Use Node 22.4+ with its built-in WebSocket. Direct CDP is optional. Use it on
a dedicated tab for device-pixel evidence, or when the driver's own screenshot
failed. Follow the driver instructions to establish the target. Use the
absolute installed script path and the current run's absolute run.json path.

```sh
node "$skill_dir/scripts/cdp_helper.mjs" shot --driver orca --run "$run_json" \
  --page "$page_id" --out "$run_dir/evidence/device.png"
node "$skill_dir/scripts/cdp_helper.mjs" info --driver agent-browser --run "$run_json" \
  --session "$session" --tab "$tab_id" --expect-target "$target_id"
```

Both actions support both drivers. `shot` requires a new absolute output file
under the existing run folder. Open the returned PNG in the viewer and record
its hash, inspection trace, physical pixels, CSS dimensions, DPR and measured
scale. If the first capture and this fallback fail, leave the visual check
blocked and continue independent checks. A successful command alone does not
verify the image or screen.

Keep the original identity at `run.json.browser`. For Orca the required fields
are `driver: orca`, `ownership: own`, `browserPageId`, and `orcaVersion` from
`orca --version`. The helper compares the installed version and current page
list before asking that page for its private endpoint. For agent-browser record
`driver: agent-browser`, `ownership: own`, `session`, `tabId`, `targetId`,
`cdpFingerprint` and the launch result's `userRestrictions`. If recording `connectionMode`,
use `launch` only for a verified dedicated session. The helper compares
the live tab and endpoint with that record, and attaches only to the original
CDP page target. A mismatch stops observation. Preserve the original IDs.
A borrowed tab, borrowed session, or known domain/action/confirmation restriction
blocks direct CDP. Record any operator-known restriction as `userRestrictions:
true` even if the CLI does not expose it. Never pass or log a WebSocket URL.

For a bounded frame sequence on a dedicated agent-browser tab, start the helper
in a separate terminal and use the driver for the real action. Supply a new
directory under the run. Frames are JPEGs, numbered in arrival order.

```sh
node "$skill_dir/scripts/cdp_helper.mjs" screencast --driver agent-browser --run "$run_json" \
  --session "$session" --tab "$tab_id" --expect-target "$target_id" \
  --out "$run_dir/evidence/frames" --seconds 6
```

Wait for the first frame before input. The default duration is five seconds
(1–60 supported). SIGINT/SIGTERM stop capture and detach. An interrupted
recording retains its collected frames and returns exit 130. Cancellation
before recording starts produces zero frames and releases any attached target. Inspect and hash the actual
before/after frames. A static image or an incomplete recording cannot establish
a transition. Orca page commands displace the recording socket.

The allowed commands inspect versions/target identity or capture pixels. Use
the real backend and authorized test data for empty states. Keep response
replacement, app-state injection, input and navigation out of CDP. This helper
does not implement throttling or performance profiling.

## Observation continuity

Record CDP connect/disconnect and tab identity. On Orca, use an ordinary
page command on that exact page after disconnect. Reopen the request interval
when a new request is actually observed and the console interval when a new
console entry appears. Unless a new uncaught exception proves that channel
resumed, exception counts remain unverified for the rest of the run. Establish
HAR coverage after capture stop by comparing individual requests with the
server/list. A successful snapshot or a quiet list proves none of those counts.
Avoid direct capture around an action that requires a continuous zero count.

On agent-browser use the observed driver/engine combination and compare
pre/during/post markers per channel. The tested 0.45.0/Chrome 158 combination
retained console, exceptions, requests and HAR. A changed version, interrupted
list or different observation path needs its own evidence.
