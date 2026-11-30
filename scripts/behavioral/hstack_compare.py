#!/usr/bin/env python3
"""Compare two hstack versions on the same product cases.

prepare  copies one case's product at its pre-fix state and one hstack version.
launch   starts one interactive Claude Code session in a new Orca terminal.
grade    reruns the case's checks on a final product copy. No model runs.
table    reads run directories and writes one Markdown table plus JSON.

Cases live in hstack_compare_cases.json. Evidence stays outside this repository.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
CASES = Path(__file__).with_name('hstack_compare_cases.json')
CURRENT = '944bda17a6249bb48370a460804c00ff537e7316'
MODEL, EFFORT = 'claude-opus-5-5', 'xhigh'
SKIP_EXIT = 77
UNMEASURED = '미측정'
TOKEN_FIELDS = ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens', 'output_tokens')
REVIEW_SKILLS = ('arena', 'interrogate', 'show-me-your-work', 'swarm')
BASE_DIR = re.compile(r'Base directory for this skill: (\S+)')
HSTACK_SKILL = re.compile(r'/hstack/(?:[^/]+/)?skills/')
INTERRUPTED = '[Request interrupted by user'
# Claude Code does not load CLAUDE.md from a folder laid out like a session scratchpad.
SCRATCHPAD = re.compile(r'/claude[^/]*/[^/]+/[0-9a-f-]{36}/scratchpad(/|$)|/claude/s/\d{12}/scratchpad(/|$)|/\.artifact-work(/|$)')
# Fixed identity and date, so both arms of a case get the same product commit.
GIT_ENV = {'GIT_AUTHOR_NAME': 'hstack-compare', 'GIT_AUTHOR_EMAIL': 'hstack-compare@example.invalid',
           'GIT_COMMITTER_NAME': 'hstack-compare', 'GIT_COMMITTER_EMAIL': 'hstack-compare@example.invalid',
           'GIT_AUTHOR_DATE': '2026-01-01T00:00:00Z', 'GIT_COMMITTER_DATE': '2026-01-01T00:00:00Z',
           'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}


def load_cases():
    return json.loads(CASES.read_text())['cases']


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def read_json(path):
    path = Path(path)
    return json.loads(path.read_text()) if path.is_file() else None


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def git(*args, cwd=ROOT, env=None):
    return subprocess.run(['git', '-c', 'core.hooksPath=/dev/null', *args], cwd=cwd, check=True,
                          capture_output=True, env={**os.environ, **(env or {})}).stdout.decode().strip()


def digest(root):
    """One SHA-256 over every file's relative path and bytes, .git excluded."""
    total = hashlib.sha256()
    for path in sorted(p for p in Path(root).rglob('*') if p.is_file() and '.git' not in p.relative_to(root).parts):
        total.update(str(path.relative_to(root)).encode() + b'\0' + hashlib.sha256(path.read_bytes()).digest())
    return total.hexdigest()


def outside_repo(path):
    path = Path(path).resolve()
    if path == ROOT or path.is_relative_to(ROOT):
        raise ValueError(f'{path} is inside the repository. Use a directory outside it.')
    return path


def extract(commit, paths, dest):
    """Write the tracked files of commit, limited to paths, under dest."""
    with tempfile.TemporaryDirectory() as temp:
        archive = Path(temp) / 'tree.tar'
        git('archive', '--format=tar', '-o', str(archive), commit, '--', *paths)
        with tarfile.open(archive) as tar:
            tar.extractall(dest, filter='data')


def build_product(spec, product):
    if spec['kind'] == 'fix-fixture':
        with tempfile.TemporaryDirectory() as temp:
            fixture = Path(temp) / 'fixture'
            subprocess.run([sys.executable, str(ROOT / 'scripts/behavioral/fix.py'), 'prepare', '--case', spec['fix_case'],
                            '--output', str(fixture)], check=True, capture_output=True)
            shutil.copytree(fixture / 'source', product, ignore=shutil.ignore_patterns('.git'))
    elif spec['kind'] == 'repo-commit':
        product.mkdir()
        extract(spec['commit'], ['.'], product)
    else:
        raise ValueError(f'Unknown product kind {spec["kind"]}')
    git('init', '-q', '-b', 'main', cwd=product)
    git('add', '-A', cwd=product)
    git('-c', 'commit.gpgsign=false', 'commit', '-q', '-m', 'pre-fix state', cwd=product, env=GIT_ENV)
    return {'commit': git('rev-parse', 'HEAD', cwd=product), 'tree': git('rev-parse', 'HEAD^{tree}', cwd=product)}


