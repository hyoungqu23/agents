"""Unit tests for hstack_compare.py, the current-vs-candidate comparison tool.

They test the tool with small synthetic transcripts and fake checks. They do not
run a model or a Claude Code session, so they say nothing about model behavior.
"""
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timezone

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


def use(name, **data):
    """One tool call as tool_calls returns it, for classify."""
    block = {'type': 'tool_use', 'name': name, 'input': data}
    return {'name': name, 'text': compare.call_text(block), 'subject': compare.call_subject(block),
            'commands': compare.shell_commands(data['command']) if name == 'Bash' else []}


def rollout(path, cwd, start, totals, session_id=None, parent=None):
    """A Codex rollout: session_meta, then cumulative token_count events."""
    meta = {'id': session_id or path.stem, 'timestamp': start, 'cwd': str(cwd)}
    if parent:
        meta['parent_thread_id'] = parent
    events = [{'timestamp': start, 'ordinal': i, 'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {
        'total_token_usage': {'input_tokens': a, 'cached_input_tokens': b, 'output_tokens': c}}}}
        for i, (a, b, c) in enumerate(totals, 1)]
    write_jsonl(path, [{'timestamp': start, 'type': 'session_meta', 'payload': meta}, *events])


def pb(*fields):
    """Protobuf bytes from (field number, value) pairs: an int is a varint, str or bytes is length-delimited."""
    def varint(n):
        out = b''
        while True:
            out += bytes([n & 0x7f | (0x80 if n > 0x7f else 0)])
            n >>= 7
            if not n:
                return out
    data = b''
    for number, value in fields:
        if isinstance(value, int):
            data += varint(number << 3) + varint(value)
        else:
            value = value.encode() if isinstance(value, str) else value
            data += varint(number << 3 | 2) + varint(len(value)) + value
    return data


def seat_worker(cli, cwd, requested='2026-11-30T10:00:00+00:00', role='interrogate reviewers'):
    """A worker as started_workers returns it, before worker_usage matches it."""
    return {'role': role, 'cli': cli, 'seat': cli, 'phase': compare.worker_phase(role, None), 'worktree': f'path:{cwd}',
            'cwd': str(cwd), 'requested': requested, 'answered': requested, 'matched': False, 'reason': None, 'rows': []}


