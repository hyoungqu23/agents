# Test the Codex package locally

This builds an explicit-only release candidate outside the repository. Use a disposable
Codex home for installation and a fresh session for invocation. Only the installation
and discovery checks are automatic. Real workers need the permissions in the shared
policy. Use Python with PyYAML and the validator pinned in validate.yml.

```sh
preview_dir="$(mktemp -d)"
python3 scripts/hstack_codex_preview.py "$preview_dir/market"
python3 scripts/hstack_codex_preview.py "$preview_dir/market" --check
python3 "$CODEX_PLUGIN_VALIDATOR" "$preview_dir/market/plugins/hstack"
(
  export CODEX_HOME="$preview_dir/codex"
  mkdir -p "$CODEX_HOME"
  codex plugin marketplace add "$preview_dir/market" --json
  codex plugin add hstack@hm2-hstack-preview --json
  codex plugin list --json
)
```

Check that `hstack@hm2-hstack-preview` is enabled, the version matches the source
and the installed directory contains the skills, adapters and scripts. In a fresh
session using the same temporary Codex home, inspect the discovered skills and
select `hstack:hstack` explicitly. Verify the selected playbook separately from
installation. Never register this preview in the production marketplace.

## Installation evidence for #150

The previous CLI trials used Claude Code's `--plugin-dir` and a Codex cache path.
Before closing #150, install through both temporary marketplaces. In fresh sessions,
invoke the installed hstack entry and why by name without supplying a file path.
Record the selected package, version, host, invocation and outcome for all four calls.