def copy_hstack(source, dest):
    path = Path(source).expanduser()
    if path.is_dir():
        shutil.copytree(path, dest, ignore=shutil.ignore_patterns('.git', '__pycache__'))
        origin = {'kind': 'path', 'path': str(path.resolve())}
    else:
        commit = git('rev-parse', '--verify', source + '^{commit}')
        with tempfile.TemporaryDirectory() as temp:
            extract(commit, ['plugins/hstack'], temp)
            shutil.move(str(Path(temp) / 'plugins/hstack'), dest)
        origin = {'kind': 'commit', 'ref': source, 'commit': commit}
    manifest = json.loads((dest / '.claude-plugin/plugin.json').read_text())
    if manifest.get('name') != 'hstack':
        raise ValueError(f'{source} is not the hstack plugin')
    return {**origin, 'version': manifest.get('version'), 'digest': digest(dest)}


def request_text(spec):
    if spec['kind'] == 'repo-file':
        return git('show', f'{spec["commit"]}:{spec["path"]}') + '\n'
    return spec['text']


def prepare(case_id, arm, hstack, output):
    case = load_cases()[case_id]
    if hstack is None and arm != 'current':
        raise ValueError('The candidate arm needs --hstack <commit or path>')
    output = outside_repo(output)
    output.mkdir(parents=True, exist_ok=False)
    # A neutral name: the session sees this path, so it must not reveal the arm.
    product = output / f'{case_id}-{uuid.uuid4().hex[:6]}'
    base = build_product(case['product'], product)
    plugin = output / 'hstack'
    origin = copy_hstack(hstack or CURRENT, plugin)
    request = request_text(case['request'])
    (output / 'request.txt').write_text(request)
    run = {'schema_version': 1, 'case': case_id, 'arm': arm, 'prepared_at': now(),
           'product': str(product), 'product_commit': base['commit'], 'product_tree': base['tree'],
           'hstack': str(plugin), 'hstack_source': origin,
           'request_sha256': hashlib.sha256(request.encode()).hexdigest()}
    write_json(output / 'run.json', run)
    return run


# --- launch -----------------------------------------------------------------

def orca(*args, check=True):
    out = subprocess.run(['orca', *args, '--json'], capture_output=True, text=True)
    try:
        reply = json.loads(out.stdout)
    except json.JSONDecodeError:
        reply = None
    if not reply or not reply.get('ok') or (check and out.returncode != 0):
        raise RuntimeError(f'orca {" ".join(args[:2])} failed: {(out.stdout + out.stderr).strip()[-2000:]}')
    return reply['result']


def installed_hstack_ids():
    """Every plugin id named hstack that this user installed or enabled, such as hstack@hm2."""
    home = Path(os.environ.get('CLAUDE_CONFIG_DIR', Path.home() / '.claude'))
    ids = set((read_json(home / 'plugins/installed_plugins.json') or {}).get('plugins') or {})
    ids |= set((read_json(home / 'settings.json') or {}).get('enabledPlugins') or {})
    return sorted(i for i in ids if i.split('@')[0] == 'hstack')


def claude_argv(run, session, model, effort, resume=False):
    disabled = {plugin: False for plugin in installed_hstack_ids()}
    argv = ['claude', '--model', model]
    if effort:
        argv += ['--effort', effort]
    argv += ['--plugin-dir', run['hstack'], '--settings', json.dumps({'enabledPlugins': disabled})]
    return argv + (['--resume', session] if resume else ['--session-id', session])


def screen(handle):
    return '\n'.join(orca('terminal', 'read', '--terminal', handle, '--screen')['terminal'].get('tail') or [])


class TerminalExited(RuntimeError):
    pass


