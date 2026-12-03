# Changelog

## 0.6.0 - 2026-12-03

- Add a shared Node CDP helper for device-pixel screenshots and browser info on verified, owned tabs. Record Orca observation gaps per channel after a direct connection.
- Record bounded JPEG frame sequences on a dedicated agent-browser tab, with normal and interrupted cleanup.

## 0.5.0 - 2026-12-03

- Dogfood browser QA supports Orca and agent-browser. Use the embedded Orca browser in its worktree or the bundled agent-browser wrapper on other hosts. The host-browser, gstack and agent-desktop drivers have been removed. OS input and IME checks report blocked.
- Preserve borrowed tabs, existing recordings and operator policy. Bind evidence to the original tab and distinguish late responses from the input that caused them.

## 0.4.4 - 2026-11-18

- `implement`: hand the verification snapshot to the review harness with `--notify-review`, so inputs or sources changed after the completion check are refused instead of queued.
- `--notify-review` needs a review harness that accepts `notify-implementation --verified`. An older harness rejects the flag and queues nothing until it is updated; the notification receipt records the refusal.

## 0.4.3

- Retain a stable reproduction in the target CI suite when the real failure path is available.

## 0.4.2 - 2026-11-15

- Resolve the active implement and dogfood helpers across installation paths and diagnose unavailable safe reads.

## 0.4.1 - 2026-11-12

- Guard the standalone implement SPEC reader against drift from the canonical product reader with source parity and shared behavior cases.

- Preserve unchanged dogfood observations and issues when exploration adds checks; bind each observation to its source, expectation and journey while retaining legacy capture support.

## 0.4.0

- Reject mismatched requested/served revisions and contradictory check/issue outcomes; keep deployment IDs separate from source revisions.
- Add report-only build:dogfood for actual app journeys, visual inspection and real persistence evidence; separate coverage completion from product findings.

## 0.3.1

- Reject malformed canonical rows instead of omitting ACs/questions; keep frontmatter detection separate from examples and encoding failures.

- Require direct frozen SPEC/QUESTIONS coverage, source-bound semantic review and behavior evidence before completion; retain source-backed partial scope and direct inputs.

## 0.3.0 - 2026-11-06

- Add opt-in local S1 review notification after complete implementation assessment, with an independent delivery receipt. Missing harnesses do not change implementation verification results.

## 0.2.0 - 2026-11-04

- Add `fix` for reported bugs and adopted QA behavior/design improvements, preserving scope and user work with the smallest complete correction.
- Separate item dispositions from verification, support evidenced no-change outcomes, and retain UI verification gaps when browser access is unavailable.
- Add independent correction fixtures, a repository evaluation adapter and grader sensitivity checks.
- Use the captured Git inventory consistently for fix evaluation hashes and observation freshness, including nonignored cache paths and protected user test drafts.

## 0.1.0 - 2026-10-30

- Implement product functionality from requirements, selected designs and applicable UX patterns using the existing application's owners and contracts.
- Preserve input identity and existing user work, and connect requirement outcomes to actual source and verification evidence.
- Capture baseline and verification targets separately; keep missing actual-app UI checks, unresolved decisions and incomplete connections visible.
- Preserve CR/LF/CRLF filenames in Git inventory so source drift, scope and existing-work checks cannot miss their changes.
