# Test the Codex package locally

This builds a disposable marketplace outside the repository. It exposes skills for
explicit selection and routes them to a preview adapter. The adapter stops after
identifying the playbook. Worker execution and production registration are separate
milestones. Use Python 3 with PyYAML and the validator pinned by validate.yml.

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