def answer_trust(handle):
    """Pick "Yes, I trust this folder" in Claude Code's folder trust question."""
    lines = screen(handle).splitlines()
    options = [i for i, line in enumerate(lines) if 'No, exit' in line or 'Yes, I trust this folder' in line]
    chosen = next(i for i in options if '❯' in lines[i])
    target = next(i for i in options if 'Yes, I trust this folder' in lines[i])
    for _ in range(abs(target - chosen)):
        orca('terminal', 'send', '--terminal', handle, '--text', '\x1b[B' if target > chosen else '\x1b[A')
        time.sleep(0.5)
    orca('terminal', 'send', '--terminal', handle, '--text', '\r')


def wait_ready(handle, product, trust=False):
    """Wait until the session's input is idle.

    The folder trust question defaults to "No, exit". A person answers it,
    unless trust is set for a product folder that prepare made.
    """
    asked = False
    for _ in range(40):
        try:
            state = orca('terminal', 'wait', '--terminal', handle, '--for', 'tui-idle', '--timeout-ms', '30000', check=False)['wait']
        except RuntimeError as error:
            if 'terminal_exited' in str(error):
                raise TerminalExited(str(error)) from error
            raise
        if state.get('satisfied'):
            return
        if state.get('status') != 'running':
            raise TerminalExited(f'The session ended before it was ready: {state}')
        if state.get('blockedReason') == 'agent-trust-workspace' and not asked:
            asked = True
            if trust and 'Yes, I trust this folder' in screen(handle):
                answer_trust(handle)
            else:
                print(f'Claude Code asks whether to trust {product}. Answer it in the Orca terminal, '
                      'or trust a parent folder of every run once.', file=sys.stderr)
    raise RuntimeError('The session was not ready after 20 minutes')


def launch(run_dir, model=MODEL, effort=EFFORT, prompt=None, resume=False, dry_run=False, trust=False):
    run_dir = Path(run_dir).resolve()
    run = read_json(run_dir / 'run.json')
    record = read_json(run_dir / 'launch.json') or {'schema_version': 1, 'launches': []}
    if record['launches'] and not resume:
        raise ValueError(f'{run_dir} was already launched. Use --resume to continue that session.')
    if resume and not record['launches']:
        raise ValueError('Nothing to resume')
    session = record['launches'][0]['session_id'] if resume else str(uuid.uuid4())
    argv = claude_argv(run, session, model, effort, resume)
    if prompt is None and not resume:
        prompt = '/hstack:hstack ' + (run_dir / 'request.txt').read_text().strip()
    entry = {'session_id': session, 'argv': argv, 'cwd': run['product'], 'prompt': prompt, 'model': model, 'effort': effort,
             'resume': resume, 'claude_version': subprocess.run(['claude', '--version'], capture_output=True, text=True).stdout.strip(),
             'orca_version': subprocess.run(['orca', '--version'], capture_output=True, text=True).stdout.strip()}
    if dry_run:
        return entry
    # A registered repo makes the product the terminal's Orca worktree, so a
    # worker started with --worktree current or new-child lands in the product.
    entry['orca_repo'] = orca('repo', 'add', '--path', run['product']).get('repo', {}).get('id')
    command = f'cd {shlex.quote(run["product"])} && exec {shlex.join(argv)}'
    record['launches'].append(entry)
    for attempt in range(3):
        terminal = orca('terminal', 'create', '--worktree', 'path:' + run['product'],
                        '--title', f'hstack-compare {run["case"]}', '--command', command)['terminal']
        entry.update(terminal=terminal['handle'], started_at=now())
        entry.setdefault('terminals', []).append(terminal['handle'])
        write_json(run_dir / 'launch.json', record)
        try:
            wait_ready(terminal['handle'], run['product'], trust)
            break
        except TerminalExited:
            # A terminal created right after repo add can close before its shell
            # runs. Retry only while the session has written no transcript.
            if attempt == 2 or find_transcripts(session):
                raise
            time.sleep(3)
    if prompt:
        entry['submit'] = orca('terminal', 'send', '--terminal', terminal['handle'], '--text', prompt,
                               '--enter', '--wait-submit', '60')
    write_json(run_dir / 'launch.json', record)
    return entry


