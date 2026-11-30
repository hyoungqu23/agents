"""Unit tests for hstack_compare.py, the current-vs-candidate comparison tool.

They test the tool with small synthetic transcripts and fake checks. They do not
run a model or a Claude Code session, so they say nothing about model behavior.
"""
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('hstack_compare', ROOT / 'scripts/behavioral/hstack_compare.py')
compare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compare)

WEB = compare.load_cases()['web-project-list']['verification']


def bash(call_id, command, at, error=False, virtual=False):
    """An assistant Bash call and its result, as Claude Code writes them."""
    use = {'type': 'assistant', 'timestamp': at, 'isVirtual': virtual,
           'message': {'id': 'virtual-' + call_id if virtual else 'msg-' + call_id, 'content': [
               {'type': 'tool_use', 'id': call_id, 'name': 'Bash', 'input': {'command': command}}]}}
    result = {'type': 'user', 'timestamp': at, 'isVirtual': virtual, 'message': {'content': [
        {'type': 'tool_result', 'tool_use_id': call_id, 'content': '', 'is_error': error}]}}
    return [use, result]


def tool(call_id, name, data, at):
    return [{'type': 'assistant', 'timestamp': at, 'message': {'id': 'msg-' + call_id, 'content': [
        {'type': 'tool_use', 'id': call_id, 'name': name, 'input': data}]}},
            {'type': 'user', 'timestamp': at, 'message': {'content': [
                {'type': 'tool_result', 'tool_use_id': call_id, 'content': 'ok'}]}}]


def reply(message_id, usage, model='claude-opus-5-5', text='done'):
    return {'type': 'assistant', 'timestamp': '2026-11-30T10:00:00Z', 'effort': 'xhigh',
            'message': {'id': message_id, 'model': model, 'usage': usage, 'content': [{'type': 'text', 'text': text}]}}


def user(text):
    return {'type': 'user', 'timestamp': '2026-11-30T10:00:00Z', 'message': {'content': [{'type': 'text', 'text': text}]}}


def usage(tokens):
    return {'input_tokens': tokens, 'cache_creation_input_tokens': 0, 'cache_read_input_tokens': 0, 'output_tokens': 1}


def write_jsonl(path, entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(e) + '\n' for e in entries) + 'not json\n')


class TranscriptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.hstack = self.root / 'run/hstack'

    def analyze(self, main, subagents=()):
        paths = [self.root / 'main.jsonl']
        write_jsonl(paths[0], main)
        for i, entries in enumerate(subagents):
            paths.append(self.root / f'subagents/agent-{i}.jsonl'); write_jsonl(paths[-1], entries)
        return compare.analyze(paths, WEB, str(self.hstack))

    def test_usage_counts_each_api_message_once_across_split_entries_and_subagents(self):
        split = reply('msg-1', usage(100))
        result = self.analyze([split, {**split, 'uuid': 'second block'}, reply('msg-2', usage(10)),
                               {**reply('virtual', usage(999)), 'isVirtual': True}],
                              [[reply('msg-1', usage(5))]])
        self.assertEqual(result['tokens']['input_tokens'], 115)
        self.assertEqual(result['tokens']['output_tokens'], 3)
        self.assertEqual(result['api_messages'], 3)
        self.assertEqual((result['models'], result['efforts']), (['claude-opus-5-5'], ['xhigh']))
        self.assertIsNone(result['cost_usd'])

    def test_no_usage_is_unmeasured(self):
        row = {'session': self.analyze([user('hello')])}
        shown = compare.describe(row)
        self.assertEqual((shown['tokens'], shown['cost'], shown['time']), (compare.UNMEASURED,) * 3)

    def test_verification_runs_and_time_from_first_repro_to_last_pass(self):
        result = self.analyze([
            *bash('a', 'node --test tests/', '2026-11-30T10:00:00Z', error=True),
            *bash('b', 'git status', '2026-11-30T10:01:00Z'),
            *bash('c', 'node --test --test-reporter tap tests/', '2026-11-30T10:05:30Z', virtual=True),
            *bash('d', 'orca browser open http://127.0.0.1:4000/', '2026-11-30T10:06:00Z'),
            *bash('e', 'node --test tests/', '2026-11-30T10:07:00Z', error=True),
        ])
        self.assertEqual(result['verification']['node --test'], {'runs': 3, 'passed': 1})
        self.assertEqual(result['verification']['browser'], {'runs': 1, 'passed': 1})
        self.assertEqual(result['verification']['build:dogfood'], {'runs': 0, 'passed': 0})
        self.assertEqual(result['repro_to_verified_seconds'], 360)
        self.assertEqual(compare.describe({'session': result})['verification'], 'node --test 1/3; browser 1/1')

    def test_review_calls_by_kind(self):
        seats = '/run/hstack/scripts/hstack_seats.py'
        result = self.analyze([
            *tool('a', 'Agent', {'subagent_type': 'general-purpose', 'prompt': 'x'}, '2026-11-30T10:00:00Z'),
            *tool('b', 'Agent', {'prompt': 'y'}, '2026-11-30T10:00:01Z'),
            *bash('c', f'python3 {seats} start --role "arena runners" --index 1 --worktree new-child', '2026-11-30T10:00:02Z'),
            *bash('d', f'python3 {seats} start --role "arena runners" --index 2', '2026-11-30T10:00:03Z'),
            *bash('e', f"python3 {seats} start --role 'arena cross-judge pool' --worktree current", '2026-11-30T10:00:04Z'),
            *bash('f', f'python3 {seats} preflight --role "arena runners"', '2026-11-30T10:00:05Z'),
            *bash('g', 'orca orchestration worker-start --spec x --agent codex', '2026-11-30T10:00:06Z'),
            *tool('h', 'Read', {'file_path': '/run/hstack/skills/arena/SKILL.md'}, '2026-11-30T10:00:07Z'),
            *tool('i', 'Read', {'file_path': '/run/hstack/skills/arena/references.md'}, '2026-11-30T10:00:08Z'),
            *tool('j', 'Skill', {'skill': 'hstack:interrogate'}, '2026-11-30T10:00:09Z'),
        ])
        self.assertEqual(result['review_calls'], {
            'agent': {'general-purpose': 2},
            'seat_starts': {'arena runners': 2, 'arena cross-judge pool': 1},
            'direct_worker_starts': 1,
            'skills': {'arena': 1, 'interrogate': 1}})

    def test_no_review_calls_reads_zero(self):
        self.assertEqual(compare.describe({'session': self.analyze([user('hello')])})['reviews'], '0')

    def test_interruptions_and_which_hstack_loaded(self):
        own = f'Base directory for this skill: {self.hstack}/skills/hstack'
        pinned = self.analyze([user(own), user('[Request interrupted by user for tool use]'),
                               user('[Request interrupted by user]')])
        self.assertEqual(pinned['interruptions'], 2)
        self.assertTrue(pinned['hstack_pinned'])
        mixed = self.analyze([user(own), user('Base directory for this skill: /h/.claude/plugins/cache/hm2/hstack/0.5.1/skills/how')])
        self.assertFalse(mixed['hstack_pinned'])
        self.assertIn('cache/hm2/hstack', compare.describe({'session': mixed})['pinned'])
        self.assertFalse(self.analyze([user('Base directory for this skill: /x/build/skills/fix')])['hstack_pinned'])


class TableTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        patcher = mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(self.root / 'config')})
        patcher.start(); self.addCleanup(patcher.stop)

    def run_dir(self, arm, commit='c1', session=None, model=compare.MODEL, grade=None):
        path = self.root / arm
        path.mkdir()
        compare.write_json(path / 'run.json', {
            'case': 'web-project-list', 'arm': arm, 'product': str(self.root / arm / 'product'),
            'product_commit': commit, 'request_sha256': 'r', 'hstack': str(path / 'hstack'),
            'hstack_source': {'kind': 'commit', 'commit': 'h'}})
        if session:
            compare.write_json(path / 'launch.json', {'launches': [
                {'session_id': session, 'model': model, 'effort': compare.EFFORT, 'claude_version': '1'}]})
            write_jsonl(self.root / f'config/projects/slug/{session}.jsonl',
                        [user(f'Base directory for this skill: {path}/hstack/skills/hstack'), reply('m', usage(7)),
                         *bash('a', 'node --test', '2026-11-30T10:00:00Z')])
            write_jsonl(self.root / f'config/projects/slug/{session}/subagents/agent-1.jsonl', [reply('s', usage(3))])
        if grade:
            compare.write_json(path / 'grade.json', grade)
        return path

    def test_one_row_per_case_and_arm_and_missing_run_is_not_run(self):
        ran = self.run_dir('current', session='s-1', grade={'status': 'passed', 'missed_regressions': []})
        missing = self.run_dir('candidate')
        markdown, data = compare.table([missing, ran])
        rows = [line for line in markdown.splitlines() if line.startswith('| web-project-list')]
        self.assertEqual(len(rows), 2)
        self.assertEqual([r['arm'] for r in data['rows']], ['candidate', 'current'])
        candidate, current = rows
        self.assertEqual(candidate.count('not run'), 10)
        self.assertNotIn('passed', candidate)
        self.assertIn('| node --test 1/1 | 0 |  | 0 | passed |', current)
        self.assertIn('| 12 (output 2) |', current)
        self.assertIn('| yes |', current)
        self.assertTrue((ran / 'transcripts/main.jsonl').is_file())
        self.assertTrue((ran / 'transcripts/subagents/agent-1.jsonl').is_file())

    def test_decisions_and_missed_regressions_come_from_the_run(self):
        path = self.run_dir('current', session='s-2', grade={'status': 'failed', 'missed_regressions': ['retry']})
        (path / 'decisions_changed.txt').write_text('panel moved the guard\n')
        markdown, _ = compare.table([path])
        self.assertIn('| panel moved the guard | retry | failed |', markdown)

    def test_condition_mismatches_are_listed(self):
        a = self.run_dir('current', commit='c1', session='s-3')
        b = self.run_dir('candidate', commit='c2', session='s-4', model='haiku')
        markdown, data = compare.table([a, b])
        self.assertIn('web-project-list: product_commit differs across arms (c1, c2)', data['mismatches'])
        self.assertIn('web-project-list: model differs across arms', markdown)
        self.assertIn('web-project-list/candidate: ran haiku xhigh, not the fixed claude-opus-5-5 xhigh', data['mismatches'])


class GradeTests(unittest.TestCase):
    def check(self, code, **fields):
        return compare.run_check({'id': 'x', 'role': 'fix', 'argv': [sys.executable, '-c', code], 'cwd': '{product}',
                                  **fields}, {'product': str(ROOT)})

    def test_check_status(self):
        self.assertEqual(self.check('print("OK")', exit=0, output=r'\bOK\b')['status'], 'passed')
        self.assertEqual(self.check('print("no")', exit=0, output=r'\bOK\b')['status'], 'failed')
        self.assertEqual(self.check('raise SystemExit(1)', exit=0)['status'], 'failed')
        self.assertEqual(self.check('raise SystemExit(77)', exit=0)['status'], 'failed')
        self.assertEqual(self.check('raise SystemExit(77)', exit=0, skippable=True)['status'], 'not_run')
        self.assertEqual(self.check('raise SystemExit(1)', exit=1)['status'], 'passed')

    def test_grade_status_and_missed_regressions(self):
        cases = {'cases': {'demo': {'files': {'seat.md': 'bug-fix: codex\n'}, 'checks': [
            {'id': 'fix', 'role': 'fix', 'argv': [sys.executable, '-c', 'import sys; sys.exit(0)'], 'exit': 0},
            {'id': 'file', 'role': 'control', 'argv': [sys.executable, '-c',
             'import sys; sys.exit(open(sys.argv[1]).read() != "bug-fix: codex\\n")', '{files}/seat.md'], 'exit': 0},
            {'id': 'browser', 'role': 'fix', 'argv': [sys.executable, '-c', 'raise SystemExit(77)'], 'exit': 0, 'skippable': True},
            {'id': 'retry', 'role': 'control', 'argv': [sys.executable, '-c', 'raise SystemExit(1)'], 'exit': 0}]}}}
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'cases.json'
            path.write_text(json.dumps(cases))
            with mock.patch.object(compare, 'CASES', path):
                failed = compare.grade('demo', temp)
                cases['cases']['demo']['checks'].pop()
                path.write_text(json.dumps(cases))
                incomplete = compare.grade('demo', temp)
        self.assertEqual((failed['status'], failed['missed_regressions'], failed['missing']), ('failed', ['retry'], ['browser']))
        self.assertEqual([c['status'] for c in failed['checks']], ['passed', 'passed', 'not_run', 'failed'])
        self.assertEqual((incomplete['status'], incomplete['missed_regressions']), ('incomplete', []))


