# Codex in hstack

Use the [shared policy](common.md) for decisions and verification. This adapter maps
the playbook's tool names to the current Codex session. The plugin root is two
levels above the selected SKILL.md. Resolve bundled references there.

- For a bundled skill, read its `skills/<name>/SKILL.md`. For a project skill use
  the project's `.agents/skills`. Follow the repository's instructions and permissions.
- For `poteto-agent` and `comment-sicko`, prepend the body of the plugin's
  `upstream-agents/<name>.md` to the worker brief verbatim. Skip YAML front matter
  including `model:`. Use the selected seat and stop if the file is missing.
- Use the shell for inspection and execution, the patch tool for edits, and a plan
  or short checklist for steps. Ask the user through an available question tool or chat.
- For direct changes, reproduce and verify locally. Before delegating, inspect
  `python3 <hstack>/scripts/hstack_seats.py --host codex seats --role "<role>"`.
  For omitted roles, omit `model` and `reasoning_effort` to request the parent
  session's current values. Check for agent definitions and [agents] overrides.
  A bare `codex` explicitly selects the vendor but leaves both fields unspecified.
  A model alone can select that model's default effort. If the spawn schema hides
  a requested field, refuse the delegation instead of silently inheriting it.
- Follow [native delegation](common.md#native-delegation). Map Task or Agent to
  `spawn_agent` with `fork_turns: "none"` and collect the ID and result with `wait_agent`
  when those tools are exposed and permitted. Pass the exact prepared checkout
  and verify the returned path. A shared working directory does not isolate writes.
  Verify non-fork execution from the actual call. A standalone brief alone does
  not prove it. Use permitted child turn metadata linked to the parent as evidence
  when available. Give a standalone brief with scope and verification criteria. Read the
  requested worker instructions, collect the result and inspect the resulting diff.
  No isolated write access means a single writer. Keep unavailable checks visible.
- For another vendor, a model race, a judge or panel, read the [Orca adapter](orca.md).
  Pass `--host codex` before each subcommand. Load [panel instructions](orca-panels.md)
  only for Arena or Interrogate. Never claim a missing review ran.
- For setup-pstack, use the [hstack seat configuration](orca.md#setup-pstack).
  Preserve existing selections. Never write Cursor rules or Claude settings.
- Tell the user to select the installed skill with `$` in Codex, then paste just the
  brief. Keep the command out of the copyable brief.
