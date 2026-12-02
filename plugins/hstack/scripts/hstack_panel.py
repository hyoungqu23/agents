#!/usr/bin/env python3
"""Freeze, seed, inspect and apply an hstack panel's Git changes."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


PATCH_OPTIONS = ('--no-ext-diff', '--no-textconv', '--no-color', '--submodule=short',
                 '--ignore-submodules=dirty', '--unified=3', '--src-prefix=a/', '--dst-prefix=b/', '--binary')
SEED_APPLY = ('--index', '--allow-empty', '--whitespace=nowarn')
PATCH_APPLY = ('--whitespace=nowarn',)


def git(repo, *args, index=None, data=None, stdout=subprocess.PIPE):
    env = os.environ.copy()
    for key in ('GIT_DIR', 'GIT_COMMON_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_PREFIX'):
        env.pop(key, None)
    if index is not None:
        env['GIT_INDEX_FILE'] = os.fspath(index)
    return subprocess.run(['git', '-C', repo, *args], env=env, input=data,
                          stdout=stdout, check=True).stdout


def repo_root(cwd):
    return Path(os.fsdecode(git(cwd, 'rev-parse', '--show-toplevel').removesuffix(b'\n')))


def copy_index(repo, target):
    src = git(repo, 'rev-parse', '--path-format=absolute', '--git-path', 'index')
    # The index timestamp lets Git detect same-size edits made as it wrote the index.
    shutil.copy2(os.fsdecode(src.removesuffix(b'\n')), target)


def stage_tracked(repo, index, paths):
    names = git(repo, 'ls-files', '-z', '--', *paths, index=index)
    git(repo, 'update-index', '-z', '--add', '--remove', '--ignore-skip-worktree-entries',
        '--stdin', data=names, index=index)


def add_untracked(repo, manifest, index=None):
    git(repo, '--literal-pathspecs', 'add', '-f', f'--pathspec-from-file={manifest}',
        '--pathspec-file-nul', index=index)


def copy_untracked(src, dst, manifest):
    subprocess.run(['rsync', '-a', '--from0', f'--files-from={manifest}', '--',
                    str(src) + '/', str(dst) + '/'], check=True)


def snapshot(args):
    repo = repo_root(Path.cwd())
    snap = args.snapshot
    paths = args.paths or ['.']
    # Reserve the name exclusively. A failed snapshot cannot be seeded without scope.files.
    snap.mkdir(parents=True)
    (snap / 'files').mkdir()
    head = git(repo, 'rev-parse', 'HEAD')
    (snap / 'head').write_bytes(head)
    base = git(repo, 'merge-base', args.base_branch, head.strip()) if args.base_branch else head
    (snap / 'base').write_bytes(base)
    (snap / 'paths.json').write_text(json.dumps(paths), encoding='utf-8')
    with (snap / 'tracked.patch').open('wb') as patch_file:
        git(repo, 'diff', *PATCH_OPTIONS, head.strip(), '--', *paths, stdout=patch_file)
    manifest = snap / 'untracked'
    names = git(repo, 'ls-files', '--others', '--exclude-standard', '-z', '--', *paths)
    if snap.is_relative_to(repo):
        prefix = os.fsencode(snap.relative_to(repo)) + b'/'
        if any(name.startswith(prefix) for name in names.split(b'\0')):
            raise ValueError('the snapshot directory is part of the scope; use a directory outside it')
    manifest.write_bytes(names)
    copy_untracked(repo, snap / 'files', manifest)
    index = snap / 'scope.index'
    copy_index(repo, index)
    stage_tracked(repo, index, paths)
    add_untracked(repo, manifest, index)
    (snap / 'scope.files').write_bytes(git(repo, 'ls-files', '-s', '-z', '--', *paths, index=index))
    print(os.fsdecode(head).strip())


def seed(args):
    snap, seat = args.snapshot, args.worktree
    expected = (snap / 'scope.files').read_bytes()
    if git(seat, 'rev-parse', 'HEAD') != (snap / 'head').read_bytes():
        raise ValueError('seat HEAD differs from the snapshot')
    paths_file = snap / 'paths.json'
    paths = json.loads(paths_file.read_text()) if paths_file.exists() else args.paths or ['.']
    if paths_file.exists() and args.paths and args.paths != paths:
        raise ValueError('seat scope differs from snapshot paths')
    tree = snap / f'{args.letter}.tree'
    if tree.exists():
        raise ValueError(f'seat already seeded: {tree}')
    git(seat, 'apply', *SEED_APPLY, snap / 'tracked.patch')
    manifest = snap / 'untracked'
    copy_untracked(snap / 'files', seat, manifest)
    add_untracked(seat, manifest)
    if git(seat, 'ls-files', '-s', '-z', '--', *paths) != expected:
        raise ValueError('staged seat files differ from the snapshot')
    tree.write_bytes(git(seat, 'write-tree'))


def verified_index(snap, letter):
    index = snap / f'{letter}.index'
    if not index.is_file():
        raise ValueError(f'run changed successfully first: {index}')
    return index


def changed(args):
    snap, seat = args.snapshot, args.worktree
    tree = snap / f'{args.letter}.tree'
    if args.diff:
        git(seat, 'diff', '--cached', *PATCH_OPTIONS, tree.read_bytes().strip(),
            index=verified_index(snap, args.letter), stdout=None)
        return
    index = snap / f'{args.letter}.index'
    # Publish only a complete comparison. A failed retry must invalidate earlier evidence.
    index.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(dir=snap) as directory:
        staging = Path(directory) / 'index'
        copy_index(seat, staging)
        git(seat, 'add', '-A', index=staging)
        stage_tracked(seat, staging, [])
        git(seat, 'diff', '--cached', '--no-color', '--ignore-submodules=dirty', '--name-status',
            tree.read_bytes().strip(), index=staging, stdout=None)
        subprocess.run(['find', str(seat), '-path', str(seat / '.git'), '-prune', '-o',
                        '-newer', tree, '-type', 'f', '-print'], check=True)
        staging.replace(index)


def patch(args):
    snap, seat = args.snapshot, args.worktree
    index = verified_index(snap, args.letter)
    base = (snap / f'{args.letter}.tree').read_bytes().strip()
    candidate = git(seat, 'write-tree', index=index)
    raw = git(seat, 'diff', '--cached', '--no-color', '--ignore-submodules=dirty',
              '--raw', base, index=index)
    for line in raw.splitlines():
        if b'160000' in line.partition(b'\t')[0].lstrip(b':').split()[:2]:
            sys.stdout.buffer.write(line + b'\n')
            raise ValueError('cannot apply a changed submodule to the coordinator checkout')
    with tempfile.TemporaryDirectory(dir=snap) as directory:
        patch_file = Path(directory) / 'candidate.patch'
        with patch_file.open('wb') as output:
            git(seat, 'diff', '--cached', *PATCH_OPTIONS, base, index=index, stdout=output)
        scratch = Path(directory) / 'index'
        git(seat, 'read-tree', base, index=scratch)
        git(seat, 'apply', '--cached', *PATCH_APPLY, patch_file, index=scratch)
        if git(seat, 'write-tree', index=scratch) != candidate:
            raise ValueError('patch does not reproduce the verified candidate tree')
        git(repo_root(Path.cwd()), 'apply', *PATCH_APPLY, patch_file)


def letter(value):
    if not re.fullmatch('[a-z]', value):
        raise argparse.ArgumentTypeError('expected a seat letter a-z')
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for operation in (snapshot, seed, changed, patch):
        command = commands.add_parser(operation.__name__, description=operation.__doc__)
        command.set_defaults(run=operation)
        command.add_argument('--snapshot', type=Path, required=True)
        if operation is snapshot:
            command.add_argument('--base-branch', help='save the merge base with this ref')
        else:
            command.add_argument('letter', type=letter)
            command.add_argument('--worktree', type=Path, required=True)
        if operation is changed:
            command.add_argument('--diff', action='store_true', help='read the previously verified diff')
        if operation in (snapshot, seed):
            command.add_argument('paths', nargs='*', help='top-relative Git pathspecs (default: .)')
    args = parser.parse_args()
    args.snapshot = args.snapshot.resolve()
    if hasattr(args, 'worktree'):
        args.worktree = args.worktree.resolve()
    try:
        args.run(args)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'{args.command}: {error}\n')


if __name__ == '__main__':
    main()
