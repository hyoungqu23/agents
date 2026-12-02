"""Exercise the documented panel CLI and the adapter skill-link command."""
import itertools
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ADAPTER = Path(__file__).resolve().parents[2] / 'plugins/hstack/docs/harness/orca.md'
PANEL = ADAPTER.parents[2] / 'scripts/hstack_panel.py'
PLACEHOLDER = re.compile(r'<[^<>\n]*>')
CHANGES_GIT_OR_LINKS = re.compile(r'\b(git|ln|rsync)\b')
# A scope whose files .gitattributes sends through the diff drivers in user_settings.
SCOPE_FILES = {'.gitattributes': '*.ipynb diff=notebook\n*.conv diff=upper\n', 'a.txt': 'base\n',
               'b.txt': 'base\n', 'keep.txt': 'kept\n', 'nb.ipynb': '{"cells": [1]}\n', 'data.conv': 'base\n',
               'lines.txt': '1\n2\n3\n', 'link.txt': 'plain\n'}


def shell_blocks(text):
    """Each ```sh block as (line of its opening fence, its commands without the block's indent)."""
    lines = text.splitlines()
    blocks = []
    for number, line in enumerate(lines):
        fence = re.fullmatch(r'( *)```sh', line)
        if fence:
            indent = fence.group(1)
            end = lines.index(indent + '```', number + 1)
            blocks.append((number + 1, '\n'.join(body[len(indent):] for body in lines[number + 1:end])))
    return blocks


def fill(commands, **values):
    for name, value in values.items():
        commands = commands.replace(f'<{name}>', str(value))
    return commands


def environment(config=os.devnull, path=None, variables=None):
    """A Git environment that reads only config as the user's own settings, with path first on PATH."""
    env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    env.update(GIT_CONFIG_GLOBAL=str(config), GIT_CONFIG_NOSYSTEM='1',
               GIT_AUTHOR_NAME='hstack', GIT_AUTHOR_EMAIL='hstack@example.com',
               GIT_COMMITTER_NAME='hstack', GIT_COMMITTER_EMAIL='hstack@example.com')
    if path:
        env['PATH'] = f'{path}{os.pathsep}{env["PATH"]}'
    env.update(variables or {})
    return env


def sh(commands, cwd, **settings):
    return subprocess.run(['sh', '-c', commands], cwd=cwd, env=environment(**settings),
                          capture_output=True, text=True)


def git(cwd, *args):
    return subprocess.run(['git', '-C', str(cwd), *args], env=environment(), check=True,
                          capture_output=True, text=True).stdout


def user_settings(run_dir):
    """Settings from a user's own Git configuration that made a patch drop or change files."""
    tool = run_dir / 'summary-tool'
    tool.write_text('#!/bin/sh\necho "summary of $1"\n')
    tool.chmod(0o755)
    return {
        'color.ui=always': '[color]\n\tui = always\n',
        'diff.external': f'[diff]\n\texternal = {tool}\n',
        'diff driver command': f'[diff "notebook"]\n\tcommand = {tool}\n',
        'diff driver textconv': '[diff "upper"]\n\ttextconv = sed s/^/converted:/\n',
        'apply.whitespace=fix': '[apply]\n\twhitespace = fix\n',
        'diff.context=0': '[diff]\n\tcontext = 0\n',
    }


def git_that_drops(run_dir, path):
    """A git first on PATH whose patches leave out path, as a setting the adapter does not pin could."""
    shim = run_dir / 'shim'
    shim.mkdir()
    real = shutil.which('git')
    (shim / 'git').write_text(
        '#!/bin/sh\n'
        'case " $* " in\n'
        f'*" --binary "*) "{real}" "$@" | awk \'/^diff --git /{{drop = index($0, "{path}") > 0}} !drop\' ;;\n'
        f'*) exec "{real}" "$@" ;;\n'
        'esac\n')
    (shim / 'git').chmod(0o755)
    return shim


def git_that_fails(run_dir, words):
    """A git first on PATH that fails when its arguments hold words, as an interrupted or broken git could."""
    shim = run_dir / 'shim'
    shim.mkdir()
    real = shutil.which('git')
    (shim / 'git').write_text(
        '#!/bin/sh\n'
        f'case " $* " in *"{words}"*) echo "git: failing on purpose" >&2; exit 1 ;; esac\n'
        f'exec "{real}" "$@"\n')
    (shim / 'git').chmod(0o755)
    return shim


