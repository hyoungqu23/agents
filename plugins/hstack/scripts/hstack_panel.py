#!/usr/bin/env python3
"""Freeze, seed, inspect and apply an hstack panel's Git changes."""

import argparse
from contextlib import contextmanager
import fcntl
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


def git_env(index=None):
    env = os.environ.copy()
    for key in ('GIT_DIR', 'GIT_COMMON_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_PREFIX'):
        env.pop(key, None)
    if index is not None:
        env['GIT_INDEX_FILE'] = os.fspath(index)
    return env


def git(repo, *args, index=None, data=None, stdout=subprocess.PIPE):
    options = ['-c', 'core.ignoreStat=false'] if index is not None else []
    result = subprocess.run(['git', '-C', repo, *options, *args], env=git_env(index), input=data, stdout=stdout)
    if result.returncode:
        # Git has printed its own error above. Name the command without its arguments.
        command = next(arg for arg in args if not str(arg).startswith('-'))
        raise ValueError(f'git {command} failed with exit status {result.returncode}')
    return result.stdout


def line(output):
    """Git's one-line output without its newline."""
    return output[:-1] if output.endswith(b'\n') else output


def names(listing):
    """The entries of a NUL-separated Git listing."""
    return [name for name in listing.split(b'\0') if name]


def repo_root(cwd):
    return Path(os.fsdecode(line(git(cwd, 'rev-parse', '--show-toplevel'))))


def copy_index(repo, target):
    src = git(repo, 'rev-parse', '--path-format=absolute', '--git-path', 'index')
    # The index timestamp lets Git detect same-size edits made as it wrote the index.
    shutil.copy2(os.fsdecode(line(src)), target)
    # Refresh only the private copy. A lowercase ls-files tag marks an
    # assume-unchanged entry; leave sparse checkout's skip-worktree bit alone.
    flags = names(git(repo, 'ls-files', '-v', '-z', index=target))
    assumed = [entry[2:] for entry in flags if entry[:1].islower()]
    if assumed:
        git(repo, 'update-index', '--no-assume-unchanged', '-z', '--stdin',
            index=target, data=b'\0'.join(assumed) + b'\0')


def stage_tracked(repo, index, paths):
    listed = git(repo, 'ls-files', '-z', '--', *paths, index=index)
    git(repo, 'update-index', '-z', '--add', '--remove', '--ignore-skip-worktree-entries',
        '--stdin', data=listed, index=index)


def add_untracked(repo, manifest, index=None, *, work_tree=None):
    location = [f'--work-tree={work_tree}'] if work_tree is not None else []
    git(repo, *location, '--literal-pathspecs', 'add', '-f', f'--pathspec-from-file={manifest}',
        '--pathspec-file-nul', index=index)


@contextmanager
def destination_parent(root, name):
    """Hold the actual destination directory through the copy, including on a retry."""
    parts = name.split(b'/')
    if any(part in (b'', b'.', b'..') or part.lower() == b'.git' for part in parts):
        raise ValueError(f'invalid untracked path: {os.fsdecode(name)}')
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(root, flags)
    try:
        for part in parts[:-1]:
            try:
                os.mkdir(part, dir_fd=parent)
            except FileExistsError:
                pass
            try:
                child = os.open(part, flags, dir_fd=parent)
            except OSError as error:
                raise ValueError(f'cannot copy {os.fsdecode(name)}: {error}') from error
            os.close(parent)
            parent = child
        yield parent, parts[-1]
    finally:
        os.close(parent)


def copy_untracked(src, dst, listing, *, keep_existing=False):
    """Copy each listed file or link without following links in the destination."""
    for name in names(listing):
        source = os.path.join(os.fsencode(src), name)
        with destination_parent(dst, name) as (parent, leaf):
            if keep_existing:
                # On a retry, keep the seat's bytes. The index comparison below
                # will reject a different file, link target or executable bit.
                try:
                    os.stat(leaf, dir_fd=parent, follow_symlinks=False)
                except FileNotFoundError:
                    pass
                else:
                    continue
            if os.path.islink(source):
                os.symlink(os.readlink(source), leaf, dir_fd=parent)
            else:
                with open(source, 'rb') as original:
                    info = os.fstat(original.fileno())
                    fd = os.open(leaf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent)
                    with os.fdopen(fd, 'wb') as copied:
                        shutil.copyfileobj(original, copied)
                        copied.flush()
                        os.fchmod(fd, info.st_mode & 0o777)
                        os.utime(fd, ns=(info.st_atime_ns, info.st_mtime_ns))