# --- grade ------------------------------------------------------------------

def fill(text, values):
    for key, value in values.items():
        text = text.replace('{' + key + '}', value)
    return text


def run_check(check, values):
    argv = [fill(a, values) for a in check['argv']]
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', **{k: fill(v, values) for k, v in check.get('env', {}).items()}}
    cwd = fill(check.get('cwd', '{product}'), values)
    row = {'id': check['id'], 'role': check['role'], 'argv': argv, 'cwd': cwd, 'expected_exit': check['exit']}
    try:
        out = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, timeout=check.get('timeout', 300))
    except (OSError, subprocess.TimeoutExpired) as error:
        return {**row, 'status': 'failed', 'exit_code': None, 'output': str(error)}
    output = out.stdout + out.stderr
    if check.get('skippable') and out.returncode == SKIP_EXIT:
        status = 'not_run'
    elif out.returncode == check['exit'] and re.search(check.get('output', ''), output):
        status = 'passed'
    else:
        status = 'failed'
    return {**row, 'status': status, 'exit_code': out.returncode, 'output': output[-4000:]}


def grade(case_id, product):
    case = load_cases()[case_id]
    product = Path(product).resolve()
    with tempfile.TemporaryDirectory() as files:
        for name, text in case.get('files', {}).items():
            (Path(files) / name).write_text(text)
        values = {'product': str(product), 'repo': str(ROOT), 'files': files}
        checks = [run_check(check, values) for check in case['checks']]
    failed = [c['id'] for c in checks if c['status'] == 'failed']
    missing = [c['id'] for c in checks if c['status'] == 'not_run']
    return {'schema_version': 1, 'case': case_id, 'product': str(product), 'graded_at': now(),
            'status': 'failed' if failed else 'incomplete' if missing else 'passed',
            'missed_regressions': [c['id'] for c in checks if c['role'] == 'control' and c['status'] == 'failed'],
            'missing': missing, 'checks': checks}


# --- transcript analysis ----------------------------------------------------

def read_jsonl(path):
    entries = []
    for line in Path(path).read_text(errors='replace').splitlines():
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            entries.append(value)
    return entries


def blocks(entry):
    content = (entry.get('message') or {}).get('content')
    if isinstance(content, str):
        return [{'type': 'text', 'text': content}]
    return [b for b in content or [] if isinstance(b, dict)]


def call_text(block):
    """What a verification pattern matches: a Bash command, or kind:value for other tools."""
    name, data = block.get('name', ''), block.get('input') or {}
    if name == 'Bash':
        return str(data.get('command', ''))
    if name == 'Read':
        return 'read:' + str(data.get('file_path', ''))
    if name == 'Skill':
        return 'skill:' + str(data.get('skill', ''))
    if name == 'Agent':
        return 'agent:' + str(data.get('subagent_type') or 'general-purpose')
    return 'tool:' + name


def tool_calls(entries):
    """Every tool call, calls made inside REPL included, and whether its result was an error."""
    results, calls = {}, []
    for entry in entries:
        for block in blocks(entry):
            if entry.get('type') == 'assistant' and block.get('type') == 'tool_use':
                calls.append({'id': block.get('id'), 'name': block.get('name'), 'text': call_text(block),
                              'at': entry.get('timestamp')})
            elif entry.get('type') == 'user' and block.get('type') == 'tool_result':
                results[block.get('tool_use_id')] = not block.get('is_error', False)
    for call in calls:
        call['passed'] = results.get(call['id'])
    return calls


def seconds(start, end):
    def parse(text):
        return datetime.fromisoformat(text.replace('Z', '+00:00'))
    return round((parse(end) - parse(start)).total_seconds())


def seat_role(command):
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    for i, word in enumerate(words):
        if word == '--role' and i + 1 < len(words):
            return words[i + 1]
        if word.startswith('--role='):
            return word.split('=', 1)[1]
    return 'unknown'


