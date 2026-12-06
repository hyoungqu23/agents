# agent-browser

Check the installed `agent-browser --version` and command help. The verified
minimum is 0.43.0. On older versions use only verified capabilities. Run browser
commands through the installed skill's `scripts/agent_browser.sh` (below, `ab`).
Use a new random short session name for each run. Resume an existing run with
the recorded pair and `run`. A session name alone cannot prove ownership. Preserve the operator's policy, confirmations and network settings.

When an action requires confirmation, show the pending action to the operator. On their decision, pass the returned ID to `"$ab" run "$session" confirm ID` or `"$ab" run "$session" deny ID` in the same session. Let an unanswered request expire.
With interactive confirmation enabled, run the wrapper in a terminal. It shows
the redacted action there and sends the operator's decision to the same session.
Without terminal input and output it stops before the browser action.

## Dedicated session

1. Run `"$ab" launch "$session" open about:blank --json`. The wrapper checks the
   selected config before launching. A missing optional default is normal. An
   absent explicit config, unreadable/invalid config or conflicting session
   setting stops the run. With `autoConnect: true` the CLI can redirect the
   first option-free tab query to an existing browser even after a dedicated
   blank launch. The wrapper therefore stops before launching in this case.
   The wrapper checks the config again before subsequent commands. Leave the
   CLI's project-config discovery in place. An existing default file is also
   checked with the installed CLI's strict config parser before browser commands.
2. Launch checks the active session names, then uses a non-navigating tab list
   to initialize the session. Both supported CLIs start it at `about:blank`.
   Require a fresh lifecycle, an active blank tab with a targetId, and no
   connection changes. A duplicate launch stops without opening a URL.
3. In run.json record `browser` with `driver: agent-browser`, `ownership: own`,
   `session`, `tabId`, `targetId`, `userRestrictions` from the launch result and
   `cdpFingerprint` from `"$ab" fingerprint "$session"`. Never print the endpoint.
   Read `"$ab" run "$session" tab list --json` immediately after launch.
   Record this original binding before the initial evidence capture.
   Require the active targetId to equal the one returned by the blank launch.
   If either lookup fails or a dedicated-session lookup reports a connection
   change in `data.dogfood.settingsChanged`, stop before navigation, capture
   or teardown of a potentially different browser.
4. Start `network har start` once, read `console`, `errors`, `network requests`
   and then `open "$app_url"` once. Use `run "$session"` for every action.

Before each manipulation and on resume, list tabs and compare the recorded
tabId's current targetId with the original. Stop if absent or different, even
when the URL or tabId still matches. If inactive, use `tab "$tab_id"`, relist and
verify the active pair. A restarted daemon can recycle t1. Reacquire refs from
a fresh snapshot after rendering or navigation. One operator controls the
profile at a time. For text input use `fill "$ref" "$value"` or `type "$ref" "$value"`.
The wrapper passes the value literally, including negative numbers or flag-shaped text.
Do not rely on `--pin-tab` or modifier state across commands.

## Borrowed session

Use a fresh session name and exactly the connection the user authorized:

```sh
"$ab" borrow "$session" --cdp "$port"
# Alternatively: borrow "$session" --auto-connect OR --profile "$profile"
```

A selected config with `autoConnect: true` blocks borrowing before the first
CLI call, because later option-free calls could change the target. Explicit
`--auto-connect` is supported when the selected config leaves automatic
reconnection disabled. Both launch and borrow check active session names before
passing any connection option. Competing wrapper starts for the same name are
rejected. The first browser command returns the tab list. Record `ownership: borrowed`. On resume
use `run "$session" tab list --json`. Identify a named existing tab in place.
For a separate QA tab use `tab new` without a URL, list and record the new pair,
then navigate there. Use no connection flags on subsequent calls. Preserve
the existing URL, unsaved input, history and load count. Start observations in
place. Leave HAR running in its original state and mark body comparison unverified.
Keep live attachment, launching a profile and copying a profile distinct.

## Evidence and cleanup

Follow [action intervals and HAR cleanup](../evidence-and-results.md). Requery
saves and inspect the new state. Copy screenshots into the run, hash and actually
open them. If capture fails on an eligible target, try [CDP shot](../cdp-helper.md) on
the same tab. If both fail, block the visual check and continue requery and cleanup. Recording can recreate a context or tab in some versions. Prefer
screenshots on borrowed sessions. On a dedicated tab the CDP helper also supports bounded frame recording without
ffmpeg. Keep cookies and auth state out of evidence.

On a dedicated session stop your own HAR with `network har stop <private-path>`,
extract only needed response fields, remove the raw file and record cleanup.
Close only this run's dedicated session with `close`. In a borrowed session
close only a verified tab you created with `tab close "$tab_id"`. Never close
all sessions.