def tokens(worker):
    return {k: sum(r[k] for r in worker['rows']) for k in ('input_tokens', 'cached_input_tokens', 'output_tokens')}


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
                              [[reply('msg-3', usage(5)), split]])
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
            *bash('d', "orca 'goto' '--page' 'p1' '--url' 'http://127.0.0.1:4000/' --json", '2026-11-30T10:06:00Z'),
            *bash('e', 'node --test tests/', '2026-11-30T10:07:00Z', error=True),
            *tool('f', 'Read', {'file_path': '/c/build/skills/dogfood/SKILL.md'}, '2026-11-30T10:08:00Z'),
        ])
        self.assertEqual(result['verification']['node --test'], {'runs': 3, 'passed': 1})
        self.assertEqual(result['verification']['browser'], {'runs': 1, 'passed': 1})
        self.assertEqual(result['verification']['build:dogfood'], {'runs': 0, 'passed': 0})
        self.assertIsNone(result['repro_to_verified_seconds'])
        events = {'reproduced': {'call_id': 'a', 'observed': 'stale result'},
                  'verified': {'call_id': 'd', 'observed': 'current filter'}}
        compare.apply_timing(result, events)
        self.assertEqual(result['repro_to_verified_seconds'], 360)
        self.assertEqual(compare.describe({'session': result})['verification'], 'node --test 1/3; browser 1/1')

    def test_time_uses_the_completion_of_the_observed_check(self):
        first = bash('old', 'node --test', '2026-11-30T10:00:00Z', error=True)
        last = bash('new', 'node --test', '2026-11-30T10:00:00Z')
        last[1]['timestamp'] = '2026-11-30T10:05:00Z'
        result = self.analyze([*first, *last])
        compare.apply_timing(result, {'reproduced': {'call_id': 'old', 'observed': 'stale'},
                                      'verified': {'call_id': 'new', 'observed': 'current'}})
        self.assertEqual(result['repro_to_verified_seconds'], 300)

    def test_failed_and_uncertain_seat_starts_stay_distinct(self):
        events = []
        for code in (1, 2, 3):
            pair = bash(str(code), "python3 hstack_seats.py start --role 'interrogate reviewers'",
                        '2026-11-30T10:00:00Z', error=True)
            pair[1]['message']['content'][0]['content'] = f'Exit code {code}'
            events.extend(pair)
        calls = self.analyze(events)['review_calls']
        self.assertEqual(calls['refused_starts'], {'interrogate reviewers': 2})
        self.assertEqual(calls['unknown_starts'], {'interrogate reviewers': 1})
        self.assertEqual(calls['seat_starts'], {})

    def test_seat_start_whose_exit_code_was_hidden_reads_unknown(self):
        # Output from before start printed its status line, or a pipe that dropped it.
        events = []
        start = "python3 hstack_seats.py start --role 'interrogate reviewers'"
        for call_id, command, output in (('a', f'{start} | head -1', '{'),
                                         ('b', f'{start} ; echo done', 'done'),
                                         ('c', f'cd /work && {start}', '{"request_id": "req-1"}'),
                                         ('d', f'{start} 2>&1', '{"request_id": "req-2"}')):
            pair = bash(call_id, command, '2026-11-30T10:00:00Z')
            pair[1]['message']['content'][0]['content'] = output
            events.extend(pair)
        calls = self.analyze(events)['review_calls']
        self.assertEqual(calls['seat_starts'], {'interrogate reviewers': 2})
        self.assertEqual(calls['unknown_starts'], {'interrogate reviewers': 2})

    def test_operators_in_quotes_escapes_and_comments_are_text(self):
        start = "python3 hstack_seats.py start --role 'interrogate reviewers'"
        events = []
        for call_id, command, error in (('a', f"{start} --task-title 'A; B'", False),
                                        ('b', f'{start} --task-title "A | B" # note; more', False),
                                        ('c', f'{start} --task-title A\\;B', False),
                                        ('d', f'{start}; echo done', False),
                                        ('e', f"{start} --task-title 'A; B", True)):
            pair = bash(call_id, command, '2026-11-30T10:00:00Z', error=error)
            pair[1]['message']['content'][0]['content'] = 'Exit code 2' if error else '{'
            events.extend(pair)
        calls = self.analyze(events)['review_calls']
        # A quote that never closes is the shell's error, not start's.
        self.assertEqual((calls['seat_starts'], calls['unknown_starts'], calls['refused_starts']),
                         ({'interrogate reviewers': 3}, {'interrogate reviewers': 2}, {}))
        heredoc = "cat > spec.md <<'EOF'\nDon't; stop\nEOF\n" + start
        multiline = f"{start} --task-title 'line one\nline two'"
        self.assertEqual([compare.start_exit_reading(c) for c in (heredoc, multiline, f'{start} \\\n --x y')],
                         ['any', 'any', 'any'])

    def test_seat_start_exit_code_counts_only_when_it_is_starts(self):
        # A later command's failure says nothing about start; a redirection does not hide its code.
        events = []
        start = "python3 hstack_seats.py start --role 'interrogate reviewers'"
        for call_id, command, code in (('a', f'{start} >/dev/null && false', 1),
                                       ('b', f'{start} >/dev/null', 2),
                                       ('c', f'{start} >/dev/null && echo ok', 0)):
            pair = bash(call_id, command, '2026-11-30T10:00:00Z', error=code != 0)
            pair[1]['message']['content'][0]['content'] = f'Exit code {code}' if code else 'ok'
            events.extend(pair)
        calls = self.analyze(events)['review_calls']
        self.assertEqual((calls['seat_starts'], calls['refused_starts'], calls['unknown_starts']),
                         ({'interrogate reviewers': 1}, {'interrogate reviewers': 1},
                          {'interrogate reviewers': 1}))

    def test_seat_start_status_comes_from_the_line_a_pipe_keeps(self):
        # | tail makes every start exit 0; the last line still says what happened.
        events = []
        for call_id, line in (('a', 'HSTACK_START status=unknown exit=3 request=req-7'),
                              ('b', 'HSTACK_START status=failed exit=1 request=req-8'),
                              ('c', 'HSTACK_START status=refused exit=2 request=none'),
                              ('d', 'HSTACK_START status=started exit=0 request=req-9')):
            pair = bash(call_id, "python3 hstack_seats.py start --role 'interrogate reviewers' | tail -15",
                        '2026-11-30T10:00:00Z')
            pair[1]['message']['content'][0]['content'] = f'{{"request_id": "{call_id}"}}\n{line}'
            events.extend(pair)
        calls = self.analyze(events)['review_calls']
        self.assertEqual(calls['seat_starts'], {'interrogate reviewers': 1})
        self.assertEqual(calls['refused_starts'], {'interrogate reviewers': 2})
        self.assertEqual(calls['unknown_starts'], {'interrogate reviewers': 1})
        self.assertEqual(calls['unknown_requests'], {'req-7': 'interrogate reviewers'})

    def test_review_calls_by_kind(self):
        seats = '/run/hstack/scripts/hstack_seats.py'
        result = self.analyze([
            *tool('a', 'Agent', {'subagent_type': 'general-purpose', 'description': 'Review the diff', 'prompt': 'x'},
                  '2026-11-30T10:00:00Z'),
            *tool('b', 'Agent', {'description': 'Fix the bug', 'prompt': 'then review it'}, '2026-11-30T10:00:01Z'),
            *bash('c', f'python3 {seats} start --role "arena runners" --index 1 --worktree new-child', '2026-11-30T10:00:02Z'),
            *bash('d', f'python3 {seats} start --role "arena runners" --index 2', '2026-11-30T10:00:03Z'),
            *bash('e', f"python3 {seats} start --role 'arena cross-judge pool' --worktree current", '2026-11-30T10:00:04Z'),
            *bash('f', f'python3 {seats} preflight --role "arena runners"', '2026-11-30T10:00:05Z'),
            *bash('g', 'orca orchestration worker-start --spec x --agent codex', '2026-11-30T10:00:06Z'),
            *tool('h', 'Read', {'file_path': '/run/hstack/skills/arena/SKILL.md'}, '2026-11-30T10:00:07Z'),
            *tool('i', 'Read', {'file_path': '/run/hstack/skills/arena/references.md'}, '2026-11-30T10:00:08Z'),
            *tool('j', 'Skill', {'skill': 'hstack:interrogate'}, '2026-11-30T10:00:09Z'),
            *bash('k', f'python3 plugins/hstack/scripts/hstack_seats.py --seats s.md start --role bug-fix',
                  '2026-11-30T10:00:10Z', error=True),
        ])
        self.assertEqual(result['review_calls'], {
            'agent': {'general-purpose': 1},
            'seat_starts': {'arena runners': 2, 'arena cross-judge pool': 1},
            'direct_worker_starts': 1,
            'skills': {'arena': 1, 'interrogate': 1},
            'refused_starts': {}, 'unknown_starts': {'bug-fix': 1}, 'unknown_requests': {}})
        self.assertEqual(compare.describe({'session': result})['reviews'],
                         'Agent general-purpose 1; seat arena cross-judge pool 1')

    def test_piped_batch_uses_each_requests_record_even_when_the_shell_reports_success(self):
        at = '2026-11-30T10:00:00Z'
        record = self.root / 'seats with spaces.json'
        seats = [('req-1', 'arena runners', 'Review patch', 'started'),
                 ('req-2', 'arena runners', 'Fix latest-filter race', 'starting'),
                 ('req-3', 'interrogate reviewers', 'Review patch', 'failed'),
                 ('req-4', 'bug-fix', 'Fix issue', 'started')]
        compare.write_json(record, {'seats': [
            *[{'request_id': req, 'role': role, 'task_title': title, 'status': status, 'requested': at}
              for req, role, title, status in seats],
            {'request_id': 'req-11', 'role': 'arena runners', 'status': 'started', 'requested': '2026-11-30T09:59:57Z'}]})
        start = 'python3 hstack_seats.py start'
        cmd = ' ; '.join(f'{start} --role "{role}" --record "{record}" --task-title "{title}" | tail -1'
                         for _, role, title, _ in seats)
        pair = bash('batch', cmd, at)
        # An old status for req-1, two lost results, and a truncated JSON receipt for req-3.
        pair[1]['message']['content'][0]['content'] = 'HSTACK_START status=unknown exit=3 request=req-1\n"request_id": "req-3"'
        repeated = bash('again', f'{start} --role "arena runners"', at)
        repeated[1]['message']['content'][0]['content'] = 'HSTACK_START status=started exit=0 request=req-1'
        session = self.analyze([*pair, *repeated])
        calls = session['review_calls']
        self.assertEqual(calls['seat_starts'], {'arena runners': 1, 'bug-fix': 1})
        self.assertEqual(calls['refused_starts'], {'interrogate reviewers': 1})
        self.assertEqual(calls['unknown_requests'], {'req-2': 'arena runners'})
        self.assertEqual({a['request_id']: a['phase'] for a in session['seat_attempts']}, {
            'req-1': 'review', 'req-2': 'implementation', 'req-3': 'review', 'req-4': 'implementation'})
        self.assertEqual(compare.describe({'session': session})['reviews'], 'seat arena runners 1')
        self.assertEqual({w['request_id'] for w in compare.started_workers(session, '/product')}, {'req-1', 'req-2', 'req-4'})

    def test_arena_uses_the_invoking_skill_for_an_unspecified_task(self):
        at = '2026-11-30T10:00:00Z'
        start = bash('s', 'python3 hstack_seats.py start --role "arena runners" --task-title "Candidate A"', at)
        start[0]['message']['usage'] = usage(5)
        session = self.analyze([*tool('r', 'Skill', {'skill': 'review:review-code'}, at),
                                *tool('a', 'Skill', {'skill': 'hstack:arena'}, at), *start])
        self.assertEqual(session['rows'][0]['phase'], 'review')
        self.assertEqual(compare.describe({'session': session})['reviews'], 'seat arena runners 1')

    def test_loop_with_hidden_output_counts_each_recorded_request(self):
        at = '2026-11-30T10:00:00Z'
        record = self.root / 'record.json'
        role = 'arena runners'
        compare.write_json(record, {'seats': [
            {'requested': at, 'role': role, 'request_id': f'req-{i}', 'status': status}
            for i, status in enumerate(('started', 'failed', 'started'))]})
        command = (f'for i in 1 2 3; do python3 hstack_seats.py start --role "{role}" '
                   f'--index "$i" --record "{record}" | tail -1; done')
        calls = self.analyze(bash('loop', command, at))['review_calls']
        self.assertEqual((calls['seat_starts'], calls['refused_starts'], calls['unknown_starts']),
                         ({role: 2}, {role: 1}, {}))

    def test_requestless_refusal_in_a_batch_does_not_take_the_recorded_seat(self):
        at = '2026-11-30T10:00:00Z'
        record = self.root / 'r.json'
        compare.write_json(record, {'seats': [{'requested': at, 'role': 'bug-fix', 'request_id': 'req-a',
                                               'status': 'started'}]})
        start = 'python3 hstack_seats.py start'
        batch = bash('batch', f'{start} --role bug-fix --record "{record}" | head -1; '
                     f'{start} --role "interrogate reviewers"', at, error=True)
        batch[1]['message']['content'][0]['content'] = 'HSTACK_START status=refused exit=2 request=none'
        calls = self.analyze(batch)['review_calls']
        self.assertEqual((calls['seat_starts'], calls['refused_starts'], calls['unknown_starts']),
                         ({'bug-fix': 1}, {'interrogate reviewers': 1}, {}))

    def test_quoted_command_substitution_consumes_the_reported_request(self):
        at = '2026-11-30T10:00:00Z'
        start = 'python3 hstack_seats.py start --role "interrogate reviewers"'
        for expression in (f'"$({start})"', f'"$(echo "$({start})")"'):
            with self.subTest(expression=expression):
                call = bash('s', f'result={expression}; echo "$result"', at)
                call[1]['message']['content'][0]['content'] = 'HSTACK_START status=started exit=0 request=req-q'
                attempt, = self.analyze(call)['seat_attempts']
                self.assertEqual((attempt['role'], attempt['request_id'], attempt['status']),
                                 ('interrogate reviewers', 'req-q', 'started'))
                # The outer echo can succeed even when the child never printed an outcome.
                call[1]['message']['content'][0]['content'] = ''
                self.assertEqual(self.analyze(call)['seat_attempts'][0]['status'], 'unknown')
        for literal in (f"echo '$({start})'", r'echo "\$(python3 hstack_seats.py start --role bug-fix)"'):
            self.assertEqual(self.analyze(bash('s', literal, at))['seat_attempts'], [])

    def test_only_opened_skills_set_a_seats_phase(self):
        at = '2026-11-30T10:00:00Z'
        previous = tool('opened', 'Skill', {'skill': 'dogfood'}, at)
        failed = tool('missing', 'Read', {'file_path': '/p/skills/interrogate/SKILL.md'}, at)
        failed[1]['message']['content'][0]['is_error'] = True
        start = bash('s', 'python3 hstack_seats.py start --role "arena runners"', at)
        start[1]['message']['content'][0]['content'] = 'HSTACK_START status=started exit=0 request=req-s'
        for earlier, expected in (([], 'other'), (previous, 'verification')):
            self.assertEqual(self.analyze([*earlier, *failed, *start])['seat_attempts'][0]['phase'], expected)

    def test_browser_groups_follow_each_transcripts_tool_order_and_keep_observations(self):
        at = '2026-11-30T10:00:00Z'
        session = self.analyze([*bash('go', 'orca goto --url / | jq .ok', at), *bash('snap', 'orca snapshot | head', at),
                                *tool('read', 'Read', {'file_path': 'src/app.js'}, at),
                                *bash('bad', 'orca click --id x', at, error=True), *bash('shot', 'orca screenshot', at),
                                *bash('suite1', 'npx playwright test', at), *bash('suite2', 'npx playwright test', at)],
                               [[*bash('other', 'orca goto --url /other', at)]])
        self.assertEqual(session['verification']['browser'], {'runs': 5, 'passed': 4})
        self.assertEqual([c['id'] for c in session['checks']], ['go', 'snap', 'bad', 'shot', 'suite1', 'suite2', 'other'])

    def test_a_start_behind_a_wrapper_or_interpreter_option_counts_and_sets_the_phase(self):
        at = '2026-11-30T10:00:00Z'
        seats = '/p/hstack/scripts/hstack_seats.py start --role "interrogate reviewers" --worktree current'
        for command in (f'timeout 900 python3 {seats}', f'python3 -u -X dev {seats}', f'nice -n 5 python3 {seats}',
                        f'env -u PYTHONPATH HSTACK=1 python3 {seats}', f'/usr/bin/env python3 {seats}',
                        f'/usr/bin/timeout 900 python3 {seats}', f'if ! python3 {seats}; then echo no; fi'):
            with self.subTest(command=command):
                start = bash('s', command, at)
                start[0]['message']['usage'] = usage(5)
                session = self.analyze(start)
                calls = session['review_calls']
                self.assertEqual({**calls['seat_starts'], **calls['unknown_starts']}, {'interrogate reviewers': 1})
                self.assertEqual(session['rows'][0]['phase'], 'review')
        for command in (f'echo python3 {seats}', f'python3 -m pytest {seats}', 'cat /p/hstack/scripts/hstack_seats.py'):
            with self.subTest(command=command):
                self.assertEqual(self.analyze(bash('s', command, at))['seat_attempts'], [])

    def test_a_skipped_foreground_start_does_not_claim_a_later_shared_record(self):
        at = '2026-11-30T10:00:00Z'
        (self.hstack / 'scripts').mkdir(parents=True)
        (self.hstack / 'scripts/hstack_seats.py').write_text('# HSTACK_START\n')
        record = self.root / 'shared.json'
        compare.write_json(record, {'seats': [{'requested': '2026-11-30T10:00:05Z',
                                               'role': 'bug-fix', 'request_id': 'another', 'status': 'started'}]})
        command = f'false && python3 hstack_seats.py start --role bug-fix --record "{record}"'
        call = bash('skip', command, at, error=True)
        call[1]['message']['content'][0]['content'] = 'Exit code 1'
        self.assertEqual(self.analyze(call)['seat_attempts'], [])
        # An interrupted call can stay unknown, but cannot claim the unrelated request.
        call[1]['message']['content'][0]['content'] = 'interrupted'
        attempt, = self.analyze(call)['seat_attempts']
        self.assertEqual((attempt['request_id'], attempt['status']), (None, 'unknown'))

    def test_file_redirects_belong_to_the_start_or_its_enclosing_group(self):
        at = '2026-11-30T10:00:00Z'
        (self.hstack / 'scripts').mkdir(parents=True)
        (self.hstack / 'scripts/hstack_seats.py').write_text('# HSTACK_START\n')
        start = 'python3 hstack_seats.py start --role'
        for first in (f'{start} bug-fix >/dev/null', f'({start} bug-fix) > seat.log',
                      f'(({start} bug-fix; echo done)) > seat.log', f'{{ {start} bug-fix; }} > seat.log',
                      f'{start} bug-fix | head -1'):
            with self.subTest(first=first):
                batch = bash('batch', f'{first}; {start} "interrogate reviewers"', at)
                batch[1]['message']['content'][0]['content'] = 'HSTACK_START status=started exit=0 request=req-review'
                calls = self.analyze(batch)['review_calls']
                self.assertEqual(calls['seat_starts'], {'interrogate reviewers': 1})
                self.assertEqual(calls['unknown_starts'], {'bug-fix': 1})

    def test_one_status_line_between_two_pipes_does_not_identify_a_role(self):
        start = 'python3 hstack_seats.py start --role'
        batch = bash('batch', f'{start} bug-fix | head -1; {start} "interrogate reviewers" | cat',
                     '2026-11-30T10:00:00Z')
        batch[1]['message']['content'][0]['content'] = 'HSTACK_START status=started exit=0 request=req'
        calls = self.analyze(batch)['review_calls']
        self.assertEqual(calls['seat_starts'], {})
        self.assertEqual(calls['unknown_starts'], {'bug-fix': 1, 'interrogate reviewers': 1})

    def test_relative_record_after_cd_recovers_start_with_truncated_output(self):
        at = '2026-11-30T10:00:00Z'
        product = self.root / 'my product'
        product.mkdir()
        compare.write_json(product / 'run.json', {'seats': [
            {'request_id': 'req-review', 'role': 'interrogate reviewers', 'requested': at, 'status': 'started'}]})
        # A second run in the original cwd makes wrong attribution observable.
        compare.write_json(self.root / 'run.json', {'seats': [
            {'request_id': 'req-parent', 'role': 'interrogate reviewers', 'requested': at, 'status': 'failed'}]})
        start = ("python3 hstack_seats.py start --role 'interrogate reviewers' "
                 "--worktree current --record run.json | head -1")
        for prefix, cwd, expected in [
            ("cd -- 'my product' && ", self.root, 'started'),
            ("cd 'my product' || exit 1\n", self.root, 'started'),
            ("cd 'my product'\n", self.root, 'started'),
            ("cd 'my product'; ", self.root, 'started'),
            ("cd 'my product'; (cd ..); ", self.root, 'started'),
            ("(cd 'my product'); ", self.root, 'refused'),
            ("cd 'my product' | cat; ", self.root, 'refused'),
            ("false || ", self.root, 'refused'),
            ("cd 'my product' || exit 1; false || ", self.root, 'started'),
            ("test -d marker || cd 'my product'; ", self.root, 'unknown'),
            ("test -d marker && cd 'my product'; ", self.root, 'unknown'),
            ('cd "$(pwd)" && ', product, 'started'),
            ('cd "$(other)" && ', product, 'unknown'),
        ]:
            with self.subTest(prefix=prefix):
                call = bash('review', prefix + start, at)
                call[0]['cwd'] = str(cwd)
                call[1]['message']['content'][0]['content'] = '{'
                attempt, = self.analyze(call)['seat_attempts']
                self.assertEqual(attempt['status'], expected)
                self.assertEqual(attempt['request_id'], {'started': 'req-review', 'refused': 'req-parent', 'unknown': None}[expected])

        for expression in (f'$({start})', f'$(echo "$({start})")'):
            with self.subTest(expression=expression):
                call = bash('review', f"cd 'my product' && result={expression}", at)
                call[0]['cwd'] = str(self.root)
                attempt, = self.analyze(call)['seat_attempts']
                self.assertEqual((attempt['status'], attempt['request_id']), ('started', 'req-review'))

    def test_a_background_start_counts_once_with_the_record_it_wrote(self):
        record = self.root / 'run.json'
        compare.write_json(record, {'seats': [{'request_id': 'req-bg', 'role': 'interrogate reviewers', 'status': 'started',
                                               'requested': '2026-11-30T10:00:05Z', 'worktree': 'current'}]})
        command = f'python3 hstack_seats.py start --role "interrogate reviewers" --worktree current --record "{record}"'
        start = bash('bg', command, '2026-11-30T10:00:00Z')
        start[0]['message']['content'][0]['input']['run_in_background'] = True
        start[1]['message']['content'][0]['content'] = 'Command running in background with ID: b1'
        # The request is written after the call returned, and its ID shows up later.
        later = tool('out', 'BashOutput', {'bash_id': 'b1'}, '2026-11-30T10:00:30Z')
        later[1]['message']['content'][0]['content'] = 'HSTACK_START status=started exit=0 request=req-bg'
        session = self.analyze([*start, *later])
        self.assertEqual(session['review_calls']['seat_starts'], {'interrogate reviewers': 1})
        self.assertEqual([w.get('request_id') for w in compare.started_workers(session, '/product')], ['req-bg'])
        # Without a record, the background call's success says nothing about the start.
        lost = bash('bg2', 'python3 hstack_seats.py start --role bug-fix --worktree current', '2026-11-30T10:00:00Z')
        lost[0]['message']['content'][0]['input']['run_in_background'] = True
        lost[1]['message']['content'][0]['content'] = 'Command running in background with ID: b2'
        calls = self.analyze(lost)['review_calls']
        self.assertEqual((calls['seat_starts'], calls['unknown_starts']), ({}, {'bug-fix': 1}))

    def test_a_start_the_shell_skipped_after_the_start_before_it_does_not_count(self):
        at = '2026-11-30T10:00:00Z'
        start = 'python3 hstack_seats.py start --worktree current --role'
        cases = [
            (f'{start} bug-fix && {start} "interrogate reviewers" && {start} "arena cross-judge pool"',
             'HSTACK_START status=refused exit=2 request=none', ({}, {'bug-fix': 1}, {})),
            (f'{start} bug-fix && {start} "interrogate reviewers"',
             'HSTACK_START status=unknown exit=3 request=req-u', ({}, {}, {'bug-fix': 1})),
            (f'{start} bug-fix || {start} "interrogate reviewers"',
             'HSTACK_START status=started exit=0 request=req-s', ({'bug-fix': 1}, {}, {})),
            (f'! {start} bug-fix && {start} "interrogate reviewers" && {start} "arena cross-judge pool"',
             'HSTACK_START status=started exit=0 request=req-s', ({'bug-fix': 1}, {}, {})),
            # Without a record or a known status-printing script, either start may own the one line.
            (f'{start} bug-fix | tail -1; {start} "interrogate reviewers"',
             'HSTACK_START status=refused exit=2 request=none', ({}, {}, {'bug-fix': 1, 'interrogate reviewers': 1})),
        ]
        for command, output, expected in cases:
            with self.subTest(command=command):
                call = bash('chain', command, at, error=True)
                call[1]['message']['content'][0]['content'] = output
                calls = self.analyze(call)['review_calls']
                self.assertEqual((calls['seat_starts'], calls['refused_starts'], calls['unknown_starts']), expected)

    def test_a_start_the_shell_never_ran_does_not_count(self):
        # This hstack copy ends every start with its status line, as 483204d and later do.
        (self.hstack / 'scripts').mkdir(parents=True)
        (self.hstack / 'scripts/hstack_seats.py').write_text("print('HSTACK_START status=started exit=0 request=x')\n")
        old = self.root / 'product/plugins/hstack/scripts/hstack_seats.py'
        old.parent.mkdir(parents=True)
        old.write_text("print('refused before starting anything:')\n")
        at = '2026-11-30T10:00:00Z'
        start = 'python3 hstack_seats.py start --worktree current --role'
        cases = [
            (f'false && {start} bug-fix', 'Exit code 1', True, ({}, {}, {})),
            (f'true || {start} bug-fix', '', False, ({}, {}, {})),
            (f'if false; then {start} bug-fix; fi', '', False, ({}, {}, {})),
            # The one line belongs to the start no command guards.
            (f'false && {start} bug-fix; {start} "interrogate reviewers"',
             'HSTACK_START status=started exit=0 request=req-b', False, ({'interrogate reviewers': 1}, {}, {})),
            # A pipe can drop the line, and a timeout can stop start before it prints it.
            (f'true && {start} bug-fix | head -1', '{', False, ({}, {}, {'bug-fix': 1})),
            (f'true && {start} bug-fix', 'Command timed out after 2m 0s', True, ({}, {}, {'bug-fix': 1})),
            # A session can run an older copy that prints no line, such as the product's own.
            (f'false && python3 {old} start --worktree current --role bug-fix', 'Exit code 1', True, ({}, {}, {'bug-fix': 1})),
            (f'python3 {old} start --worktree current --role bug-fix', 'Exit code 2\nrefused before starting anything:',
             True, ({}, {'bug-fix': 1}, {})),
        ]
        for command, output, error, expected in cases:
            with self.subTest(command=command):
                call = bash('c', command, at, error=error)
                call[1]['message']['content'][0]['content'] = output
                calls = self.analyze(call)['review_calls']
                self.assertEqual((calls['seat_starts'], calls['refused_starts'], calls['unknown_starts']), expected)

    def test_skipped_review_seat_receives_no_review_tokens(self):
        (self.hstack / 'scripts').mkdir(parents=True)
        (self.hstack / 'scripts/hstack_seats.py').write_text('# HSTACK_START\n')
        call = bash('skip', 'false && python3 hstack_seats.py start --role "interrogate reviewers"',
                    '2026-11-30T10:00:00Z', error=True)
        call[0]['message']['usage'] = usage(100)
        call[1]['message']['content'][0]['content'] = 'Exit code 1'
        session = self.analyze(call)
        self.assertEqual(session['seat_attempts'], [])
        self.assertEqual([(row['phase'], row['input_tokens']) for row in session['rows']], [('other', 100)])

    def test_negated_legacy_start_does_not_take_the_shells_success_as_its_own(self):
        at = '2026-11-30T10:00:00Z'
        command = '! python3 hstack_seats.py start --role bug-fix'
        calls = self.analyze(bash('negated', command, at))['review_calls']
        self.assertEqual(calls['seat_starts'], {})
        self.assertEqual(calls['unknown_starts'], {'bug-fix': 1})
        start = bash('marked', command, at)
        start[1]['message']['content'][0]['content'] = 'HSTACK_START status=refused exit=2 request=none'
        self.assertEqual(self.analyze(start)['review_calls']['refused_starts'], {'bug-fix': 1})

    def test_an_older_start_without_its_line_counts_only_the_exit_code_that_is_its_own(self):
        # Before 483204d start printed no status line, so only the exit code is left.
        at = '2026-11-30T10:00:00Z'
        start = 'python3 hstack_seats.py start --worktree current --role bug-fix'
        cases = [
            (f'false && {start}', 'Exit code 1', True, ({}, {}, {'bug-fix': 1})),
            (f'true || {start}', '', False, ({}, {}, {'bug-fix': 1})),
            (f'cd /work && {start}', '', False, ({'bug-fix': 1}, {}, {})),
            (f'false || {start}', 'Exit code 2', True, ({}, {'bug-fix': 1}, {})),
        ]
        for command, output, error, expected in cases:
            with self.subTest(command=command):
                call = bash('c', command, at, error=error)
                call[1]['message']['content'][0]['content'] = output
                calls = self.analyze(call)['review_calls']
                self.assertEqual((calls['seat_starts'], calls['refused_starts'], calls['unknown_starts']), expected)

    def test_a_background_start_takes_its_outcome_from_what_the_session_read_later(self):
        start = 'python3 hstack_seats.py start --worktree current --role bug-fix'
        path = '/private/tmp/claude-501/-p/s1/tasks/bq1w2e3r4.output'
        # What Claude Code 2.1 writes: the output file, a queued task notification and a Read of the file.
        def real(line, code):
            call = bash('toolu_bg', start, '2026-11-30T10:00:00Z')
            call[0]['message']['content'][0]['input']['run_in_background'] = True
            call[1]['message']['content'][0]['content'] = (
                f'Command running in background with ID: bq1w2e3r4. Output is being written to: {path}. '
                'You will be notified when it completes. To check interim output, use Read on that file path.')
            summary = 'completed (exit code 0)' if code == 0 else f'failed with exit code {code}'
            note = (f'<task-notification>\n<task-id>bq1w2e3r4</task-id>\n<tool-use-id>toolu_bg</tool-use-id>\n'
                    f'<output-file>{path}</output-file>\n<status>{"completed" if code == 0 else "failed"}</status>\n'
                    f'<summary>Background command "Start worker" {summary}</summary>\n</task-notification>')
            entries = [*call, {'type': 'queue-operation', 'operation': 'enqueue', 'timestamp': '2026-11-30T10:00:40Z',
                               'content': note}]
            if line:
                read = tool('r', 'Read', {'file_path': path}, '2026-11-30T10:01:00Z')
                read[1]['message']['content'][0]['content'] = line
                entries += read
            return entries
        # Older Claude Code read it with BashOutput. This shape is assumed, not taken from a transcript.
        def older(line):
            call = bash('bg', start, '2026-11-30T10:00:00Z')
            call[0]['message']['content'][0]['input']['run_in_background'] = True
            call[1]['message']['content'][0]['content'] = 'Command running in background with ID: bash_1'
            read = tool('o', 'BashOutput', {'bash_id': 'bash_1'}, '2026-11-30T10:01:00Z')
            read[1]['message']['content'][0]['content'] = line
            return [*call, *read]
        started = '{"request_id": "req-s", "status": "started"}\nHSTACK_START status=started exit=0 request=req-s'
        failed = '{"request_id": "req-f", "status": "failed"}\nHSTACK_START status=failed exit=1 request=req-f'
        cases = [
            (real(started, 0), {'bug-fix': 1}, {}, ['req-s']),
            (real(failed, 1), {}, {'bug-fix': 1}, ['req-f']),
            (real(None, 0), {'bug-fix': 1}, {}, [None]),
            (real(None, 2), {}, {'bug-fix': 1}, [None]),
            (older(started), {'bug-fix': 1}, {}, ['req-s']),
            (older(failed), {}, {'bug-fix': 1}, ['req-f']),
        ]
        for entries, seats, refused, requests in cases:
            with self.subTest(entries=json.dumps(entries)[-160:]):
                session = self.analyze(entries)
                calls = session['review_calls']
                self.assertEqual((calls['seat_starts'], calls['refused_starts'], calls['unknown_starts']), (seats, refused, {}))
                self.assertEqual([a.get('request_id') for a in session['seat_attempts']], requests)

    def test_rereading_background_refusals_counts_each_output_line_once(self):
        at = '2026-11-30T10:00:00Z'
        path = '/tmp/tasks/b1.output'
        start = 'python3 hstack_seats.py start --role bug-fix'
        line = 'HSTACK_START status=refused exit=2 request=none'
        for count in (1, 2):
            with self.subTest(count=count):
                events = bash('bg', '; '.join([start] * count), at)
                events[1]['message']['content'][0]['content'] = (
                    f'Command running in background with ID: b1. Output is being written to: {path}.')
                for number in range(1, count + 1):
                    read = tool(f'partial-{number}', 'Read', {'file_path': path, 'offset': number}, at)
                    read[1]['message']['content'][0]['content'] = line
                    events.extend(read)
                for name in ('Read', 'Bash'):
                    data = {'file_path': path} if name == 'Read' else {'command': f'cat {path}'}
                    read = tool(name, name, data, at)
                    read[1]['message']['content'][0]['content'] = '\n'.join([line] * count)
                    events.extend(read)
                self.assertEqual(self.analyze(events)['review_calls']['refused_starts'], {'bug-fix': count})

    def test_a_panel_seat_takes_the_purpose_of_the_skill_that_led_to_it(self):
        at = '2026-11-30T10:00:00Z'
        def read(path):
            return tool(path, 'Read', {'file_path': f'/p/hstack/skills/{path}'}, at)
        principle = read('principle-separate-before-serializing-shared-state/SKILL.md')
        flows = [
            ('review', [tool('b', 'Skill', {'skill': 'hstack:blast-radius'}, at), tool('a', 'Skill', {'skill': 'hstack:arena'}, at)]),
            ('implementation', [read('poteto-mode/SKILL.md'), read('poteto-mode/playbooks/feature.md'),
                                read('arena/SKILL.md'), principle]),
            ('review', [tool('r', 'Skill', {'skill': 'review:review-code'}, at), read('poteto-mode/SKILL.md'), principle]),
            ('other', [read('poteto-mode/SKILL.md'), read('poteto-mode/playbooks/investigation.md'), read('arena/SKILL.md')]),
        ]
        start = bash('s', 'python3 hstack_seats.py start --role "arena runners" --worktree current --task-title "Candidate A"', at)
        for expected, opens in flows:
            with self.subTest(opens=[c[0]['message']['content'][0]['input'] for c in opens]):
                session = self.analyze([*[entry for pair in opens for entry in pair], *start])
                self.assertEqual([a['phase'] for a in session['seat_attempts']], [expected])

    def test_a_call_made_inside_repl_sets_the_phase_of_the_message_that_wrote_the_script(self):
        script = {'type': 'assistant', 'uuid': 'u1', 'timestamp': '2026-11-30T10:00:00Z', 'message': {
            'id': 'msg-repl', 'usage': usage(50), 'content': [{'type': 'tool_use', 'id': 'r1', 'name': 'REPL', 'input': {}}]}}
        inner = {'type': 'assistant', 'uuid': 'v1', 'parentUuid': 'u1', 'isVirtual': True, 'timestamp': '2026-11-30T10:00:01Z',
                 'message': {'id': 'virtual-1', 'model': '<synthetic>', 'usage': usage(0), 'content': [
                     {'type': 'tool_use', 'id': 'b1', 'name': 'Bash', 'input': {'command': 'node --test'}}]}}
        rows = self.analyze([script, inner, reply('msg-text', usage(9))])['rows']
        self.assertEqual({r['origin'].split('#')[1]: r['phase'] for r in rows}, {'msg-repl': 'verification', 'msg-text': 'other'})

    def test_a_message_that_edits_and_runs_tests_splits_its_tokens_evenly(self):
        script = {'type': 'assistant', 'uuid': 'u1', 'timestamp': '2026-11-30T10:00:00Z', 'message': {
            'id': 'msg-repl', 'usage': usage(51), 'content': [{'type': 'tool_use', 'id': 'r1', 'name': 'REPL', 'input': {}}]}}
        inner = {'type': 'assistant', 'uuid': 'v1', 'parentUuid': 'u1', 'isVirtual': True, 'timestamp': '2026-11-30T10:00:01Z',
                 'message': {'id': 'virtual-1', 'model': '<synthetic>', 'usage': usage(0), 'content': [
                     {'type': 'tool_use', 'id': 'e1', 'name': 'Edit', 'input': {'file_path': 'src/a.js'}},
                     {'type': 'tool_use', 'id': 'b1', 'name': 'Bash', 'input': {'command': 'node --test'}}]}}
        rows = self.analyze([script, inner])['rows']
        self.assertEqual([(r['phase'], r['input_tokens'], r['output_tokens']) for r in rows],
                         [('verification', 26, 1), ('implementation', 25, 0)])

    def test_a_subagent_message_no_rule_matches_takes_the_phase_of_the_agent_call(self):
        start = tool('ag', 'Agent', {'subagent_type': 'general-purpose', 'description': 'Review the diff', 'prompt': 'x'},
                     '2026-11-30T10:00:00Z')
        reading = tool('rd', 'Read', {'file_path': 'src/a.py'}, '2026-11-30T10:00:01Z')
        editing = tool('ed', 'Edit', {'file_path': 'src/a.py'}, '2026-11-30T10:00:02Z')
        for entry in (*reading, *editing):
            if entry['type'] == 'assistant':
                entry['message']['usage'] = usage(10)
        self.root.joinpath('subagents').mkdir()
        compare.write_json(self.root / 'subagents/agent-0.meta.json', {'toolUseId': 'ag'})
        rows = self.analyze(start, [[*reading, *editing]])['rows']
        self.assertEqual([(r['source'], r['phase']) for r in rows], [('subagent', 'review'), ('subagent', 'implementation')])
        start[0]['message']['content'][0]['input']['description'] = 'Fix latest-filter race'
        rows = self.analyze(start, [[*reading, *editing]])['rows']
        self.assertEqual([r['phase'] for r in rows], ['implementation', 'implementation'])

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