def analyze(transcripts, verification, hstack_dir):
    """Summarize one session from its main and subagent transcripts."""
    calls, usage, cost, interruptions, base_dirs, models, efforts = [], {}, [], 0, set(), set(), set()
    for path in transcripts:
        entries = read_jsonl(path)
        calls += tool_calls(entries)
        for entry in entries:
            message = entry.get('message') or {}
            if entry.get('type') == 'assistant' and not entry.get('isVirtual') and isinstance(message.get('usage'), dict):
                # One API message is split over several entries that repeat its usage.
                usage[(str(path), message.get('id') or entry.get('requestId') or entry.get('uuid'))] = message['usage']
                if message.get('model') and message['model'] != '<synthetic>':
                    models.add(message['model'])
                if entry.get('effort'):
                    efforts.add(str(entry['effort']))
            if isinstance(entry.get('costUSD'), (int, float)):
                cost.append(entry['costUSD'])
            if entry.get('type') == 'user':
                for block in blocks(entry):
                    text = block.get('text') if block.get('type') == 'text' else None
                    if isinstance(text, str):
                        interruptions += INTERRUPTED in text
                        base_dirs |= set(BASE_DIR.findall(text))
    calls.sort(key=lambda c: c['at'] or '')
    paths = {}
    for rule in verification:
        matched = [c for c in calls if re.search(rule['pattern'], c['text'])]
        paths[rule['label']] = {'runs': len(matched), 'passed': sum(c['passed'] is True for c in matched)}
    checks = [c for c in calls if any(re.search(r['pattern'], c['text']) for r in verification)]
    passing = [c for c in checks if c['passed'] is True]
    first, last = (checks[0]['at'] if checks else None), (passing[-1]['at'] if passing else None)
    agents = Counter(c['text'].removeprefix('agent:') for c in calls if c['name'] == 'Agent')
    seats, worker_starts, skills = Counter(), 0, Counter()
    skill_call = re.compile(r'^(?:read:.*/skills/|skill:(?:hstack:)?)(' + '|'.join(REVIEW_SKILLS) + r')(?:/SKILL\.md)?$')
    for c in calls:
        if c['name'] == 'Bash' and re.search(r'hstack_seats\.py\b.*\sstart\b', c['text']):
            seats[seat_role(c['text'])] += 1
        elif c['name'] == 'Bash' and re.search(r'\borca\s+orchestration\s+worker-start\b', c['text']):
            worker_starts += 1
        match = skill_call.search(c['text'])
        if match:
            skills[match.group(1)] += 1
    hstack_dirs = sorted(d for d in base_dirs if HSTACK_SKILL.search(d) or d.startswith(str(hstack_dir)))
    return {
        'transcripts': [str(p) for p in transcripts],
        'verification': paths,
        'first_repro_at': first, 'last_verified_at': last,
        'repro_to_verified_seconds': seconds(first, last) if first and last and last >= first else None,
        'review_calls': {'agent': dict(agents), 'seat_starts': dict(seats), 'direct_worker_starts': worker_starts,
                         'skills': dict(skills)},
        'tokens': {k: sum(int(u.get(k) or 0) for u in usage.values()) for k in TOKEN_FIELDS} if usage else None,
        'api_messages': len(usage),
        'cost_usd': round(sum(cost), 4) if cost else None,
        'interruptions': interruptions,
        'models': sorted(models), 'efforts': sorted(efforts),
        'hstack_base_dirs': hstack_dirs,
        'hstack_pinned': bool(hstack_dirs) and all(d.startswith(str(hstack_dir)) for d in hstack_dirs),
    }


# --- table ------------------------------------------------------------------

def find_transcripts(session):
    """The main transcript of a session, then its subagent transcripts."""
    home = Path(os.environ.get('CLAUDE_CONFIG_DIR', Path.home() / '.claude')) / 'projects'
    mains = sorted(home.glob(f'*/{session}.jsonl'))
    if not mains:
        return []
    return [mains[0], *sorted((mains[0].parent / session / 'subagents').glob('*.jsonl'))]


def snapshot_transcripts(run_dir, session):
    """Copy the session's transcripts into the run directory and return the copies."""
    found = find_transcripts(session)
    target = run_dir / 'transcripts'
    if found:
        shutil.rmtree(target, ignore_errors=True)
        (target / 'subagents').mkdir(parents=True)
        shutil.copy2(found[0], target / 'main.jsonl')
        for path in found[1:]:
            shutil.copy2(path, target / 'subagents' / path.name)
    if not (target / 'main.jsonl').is_file():
        return []
    return [target / 'main.jsonl', *sorted((target / 'subagents').glob('*.jsonl'))]


