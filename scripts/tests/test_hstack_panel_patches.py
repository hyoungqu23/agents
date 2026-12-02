"""Exercise the two patch-producing Git diff commands in the Orca adapter."""
import itertools
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


def patch_commands():
    """The options of the snapshot's and Phase E's diff, each with those of the apply that takes its patch."""
    text = (Path(__file__).resolve().parents[2] / 'plugins/hstack/docs/harness/orca.md').read_text()
    seat_apply = re.search(r'git -C <worktree> apply ([^\n<]*)<snapshot>/tracked\.patch', text).group(1).split()
    base_apply = re.search(r'git -C "\$\(git rev-parse --show-toplevel\)" apply ([^\n<]*)<snapshot>/base\.patch',
                           text).group(1).split()
    return [(options, base_apply if '--cached' in options.split() else seat_apply)
            for options in re.findall(r'\bdiff ([^\n`"]*?--binary) "\$\(cat <snapshot>/', text)]


class PanelPatchTests(unittest.TestCase):
    def test_nested_path_survives_snapshot_and_candidate_patches(self):
        commands = patch_commands()
        self.assertEqual(len(commands), 2)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            git_env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}

            def git(*args, data=None):
                return subprocess.run(['git', '-C', directory, *args], check=True,
                                      env=git_env, input=data, capture_output=True).stdout

            git('init', '-q')
            path = root / 'dir' / 'file'
            path.parent.mkdir()
            path.write_text('base\n')
            git('add', '.')
            tree = git('write-tree').decode().strip()
            for no_prefix in ('true', 'false'):
                git('config', 'diff.noprefix', no_prefix)
                for options, apply_options in commands:
                    with self.subTest(no_prefix=no_prefix, options=options):
                        path.write_text('edited\n')
                        if '--cached' in options.split():
                            git('add', '.')
                        patch = git('diff', *options.split(), tree, '--', '.')
                        git('read-tree', '--reset', '-u', tree)
                        git('checkout-index', '--force', '--all')
                        git('apply', *apply_options, '-', data=patch)
                        self.assertEqual(path.read_text(), 'edited\n')
                        git('read-tree', '--reset', '-u', tree)

    def test_patches_keep_every_change_under_user_diff_settings(self):
        """A user's own diff settings turned these patches into text that apply skips without an error."""
        commands = patch_commands()
        self.assertEqual(len(commands), 2)
        git_env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tool = root / 'summary-tool'
            tool.write_text('#!/bin/sh\necho "summary of $1"\n')
            tool.chmod(0o755)
            settings = {'color.ui': 'always', 'diff.external': str(tool), 'diff.notebook.command': str(tool),
                        'diff.upper.textconv': 'sed s/^/converted:/', 'diff.submodule': 'log',
                        'diff.ignoreSubmodules': 'all', 'diff.context': '0'}
            for number, ((name, value), (options, apply_options)) in enumerate(
                    itertools.product(settings.items(), commands)):
                with self.subTest(setting=name, options=options):
                    repo = root / str(number)

                    def git(*args, data=None):
                        return subprocess.run(['git', '-C', str(repo), *args], check=True,
                                              env=git_env, input=data, capture_output=True).stdout

                    repo.mkdir()
                    git('init', '-q')
                    # Commit ids as long as this repository's hash, which a user's init.defaultObjectFormat sets.
                    width = len(git('hash-object', '--stdin', data=b'').strip())
                    old_commit, new_commit = '1' * width, '2' * width
                    (repo / '.gitattributes').write_text('*.ipynb diff=notebook\n*.conv diff=upper\n')
                    for file in ('a.txt', 'nb.ipynb', 'data.conv'):
                        (repo / file).write_text('base\n')
                    (repo / 'lines.txt').write_text('1\n2\n3\n')
                    # An empty folder at a gitlink stands for a submodule that is not checked out.
                    (repo / 'sub').mkdir()
                    git('add', '.gitattributes', 'a.txt', 'nb.ipynb', 'data.conv', 'lines.txt')
                    git('update-index', '--add', '--cacheinfo', f'160000,{old_commit},sub')
                    tree = git('write-tree').decode().strip()
                    git('config', name, value)
                    edited = {file: f'edited {file}\n' for file in ('a.txt', 'nb.ipynb', 'data.conv', 'added.conv')}
                    edited['lines.txt'] = '1\n2\ninserted\n3\n'
                    for file, text in edited.items():
                        (repo / file).write_text(text)
                    git('add', 'added.conv')
                    git('update-index', '--cacheinfo', f'160000,{new_commit},sub')
                    if '--cached' in options.split():
                        git('add', *edited)
                    patch = git('diff', *options.split(), tree, '--', '.')
                    git('read-tree', '--reset', '-u', tree)
                    git('checkout-index', '--force', '--all')
                    git('apply', *apply_options, '-', data=patch)
                    self.assertEqual({file: (repo / file).read_text() for file in edited}, edited)
                    # Only the seat copy applies with --index. Phase E stops on a moved submodule before
                    # its apply, which would skip it in a checkout.
                    if '--index' in apply_options:
                        self.assertEqual(git('rev-parse', ':sub').decode().strip(), new_commit)

    def test_caller_index_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            caller = Path(directory)
            clean_env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
            subprocess.run(['git', 'init', '-q', directory], env=clean_env, check=True)
            (caller / 'pending').write_text('pending\n')
            subprocess.run(['git', '-C', directory, 'add', 'pending'], env=clean_env, check=True)
            index = caller / '.git/index'
            before = index.read_bytes()
            env = dict(clean_env, GIT_INDEX_FILE=str(index), GIT_DIR=str(caller / '.git'),
                       GIT_WORK_TREE=directory)
            subprocess.run([sys.executable, '-B', '-m', 'unittest',
                            'test_hstack_panel_patches.PanelPatchTests.test_nested_path_survives_snapshot_and_candidate_patches'],
                           cwd=Path(__file__).parent, env=env, check=True, capture_output=True)
            self.assertEqual(index.read_bytes(), before)
            self.assertEqual((caller / 'pending').read_text(), 'pending\n')