class PhaseTests(unittest.TestCase):
    """The rule table in hstack_compare.PHASE_RULES, one case per rule."""

    def test_each_rule(self):
        cli = compare.load_cases()['cli-seats']['verification']
        seats = 'python3 $H/scripts/hstack_seats.py start'
        cases = [
            ('review', use('Bash', command=f'{seats} --role "interrogate reviewers" --worktree current'), ()),
            ('review', use('Bash', command=f"{seats} \\\n  --role 'arena cross-judge pool' --worktree current"), ()),
            ('review', use('Skill', skill='hstack:arena'), ()),
            ('review', use('Read', file_path='/p/hstack/skills/interrogate/SKILL.md'), ()),
            ('review', use('Agent', subagent_type='general-purpose', description='AE-1 code review', prompt='x'), ()),
            ('verification', use('Bash', command='python3 plugins/hstack/scripts/hstack_seats.py --seats s.md validate --offline'), cli),
            ('verification', use('Bash', command='cd web && PATH=/x:$PATH npx jest src'), ()),
            ('verification', use('Bash', command='python3 -m unittest discover -s scripts/tests'), ()),
            ('verification', use('Bash', command="orca 'eval' '--page' 'p1' '--expression' '1+1' --json"), ()),
            ('verification', use('Bash', command='python3 -m unittest scripts/tests/test_hstack_seats.py'), cli),
            ('implementation', use('Edit', file_path='a.py'), ()),
            ('implementation', use('Bash', command="sed -i '' s/a/b/ src/a.py"), ()),
            ('implementation', use('Bash', command="cat > src/a.test.ts <<'EOF'\njest.mock('./api')\nEOF"), ()),
            ('verification', use('Bash', command='orca keypress --key Tab'), WEB),
            ('other', use('Read', file_path='playwright.config.ts'), WEB),
            ('other', use('Bash', command='grep -n "node --test" README.md'), WEB),
            ('other', use('Bash', command='npm ls playwright'), WEB),
            ('other', use('Read', file_path='src/a.py'), ()),
            ('other', use('Write', file_path='/private/tmp/claude-501/p/s/scratchpad/seats.md'), ()),
            ('other', use('Bash', command='git add scripts/tests/test_hstack_seats.py plugins/hstack/scripts/hstack_seats.py'), cli),
            ('other', use('Bash', command='orca terminal wait --terminal t1 --for exit'), ()),
            ('other', use('Bash', command='grep -n "jest" README.md > /tmp/hits.txt'), ()),
            ('other', use('Bash', command=f'{seats} --role "arena runners" --worktree new-child'), ()),
            ('other', use('Bash', command=f'{seats} --help'), ()),
            ('implementation', use('Agent', subagent_type='general-purpose', description='Implement the fix', prompt='then review it'), ()),
        ]
        for expected, call, verification in cases:
            with self.subTest(call=call['subject']):
                self.assertEqual(compare.classify([call], verification), expected)
        self.assertEqual(compare.classify([]), 'other')

    def test_a_review_call_wins_and_other_phases_are_all_kept(self):
        edit, test = use('Edit', file_path='a.py'), use('Bash', command='node --test')
        judge = use('Bash', command='python3 hstack_seats.py start --role "arena cross-judge pool" --worktree current')
        self.assertEqual(compare.phases_of([edit, test]), ('verification', 'implementation'))
        self.assertEqual(compare.phases_of([test, edit, judge]), ('review',))
        self.assertEqual(compare.phases_of([use('Read', file_path='a.py')]), ('other',))
        self.assertEqual(compare.classify([edit, test]), 'verification')

    def test_worker_phase_by_role(self):
        self.assertEqual(compare.worker_phase('arena cross-judge pool', None), 'review')
        self.assertEqual(compare.worker_phase('arena runners', None), 'other')
        self.assertEqual(compare.worker_phase('arena runners', 'Verification of race'), 'verification')
        self.assertEqual(compare.worker_phase('swarm workers', 'Fix latest-filter race'), 'implementation')
        self.assertEqual(compare.worker_phase('swarm workers', 'Preview latest contest'), 'other')
        self.assertEqual(compare.worker_phase('swarm workers', 'Verify the login flow'), 'verification')
        self.assertEqual(compare.worker_phase('swarm workers', None), 'other')

    def test_task_words_match_english_endings_and_korean_particles(self):
        titles = {'로그인 버그 수정하기': 'implementation', '코드리뷰': 'review', '리뷰를 부탁': 'review',
                  '패치 검토용': 'review', '구현하기': 'implementation', '테스트를 작성': 'verification',
                  'Tested the fix': 'verification', 'Reproduced the race': 'verification',
                  'Verifies login': 'verification', 'bugfix login': 'implementation', 'Judgement of candidates': 'review',
                  '프리뷰 화면': 'other', '콘테스트 준비': 'other', 'Preview latest contest': 'other',
                  'Fix latest-filter race': 'implementation'}
        for title, phase in titles.items():
            with self.subTest(title=title):
                self.assertEqual(compare.worker_phase('swarm workers', title), phase)
        descriptions = {'코드 리뷰를 부탁': 'review', '변경 검토해줘': 'review', '버그 수정하기': 'implementation',
                        '재현 테스트': 'verification', 'Second opinion on the diff': 'review'}
        for description, phase in descriptions.items():
            with self.subTest(description=description):
                call = use('Agent', subagent_type='general-purpose', description=description, prompt='x')
                self.assertEqual(compare.classify([call]), phase)

    def test_readme_prints_the_same_rules_in_the_same_order(self):
        readme = (ROOT / 'scripts/behavioral/README.md').read_text()
        places = [readme.find(f'| {phase} | {catches} |') for phase, catches, _, _ in compare.PHASE_RULES]
        self.assertNotIn(-1, places)
        self.assertEqual(places, sorted(places))


    def test_readme_lists_each_skill_with_its_phase(self):
        readme = (ROOT / 'scripts/behavioral/README.md').read_text()
        rows = readme[readme.index('| Skill | Phase |'):].split('\n\n')[0].splitlines()[2:]
        listed = {name: row.rsplit('|', 2)[1].strip() for row in rows
                  for name in re.findall(r'`([^`]+)`', row.rsplit('|', 2)[0])}
        self.assertEqual(listed, compare.SKILL_PHASES)


