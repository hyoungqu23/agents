"""Run the Orca adapter's shell blocks on the Git states that broke them before.

Every block in orca.md that runs git, ln or rsync needs a case here.
"""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ADAPTER = Path(__file__).resolve().parents[2] / 'plugins/hstack/docs/harness/orca.md'
# Each block this file runs, by a marker that appears in that block only.
CASES = {
    'skill link': 'ln -s',
    'scope snapshot': 'mkdir <snapshot>',
    'seat copy': 'apply --index',
    'seat comparison': '--name-status',
}
PLACEHOLDER = re.compile(r'<[^<>\n]*>')
CHANGES_GIT_OR_LINKS = re.compile(r'\b(git|ln|rsync)\b')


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


def environment():
    env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1',
               GIT_AUTHOR_NAME='hstack', GIT_AUTHOR_EMAIL='hstack@example.com',
               GIT_COMMITTER_NAME='hstack', GIT_COMMITTER_EMAIL='hstack@example.com')
    return env


def sh(commands, cwd):
    return subprocess.run(['sh', '-c', commands], cwd=cwd, env=environment(),
                          capture_output=True, text=True)


def git(cwd, *args):
    return subprocess.run(['git', '-C', str(cwd), *args], env=environment(), check=True,
                          capture_output=True, text=True).stdout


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


def seat_from_scope(test, top, cwd, run_dir):
    """Freeze the scope from cwd as Panels' Worktrees says, and copy it into seat a."""
    snapshot = run_dir / 'run-scope'
    result = sh(fill(test.block('scope snapshot'), base='cat <snapshot>/head', paths='.',
                     snapshot=snapshot), cwd)
    test.assertEqual(result.returncode, 0, result.stderr)
    seat = run_dir / 'seat-a'
    git(top, 'worktree', 'add', '-q', '--detach', str(seat), (snapshot / 'head').read_text().strip())
    result = sh(fill(test.block('seat copy'), worktree=seat, snapshot=snapshot, letter='a'), top)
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


class AdapterShellBlockTests(unittest.TestCase):
    def block(self, name):
        found = [(line, body) for line, body in self.blocks if CASES[name] in body]
        self.assertEqual(len(found), 1, name)
        line, body = found[0]
        self.exercised.add(line)
        return body

    def test_every_block_that_runs_git_or_links_has_a_case(self):
        self.blocks = shell_blocks(ADAPTER.read_text())
        self.exercised = set()
        for check in (self.check_skill_link, self.check_scope_copy, self.check_worker_changes):
            with self.subTest(check=check.__name__), tempfile.TemporaryDirectory() as temp:
                self.run_dir = Path(temp).resolve()
                check()
        for line, commands in self.blocks:
            if CHANGES_GIT_OR_LINKS.search(PLACEHOLDER.sub('', commands)):
                self.assertIn(line, self.exercised, f'orca.md:{line} needs an executable test case')

    def check_skill_link(self):
        self.assertEqual(link_problems(self.block('skill link'), self.run_dir), [])

    def check_scope_copy(self):
        top = new_repo(self.run_dir, {'dir/file': 'base\n'})
        (top / 'dir/file').write_text('edited\n')
        (top / 'dir/new.txt').write_text('new\n')
        _, seat = seat_from_scope(self, top, top / 'dir', self.run_dir)
        self.assertEqual(git(seat, 'diff', '--cached', '--name-status', 'HEAD').splitlines(),
                         ['M\tdir/file', 'A\tdir/new.txt'])
        self.assertEqual((seat / 'dir/file').read_text(), 'edited\n')

    def check_worker_changes(self):
        top = new_repo(self.run_dir, {'.gitignore': '*.env\n', 'a.txt': 'base\n',
                                      'local.env': 'tracked though ignored\n'}, forced=['local.env'])
        snapshot, seat = seat_from_scope(self, top, top, self.run_dir)
        (seat / 'a.txt').write_text('worker\n')
        (seat / 'new.txt').write_text('new\n')
        (seat / 'forced.env').write_text('forced\n')
        git(seat, 'add', '-f', 'forced.env')
        index = Path(git(seat, 'rev-parse', '--path-format=absolute', '--git-path', 'index').strip())
        before = index.read_bytes()
        ignored = seat / 'worker.env'
        ignored.write_text('worker-only setting\n')
        # find -newer uses a strict comparison on filesystems with coarse timestamps.
        os.utime(snapshot / 'a.tree', (1, 1))
        result = sh(fill(self.block('seat comparison'), worktree=seat, snapshot=snapshot, letter='a'), top)
        self.assertEqual(result.returncode, 0, result.stderr)
        listed = result.stdout.splitlines()
        self.assertIn(str(ignored), listed)
        problems = [f'It missed {entry!r}.' for entry in ('M\ta.txt', 'A\tnew.txt') if entry not in listed]
        if index.read_bytes() != before:
            problems.append("It changed the seat worktree's own index. "
                            'Compare through a separate index in GIT_INDEX_FILE.')
        if 'A\tforced.env' not in listed:
            problems.append('It missed forced.env, which the worker added with git add -f. '
                            "Start the separate index as a copy of the worktree's index.")
        if 'D\tlocal.env' in listed:
            problems.append('It listed local.env, a tracked file that .gitignore matches, as deleted. '
                            "Start the separate index from the worktree's index, not an empty one.")
        self.assertEqual(problems, [], result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
