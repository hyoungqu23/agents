---
name: hstack
description: "Start work in poteto-mode with hstack's seats, where reviews and second opinions come from Codex or agy workers run by Orca. Use when the user types /hstack:hstack or asks to work in hstack. Do not use to change the seats, which is setup-pstack, or for a single principle or helper skill the user named."
disable-model-invocation: true
---

# hstack

hstack is pstack for Claude Code, with other vendors' seats run as Orca workers.

When reading the arguments, discard the first line if its trimmed text is exactly `/hstack:hstack`. Use the rest as the brief, preserving its line breaks and any commands quoted inside it. If no brief remains, ask for the goal.

1. Read the [shared policy](../../docs/harness/common.md), [the Claude Code adapter](../../docs/harness/claude-code.md), then [the Orca adapter](../../docs/harness/orca.md). The shared policy decides whether to delegate or review. Use the Orca adapter for tool overrides.
2. Read [poteto-mode](../poteto-mode/SKILL.md) and follow it with the user's request. Apply the shared policy before delegating. For workers you need, look up their roles with `python3 <hstack>/scripts/hstack_seats.py seats --role <role>` and follow the Orca adapter's "Before the first step". If a required role is invalid, show its diagnostic and point to `/hstack:setup-pstack`. Setup checks the complete seats file.

When the matched playbook is Autonomous run, Autopilot-full, Autopilot-stack, Babysit or Shipping, tell the user once that hstack has not yet checked that playbook with Orca workers, then follow it.
