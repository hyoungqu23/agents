---
name: hstack
description: Select a playbook for an explicit hstack request in Codex.
---

Read the [shared policy](../../docs/harness/common.md), then the [Codex adapter](../../docs/harness/codex.md).

# hstack

hstack is pstack for Codex, with other vendors' seats run as Orca workers.

When reading the arguments, discard the first line if its trimmed text is exactly `$hstack:hstack`. Use the rest as the brief, preserving its line breaks and any commands quoted inside it. If no brief remains, ask for the goal.

1. Read the [shared policy](../../docs/harness/common.md), then [Codex in hstack](../../docs/harness/codex.md).
2. Read [poteto-mode](../poteto-mode/SKILL.md) and apply its matching playbook with the shared execution policy. If a required role is invalid, show its diagnostic and point to `$hstack:setup-pstack`.

When the matched playbook is Autonomous run, Autopilot-full, Autopilot-stack, Babysit or Shipping, tell the user once that hstack has not yet checked that playbook with Orca workers, then follow it.