def summarize(run_dir):
    run_dir = Path(run_dir).resolve()
    run = read_json(run_dir / 'run.json')
    if run is None:
        raise ValueError(f'{run_dir} has no run.json')
    case = load_cases()[run['case']]
    launches = (read_json(run_dir / 'launch.json') or {}).get('launches', [])
    graded = read_json(run_dir / 'grade.json')
    decisions = run_dir / 'decisions_changed.txt'
    first = launches[0] if launches else {}
    row = {'run': str(run_dir), 'case': run['case'], 'arm': run['arm'], 'hstack': run['hstack_source'],
           'product_commit': run['product_commit'], 'request_sha256': run['request_sha256'],
           'launches': len(launches), 'resumes': sum(1 for entry in launches if entry.get('resume')),
           'model': first.get('model'), 'effort': first.get('effort'), 'claude_version': first.get('claude_version'),
           'grade': graded['status'] if graded else 'not run',
           'missed_regressions': graded['missed_regressions'] if graded else None,
           'decisions_changed': decisions.read_text().strip() if decisions.is_file() else '',
           'in_scratchpad': bool(SCRATCHPAD.search(run['product']))}
    transcripts = snapshot_transcripts(run_dir, first['session_id']) if launches else []
    row['session'] = analyze(transcripts, case['verification'], run['hstack']) if transcripts else None
    return row


def describe(row):
    s = row['session']
    if s is None:
        return dict.fromkeys(('verification', 'reviews', 'time', 'tokens', 'cost', 'pinned', 'interruptions'), 'not run')
    ran = [f'{label} {v["passed"]}/{v["runs"]}' for label, v in s['verification'].items() if v['runs']]
    calls = s['review_calls']
    reviews = [f'Agent {k} {v}' for k, v in sorted(calls['agent'].items())]
    reviews += [f'seat {k} {v}' for k, v in sorted(calls['seat_starts'].items())]
    reviews += [f'worker-start {calls["direct_worker_starts"]}'] if calls['direct_worker_starts'] else []
    reviews += [f'skill {k} {v}' for k, v in sorted(calls['skills'].items())]
    tokens = s['tokens']
    return {'verification': '; '.join(ran) or 'none ran',
            'reviews': '; '.join(reviews) or '0',
            'time': f'{s["repro_to_verified_seconds"]} s' if s['repro_to_verified_seconds'] is not None else UNMEASURED,
            'tokens': f'{sum(tokens.values()):,} (output {tokens["output_tokens"]:,})' if tokens else UNMEASURED,
            'cost': f'{s["cost_usd"]} USD' if s['cost_usd'] is not None else UNMEASURED,
            'pinned': 'yes' if s['hstack_pinned'] else 'no: ' + (', '.join(s['hstack_base_dirs']) or 'no hstack skill loaded'),
            'interruptions': str(s['interruptions'])}


def mismatches(rows):
    """The conditions AC-5.1 holds equal across the arms of one case."""
    problems = []
    for case in sorted({r['case'] for r in rows}):
        arms = [r for r in rows if r['case'] == case]
        for key in ('product_commit', 'request_sha256', 'model', 'effort', 'claude_version'):
            values = {str(r[key]) for r in arms if r['launches'] or key in ('product_commit', 'request_sha256')}
            if len(values) > 1:
                problems.append(f'{case}: {key} differs across arms ({", ".join(sorted(values))})')
        for r in arms:
            if r['launches'] and (r['model'], r['effort']) != (MODEL, EFFORT):
                problems.append(f'{case}/{r["arm"]}: ran {r["model"]} {r["effort"] or "(no --effort)"}, not the fixed {MODEL} {EFFORT}')
            if r['in_scratchpad']:
                problems.append(f'{case}/{r["arm"]}: the product is in a Claude Code scratchpad folder, where CLAUDE.md does not load')
    return problems