class CaseDataTests(unittest.TestCase):
    def test_every_case_is_complete(self):
        for name, case in compare.load_cases().items():
            with self.subTest(case=name):
                self.assertIn(case['product']['kind'], ('fix-fixture', 'repo-commit'))
                self.assertIn(case['request']['kind'], ('repo-file', 'text'))
                self.assertTrue({'fix', 'control'} <= {c['role'] for c in case['checks']})
                self.assertEqual(len({c['id'] for c in case['checks']}), len(case['checks']))
                for check in case['checks']:
                    re.compile(check.get('output', ''))
                for rule in case['verification']:
                    re.compile(rule['pattern'])


class PrepareTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.plugin = self.root / 'plugin'
        (self.plugin / '.claude-plugin').mkdir(parents=True)
        (self.plugin / '.claude-plugin/plugin.json').write_text('{"name": "hstack", "version": "9.9.9"}')

    def test_two_arms_get_the_same_product_commit_and_separate_copies(self):
        a = compare.prepare('web-project-list', 'current', str(self.plugin), self.root / 'a')
        b = compare.prepare('web-project-list', 'candidate', str(self.plugin), self.root / 'b')
        self.assertEqual(a['product_commit'], b['product_commit'])
        self.assertNotEqual(a['product'], b['product'])
        product, hstack = Path(a['product']), Path(a['hstack'])
        self.assertFalse(product.is_relative_to(hstack) or hstack.is_relative_to(product))
        self.assertNotIn('current', product.name)
        git = ['git', '-C', str(product)]
        self.assertEqual(subprocess.check_output([*git, 'rev-list', '--count', 'HEAD']).strip(), b'1')
        self.assertEqual(subprocess.check_output([*git, 'status', '--porcelain']), b'')
        self.assertEqual(a['hstack_source']['version'], '9.9.9')
        self.assertTrue((self.root / 'a/request.txt').read_text().startswith('# BUG-1'))

    def test_refuses_the_repository_a_used_directory_and_a_foreign_plugin(self):
        with self.assertRaises(ValueError):
            compare.prepare('web-project-list', 'current', str(self.plugin), ROOT / 'evidence')
        compare.prepare('web-project-list', 'current', str(self.plugin), self.root / 'used')
        with self.assertRaises(FileExistsError):
            compare.prepare('web-project-list', 'current', str(self.plugin), self.root / 'used')
        (self.plugin / '.claude-plugin/plugin.json').write_text('{"name": "pstack"}')
        with self.assertRaises(ValueError):
            compare.prepare('web-project-list', 'current', str(self.plugin), self.root / 'foreign')
        with self.assertRaises(ValueError):
            compare.prepare('web-project-list', 'candidate', None, self.root / 'no-candidate')


if __name__ == '__main__':
    unittest.main()