def check_outside(repo, snap):
    """Refuse a snapshot folder that would show up in the checkout as untracked files."""
    try:
        relative = snap.relative_to(repo)
    except ValueError:
        return
    if relative.parts[:1] == ('.git',):
        return
    # A trailing slash lets check-ignore match folder patterns on a folder that does not exist yet.
    ignored = subprocess.run(['git', '-C', repo, 'check-ignore', '-q', '--', f'{relative}/'], env=git_env())
    if ignored.returncode == 1:
        raise ValueError('the snapshot folder is inside the checkout and Git does not ignore it; '
                         'use a folder outside the checkout')
    if ignored.returncode:
        raise ValueError(f'git check-ignore failed with exit status {ignored.returncode}')


def snapshot(args):
    repo = repo_root(Path.cwd())
    snap = args.snapshot
    paths = args.paths or ['.']
    check_outside(repo, snap)
    head = git(repo, 'rev-parse', 'HEAD')
    base = git(repo, 'merge-base', args.base_branch, line(head)) if args.base_branch else head
    untracked = git(repo, 'ls-files', '--others', '--exclude-standard', '-z', '--', *paths)
    # Git lists an untracked folder that is a repository of its own by the folder's name alone.
    repos = [os.fsdecode(name) for name in names(untracked) if name.endswith(b'/')]
    if repos:
        raise ValueError(f'{repos[0]} is an untracked Git repository, which a seat cannot get; '
                         'commit it, ignore it or leave it out of the paths')
    # Reserve the name exclusively, and remove it when the snapshot fails, so no seat reads half of one.
    snap.mkdir(parents=True)
    try:
        (snap / 'files').mkdir()
        (snap / 'coordinator.json').write_text(json.dumps(worktree_identity(repo)), encoding='utf-8')
        (snap / 'head').write_bytes(head)
        (snap / 'base').write_bytes(base)
        (snap / 'paths.json').write_text(json.dumps(paths), encoding='utf-8')
        index = snap / 'scope.index'
        copy_index(repo, index)
        stage_tracked(repo, index, paths)
        with (snap / 'tracked.patch').open('wb') as patch_file:
            git(repo, 'diff', '--cached', *PATCH_OPTIONS, line(head), '--', *paths, index=index, stdout=patch_file)
        manifest = snap / 'untracked'
        manifest.write_bytes(untracked)
        copy_untracked(repo, snap / 'files', untracked)
        # Index the frozen bytes, even if an editor has already saved another revision.
        add_untracked(repo, manifest, index, work_tree=snap / 'files')
        (snap / 'scope.files').write_bytes(git(repo, 'ls-files', '-s', '-z', '--', *paths, index=index))
    except BaseException:
        shutil.rmtree(snap, ignore_errors=True)
        raise
    print(os.fsdecode(line(head)))


def entries(listing):
    """Each path of an ls-files -s -z listing, with its mode, object and stage."""
    return dict(entry.split(b'\t', 1)[::-1] for entry in names(listing))


def listed(prefix, paths):
    shown = ', '.join(os.fsdecode(path) for path in paths[:5])
    more = f' and {len(paths) - 5} more' if len(paths) > 5 else ''
    return f'{prefix}: {shown}{more}'


def case_renames(seat, paths, expected):
    """Paths at the seat's HEAD that the snapshot renames by letter case only."""
    before = set(names(git(seat, 'ls-files', '-z', '--', *paths)))
    after = set(entries(expected))
    gone = {os.fsdecode(path).casefold(): path for path in before - after}
    return [(gone[os.fsdecode(path).casefold()], path) for path in sorted(after - before)
            if os.fsdecode(path).casefold() in gone]


def worktree_identity(worktree):
    info = worktree.stat()
    return {'path': str(worktree), 'device': info.st_dev, 'inode': info.st_ino}


def same_worktree(left, right):
    return (left['device'], left['inode']) == (right['device'], right['inode'])


