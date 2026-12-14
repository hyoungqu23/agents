"""Print the plugins the Codex marketplace lists, one name per line.

validate.sh asks this to decide which plugins owe a Codex manifest. A plugin
that Codex cannot load, such as one whose skills are all hidden from the model,
is published for Claude Code only by leaving it out of that marketplace.
"""
import argparse
import json
import posixpath

HSTACK_PATH = 'codex/hstack'


def plugin_path(marketplace, name):
    if marketplace.get('name') == 'hm2' and name == 'hstack':
        return HSTACK_PATH
    return f'plugins/{name}'


def listed_plugins(marketplace):
    names = []
    for plugin in marketplace.get('plugins', []):
        name = plugin.get('name') if isinstance(plugin, dict) else None
        if not isinstance(name, str) or not name:
            raise SystemExit(f'Codex marketplace entry has no name: {plugin!r}')
        if name in names or '/' in name or name in ('.', '..') or name.splitlines() != [name]:
            raise SystemExit(f'Invalid or duplicate Codex plugin name: {name!r}')
        expected = plugin_path(marketplace, name)
        source = plugin.get('source')
        local = isinstance(source, dict) and source.get('source') == 'local'
        if (expected == HSTACK_PATH and not local) or (
                local and posixpath.normpath(str(source.get('path'))) != expected):
            raise SystemExit(f'Codex marketplace entry {name} does not point at {expected}')
        names.append(name)
    return names


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('marketplace')
    parser.add_argument('--paths', action='store_true')
    args = parser.parse_args()
    with open(args.marketplace, encoding='utf-8') as handle:
        market = json.load(handle)
    for name in listed_plugins(market):
        print(plugin_path(market, name) if args.paths else name)


if __name__ == '__main__':
    main()
