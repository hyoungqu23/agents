"""Exercise the two patch-producing Git diff commands in the Orca adapter."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class PanelPatchTests(unittest.TestCase):
    def test_nested_path_survives_snapshot_and_candidate_patches(self):
        adapter = Path(__file__).resolve().parents[2] / 'plugins/hstack/docs/harness/orca.md'
        commands = re.findall(r'\bdiff ([^\n`"]*?--binary) "\$\(cat <snapshot>/', adapter.read_text())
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
                for options in commands:
                    with self.subTest(no_prefix=no_prefix, options=options):
                        path.write_text('edited\n')
                        if '--cached' in options.split():
                            git('add', '.')
                        patch = git('diff', *options.split(), tree, '--', '.')
                        git('read-tree', '--reset', '-u', tree)
                        git('checkout-index', '--force', '--all')
                        git('apply', '--index', '-', data=patch)
                        self.assertEqual(path.read_text(), 'edited\n')
                        git('read-tree', '--reset', '-u', tree)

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