def broken_patch(run_dir, how):
    """Settings under which a patch comes out wrong with every pinned option in place."""
    if how == 'loses b.txt':
        return {'path': git_that_drops(run_dir, 'b.txt')}
    # GIT_DIFF_OPTS overrides --unified, and apply puts a line added without context at the end of its file.
    return {'variables': {'GIT_DIFF_OPTS': '--unified=0'}}


def files_in(tree):
    """Every file and symbolic link under tree but .git, by its path from tree, with its bytes or target."""
    return {str(path.relative_to(tree)): os.readlink(path) if path.is_symlink() else path.read_bytes()
            for path in sorted(tree.rglob('*'))
            if (path.is_symlink() or path.is_file()) and path.relative_to(tree).parts[0] != '.git'}


def edit_in_the_index_second(worktree, text):
    """Write a.txt, keeping its size, as if in the same second as its index entry and the index."""
    # Git tells such an edit from an unchanged file only because its time is not older than the
    # index's. Put the file, its index entry and the index in one past second, and leave ctime
    # out, as when a file is written right after a git command rewrote the index.
    index = Path(git(worktree, 'rev-parse', '--path-format=absolute', '--git-path', 'index').strip())
    then = time.time() - 100
    os.utime(worktree / 'a.txt', (then, then))
    git(worktree, 'update-index', '--refresh')
    os.utime(index, (then, then))
    (worktree / 'a.txt').write_text(text)
    os.utime(worktree / 'a.txt', (then, then))


def sparse_checkout(worktree, mode):
    """Leave omit/ off the disk in worktree, by patterns or by cone, with or without a sparse index."""
    if mode == 'patterns':
        git(worktree, 'sparse-checkout', 'set', '--no-cone', '/keep/')
    else:
        git(worktree, 'sparse-checkout', 'set', '--cone', *(['--sparse-index'] if mode == 'sparse index' else []), 'keep')


def link_problems(command, project):
    """What goes wrong when command links .agents/skills/<path> into .claude/skills/<path>."""
    problems = []
    for path in ('verify-app', 'sam/sam-mode'):
        source = project / '.agents/skills' / path
        source.mkdir(parents=True)
        (source / 'SKILL.md').write_text(path)
        first, again = (sh(fill(command, path=path), project) for _ in range(2))
        link = project / '.claude/skills' / path
        if first.returncode or not link.is_symlink() or not (link / 'SKILL.md').is_file():
            problems.append(f'{path}: the first run left no working link. {first.stderr.strip()}')
        elif again.returncode or [entry.name for entry in source.iterdir()] != ['SKILL.md']:
            problems.append(f'{path}: running it again failed or wrote into the skill folder')
    taken = project / '.claude/skills/kept'
    taken.mkdir(parents=True)
    (project / '.agents/skills/kept').mkdir(parents=True)
    result = sh(fill(command, path='kept'), project)
    if result.returncode == 0 or any(taken.iterdir()):
        problems.append('kept: it went on over a folder that is not the link')
    return problems


def panel(command, cwd, snapshot, seat=None, *, paths=(), base_branch=None, **settings):
    args = [sys.executable, str(PANEL), command]
    if seat is not None:
        args.extend(['a', '--worktree', str(seat)])
    args.extend(['--snapshot', str(snapshot)])
    if base_branch:
        args.extend(['--base-branch', base_branch])
    if paths:
        args.extend(['--', *paths])
    return subprocess.run(args, cwd=cwd, env=environment(**settings), capture_output=True, text=True)


def freeze_scope(test, cwd, run_dir, paths='.', **settings):
    snapshot = run_dir / 'run scope'
    result = panel('snapshot', cwd, snapshot, paths=[paths], **settings)
    test.assertEqual(result.returncode, 0, result.stderr)
    return snapshot


def copy_into_seat(top, snapshot, run_dir, **settings):
    seat = run_dir / 'seat a'
    git(top, 'worktree', 'add', '-q', '--detach', str(seat), (snapshot / 'head').read_text().strip())
    return seat, panel('seed', top, snapshot, seat, **settings)


def seat_from_scope(test, top, cwd, run_dir, paths='.', **settings):
    """Freeze the scope from cwd as Panels' Worktrees says, and copy it into seat a."""
    snapshot = freeze_scope(test, cwd, run_dir, paths, **settings)
    seat, result = copy_into_seat(top, snapshot, run_dir, **settings)
    test.assertEqual(result.returncode, 0, result.stderr)
    return snapshot, seat


