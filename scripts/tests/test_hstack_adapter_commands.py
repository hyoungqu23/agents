"""Exercise the documented panel CLI and the adapter skill-link command."""
import itertools
import os
import re
import select
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ADAPTER = Path(__file__).resolve().parents[2] / 'plugins/hstack/docs/harness/orca.md'
CLAUDE_ADAPTER = ADAPTER.with_name('claude.md')
PANEL_ADAPTER = ADAPTER.with_name('orca-panels.md')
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


def case_insensitive(folder):
    """Whether the file system under folder treats names that differ only in case as one."""
    probe = folder / 'case-probe'
    probe.write_text('')
    try:
        return (folder / 'CASE-PROBE').exists()
    finally:
        probe.unlink()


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


class NativeAdapterTests(unittest.TestCase):
    def test_non_fork_and_budget_contract(self):
        claude = CLAUDE_ADAPTER.read_text()
        self.assertIn('non-fork `general-purpose`', claude)
        self.assertIn('Do not infer inherited effort from `/tasks`', claude)
        codex = ADAPTER.with_name('codex.md').read_text()
        self.assertIn('fork_turns: "none"', codex)
        self.assertIn('omit `model` and `reasoning_effort`', codex)
        setup = ADAPTER.read_text().split('## setup-pstack', 1)[1]
        self.assertIn('Keep omitted roles absent', setup)
        self.assertIn('It cannot limit inherited effort', setup)


class PanelCommandTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.run_dir = Path(directory.name).resolve()

    def test_adapter_commands(self):
        self.assertIn('(orca-panels.md)', ADAPTER.read_text())
        self.assertNotIn('hstack_panel.py snapshot', ADAPTER.read_text())
        blocks = [command for path in (CLAUDE_ADAPTER, ADAPTER, PANEL_ADAPTER)
                  for _, command in shell_blocks(path.read_text())]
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
        blocks = {body.split()[2]: body for _, body in shell_blocks(PANEL_ADAPTER.read_text()) if 'hstack_panel.py' in body}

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

    def test_an_untracked_file_saved_after_copy_does_not_change_the_snapshot(self):
        top = new_repo(self.run_dir, {'tracked': 'base\n', '.gitattributes': '*.txt text eol=lf\n'})
        note = top / 'draft note.txt'
        note.write_bytes(b'first\r\n')
        shim = self.run_dir / 'bin'
        shim.mkdir()
        wrapper = shim / 'git'
        wrapper.write_text('#!/bin/sh\n'
                           'case " $* " in *" add -f "*) echo second > "$LIVE_NOTE";; esac\n'
                           f'exec "{shutil.which("git")}" "$@"\n')
        wrapper.chmod(0o755)
        snapshot = freeze_scope(self, top, self.run_dir, path=shim, variables={'LIVE_NOTE': str(note)})
        self.assertEqual(note.read_bytes(), b'second\n')
        self.assertEqual((snapshot / 'files' / note.name).read_bytes(), b'first\r\n')
        seat, seeded = copy_into_seat(top, snapshot, self.run_dir)
        self.assertEqual(seeded.returncode, 0, seeded.stderr)
        self.assertEqual((seat / note.name).read_bytes(), b'first\r\n')
        self.assertEqual(git(seat, 'show', ':' + note.name), 'first\n')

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
        """A failing git command stops the step, which names the command instead of its arguments."""
        for name, words, command in (('snapshot', ' ls-files -z ', 'ls-files'), ('changed', ' ls-files -z ', 'ls-files'),
                                     ('patch', ' --raw ', 'diff')):
            with self.subTest(block=name), tempfile.TemporaryDirectory() as temp:
                run_dir = Path(temp).resolve()
                failing = git_that_fails(run_dir, words)
                if name == 'snapshot':
                    top = new_repo(run_dir, SCOPE_FILES)
                    edit_scope(top)
                    snapshot = run_dir / 'run scope'
                    result = panel(name, top, snapshot, path=failing)
                    self.assertNotEqual(result.returncode, 0, f'the snapshot went on past a failing git{words}')
                    self.assertFalse(snapshot.exists(), 'the failed snapshot left a folder a seat could read')
                else:
                    top, snapshot, seat = self.candidate(run_dir)
                    before = files_in(top)
                    result = panel(name, top, snapshot, seat, path=failing)
                    self.assertNotEqual(result.returncode, 0, f'{name} went on past a failing git{words}')
                    self.assertEqual(files_in(top), before)
                    if name == 'changed':
                        self.assertFalse((snapshot / 'a.index').exists(), 'Verify kept a partial index')
                self.assertEqual(result.stderr.splitlines()[-1],
                                 f'{name}: git {command} failed with exit status 1', result.stderr)

    def test_seed_runs_again_after_a_repair(self):
        """A seat fixed by hand after a failed copy is checked as it is, and recorded only when it matches."""
        top = new_repo(self.run_dir, SCOPE_FILES)
        edit_scope(top)
        snapshot = freeze_scope(self, top, self.run_dir, **broken_patch(self.run_dir, 'loses b.txt'))
        seat, result = copy_into_seat(top, snapshot, self.run_dir)
        self.assertNotEqual(result.returncode, 0, 'the seat copy passed a patch that loses b.txt')
        self.assertIn('differ from the snapshot: b.txt', result.stderr)
        result = panel('seed', top, snapshot, seat)
        self.assertNotEqual(result.returncode, 0, 'seed went on over a seat it could not copy into')
        shutil.copy2(top / 'b.txt', seat / 'b.txt')
        git(seat, 'add', 'b.txt')
        (seat / 'b.txt').write_text('not what is staged\n')
        result = panel('seed', top, snapshot, seat)
        self.assertNotEqual(result.returncode, 0, 'seed recorded a file that differs from what is staged')
        self.assertIn('differ from what is staged: b.txt', result.stderr)
        self.assertFalse((snapshot / 'a.tree').exists())
        shutil.copy2(top / 'b.txt', seat / 'b.txt')
        (seat / 'leftover.txt').write_text('a note from the repair\n')
        result = panel('seed', top, snapshot, seat)
        self.assertNotEqual(result.returncode, 0, 'seed recorded a file the repair left behind')
        self.assertIn('not in the snapshot: leftover.txt', result.stderr)
        self.assertFalse((snapshot / 'a.tree').exists())
        (seat / 'leftover.txt').unlink()
        result = panel('seed', top, snapshot, seat)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(files_in(seat), files_in(top))
        self.assertEqual((snapshot / 'a.tree').read_text(), git(seat, 'write-tree'))
        result = panel('changed', top, snapshot, seat)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([line for line in result.stdout.splitlines() if '\t' in line], [])

    def test_seed_refuses_files_the_snapshot_lacks(self):
        """Verify reports each file git add -A would stage as the worker's, so seed refuses a seat that already
        holds one and names it. Ignored files stay, as Verify skips them too."""
        for name, leave in (('dir/leftover.txt', 'untracked in the paths'), ('outside.txt', 'untracked outside the paths'),
                            ('other.txt', 'edited outside the paths')):
            with self.subTest(leave), tempfile.TemporaryDirectory() as temp:
                run_dir = Path(temp).resolve()
                top = new_repo(run_dir, {'.gitignore': '*.local\n', 'dir/a.txt': 'a\n', 'other.txt': 'other\n'})
                (top / 'dir/a.txt').write_text('scope\n')
                snapshot = freeze_scope(self, top, run_dir, 'dir')
                seat = run_dir / 'seat a'
                git(top, 'worktree', 'add', '-q', '--detach', str(seat), (snapshot / 'head').read_text().strip())
                (seat / 'setup.local').write_text('left by a setup step\n')
                (seat / name).write_text('left\n')
                result = panel('seed', top, snapshot, seat)
                self.assertNotEqual(result.returncode, 0, f'seed recorded a seat with a file {leave}')
                self.assertTrue(result.stderr.rstrip().endswith(f': {name}'), result.stderr)
                self.assertFalse((snapshot / 'a.tree').exists())
                if name == 'other.txt':
                    git(seat, 'checkout', '--', name)
                else:
                    (seat / name).unlink()
                result = panel('seed', top, snapshot, seat)
                self.assertEqual(result.returncode, 0, result.stderr)
                result = panel('changed', top, snapshot, seat)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual([line for line in result.stdout.splitlines() if '\t' in line], [])

    def test_seed_refuses_changes_staged_outside_the_paths(self):
        """The saved tree is what Verify and Phase E compare with, so a change staged outside the paths
        would be in it, unseen by both. seed refuses it, on the first copy and when run again."""
        cases = (('edited', 'other.txt', lambda seat: ((seat / 'other.txt').write_text('edited\n'), git(seat, 'add', 'other.txt'))),
                 ('deleted, as a rename into the paths would look', 'other.txt', lambda seat: git(seat, 'rm', '-q', 'other.txt')),
                 ('added', 'extra.txt', lambda seat: ((seat / 'extra.txt').write_text('extra\n'), git(seat, 'add', 'extra.txt'))))
        for how, name, stage in cases:
            with self.subTest(how), tempfile.TemporaryDirectory() as temp:
                run_dir = Path(temp).resolve()
                top = new_repo(run_dir, {'dir/a.txt': 'a\n', 'other.txt': 'other\n'})
                (top / 'dir/a.txt').write_text('scope\n')
                (top / 'dir/new.txt').write_text('other\n')
                snapshot = freeze_scope(self, top, run_dir, 'dir')
                seat = run_dir / 'seat a'
                git(top, 'worktree', 'add', '-q', '--detach', str(seat), (snapshot / 'head').read_text().strip())
                stage(seat)
                result = panel('seed', top, snapshot, seat)
                self.assertNotEqual(result.returncode, 0, f'seed saved a tree with a file {how} outside the paths')
                self.assertTrue(result.stderr.rstrip().endswith(f'outside the snapshot paths: {name}'), result.stderr)
                self.assertFalse((snapshot / 'a.tree').exists())
                git(seat, 'reset', '-q', 'HEAD', '--', name)
                if name == 'extra.txt':
                    (seat / name).unlink()
                else:
                    git(seat, 'checkout', '--', name)
                result = panel('seed', top, snapshot, seat)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(git(seat, 'diff', '--name-only', 'HEAD', (snapshot / 'a.tree').read_text().strip()),
                                 'dir/a.txt\ndir/new.txt\n')

    def test_seed_refuses_a_link_in_a_copy_destination_parent(self):
        top = new_repo(self.run_dir, {'tracked.txt': 'base\n'})
        (top / 'notes').mkdir()
        (top / 'notes/new.txt').write_text('note\n')
        snapshot = freeze_scope(self, top, self.run_dir)
        seat = self.run_dir / 'seat'
        git(top, 'worktree', 'add', '-q', '--detach', str(seat), 'HEAD')
        (seat / 'other').mkdir()
        (seat / 'notes').symlink_to('other', target_is_directory=True)
        result = panel('seed', top, snapshot, seat)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('notes/new.txt', result.stderr)
        self.assertEqual(list((seat / 'other').iterdir()), [])
        self.assertFalse((snapshot / 'a.tree').exists())

    def test_assume_unchanged_files_are_read_from_disk(self):
        top = new_repo(self.run_dir, {'notes.txt': 'original\n'})
        git(top, 'config', 'core.ignoreStat', 'true')
        coordinator = self.run_dir / 'coordinator'
        git(top, 'worktree', 'add', '-q', '--detach', str(coordinator), 'HEAD')
        (coordinator / 'notes.txt').write_text('before the review\n')
        snapshot = freeze_scope(self, coordinator, self.run_dir)
        seat, result = copy_into_seat(coordinator, snapshot, self.run_dir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((seat / 'notes.txt').read_text(), 'before the review\n')
        self.assertTrue(git(coordinator, 'ls-files', '-v').startswith('h '))

        git(seat, 'update-index', '--assume-unchanged', 'notes.txt')
        (seat / 'notes.txt').write_text('after the review\n')
        result = panel('changed', coordinator, snapshot, seat)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('M\tnotes.txt', result.stdout)
        self.assertTrue(git(seat, 'ls-files', '-v').startswith('h '))

        # A repaired seat with the right index but different bytes must still be refused.
        (snapshot / 'a.tree').unlink()
        result = panel('seed', coordinator, snapshot, seat)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('seat files differ from what is staged: notes.txt', result.stderr)
        self.assertFalse((snapshot / 'a.tree').exists())

    def test_mixed_scope_retries_after_the_tracked_patch_was_applied(self):
        top = new_repo(self.run_dir, {'a.txt': 'base\n'})
        (top / 'a.txt').write_text('tracked change\n')
        (top / 'notes.txt').write_text('untracked change\n')
        snapshot = freeze_scope(self, top, self.run_dir)
        seat, result = copy_into_seat(top, snapshot, self.run_dir, path=git_that_fails(self.run_dir, ' add -f '))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(git(seat, 'show', ':a.txt'), 'tracked change\n')
        self.assertFalse((snapshot / 'a.tree').exists())
        # A failed retry must preserve a file edited while the copy was being repaired.
        note = seat / 'notes.txt'
        note.write_text('local repair edit\n')
        retry = panel('seed', top, snapshot, seat)
        self.assertNotEqual(retry.returncode, 0)
        self.assertIn('notes.txt', retry.stderr)
        self.assertEqual(note.read_text(), 'local repair edit\n')
        self.assertFalse((snapshot / 'a.tree').exists())
        note.write_bytes((top / 'notes.txt').read_bytes())
        retry = panel('seed', top, snapshot, seat)
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(files_in(seat), files_in(top))
        self.assertEqual((snapshot / 'a.tree').read_text(), git(seat, 'write-tree'))

    def test_recreated_path_after_a_staged_deletion_reaches_the_seat(self):
        top = new_repo(self.run_dir, {'a.txt': 'original\n'})
        git(top, 'rm', 'a.txt')
        (top / 'a.txt').write_text('replacement\n')
        _, seat = seat_from_scope(self, top, top, self.run_dir)
        self.assertEqual(git(seat, 'show', ':a.txt'), 'replacement\n')
        self.assertEqual((seat / 'a.txt').read_text(), 'replacement\n')

    def test_a_letter_only_verifies_and_applies_its_own_worktree(self):
        top = new_repo(self.run_dir, {'a.txt': 'original\n'})
        snapshot, a = seat_from_scope(self, top, top, self.run_dir)
        b = self.run_dir / 'seat b'
        git(top, 'worktree', 'add', '-q', '--detach', str(b), 'HEAD')
        seeded = subprocess.run([sys.executable, str(PANEL), 'seed', 'b', '--snapshot', str(snapshot),
                                 '--worktree', str(b)], env=environment(), capture_output=True, text=True)
        self.assertEqual(seeded.returncode, 0, seeded.stderr)
        (a / 'a.txt').write_text('A\n')
        (b / 'a.txt').write_text('B\n')
        self.assertEqual(panel('changed', top, snapshot, a).returncode, 0)
        index = (snapshot / 'a.index').read_bytes()
        for operation in ('changed', 'patch'):
            wrong = panel(operation, top, snapshot, b)
            self.assertNotEqual(wrong.returncode, 0)
            self.assertEqual((snapshot / 'a.index').read_bytes(), index)
            self.assertEqual((top / 'a.txt').read_text(), 'original\n')
        self.assertEqual(panel('patch', top, snapshot, a).returncode, 0)
        self.assertEqual((top / 'a.txt').read_text(), 'A\n')
        # Reusing A's old path for B must not give B ownership of A's letter.
        index = (snapshot / 'a.index').read_bytes()
        git(top, 'worktree', 'move', str(a), str(self.run_dir / 'moved-a'))
        git(top, 'worktree', 'move', str(b), str(a))
        self.assertNotEqual(panel('changed', top, snapshot, a).returncode, 0)
        self.assertEqual((snapshot / 'a.index').read_bytes(), index)

    def test_seed_refuses_coordinator_before_staging(self):
        top = new_repo(self.run_dir, {'note': 'base'})
        (top / 'untracked').write_text('keep')
        snapshot = self.run_dir / 'snapshot'
        self.assertEqual(panel('snapshot', top, snapshot).returncode, 0)
        result = panel('seed', top, snapshot, top)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('coordinator', result.stderr)
        self.assertEqual(git(top, 'diff', '--cached', '--name-only'), '')
        self.assertFalse((snapshot / 'a.tree').exists())

    def test_seed_rejects_a_second_letter_for_the_same_worktree(self):
        top = new_repo(self.run_dir, {'note': 'base'})
        snapshot, seat = seat_from_scope(self, top, top, self.run_dir)
        result = subprocess.run([sys.executable, str(PANEL), 'seed', 'b', '--snapshot', str(snapshot),
                                 '--worktree', str(seat)], env=environment(), capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('already belongs to seat a', result.stderr)
        self.assertFalse((snapshot / 'b.tree').exists())

    def test_seat_subdirectory_uses_the_same_binding_and_whole_worktree(self):
        top = new_repo(self.run_dir, {'note': 'base', 'sub/note': 'base'})
        snapshot, seat = seat_from_scope(self, top, top, self.run_dir, paths='note')
        sub = seat / 'sub'
        second = subprocess.run([sys.executable, str(PANEL), 'seed', 'b', '--snapshot', str(snapshot),
                                 '--worktree', str(sub)], env=environment(), capture_output=True, text=True)
        self.assertNotEqual(second.returncode, 0)
        self.assertIn('already belongs to seat a', second.stderr)
        self.assertFalse((snapshot / 'b.tree').exists())
        (seat / 'note').write_text('chosen')
        self.assertEqual(panel('changed', top, snapshot, sub).returncode, 0)
        self.assertEqual(panel('patch', top, snapshot, sub).returncode, 0)
        self.assertEqual((top / 'note').read_text(), 'chosen')

    def test_patch_refuses_another_coordinator_checkout(self):
        top = new_repo(self.run_dir, {'note': 'base'})
        snapshot, seat = seat_from_scope(self, top, top, self.run_dir)
        other = self.run_dir / 'sibling'
        git(top, 'worktree', 'add', '-q', '--detach', str(other), 'HEAD')
        (seat / 'note').write_text('chosen')
        self.assertEqual(panel('changed', top, snapshot, seat).returncode, 0)
        wrong = panel('patch', other, snapshot, seat)
        self.assertNotEqual(wrong.returncode, 0)
        self.assertIn('coordinator', wrong.stderr)
        self.assertEqual((other / 'note').read_text(), 'base')
        self.assertEqual(panel('patch', top, snapshot, seat).returncode, 0)
        self.assertEqual((top / 'note').read_text(), 'chosen')

    def test_patch_keeps_the_verified_revision_it_opened(self):
        top = new_repo(self.run_dir, {'note': 'base'})
        snapshot, seat = seat_from_scope(self, top, top, self.run_dir)
        for text in ('later', 'selected'):
            (seat / 'note').write_text(text)
            self.assertEqual(panel('changed', top, snapshot, seat).returncode, 0)
            if text == 'later':
                shutil.copyfile(snapshot / 'a.index', snapshot / 'next.index')
        # Publish another complete comparison as Git starts reading the candidate.
        shim = self.run_dir / 'bin'
        shim.mkdir()
        wrapper = shim / 'git'
        wrapper.write_text('#!/bin/sh\ncase " $* " in *" write-tree "*)\n'
                           '  if test -f "$NEXT"; then mv "$NEXT" "$PUBLISHED" || exit 1; fi;;\nesac\n'
                           f'exec "{shutil.which("git")}" "$@"\n')
        wrapper.chmod(0o755)
        result = panel('patch', top, snapshot, seat, path=shim,
                       variables={'NEXT': str(snapshot / 'next.index'), 'PUBLISHED': str(snapshot / 'a.index')})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((snapshot / 'next.index').exists())
        self.assertEqual((top / 'note').read_text(), 'selected')

    def test_overlapping_comparisons_publish_the_latest_seat_contents(self):
        top = new_repo(self.run_dir, {'note': 'base'})
        snapshot, seat = seat_from_scope(self, top, top, self.run_dir)
        (seat / 'note').write_text('first')
        shim = self.run_dir / 'bin'
        shim.mkdir()
        barrier = shim / 'find'
        barrier.write_text('#!/bin/sh\necho staged >&2\nread release\n')
        barrier.chmod(0o755)
        command = [sys.executable, str(PANEL), 'changed', 'a', '--snapshot', str(snapshot), '--worktree', str(seat)]
        with subprocess.Popen(command, cwd=top, env=environment(path=shim), stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True) as first:
            try:
                self.assertTrue(select.select([first.stderr], [], [], 10)[0], 'first comparison did not reach find')
                self.assertEqual(first.stderr.readline(), 'staged\n')
                (seat / 'note').write_text('second')
                with subprocess.Popen(command, cwd=top, env=environment(), stdout=subprocess.DEVNULL) as second:
                    try:
                        with self.assertRaises(subprocess.TimeoutExpired):
                            second.wait(timeout=0.5)
                    finally:
                        first.communicate('release\n', timeout=10)
                    self.assertEqual(second.wait(timeout=10), 0)
            finally:
                if first.poll() is None:
                    first.kill()
        self.assertEqual(first.returncode, 0)
        result = panel('patch', top, snapshot, seat)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((top / 'note').read_text(), 'second')

    def test_verified_unchanged_candidate_is_a_successful_noop(self):
        top = new_repo(self.run_dir, {'a.txt': 'base\n'})
        snapshot, seat = seat_from_scope(self, top, top, self.run_dir)
        result = panel('changed', top, snapshot, seat)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = panel('patch', top, snapshot, seat)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(git(top, 'status', '--porcelain'), '')

    def test_seed_runs_again_after_a_failed_add(self):
        """A retry stages the untracked files a failed attempt left in place, links included."""
        top = new_repo(self.run_dir, {'a.txt': 'base\n'})
        (top / 'new.txt').write_text('new\n')
        (top / 'link').symlink_to('a.txt')
        snapshot = freeze_scope(self, top, self.run_dir)
        seat, result = copy_into_seat(top, snapshot, self.run_dir, path=git_that_fails(self.run_dir, ' add -f '))
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((seat / 'link').is_symlink())
        result = panel('seed', top, snapshot, seat)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(files_in(seat), files_in(top))

    def test_seed_refuses_a_seat_at_another_commit(self):
        """A seat at another commit can pass the check under the paths and still run other code."""
        top = new_repo(self.run_dir, {'dir/file': 'base\n', 'other.txt': 'first\n'})
        first = git(top, 'rev-parse', 'HEAD').strip()
        (top / 'other.txt').write_text('second\n')
        git(top, 'commit', '-q', '-am', 'second')
        (top / 'dir/file').write_text('scope\n')
        snapshot = freeze_scope(self, top, self.run_dir, 'dir')
        seat = self.run_dir / 'seat a'
        git(top, 'worktree', 'add', '-q', '--detach', str(seat), first)
        result = panel('seed', top, snapshot, seat)
        self.assertNotEqual(result.returncode, 0, 'seed copied the scope onto another commit')
        self.assertFalse((snapshot / 'a.tree').exists())
        self.assertEqual(git(seat, 'status', '--porcelain'), '')

    def test_seed_refuses_a_seeded_seat(self):
        """Seeding again would move the time Verify lists newer files from."""
        top = new_repo(self.run_dir, {'a.txt': 'base\n'})
        (top / 'a.txt').write_text('scope\n')
        snapshot, seat = seat_from_scope(self, top, top, self.run_dir)
        tree = snapshot / 'a.tree'
        os.utime(tree, (1, 1))
        result = panel('seed', top, snapshot, seat)
        self.assertNotEqual(result.returncode, 0, 'seed recorded a seat twice')
        self.assertEqual(tree.stat().st_mtime, 1)

    def test_snapshot_folder_inside_the_checkout(self):
        """A snapshot folder Git would list is refused before anything is written; an ignored one is fine."""
        top = new_repo(self.run_dir, {'.gitignore': '*.scope/\n', 'a.txt': 'base\n', 'b.txt': 'base\n'})
        (top / 'a.txt').write_text('scope\n')
        status = git(top, 'status', '--porcelain', '--untracked-files=all')
        for paths in (['.'], ['b.txt']):
            with self.subTest(paths=paths):
                result = panel('snapshot', top, top / 'runs/r1-scope', paths=paths)
                self.assertNotEqual(result.returncode, 0, 'the snapshot went into the checkout')
                self.assertIn('inside the checkout', result.stderr)
                self.assertFalse((top / 'runs').exists(), 'the refused snapshot left files in the checkout')
        result = panel('snapshot', top, top / 'runs/r1.scope', paths=['.'])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(git(top, 'status', '--porcelain', '--untracked-files=all'), status)

    def test_patch_from_a_subfolder(self):
        """Phase E applies from the top of the checkout, so a change outside the current folder arrives."""
        top = new_repo(self.run_dir, {'sub/x.txt': 'x\n', 'other.txt': 'other\n'})
        snapshot, seat = seat_from_scope(self, top, top, self.run_dir)
        (seat / 'other.txt').write_text('candidate\n')
        (seat / 'sub/x.txt').write_text('candidate x\n')
        result = panel('changed', top, snapshot, seat)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = panel('patch', top / 'sub', snapshot, seat)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(files_in(top), files_in(seat))

    def test_untracked_repository_stops_the_snapshot(self):
        """A seat cannot get an untracked folder that is a repository of its own, so the snapshot says so."""
        top = new_repo(self.run_dir, {'a.txt': 'base\n'})
        new_repo(top / 'inner', {'x.txt': 'x\n'})
        snapshot = self.run_dir / 'run scope'
        result = panel('snapshot', top, snapshot, paths=['.'])
        self.assertNotEqual(result.returncode, 0, 'the snapshot took a repository a seat cannot get')
        self.assertIn('inner/repo/ is an untracked Git repository', result.stderr)
        self.assertFalse(snapshot.exists())

    def test_link_to_a_missing_file_reaches_the_seat(self):
        top = new_repo(self.run_dir, {'a.txt': 'base\n'})
        (top / 'dead').symlink_to('missing')
        _, seat = seat_from_scope(self, top, top, self.run_dir)
        self.assertEqual(os.readlink(seat / 'dead'), 'missing')
        self.assertEqual(git(seat, 'ls-files', '-s', 'dead').split()[0], '120000')

    def test_case_only_rename_names_its_cause(self):
        top = new_repo(self.run_dir, {'Readme.txt': 'read\n'})
        git(top, 'mv', 'Readme.txt', 'README.txt')
        snapshot = freeze_scope(self, top, self.run_dir)
        seat, result = copy_into_seat(top, snapshot, self.run_dir)
        if not case_insensitive(self.run_dir):
            self.assertEqual(result.returncode, 0, result.stderr)
            return
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stderr.splitlines()[-1],
                         'seed: git apply failed with exit status 1: Readme.txt -> README.txt changes only '
                         'letter case, which a case-insensitive file system cannot apply')
        self.assertFalse((snapshot / 'a.tree').exists())


if __name__ == '__main__':
    unittest.main()