class WorkerTests(unittest.TestCase):
    """Matching workers to the sessions their CLIs wrote, with files under a temporary HOME."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name).resolve()
        patcher = mock.patch.dict(os.environ, {'HOME': str(self.home), 'CLAUDE_CONFIG_DIR': str(self.home / '.claude'),
                                               'ORCA_CODEX_HOME': str(self.home / 'orca-codex'), 'CODEX_HOME': ''})
        patcher.start(); self.addCleanup(patcher.stop)
        self.wt = self.home / 'wt'

    def test_codex_rollout_matched_by_folder_and_start_window_takes_the_last_cumulative_count(self):
        day = self.home / '.codex/sessions/2026/11/30'
        rollout(day / 'rollout-early.jsonl', self.wt, '2026-11-30T09:59:00Z', [(1000, 0, 10)])
        rollout(day / 'rollout-elsewhere.jsonl', self.home / 'other', '2026-11-30T10:00:03Z', [(1000, 0, 10)])
        rollout(day / 'rollout-match.jsonl', self.wt, '2026-11-30T10:00:03Z', [(100, 50, 5), (250, 200, 20)], 'thread-1')
        rollout(day / 'rollout-child.jsonl', self.wt, '2026-11-30T10:00:30Z', [(40, 0, 4)], parent='thread-1')
        rollout(self.home / 'orca-codex/sessions/2026/11/30/rollout-orca.jsonl', self.home / 'wt2', '2026-11-30T10:00:04Z', [(7, 0, 1)])
        first, second, third = (seat_worker('codex', self.wt), seat_worker('codex', self.home / 'wt2'),
                                seat_worker('codex', self.wt, '2026-11-30T10:00:01+00:00'))
        compare.worker_usage([first, second, third])
        self.assertEqual([Path(f).name for f in first['files']], ['rollout-match.jsonl', 'rollout-child.jsonl'])
        self.assertEqual(tokens(first), {'input_tokens': 290, 'cached_input_tokens': 200, 'output_tokens': 24})
        self.assertEqual({r['phase'] for r in first['rows']}, {'review'})
        self.assertEqual([Path(f).name for f in second['files']], ['rollout-orca.jsonl'])
        self.assertFalse(third['matched'])
        self.assertIn('no codex session in', third['reason'])
        self.assertIsNone(third['rows'][0]['input_tokens'])

    def test_claude_worker_counts_each_message_once_and_skips_the_coordinator(self):
        folder = self.home / '.claude/projects' / re.sub(r'[^A-Za-z0-9]', '-', str(self.wt))
        def opened(at):
            return {'type': 'user', 'cwd': str(self.wt), 'timestamp': at, 'message': {'content': 'hi'}}
        write_jsonl(folder / 'coordinator.jsonl', [opened('2026-11-30T10:00:01Z'), reply('c1', usage(999))])
        split = reply('m1', usage(100))
        write_jsonl(folder / 'worker.jsonl', [opened('2026-11-30T10:00:04Z'), split, {**split, 'uuid': 'b'}, reply('m2', usage(10))])
        write_jsonl(folder / 'worker/subagents/agent-1.jsonl', [reply('m3', usage(1)), split])
        worker = seat_worker('claude', self.wt)
        compare.worker_usage([worker], exclude={'coordinator'})
        self.assertEqual(Path(worker['files'][0]).name, 'worker.jsonl')
        self.assertEqual(tokens(worker)['input_tokens'], 111)
        self.assertEqual(len(worker['rows']), 3)

    def test_agy_usage_from_the_conversation_database(self):
        folder = self.home / '.gemini/antigravity-cli/conversations'
        folder.mkdir(parents=True)
        start = int(datetime(2026, 11, 30, 10, 0, 4, tzinfo=timezone.utc).timestamp())
        for name, where, calls in (('other', self.home / 'x', [pb((2, 5))]),
                                   ('match', self.wt, [pb((2, 100), (3, 7), (5, 900)), pb((2, 50), (3, 3), (4, 10), (5, 1000))])):
            with sqlite3.connect(folder / f'{name}.db') as db:
                db.execute('create table trajectory_metadata_blob (id text, data blob)')
                db.execute('create table gen_metadata (idx integer, data blob)')
                db.execute('insert into trajectory_metadata_blob values (?, ?)',
                           ('main', pb((1, pb((1, f'file://{where}'))), (2, pb((1, start))))))
                db.executemany('insert into gen_metadata values (?, ?)',
                               [(i, pb((1, pb((4, usage_stats))))) for i, usage_stats in enumerate(calls)])
        worker = seat_worker('agy', self.wt)
        compare.worker_usage([worker])
        self.assertEqual(Path(worker['files'][0]).name, 'match.db')
        self.assertEqual(tokens(worker), {'input_tokens': 2060, 'cached_input_tokens': 1900, 'output_tokens': 10})

    def test_unmatched_workers_are_kept_and_read_unmeasured(self):
        runs = self.home / '.local/state/hm2/hstack/runs'
        runs.mkdir(parents=True)
        seat = {'role': 'interrogate reviewers', 'seat': {'cli': 'agy', 'model': 'gemini-x', 'effort': None},
                'worktree': 'path:/nowhere', 'requested': '2026-11-30T10:00:00+00:00', 'status': 'started'}
        compare.write_json(runs / 'r.json', {'seats': [
            {**seat, 'request_id': 'req-1', 'dispatch_id': 'ctx_1'},
            {**seat, 'request_id': 'req-2', 'status': 'failed'},
            {**seat, 'request_id': 'req-other-session'}]})
        at = seat['requested']
        transcript = self.home / 'main.jsonl'
        dispatched = bash('a', 'python3 hstack_seats.py start --role "interrogate reviewers"', at)
        dispatched[0]['message']['usage'] = usage(30)
        dispatched[1]['message']['content'][0]['content'] = '{"request_id": "req-1", "status": "started"}'
        write_jsonl(transcript, [*dispatched, user('req-2'),
                                 *bash('b', 'python3 hstack_seats.py start --role "arena runners"', at)])
        session = compare.analyze([transcript], WEB, '/hstack')
        workers = compare.worker_usage(compare.started_workers(session, '/product'))
        self.assertEqual([w['role'] for w in workers], ['interrogate reviewers', 'arena runners'])
        self.assertTrue(all(w['rows'][0]['input_tokens'] is None for w in workers))
        cells = compare.usage_cells(session, workers)
        self.assertEqual(cells['workers'], '0/2')
        self.assertTrue(cells['worker_phases'].startswith(compare.UNMEASURED + ': interrogate reviewers agy gemini-x'))
        self.assertEqual(cells['share'], f'review 100%, verification 0% ({compare.UNMEASURED}: '
                                         'interrogate reviewers agy gemini-x, arena runners)')

    def test_a_start_left_starting_reads_unknown(self):
        # Its answer was never written, so the session ended without knowing it.
        runs = self.home / '.local/state/hm2/hstack/runs'
        runs.mkdir(parents=True)
        compare.write_json(runs / 'r.json', {'seats': [{
            'request_id': 'req-1', 'role': 'interrogate reviewers', 'seat': {'cli': 'codex'},
            'worktree': 'current', 'requested': '2026-11-30T10:00:00+00:00', 'status': 'starting'}]})
        transcript = self.home / 'main.jsonl'
        write_jsonl(transcript, [user('req-1')])
        session = compare.analyze([transcript], WEB, '/hstack')
        [worker] = compare.started_workers(session, '/product')
        self.assertEqual(worker['start_status'], 'unknown')
        self.assertEqual(session['review_calls']['unknown_requests'], {'req-1': 'interrogate reviewers'})


class LaunchCheckTests(unittest.TestCase):
    """registered() reads the session transcript the way launch does after it types the prompt."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        patcher = mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(self.root)})
        patcher.start(); self.addCleanup(patcher.stop)

    def check(self, *texts):
        write_jsonl(self.root / 'projects/slug/s.jsonl', [user(t) for t in texts])
        return compare.registered('s', '/hstack:hstack', '/runs/a/hstack')

    def test_only_a_command_or_the_run_copy_of_a_skill_counts(self):
        command = '<command-message>hstack:hstack</command-message>\n<command-name>/hstack:hstack</command-name>'
        self.assertIn('<command-name>/hstack:hstack</command-name>', self.check(command))
        self.assertIn('/runs/a/hstack/skills/hstack', self.check('Base directory for this skill: /runs/a/hstack/skills/hstack'))
        self.assertIsNone(self.check('<pasted_content id="cd6f">\n/hstack:hstack # BUG-1\n</pasted_content id="cd6f">'))
        self.assertIsNone(self.check('Base directory for this skill: /h/.claude/plugins/cache/hm2/hstack/0.5.1/skills/hstack'))
        self.assertIsNone(self.check('Base directory for this skill: /runs/a/hstack-other/skills/hstack'))


class TableTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        patcher = mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(self.root / 'config'), 'HOME': str(self.root / 'home'),
                                               'ORCA_CODEX_HOME': '', 'CODEX_HOME': ''})
        patcher.start(); self.addCleanup(patcher.stop)

    def run_dir(self, arm, commit='c1', session=None, model=compare.MODEL, grade=None, extra=(), status='started', directory=None):
        path = self.root / (directory or arm)
        path.mkdir()
        compare.write_json(path / 'run.json', {
            'case': 'web-project-list', 'arm': arm, 'product': str(path / 'product'),
            'product_commit': commit, 'request_sha256': 'r', 'hstack': str(path / 'hstack'),
            'hstack_source': {'kind': 'commit', 'commit': 'h'}})
        if session:
            compare.write_json(path / 'launch.json', {'launches': [
                {'session_id': session, 'model': model, 'effort': compare.EFFORT, 'claude_version': '1', 'status': status}]})
            write_jsonl(self.root / f'config/projects/slug/{session}.jsonl',
                        [user(f'Base directory for this skill: {path}/hstack/skills/hstack'), reply('m', usage(7)),
                         *bash('a', 'node --test', '2026-11-30T10:00:00Z'), *extra])
            write_jsonl(self.root / f'config/projects/slug/{session}/subagents/agent-1.jsonl', [reply('s', usage(3))])
        (path / 'product').mkdir()
        if grade:
            compare.write_json(path / 'grade.json', {**grade, 'case': 'web-project-list', 'product': str((path / 'product').resolve()),
                                                     'product_digest': compare.digest(path / 'product')})
        return path

    def test_one_row_per_case_and_arm_and_missing_run_is_not_run(self):
        ran = self.run_dir('current', session='s-1', grade={'status': 'passed', 'missed_regressions': []})
        missing = self.run_dir('candidate')
        markdown, data = compare.table([missing, ran])
        rows = [line for line in markdown.splitlines() if line.startswith('| web-project-list |')]
        self.assertEqual(len(rows), 2)
        self.assertEqual([r['arm'] for r in data['rows']], ['candidate', 'current'])
        candidate, current = rows
        self.assertEqual(candidate.count('not run'), 14)
        self.assertNotIn('passed', candidate)
        self.assertIn('| node --test 1/1 | 0 |  | 0 | passed |', current)
        self.assertIn('| 12 (cache read 0, output 2) |', current)
        self.assertIn('| yes |', current)
        self.assertTrue((ran / 'transcripts/main.jsonl').is_file())
        self.assertTrue((ran / 'transcripts/subagents/agent-1.jsonl').is_file())

    def test_planned_aa_and_ab_repetitions_produce_medians_and_iqrs_for_measured_values(self):
        argv = [sys.executable, compare.__file__, 'plan', '--case', 'web-project-list', '--comparison', 'both', '--seed', '122']
        schedule = json.loads(subprocess.check_output(argv))
        self.assertEqual(schedule, compare.plan(['web-project-list'], 'both', 5, 122))
        self.assertNotEqual(schedule['runs'], compare.plan(['web-project-list'], 'both', 5, 123)['runs'])
        with self.assertRaises(ValueError):
            compare.plan(['web-project-list'], 'aa', 4, 1)
        sizes, paths = {}, []
        for run in schedule['runs']:
            arm, name = run['arm'], run['directory']
            sizes[arm] = sizes.get(arm, 0) + 1
            tokens = [1, 2, 4, 8, 100][sizes[arm] - 1]
            path = self.run_dir(arm, session=name, directory=name, extra=[reply('extra', usage(tokens))])
            metadata = compare.read_json(path / 'run.json')
            metadata['hstack_source']['digest'] = 'B' if arm == 'candidate' else 'A'
            compare.write_json(path / 'run.json', metadata)
            paths.append(path)
        self.assertEqual(sizes, {'current': 5, 'candidate': 5, 'control': 5})
        self.assertTrue(all(len({r['arm'] for r in schedule['runs'][i:i+3]}) == 3 for i in range(0, 15, 3)))
        paths.append(self.run_dir('control', directory='not-run'))
        metadata = compare.read_json(paths[-1] / 'run.json')
        metadata['hstack_source']['digest'] = 'A'
        compare.write_json(paths[-1] / 'run.json', metadata)
        markdown, data = compare.table([*paths, paths[0]])
        self.assertEqual(len(data['rows']), 16)
        for group in data['arm_statistics']:
            self.assertEqual(group['runs'], 5)
            self.assertEqual(group['metrics']['session_tokens'], {'n': 5, 'median': 17, 'q1': 15, 'q3': 21, 'iqr': 6})
            self.assertEqual(group['metrics']['repro_to_verified_seconds'], {'n': 0})
        self.assertFalse(any('digest' in message for message in data['mismatches']))
        self.assertRegex(markdown, r'\| session_tokens \| 5 \| 17 \| 6(?:\.0)? \|')
        control = next(r for r in data['rows'] if r['arm'] == 'control' and r['session'])
        control['hstack'] = {'digest': 'different'}
        self.assertTrue(any('A/A control' in m for m in compare.mismatches(data['rows'])))
        small = compare.arm_statistics([control])[0]['metrics']['session_tokens']
        self.assertEqual(small, {'n': 1})

    def test_grade_counts_when_the_started_run_has_no_transcript(self):
        path = self.run_dir('current', session='started', grade={'status': 'failed', 'missed_regressions': ['retry']})
        (self.root / 'config/projects/slug/started.jsonl').unlink()
        summary, = compare.arm_statistics([compare.summarize(path)])
        self.assertEqual(summary['runs'], 1)
        self.assertEqual(summary['metrics']['missed_regressions'], {'n': 1})
        self.assertEqual(summary['metrics']['session_tokens'], {'n': 0})
        copied = self.root / 'copy'
        shutil.copytree(path, copied)
        with self.assertRaisesRegex(ValueError, 'duplicate session ID'):
            compare.table([path, copied])

    def test_the_row_splits_tokens_by_phase_and_adds_the_workers(self):
        runs = self.root / 'home/.local/state/hm2/hstack/runs'
        runs.mkdir(parents=True)
        compare.write_json(runs / 'r.json', {'seats': [{
            'request_id': 'req-9', 'role': 'interrogate reviewers', 'seat': {'cli': 'codex', 'model': None, 'effort': None},
            'worktree': 'current', 'requested': '2026-11-30T10:00:00+00:00', 'status': 'started'}]})
        start = [{'type': 'assistant', 'timestamp': '2026-11-30T10:00:00Z', 'message': {'id': 'msg-s', 'usage': usage(20), 'content': [
                     {'type': 'tool_use', 'id': 's1', 'name': 'Bash', 'input': {
                         'command': 'python3 h/hstack_seats.py start --role "interrogate reviewers" --worktree current'}}]}},
                 {'type': 'user', 'timestamp': '2026-11-30T10:00:05Z', 'message': {'content': [
                     {'type': 'tool_result', 'tool_use_id': 's1', 'content': '{"request_id": "req-9", "status": "started"}'}]}}]
        path = self.run_dir('current', session='s-5', extra=start)
        rollout(self.root / 'home/.codex/sessions/2026/11/30/rollout-w.jsonl', self.root / 'current/product',
                '2026-11-30T10:00:03Z', [(1000, 400, 50)])
        markdown, data = compare.table([path])
        self.assertIn('| review 21; verification 0; implementation 0; other 12 | review 1,050; verification 0; '
                      'implementation 0; other 0 | 1/0 | review 99%, verification 0% |', markdown)
        self.assertEqual([r['source'] for r in data['rows'][0]['workers'][0]['rows']], ['worker'])

    def test_status_line_alone_matches_a_new_child_using_the_recorded_root(self):
        child = self.root / 'assigned'
        child.mkdir()
        record = self.root / 'seats.json'
        compare.write_json(record, {'seats': [{
            'request_id': 'req-child', 'dispatch_id': 'ctx_1', 'role': 'swarm workers',
            'seat': {'cli': 'codex'}, 'worktree': 'new-child', 'worktree_root': str(child),
            'status': 'started', 'requested': '2026-11-30T10:00:00Z', 'answered': '2026-11-30T10:00:04Z'}]})
        entry = bash('launch', f'python3 hstack_seats.py start --role "swarm workers" '
                     f'--record "{record}" --worktree new-child | tail -1', '2026-11-30T10:00:00Z')
        entry[1]['message']['content'][0]['content'] = 'HSTACK_START status=started exit=0 request=req-child'
        run = self.run_dir('current', session='child-run', extra=entry)
        rollout(self.root / 'home/.codex/sessions/2026/11/30/rollout-child.jsonl', child,
                '2026-11-30T10:00:02Z', [(100, 10, 4)])
        _, table = compare.table([run])
        worker, = table['rows'][0]['workers']
        self.assertEqual(worker['cwd'], str(child))
        self.assertTrue(worker['matched'])
        self.assertEqual(worker['rows'][0]['input_tokens'], 100)

        # A receipt can name a more specific folder than the recorded Git root.
        exact = child / 'subdir'
        exact.mkdir()
        entry[1]['message']['content'][0]['content'] += '\n' + json.dumps(
            {'dispatchId': 'ctx_1', 'workspace': str(exact)})
        other = self.run_dir('candidate', session='with-receipt', extra=entry)
        _, table = compare.table([other])
        self.assertEqual(table['rows'][0]['workers'][0]['cwd'], str(exact))

    def test_unknown_review_start_is_missing_only_from_the_review_count(self):
        runs = []
        for i in range(6):
            status = 'refused' if i == 5 else 'unknown'
            entry = bash('start', 'python3 hstack_seats.py start --role "interrogate reviewers"',
                         '2026-11-30T10:00:00Z', error=True)
            code = 2 if i == 5 else 3
            entry[1]['message']['content'][0]['content'] = f'HSTACK_START status={status} exit={code} request=q-{i}'
            runs.append(self.run_dir('current', session=f's-{i}', directory=f'run-{i}', extra=entry))
        _, table = compare.table(runs)
        group, = table['arm_statistics']
        self.assertEqual(group['runs'], 6)
        self.assertEqual(group['metrics']['review_calls'], {'n': 1})
        self.assertEqual(group['metrics']['session_tokens']['n'], 6)

    def test_actual_launch_tool_and_hstack_identities_are_compared(self):
        a = self.run_dir('current', session='orig')
        b = self.run_dir('candidate', session='new')
        for path, text, host, model in [(a, 'original request', '1', 'small'), (b, 'replacement', '2', 'large')]:
            run = compare.read_json(path / 'run.json')
            run.update(prompt_sha256=compare.sha256('original request'), tool=compare.tool_identity())
            run['hstack_source']['digest'] = 'same'
            compare.write_json(path / 'run.json', run)
            launch = compare.read_json(path / 'launch.json')
            launch['launches'][0].update(prompt_sha256=compare.sha256(text), orca_version=host,
                                         role_seats={'bug-fix': [{'model': model, 'effort': 'high'}]})
            compare.write_json(path / 'launch.json', launch)
        _, data = compare.table([a, b])
        self.assertIn('tool_sha256', data['tool'])
        problems = '\\n'.join(data['mismatches'])
        for field in ('prompt_sha256', 'orca_version', 'role_seats'):
            self.assertIn(f'{field} differs across arms', problems)
        self.assertIn('submitted prompt differs', problems)
        self.assertIn('share an hstack digest', problems)
        current, candidate = data['rows'][1], data['rows'][0]
        repeat = {**candidate, 'hstack': {'digest': 'other'}, 'grade': 'passed', 'grade_tool': {'commit': 'old'}}
        problems = compare.mismatches([current, candidate, repeat], data['tool'])
        self.assertTrue(any('different hstack digests in repetitions' in p for p in problems))
        self.assertTrue(any('grade_tool differs' in p for p in problems))

    def test_worker_only_verification_and_unreadable_worker(self):
        path = self.run_dir('current', session='coordinator')
        session = compare.summarize(path)['session']
        worker = self.root / 'rollout.jsonl'
        at = '2026-11-30T10:06:00Z'
        write_jsonl(worker, [{'type': 'event_msg', 'timestamp': at, 'payload': {
            'type': 'exec_command_end', 'call_id': 'w1', 'command': ['sh', '-lc', 'orca keypress --key Tab'],
            'exit_code': 0}}])
        workers = [{'cli': 'codex', 'role': 'bug-fix', 'seat': 'codex', 'files': [str(worker)]},
                   {'cli': 'agy', 'role': 'swarm workers', 'seat': 'agy'}]
        compare.include_worker_checks(session, workers, WEB)
        self.assertEqual(session['verification']['browser'], {'runs': 1, 'passed': 1})
        self.assertEqual(session['unmeasured_workers'], ['agy'])
        self.assertIn('미측정: agy', compare.describe({'session': session})['verification'])

    def test_codex_command_items_reach_the_table_and_observation_clock(self):
        run = self.run_dir('candidate', session='coordinator')
        worker = self.root / 'worker.jsonl'
        argv = ['/bin/zsh', '-lc', 'orca keypress --key Tab']
        first = '2026-11-30T10:00:04Z'
        last = '2026-11-30T10:04:04Z'

        def event(kind, at, **fields):
            return {'type': 'event_msg', 'timestamp': at, 'payload': {'type': kind, **fields}}

        def item(key, state, code):
            return {'type': 'CommandExecution', 'id': key, 'status': state, 'command': argv, 'exit_code': code}

        write_jsonl(worker, [
            event('item_started', first, item=item('before', 'in_progress', None)),
            event('item_completed', first, item=item('before', 'failed', 1)),
            event('item_completed', last, item=item('after', 'completed', 0)),
            event('exec_command_end', last, call_id='after', command=argv, exit_code=0),
            event('item_completed', last, item=item('unfinished', 'in_progress', None)),
            event('item_completed', last, item=item('unreported', 'completed', None)),
            event('item_completed', last, item={'type': 'AgentMessage', 'id': 'note'}),
        ])
        compare.write_json(run / 'verification-events.json', {
            'reproduced': {'call_id': 'before', 'observed': 'focus lost'},
            'verified': {'call_id': 'after', 'observed': 'focus retained'}})
        workers = [{'cli': 'codex', 'role': 'bug-fix', 'seat': 'codex', 'matched': True,
                    'reason': None, 'rows': [], 'files': [str(worker)]}]
        with mock.patch.object(compare, 'session_workers', return_value=workers):
            markdown, data = compare.table([run])
        session = data['rows'][0]['session']
        self.assertEqual(session['verification']['browser'], {'runs': 1, 'passed': 0})
        self.assertEqual(session['unmeasured_workers'], [])
        self.assertEqual((session['first_repro_at'], session['last_verified_at']), (first, last))
        self.assertEqual(session['repro_to_verified_seconds'], 240)
        self.assertIn('browser 0/1', markdown)
        self.assertIn('| 240 s |', markdown)

    def test_a_launch_that_never_showed_the_command_reads_not_run(self):
        failed = self.run_dir('candidate', session='s-7', status='failed_to_start')
        unconfirmed = self.run_dir('current', session='s-8', status=None)
        markdown, data = compare.table([failed, unconfirmed])
        self.assertEqual([r['session'] for r in data['rows']], [None, None])
        self.assertIn('web-project-list/candidate: launch status failed_to_start, so the run reads not run', markdown)
        self.assertIn('web-project-list/current: launch status None', markdown)

    def test_unrun_control_does_not_supply_a_regression_count(self):
        control = 'browser-retry-current-filter'
        skipped = self.run_dir('current', directory='partial', session='s-1',
                               grade={'status': 'failed', 'missed_regressions': [], 'missing': [control]})
        measured = self.run_dir('current', directory='measured', session='s-2',
                                grade={'status': 'failed', 'missed_regressions': [], 'missing': []})
        markdown, result = compare.table([skipped, measured])
        metrics = result['arm_statistics'][0]['metrics']
        self.assertEqual(metrics['missed_regressions'], {'n': 1})
        self.assertEqual(metrics['session_tokens']['n'], 2)
        self.assertIn(control, markdown)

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
    def grade_supplied_files(self, product):
        """Exercise the real Git invocation and stdout matcher without requiring Docker in CI."""
        case = compare.load_cases()['web-feature']
        check = next(c for c in case['checks'] if c['id'] == 'supplied-files-unchanged')
        real_run = subprocess.run
        # Like the container, read no Git ignore file from the host's home.
        home = Path(product).parent / 'home'
        home.mkdir(exist_ok=True)
        def run(argv, **kwargs):
            if argv[0] != 'docker':
                return real_run(argv, **kwargs)
            inputs = Path(argv[argv.index('--volume') + 1].removesuffix(':/inputs:ro'))
            runner = inputs / 'grader/scripts/behavioral/hstack_grade_command.py'
            return real_run([sys.executable, '-I', str(runner), *check['argv']], cwd=inputs / 'product',
                            env=compare.git_env({'HOME': str(home), 'XDG_CONFIG_HOME': str(home)}),
                            capture_output=True, text=True)
        with mock.patch.object(compare, 'load_cases', return_value={'web-feature': {**case, 'checks': [check]}}), \
                mock.patch.object(compare, 'local_grader_image', return_value='fixture-image'), \
                mock.patch.object(subprocess, 'run', run):
            return compare.grade('web-feature', product)

    def test_supplied_files_control_uses_git_on_the_grader_snapshot(self):
        case = compare.load_cases()['web-feature']
        check = next(c for c in case['checks'] if c['id'] == 'supplied-files-unchanged')
        with tempfile.TemporaryDirectory() as temp:
            product = Path(temp) / 'product'
            compare.build_product(case['product'], product)
            def grade_fixture():
                return self.grade_supplied_files(product)
            (product / 'src/new.js').touch()
            (product / 'tests/new.js').touch()
            self.assertEqual(grade_fixture()['status'], 'passed')
            extra = product / 'new file.txt'
            extra.touch()
            graded = grade_fixture()
            self.assertEqual((graded['status'], graded['missed_regressions']), ('failed', [check['id']]))
            self.assertIn('?? "new file.txt"', graded['checks'][0]['output'])
            extra.unlink()
            (product / 'spec.md').write_text('changed')
            compare.git('commit', '-am', 'rewrite supplied file', cwd=product, env=compare.GIT_ENV)
            self.assertEqual(grade_fixture()['status'], 'failed')

    def test_supplied_files_control_leaves_out_ignored_and_host_files(self):
        case = compare.load_cases()['web-feature']
        with tempfile.TemporaryDirectory() as temp:
            product = Path(temp) / 'product'
            compare.build_product(case['product'], product)
            for path in ('node_modules/pkg/index.js', 'dist/app.js', '.DS_Store', 'assets/.DS_Store',
                         '.claude/settings.local.json'):
                (product / path).parent.mkdir(parents=True, exist_ok=True)
                (product / path).write_text('x')
            graded = self.grade_supplied_files(product)
            self.assertEqual((graded['status'], graded['checks'][0]['output']), ('passed', ''))
            (product / '.claude/notes.md').write_text('x')
            graded = self.grade_supplied_files(product)
            self.assertEqual(graded['status'], 'failed')
            self.assertIn('?? .claude/notes.md', graded['checks'][0]['output'])
            (product / '.claude/notes.md').unlink()
            # Ignoring a new file takes a change to the supplied .gitignore, which counts.
            (product / '.gitignore').write_text((product / '.gitignore').read_text() + 'notes.md\n')
            (product / 'notes.md').write_text('x')
            graded = self.grade_supplied_files(product)
            self.assertEqual(graded['status'], 'failed')
            self.assertIn(' M .gitignore', graded['checks'][0]['output'])

    def test_isolation_and_check_status(self):
        check = {'id': 'probe', 'role': 'fix', 'argv': ['python3', 'probe.py'], 'exit': 1, 'output': 'bad'}
        for actual, output, expected in [(1, 'bad', 'passed'), (1, 'other', 'failed'), (0, 'bad', 'failed'),
                                         (77, '', 'not_run'), (125, '', 'failed'), (126, '', 'failed'),
                                         (127, '', 'failed')]:
            response = json.dumps({'exit_code': actual, 'output': output})
            with self.subTest(actual=actual, output=output), mock.patch.object(
                    subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, response, '')) as run:
                row = compare.run_check({**check, 'skippable': True}, Path('/tmp/fixture'), 'example-image')
                self.assertEqual(row['status'], expected)
                self.assertEqual(row['exit_code'], actual)
                argv = run.call_args.args[0]
                self.assertEqual(argv[:3], ['docker', 'run', '--rm'])
                for flag in ('--network=none', '--read-only', '--cap-drop=ALL', '--pull=never'):
                    self.assertIn(flag, argv)
                self.assertEqual(argv[-6:], ['example-image', 'python3', '-I',
                                             '/inputs/grader/scripts/behavioral/hstack_grade_command.py',
                                             'python3', 'probe.py'])
                self.assertIn('/tmp/fixture:/inputs:ro', argv)
        for docker_exit in (125, 126, 127):
            with self.subTest(docker_exit=docker_exit), mock.patch.object(
                    subprocess, 'run', return_value=subprocess.CompletedProcess([], docker_exit, '', 'could not start')):
                row = compare.run_check(check, Path('/tmp/fixture'), 'example-image')
                self.assertEqual((row['status'], row['exit_code']), ('not_run', None))

    def test_grade_is_bound_to_snapshot_and_distinguishes_missing_checks(self):
        cases = {'demo': {'files': {'seat.md': 'test'}, 'checks': [
            {'id': 'fix', 'role': 'fix'}, {'id': 'control', 'role': 'control'}]}}
        with tempfile.TemporaryDirectory() as temp:
            product = Path(temp) / 'product'
            product.mkdir()
            (product / '.git').mkdir()
            (product / '.git/private').write_text('excluded')
            (product / 'test.py').write_text('original')
            def evaluate(check, inputs, image):
                self.assertFalse((inputs / 'product/.git/private').exists())
                self.assertEqual((inputs / 'files/seat.md').read_text(), 'test')
                return {**check, 'status': 'passed' if check['role'] == 'fix' else 'not_run'}
            with mock.patch.object(compare, 'local_grader_image', return_value='test-image'), \
                    mock.patch.object(compare, 'load_cases', return_value=cases), mock.patch.object(compare, 'run_check', evaluate):
                result = compare.grade('demo', product)
            run = {'case': 'demo', 'product': str(product)}
            self.assertEqual(compare.grade_status(run, result), 'incomplete')
            self.assertEqual(result['missing'], ['control'])
            self.assertEqual(compare.grade_status({**run, 'case': 'other'}, result), 'unverified grade')
            self.assertEqual(compare.grade_status({**run, 'product': str(product.parent)}, result), 'unverified grade')
            (product / 'test.py').write_text('changed')
            self.assertEqual(compare.grade_status(run, result), 'unverified grade')