def new_repo(run_dir, files, forced=()):
    top = run_dir / 'repo'
    for name, text in files.items():
        (top / name).parent.mkdir(parents=True, exist_ok=True)
        (top / name).write_text(text)
    git(top, 'init', '-q')
    git(top, 'add', *files.keys() - set(forced))
    if forced:
        git(top, 'add', '-f', *forced)
    git(top, 'commit', '-q', '-m', 'base')
    return top


def edit_scope(top):
    """Change plain, notebook and converted files, insert a line, turn a file into a link, add files."""
    (top / 'a.txt').write_text('edited\n')
    (top / 'lines.txt').write_text('1\n2\ninserted\n3\n')
    (top / 'link.txt').unlink()
    (top / 'link.txt').symlink_to('a.txt')
    (top / 'b.txt').write_text('edited, with a trailing space \n')
    (top / 'nb.ipynb').write_text('{"cells": [1, 2]}\n')
    (top / 'data.conv').write_text('edited\n')
    (top / 'added.conv').write_text('added\n')
    git(top, 'add', 'added.conv')
    (top / 'untracked.txt').write_text('untracked\n')


def edit_as_candidate(seat):
    """Change, add, delete, rename and link files in the seat as a candidate would, without staging."""
    (seat / 'b.txt').write_text('candidate, with a trailing space \n')
    (seat / 'lines.txt').write_text('1\n2\ncandidate\n3\n')
    (seat / 'link.txt').unlink()
    (seat / 'link.txt').symlink_to('b.txt')
    (seat / 'nb.ipynb').write_text('{"cells": [3]}\n')
    (seat / 'data.conv').write_text('candidate\n')
    (seat / 'new.conv').write_text('new\n')
    (seat / 'a.txt').unlink()
    (seat / 'keep.txt').rename(seat / 'moved.txt')


class PanelCommandTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.run_dir = Path(directory.name).resolve()

    def test_adapter_commands(self):
        blocks = [command for _, command in shell_blocks(ADAPTER.read_text())]
        links = [block for block in blocks if 'ln -s' in block]
        self.assertEqual(len(links), 1)
        self.assertEqual(link_problems(links[0], self.run_dir), [])
        git_blocks = [block for block in blocks if CHANGES_GIT_OR_LINKS.search(PLACEHOLDER.sub('', block))]
        self.assertEqual(git_blocks, links)
        calls = [block for block in blocks if 'hstack_panel.py' in block]
        self.assertEqual([block.split()[2] for block in calls], ['snapshot', 'seed', 'changed', 'patch'])
        self.assertTrue(all(len(block.splitlines()) == 1 for block in calls))

    def test_documented_commands_with_spaces(self):
        top = new_repo(self.run_dir / 'project with spaces',
                       {'scope dir/old name': 'old', 'outside': 'keep', '.gitignore': '*.ignored'})
        first = git(top, 'rev-parse', 'HEAD')
        git(top, 'commit', '-q', '--allow-empty', '-m', 'new head')
        scope = top / 'scope dir'
        (scope / 'old name').unlink()
        (scope / 'new name').write_text('untracked')
        (scope / 'forced.ignored').write_text('forced')
        git(top, 'add', '-f', 'scope dir/forced.ignored')
        (top / 'outside').write_text('local change')
        snap = self.run_dir / 'saved scope'
        seat = self.run_dir / 'seat a'
        blocks = {body.split()[2]: body for _, body in shell_blocks(ADAPTER.read_text()) if 'hstack_panel.py' in body}

        def documented(name, **extra):
            command = fill(blocks[name], hstack=PANEL.parents[1], snapshot=snap,
                           worktree=seat, letter='a', path='scope dir')
            if name == 'snapshot':
                command = command.replace(' -- ', ' --base-branch HEAD^ -- ')
            result = sh(command, scope, **extra)
            self.assertEqual(result.returncode, 0, result.stderr)

        documented('snapshot')
        self.assertEqual((snap / 'base').read_text(), first)
        git(top, 'worktree', 'add', '-q', '--detach', str(seat), (snap / 'head').read_text().strip())
        documented('seed')
        self.assertEqual(files_in(seat / 'scope dir'), files_in(scope))
        self.assertEqual((seat / 'outside').read_text(), 'keep')
        (seat / 'scope dir/new name').write_text('candidate')
        documented('changed')
        diff = subprocess.check_output([sys.executable, str(PANEL), 'changed', 'a', '--snapshot', str(snap),
                                        '--worktree', str(seat), '--diff'], env=environment())
        self.assertIn(b'+candidate', diff)
        documented('patch')
        self.assertEqual((scope / 'new name').read_text(), 'candidate')
        self.assertEqual((top / 'outside').read_text(), 'local change')

    def test_scope_copy(self):
        top = new_repo(self.run_dir, {'dir/file': 'base\n'})
        (top / 'dir/file').write_text('edited\n')
        (top / 'dir/new.txt').write_text('new\n')
        _, seat = seat_from_scope(self, top, top / 'dir', self.run_dir)
        self.assertEqual(git(seat, 'diff', '--cached', '--name-status', 'HEAD').splitlines(),
                         ['M\tdir/file', 'A\tdir/new.txt'])
        self.assertEqual((seat / 'dir/file').read_text(), 'edited\n')

    def test_scope_copy_under_user_settings(self):
        for name, setting in user_settings(self.run_dir).items():
            with self.subTest(setting=name), tempfile.TemporaryDirectory() as temp:
                run_dir = Path(temp).resolve()
                config = run_dir / 'gitconfig'
                config.write_text(setting)
                top = new_repo(run_dir, SCOPE_FILES)
                edit_scope(top)
                _, seat = seat_from_scope(self, top, top, run_dir, config=config)
                self.assertEqual(files_in(seat), files_in(top))
                self.assertEqual(git(seat, 'diff', '--name-only'), '', 'the seat left changes unstaged')

    def test_untracked_only_scope(self):
        top = new_repo(self.run_dir, {'a.txt': 'base\n'})
        (top / 'new.txt').write_text('new\n')
        snapshot, seat = seat_from_scope(self, top, top, self.run_dir)
        self.assertEqual((snapshot / 'tracked.patch').read_text(), '')
        self.assertEqual(git(seat, 'diff', '--cached', '--name-status', 'HEAD').splitlines(), ['A\tnew.txt'])

    def test_broken_patch_stops_the_seat(self):
        for how in ('loses b.txt', 'has no context'):
            with self.subTest(patch=how), tempfile.TemporaryDirectory() as temp:
                run_dir = Path(temp).resolve()
                top = new_repo(run_dir, SCOPE_FILES)
                edit_scope(top)
                snapshot = freeze_scope(self, top, run_dir, **broken_patch(run_dir, how))
                _, result = copy_into_seat(top, snapshot, run_dir)
                self.assertNotEqual(result.returncode, 0, f'the seat copy passed a patch that {how}')
                self.assertFalse((snapshot / 'a.tree').exists(), 'the seat copy went on after the check failed')

    def test_attributes_outside_paths(self):
        """A .gitattributes change outside <paths> changes how Git shows a file, not what the seat gets."""
        top = new_repo(self.run_dir, {'.gitattributes': '', 'dir/file': 'base\n'})
        (top / 'dir/file').write_text('edited\n')
        (top / '.gitattributes').write_text('dir/file -diff\n')
        _, seat = seat_from_scope(self, top, top, self.run_dir, paths='dir')
        self.assertEqual((seat / 'dir/file').read_text(), 'edited\n')
        self.assertEqual((seat / '.gitattributes').read_text(), '')

    def test_submodule_commit(self):
        """A submodule's new commit reaches the seat, even one .gitmodules tells git add to ignore,
        and its uncommitted work does not fail the check."""
        config = self.run_dir / 'gitconfig'
        config.write_text('[diff]\n\tsubmodule = log\n\tignoreSubmodules = all\n')
        for new_commit in (True, False):
            with self.subTest(new_commit=new_commit), tempfile.TemporaryDirectory() as temp:
                run_dir = Path(temp).resolve()
                top = new_repo(run_dir, {'a.txt': 'base\n'})
                sub = top / 'sub'
                sub.mkdir()
                (sub / 'x').write_text('1\n')
                git(sub, 'init', '-q')
                git(sub, 'add', 'x')
                git(sub, 'commit', '-q', '-m', 'one')
                git(top, 'add', 'sub')
                (top / '.gitmodules').write_text('[submodule "sub"]\n\tpath = sub\n\tignore = all\n')
                git(top, 'add', '.gitmodules')
                git(top, 'commit', '-q', '-m', 'add sub')
                (top / 'a.txt').write_text('edited\n')
                if new_commit:
                    (sub / 'x').write_text('2\n')
                    git(sub, 'commit', '-q', '-am', 'two')
                (sub / 'x').write_text('uncommitted\n')
                _, seat = seat_from_scope(self, top, top, run_dir, config=config)
                self.assertEqual(git(seat, 'rev-parse', ':sub'), git(sub, 'rev-parse', 'HEAD'),
                                 "the seat did not get the submodule's commit")

    def test_worker_changes(self):
        top = new_repo(self.run_dir, {'.gitignore': '*.env\n', 'a.txt': 'base\n', 'gone.txt': 'gone\n',
                                      'local.env': 'tracked though ignored\n'}, forced=['local.env'])
        snapshot, seat = seat_from_scope(self, top, top, self.run_dir)
        # find -newer uses a strict comparison on filesystems with coarse timestamps, so a file the
        # worker writes in the same second as the copy would be missed. Move the copy back in time
        # instead, the seat's files before the saved tree, so an untouched file must stay unlisted.
        copied = time.time() - 100
        for path in seat.rglob('*'):
            os.utime(path, (copied - 100, copied - 100))
        os.utime(snapshot / 'a.tree', (copied, copied))
        (seat / 'a.txt').write_text('worker\n')
        (seat / 'gone.txt').unlink()
        (seat / 'new.txt').write_text('new\n')
        (seat / 'forced.env').write_text('forced\n')
        git(seat, 'add', '-f', 'forced.env')
        index = Path(git(seat, 'rev-parse', '--path-format=absolute', '--git-path', 'index').strip())
        before = index.read_bytes()
        ignored = seat / 'worker.env'
        ignored.write_text('worker-only setting\n')
        result = panel('changed', top, snapshot, seat)
        self.assertEqual(result.returncode, 0, result.stderr)
        listed = result.stdout.splitlines()
        self.assertIn(str(ignored), listed)
        problems = [f'It missed {entry!r}.' for entry in ('M\ta.txt', 'D\tgone.txt', 'A\tnew.txt')
                    if entry not in listed]
        if index.read_bytes() != before:
            problems.append("It changed the seat worktree's own index. "
                            'Compare through a separate index in GIT_INDEX_FILE.')
        if 'A\tforced.env' not in listed:
            problems.append('It missed forced.env, which the worker added with git add -f. '
                            "Start the separate index as a copy of the worktree's index.")
        if 'D\tlocal.env' in listed:
            problems.append('It listed local.env, a tracked file that .gitignore matches, as deleted. '
                            "Start the separate index from the worktree's index, not an empty one.")
        untouched = [name for name in ('.gitignore', 'local.env') if str(seat / name) in listed]
        if untouched:
            problems.append(f'It listed {untouched}, which nobody wrote after the copy. '
                            'List only files newer than <snapshot>/<letter>.tree.')
        self.assertEqual(problems, [], result.stdout + result.stderr)

    def test_edit_in_the_index_second(self):
        """A same-size edit made in the second an index was written still counts, in your checkout
        when the scope is frozen and in a seat when its changes are listed."""
        config = self.run_dir / 'gitconfig'
        config.write_text('[core]\n\ttrustctime = false\n')
        top = new_repo(self.run_dir, {'a.txt': 'one\n'})
        edit_in_the_index_second(top, 'two\n')
        snapshot, seat = seat_from_scope(self, top, top, self.run_dir, config=config)
        self.assertEqual((seat / 'a.txt').read_text(), 'two\n')
        edit_in_the_index_second(seat, 'six\n')
        result = panel('changed', top, snapshot, seat,
                    config=config)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('M\ta.txt', result.stdout.splitlines(),
                      "It missed a.txt. Copy the worktree's index with its time, as cp -p does.")

    def candidate(self, run_dir):
        """Freeze a scope, copy it into seat a, edit the seat as a candidate and list its changes."""
        top = new_repo(run_dir, SCOPE_FILES)
        (top / 'a.txt').write_text('scope\n')
        (top / 'untracked.txt').write_text('untracked\n')
        snapshot, seat = seat_from_scope(self, top, top, run_dir)
        edit_as_candidate(seat)
        result = panel('changed', top, snapshot, seat)
        self.assertEqual(result.returncode, 0, result.stderr)
        return top, snapshot, seat

    def test_candidate_patch_under_user_settings(self):
        for name, setting in user_settings(self.run_dir).items():
            with self.subTest(setting=name), tempfile.TemporaryDirectory() as temp:
                run_dir = Path(temp).resolve()
                config = run_dir / 'gitconfig'
                config.write_text(setting)
                top, snapshot, seat = self.candidate(run_dir)
                result = panel('patch', top, snapshot, seat, config=config)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(files_in(top), files_in(seat))

    def test_broken_patch_stops_phase_e(self):
        for how in ('loses b.txt', 'has no context'):
            with self.subTest(patch=how), tempfile.TemporaryDirectory() as temp:
                run_dir = Path(temp).resolve()
                top, snapshot, seat = self.candidate(run_dir)
                before = files_in(top)
                result = panel('patch', top, snapshot, seat, **broken_patch(run_dir, how))
                self.assertNotEqual(result.returncode, 0, f'Phase E applied a patch that {how}')
                self.assertEqual(files_in(top), before, 'Phase E changed the checkout before the check failed')

    def test_submodule_move_stops_phase_e(self):
        """A candidate's submodule move is listed, even one .gitmodules tells git add to ignore, and
        Phase E stops on it before it applies anything, since git apply skips a submodule in a checkout."""
        for ignore in ('', 'all'):
            with self.subTest(ignore=ignore), tempfile.TemporaryDirectory() as temp:
                run_dir = Path(temp).resolve()
                source = run_dir / 'source'
                source.mkdir()
                (source / 'x').write_text('1\n')
                git(source, 'init', '-q')
                git(source, 'add', 'x')
                git(source, 'commit', '-q', '-m', 'one')
                first = git(source, 'rev-parse', 'HEAD').strip()
                (source / 'x').write_text('2\n')
                git(source, 'commit', '-q', '-am', 'two')
                second = git(source, 'rev-parse', 'HEAD').strip()
                top = new_repo(run_dir, {'a.txt': 'base\n'})
                git(top, '-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', str(source), 'sub')
                git(top / 'sub', 'checkout', '-q', first)
                if ignore:
                    git(top, 'config', '-f', '.gitmodules', 'submodule.sub.ignore', ignore)
                git(top, 'add', 'sub', '.gitmodules')
                git(top, 'commit', '-q', '-m', 'add sub')
                snapshot, seat = seat_from_scope(self, top, top, run_dir)
                git(seat, '-c', 'protocol.file.allow=always', 'submodule', 'update', '-q', '--init')
                git(seat / 'sub', 'checkout', '-q', second)
                (seat / 'a.txt').write_text('candidate\n')
                result = panel('changed', top, snapshot, seat)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('M\tsub', result.stdout.splitlines(), 'The change list missed the submodule')
                before = files_in(top)
                result = panel('patch', top, snapshot, seat)
                self.assertNotEqual(result.returncode, 0, 'Phase E went on past a moved submodule')
                self.assertIn('\tsub', result.stdout, 'Phase E did not name the moved submodule')
                self.assertEqual(files_in(top), before, 'Phase E changed the checkout before it stopped')
                self.assertEqual(git(top / 'sub', 'rev-parse', 'HEAD').strip(), first)


    def test_sparse_checkouts(self):
        """A file a sparse checkout leaves off the disk is neither copied as deleted nor deleted by Phase E."""
        for side, mode in itertools.product(('yours', 'the seat'), ('patterns', 'cone', 'sparse index')):
            with self.subTest(sparse=side, mode=mode), tempfile.TemporaryDirectory() as temp:
                run_dir = Path(temp).resolve()
                top = new_repo(run_dir, {'keep/main': 'kept\n', 'omit/untouched': 'untouched\n', 'top.txt': 'top\n'})
                if side == 'yours':
                    sparse_checkout(top, mode)
                    (top / 'keep/main').write_text('yours\n')
                    _, seat = seat_from_scope(self, top, top, run_dir)
                    self.assertEqual((seat / 'keep/main').read_text(), 'yours\n')
                    continue
                snapshot, seat = seat_from_scope(self, top, top, run_dir)
                sparse_checkout(seat, mode)
                (seat / 'keep/main').write_text('candidate\n')
                result = panel('changed', top, snapshot, seat)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual([line for line in result.stdout.splitlines() if '\t' in line], ['M\tkeep/main'])
                result = panel('patch', top, snapshot, seat)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(files_in(top), {'keep/main': b'candidate\n', 'omit/untouched': b'untouched\n',
                                                 'top.txt': b'top\n'})

    def test_submodule_not_checked_out(self):
        """A seat's submodule is usually an empty folder; that is no change to list or to stop on."""
        source = self.run_dir / 'source'
        source.mkdir()
        (source / 'x').write_text('1\n')
        git(source, 'init', '-q')
        git(source, 'add', 'x')
        git(source, 'commit', '-q', '-m', 'one')
        top = new_repo(self.run_dir, {'a.txt': 'base\n'})
        git(top, '-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', str(source), 'sub')
        git(top, 'commit', '-q', '-m', 'add sub')
        snapshot, seat = seat_from_scope(self, top, top, self.run_dir)
        self.assertEqual(list((seat / 'sub').iterdir()), [])
        (seat / 'a.txt').write_text('candidate\n')
        result = panel('changed', top, snapshot, seat)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([line for line in result.stdout.splitlines() if '\t' in line], ['M\ta.txt'])
        result = panel('patch', top, snapshot, seat)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((top / 'a.txt').read_text(), 'candidate\n')


    def test_untracked_names_are_not_patterns(self):
        """An untracked file whose name looks like a pattern is staged by that name only."""
        top = new_repo(self.run_dir, {'.gitignore': 'draft1.txt\n', 'notes.md': 'notes\n'})
        (top / 'draft[12].txt').write_text('draft\n')
        (top / 'draft1.txt').write_text('ignored\n')
        (top / ':notes.md').write_text('colon\n')
        _, seat = seat_from_scope(self, top, top, self.run_dir)
        self.assertEqual(git(seat, 'diff', '--cached', '--name-only', 'HEAD').splitlines(),
                         [':notes.md', 'draft[12].txt'])

    def test_unreadable_change_stops_phase_e(self):
        """When Verify cannot stage the worker's change, it fails and leaves Phase E no index to apply."""
        top = new_repo(self.run_dir, {'a.txt': 'a\n', 'b.txt': 'b\n'})
        snapshot, seat = seat_from_scope(self, top, top, self.run_dir)
        (seat / 'a.txt').write_text('staged\n')
        git(seat, 'add', 'a.txt')
        (seat / 'b.txt').write_text('changed\n')
        # A repository without a commit, left behind as a repro, makes git add -A fail.
        (seat / 'repro').mkdir()
        git(seat / 'repro', 'init', '-q')
        result = panel('changed', top, snapshot, seat)
        self.assertNotEqual(result.returncode, 0, 'Verify hid the failure of git add -A')
        self.assertFalse((snapshot / 'a.index').exists(), 'Verify kept an index that misses b.txt')
        before = files_in(top)
        result = panel('patch', top, snapshot, seat)
        self.assertNotEqual(result.returncode, 0, 'Phase E ran without the index Verify writes')
        self.assertEqual(files_in(top), before, 'Phase E changed the checkout')

    def test_failing_git_stops_the_block(self):
        """A git command that fails on the left of a pipe would let its block go on without its output."""
        for name, words in (('snapshot', ' ls-files -z '), ('changed', ' ls-files -z '),
                            ('patch', ' --raw ')):
            with self.subTest(block=name), tempfile.TemporaryDirectory() as temp:
                run_dir = Path(temp).resolve()
                failing = git_that_fails(run_dir, words)
                if name == 'snapshot':
                    top = new_repo(run_dir, SCOPE_FILES)
                    edit_scope(top)
                    result = panel(name, top, run_dir / 'run scope', path=failing)
                    self.assertNotEqual(result.returncode, 0, f'the snapshot went on past a failing git{words}')
                    continue
                top, snapshot, seat = self.candidate(run_dir)
                before = files_in(top)
                result = panel(name, top, snapshot, seat, path=failing)
                self.assertNotEqual(result.returncode, 0, f'{name} went on past a failing git{words}')
                self.assertEqual(files_in(top), before)
                if name == 'changed':
                    self.assertFalse((snapshot / 'a.index').exists(), 'Verify kept a partial index')


if __name__ == '__main__':
    unittest.main()
