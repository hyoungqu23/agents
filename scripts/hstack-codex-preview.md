# Test the Codex package locally

The hm2 marketplace serves the generated package in `codex/hstack`. Install PyYAML 6.0.2
and run `python3 scripts/hstack_codex_preview.py --hm2` from the repository root after
editing the source under `plugins/hstack`. Commit the generated folder and
`.agents/plugins/marketplace.json` with the source. Use `--hm2 --check` to check for drift.
The following separate marketplace is for testing without changing hm2.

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

On 2026-12-14, both hosts installed the temporary marketplace package built
from `68acb96`. Four fresh sessions selected hstack and why by name.
See the [installation and invocation evidence](../reports/hstack-invocation-2026-12-14/README.md)
for the host versions, selection methods and results.