def seed(args):
    # Protect both directions of the letter-to-worktree binding during setup.
    with (args.snapshot / 'seed.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        seed_worktree(args)


def seed_worktree(args):
    snap, seat = args.snapshot, args.worktree
    identity = worktree_identity(seat)
    coordinator = json.loads((snap / 'coordinator.json').read_text(encoding='utf-8'))
    if same_worktree(coordinator, identity):
        raise ValueError('cannot seed a seat in the coordinator worktree')
    for binding in snap.glob('[a-z].worktree'):
        saved = json.loads(binding.read_text(encoding='utf-8'))
        if binding.stem == args.letter:
            if not same_worktree(saved, identity):
                raise ValueError(f"seat {args.letter} belongs to another worktree: {saved['path']}")
        elif same_worktree(saved, identity):
            raise ValueError(f'worktree already belongs to seat {binding.stem}: {seat}')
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
    # A seat fixed by hand after a failed copy already holds the scope, so it is checked as it is.
    staged = git(seat, 'ls-files', '-s', '-z', '--', *paths)
    if staged != expected:
        manifest = snap / 'untracked'
        untracked = manifest.read_bytes()
        copied_names = set(names(untracked))
        have, want = entries(staged), entries(expected)
        # A previous attempt may already have applied the tracked patch before
        # it failed copying or staging the untracked files.
        tracked_paths = (have.keys() | want.keys()) - copied_names
        # A staged deletion may also be present as a new, untracked file on disk.
        # Remove the HEAD version with the patch before copying its replacement.
        overlap = have.keys() & copied_names
        if overlap:
            additions = git(seat, 'diff', '--cached', '--no-renames', '--diff-filter=A',
                            '--name-only', '-z', 'HEAD', '--', *paths)
            tracked_paths.update(overlap - set(names(additions)))
        if any(have.get(path) != want.get(path) for path in tracked_paths):
            try:
                git(seat, 'apply', *SEED_APPLY, snap / 'tracked.patch')
            except ValueError as error:
                renames = case_renames(seat, paths, expected)
                if not renames:
                    raise
                old, new = (os.fsdecode(path) for path in renames[0])
                raise ValueError(f'{error}: {old} -> {new} changes only letter case, '
                                 'which a case-insensitive file system cannot apply') from None
        copy_untracked(snap / 'files', seat, untracked, keep_existing=True)
        add_untracked(seat, manifest)
        staged = git(seat, 'ls-files', '-s', '-z', '--', *paths)
        if staged != expected:
            have, want = entries(staged), entries(expected)
            differ = sorted(path for path in have.keys() | want.keys() if have.get(path) != want.get(path))
            raise ValueError(listed('staged seat files differ from the snapshot', differ))
    # Verify and Phase E compare with the tree saved here, so outside the paths it must be HEAD's.
    # --no-renames keeps a staged deletion outside the paths from passing as a rename into them.
    listing = ('diff', '--cached', '--no-ext-diff', '--no-color', '--no-renames', '--ignore-submodules=dirty',
               '--name-only', '-z', 'HEAD')
    outside = sorted(set(names(git(seat, *listing))) - set(names(git(seat, *listing, '--', *paths))))
    if outside:
        raise ValueError(listed('staged seat changes are outside the snapshot paths', outside))
    # Verify stages the whole worktree with add -A and reports what differs from this tree as the
    # worker's change, so the seat may hold no edit or untracked file the snapshot lacks, anywhere.
    with tempfile.TemporaryDirectory(dir=snap) as directory:
        index = Path(directory) / 'index'
        copy_index(seat, index)
        unstaged = git(seat, 'diff', '--no-ext-diff', '--no-color', '--ignore-submodules=dirty',
                       '--name-only', '-z', index=index)
    if unstaged:
        raise ValueError(listed('seat files differ from what is staged', names(unstaged)))
    untracked = git(seat, 'ls-files', '--others', '--exclude-standard', '-z')
    if untracked:
        raise ValueError(listed('untracked seat files are not in the snapshot', names(untracked)))
    starting_tree = git(seat, 'write-tree')
    with tempfile.TemporaryDirectory(dir=snap) as directory:
        binding = Path(directory) / 'binding'
        binding.write_text(json.dumps(identity), encoding='utf-8')
        binding.replace(snap / f'{args.letter}.worktree')
    with tree.open('xb') as marker:
        marker.write(starting_tree)


def check_seat_worktree(snap, letter, seat):
    binding = snap / f'{letter}.worktree'
    if not binding.is_file():
        raise ValueError(f'seat {letter} has no recorded worktree; create a fresh snapshot and seed the seat again')
    saved = json.loads(binding.read_text(encoding='utf-8'))
    if not same_worktree(saved, worktree_identity(seat)):
        raise ValueError(f"seat {letter} belongs to another worktree: {saved['path']}")


def seeded_tree(snap, letter, seat):
    tree = snap / f'{letter}.tree'
    if not tree.is_file():
        raise ValueError(f'run seed successfully first: {tree}')
    check_seat_worktree(snap, letter, seat)
    return line(tree.read_bytes())


def verified_index(snap, letter, directory):
    published = snap / f'{letter}.index'
    pinned = Path(directory) / 'verified.index'
    # changed publishes by replacement. Pin one complete revision for every Git read.
    try:
        os.link(published, pinned)
    except FileNotFoundError:
        raise ValueError(f'run changed successfully first: {published}') from None
    return pinned


def changed(args):
    snap, seat = args.snapshot, args.worktree
    base = seeded_tree(snap, args.letter, seat)
    if args.diff:
        with tempfile.TemporaryDirectory(dir=snap) as directory:
            index = verified_index(snap, args.letter, directory)
            git(seat, 'diff', '--cached', *PATCH_OPTIONS, base, index=index, stdout=None)
        return
    with (snap / f'{args.letter}.changed.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        publish_comparison(snap, seat, args.letter, base)


def publish_comparison(snap, seat, letter, base):
    index = snap / f'{letter}.index'
    # Publish only a complete comparison. A failed retry must invalidate earlier evidence.
    try:
        index.unlink()
    except FileNotFoundError:
        pass
    with tempfile.TemporaryDirectory(dir=snap) as directory:
        staging = Path(directory) / 'index'
        copy_index(seat, staging)
        git(seat, 'add', '-A', index=staging)
        stage_tracked(seat, staging, [])
        git(seat, 'diff', '--cached', '--no-color', '--ignore-submodules=dirty', '--name-status',
            base, index=staging, stdout=None)
        found = subprocess.run(['find', str(seat), '-path', str(seat / '.git'), '-prune', '-o',
                                '-newer', str(snap / f'{letter}.tree'), '-type', 'f', '-print'])
        if found.returncode:
            raise ValueError(f'find failed with exit status {found.returncode}')
        staging.replace(index)


def patch(args):
    snap, seat = args.snapshot, args.worktree
    base = seeded_tree(snap, args.letter, seat)
    coordinator = repo_root(Path.cwd())
    binding = snap / 'coordinator.json'
    if not binding.is_file():
        raise ValueError('snapshot has no coordinator binding; create a fresh snapshot and seed the seats again')
    if not same_worktree(json.loads(binding.read_text(encoding='utf-8')), worktree_identity(coordinator)):
        raise ValueError('run patch from the coordinator worktree that created the snapshot')
    with tempfile.TemporaryDirectory(dir=snap) as directory:
        index = verified_index(snap, args.letter, directory)
        candidate = git(seat, 'write-tree', index=index)
        if line(candidate) == base:
            return
        raw = git(seat, 'diff', '--cached', '--no-color', '--ignore-submodules=dirty',
                  '--raw', base, index=index)
        for entry in raw.splitlines():
            if b'160000' in entry.partition(b'\t')[0].lstrip(b':').split()[:2]:
                sys.stdout.buffer.write(entry + b'\n')
                raise ValueError('cannot apply a changed submodule to the coordinator checkout')
        patch_file = Path(directory) / 'candidate.patch'
        with patch_file.open('wb') as output:
            git(seat, 'diff', '--cached', *PATCH_OPTIONS, base, index=index, stdout=output)
        scratch = Path(directory) / 'index'
        git(seat, 'read-tree', base, index=scratch)
        git(seat, 'apply', '--cached', *PATCH_APPLY, patch_file, index=scratch)
        if git(seat, 'write-tree', index=scratch) != candidate:
            raise ValueError('patch does not reproduce the verified candidate tree')
        git(coordinator, 'apply', *PATCH_APPLY, patch_file)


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
    try:
        if hasattr(args, 'worktree'):
            args.worktree = repo_root(args.worktree.resolve())
        args.run(args)
    except (OSError, ValueError) as error:
        parser.exit(1, f'{args.command}: {error}\n')


if __name__ == '__main__':
    main()
