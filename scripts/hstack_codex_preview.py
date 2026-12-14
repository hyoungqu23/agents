"""Build the explicit-only hstack package for hm2 or an isolated test marketplace."""
import argparse
from pathlib import Path
import json
import re
import shutil
import subprocess
import tempfile

import yaml

import import_upstream
from check_release_notes import check_notes
from codex_plugins import HSTACK_PATH

SOURCE = Path(__file__).resolve().parents[1] / 'plugins/hstack'
MARKET = 'hm2-hstack-preview'


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def adapt_skill(path, lock):
    header, body = path.read_text(encoding='utf-8').removeprefix('---\n').split('\n---\n', 1)
    meta = yaml.safe_load(header)
    name = meta['name']
    description = meta['description']
    if name != path.parent.name:
        raise ValueError(f'{path}: unexpected skill name {name}')
    header = re.sub(r'(?m)^disable[-_]model[-_]invocation:.*(?:\n|$)', '', header).rstrip()
    # The upstream adapter paragraph and the importer's generated line travel together.
    lines = body.splitlines()
    anchor = import_upstream.anchor_index(lock, lines)
    if anchor is not None:
        del lines[anchor]
    lines = [line for line in lines if line.strip() != lock['inject']['line']]
    if name == 'hstack':
        lines = [line.replace('/hstack:', '$hstack:').replace('pstack for Claude Code', 'pstack for Codex')
                 .replace('[Claude Code in hstack](../../docs/harness/claude.md)',
                          '[Codex in hstack](../../docs/harness/codex.md)')
                 for line in lines]
        description = 'Select a playbook for an explicit hstack request in Codex.'
        header = f'name: hstack\ndescription: {description}'
    pointer = ('Read the [shared policy](../../docs/harness/common.md), '
               'then the [Codex adapter](../../docs/harness/codex.md).')
    path.write_text(f'---\n{header}\n---\n\n{pointer}\n\n' + '\n'.join(lines).strip() + '\n',
                    encoding='utf-8')
    agent = path.parent / 'agents/openai.yaml'
    if agent.exists():
        raise ValueError(f'{agent}: review upstream metadata before converting')
    agent.parent.mkdir(exist_ok=True)
    interface = {'display_name': name, 'short_description': description}
    agent.write_text(yaml.safe_dump({'interface': interface, 'policy': {'allow_implicit_invocation': False}},
                                    allow_unicode=True, sort_keys=False), encoding='utf-8')


def build(root, source=SOURCE):
    problems = import_upstream.check(source)
    if problems:
        raise ValueError('\n'.join(problems))
    lock = import_upstream.read_lock(source)
    manifest = json.loads((source / '.claude-plugin/plugin.json').read_text())
    plugin = root / 'plugins/hstack'
    if plugin.exists():
        raise ValueError('preview needs an empty destination')
    for entry in lock['files']:
        path = entry.get('path')
        if not path or path.startswith('.claude-plugin/'):
            continue
        target = plugin / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / path, target)
        target.chmod(0o755 if entry.get('executable') else 0o644)
        if import_upstream.SKILL_FILE.fullmatch(path):
            adapt_skill(target, lock)
    (plugin / 'README.md').write_text(
        '# Hstack for Codex\n\n'
        'Select `$hstack:hstack` explicitly, then paste the brief. '
        'See [Codex in hstack](docs/harness/codex.md).\n', encoding='utf-8')
    problems = import_upstream.host_entry_problems(plugin, lock, 'codex')
    if problems:
        raise ValueError('\n'.join(problems))
    version = manifest['version']
    catalog = json.loads((source.parents[1] / '.claude-plugin/marketplace.json').read_text())
    versions = [p.get('version') for p in catalog['plugins'] if p['name'] == manifest['name']]
    if versions != [version]:
        raise ValueError('Claude marketplace version does not match hstack')
    notes = (source / 'CHANGELOG.md').read_text(encoding='utf-8')
    problem = check_notes(version, notes, allow_unreleased=True)
    if problem:
        raise ValueError(problem)
    description = 'Run hstack workflows and verify changes in Codex.'
    write_json(plugin / '.codex-plugin/plugin.json', {
        'name': 'hstack', 'version': version, 'description': description,
        'author': manifest['author'], 'license': manifest['license'], 'skills': './skills/',
        'interface': {'displayName': 'Hstack', 'shortDescription': description,
                      'longDescription': description, 'developerName': manifest['author']['name'],
                      'category': 'Productivity', 'capabilities': ['Read', 'Write', 'Interactive'],
                      'defaultPrompt': 'Use $hstack:hstack to complete and verify this task.'}})
    write_json(root / '.agents/plugins/marketplace.json', {
        'name': MARKET, 'interface': {'displayName': 'HM2 Hstack Preview'},
        'plugins': [{'name': 'hstack', 'version': version, 'source': {'source': 'local', 'path': './plugins/hstack'},
                     'policy': {'installation': 'AVAILABLE', 'authentication': 'ON_INSTALL'},
                     'category': 'Productivity'}]})


