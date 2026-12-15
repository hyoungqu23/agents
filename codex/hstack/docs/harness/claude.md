# Claude Code in hstack

Read the [shared policy](common.md) first. Use [Claude Code tool mappings](claude-code.md) with the overrides below.
Follow the selected playbook. For direct work, use local tools and verify the result.
For delegated work, inspect the role with `python3 <hstack>/scripts/hstack_seats.py --host claude seats --role "<role>"`.
For a matching ordinary seat follow [native delegation](common.md#native-delegation).
Use a non-fork `general-purpose` Agent with a standalone brief. For an omitted role
omit both `model` and `effort`. Session effort normally applies on the same model.
Agent definitions and environment overrides can change the result. For an explicit
Claude model use the supported family alias (e.g. `claude-opus-5-5` maps to `opus`).
Only send an explicit effort when specified. Omit `--observed-model` until the
full ID is known. An alias alone cannot verify a version.
Check the model via `/tasks` or `resolvedModel`. Report a different observed version
as a mismatch. Do not infer inherited effort from `/tasks`. A permitted worker
record's `effort` field is supporting evidence only. Otherwise report UNVERIFIED.
Give each writer its own prepared checkout and require it to verify its directory. Use
the result returned by Agent or its completion notification to settle the attempt.
For writes or commit verification, create a sibling with `git worktree add --detach CHECKOUT SHA`
before native-reserve and pass that exact absolute path and commit in the brief.
This overrides the cloud mapping in claude-code.md. Omit Agent's `isolation: "worktree"`
because it would create another checkout after reservation. Stop on a path or HEAD mismatch.
Before running another vendor, a model race, a judge or a panel, read the [Orca adapter](orca.md).
Read [panel instructions](orca-panels.md) only for Arena or Interrogate.
Use the [seat configuration](orca.md#setup-pstack) when configuring roles.

## Names

This plugin is installed as `hstack`, not `pstack`.

| Claude Code adapter | Here |
| --- | --- |
| `/pstack:<name>` when you tell the user what to type | `/hstack:<name>` |
| `<pstack>`, the plugin folder | The hstack plugin folder, two levels above a skill's `SKILL.md`. `<hstack>` below is the same folder |
| Install with `/plugin marketplace add cursor/plugins` and `/plugin install pstack@cursor-plugins` | Never suggest it. hstack is already installed, and pstack would run without this file. |
| `pstack:poteto-agent`, `pstack:comment-sicko` as `subagent_type` | Neither is registered. `Read` `<pstack>/upstream-agents/<name>.md`, start a `general-purpose` agent, and put that file's body at the top of its brief. Ignore the file's `model:` line. |

When handing the user a slash command with a multiline brief, put the command in ordinary text and only the brief in the copyable code block. Ask them to type the command and a space before pasting the brief.

## Project skills

Codex and agy read a project's skills from `.agents/skills/`, and Claude Code reads them from `.claude/skills/`. A project skill that a skill writes, such as the `verify-<app>` skill from `create-verification-skill`, lives in `.agents/skills/` and is linked into `.claude/skills/`, so every seat finds the same file. Claude Code follows the link.

| Claude Code adapter | Here |
| --- | --- |
| `.cursor/skills/<path>/` in a project, which the Claude Code adapter maps to `.claude/skills/<path>/`. `<path>` is the skill's folder under `skills/`, such as `verify-app` or `sam/sam-mode` | Write `.agents/skills/<path>/`, link it into `.claude/skills/<path>` as below, and commit both |
| Finding a project skill, such as `maintain-verification-skill`'s `.cursor/skills/verify-*/` | Look in `.agents/skills/` first, then `.claude/skills/`. A skill found only in `.claude/skills/` is still the target; offer to move it and link it |
| `~/.cursor/skills/`, the user's own skills | `~/.claude/skills/`, as the Claude Code adapter says |

Link from the top of the project. The link is relative to its own folder, so it works for a skill in a category folder, and running it again for a skill that is already linked changes nothing. When `.claude/skills/<path>` exists and is not that link, it stops; tell the user instead of replacing it:

```sh
src=.agents/skills/<path> dst=.claude/skills/<path>
if [ -L "$dst" ] && [ "$(cd "$dst" && pwd -P)" = "$(cd "$src" && pwd -P)" ]; then
  echo "already linked"
elif [ -e "$dst" ] || [ -L "$dst" ]; then
  echo "$dst exists and is not the link" >&2; false
else
  mkdir -p "$(dirname "$dst")" &&
  ln -s "$(python3 -c 'import os, sys; print(os.path.relpath(sys.argv[1], os.path.dirname(sys.argv[2])))' "$src" "$dst")" "$dst"
fi
```
