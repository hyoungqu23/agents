"""hstack's seats file and worker launcher, against stand-ins for orca, agy, codex and claude."""
import contextlib
import datetime
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import types
from concurrent.futures import ThreadPoolExecutor
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'plugins/hstack/scripts/hstack_seats.py'
spec = importlib.util.spec_from_file_location('hstack_seats', SCRIPT)
seats = importlib.util.module_from_spec(spec)
# A __pycache__ folder in the plugin would be a file upstream.lock.json does not list.
writes_bytecode, sys.dont_write_bytecode = sys.dont_write_bytecode, True
try:
    spec.loader.exec_module(seats)
finally:
    sys.dont_write_bytecode = writes_bytecode

ORCA = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
with open(os.environ['FAKE_CALLS'], 'a') as log:
    log.write(json.dumps(sys.argv[1:]) + '\n')
args = sys.argv[1:]
if args != ['status', '--environment', 'local', '--json'] and args[:2] != ['agent', 'installed'] \
        and '--environment' not in args:
    print(json.dumps({'ok': False, 'error': {'message': 'not pinned to the local Orca'}}))
    sys.exit(1)
if args[:1] == ['status']:
    state = os.environ.get('FAKE_ORCA_STATE', 'ready')
    print(json.dumps({'ok': True, 'result': {'runtime': {'state': state, 'reachable': state == 'ready'}}}))
elif args[:2] == ['agent', 'installed']:
    if '--environment' not in args:
        sys.exit(1)
    ids = os.environ.get('FAKE_AGENTS', 'claude,codex,antigravity').split(',')
    print(json.dumps({'ok': True, 'result': {'agents': [{'id': i} for i in ids]}}))
elif args[:2] == ['terminal', 'show']:
    assert args[args.index('--terminal') + 1] == os.environ['ORCA_TERMINAL_HANDLE']
    print(json.dumps({'ok': True, 'result': {'terminal': {
        'worktreePath': os.environ.get('FAKE_COORDINATOR_PATH', os.getcwd())}}}))
elif args[:2] == ['worktree', 'show']:
    selector = args[args.index('--worktree') + 1]
    path = json.loads(os.environ.get('FAKE_ALIASES', '{}')).get(selector)
    if path is None:
        print(json.dumps({'ok': False, 'error': {'message': 'no such worktree'}}))
        sys.exit(1)
    print(json.dumps({'ok': True, 'result': {'worktree': {'path': path}}}))
elif args[:2] == ['orchestration', 'worker-start']:
    record = Path(os.environ['FAKE_RECORD'])
    # The launcher must have written the request before calling.
    request = sys.argv[sys.argv.index('--retry-request') + 1]
    if os.environ.get('FAKE_SEEN'):
        Path(os.environ['FAKE_SEEN']).write_text(record.read_text())
    if request not in record.read_text():
        print(json.dumps({'ok': False, 'error': {'message': 'request not recorded first'}}))
        sys.exit(1)
    mode = os.environ.get('FAKE_START', 'ready')
    if mode == 'garbled':
        print('connection reset')
        sys.exit(1)
    if mode == 'failed':
        print(json.dumps({'ok': False, 'result': {'state': 'failed', 'stage': 'agent_readiness',
                                                   'dispatchId': 'ctx_9', 'taskId': 'task_9'}}))
        sys.exit(1)
    if mode == 'failed_early':
        print(json.dumps({'ok': False, 'result': {'state': 'failed', 'stage': 'worktree'}}))
        sys.exit(1)
    if mode == 'outcome_unknown':
        print(json.dumps({'ok': False, 'result': {'state': 'outcome_unknown', 'taskId': 'task_1',
                                                   'dispatchId': 'ctx_1', 'stage': 'agent_readiness'}}))
        sys.exit(1)
    if mode == 'timeout':
        print(json.dumps({'ok': False, 'error': {'code': 'runtime_timeout', 'message': 'timed out',
                          'data': {'recovery': {'disposition': 'outcome_unknown'}}}}))
        sys.exit(1)
    if mode == 'keep_open_failed':
        print(json.dumps({'ok': False, 'result': {'state': 'ready', 'dispatchId': 'ctx_1',
                          'taskId': 'task_1', 'runId': 'run_1', 'terminal': 'term_1'},
                          'error': {'code': 'keep_open_failed', 'message': 'could not keep open'}}))
        print('recover with: orca terminal keep-open term_1', file=sys.stderr)
        sys.exit(1)
    if mode == 'error_code':
        print(json.dumps({'ok': False, 'error': {'code': 'outcome_unknown', 'message': 'lost'}}))
        sys.exit(1)
    if mode == 'null':
        print('null')
        sys.exit(1)
    task = args[args.index('--task') + 1] if '--task' in args else 'task_1'
    answer = {'dispatchId': 'ctx_1', 'taskId': task,
              'runId': args[args.index('--run') + 1] if '--run' in args else 'run_1',
              'state': 'ready', 'terminal': 'term_1'}
    if os.environ.get('FAKE_WORKSPACE'):
        answer['workspace'] = os.environ['FAKE_WORKSPACE']
    print(json.dumps({'ok': True, 'result': answer}))
elif args[:2] == ['orchestration', 'request-show']:
    # Orca keeps a receipt only when FAKE_REQUEST says it does.
    shown = {'requestId': args[args.index('--request') + 1], 'method': 'orchestration.workerStart',
             'state': os.environ.get('FAKE_REQUEST', 'absent')}
    if shown['state'] in ('completed', 'pending') and 'FAKE_RECEIPT' in os.environ:
        shown['receipt'] = json.loads(os.environ['FAKE_RECEIPT'])
    print(json.dumps({'ok': True, 'result': shown}))
