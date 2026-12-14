---
name: hstack
description: "Start work in poteto-mode with hstack's seats, where reviews and second opinions come from Codex or agy workers run by Orca. Use when the user types /hstack:hstack or asks to work in hstack. Do not use to change the seats, which is setup-pstack, or for a single principle or helper skill the user named."
disable-model-invocation: true
---

# hstack

hstack is pstack for Claude Code, with other vendors' seats run as Orca workers.

When reading the arguments, discard the first line if its trimmed text is exactly `/hstack:hstack`. Use the rest as the brief, preserving its line breaks and any commands quoted inside it. If no brief remains, ask for the goal.

1. Read the [shared policy](../../docs/harness/common.md), then [Claude Code in hstack](../../docs/harness/claude.md).
2. Read [poteto-mode](../poteto-mode/SKILL.md) and apply its matching playbook with the shared execution policy. If a required role is invalid, show its diagnostic and point to `/hstack:setup-pstack`.

When the matched playbook is Autonomous run, Autopilot-full, Autopilot-stack, Babysit or Shipping, tell the user once that hstack has not yet checked that playbook with Orca workers, then follow it.