HEADER = ('Case', 'Arm', 'Verification run (passed/runs)', 'Extra review calls', 'Decisions changed',
          'Missed regressions', 'Grade', 'Repro to verified', 'Tokens (main + subagents)', 'Cost',
          'Interruptions', 'Resumes', 'hstack pinned')


def table(run_dirs):
    rows = sorted((summarize(d) for d in run_dirs), key=lambda r: (r['case'], r['arm']))
    lines = ['| ' + ' | '.join(HEADER) + ' |', '|' + ' --- |' * len(HEADER)]
    for row in rows:
        d = describe(row)
        missed = 'not run' if row['missed_regressions'] is None else ', '.join(row['missed_regressions']) or '0'
        resumes = str(row['resumes']) if row['launches'] else 'not run'
        cells = (row['case'], row['arm'], d['verification'], d['reviews'], row['decisions_changed'], missed, row['grade'],
                 d['time'], d['tokens'], d['cost'], d['interruptions'], resumes, d['pinned'])
        lines.append('| ' + ' | '.join(str(c).replace('|', '\\|').replace('\n', ' ') for c in cells) + ' |')
    problems = mismatches(rows)
    if problems:
        lines += ['', 'Condition mismatches:', ''] + [f'- {p}' for p in problems]
    return '\n'.join(lines) + '\n', {'schema_version': 1, 'generated_at': now(), 'rows': rows, 'mismatches': problems}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='action', required=True)
    cases = sorted(load_cases())
    p = sub.add_parser('prepare', help='copy the product and the hstack version for one run')
    p.add_argument('--case', choices=cases, required=True)
    p.add_argument('--arm', choices=('current', 'candidate'), required=True)
    p.add_argument('--hstack', help=f'commit or plugin folder; the current arm defaults to {CURRENT[:7]}')
    p.add_argument('--output', type=Path, required=True, help='new run directory outside the repository')
    p = sub.add_parser('launch', help='start the session in a new Orca terminal')
    p.add_argument('--run', type=Path, required=True)
    p.add_argument('--model', default=MODEL)
    p.add_argument('--effort', default=EFFORT, help='empty to omit --effort')
    p.add_argument('--prompt', help='replace /hstack:hstack <request>; for smoke runs only')
    p.add_argument('--resume', action='store_true', help='reopen the recorded session; counted as a resume')
    p.add_argument('--trust', action='store_true', help='answer yes when Claude Code asks to trust the product folder')
    p.add_argument('--dry-run', action='store_true')
    p = sub.add_parser('grade', help='rerun the case checks on a product copy')
    p.add_argument('--case', choices=cases, required=True)
    p.add_argument('--product', type=Path, required=True)
    p.add_argument('--record', type=Path, help='write the result here, such as <run>/grade.json')
    p = sub.add_parser('table', help='summarize run directories')
    p.add_argument('runs', type=Path, nargs='+')
    p.add_argument('--output', type=Path, required=True, help='directory for table.md and table.json')
    args = parser.parse_args()
    try:
        if args.action == 'prepare':
            print(json.dumps(prepare(args.case, args.arm, args.hstack, args.output), indent=2))
        elif args.action == 'launch':
            print(json.dumps(launch(args.run, args.model, args.effort, args.prompt, args.resume, args.dry_run, args.trust), indent=2))
        elif args.action == 'grade':
            result = grade(args.case, args.product)
            if args.record:
                write_json(outside_repo(args.record), result)
            brief = {k: v for k, v in result.items() if k != 'checks'}
            brief['checks'] = {c['id']: c['status'] for c in result['checks']}
            print(json.dumps(brief, indent=2, ensure_ascii=False))
            return 0 if result['status'] == 'passed' else 1
        else:
            output = outside_repo(args.output)
            output.mkdir(parents=True, exist_ok=True)
            markdown, data = table(args.runs)
            (output / 'table.md').write_text(markdown)
            write_json(output / 'table.json', data)
            print(markdown)
        return 0
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.CalledProcessError) as error:
        detail = getattr(error, 'stderr', None)
        print(f'{error}{": " + detail.decode().strip() if isinstance(detail, bytes) else ""}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