'''
AGY = '''#!/bin/sh
echo "Fetching available models..."
printf 'gemini-4-neon-xhigh\\tGemini 4 Neon (XHigh)\\n'
printf 'gemini-4-hydrogen-xhigh\\tGemini 4 Hydrogen (XHigh)\\n'
printf 'gemini-pro-orchestrator-neon\\tOrchestrator (Neon)\\n'
printf 'claude-opus-5-5-high\\tClaude Opus 5.5 (High)\\n'
'''


# Fakes only HEAD. Without a worktree top, a path is compared as itself.
GIT = '#!/bin/sh\ncase "$*" in *--show-toplevel*) exit 128;; esac\necho abc123\n'


def git_repo(path):
    """A real repository at path with one commit; its HEAD."""
    subprocess.run(['git', 'init', '-q', str(path)], check=True)
    subprocess.run(['git', '-C', str(path), '-c', 'user.name=Fixture', '-c',
                    'user.email=fixture@example.test', 'commit', '--allow-empty',
                    '-qm', path.name], check=True)
    return subprocess.check_output(['git', '-C', str(path), 'rev-parse', 'HEAD'],
                                   text=True).strip()


class Fixture(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        bin_dir = self.root / 'bin'
        bin_dir.mkdir()
        for name, text in (('orca', ORCA), ('agy', AGY), ('codex', '#!/bin/sh\n'),
                           ('claude', '#!/bin/sh\n'), ('git', GIT)):
            (bin_dir / name).write_text(text)
            (bin_dir / name).chmod(0o755)
        self.home = self.root / 'home'
        self.calls = self.root / 'calls.jsonl'
        self.calls.touch()
        self.record = self.root / 'record.json'
        self.spec = self.root / 'spec.md'
        self.spec.write_text('Do the task.\n')
        self.instructions = self.root / 'worker.md'
        self.instructions.write_text('Worker rules.\n')
        self.workspaces = self.root / 'workspaces'
        self.settings({'permissions': {'allow': [
            *seats.REPORT_RULES, f'read_file({self.workspaces})']}})
        environment = {
            'HOME': str(self.home), 'PATH': f'{bin_dir}{os.pathsep}/usr/bin:/bin',
            'FAKE_CALLS': str(self.calls), 'FAKE_RECORD': str(self.record),
            'ORCA_TERMINAL_HANDLE': 'term_coordinator'}
        patcher = unittest.mock.patch.dict(os.environ, environment, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def settings(self, data):
        path = self.home / '.gemini/antigravity-cli/settings.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))

    def write_seats(self, text):
        path = self.home / '.config/hstack/seats.md'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def orca_calls(self, verb):
        return [call for call in map(json.loads, self.calls.read_text().splitlines())
                if call[:2] == ['orchestration', verb]]

    def starts(self):
        return self.orca_calls('worker-start')

    def start(self, *extra, role='arena runners', index='0', spec=True):
        return self.start_output(*extra, role=role, index=index, spec=spec)[0]

    def cli(self, *args, cwd=None):
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd,
                              capture_output=True, text=True)

    def start_output(self, *extra, role='arena runners', index='0', spec=True):
        """start's exit code and what it printed to stdout. A panel seat gets a worktree of
        its own, as the Orca adapter's Panels says; any other seat gets current."""
        label = {'arena runners': 'candidate', 'interrogate reviewers': 'adversary'}.get(role)
        worktree = f'path:{self.root}/{label}-{index or 0}' if label else 'current'
        arguments = ['start', '--role', role, '--task-title', 'Review', '--worktree', worktree,
                     '--record', str(self.record)]
        arguments += ['--index', index] if index is not None else []
        arguments += ['--spec-file', str(self.spec)] if spec else []
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            code = seats.main(arguments + list(extra))
        return code, output.getvalue()



class SeatsFileTests(Fixture):
    def test_unused_invalid_panel_does_not_block_another_role(self):
        self.write_seats('interrogate reviewers: codex\nbug-fix: codex\n')
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(seats.main(['validate', '--offline']), 1)
            self.assertEqual(seats.main(['seats', '--role', 'bug-fix']), 0)
            self.assertEqual(seats.main(['preflight', '--role', 'bug-fix']), 0)
            self.assertEqual(self.start(role='bug-fix'), 0)
            self.assertEqual(self.start(role='interrogate reviewers'), 2)

    def test_defaults_cover_every_role_and_pass(self):
        roles, problems = seats.read_seats()
        self.assertEqual(problems, [])
        self.assertEqual(set(roles), set(seats.ROLES))
        self.assertEqual([s['cli'] for s in roles['arena runners']['seats']],
                         ['claude', 'codex', 'agy'])
        self.assertEqual(roles['arena cross-judge pool']['seats'][0],
                         {'cli': 'codex', 'model': None, 'effort': None})
        self.assertEqual(seats.main(['validate']), 0)

    def test_file_lines_replace_their_role_only(self):
        self.write_seats('# comment\nswarm workers: agy gemini-4-hydrogen-xhigh\n\n'
                         'arena cross-judge pool: codex gpt-6.2-astra high\n')
        roles, problems = seats.read_seats()
        self.assertEqual(problems, [])
        self.assertEqual(roles['swarm workers'],
                         {'seats': [{'cli': 'agy', 'model': 'gemini-4-hydrogen-xhigh',
                                     'effort': None}], 'source': 'file'})
        self.assertEqual(roles['arena cross-judge pool']['seats'][0]['effort'], 'high')
        self.assertEqual(roles['bug-fix']['source'], 'default')

    def test_bad_seats_are_named(self):
        cases = {
            'swarm workers: agy claude-opus-5-5-high': 'gemini-* id',
            'swarm workers: agy gemini-pro-orchestrator-neon': 'orchestrator',
            'swarm workers: agy gemini-4-neon-xhigh high': 'exactly one model id',
            'bug-fix: codex auto': 'omit the model',
            'bug-fix: codex inherit-parent': 'omit the model',
            'bug-fix: codex high': 'effort needs a model',
            'bug-fix: claude claude-opus-5-5 max': 'effort is one of',
            'bug-fix: claude auto': 'claude-* model id',
            'bug-fix: claude inherit-parent': 'claude-* model id',
            'bug-fix: claude opus xhigh': 'claude-* model id',
            'bug-fix: claude': 'claude-* model id',
            'bug-fix: cursor composer': 'starts with one of',
            'bug-fix: codex, agy gemini-4-neon-xhigh': 'takes one seat',
            'interrogate reviewers: codex': 'takes at least two seats',
            'arena runners: agy gemini-4-neon-xhigh': 'takes at least two seats',
            'agy fallback: codex': 'takes an agy seat',
            'hardest tasks: codex': 'unknown role',
            'bug-fix: codex\nbug-fix: codex': 'listed twice',
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.write_seats(text + '\n')
                _, problems = seats.read_seats()
                self.assertTrue(any(expected in p for p in problems), problems)
                self.assertEqual(seats.main(['validate', '--offline']), 1)

    def test_named_seats_file_must_exist_and_be_readable(self):
        self.assertEqual(seats.main(['--seats', str(self.root / 'typo.md'), 'validate']), 1)
        broken = self.root / 'broken.md'
        broken.write_bytes(b'bug-fix: codex \xff\n')
        _, problems = seats.read_seats(broken)
        self.assertTrue(any('cannot be read' in p for p in problems), problems)

    def test_validate_skips_agy_when_no_seat_uses_it(self):
        self.write_seats('arena runners: claude claude-opus-5-5 high, codex\n'
                         'arena cross-judge pool: codex\n'
                         'interrogate reviewers: claude claude-opus-5-5 high, codex\n')
        (self.root / 'bin/agy').unlink()
        self.assertEqual(seats.main(['validate']), 0)
        self.write_seats('arena cross-judge pool: codex\nagy fallback: agy gemini-4-neon-xhigh\n')
        self.assertEqual(seats.main(['validate']), 1)

    def test_defaults_are_listed_whatever_the_file_says(self):
        self.write_seats('bug-fix: codex\n')
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(seats.main(['seats', '--defaults']), 0)
        listed = json.loads(output.getvalue())
        self.assertEqual(listed['bug-fix']['seats'],
                         [{'cli': 'claude', 'model': None, 'effort': None}])
        self.assertEqual(set(listed), set(seats.ROLES))

    def test_validate_asks_agy_for_its_models(self):
        self.write_seats('swarm workers: agy gemini-4-argon-high\n')
        self.assertEqual(seats.main(['validate', '--offline']), 0)
        self.assertEqual(seats.main(['validate']), 1)


class PreflightTests(Fixture):
    def problems(self, *roles, reads=()):
        roles_found, _ = seats.read_seats()
        return seats.preflight([s for r in roles for s in roles_found[r]['seats']], reads)

    def test_panel_preflight_keeps_original_indices_and_requires_quorum(self):
        self.settings({'permissions': {'allow': [*seats.REPORT_RULES, 'read_file(*)']}})
        self.assertEqual(self.problems('arena runners', reads=['/another/project']), [])
        for enabled, expected in [('claude,codex', 0), ('claude', 2)]:
            os.environ['FAKE_AGENTS'] = enabled
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors):
                self.assertEqual(seats.main(['preflight', '--role', 'arena runners']), expected)
            self.assertIn('arena runners seat 2:', errors.getvalue())

    def test_duplicate_role_cannot_supply_two_available_seats(self):
        os.environ['FAKE_AGENTS'] = 'codex'
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            code = seats.main(['preflight', '--role', 'arena runners', '--role', 'arena runners'])
        self.assertEqual(code, 2, errors.getvalue())
        self.assertIn('arena runners seat 0:', errors.getvalue())

    def test_review_selection_is_independent_of_host_and_checks_every_author(self):
        pool = 'arena cross-judge pool'
        self.write_seats(f'{pool}: claude claude-opus-5-5 high, codex, agy gemini-4-neon-xhigh\n')
        for host, authors, expected in [('codex', ['claude'], 1), ('claude', ['codex'], 0),
                                        ('codex', ['claude', 'codex'], 2)]:
            base = ['--host', host, 'preflight', '--role', pool, '--purpose', 'implementation']
            for author in authors:
                base += ['--author', author]
            for i in range(3):
                code = self.cli(*base, '--judge-index', str(i)).returncode
                self.assertEqual(code, 2 if ['claude', 'codex', 'agy'][i] in authors else 0)
            self.assertEqual(self.cli(*base).returncode, 0)
            with unittest.mock.patch.dict(os.environ, {'FAKE_AGENTS': ['claude', 'codex', 'antigravity'][expected]}):
                self.assertEqual(self.cli(*base).returncode, 0)
        self.assertEqual(self.cli(*base, '--author', 'agy').returncode, 2)
        self.assertEqual(self.cli('preflight', '--role', pool, '--purpose', 'design').returncode, 2)
        self.assertEqual(self.cli('preflight', '--role', pool, '--purpose', 'judge',
                                  '--judge-index', '0').returncode, 0)

    def test_contributors_cannot_count_as_independent_panelists(self):
        args = ['preflight', '--role', 'interrogate reviewers', '--purpose', 'implementation',
                '--author', 'claude']
        result = self.cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('dropout: interrogate reviewers seat 0', result.stderr)
        self.assertEqual(self.cli(*args, '--author', 'codex').returncode, 2)
        self.assertEqual(self.start('--purpose', 'implementation', '--author', 'claude',
                                    '--unit', 'review', '--revision', 'abc',
                                    role='interrogate reviewers', index='0'), 2)
        self.assertEqual(self.starts(), [])

    def test_syntax_does_not_decide_independence_or_overwrite_config(self):
        self.write_seats('arena runners: claude claude-opus-5-5 high, claude claude-fable-5-2 high\n')
        before = seats.seats_file().read_bytes()
        self.assertEqual(self.cli('validate', '--offline').returncode, 0)
        self.assertEqual(self.cli('preflight', '--role', 'arena runners').returncode, 2)
        self.assertEqual(self.cli('--host', 'codex', 'preflight', '--role', 'arena runners').returncode, 0)
        roles, errors = seats.read_seats(host='codex')
        self.assertFalse(errors)
        self.assertEqual(roles['bug-fix']['seats'][0]['cli'], 'codex')
        self.assertEqual(roles['arena runners']['seats'][0]['cli'], 'claude')
        self.assertEqual(seats.seats_file().read_bytes(), before)

    def test_ready_machine_passes(self):
        self.assertEqual(self.problems('arena runners', reads=[self.workspaces / 'a/b']), [])

    def test_each_missing_piece_is_reported(self):
        os.environ['FAKE_ORCA_STATE'] = 'starting'
        del os.environ['ORCA_TERMINAL_HANDLE']
        (self.root / 'bin/codex').unlink()
        self.settings({'permissions': {'allow': ['command(orca orchestration send)']}})
        problems = self.problems('arena runners', reads=['/elsewhere/file'])
        for expected in ('Orca runtime is not ready', 'not in an Orca terminal',
                         'codex is not installed', 'command(orca orchestration check)',
                         'before reading /elsewhere/file'):
            self.assertTrue(any(expected in p for p in problems), (expected, problems))

    def test_judge_preflight_checks_only_the_judge_start_would_pick(self):
        os.environ['FAKE_AGENTS'] = 'claude,codex'
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(seats.main(['preflight', '--role', 'arena cross-judge pool']), 0)
            self.assertEqual(seats.main(['preflight', '--role', 'arena runners']), 0)

    def test_judge_preflight_can_check_a_later_seat_of_the_pool(self):
        os.environ['FAKE_AGENTS'] = 'claude,antigravity'
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(seats.main(['preflight', '--role', 'arena cross-judge pool']), 2)
            self.assertEqual(seats.main(['preflight', '--role', 'arena cross-judge pool',
                                         '--judge-index', '1']), 0)
            self.assertEqual(seats.main(['preflight', '--role', 'arena cross-judge pool',
                                         '--judge-index', '5']), 2)

    def test_agent_disabled_in_orca_is_reported(self):
        os.environ['FAKE_AGENTS'] = 'claude,antigravity'
        self.assertTrue(any('cannot start the codex agent' in p
                            for p in self.problems('arena runners')))

    def test_agy_model_must_be_offered(self):
        self.write_seats('arena runners: codex, agy gemini-4-argon-high\n')
        self.assertTrue(any('agy does not offer gemini-4-argon-high' in p
                            for p in self.problems('arena runners')))

    def test_claude_and_codex_seats_need_no_agy_rules(self):
        self.settings({})
        self.assertEqual(self.problems('feature, refactoring', 'bug-fix'), [])
        self.write_seats('arena cross-judge pool: codex\n')
        self.assertEqual(self.problems('arena cross-judge pool'), [])


class StartTests(Fixture):
    def test_start_records_the_request_first_and_maps_the_seat(self):
        self.assertEqual(self.start('--instructions', str(self.instructions), index='1'), 0)
        [call] = self.starts()
        self.assertEqual(call[call.index('--agent') + 1], 'codex')
        self.assertNotIn('--model', call)
        self.assertNotIn('--effort', call)
        request = call[call.index('--retry-request') + 1]
        record = json.loads(self.record.read_text())
        [entry] = record['seats']
        self.assertEqual(entry['request_id'], request)
        self.assertEqual((entry['status'], entry['task_id'], entry['dispatch_id'], entry['worker']),
                         ('started', 'task_1', 'ctx_1', 'term_1'))
        self.assertEqual(record['run_id'], 'run_1')
        self.assertTrue(entry['task_title'].startswith('Review · '))
        sent = Path(call[call.index('--spec-file') + 1]).read_text()
        self.assertEqual(sent, f'Read {self.instructions.resolve()} before anything else.\n\n'
                               'Do the task.\n')

    def test_claude_seat_passes_model_and_effort(self):
        self.assertEqual(self.start(index='0'), 0)
        [call] = self.starts()
        self.assertEqual(call[call.index('--model') + 1:call.index('--model') + 4:2],
                         ['claude-fable-5-2', 'high'])
        self.assertEqual(call[call.index('--agent') + 1], 'claude')

    def test_codex_host_starts_only_foreign_bug_fix_seats(self):
        args = ['--host', 'codex', 'start', '--role', 'bug-fix', '--worktree', 'current',
                '--record', str(self.record), '--task-title', 'Fix', '--spec-file', str(self.spec)]
        self.assertEqual(self.cli(*args).returncode, 2)
        self.assertEqual(self.starts(), [])
        self.write_seats('bug-fix: claude claude-opus-5-5 high\n')
        result = self.cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        call, = self.starts()
        self.assertEqual(call[call.index('--agent') + 1], 'claude')

    def test_non_panel_claude_seats_use_agent_without_a_worker_start(self):
        for role in ('feature, refactoring', 'bug-fix', 'swarm workers'):
            with self.subTest(role=role):
                self.assertEqual(self.start_output(role=role),
                                 (2, 'HSTACK_START status=refused exit=2 request=none\n'))
        self.assertFalse(self.record.exists())
        self.assertEqual(self.starts(), [])

    def test_arena_fallback_preserves_the_original_unit(self):
        os.environ['FAKE_START'] = 'failed'
        self.assertEqual(self.start('--unit', 'candidate-c', index='2'), 1)
        failed, = json.loads(self.record.read_text())['seats']
        os.environ['FAKE_START'] = 'ready'
        retry = ['--fallback', '--task', failed['task_id'], '--retry-of', failed['dispatch_id']]
        self.assertEqual(self.start(*retry, index='2', spec=False), 2)
        self.assertEqual(self.start(*retry, '--unit', 'other', index='2', spec=False), 2)
        self.assertEqual(self.start(*retry, '--unit', 'candidate-c', index='2', spec=False), 0)
        original, fallback = json.loads(self.record.read_text())['seats']
        for field in ('work_unit_id', 'worktree_root', 'task_id', 'index'):
            self.assertEqual(original[field], fallback[field])
        self.assertNotEqual(original['attempt_id'], fallback['attempt_id'])
        self.assertEqual(len(self.starts()), 2)

    def test_panel_paths_belong_to_role_and_index_across_retry_and_fallback(self):
        shared = self.home / 'candidate-c'
        shared.mkdir()
        alias = self.home / 'link'
        alias.symlink_to(shared, target_is_directory=True)
        os.environ['FAKE_START'] = 'failed'
        self.assertEqual(self.start('--worktree', 'path:~/candidate-c', index='2'), 1)
        os.environ['FAKE_START'] = 'ready'
        [failed] = json.loads(self.record.read_text())['seats']
        retry = ('--task', failed['task_id'], '--retry-of', failed['dispatch_id'],
                 '--worktree', f'path:{alias}/.')
        self.assertEqual(self.start(*retry, '--fallback', index='2', spec=False), 0)
        before = self.record.read_bytes()
        for role, index in [('arena runners', '0'), ('interrogate reviewers', '2')]:
            with self.subTest(role=role, index=index):
                self.assertEqual(self.start_output(*retry, role=role, index=index, spec=False),
                                 (2, 'HSTACK_START status=refused exit=2 request=none\n'))
        self.assertEqual(self.record.read_bytes(), before)
        self.assertEqual(len(self.starts()), 2)
        self.assertEqual(self.start('--worktree', f'path:{self.home}/candidate-b', index='1'), 0)
        another = self.root / 'another.json'
        os.environ['FAKE_RECORD'] = str(another)
        self.assertEqual(self.start('--record', str(another), '--worktree', f'path:{shared}',
                                    index='1'), 0)

    def test_legacy_path_selectors_still_reserve_the_directory(self):
        (self.root / 'bin/git').unlink()
        coordinator = self.root / 'coordinator'
        coordinator.mkdir()
        relative, linked, spelled = (self.root / name for name in
                                     ('adversary-a', 'adversary-b', 'adversary-c'))
        nested = self.root / 'adversary-d'
        for folder in (relative, linked, spelled):
            folder.mkdir()
        git_repo(nested)
        (nested / 'src').mkdir()
        (self.root / 'link-b').symlink_to(linked, target_is_directory=True)
        # Prior versions kept the exact selector Orca was given, relative to the coordinator.
        selectors = ['path:../adversary-a', f'path:{self.root}/link-b',
                     f'path:{self.root}/./adversary-c/', f'path:{nested}/src']
        old = {'run_id': 'run_1', 'base_commit': 'old-head', 'seats': [
            {'role': 'interrogate reviewers', 'index': index, 'request_id': f'old-{index}',
             'status': 'started', 'worktree': selector} for index, selector in enumerate(selectors)]}
        self.record.write_text(json.dumps(old))
        before = self.record.read_bytes()
        for folder in (relative, linked, spelled, nested):
            with self.subTest(folder=folder.name):
                started = self.cli('start', '--role', 'arena runners', '--index', '1',
                                   '--record', str(self.record), '--spec-file', str(self.spec),
                                   '--worktree', f'path:{folder}', cwd=coordinator)
                self.assertEqual(started.returncode, 2, started.stderr)
                self.assertIn('already uses in this record', started.stderr)
        self.assertEqual(self.starts(), [])
        self.assertEqual(self.record.read_bytes(), before)

    def test_panel_seats_take_only_selectors_start_can_check(self):
        for role, worktree in [('interrogate reviewers', 'current'),
                               ('interrogate reviewers', 'new-child'),
                               ('interrogate reviewers', 'name:login-adversary-b'),
                               ('arena runners', 'current'),
                               ('arena runners', 'new-child'),
                               ('arena runners', 'branch:candidate-b'),
                               ('arena runners', 'path'),
                               ('arena runners', 'active')]:
            with self.subTest(role=role, worktree=worktree):
                self.assertEqual(self.start_output('--worktree', worktree, role=role, index='1'),
                                 (2, 'HSTACK_START status=refused exit=2 request=none\n'))
        self.assertEqual(self.starts(), [])
        self.assertFalse(self.record.exists())

    def test_two_arena_seats_cannot_share_your_checkout_through_current(self):
        for index in ('0', '1'):
            with self.subTest(index=index):
                self.assertEqual(self.start('--worktree', 'current', index=index), 2)
        self.assertEqual(self.starts(), [])
        self.assertFalse(self.record.exists())

    def test_race_arms_start_on_current_and_new_child(self):
        self.assertEqual(self.start('--race', '--worktree', 'current', index='0'), 0)
        self.assertEqual(self.start('--race', '--worktree', 'current', index='1'), 0)
        self.assertEqual(self.start('--race', '--worktree', 'new-child', '--name', 'race-c',
                                    index='2'), 0)
        entries = json.loads(self.record.read_text())['seats']
        self.assertEqual([(entry['index'], entry['worktree'], entry['race']) for entry in entries],
                         [(0, 'current', True), (1, 'current', True), (2, 'new-child', True)])
        # --race is for arena runners only, and a race arm names no other existing worktree.
        for role, worktree in [('interrogate reviewers', 'current'),
                               ('arena cross-judge pool', 'current'),
                               ('arena runners', 'branch:candidate-b')]:
            with self.subTest(role=role, worktree=worktree):
                self.assertEqual(self.start('--race', '--worktree', worktree, role=role,
                                            index='1'), 2)
        self.assertEqual(len(self.starts()), 3)

    def test_race_arms_and_panel_seats_do_not_share_a_worktree(self):
        first, second, third = (self.root / name for name in ('wt-a', 'wt-b', 'wt-c'))
        for folder in (first, second, third):
            folder.mkdir()
        # A race arm first, then panel seats, the same role and index included.
        self.assertEqual(self.start('--race', '--worktree', f'path:{first}', index='0'), 0)
        for index in ('1', '0'):
            with self.subTest(index=index):
                self.assertEqual(self.start('--worktree', f'path:{first}', index=index), 2)
        # A panel seat first, then a race arm.
        self.assertEqual(self.start('--worktree', f'path:{second}', role='interrogate reviewers',
                                    index='0'), 0)
        self.assertEqual(self.start('--race', '--worktree', f'path:{second}', index='1'), 2)
        # Race arms may share a worktree with each other.
        self.assertEqual(self.start('--race', '--worktree', f'path:{third}', index='1'), 0)
        self.assertEqual(self.start('--race', '--worktree', f'path:{third}', index='2'), 0)
        self.assertEqual(len(self.starts()), 4)

    def test_legacy_arena_arm_cannot_lend_its_child_to_the_same_panel_index(self):
        child = self.root / 'race-a'
        child.mkdir()
        workspace = f'repo::{child}'
        os.environ.update(FAKE_WORKSPACE=workspace, FAKE_REQUEST='completed',
                          FAKE_RECEIPT=json.dumps({'state': 'ready', 'runId': 'run_1', 'effects': [
                              {'kind': 'worktree', 'id': workspace}]}))
        self.assertEqual(self.start('--race', '--worktree', 'new-child', '--name', child.name), 0)
        old = json.loads(self.record.read_text())
        for key in ('race', 'worktree_root', 'worktree_head'):
            old['seats'][0].pop(key, None)
        self.record.write_text(json.dumps(old))
        self.assertEqual(self.start('--worktree', f'path:{child}'), 2)
        self.assertEqual(json.loads(self.record.read_text()), old)
        self.assertEqual(len(self.starts()), 1)
        other = self.root / 'panel-a'
        other.mkdir()
        self.assertEqual(self.start('--worktree', f'path:{other}'), 0)

    def test_existing_selector_uses_the_same_worktree_reservation_as_a_path(self):
        self.write_seats('bug-fix: codex\n')
        panel_path, other = self.root / 'candidate-a', self.root / 'ordinary'
        panel_path.mkdir()
        other.mkdir()
        os.environ['FAKE_ALIASES'] = json.dumps({
            'name:review': str(panel_path), 'branch:review': str(panel_path), 'active': str(other)})
        self.assertEqual(self.start('--worktree', f'path:{panel_path}'), 0)
        for selector in ('name:review', 'branch:review', 'name:missing'):
            with self.subTest(selector=selector):
                self.assertEqual(self.start('--worktree', selector, role='bug-fix', index=None), 2)
        self.assertEqual(len(self.starts()), 1)
        self.assertEqual(self.start('--worktree', 'active', role='bug-fix', index=None), 0)
        last = self.starts()[-1]
        self.assertEqual(last[last.index('--worktree') + 1], f'path:{other.resolve()}')
        self.assertEqual(self.start('--worktree', f'path:{other}', index='1'), 2)
        self.assertEqual(len(self.starts()), 2)

    def test_panel_seat_cannot_start_in_the_checkout_start_runs_in(self):
        (self.root / 'bin/git').unlink()
        coordinator = self.root / 'coordinator'
        git_repo(coordinator)
        (coordinator / 'adversary-a').mkdir()
        start = ('start', '--record', str(self.record), '--spec-file', str(self.spec))
        for role, selector in [('interrogate reviewers', 'path:.'),
                               ('interrogate reviewers', 'path:./adversary-a'),
                               ('arena runners', f'path:{coordinator}')]:
            with self.subTest(role=role, selector=selector):
                started = self.cli(*start, '--role', role, '--index', '1', '--worktree', selector,
                                   cwd=coordinator)
                self.assertEqual(started.returncode, 2, started.stderr)
                self.assertIn('the checkout start runs in', started.stderr)
        self.assertEqual(self.starts(), [])
        self.assertFalse(self.record.exists())
        # Outside a panel, path: may name your checkout, as current does.
        self.write_seats('bug-fix: codex\n')
        started = self.cli(*start, '--role', 'bug-fix', '--worktree', 'path:.', cwd=coordinator)
        self.assertEqual(started.returncode, 0, started.stderr)
        # So may a race arm, which is not a panel seat.
        started = self.cli(*start, '--role', 'arena runners', '--index', '1', '--race',
                           '--worktree', 'path:.', cwd=coordinator)
        self.assertEqual(started.returncode, 0, started.stderr)

    def test_current_uses_the_coordinator_terminal_after_changing_checkout(self):
        (self.root / 'bin/git').unlink()
        coordinator, elsewhere = self.root / 'coordinator', self.root / 'elsewhere'
        coordinator_head = git_repo(coordinator)
        git_repo(elsewhere)
        os.environ['FAKE_COORDINATOR_PATH'] = str(coordinator)
        os.environ['FAKE_WORKSPACE'] = f'repo::{coordinator}'
        self.write_seats('bug-fix: codex\n')
        common = ('--spec-file', str(self.spec), '--record', str(self.record))
        panel = ('start', '--role', 'interrogate reviewers', '--index', '0', '--worktree', f'path:{coordinator}')
        # Even the first seat, before any reservation exists, must avoid the coordinator.
        self.assertEqual(self.cli(*panel, *common, cwd=elsewhere).returncode, 2)
        started = self.cli('start', '--role', 'bug-fix', '--worktree', 'current', *common, cwd=elsewhere)
        self.assertEqual(started.returncode, 0, started.stderr)
        record = json.loads(self.record.read_text())
        self.assertEqual(record['base_commit'], coordinator_head)
        entry, = record['seats']
        self.assertEqual((entry['worktree_root'], entry['worktree_head']),
                         (str(coordinator.resolve()), coordinator_head))
        self.assertEqual(self.cli(*panel, *common, cwd=elsewhere).returncode, 2)
        self.assertEqual(len(self.starts()), 1)

    def test_panel_worktrees_are_compared_by_their_git_top(self):
        (self.root / 'bin/git').unlink()
        first, second = self.root / 'adversary-a', self.root / 'adversary-b'
        for top in (first, second):
            git_repo(top)
            (top / 'src').mkdir()
        # A subfolder first and then the top, or the top first and then a subfolder.
        self.assertEqual(self.start('--worktree', f'path:{first}/src',
                                    role='interrogate reviewers', index='0'), 0)
        self.assertEqual(self.start('--worktree', f'path:{second}', index='0'), 0)
        for role in ('interrogate reviewers', 'arena runners'):
            for worktree in (f'path:{first}', f'path:{second}/src'):
                with self.subTest(role=role, worktree=worktree):
                    self.assertEqual(self.start('--worktree', worktree, role=role, index='1'), 2)
        self.assertEqual(len(self.starts()), 2)

    def test_seats_outside_a_panel_cannot_share_a_panel_worktree(self):
        self.write_seats('swarm workers: codex\nbug-fix: codex\n')
        first, second, third = (self.root / name for name in ('wt-a', 'wt-b', 'wt-c'))
        for folder in (first, second, third):
            folder.mkdir()
        self.assertEqual(self.start('--worktree', f'path:{first}', role='swarm workers',
                                    index=None), 0)
        self.assertEqual(self.start('--worktree', f'path:{first}', role='interrogate reviewers',
                                    index='1'), 2)
        self.assertEqual(self.start('--worktree', f'path:{second}', role='interrogate reviewers',
                                    index='1'), 0)
        self.assertEqual(self.start('--worktree', f'path:{second}', role='bug-fix', index=None), 2)
        # Seats outside a panel may share a worktree, as a swarm follow-up does.
        self.assertEqual(self.start('--worktree', f'path:{third}', role='swarm workers',
                                    index=None), 0)
        self.assertEqual(self.start('--worktree', f'path:{third}', role='bug-fix', index=None), 0)
        self.assertEqual(len(self.starts()), 4)

    def test_concurrent_panel_starts_launch_only_one_worker_per_directory(self):
        shared = self.home / 'adversary'
        shared.mkdir()
        gate = threading.Barrier(2)
        preflight = seats.preflight
        alias = self.root / 'same-record.json'
        alias.symlink_to(self.record)

        def checked(*args):
            problems = preflight(*args)
            gate.wait(timeout=10)
            return problems

        def launch(index):
            return seats.main(['start', '--role', 'interrogate reviewers', '--index', str(index),
                               '--record', str((self.record, alias)[index]), '--run', 'run_1',
                               '--worktree', f'path:{shared}', '--spec-file', str(self.spec)])

        with unittest.mock.patch.object(seats, 'preflight', checked), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(launch, (0, 1))), [0, 2])
        self.assertEqual(len(self.starts()), 1)
        self.assertEqual(len(json.loads(self.record.read_text())['seats']), 1)
        self.assertEqual(len(list(self.root.glob('record.*.spec.md'))), 1)
        self.assertTrue(alias.is_symlink())

    def test_agy_seat_gets_the_instructions_inline_and_no_effort(self):
        self.assertEqual(self.start('--instructions', str(self.instructions), index='2'), 0)
        [call] = self.starts()
        self.assertEqual(call[call.index('--agent') + 1], 'antigravity')
        self.assertEqual(call[call.index('--model') + 1], 'gemini-4-neon-xhigh')
        self.assertNotIn('--effort', call)
        sent = Path(call[call.index('--spec-file') + 1]).read_text()
        self.assertEqual(sent, 'Worker rules.\n\n---\n\nDo the task.\n')

    def test_fallback_retries_the_same_task_on_the_agy_fallback_seat(self):
        self.assertEqual(self.start('--fallback', '--task', 'task_9', '--retry-of', 'ctx_9',
                                    index='2', spec=False), 0)
        [call] = self.starts()
        self.assertEqual(call[call.index('--model') + 1], 'gemini-4-hydrogen-xhigh')
        self.assertEqual(call[call.index('--task') + 1:call.index('--task') + 4:2],
                         ['task_9', 'ctx_9'])
        self.assertNotIn('--spec-file', call)
        self.assertNotIn('--task-title', call)
        [entry] = json.loads(self.record.read_text())['seats']
        self.assertEqual((entry['fallback'], entry['retry_of'], entry['index']), (True, 'ctx_9', 2))

    def test_fallback_replaces_only_the_agy_seat(self):
        retry = ('--fallback', '--task', 'task_9', '--retry-of', 'ctx_9')
        self.assertEqual(self.start(*retry, index=None, spec=False), 0)
        self.assertEqual(json.loads(self.record.read_text())['seats'][0]['index'], 2)
        self.assertEqual(self.start(*retry, role='arena cross-judge pool', index=None, spec=False), 0)
        self.assertEqual(json.loads(self.record.read_text())['seats'][1]['index'], 1)
        for index in ('0', '1'):
            with self.subTest(index=index):
                self.assertEqual(self.start(*retry, index=index, spec=False), 2)
        self.write_seats('arena runners: codex, agy gemini-4-neon-xhigh, agy gemini-4-hydrogen-xhigh\n')
        self.assertEqual(self.start(*retry, index=None, spec=False), 2)
        self.assertEqual(len(self.starts()), 2)

    def test_retry_arguments_go_together(self):
        self.assertEqual(self.start('--fallback', index='2'), 2)
        for extra in (['--task', 'task_9'], ['--retry-of', 'ctx_9'],
                      ['--task', 'task_9', '--retry-of', 'ctx_9', '--spec-file', 'x']):
            with self.subTest(extra=extra):
                self.assertEqual(self.start(*extra, index='1', spec=False), 2)
        self.assertEqual(self.start(index='1', spec=False), 2)
        self.assertEqual(self.starts(), [])

    def test_judge_is_the_first_seat_from_another_vendor(self):
        self.write_seats('arena cross-judge pool: claude claude-opus-5-5 high, codex\n')
        self.assertEqual(self.start(role='arena cross-judge pool', index=None), 0)
        [call] = self.starts()
        self.assertEqual(call[call.index('--agent') + 1], 'codex')
        self.assertEqual(json.loads(self.record.read_text())['seats'][0]['index'], 1)
        self.assertEqual(self.start(role='arena cross-judge pool', index='0'), 2)
        self.assertEqual(len(self.starts()), 1)

    def test_bad_arguments_write_nothing(self):
        for extra in (['--timeout-ms', '-5'], ['--instructions', '/nowhere/worker.md']):
            with self.subTest(extra=extra):
                self.assertEqual(self.start(*extra, index='1'), 2)
        self.assertEqual(self.start(index='1', spec=False) , 2)
        self.spec.write_bytes(b'\xff\xfe not text')
        self.assertEqual(self.start(index='1'), 2)
        self.spec.unlink()
        self.assertEqual(self.start(index='1'), 2)
        self.assertEqual(self.starts(), [])
        self.assertFalse(self.record.exists())

    def test_failed_preflight_starts_nothing_and_records_nothing(self):
        del os.environ['ORCA_TERMINAL_HANDLE']
        self.assertEqual(self.start(index='1'), 2)
        self.assertEqual(self.starts(), [])
        self.assertFalse(self.record.exists())

    def test_agy_reads_outside_its_rules_are_refused(self):
        self.assertEqual(self.start('--reads', '/elsewhere', index='2'), 2)
        self.assertEqual(self.start('--reads', str(self.workspaces / 'repo/candidate-a'),
                                    index='2'), 0)

    def test_arena_names_that_reveal_the_seat_are_refused(self):
        for allowed in ('octopus-a', 'jargon', 'google-sso-a', 'flash-messages'):
            self.assertIsNone(seats.VENDOR_WORDS.search(allowed))
        for name in ('hstack-codex', 'try-gemini', 'Opus-run', 'opus_a', 'codex2'):
            with self.subTest(name=name):
                self.assertEqual(self.start('--name', name, index='1'), 2)
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(seats.main(['start', '--role', 'arena runners', '--index', '1',
                                         '--spec-file', str(self.spec), '--record',
                                         str(self.record), '--worktree', 'path:/tmp/codex-try']), 2)
        self.assertEqual(self.starts(), [])
        self.assertEqual(self.start('--name', 'candidate-b', index='1'), 0)
        # Folders above the worktree belong to the project and may say anything.
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(seats.main(['start', '--role', 'arena runners', '--index', '1',
                                         '--spec-file', str(self.spec), '--record',
                                         str(self.record), '--worktree',
                                         'path:/work/neon-db/candidate-a']), 0)
        self.assertEqual(len(self.starts()), 2)
        # interrogate's adversaries are named the same way.
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(seats.main(['start', '--role', 'interrogate reviewers', '--index', '1',
                                         '--spec-file', str(self.spec), '--record',
                                         str(self.record), '--worktree',
                                         'path:/tmp/login-codex-adversary-b']), 2)
        self.assertEqual(len(self.starts()), 2)

    def test_bad_role_refuses_its_start(self):
        self.write_seats('bug-fix: codex high\n')
        self.assertEqual(self.start(role='bug-fix'), 2)
        self.assertEqual(self.starts(), [])

    def test_missing_seat_index_is_refused(self):
        self.assertEqual(self.start(index='3'), 2)

    def test_lost_response_leaves_the_seat_unknown(self):
        os.environ['FAKE_START'] = 'garbled'
        self.assertEqual(self.start(index='1'), 3)
        [entry] = json.loads(self.record.read_text())['seats']
        self.assertEqual(entry['status'], 'unknown')
        self.assertIn('request_id', entry)

    def test_outcome_unknown_is_kept_unknown(self):
        for mode in ('outcome_unknown', 'null', 'error_code', 'timeout'):
            with self.subTest(mode=mode):
                os.environ['FAKE_START'] = mode
                self.record.unlink(missing_ok=True)
                self.assertEqual(self.start(index='1'), 3)
                [entry] = json.loads(self.record.read_text())['seats']
                self.assertEqual(entry['status'], 'unknown')
        self.assertEqual(entry['task_id'], None)

    def test_ready_worker_is_started_even_when_keep_open_fails(self):
        os.environ['FAKE_START'] = 'keep_open_failed'
        self.assertEqual(self.start('--keep-open', index='1'), 0)
        [entry] = json.loads(self.record.read_text())['seats']
        self.assertEqual((entry['status'], entry['dispatch_id']), ('started', 'ctx_1'))
        self.assertEqual(entry['warning'], 'could not keep open')
        self.assertIn('orca terminal keep-open term_1', entry['stderr'])

    def test_outcome_reads_every_value_and_only_the_workers_state(self):
        cases = [
            # An earlier code must not hide a later outcome_unknown.
            ({'ok': False, 'error': {'code': 'runtime_timeout', 'data': {
                'setup': {'status': 'skipped'}, 'recovery': {'disposition': 'outcome_unknown'}}}},
             'unknown'),
            # A nested step that is ready is not the worker.
            ({'ok': False, 'result': {'state': 'failed', 'setup': {'state': 'ready'}}}, 'failed'),
            ({'ok': False, 'error': {'code': 'bad', 'data': {'state': 'ready'}}}, 'failed'),
            # Values that are not strings are skipped, not a crash.
            ({'ok': False, 'result': {'state': {'phase': 'x'}, 'status': ['a']},
              'error': {'code': 'bad'}}, 'failed'),
            ({'ok': False, 'result': {'state': 'ready'}}, 'started'),
            # A worker Orca still starts is live, even when --keep-open then failed.
            ({'ok': True, 'result': {'state': 'starting', 'dispatchId': 'ctx_1'}}, 'started'),
        ]
        for receipt, expected in cases:
            with self.subTest(receipt=receipt):
                self.assertEqual(seats.outcome(1, receipt), expected)

    def test_spec_given_to_orca_is_private(self):
        self.assertEqual(self.start(index='1'), 0)
        [call] = self.starts()
        self.assertEqual(Path(call[call.index('--spec-file') + 1]).stat().st_mode & 0o777, 0o600)

    def test_concurrent_starts_claim_one_run(self):
        barrier = threading.Barrier(2)
        check = seats.preflight

        def synchronized(*args):
            problems = check(*args)
            barrier.wait(timeout=10)
            return problems

        def launch(run):
            return seats.main(['start', '--role', 'arena runners', '--index', '1',
                               '--record', str(self.record), '--spec-file', str(self.spec),
                               '--worktree', f'path:{self.root}/candidate-1'] + (['--run', run] if run else []))

        for runs, expected in [(('run_a', 'run_b'), [0, 2]), (('run_a', 'run_a'), [0, 0]),
                               ((None, None), [0, 0])]:
            with self.subTest(runs=runs), unittest.mock.patch.object(seats, 'preflight', synchronized):
                self.record.unlink(missing_ok=True)
                self.calls.write_text('')
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        results = list(pool.map(launch, runs))
                self.assertEqual(sorted(results), expected)
                record = json.loads(self.record.read_text())
                self.assertEqual(len(self.starts()), expected.count(0))
                self.assertEqual(len(record['seats']), len(self.starts()))
                bound_runs = [call[call.index('--run') + 1] for call in self.starts() if '--run' in call]
                self.assertEqual(bound_runs, [record['run_id']] * (1 if runs == (None, None) else expected.count(0)))
                for entry in record['seats']:
                    self.assertEqual(entry['run_id'], record['run_id'])

    def test_a_record_keeps_its_run(self):
        self.assertEqual(self.start('--run', 'run_a', index='0'), 0)
        # Without --run the next worker joins the record's Run, not the session's.
        self.assertEqual(self.start(index='1'), 0)
        second = self.starts()[1]
        self.assertEqual(second[second.index('--run') + 1], 'run_a')
        self.assertEqual(self.start('--run', 'run_b', index='1'), 2)
        self.assertEqual(len(self.starts()), 2)
        self.record.write_text('[]')
        self.assertEqual(self.start(index='1'), 2)
        self.assertEqual(len(self.starts()), 2)

    def test_unknown_first_run_still_requires_recovery(self):
        os.environ['FAKE_START'] = 'garbled'
        self.assertEqual(self.start(index='1'), 3)
        self.assertEqual(self.start(index='0'), 2)
        self.assertEqual(len(self.starts()), 1)

    def test_given_run_survives_a_lost_response(self):
        os.environ['FAKE_START'] = 'garbled'
        self.assertEqual(self.start('--run', 'run_known', index='1'), 3)
        record = json.loads(self.record.read_text())
        self.assertEqual((record['run_id'], record['seats'][0]['run_id']), ('run_known', 'run_known'))

    def test_failed_start_is_recorded_with_its_stage(self):
        os.environ['FAKE_START'] = 'failed'
        self.assertEqual(self.start(index='1'), 1)
        [entry] = json.loads(self.record.read_text())['seats']
        self.assertEqual((entry['status'], entry['stage']), ('failed', 'agent_readiness'))

    def test_seats_share_one_record(self):
        self.assertEqual(self.start(index='0'), 0)
        self.assertEqual(self.start(index='1'), 0)
        record = json.loads(self.record.read_text())
        self.assertEqual([e['seat']['cli'] for e in record['seats']], ['claude', 'codex'])
        self.assertEqual(len({e['request_id'] for e in record['seats']}), 2)


READY = {'dispatchId': 'ctx_2', 'taskId': 'task_2', 'runId': 'run_1', 'state': 'ready',
         'terminal': 'term_2'}
FAILED = {'dispatchId': 'ctx_2', 'taskId': 'task_2', 'runId': 'run_1', 'state': 'failed',
          'failedStage': 'agent_readiness'}
# Orca still waits for the worker's agent; it reads this start as a live worker.
STARTING = {'dispatchId': 'ctx_2', 'taskId': 'task_2', 'runId': 'run_1', 'state': 'starting'}
UNSETTLED = {'dispatchId': 'ctx_3', 'taskId': 'task_3', 'runId': 'run_1', 'state': 'outcome_unknown'}


class UnknownStartTests(Fixture):
    """A start whose outcome is unknown may have started a worker, so no start goes around it."""

    def lose_seat_one(self):
        """Seat 0 starts and makes the Run; seat 1 loses its response. Seat 1's request id."""
        self.assertEqual(self.start(index='0'), 0)
        os.environ['FAKE_START'] = 'garbled'
        self.assertEqual(self.start(index='1'), 3)
        os.environ['FAKE_START'] = 'ready'
        return json.loads(self.record.read_text())['seats'][1]['request_id']

    def keep_receipt(self, receipt):
        os.environ['FAKE_REQUEST'] = 'completed'
        os.environ['FAKE_RECEIPT'] = json.dumps(receipt)

    def test_unknown_seat_gets_no_new_request_once_the_record_has_a_run(self):
        lost = self.lose_seat_one()
        code, output = self.start_output(index='1')
        self.assertEqual(code, 2)
        self.assertEqual(len(self.starts()), 2)
        self.assertEqual(output.splitlines()[-1], f'HSTACK_START status=refused exit=2 request={lost}')
        # It asked Orca about the earlier request instead.
        self.assertEqual([call[call.index('--request') + 1] for call in self.orca_calls('request-show')],
                         [lost, lost])
        record = json.loads(self.record.read_text())
        self.assertEqual([(e['index'], e['status']) for e in record['seats']],
                         [(0, 'started'), (1, 'unknown')])
        # Another seat of the Run still starts.
        self.assertEqual(self.start(index='2'), 0)
        self.assertEqual(len(self.starts()), 3)

    def test_unknown_panel_seat_only_blocks_recovery_of_its_own_seat(self):
        request = self.lose_seat_one()
        self.assertEqual(self.start('--race', '--worktree', 'current', index='1'), 0)
        self.assertEqual(len(self.starts()), 3)
        code, output = self.start_output(index='1')
        self.assertEqual(code, 2)
        self.assertIn(f'request={request}', output)
        self.assertEqual(len(self.starts()), 3)

    def test_unknown_legacy_arena_seat_without_a_race_flag_still_needs_recovery(self):
        request = self.lose_seat_one()
        record = json.loads(self.record.read_text())
        del record['seats'][1]['race']
        self.record.write_text(json.dumps(record))
        code, output = self.start_output('--race', '--worktree', 'current', index='1')
        self.assertEqual(code, 2)
        self.assertIn(f'request={request}', output)
        self.assertEqual(len(self.starts()), 2)

    def test_unknown_fallback_gets_no_second_fallback(self):
        retry = ('--fallback', '--task', 'task_9', '--retry-of', 'ctx_9')
        self.assertEqual(self.start(index='0'), 0)
        os.environ['FAKE_START'] = 'garbled'
        self.assertEqual(self.start(*retry, index='2', spec=False), 3)
        os.environ['FAKE_START'] = 'ready'
        self.assertEqual(self.start(*retry, index='2', spec=False), 2)
        self.assertEqual(len(self.starts()), 2)

    def test_unknown_seat_takes_the_receipt_orca_kept_and_starts_nothing(self):
        for receipt, status in ((READY, 'started'), (FAILED, 'failed')):
            with self.subTest(status=status):
                self.record.unlink(missing_ok=True)
                self.calls.write_text('')
                os.environ.pop('FAKE_REQUEST', None)
                lost = self.lose_seat_one()
                self.keep_receipt(receipt)
                code, output = self.start_output(index='1')
                self.assertEqual((code, len(self.starts())), (2, 2))
                self.assertEqual(output.splitlines()[-1],
                                 f'HSTACK_START status=refused exit=2 request={lost}')
                entry = json.loads(self.record.read_text())['seats'][1]
                self.assertEqual((entry['request_id'], entry['status'], entry['dispatch_id'],
                                  entry['recovered']), (lost, status, 'ctx_2', 'request-show'))
                # Settled, the seat takes a new request when start is asked again.
                self.assertEqual(self.start(index='1'), 0)
                self.assertEqual(len(self.starts()), 3)

    def test_first_lost_start_gives_the_record_its_run_from_orca(self):
        os.environ['FAKE_START'] = 'garbled'
        self.assertEqual(self.start(index='1'), 3)
        os.environ['FAKE_START'] = 'ready'
        self.keep_receipt(READY)
        self.assertEqual(self.start(index='0'), 2)
        self.assertEqual(json.loads(self.record.read_text())['run_id'], 'run_1')
        self.assertEqual(self.start(index='0'), 0)
        last = self.starts()[-1]
        self.assertEqual(last[last.index('--run') + 1], 'run_1')

    def test_record_holds_the_start_as_starting_until_its_deadline(self):
        seen = self.root / 'seen.json'
        os.environ['FAKE_SEEN'] = str(seen)
        self.assertEqual(self.start('--timeout-ms', '60000', index='1'), 0)
        [during] = json.loads(seen.read_text())['seats']
        requested = datetime.datetime.fromisoformat(during['requested'])
        deadline = datetime.datetime.fromisoformat(during['deadline'])
        # The call's wait (60 s plus Orca's 120 s) and the time to write the answer.
        self.assertEqual((during['status'], (deadline - requested).total_seconds(), during['pid']),
                         ('starting', 300, os.getpid()))
        [after] = json.loads(self.record.read_text())['seats']
        self.assertEqual(after['status'], 'started')

    def test_a_start_still_starting_blocks_its_seat_only_after_its_deadline(self):
        moment = datetime.datetime.now(datetime.timezone.utc)
        later = (moment + datetime.timedelta(minutes=10)).isoformat(timespec='seconds')
        earlier = (moment - datetime.timedelta(minutes=1)).isoformat(timespec='seconds')
        ended = subprocess.Popen([sys.executable, '-c', ''])
        ended.wait()
        alive = os.getpid()
        # A start whose process ended can no longer answer, deadline or not. The last
        # case is a record written before starts were marked starting.
        for status, deadline, pid, code in (('starting', later, alive, 0),
                                            ('starting', later, ended.pid, 2),
                                            ('starting', earlier, alive, 2),
                                            ('starting', None, alive, 2), ('unknown', None, None, 2)):
            with self.subTest(status=status, deadline=deadline, pid=pid):
                self.record.unlink(missing_ok=True)
                self.calls.write_text('')
                self.assertEqual(self.start(index='0'), 0)
                record = json.loads(self.record.read_text())
                earlier_start = {'request_id': '0b7f7a52-7a3c-4f43-9d0f-3c3a8d1d2e11',
                                 'role': 'arena runners', 'index': 1, 'fallback': False,
                                 'run_id': 'run_1', 'requested': moment.isoformat(timespec='seconds'),
                                 'status': status}
                if deadline:
                    earlier_start['deadline'] = deadline
                if pid:
                    earlier_start['pid'] = pid
                record['seats'].append(earlier_start)
                self.record.write_text(json.dumps(record))
                self.assertEqual(self.start(index='1'), code)
                self.assertEqual(len(self.starts()), 1 + (code == 0))
                kept = json.loads(self.record.read_text())['seats'][1]['status']
                # One cut off before its answer is unknown from then on.
                self.assertEqual(kept, 'starting' if code == 0 else 'unknown')

    def test_call_that_ends_without_an_answer_leaves_its_seat_unknown(self):
        call = subprocess.run

        def ending(error):
            def run(command, *args, **kwargs):
                if command[:3] == ['orca', 'orchestration', 'worker-start']:
                    raise error
                return call(command, *args, **kwargs)
            return run

        for error in (subprocess.TimeoutExpired('orca', 900), OSError('orca is gone'),
                      KeyboardInterrupt()):
            with self.subTest(error=type(error).__name__):
                self.record.unlink(missing_ok=True)
                self.calls.write_text('')
                self.assertEqual(self.start(index='0'), 0)
                with unittest.mock.patch.object(seats.subprocess, 'run', side_effect=ending(error)):
                    code, output = self.start_output(index='1')
                lost = json.loads(self.record.read_text())['seats'][1]
                self.assertEqual((code, lost['status']), (3, 'unknown'))
                self.assertEqual(output.splitlines()[-1],
                                 f'HSTACK_START status=unknown exit=3 request={lost["request_id"]}')
                self.assertEqual(self.start(index='1'), 2)
                self.assertEqual(len(self.starts()), 1)

    def test_a_worker_orca_still_starts_is_live_in_its_answer_and_in_recovery(self):
        for path, code in (('answer', 0), ('recovery', 2)):
            with self.subTest(path=path):
                self.record.unlink(missing_ok=True)
                self.calls.write_text('')
                os.environ.pop('FAKE_REQUEST', None)
                os.environ['FAKE_START'] = 'ready'
                if path == 'answer':
                    self.assertEqual(self.start(index='0'), 0)
                    os.environ['FAKE_START'] = 'garbled'
                else:
                    self.lose_seat_one()
                self.keep_receipt(STARTING)
                self.assertEqual(self.start(index='1'), code)
                os.environ['FAKE_START'] = 'ready'
                entry = json.loads(self.record.read_text())['seats'][1]
                self.assertEqual((entry['status'], entry['dispatch_id'], entry['task_id']),
                                 ('started', 'ctx_2', 'task_2'))

    def test_ids_orca_kept_are_recorded_while_the_outcome_stays_unknown(self):
        for path, code in (('answer', 3), ('recovery', 2)):
            with self.subTest(path=path):
                self.record.unlink(missing_ok=True)
                self.calls.write_text('')
                os.environ.pop('FAKE_REQUEST', None)
                os.environ['FAKE_START'] = 'ready'
                if path == 'answer':
                    self.assertEqual(self.start(index='0'), 0)
                    os.environ['FAKE_START'] = 'garbled'
                else:
                    self.lose_seat_one()
                self.keep_receipt(UNSETTLED)
                self.assertEqual(self.start(index='1'), code)
                os.environ['FAKE_START'] = 'ready'
                entry = json.loads(self.record.read_text())['seats'][1]
                self.assertEqual((entry['status'], entry['dispatch_id'], entry['task_id']),
                                 ('unknown', 'ctx_3', 'task_3'))

    def test_call_that_times_out_reads_the_receipt_orca_kept(self):
        call = subprocess.run

        def timing_out(command, *args, **kwargs):
            if command[:3] == ['orca', 'orchestration', 'worker-start']:
                raise subprocess.TimeoutExpired('orca', 900)
            return call(command, *args, **kwargs)

        self.keep_receipt(READY)
        with unittest.mock.patch.object(seats.subprocess, 'run', side_effect=timing_out):
            self.assertEqual(self.start(index='1'), 0)
        [entry] = json.loads(self.record.read_text())['seats']
        self.assertEqual((entry['status'], entry['dispatch_id']), ('started', 'ctx_2'))
        self.assertEqual(len(self.orca_calls('request-show')), 1)

    def test_recovery_needs_no_check_for_a_new_worker(self):
        lost = self.lose_seat_one()
        # Seat 1 runs on codex, which Orca no longer offers.
        os.environ['FAKE_AGENTS'] = 'claude,antigravity'
        self.keep_receipt(READY)
        code, output = self.start_output(index='1')
        self.assertEqual((code, output.splitlines()[-1]),
                         (2, f'HSTACK_START status=refused exit=2 request={lost}'))
        self.assertEqual(json.loads(self.record.read_text())['seats'][1]['status'], 'started')
        # A new worker on that seat still needs the checks.
        code, output = self.start_output(index='1')
        self.assertEqual((code, output.splitlines()[-1]),
                         (2, 'HSTACK_START status=refused exit=2 request=none'))
        self.assertEqual(len(self.starts()), 2)

    def test_another_runs_start_leaves_the_record_alone(self):
        self.lose_seat_one()
        self.keep_receipt(READY)
        before, asked = self.record.read_text(), len(self.orca_calls('request-show'))
        code, output = self.start_output('--run', 'run_other', index='1')
        self.assertEqual((code, output.splitlines()[-1]),
                         (2, 'HSTACK_START status=refused exit=2 request=none'))
        self.assertEqual((self.record.read_text(), len(self.orca_calls('request-show'))),
                         (before, asked))

    def test_recovery_needs_no_spec_file(self):
        lost = self.lose_seat_one()
        self.keep_receipt(READY)
        # The spec that started it may be gone by the time the start is recovered.
        self.spec.unlink()
        code, output = self.start_output(index='1')
        self.assertEqual((code, output.splitlines()[-1]),
                         (2, f'HSTACK_START status=refused exit=2 request={lost}'))
        self.assertEqual(json.loads(self.record.read_text())['seats'][1]['status'], 'started')

    def test_a_pending_start_keeps_the_dispatch_orca_accepted(self):
        for path, code in (('answer', 3), ('recovery', 2)):
            with self.subTest(path=path):
                self.record.unlink(missing_ok=True)
                self.calls.write_text('')
                os.environ.pop('FAKE_REQUEST', None)
                os.environ['FAKE_START'] = 'ready'
                if path == 'answer':
                    self.assertEqual(self.start(index='0'), 0)
                    os.environ['FAKE_START'] = 'garbled'
                else:
                    self.lose_seat_one()
                os.environ.update(FAKE_REQUEST='pending',
                                  FAKE_RECEIPT=json.dumps({'accepted': {'dispatchId': 'ctx_4'}}))
                self.assertEqual(self.start(index='1'), code)
                os.environ['FAKE_START'] = 'ready'
                entry = json.loads(self.record.read_text())['seats'][1]
                self.assertEqual((entry['status'], entry['dispatch_id']), ('unknown', 'ctx_4'))

    def test_deadline_counts_from_when_the_request_is_written(self):
        class Clock(datetime.datetime):
            ahead = datetime.timedelta(0)

            @classmethod
            def now(cls, tz=None):
                return datetime.datetime.now(tz) + cls.ahead

        locked = seats.locked

        @contextlib.contextmanager
        def slow_binding(path):
            with locked(path):
                # Another start held the binding lock for 400 seconds.
                if path.name.endswith('.binding'):
                    Clock.ahead += datetime.timedelta(seconds=400)
                yield

        seen = self.root / 'seen.json'
        os.environ['FAKE_SEEN'] = str(seen)
        clock = types.SimpleNamespace(datetime=Clock, timezone=datetime.timezone,
                                      timedelta=datetime.timedelta)
        with unittest.mock.patch.object(seats, 'datetime', clock), \
                unittest.mock.patch.object(seats, 'locked', slow_binding):
            self.assertEqual(self.start('--timeout-ms', '1000', index='1'), 0)
            [during] = json.loads(seen.read_text())['seats']
            # While its call runs, a start of the same seat must not read it as cut off.
            self.assertFalse(seats.unconfirmed(during))

    def test_failed_seat_starts_again(self):
        os.environ['FAKE_START'] = 'failed'
        self.assertEqual(self.start(index='1'), 1)
        os.environ['FAKE_START'] = 'ready'
        self.assertEqual(self.start(index='1'), 0)
        self.assertEqual(len(self.starts()), 2)

    def test_lost_answer_is_read_from_the_receipt_orca_kept(self):
        # Orca reads its receipt after a timeout only for a start without --retry-request.
        os.environ['FAKE_START'] = 'timeout'
        self.keep_receipt(READY)
        self.assertEqual(self.start(index='1'), 0)
        [entry] = json.loads(self.record.read_text())['seats']
        self.assertEqual((entry['status'], entry['dispatch_id'], entry['recovered']),
                         ('started', 'ctx_2', 'request-show'))
        self.assertEqual(len(self.starts()), 1)


class AfterTheAnswerTests(Fixture):
    """Once Orca answered, a worker may run, so no failure after that reads as "did not start"."""

    def test_record_that_cannot_be_written_after_the_answer_is_unknown(self):
        orca = self.root / 'bin/orca'
        orca.write_text(orca.read_text().replace(
            "    mode = os.environ.get('FAKE_START', 'ready')\n",
            "    mode = os.environ.get('FAKE_START', 'ready')\n"
            "    record.write_text('{\"seats\": [ edited by hand')\n"))
        result = subprocess.run([sys.executable, str(SCRIPT), 'start', '--role', 'arena runners',
                                 '--index', '1', '--spec-file', str(self.spec),
                                 '--record', str(self.record), '--worktree', f'path:{self.root}/candidate-1'],
                                capture_output=True, text=True,
                                env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
        [call] = self.starts()
        request = call[call.index('--retry-request') + 1]
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertEqual(result.stdout.splitlines()[-1],
                         f'HSTACK_START status=unknown exit=3 request={request}')
        self.assertIn(request, result.stderr)

    def test_output_that_cannot_be_written_after_the_answer_is_unknown(self):
        class Closed(io.StringIO):
            def write(self, text):
                raise BrokenPipeError(32, 'Broken pipe')

        with contextlib.redirect_stdout(Closed()), contextlib.redirect_stderr(io.StringIO()):
            code = seats.main(['start', '--role', 'arena runners', '--index', '1',
                               '--spec-file', str(self.spec), '--record', str(self.record),
                               '--worktree', f'path:{self.root}/candidate-1'])
        self.assertEqual(code, 3)
        [entry] = json.loads(self.record.read_text())['seats']
        self.assertEqual(entry['status'], 'started')

    def test_stdout_that_takes_no_writes_after_the_answer_still_exits_3(self):
        readonly = self.root / 'readonly'
        readonly.write_text('')
        with open(readonly, 'rb') as stdout:
            result = subprocess.run([sys.executable, str(SCRIPT), 'start', '--role', 'arena runners',
                                     '--index', '1', '--spec-file', str(self.spec),
                                     '--record', str(self.record), '--worktree', f'path:{self.root}/candidate-1'],
                                    stdout=stdout, stderr=subprocess.PIPE, text=True,
                                    env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
        self.assertEqual(result.returncode, 3, result.stderr)
        [entry] = json.loads(self.record.read_text())['seats']
        self.assertEqual(entry['status'], 'started')

    def test_closed_stdout_keeps_the_outcome(self):
        command = ' '.join(f"'{word}'" for word in (
            sys.executable, str(SCRIPT), 'start', '--role', 'arena runners', '--index', '1',
            '--spec-file', str(self.spec), '--record', str(self.record), '--worktree',
            f'path:{self.root}/candidate-1'))
        result = subprocess.run(['sh', '-c', command + ' 1>&-'], capture_output=True, text=True,
                                env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
        self.assertEqual(result.returncode, 0, result.stderr)
        [entry] = json.loads(self.record.read_text())['seats']
        self.assertEqual(entry['status'], 'started')
        # Files opened while fd 1 was free took no output.
        self.assertEqual(Path(entry['spec']).read_text(), 'Do the task.\n')

    def test_last_line_names_the_outcome_and_the_request(self):
        for mode, code, status in (('ready', 0, 'started'), ('failed', 1, 'failed'),
                                   ('garbled', 3, 'unknown')):
            with self.subTest(mode=mode):
                self.record.unlink(missing_ok=True)
                os.environ['FAKE_START'] = mode
                got, output = self.start_output(index='1')
                call = self.starts()[-1]
                request = call[call.index('--retry-request') + 1]
                self.assertEqual((got, output.splitlines()[-1]),
                                 (code, f'HSTACK_START status={status} exit={code} request={request}'))
        # Refused before a request was written, by start or by its argument parser.
        self.assertEqual(self.start_output(index='3'),
                         (2, 'HSTACK_START status=refused exit=2 request=none\n'))
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit) as stop:
            seats.main(['start', '--role', 'arena runners'])
        self.assertEqual((stop.exception.code, output.getvalue()),
                         (2, 'HSTACK_START status=refused exit=2 request=none\n'))



class RoutingTests(Fixture):
    def test_omitted_roles_follow_host_without_materializing_budget(self):
        self.write_seats('# budget: large (xhigh)\n')
        path = self.home / '.config/hstack/seats.md'
        for host in ('claude', 'codex'):
            defaults = json.loads(self.cli('--host', host, 'seats', '--defaults').stdout)
            self.assertEqual(defaults, json.loads(self.cli('--host', host, 'seats').stdout))
            for role in seats.SINGLE:
                if role == 'agy fallback':
                    self.assertEqual(defaults[role]['seats'][0]['cli'], 'agy')
                    continue
                seat = {'cli': host, 'model': None, 'effort': None}
                self.assertEqual(defaults[role], {'source': 'default', 'seats': [seat]})
                route = self.cli('--host', host, 'route', '--role', role, '--native-available')
                self.assertEqual(json.loads(route.stdout), dict(executor='native', host=host,
                                 parallel=False, source='default', seat=seat, selection='inherit'))
                reservation = self.cli('--host', host, 'native-reserve', '--role', role,
                                       '--record', str(self.record), '--path', str(self.root),
                                       '--read-only', '--unit', host + role)
                entry = json.loads(reservation.stdout)
                self.assertEqual((entry['seat'], entry['source'], entry['selection']),
                                 (seat, 'default', 'inherit'))
        self.assertEqual(path.read_text(), '# budget: large (xhigh)\n')

    def test_file_selection_requires_only_the_requested_overrides(self):
        for host, model in [('claude', 'claude-opus-5-5'), ('codex', 'gpt-6.3-astra')]:
            self.write_seats(f'swarm workers: {host} {model} xhigh\n')
            route = ['--host', host, 'route', '--role', 'swarm workers', '--native-available']
            reserve = ['--host', host, 'native-reserve', '--role', 'swarm workers', '--unit', host,
                       '--path', str(self.root), '--read-only', '--record', str(self.record)]
            for flags in ([], ['--native-model'], ['--native-effort']):
                for command in (route, reserve):
                    result = self.cli(*command, *flags)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn('cannot honor explicit', result.stderr)
            for command in (route, reserve):
                result = self.cli(*command, '--native-model', '--native-effort')
                self.assertEqual(result.returncode, 0, result.stderr)
                entry = json.loads(result.stdout)
                self.assertEqual((entry['source'], entry['selection']), ('file', 'explicit'))
                self.assertEqual(entry['seat'], dict(cli=host, model=model, effort='xhigh'))
            self.write_seats(f'swarm workers: {host} {model}\n')
            self.assertEqual(self.cli(*route, '--native-model').returncode, 0)
        self.write_seats('swarm workers: codex\n')
        self.assertEqual(json.loads(self.cli(*route).stdout)['source'], 'file')
        self.assertEqual(self.cli(*route[:-1]).returncode, 2)
        self.write_seats('swarm workers: claude\n')
        self.assertNotEqual(self.cli('validate', '--offline').returncode, 0)

    def test_verification_refuses_index_flags_that_hide_edits(self):
        (self.root / 'bin/git').unlink()
        repo, sibling = self.root / 'repo', self.root / 'verification'
        git_repo(repo)
        tracked = 'tracked.txt'
        (repo / tracked).write_text('original')
        subprocess.run(['git', '-C', str(repo), 'add', tracked], check=True)
        subprocess.run(['git', '-C', str(repo), '-c', 'user.name=Fixture', '-c',
                        'user.email=fixture@example.test', 'commit', '-qm', 'tracked'], check=True)
        sha = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD'], text=True).strip()
        subprocess.run(['git', '-C', str(repo), 'worktree', 'add', '-q', '--detach',
                        str(sibling), sha], check=True)
        git = ['git', '-C', str(sibling)]
        args = ['native-reserve', '--role', 'bug-fix', '--record', str(self.record),
                '--unit', 'check', '--path', str(sibling), '--read-only', '--verify-commit', sha]
        for flag in ('assume-unchanged', 'skip-worktree'):
            with self.subTest(flag=flag):
                subprocess.run([*git, 'update-index', '--' + flag, tracked], check=True)
                (sibling / tracked).write_text('hidden change')
                self.assertEqual(subprocess.check_output([*git, 'status', '--porcelain']), b'')
                result = self.cli(*args, cwd=repo)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(flag, result.stderr)
                self.assertFalse(self.record.exists())
                (sibling / tracked).write_text('original')
                subprocess.run([*git, 'update-index', '--no-' + flag, tracked], check=True)
        self.assertEqual(self.cli(*args, cwd=repo).returncode, 0)

    def test_commit_checks_need_exclusive_clean_checkout_at_requested_head(self):
        (self.root / 'bin/git').unlink()
        repo, sibling = self.root / 'repo', self.root / 'sibling'
        sha = git_repo(repo)
        subprocess.run(['git', '-C', str(repo), 'worktree', 'add', '-q', '--detach',
                        str(sibling), sha], check=True)
        route = ['route', '--role', 'bug-fix', '--native-available', '--parallel',
                 '--read-only', '--verify-commit', sha]
        self.assertEqual(self.cli(*route).returncode, 2)
        self.assertTrue(json.loads(self.cli(*route, '--isolated').stdout)['parallel'])

        def reserve(path, unit, *flags):
            return self.cli('native-reserve', '--role', 'bug-fix', '--record', str(self.record),
                            '--unit', unit, '--path', str(path), '--read-only', *flags, cwd=repo)
        verify = ['--verify-commit', sha]
        self.assertEqual(reserve(repo, 'a', *verify).returncode, 2)
        self.assertEqual(reserve(sibling, 'a', '--verify-commit', '0' * 40).returncode, 2)
        dirty = sibling / 'extra'
        dirty.touch()
        self.assertEqual(reserve(sibling, 'a', *verify).returncode, 2)
        dirty.unlink()
        result = reserve(sibling, 'a', *verify)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['verify_commit'], sha)
        self.assertEqual(reserve(sibling, 'b').returncode, 2)

    def test_both_hosts_route_locally_without_orca(self):
        del os.environ['ORCA_TERMINAL_HANDLE']
        (self.root / 'bin/orca').unlink()
        for host in ('claude', 'codex'):
            def route(*args):
                return self.cli('--host', host, 'route', *args)
            direct = route()
            self.assertEqual(json.loads(direct.stdout)['executor'], 'direct')
            task = ['--role', 'bug-fix', '--parallel']
            self.assertEqual(json.loads(route(*task).stdout)['executor'], 'direct')
            self.assertEqual(route(*task, '--required').returncode, 2)
            task.append('--native-available')
            for flags, expected in [([], False), (['--read-only'], True), (['--isolated'], True)]:
                selected = json.loads(route(*task, *flags).stdout)
                self.assertEqual((selected['executor'], selected['parallel']), ('native', expected))
            panel = route('--role', 'arena runners', '--index', '1', '--native-available')
            self.assertEqual(json.loads(panel.stdout)['executor'], 'orca')
        self.assertEqual(self.calls.read_text(), '')

    def test_explicit_foreign_vendor_and_required_agents_never_fall_back(self):
        self.write_seats('bug-fix: claude claude-opus-5-5 high\n')
        result = self.cli('--host', 'codex', 'route', '--role', 'bug-fix', '--native-available')
        self.assertEqual(json.loads(result.stdout)['executor'], 'orca')
        self.assertEqual(self.cli('route', '--role', 'bug-fix').returncode, 2)
        self.assertEqual(self.cli('route', '--required').returncode, 2)


class WorkflowTests(Fixture):
    def test_claude_context_suffix_preserves_acceptance_and_first_evidence(self):
        base = 'claude-opus-5-5'
        extended = base + '[1m]'
        for first, repeat, late in [(extended, base, False), (extended, base, True),
                                    (base, extended, True)]:
            with self.subTest(first=first, late=late):
                self.record = self.root / f'{first}-{late}.json'
                self.write_seats(f'bug-fix: claude {base} xhigh\n')
                entry = json.loads(self.reserve('work', self.root, 'claude',
                                                '--native-model', '--native-effort').stdout)
                key = ['--record', str(self.record), '--attempt', entry['attempt_id']]
                confirm = ['native-confirm', *key, '--worker', 'worker']

                def accept_and_close():
                    self.assertEqual(self.cli('finish', *key, '--accepted', '1', '--rejected', '0',
                                              '--reason', 'verified').returncode, 0)
                    self.assertEqual(self.cli('close-run', '--record', str(self.record)).returncode, 0)

                self.assertEqual(self.cli(*confirm).returncode, 0)
                if late:
                    accept_and_close()
                self.assertEqual(self.cli(*confirm, '--observed-model', first,
                                          '--observed-from', 'resolvedModel').returncode, 0)
                data = json.loads(self.record.read_text())
                self.assertEqual(data['seats'][0]['observed']['model'],
                                 {'value': first, 'from': 'resolvedModel', 'comparison': 'MATCH'})
                if late:
                    self.assertIn('completed', data)
                    self.assertNotIn('invalidated_outcome', data['seats'][0])
                else:
                    accept_and_close()
                before = self.record.read_bytes()
                self.assertEqual(self.cli(*confirm, '--observed-model', repeat,
                                          '--observed-from', 'second source').returncode, 0)
                self.assertEqual(self.cli(*confirm, '--observed-model', 'claude-opus-5[1m]',
                                          '--observed-from', 'conflict').returncode, 2)
                self.assertEqual(self.record.read_bytes(), before)

    def test_only_claude_model_context_suffix_is_ignored(self):
        for host, requested, actual, expected in [
                ('claude', 'claude-opus-5-5[1m]', 'claude-opus-5-5', 'MATCH'),
                ('claude', 'claude-opus-5-5', 'claude-opus-5[1m]', 'MISMATCH'),
                ('claude', 'claude-opus-5-5', 'claude-opus-5-5[other]', 'MISMATCH'),
                ('claude', 'claude-haiku-4-5', 'claude-haiku-4-5-20251001', 'MISMATCH'),
                ('codex', 'gpt-6.3-astra', 'gpt-6.3-astra[1m]', 'MISMATCH')]:
            with self.subTest(actual=actual):
                entry = dict(host=host, seat=dict(model=requested, effort='high'))
                args = types.SimpleNamespace(worker='w', observed_model=actual,
                                             observed_effort='high[1m]', observed_from='fixture')
                seats.record_observations(entry, args)
                self.assertEqual(entry['observed']['model']['comparison'], expected)
                self.assertEqual(entry['observed']['effort']['comparison'], 'MISMATCH')
        entry = {'host': 'claude', 'seat': {'model': 'claude-opus-5-5'},
                 'observed': {'model': {'value': 'claude-opus-5-5[1m]', 'from': 'first',
                                        'comparison': 'MISMATCH'}}}
        args = types.SimpleNamespace(worker='w', observed_model='claude-opus-5-5',
                                     observed_effort=None, observed_from='second')
        seats.record_observations(entry, args)
        self.assertEqual(entry['observed']['model'], {'value': 'claude-opus-5-5[1m]',
                                                     'from': 'first', 'comparison': 'MATCH'})
        for alias in ('opus[1m]', 'sonnet[1m]'):
            args = types.SimpleNamespace(worker='w', observed_model=alias,
                                         observed_effort=None, observed_from='fixture')
            with self.assertRaisesRegex(ValueError, 'alias'):
                seats.record_observations({'host': 'claude', 'seat': {}}, args)

    def test_mismatch_invalidates_acceptance_even_after_close(self):
        self.write_seats('bug-fix: codex gpt-6.3-astra high\n')
        folder = seats.state_dir()
        folder.mkdir(parents=True)
        for when, field in [('before-finish', 'model'), ('after-finish', 'effort'),
                            ('after-close', 'model'), ('legacy', 'effort')]:
            with self.subTest(when=when):
                self.record = folder / f'{when}.json'
                result = self.reserve('work', self.root, 'codex', '--native-model', '--native-effort')
                key = ['--record', str(self.record), '--attempt', json.loads(result.stdout)['attempt_id']]
                confirm = ['--host', 'codex', 'native-confirm', *key, '--worker', 'child']
                accept = ['finish', *key, '--accepted', '1', '--rejected', '0', '--reason', 'used']
                reject = ['finish', *key, '--accepted', '0', '--rejected', '1', '--reason', 'wrong seat']
                close = ['close-run', '--record', str(self.record)]
                mismatch = [*confirm, '--observed-' + field, 'other', '--observed-from', 'metadata']
                self.assertEqual(self.cli(*confirm).returncode, 0)
                if when != 'before-finish':
                    self.assertEqual(self.cli(*accept).returncode, 0)
                if when in ('after-close', 'legacy'):
                    self.assertEqual(self.cli(*close).returncode, 0)
                    data = json.loads(self.record.read_text())
                    data['completed'] = '2020-01-01T00:00:00+00:00'
                    if when == 'legacy':
                        data['seats'][0]['observed'] = {field: {'value': 'other', 'comparison': 'MISMATCH'}}
                    self.record.write_text(json.dumps(data))
                if when != 'legacy':
                    self.assertEqual(self.cli(*mismatch).returncode, 0)
                if when == 'after-close':
                    self.assertNotIn('completed', json.loads(self.record.read_text()))
                    self.assertEqual(self.reserve('new', self.root, 'codex',
                                                  '--native-model', '--native-effort').returncode, 2)
                    self.assertEqual(self.start('--unit', 'new'), 2)
                    self.assertFalse(self.starts())
                self.assertEqual(self.cli(*accept).returncode, 2)
                self.assertEqual(self.cli(*close).returncode, 2)
                self.assertEqual(self.cli('prune', '--older-than', '1').returncode, 0)
                self.assertTrue(self.record.exists())
                self.assertEqual(self.cli(*reject).returncode, 0)
                self.assertEqual(self.cli(*mismatch).returncode, 0)
                self.assertEqual(self.cli(*close).returncode, 0)
                final = json.loads(self.record.read_text())
                worker = final['seats'][0]
                self.assertEqual(worker['outcome']['accepted'], 0)
                if when != 'before-finish':
                    self.assertEqual(worker['invalidated_outcome']['reason'], 'used')
                if when in ('after-close', 'legacy'):
                    self.assertNotEqual(final['completed'], final['invalidated_completion'])

    def test_observations_can_arrive_after_finish_without_overwriting_evidence(self):
        entry = json.loads(self.reserve('work').stdout)
        key = ['--record', str(self.record), '--attempt', entry['attempt_id']]
        confirm = ['--host', 'codex', 'native-confirm', *key, '--worker', 'child']
        self.assertEqual(self.cli(*confirm).returncode, 0)
        saved = json.loads(self.record.read_text())['seats'][0]
        self.assertNotIn('observed', saved)
        self.assertEqual(self.cli(*confirm, '--observed-model', 'gpt').returncode, 2)
        self.assertEqual(self.cli(*confirm, '--observed-model', 'gpt',
                                  '--observed-from', 'worker').returncode, 0)
        self.assertEqual(self.cli('finish', *key, '--reason', 'checked',
                                  '--accepted', '1', '--rejected', '0').returncode, 0)
        args = ['--observed-effort', 'ultra', '--observed-from', 'turn_context']
        self.assertEqual(self.cli(*confirm, *args).returncode, 0)
        before = self.record.read_bytes()
        updated = json.loads(before)['seats'][0]
        self.assertEqual(updated['confirmed'], saved['confirmed'])
        self.assertEqual(updated['observed']['effort']['value'], 'ultra')
        self.assertEqual(updated['observed']['model']['from'], 'worker')
        self.assertEqual(self.cli(*confirm, *args).returncode, 0)
        self.assertEqual(self.cli(*confirm[:-1], 'other', *args).returncode, 2)
        self.assertEqual(self.cli(*confirm, '--observed-effort', 'low',
                                  '--observed-from', 'other').returncode, 2)
        self.assertEqual(self.record.read_bytes(), before)

    def test_explicit_mismatch_keeps_actual_worker_and_raw_effort(self):
        self.write_seats('bug-fix: claude claude-opus-5-5 xhigh\n')
        entry = json.loads(self.reserve('work', self.root, 'claude',
                                        '--native-model', '--native-effort').stdout)
        key = ['--record', str(self.record), '--attempt', entry['attempt_id']]
        flags = ['--observed-model', 'claude-opus-5-4', '--observed-effort', 'max',
                 '--observed-from', 'worker metadata']
        self.assertEqual(self.cli('native-confirm', *key, '--failed', *flags).returncode, 2)
        self.assertEqual(self.cli('native-confirm', *key, '--worker', 'child', '--observed-model',
                                  'opus', '--observed-from', 'alias').returncode, 2)
        result = self.cli('native-confirm', *key, '--worker', 'child', *flags)
        self.assertEqual(result.returncode, 0)
        self.assertIn('model mismatch', result.stderr)
        self.assertIn('effort mismatch', result.stderr)
        saved = json.loads(self.record.read_text())['seats'][0]
        self.assertEqual(saved['status'], 'started')
        self.assertEqual(saved['seat']['effort'], 'xhigh')
        self.assertEqual(saved['observed']['effort']['value'], 'max')

    def test_legacy_worker_evidence_can_be_completed_without_inventing_source(self):
        entry = json.loads(self.reserve('old').stdout)
        entry.pop('selection')
        entry.pop('source')
        entry.update(status='started', worker='child', confirmed='original')
        self.record.write_text(json.dumps({'seats': [entry]}))
        result = self.cli('--host', 'codex', 'native-confirm', '--record', str(self.record),
                          '--attempt', entry['attempt_id'], '--worker', 'child',
                          '--observed-effort', 'minimal', '--observed-from', 'turn_context')
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = json.loads(self.record.read_text())['seats'][0]
        self.assertEqual(saved.pop('observed')['effort']['value'], 'minimal')
        self.assertEqual(saved, entry)

    def reserve(self, unit, path=None, host='codex', *extra):
        return self.cli('--host', host, 'native-reserve', '--unit', unit, '--role', 'bug-fix',
                        '--record', str(self.record), '--path', str(path or self.root), *extra)

    def test_cross_host_recovery_and_mixed_run(self):
        self.assertEqual(self.start('--unit', 'first', index='1'), 0)
        first = json.loads(self.record.read_text())['seats'][0]
        self.assertEqual(first['executor'], 'orca')
        work = self.root / 'native'
        work.mkdir()
        result = self.reserve('native-a', work)
        self.assertEqual(result.returncode, 0, result.stderr)
        reservation = json.loads(result.stdout)
        self.assertEqual(reservation['workflow_id'], first['workflow_id'])
        self.assertNotEqual(reservation['attempt_id'], first['attempt_id'])
        self.assertNotEqual(reservation['request_id'], reservation['attempt_id'])
        self.assertEqual(self.start('--unit', 'native-a', index='2'), 2)
        self.assertEqual(len(self.starts()), 1)
        self.assertEqual(self.orca_calls('request-show'), [])
        self.assertEqual(self.reserve('native-a', self.home, 'claude').returncode, 2)
        self.assertEqual(self.reserve('another').returncode, 2)
        separate = self.root / 'independent'
        separate.mkdir()
        self.assertEqual(self.reserve('another', separate).returncode, 0)
        close = ['close-run', '--record', str(self.record)]
        self.assertEqual(self.cli(*close).returncode, 2)
        for entry in json.loads(self.record.read_text())['seats']:
            args = ['--record', str(self.record), '--attempt', entry['attempt_id']]
            finish = ['finish', *args, '--reason', 'checked', '--accepted', '1', '--rejected', '0']
            if entry['executor'] == 'native':
                self.assertEqual(self.cli(*finish).returncode, 2)
                confirm = ['--host', 'codex', 'native-confirm', *args, '--worker', entry['work_unit_id']]
                self.assertEqual(self.cli(*confirm).returncode, 0)
                self.assertEqual(self.cli(*confirm).returncode, 0)
                self.assertEqual(self.cli(*confirm[:-1], 'other').returncode, 2)
            self.assertEqual(self.cli(*finish).returncode, 0)
            saved = self.record.read_bytes()
            self.assertEqual(self.cli(*finish).returncode, 0)
            self.assertEqual(saved, self.record.read_bytes())
        self.assertEqual(self.cli(*close).returncode, 0)
        self.assertEqual(self.reserve('after-close').returncode, 2)

    def test_reordered_seat_recovers_by_unit_before_selecting_a_new_worker(self):
        os.environ['FAKE_START'] = 'garbled'
        self.assertEqual(self.start('--unit', 'work-a', '--run', 'run_a', index='1'), 3)
        self.assertEqual(self.start('--unit', 'work-a', index='0'), 2)
        self.assertEqual(len(self.starts()), 1)
        self.assertTrue(self.orca_calls('request-show'))

    def test_native_record_does_not_need_orca_and_unknown_cannot_be_pruned(self):
        self.record = seats.state_dir() / 'native.json'
        del os.environ['ORCA_TERMINAL_HANDLE']
        (self.root / 'bin/orca').unlink()
        result = self.reserve('work')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.cli('prune').returncode, 0)
        self.assertTrue(self.record.is_file())
        self.assertEqual(self.cli('close-run', '--record', str(self.record)).returncode, 2)
        self.assertEqual(self.calls.read_text(), '')

    def test_unconfirmed_dispatch_cannot_settle_or_restart(self):
        self.assertEqual(self.start('--unit', 'seed'), 0)
        os.environ.update(FAKE_START='garbled', FAKE_REQUEST='pending',
                          FAKE_RECEIPT=json.dumps({'accepted': {'dispatchId': 'ctx_4'}}))
        self.assertEqual(self.start('--unit', 'work', index='1'), 3)
        before = self.record.read_bytes()
        self.assertEqual(self.cli('finish', '--record', str(self.record), '--dispatch', 'ctx_4',
                                  '--reason', 'pending').returncode, 2)
        self.assertEqual(self.record.read_bytes(), before)
        self.assertEqual(self.reserve('work', self.home).returncode, 2)

    def test_panel_index_cannot_lend_path_to_another_unit(self):
        self.assertEqual(self.start('--unit', 'a'), 0)
        self.assertEqual(self.start('--unit', 'b'), 2)
        self.assertEqual(len(self.starts()), 1)

    def test_empty_worker_id_preserves_unknown(self):
        attempt = json.loads(self.reserve('a').stdout)['attempt_id']
        for worker in ('', ' '):
            self.assertEqual(self.cli('--host', 'codex', 'native-confirm', '--record', str(self.record),
                                      '--attempt', attempt, '--worker', worker).returncode, 2)
        self.assertEqual(self.reserve('a').returncode, 2)

    def test_mixed_readers_share_current_in_either_order(self):
        os.environ['FAKE_COORDINATOR_PATH'] = str(self.root)
        self.write_seats('swarm workers: codex\n')
        self.assertEqual(self.reserve('a', self.root, 'codex', '--read-only').returncode, 0)
        self.assertEqual(self.start('--unit', 'b', role='swarm workers', index=None), 2)
        self.assertEqual(self.start('--unit', 'b', '--read-only', role='swarm workers', index=None), 0)
        self.assertEqual(self.reserve('c', self.root, 'codex', '--read-only').returncode, 0)
        self.assertEqual(self.reserve('writer').returncode, 2)

    def test_dropout_is_not_a_clean_review(self):
        for unit, flags, code in [('lost', ['--dropout'], 2), ('clean', [], 0)]:
            review = ['--purpose', 'implementation', '--author', 'claude', '--revision', 'abc']
            self.assertEqual(self.start(*review, '--unit', unit, index='1',
                                        role='arena cross-judge pool'), 0)
            entry = json.loads(self.record.read_text())['seats'][-1]
            result = self.cli('finish', '--record', str(self.record), '--attempt', entry['attempt_id'],
                              '--actual-vendor', 'agy', '--revision', 'abc', '--accepted', '0',
                              '--rejected', '0', '--reason', unit, *flags)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.cli('review-status', '--record', str(self.record), *review,
                                      '--subject', unit).returncode, code)

    def test_review_is_bound_to_vendor_and_revision(self):
        self.assertEqual(self.start('--purpose', 'implementation', '--author', 'claude',
                                    '--unit', 'review', '--revision', 'abc', index='1',
                                    role='arena cross-judge pool'), 0)
        entry = json.loads(self.record.read_text())['seats'][0]
        args = ['finish', '--record', str(self.record), '--attempt', entry['attempt_id'],
                '--accepted', '1', '--rejected', '0', '--reason', 'checked']
        for vendor, revision in [('claude', 'abc'), ('agy', 'other')]:
            self.assertEqual(self.cli(*args, '--actual-vendor', vendor, '--revision', revision).returncode, 2)
        self.assertEqual(self.cli(*args, '--actual-vendor', 'agy', '--revision', 'abc').returncode, 0)
        status = ['review-status', '--record', str(self.record), '--purpose', 'implementation',
                  '--subject', 'review', '--author', 'claude', '--revision']
        self.assertEqual(self.cli(*status, 'abc').returncode, 0)
        self.assertEqual(self.cli(*status, 'xyz').returncode, 2)
        self.assertEqual(self.cli(*status, 'abc', '--author', 'agy').returncode, 2)


class RetentionTests(Fixture):
    def test_prune_skips_reassessed_run_not_yet_reclosed(self):
        folder = seats.state_dir()
        folder.mkdir(parents=True)
        record = folder / 'run.json'
        old = '2020-01-01T00:00:00+00:00'
        entry = {'executor': 'native', 'status': 'started', 'finished': old,
                 'outcome': {'accepted': 1, 'rejected': 0}}
        data = {'completed': old, 'seats': [entry]}
        record.write_text(json.dumps(data))
        lock = seats.locked

        def reassess_before_lock(path):
            # A second writer finishes reassessment between prune's two reads.
            with lock(path):
                entry['observed'] = {'model': {'comparison': 'MISMATCH'}}
                seats.invalidate_acceptance(data, entry)
                entry['outcome'] = {'accepted': 0, 'rejected': 1}
                seats.write_record(path, data)
            return lock(path)

        with unittest.mock.patch.object(seats, 'locked', reassess_before_lock):
            self.assertEqual(seats.prune(30), 0)
        self.assertNotIn('completed', data)
        self.assertTrue(seats.settled_run(data))
        self.assertEqual(json.loads(record.read_text()), data)

    def test_legacy_snapshot_and_interrupted_deletion(self):
        folder = seats.state_dir()
        folder.mkdir(parents=True)
        old = '2020-01-01T00:00:00+00:00'
        entry = {'status': 'started', 'finished': old, 'outcome': {'accepted': 1, 'rejected': 0}}
        for name, markers in [('legacy', ('head', 'scope.index', 'scope.files')),
                              ('current', ('coordinator.json', 'paths.json'))]:
            with self.subTest(name=name):
                scope = folder / (name + '-scope')
                scope.mkdir()
                for marker in markers:
                    (scope / marker).touch()
                record = folder / (name + '.json')
                spec = folder / (name + '.abcdef12.spec.md')
                spec.touch()
                record.write_text(json.dumps({'completed': old, 'seats': [
                    dict(entry, request_id='abcdef12', spec=str(spec))]}))

                def interrupted(path):
                    (path / markers[0]).unlink()
                    raise OSError('interrupted')

                with unittest.mock.patch.object(seats.shutil, 'rmtree', side_effect=interrupted) as remove:
                    with contextlib.redirect_stderr(io.StringIO()):
                        self.assertEqual(seats.prune(30), 1)
                    remove.assert_called_once()
                self.assertTrue(record.is_file())
                self.assertTrue(spec.is_file())
                self.assertEqual(self.cli('prune', '--older-than', '30').returncode, 0)
                self.assertEqual([p for p in folder.iterdir() if not p.name.endswith('.lock')], [])

    def test_prune_removes_generated_spec_through_a_linked_state_directory(self):
        volume = self.root / 'state-volume'
        volume.mkdir()
        (self.home / '.local').mkdir(exist_ok=True)
        (self.home / '.local/state').symlink_to(volume, target_is_directory=True)
        self.record = seats.state_dir() / 'run.json'
        os.environ['FAKE_RECORD'] = str(self.record)
        self.assertEqual(self.start(index='1'), 0)
        data = json.loads(self.record.read_text())
        spec = Path(data['seats'][0]['spec'])
        self.assertTrue(spec.is_file())
        result = self.cli('finish', '--record', str(self.record), '--dispatch',
                          data['seats'][0]['dispatch_id'], '--accepted', '1', '--rejected', '0',
                          '--reason', 'verified')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.cli('close-run', '--record', str(self.record)).returncode, 0)
        data = json.loads(self.record.read_text())
        data['completed'] = '2020-01-01T00:00:00+00:00'
        unmanaged = self.root / 'run.deadbeef.spec.md'
        unmanaged.touch()
        decoy = self.record.with_name(unmanaged.name)
        decoy.touch()
        data['seats'].append(dict(data['seats'][0], request_id='deadbeef', spec=str(unmanaged)))
        self.record.write_text(json.dumps(data))
        result = self.cli('prune', '--older-than', '30')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(spec.exists())
        self.assertFalse(self.record.exists())
        self.assertTrue(unmanaged.is_file())
        self.assertTrue(decoy.is_file())

    def test_prune_preserves_an_unrecognized_snapshot(self):
        folder = seats.state_dir()
        folder.mkdir(parents=True)
        record = folder / 'old.json'
        old = '2020-01-01T00:00:00+00:00'
        record.write_text(json.dumps({'completed': old, 'seats': [
            {'status': 'started', 'finished': old, 'outcome': {'accepted': 1, 'rejected': 0}}]}))
        scope = folder / 'old-scope'
        scope.mkdir()
        (scope / 'head').touch()
        self.assertNotEqual(self.cli('prune', '--older-than', '30').returncode, 0)
        self.assertTrue((scope / 'head').is_file())
        self.assertTrue(record.is_file())

    def test_prune_removes_only_explicitly_closed_old_runs(self):
        folder = seats.state_dir()
        folder.mkdir(parents=True)
        old = '2020-01-01T00:00:00+00:00'
        entry = {'request_id': '00000000-0000-0000-0000-0000abcdef12', 'status': 'started',
                 'finished': old, 'outcome': {'accepted': 1, 'rejected': 0}}
        for name in ('old', 'recent', 'unclosed', 'unknown', 'pending'):
            path = folder / f'{name}.json'
            spec = folder / f'{name}.abcdef12.spec.md'
            spec.write_text('generated')
            path.write_text(json.dumps({'seats': [dict(entry, spec=str(spec))]}))
            if name != 'unclosed':
                self.assertEqual(self.cli('close-run', '--record', str(path)).returncode, 0)
                data = json.loads(path.read_text())
                if name != 'recent':
                    data['completed'] = old
                if name == 'unknown':
                    data['seats'][0]['status'] = 'unknown'
                if name == 'pending':
                    data['seats'][0]['outcome']['accepted'] = None
                path.write_text(json.dumps(data))
        scope = folder / 'old-scope'
        scope.mkdir()
        for marker in ('coordinator.json', 'paths.json'):
            (scope / marker).write_text('{}')
        (folder / 'input.spec.md').write_text('keep')
        self.assertEqual(self.cli('prune', '--older-than', '30').returncode, 0)
        self.assertFalse(scope.exists())
        self.assertFalse((folder / 'old.json').exists())
        self.assertFalse((folder / 'old.abcdef12.spec.md').exists())
        for name in ('recent', 'unclosed', 'unknown', 'pending'):
            self.assertTrue((folder / f'{name}.json').is_file())
            self.assertTrue((folder / f'{name}.abcdef12.spec.md').is_file())
        self.assertTrue((folder / 'input.spec.md').is_file())
        self.assertNotEqual(self.cli('close-run', '--record', str(folder / 'unknown.json')).returncode, 0)


class FinishTests(Fixture):
    def finish(self, *args, dispatch='ctx_1'):
        return self.cli('finish', '--record', str(self.record), '--dispatch', dispatch, *args)

    def test_path_start_and_finish_record_the_worker_head_and_result(self):
        (self.root / 'bin/git').unlink()
        coordinator = self.root / 'coordinator'
        worker = self.root / 'candidate-b'
        run_head, seat_head = git_repo(coordinator), git_repo(worker)
        self.assertNotEqual(run_head, seat_head)
        os.environ['GIT_DIR'] = str(coordinator / '.git')
        (coordinator / 'link').symlink_to(worker, target_is_directory=True)
        started = self.cli('start', '--role', 'arena runners', '--index', '1',
                           '--record', str(self.record), '--spec-file', str(self.spec),
                           '--worktree', 'path:./link', cwd=coordinator)
        self.assertEqual(started.returncode, 0, started.stderr)
        [call] = self.starts()
        self.assertEqual(call[call.index('--worktree') + 1], f'path:{worker.resolve()}')
        usage = {'input_tokens': 1800, 'output_tokens': 320, 'cost_usd': 0.03}
        completed = self.finish('--accepted', '1', '--rejected', '2', '--reason', 'One verified',
                                '--usage', json.dumps(usage))
        self.assertEqual(completed.returncode, 0, completed.stderr)
        data = json.loads(self.record.read_text())
        [entry] = data['seats']
        self.assertEqual((data['base_commit'], entry['worktree_head']), (run_head, seat_head))
        self.assertEqual(entry['status'], 'started')
        self.assertEqual(entry['outcome'], {'accepted': 1, 'rejected': 2, 'reason': 'One verified'})
        self.assertEqual(entry['usage'], usage)
        self.assertEqual(datetime.datetime.fromisoformat(entry['finished']).utcoffset(),
                         datetime.timedelta(0))

    def test_finish_legacy_retry_and_pending_decision(self):
        first = {'request_id': 'old', 'task_id': 'task_1', 'dispatch_id': 'ctx_0',
                 'status': 'failed'}
        retry = {'request_id': 'retry', 'task_id': 'task_1', 'dispatch_id': 'ctx_1',
                 'retry_of': 'ctx_0', 'status': 'started'}
        self.record.write_text(json.dumps({'run_id': 'run_1', 'base_commit': 'old',
                                           'seats': [first, retry]}))
        self.assertEqual(self.finish('--reason', 'Awaiting judge').returncode, 0)
        data = json.loads(self.record.read_text())
        entry = data['seats'][1]
        self.assertIsNone(entry['usage'])
        self.assertEqual(entry['outcome'], {'accepted': None, 'rejected': None,
                                            'reason': 'Awaiting judge'})
        # A later pick must keep the time the candidate finished.
        entry['finished'] = '2026-01-01T02:03:04+00:00'
        self.record.write_text(json.dumps(data))
        decided = ('--accepted', '1', '--rejected', '0', '--reason', 'Candidate selected')
        self.assertEqual(self.finish(*decided, '--usage', '{"output_tokens":32}').returncode, 0)
        before = self.record.read_bytes()
        self.assertEqual(self.finish(*decided).returncode, 0)
        self.assertEqual(self.record.read_bytes(), before)
        saved = json.loads(before)
        self.assertEqual(saved['seats'][0], first)
        self.assertEqual(saved['seats'][1], {**retry, 'finished': entry['finished'],
                         'outcome': {'accepted': 1, 'rejected': 0, 'reason': 'Candidate selected'},
                         'usage': {'output_tokens': 32}})
        self.assertEqual(saved['base_commit'], 'old')
        self.assertEqual(self.finish('--reason', 'Awaiting judge').returncode, 2)
        self.assertEqual(self.record.read_bytes(), before)
        self.assertEqual(self.calls.read_text(), '')

    def test_finish_rejects_missing_dispatch_and_invalid_counts_or_usage(self):
        self.assertEqual(self.finish('--reason', 'Missing').returncode, 2)
        self.assertFalse(self.record.exists())
        self.assertEqual(self.start(index='1'), 0)
        before = self.record.read_bytes()
        for extra in [('--accepted', '1'), ('--accepted', '-1', '--rejected', '0'),
                      ('--usage', 'not-json'), ('--usage', '[]'), ('--usage', '{"cost_usd":NaN}'),
                      ('--usage', '{"input_tokens":"1800"}'), ('--usage', '{"output_tokens":-1}'),
                      ('--usage', '{"output_tokens":true}'), ('--usage', '{"input_tokens":0.5}'),
                      ('--usage', '{"cost_usd":-1}'), ('--usage', '{"cost_usd":false}'),
                      ('--dispatch', 'missing')]:
            with self.subTest(extra=extra):
                self.assertEqual(self.finish('--reason', 'Decision', *extra).returncode, 2)
                self.assertEqual(self.record.read_bytes(), before)

    def test_finish_by_request_requires_failure_before_dispatch(self):
        for status, dispatch in [('unknown', None), ('starting', None), ('started', 'ctx_1'),
                                 ('failed', 'ctx_1')]:
            with self.subTest(status=status, dispatch=dispatch):
                self.record.parent.mkdir(parents=True, exist_ok=True)
                self.record.write_text(json.dumps({'seats': [{'request_id': 'req-1', 'status': status,
                                                              'dispatch_id': dispatch}]}))
                before = self.record.read_bytes()
                result = self.cli('finish', '--record', str(self.record), '--request', 'req-1',
                                  '--accepted', '0', '--rejected', '0', '--reason', 'Dropout')
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(self.record.read_bytes(), before)

    def test_finish_names_a_start_without_a_dispatch_by_its_request(self):
        os.environ['FAKE_START'] = 'failed_early'
        code, output = self.start_output(index='1')
        self.assertEqual(code, 1)
        request = output.splitlines()[-1].rpartition('request=')[2]
        [entry] = json.loads(self.record.read_text())['seats']
        self.assertEqual((entry['request_id'], entry['dispatch_id']), (request, None))
        before = self.record.read_bytes()
        for named in [('--request', 'missing'), ('--request', ''),
                      ('--request', request, '--dispatch', 'ctx_1'), ()]:
            with self.subTest(named=named):
                refused = self.cli('finish', '--record', str(self.record), *named,
                                   '--accepted', '0', '--rejected', '0', '--reason', 'Dropout')
                self.assertEqual(refused.returncode, 2, refused.stderr)
                self.assertEqual(self.record.read_bytes(), before)
        done = self.cli('finish', '--record', str(self.record), '--request', request,
                        '--accepted', '0', '--rejected', '0', '--reason', 'Dropout: no worktree')
        self.assertEqual(done.returncode, 0, done.stderr)
        [entry] = json.loads(self.record.read_text())['seats']
        self.assertEqual((entry['outcome'], entry['usage']),
                         ({'accepted': 0, 'rejected': 0, 'reason': 'Dropout: no worktree'}, None))
        self.assertEqual(datetime.datetime.fromisoformat(entry['finished']).utcoffset(),
                         datetime.timedelta(0))

    def test_assigned_race_worktree_is_exclusive_after_a_direct_or_recovered_start(self):
        (self.root / 'bin/git').unlink()
        for mode in ('ready', 'garbled', 'later'):
            with self.subTest(mode=mode):
                self.record = self.root / f'{mode}.json'
                os.environ['FAKE_RECORD'] = str(self.record)
                child = self.root / f'candidate-{mode}'
                head = git_repo(child)
                subprocess.run(['git', '-C', str(child), '-c', 'user.name=Worker', '-c',
                                'user.email=worker@example.test', 'commit', '--allow-empty',
                                '-qm', 'worker already committed'], check=True)
                workspace = f'repo::{child}'
                receipt = {'state': 'ready', 'runId': 'run_1', 'effects': [
                    {'kind': 'terminal', 'id': 'term_1'}, {'kind': 'worktree', 'id': workspace}]}
                os.environ.update(FAKE_START='ready' if mode == 'ready' else 'garbled',
                                  FAKE_REQUEST='absent' if mode == 'later' else 'completed',
                                  FAKE_WORKSPACE=workspace, FAKE_RECEIPT=json.dumps(receipt))
                args = ('--race', '--worktree', 'new-child', '--name', child.name, '--base-branch', head)
                if mode == 'later':
                    self.assertEqual(self.start(*args), 3)
                    os.environ['FAKE_REQUEST'] = 'completed'
                    self.assertEqual(self.start(*args), 2)
                else:
                    self.assertEqual(self.start(*args), 0)
                [entry] = json.loads(self.record.read_text())['seats']
                self.assertEqual((entry['worktree_head'], entry['worktree_root']), (head, str(child.resolve())))
                before = len(self.starts())
                self.assertEqual(self.start('--worktree', f'path:{child}', index='1'), 2)
                self.assertEqual(len(self.starts()), before)

    def test_current_and_new_child_starts_record_the_worker_head(self):
        (self.root / 'bin/git').unlink()
        coordinator, child = self.root / 'coordinator', self.root / 'candidate-b'
        run_head = git_repo(coordinator)
        git_repo(child)
        self.write_seats('bug-fix: codex\n')
        start = ('start', '--role', 'bug-fix', '--record', str(self.record),
                 '--spec-file', str(self.spec))
        for worktree, workspace in [(('current',), None),
                                    (('new-child', '--name', 'fix-b'), f'id:repo_1::{child}'),
                                    (('new-child', '--name', 'fix-c'), None)]:
            os.environ.pop('FAKE_WORKSPACE', None)
            if workspace:
                os.environ['FAKE_WORKSPACE'] = workspace
            started = self.cli(*start, '--worktree', *worktree, cwd=coordinator)
            self.assertEqual(started.returncode, 0, started.stderr)
        heads = [entry['worktree_head'] for entry in json.loads(self.record.read_text())['seats']]
        self.assertEqual(heads, [run_head, None, None])


class CommandLineTests(unittest.TestCase):
    def test_runs_as_a_script(self):
        result = subprocess.run([sys.executable, str(SCRIPT), '--help'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertIn('start', result.stdout)


if __name__ == '__main__':
    unittest.main()