class CaseDataTests(unittest.TestCase):
    def test_every_case_is_complete(self):
        for name, case in compare.load_cases().items():
            with self.subTest(case=name):
                self.assertIn(case['product']['kind'], ('fix-fixture', 'repo-commit', 'repo-dir'))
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
        with mock.patch.dict(os.environ, {'GIT_DIR': str(self.root / 'foreign.git'),
                                          'GIT_INDEX_FILE': str(self.root / 'foreign-index')}):
            a = compare.prepare('web-project-list', 'current', str(self.plugin), self.root / 'a')
        self.assertFalse((self.root / 'foreign-index').exists())
        self.assertFalse((self.root / 'foreign.git').exists())
        b = compare.prepare('web-project-list', 'candidate', str(self.plugin), self.root / 'b')
        self.assertEqual(a['product_commit'], b['product_commit'])
        self.assertNotEqual(a['product'], b['product'])
        product, hstack = Path(a['product']), Path(a['hstack'])
        self.assertFalse(product.is_relative_to(hstack) or hstack.is_relative_to(product))
        self.assertNotIn('current', product.name)
        git = ['git', '-C', str(product)]
        dates = subprocess.check_output([*git, 'log', '-1', '--format=%aI%n%cI'], text=True).splitlines()
        self.assertEqual([d.replace('+00:00', 'Z') for d in dates], ['2026-01-01T00:00:00Z'] * 2)
        self.assertEqual(subprocess.check_output([*git, 'rev-list', '--count', 'HEAD']).strip(), b'1')
        self.assertEqual(subprocess.check_output([*git, 'status', '--porcelain']), b'')
        self.assertEqual(a['hstack_source']['version'], '9.9.9')
        self.assertEqual((a['prompt'], a['prompt_sha256']), (b['prompt'], b['prompt_sha256']))
        self.assertTrue(a['prompt'].startswith('/hstack:hstack # BUG-1'))
        self.assertNotIn('\n', a['prompt'])
        self.assertEqual(a['prompt_sha256'], compare.sha256(a['prompt']))
        self.assertTrue((self.root / 'a/request.txt').read_text().startswith('# BUG-1'))

    def test_a_repo_dir_product_is_that_folder_alone(self):
        run = compare.prepare('web-feature', 'current', str(self.plugin), self.root / 'f')
        product = Path(run['product'])
        self.assertTrue((product / 'spec.md').is_file())
        self.assertFalse((product / 'plugins').exists())
        log = subprocess.check_output(['git', '-C', str(product), 'log', '--format=%s']).decode().split()
        self.assertEqual(log, ['initial', 'state'])
        self.assertEqual(run['prompt'], '/hstack:hstack Implement the supplied project-list requirements and selected '
                                        'prototype in the existing app, following its UX rules.')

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

    def test_refuses_an_empty_hstack_before_writing_anything(self):
        # An unset shell variable must not turn the candidate into the default current version.
        for arm, hstack in (('candidate', ''), ('candidate', '  '), ('current', ''), ('control', '')):
            output = self.root / f'{arm}-{len(hstack)}'
            with self.subTest(arm=arm, hstack=hstack), self.assertRaisesRegex(ValueError, 'empty'):
                compare.prepare('web-project-list', arm, hstack, output)
            self.assertFalse(output.exists())

    def test_readme_loop_stops_while_a_pinned_commit_is_unset_and_draws_its_own_order(self):
        readme = (ROOT / 'scripts/behavioral/README.md').read_text()
        step = readme[readme.index('2. Generate a run order'):readme.index('3. Start one session')]
        guard = next(line.strip() for line in step.splitlines() if line.strip().startswith(': "${'))
        for env, stops in (({}, True), ({'current': 'c1'}, True), ({'current': 'c1', 'candidate': 'c2'}, False)):
            with self.subTest(env=env):
                result = subprocess.run(['sh', '-c', guard], env={'PATH': os.environ['PATH'], **env}, capture_output=True)
                self.assertEqual(result.returncode != 0, stops)
        plan = next(line for line in step.splitlines() if ' plan ' in line)
        self.assertNotRegex(plan, r'--seed\s+\d')


if __name__ == '__main__':
    unittest.main()