def snapshot(root):
    return {p.relative_to(root): (p.read_bytes(), p.stat().st_mode & 0o111)
            for p in root.rglob('*') if p.is_file()}


def publish(repo, *, check=False):
    """Regenerate only the Codex copy and its entry in the shared catalog."""
    target = repo / HSTACK_PATH
    catalog = repo / '.agents/plugins/marketplace.json'
    if target.is_symlink() or target.parent.is_symlink() or catalog.resolve() != repo.resolve() / '.agents/plugins/marketplace.json':
        raise ValueError('refusing symlink in hm2 output path')
    market = json.loads(catalog.read_text(encoding='utf-8'))
    if market.get('name') != 'hm2':
        raise ValueError('expected the hm2 marketplace')
    entries = [item for item in market['plugins'] if item['name'] == 'hstack']
    if len(entries) > 1:
        raise ValueError('duplicate hstack entries in hm2')
    with tempfile.TemporaryDirectory(dir=repo) as temp:
        stage = Path(temp)
        build(stage, repo / 'plugins/hstack')
        package = stage / 'plugins/hstack'
        entry = json.loads((stage / '.agents/plugins/marketplace.json').read_text())['plugins'][0]
        entry['source']['path'] = './' + HSTACK_PATH
        if any(p.is_symlink() for p in target.rglob('*')):
            raise ValueError('unexpected symlink in generated hstack package')
        changed = snapshot(package) != snapshot(target)
        if check:
            if changed or entries != [entry]:
                raise ValueError('hm2 hstack is stale: run python3 scripts/hstack_codex_preview.py --hm2')
            return
        if changed:
            target.parent.mkdir(exist_ok=True)
            # Move the old tree aside on the same filesystem and restore it if the swap fails.
            previous = stage / 'previous'
            if target.exists():
                dirty = subprocess.check_output(
                    ['git', 'status', '--porcelain', '--untracked-files=all', '--ignored', '--', HSTACK_PATH],
                    cwd=repo)
                if dirty:
                    raise ValueError(f'preserve local changes in {HSTACK_PATH} before regenerating')
                target.rename(previous)
            try:
                package.rename(target)
            except OSError:
                if previous.exists():
                    previous.rename(target)
                raise
        if entries != [entry]:
            if entries:
                market['plugins'][market['plugins'].index(entries[0])] = entry
            else:
                market['plugins'].append(entry)
            write_json(catalog, market)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, nargs='?', help='new marketplace directory outside the repository')
    parser.add_argument('--hm2', action='store_true', help='update the repository marketplace and Codex copy')
    parser.add_argument('--check', action='store_true', help='compare a previous build with fresh output')
    args = parser.parse_args()
    if args.hm2:
        if args.output:
            parser.error('--hm2 takes no output directory')
        publish(SOURCE.parents[1], check=args.check)
        return
    if not args.output:
        parser.error('provide a preview directory or --hm2')
    output = args.output.resolve()
    if output.is_relative_to(SOURCE.parents[1]):
        parser.error('choose an output directory outside the source repository')
    if not args.check and output.exists():
        parser.error('choose a new output directory')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        root = Path(temp) / 'marketplace'
        build(root)
        if args.check:
            if any(p.is_symlink() for p in output.rglob('*')) or snapshot(root) != snapshot(output):
                parser.error('preview differs from the current source')
        else:
            root.rename(output)
    print(output)


if __name__ == '__main__':
    main()
