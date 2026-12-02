#!/usr/bin/env python3
"""Compare two hstack versions on the same product cases.

prepare  copies one case's product at its pre-fix state and one hstack version.
plan     prints a shuffled order for independent A/B and A/A repetitions.
launch   starts one interactive Claude Code session in a new Orca terminal and
         checks in its transcript that /hstack:hstack ran.
grade    reruns the case's checks on a final product copy. No model runs.
table    reads run directories and writes one Markdown table plus JSON.

Cases live in hstack_compare_cases.json. Evidence stays outside this repository.
"""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import random
import re
import shlex
import stat
import shutil
import sqlite3
from statistics import median, quantiles
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib.parse import quote, unquote, urlparse
import uuid

ROOT = Path(__file__).resolve().parents[2]
CASES = Path(__file__).with_name('hstack_compare_cases.json')
CURRENT = '944bda17a6249bb48370a460804c00ff537e7316'
MIN_REPETITIONS = 5
MODEL, EFFORT = 'claude-opus-5-5', 'xhigh'
COMMAND, REGISTER_SECONDS = '/hstack:hstack', 60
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


def git_env(overrides=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    return {**env, 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1', **(overrides or {})}


def git(*args, cwd=ROOT, env=None):
    return subprocess.run(['git', '-c', 'core.hooksPath=/dev/null', *args], cwd=cwd, check=True,
                          capture_output=True, env=git_env(env)).stdout.decode().strip()


def digest(root):
    """Hash file names, modes and contents without following symlinks or traversing .git."""
    total = hashlib.sha256()
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d != '.git')
        for name in sorted(names + dirs):
            if name == '.git':
                continue
            path = Path(folder, name)
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                continue
            if stat.S_ISLNK(mode):
                content = os.fsencode(os.readlink(path))
                kind = b'link'
            elif stat.S_ISREG(mode):
                content = path.read_bytes()
                kind = b'exec' if mode & 0o111 else b'file'
            else:
                raise ValueError(f'Unsupported fixture entry: {path}')
            total.update(os.fsencode(path.relative_to(root)) + b'\0' + kind + hashlib.sha256(content).digest())
    return total.hexdigest()


def tool_identity():
    folder = Path(__file__).parent
    files = ('hstack_compare.py', 'hstack_compare_cases.json', 'hstack_compare_browser.mjs',
             'fix-contract.test.mjs', 'hstack-grade.Dockerfile', 'hstack_grade_command.py', 'fix.py', 'implementation.py')
    return {'commit': git('rev-parse', 'HEAD'), 'dirty': bool(git('status', '--porcelain')),
            'cases_sha256': hashlib.sha256(CASES.read_bytes()).hexdigest(),
            'tool_sha256': hashlib.sha256(b''.join(hashlib.sha256((folder / f).read_bytes()).digest()
                                                   for f in files)).hexdigest()}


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
                            '--output', str(fixture)], check=True, capture_output=True, env=git_env())
            shutil.copytree(fixture / 'source', product, ignore=shutil.ignore_patterns('.git'))
    elif spec['kind'] == 'repo-commit':
        product.mkdir()
        extract(spec['commit'], ['.'], product)
    elif spec['kind'] == 'repo-dir':
        with tempfile.TemporaryDirectory() as temp:
            extract(spec['commit'], [spec['path']], temp)
            shutil.move(str(Path(temp) / spec['path']), product)
    else:
        raise ValueError(f'Unknown product kind {spec["kind"]}')
    git('init', '-q', '-b', 'main', cwd=product)
    git('add', '-A', cwd=product)
    message = 'initial state' if spec['kind'] == 'repo-dir' else 'pre-fix state'
    git('-c', 'commit.gpgsign=false', 'commit', '-q', '-m', message, cwd=product, env=GIT_ENV)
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


def sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()


def one_line(text):
    """The request on one line. Claude Code reads a multi-line prompt as pasted text, not as a slash command."""
    return ' '.join(line.strip() for line in text.splitlines() if line.strip())


def request_text(spec):
    if spec['kind'] == 'repo-file':
        return git('show', f'{spec["commit"]}:{spec["path"]}') + '\n'
    return spec['text']


def prepare(case_id, arm, hstack, output):
    case = load_cases()[case_id]
    if hstack is None and arm not in ('current', 'control'):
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
    # The exact string launch types, the same for both arms of a case.
    prompt = f'{COMMAND} {one_line(request)}'
    run = {'schema_version': 1, 'case': case_id, 'arm': arm, 'prepared_at': now(),
           'tool': tool_identity(), 'product': str(product), 'product_commit': base['commit'], 'product_tree': base['tree'],
           'hstack': str(plugin), 'hstack_source': origin,
           'request_sha256': sha256(request), 'prompt': prompt, 'prompt_sha256': sha256(prompt)}
    write_json(output / 'run.json', run)
    return run


def plan(cases, comparison, repetitions, seed):
    if repetitions < MIN_REPETITIONS:
        raise ValueError(f'Use at least {MIN_REPETITIONS} repetitions per arm')
    arms = {'ab': ('current', 'candidate'), 'aa': ('current', 'control'),
            'both': ('current', 'control', 'candidate')}[comparison]
    rng = random.Random(seed)
    runs = []
    for _ in range(repetitions):
        block = [(case, arm) for case in cases for arm in arms]
        rng.shuffle(block)
        for case, arm in block:
            runs.append({'directory': f'run-{len(runs) + 1:03}', 'case': case, 'arm': arm})
    return {'seed': seed, 'comparison': comparison, 'runs': runs}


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


def registered(session, command, hstack):
    """Transcript evidence that Claude Code ran the slash command, or None.

    A prompt Claude Code took as a paste arrives inside <pasted_content> and never counts.
    """
    paths = find_transcripts(session)[:1]
    for entry in read_jsonl(paths[0]) if paths else []:
        if entry.get('type') != 'user':
            continue
        for block in blocks(entry):
            text = block.get('text') if block.get('type') == 'text' else None
            if not isinstance(text, str) or '<pasted_content' in text:
                continue
            if f'<command-name>{command}</command-name>' in text:
                return f'<command-name>{command}</command-name> at {entry.get("timestamp")}'
            own = [d for d in BASE_DIR.findall(text) if d.startswith(str(hstack) + '/')]
            if own:
                return f'Base directory for this skill: {own[0]} at {entry.get("timestamp")}'
    return None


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
        prompt = run.get('prompt') or f'{COMMAND} {one_line((run_dir / "request.txt").read_text())}'
    # The copied hstack supplies defaults as well as resolving the user's role overrides.
    listed = subprocess.run([sys.executable, str(Path(run['hstack']) / 'scripts/hstack_seats.py'), 'seats'],
                            capture_output=True, text=True)
    try:
        seats = {role: config['seats'] for role, config in json.loads(listed.stdout).items()} if listed.returncode == 0 else None
    except (ValueError, TypeError, KeyError, AttributeError):
        seats = None
    entry = {'session_id': session, 'argv': argv, 'cwd': run['product'], 'prompt': prompt, 'role_seats': seats, 'model': model, 'effort': effort,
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
    entry['status'] = 'resumed' if resume else 'unchecked'
    slash = prompt.split()[0] if prompt and prompt.startswith('/') else None
    if prompt:
        entry['submit'] = orca('terminal', 'send', '--terminal', terminal['handle'], '--text', prompt,
                               '--enter', '--wait-submit', '60')
        entry['prompt_sha256'] = sha256(prompt)
    if slash:
        # Only a run whose transcript shows the command counts. A paste never does.
        deadline = time.time() + REGISTER_SECONDS
        while not entry.get('command_evidence') and time.time() < deadline:
            time.sleep(2)
            entry['command_evidence'] = registered(session, slash, run['hstack'])
        entry['status'] = 'started' if entry['command_evidence'] else 'failed_to_start'
    write_json(run_dir / 'launch.json', record)
    if entry['status'] == 'failed_to_start':
        raise RuntimeError(f'Claude Code did not run {slash} within {REGISTER_SECONDS} s: the transcript of session '
                           f'{session} has no <command-name>{slash}</command-name> entry and no skill loaded from '
                           f'{run["hstack"]}. launch.json records the run as failed_to_start, and table reads it as not run. '
                           f'Close terminal {terminal["handle"]} and prepare a new run folder.')
    return entry


# --- grade ------------------------------------------------------------------

def fill(text, values):
    for key, value in values.items():
        text = text.replace('{' + key + '}', value)
    return text


def local_grader_image():
    try:
        result = subprocess.run(['docker', 'image', 'inspect', 'hstack-grade:1', '--format', '{{.Id}}'],
                                capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    value = result.stdout.strip()
    return value if result.returncode == 0 and re.fullmatch(r'sha256:[0-9a-f]{64}', value) else None


def run_check(check, inputs, image):
    values = {'product': '/inputs/product', 'repo': '/inputs/grader', 'files': '/inputs/files'}
    argv = [fill(arg, values) for arg in check['argv']]
    cwd = fill(check.get('cwd', '{product}'), values)
    row = {'id': check['id'], 'role': check['role'], 'argv': argv, 'cwd': cwd, 'expected_exit': check['exit']}
    if not image:
        return {**row, 'status': 'not_run', 'exit_code': None, 'output': 'Local hstack-grade:1 image unavailable'}
    name = 'hstack-grade-' + uuid.uuid4().hex
    command = ['docker', 'run', '--rm', '--pull=never', '--name', name, '--network=none', '--read-only',
               '--cap-drop=ALL', '--security-opt=no-new-privileges', '--user=65534:65534',
               '--pids-limit=256', '--memory=1g', '--shm-size=256m', '--tmpfs=/tmp:rw,exec,nosuid,nodev,mode=1777',
               '--volume', f'{inputs}:/inputs:ro', '--workdir', cwd, '--env', 'HOME=/tmp',
               '--env', 'GIT_CONFIG_COUNT=1', '--env', 'GIT_CONFIG_KEY_0=safe.directory',
               '--env', 'GIT_CONFIG_VALUE_0=/inputs/product', '--env', 'PYTHONDONTWRITEBYTECODE=1']
    for key, value in check.get('env', {}).items():
        command.extend(['--env', f'{key}={fill(value, values)}'])
    try:
        runner = '/inputs/grader/scripts/behavioral/hstack_grade_command.py'
        out = subprocess.run([*command, image, 'python3', '-I', runner, *argv], capture_output=True, text=True,
                             timeout=check.get('timeout', 300))
    except subprocess.TimeoutExpired as error:
        subprocess.run(['docker', 'rm', '-f', name], capture_output=True, timeout=30)
        return {**row, 'status': 'failed', 'exit_code': None, 'output': str(error)}
    except OSError as error:
        return {**row, 'status': 'not_run', 'exit_code': None, 'output': str(error)}
    if out.returncode:
        status = 'not_run' if out.returncode in (125, 126, 127) else 'failed'
        return {**row, 'status': status, 'exit_code': None, 'output': (out.stdout + out.stderr)[-4000:]}
    try:
        result = json.loads(out.stdout)
        code, output = result['exit_code'], result['output']
        if type(code) is not int or not isinstance(output, str):
            raise ValueError('unexpected result fields')
    except (ValueError, TypeError, KeyError) as error:
        return {**row, 'status': 'failed', 'exit_code': None, 'output': f'Invalid grader result: {error}'}
    if check.get('skippable') and code == SKIP_EXIT:
        status = 'not_run'
    elif code == check['exit'] and re.search(check.get('output', ''), output):
        status = 'passed'
    else:
        status = 'failed'
    return {**row, 'status': status, 'exit_code': code, 'output': output[-4000:]}


def grade(case_id, product):
    case = load_cases()[case_id]
    product = Path(product).resolve()
    image = local_grader_image()
    if not product.is_dir():
        raise ValueError(f'Missing product folder: {product}')
    with tempfile.TemporaryDirectory() as temp:
        inputs = Path(temp) / 'inputs'
        inputs.mkdir()
        snapshot = inputs / 'product'
        shutil.copytree(product, snapshot, symlinks=True, ignore=shutil.ignore_patterns('.git'))
        source_digest = digest(snapshot)
        if case.get('product', {}).get('kind') == 'repo-dir':
            # Supply only trusted baseline Git metadata to the protected-files check.
            baseline = inputs / 'baseline'
            build_product(case['product'], baseline)
            shutil.move(str(baseline / '.git'), snapshot / '.git')
            shutil.rmtree(baseline)
        grader = inputs / 'grader/scripts/behavioral'
        grader.mkdir(parents=True)
        for script in ('fix-contract.test.mjs', 'hstack_compare_browser.mjs', 'hstack_grade_command.py'):
            shutil.copy(Path(__file__).with_name(script), grader)
        files = inputs / 'files'
        files.mkdir()
        for name, text in case.get('files', {}).items():
            (files / name).write_text(text)
        # The unprivileged container reads the copy, including mode-0600 fixture files.
        for path in inputs.rglob('*'):
            if not path.is_symlink():
                mode = path.stat().st_mode
                path.chmod(0o755 if path.is_dir() or mode & 0o111 else 0o644)
        inputs.chmod(0o755)
        checks = [run_check(check, inputs, image) for check in case['checks']]
    failed = [c['id'] for c in checks if c['status'] == 'failed']
    missing = [c['id'] for c in checks if c['status'] == 'not_run']
    return {'schema_version': 1, 'case': case_id, 'product': str(product), 'product_digest': source_digest,
            'grader_image': image, 'tool': tool_identity(), 'graded_at': now(),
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


def call_subject(block):
    """What a phase rule matches: a Bash command, a path, a skill, or an Agent's type and description."""
    name, data = block.get('name', ''), block.get('input') or {}
    if name == 'Bash':
        return HEREDOC.sub(r'<<\2\3', str(data.get('command', '')))
    if name == 'Read':
        return str(data.get('file_path', ''))
    if name == 'Skill':
        return str(data.get('skill', ''))
    if name == 'Agent':
        return f'{data.get("subagent_type") or ""}\n{data.get("description") or ""}'
    if name in ('Edit', 'MultiEdit', 'Write'):
        return str(data.get('file_path', ''))
    if name == 'NotebookEdit':
        return str(data.get('notebook_path', ''))
    return ''


def message_key(entry):
    message = entry.get('message') or {}
    return message.get('id') or entry.get('requestId') or entry.get('uuid')


def owners(entries):
    """The API message that made each assistant entry's tool calls.

    A call made inside REPL is a virtual entry. It belongs to the real message
    whose REPL script ran it, the nearest real assistant entry up its parentUuid chain.
    """
    by_uuid = {e['uuid']: e for e in entries if e.get('uuid')}
    found = {}

    def owner(entry):
        chain, key = [], None
        while entry is not None:
            uid = entry.get('uuid')
            if entry.get('type') == 'assistant' and not entry.get('isVirtual'):
                key = message_key(entry)
                break
            if uid in found:
                key = found[uid]
                break
            if uid is None or uid in chain:
                break
            chain.append(uid)
            entry = by_uuid.get(entry.get('parentUuid'))
        found.update(dict.fromkeys(chain, key))
        return key
    return owner


def unquoted(script):
    """The script as long as it was, with quoted and escaped characters turned into x and
    comments into spaces, so only the shell's own operators are left; None when a quote
    never closes, which the shell refuses to run."""
    out, quote, i = [], None, 0
    while i < len(script):
        char = script[i]
        if quote == "'":
            quote = None if char == "'" else quote
            out.append('x')
        elif quote == '"':
            if char == '\\' and i + 1 < len(script):
                out.append('x')
                i += 1
            quote = None if char == '"' else quote
            out.append('x')
        elif char == '\\' and i + 1 < len(script):
            # A line continuation joins the lines; any other escape is a literal character.
            out.append('  ' if script[i + 1] == '\n' else 'xx')
            i += 1
        elif char in '\'"':
            quote = char
            out.append('x')
        elif char == '#' and (i == 0 or script[i - 1] in ' \t\n;&|()'):
            end = script.find('\n', i)
            end = len(script) if end == -1 else end
            out.append(' ' * (end - i))
            i = end - 1
        else:
            out.append(char)
        i += 1
    return None if quote else ''.join(out)


def start_exit_reading(subject):
    """How much of the call's exit code is start's own, read without its status line.

    'any' when nothing runs after start, so every exit code is start's, whatever a
    redirection did with its output. 'zero' when only && commands follow: a 0 means
    start's was 0 too, but another code may be a later command's. None otherwise: a
    pipe such as | head, or ; || & or a later line, hides start's exit code, and so does
    a quote that never closes. Operators inside quotes, escapes and comments are text.
    """
    script = HEREDOC.sub(r'<<\2\3', subject)
    found = re.search(SEAT_START, script)
    plain = unquoted(script)
    if found is None or plain is None:
        return None
    rest = re.sub(r'\d*[<>]&\d*-?|&>>?', ' ', plain[found.end():])
    if re.search(r'\||;|(?<!&)&(?!&)|\n\s*[^\s#]', rest):
        return None
    return 'zero' if '&&' in rest else 'any'


def tool_calls(entries):
    """Every tool call, calls made inside REPL included, and whether its result was an error."""
    results, calls, owner = {}, [], owners(entries)
    for entry in entries:
        for block in blocks(entry):
            if entry.get('type') == 'assistant' and block.get('type') == 'tool_use':
                calls.append({'id': block.get('id'), 'name': block.get('name'), 'text': call_text(block),
                              'subject': call_subject(block), 'owner': owner(entry), 'at': entry.get('timestamp'),
                              'cwd': entry.get('cwd')})
            elif entry.get('type') == 'user' and block.get('type') == 'tool_result':
                results[block.get('tool_use_id')] = (not block.get('is_error', False), entry.get('timestamp'),
                                                      block.get('content', ''))
    skill = None
    for call in calls:
        passed, completed, output = results.get(call['id'], (None, None, ''))
        call.update(passed=passed, completed_at=completed)
        invoked = None
        if call['name'] == 'Skill':
            invoked = call['subject'].split(':')[-1]
        elif call['name'] == 'Read' and (match := re.search(r'/skills/([^/]+)/SKILL\.md$', call['subject'])):
            invoked = match[1]
        if invoked and invoked not in ('arena', 'swarm'):
            skill = invoked
        if call['name'] == 'Bash':
            call['commands'] = shell_commands(call['subject'])
            call['starts'] = seat_commands(call['subject'])
            if call['starts']:
                call['output'] = output if isinstance(output, str) else '\n'.join(strings(output))
                for start in call['starts']:
                    start['skill'] = skill
    return calls


def seconds(start, end):
    def parse(text):
        return datetime.fromisoformat(text.replace('Z', '+00:00'))
    return round((parse(end) - parse(start)).total_seconds())


def seat_commands(script):
    """Start invocations with their own options, including several in a single Bash call."""
    if 'hstack_seats.py' not in script:
        return []
    script = HEREDOC.sub(r'<<\2\3', script).replace('\\\n', ' ')
    plain = unquoted(script)
    if plain is None:
        # The shell rejected it, but a legacy transcript can still identify the attempted role.
        role = re.search(SEAT_START + r"""(?:=|\s+)['"]?([\w ,\-]+)""", script)
        return [{'role': role[1], 'task_title': None, 'record': None}] if role else []
    starts = []
    # Keep quoted option values intact. The & in a file descriptor redirect is not a separator.
    for part in re.finditer(r'(?:[^;|&()\n]|(?<=[<>])&|&(?=>))+', plain):
        words = shlex.split(script[part.start():part.end()], comments=True)
        if words and words[0] in ('do', 'then', 'else', '{'):
            words.pop(0)
        while words and re.match(r'\w+=', words[0]):
            words.pop(0)
        if words and re.fullmatch(r'(?:.*/)?python(?:3(?:\.\d+)?)?', words[0]):
            words.pop(0)
        if not words or Path(words[0]).name != 'hstack_seats.py' or '--help' in words:
            continue
        # --seats is the only global option with an argument.
        args = words[1:]
        if args[:1] == ['--seats']:
            args = args[2:]
        elif args and args[0].startswith('--seats='):
            args = args[1:]
        if args[:1] != ['start']:
            continue
        options = {}
        for i, word in enumerate(args):
            key, eq, value = word.partition('=')
            if key in ('--role', '--task-title', '--record'):
                options[key] = value if eq else (args[i + 1] if i + 1 < len(args) else None)
        if options.get('--role'):
            starts.append({'role': options['--role'], 'task_title': options.get('--task-title'),
                           'record': options.get('--record')})
    return starts


# --- phases -----------------------------------------------------------------

PHASES = ('review', 'verification', 'implementation', 'other')
# Fixed-purpose seats have a phase even when no task title was recorded.
ROLE_PHASES = {
    'interrogate reviewers': 'review',
    'arena cross-judge pool': 'review',
    'feature, refactoring': 'implementation',
    'bug-fix': 'implementation',
    'perf-issue': 'implementation',
    'hillclimb': 'implementation',
    'judgment and prose': 'other',
}
TASK_PHASES = (
    ('review', r'(?i)\b(?:review(?:s|ed|er|ers|ing)?|judg(?:e|es|ing|ment)|second opinion|cross-check|리뷰|검토)\b'),
    ('verification', r'(?i)\b(?:verif(?:y|ied|ying|ication)|tests?|testing|repro(?:duce|ducing|duction)?|검증|재현|테스트)\b'),
    ('implementation', r'(?i)\b(?:implement(?:s|ed|er|ation|ing)?|fix(?:es|ed|ing)?|edit(?:s|ed|ing)?|refactor(?:s|ed|ing)?|구현|수정)\b'),
)
# A start call names its role. One without --role only printed help.
SEAT_START = r'hstack_seats\.py\b[^\n]*\sstart\b(?:[^\n]|\\\n)*?--role\b'
# The line hstack_seats.py start ends its output with.
START_LINE = re.compile(r'HSTACK_START status=(\w+) exit=\d+ request=(\S+)')
# Where a shell command starts: the line start or after ; & | ( or $(, past any VAR=value.
COMMAND_START = r'(?:^|[;&|(`\n]|\$\()\s*(?:\w+=\S*\s+)*'
# An Orca browser command drives a page: orca goto, click, eval, snapshot and the like, or orca tab create.
ORCA_BROWSER = r"orca\s+'?(?:goto|click|eval|snapshot|select|fill|type|keypress|screenshot|reload|wait|tab'?\s+'?create)\b"
TEST_RUN = COMMAND_START + (r'(?:node\b[^\n;&|]*\s--test\b|(?:npm|pnpm|yarn)\s+(?:run\s+)?test\b'
                            r'|(?:(?:npx|bunx|yarn|pnpm(?:\s+exec)?)\s+)?(?:[\w./-]*/)?(?:jest|vitest|pytest|playwright)\b'
                            r'|python3?\s+-m\s+(?:unittest|pytest)\b|' + ORCA_BROWSER + ')')
WORKER_START = COMMAND_START + r'orca\s+orchestration\s+worker-start\b(?![^\n]*--help)'
# A heredoc body is data, not commands. Its first line keeps any redirect.
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?\n[ \t]*\2[ \t]*(?=\n|$)", re.S)
# A redirect counts as a file write when its target looks like a path outside a temp folder.
SHELL_EDIT = (r'\bapply_patch\b|\bsed\s+(?:-\w*i|--in-place)|\bperl\s+-\w*i|\bgit\s+apply\b|\bpatch\s+-p\d'
              r'|(?<![<>&\d=-])>>?\s*(?!&|/dev/null|/tmp/|/private/tmp/|/var/folders/|\S*scratchpad)'
              r'(?=[\w~$"\'./-]*[/.]\w)[\w~$"\'./-]+')
# A Claude Code API message that matches a review rule is review. Otherwise it
# takes every phase whose rule matches one of its tool calls, and its tokens split
# evenly among them, because one REPL script often edits and then runs the tests.
# A message no rule matches is other. A rule is (phase, what it catches, tool
# names, pattern over the call's subject). A pattern of None means the case's own
# verification patterns, over the call text they are written for.
PHASE_RULES = (
    ('review', 'opens arena or interrogate', ('Skill', 'Read'), r'(?:^|[:/])(?:arena|interrogate)(?:/SKILL\.md)?$'),
    ('review', 'asks an agent for a review', ('Agent',), TASK_PHASES[0][1]),
    ('verification', "runs a check the case's verification patterns name", None, None),
    ('verification', 'runs tests or the product', ('Bash',), TEST_RUN),
    ('verification', 'asks an agent to verify', ('Agent',), TASK_PHASES[1][1]),
    ('implementation', 'asks an agent to implement', ('Agent',), TASK_PHASES[2][1]),
    ('implementation', 'edits a file outside a temp folder', ('Edit', 'MultiEdit', 'Write', 'NotebookEdit'),
     r'^(?!/tmp/|/private/tmp/|/var/folders/|.*/scratchpad/)'),
    ('implementation', 'edits a file from the shell', ('Bash',), SHELL_EDIT),
)


def case_matches(call, rule):
    if call['name'] == 'Bash':
        # Tokenize before matching so quoted examples and heredoc bodies do not become commands.
        for command in call.get('commands', ()):
            if re.search(rule['pattern'], command) or (rule.get('kind') == 'browser' and re.match(ORCA_BROWSER, command)):
                return True
        return False
    return call['name'] != 'Read' and re.search(rule['pattern'], call['text']) is not None


def shell_commands(script):
    parts = []
    for line in HEREDOC.sub(r'<<\2\3', script).replace('\\\n', ' ').splitlines():
        lexer = shlex.shlex(line, posix=True, punctuation_chars=';&|()')
        lexer.whitespace_split = True
        try:
            tokens = list(lexer)
        except ValueError:
            continue
        words = []
        for token in [*tokens, ';']:
            if re.fullmatch(r'[;&|()]+', token):
                if words and '--help' not in words and '--version' not in words:
                    parts.append(' '.join(words))
                words = []
            elif words or not re.match(r'\w+=', token):
                words.append(token)
    return parts


def matches(call, tools, pattern, verification):
    if pattern is None:
        return any(case_matches(call, rule) for rule in verification)
    return call['name'] in tools and re.search(pattern, call['subject']) is not None


def phases_of(calls, verification=()):
    """The phases of one API message from its tool calls, in rule order. A review call makes it review only."""
    dispatched = set()
    for call in calls:
        if 'seat_phases' in call:
            dispatched.update(call['seat_phases'])
        elif call['name'] == 'Bash':
            for slot in seat_commands(call['subject']):
                dispatched.add(worker_phase(slot['role'], slot['task_title'], slot.get('skill')))
    found = []
    for phase, _, tools, pattern in PHASE_RULES:
        if phase not in found and (phase in dispatched or any(matches(call, tools, pattern, verification) for call in calls)):
            if phase == 'review':
                return ('review',)
            found.append(phase)
    return tuple(found) or ('other',)


def classify(calls, verification=()):
    """The first phase of one API message."""
    return phases_of(calls, verification)[0]


def split(tokens, parts):
    """Token counts split into equal integer parts that add up to the whole."""
    return [{k: v // parts + (i < v % parts) for k, v in tokens.items()} for i in range(parts)]


def worker_phase(role, task_title, skill=None):
    if role in ('swarm workers', 'arena runners'):
        for text in (task_title, skill):
            for phase, pattern in TASK_PHASES:
                if re.search(pattern, text or ''):
                    return phase
        return {'interrogate': 'review', 'show-me-your-work': 'review', 'dogfood': 'verification',
                'tdd': 'implementation'}.get(skill, 'other')
    return ROLE_PHASES.get(role, 'other')


def claude_tokens(usage):
    """Input counts every input token, cached or not, as Codex does."""
    def get(key):
        return int(usage.get(key) or 0)
    return {'input_tokens': get('input_tokens') + get('cache_creation_input_tokens') + get('cache_read_input_tokens'),
            'cached_input_tokens': get('cache_read_input_tokens'), 'output_tokens': get('output_tokens')}


def started_by(path, calls, verification):
    """The phase of the Agent call that started a subagent transcript, from its .meta.json."""
    meta = read_json(Path(path).with_name(Path(path).stem + '.meta.json')) or {}
    start = next((c for c in calls if c['id'] and c['id'] == meta.get('toolUseId')), None)
    return classify([start], verification) if start else 'other'


def verification_checks(calls, rules, source):
    checks = []
    browser_run = None
    previous_epoch = None
    for c in calls:
        if c.get('epoch') != previous_epoch:
            browser_run = None
        previous_epoch = c.get('epoch')
        matched = [r for r in rules if case_matches(c, r)]
        commands = c.get('commands', [])
        interactive = any(r.get('kind') == 'browser' for r in matched) and (
            c['name'] != 'Bash' or any(re.match(ORCA_BROWSER, cmd) for cmd in commands)
            and all(re.match(ORCA_BROWSER, cmd) or re.match(r'^(?:cd|jq|head|tail)\b', cmd) for cmd in commands))
        browser_run = (browser_run or f'{source}#{c["id"]}') if interactive else None
        if matched:
            checks.append({'id': c['id'], 'labels': [r['label'] for r in matched], 'passed': c['passed'],
                           'browser_run': browser_run, 'completed_at': c.get('completed_at')})
    return checks


def verification_counts(checks, rules):
    counts = {r['label']: {'runs': 0, 'passed': 0} for r in rules}
    browser_labels = {r['label'] for r in rules if r.get('kind') == 'browser'}
    groups = {}
    for check in checks:
        for label in check['labels']:
            if label in browser_labels and check.get('browser_run'):
                key = (label, check['browser_run'])
                groups[key] = groups.get(key, True) and check['passed'] is True
                continue
            counts[label]['runs'] += 1
            counts[label]['passed'] += int(check['passed'] is True)
    for (label, _), passed in groups.items():
        counts[label]['runs'] += 1
        counts[label]['passed'] += int(passed)
    return counts


def analyze(transcripts, verification, hstack_dir):
    """Summarize one session from its main and subagent transcripts."""
    sessions = [(Path(p), read_jsonl(p)) for p in transcripts]
    by_transcript = [(p, tool_calls(entries)) for p, entries in sessions]
    calls = [c for _, stream in by_transcript for c in stream]
    text = '\n'.join(s for _, entries in sessions for e in entries
                     if not str(e.get('type', '')).startswith('api-request') for s in strings(e))
    times = [e['timestamp'] for _, entries in sessions for e in entries
             if e.get('timestamp') and e.get('type') in ('user', 'assistant')]
    attempts = resolve_starts(calls, text, times)
    owned = {}
    for c in calls:
        owned.setdefault(c['owner'], []).append(c)
    usage, rows, cost, interruptions, base_dirs, models, efforts = {}, [], [], 0, set(), set(), set()
    cwd = next((e['cwd'] for _, entries in sessions[:1] for e in entries if e.get('cwd')), None)
    for index, (path, entries) in enumerate(sessions):
        inherited = started_by(path, calls, verification) if index else 'other'
        for entry in entries:
            message = entry.get('message') or {}
            key = message_key(entry)
            # One API message is split over several entries that repeat its usage.
            # Its id is unique, so a copy in another transcript counts once too.
            if (entry.get('type') == 'assistant' and not entry.get('isVirtual') and isinstance(message.get('usage'), dict)
                    and key not in usage):
                usage[key] = message['usage']
                phases = phases_of(owned.get(key, []), verification)
                if index and phases == ('other',):
                    phases = (inherited,)
                seat = ' '.join(str(s) for s in ('claude', message.get('model'), entry.get('effort')) if s)
                for phase, part in zip(phases, split(claude_tokens(message['usage']), len(phases))):
                    rows.append({'source': 'subagent' if index else 'main', 'seat': seat, 'phase': phase,
                                 **part, 'origin': f'{path}#{key}'})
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
    checks = [check for p, stream in by_transcript for check in verification_checks(stream, verification, p)]
    # Only an Agent call the review rule matches is a review. The implementer's is not.
    agents = Counter(c['text'].removeprefix('agent:') for c in calls if c['name'] == 'Agent' and c['passed'] is True and classify([c]) == 'review')
    unknown_requests = {}
    seats, refused, unknown, worker_starts, skills = Counter(), Counter(), Counter(), 0, Counter()
    skill_call = re.compile(r'^(?:read:.*/skills/|skill:(?:hstack:)?)(' + '|'.join(REVIEW_SKILLS) + r')(?:/SKILL\.md)?$')
    for attempt in attempts:
        role, status = attempt['role'], attempt['status']
        {'started': seats, 'refused': refused, 'unknown': unknown}[status][role] += 1
        if attempt.get('request_id') and status == 'unknown':
            unknown_requests[attempt['request_id']] = role
    for c in calls:
        if not c.get('starts') and c['name'] == 'Bash' and re.search(WORKER_START, c['subject']) and c['passed'] is not False:
            worker_starts += 1
        match = skill_call.search(c['text'])
        if match:
            skills[match.group(1)] += 1
    hstack_dirs = sorted(d for d in base_dirs if HSTACK_SKILL.search(d) or d.startswith(str(hstack_dir)))
    return {
        'transcripts': [str(p) for p in transcripts],
        'seat_attempts': attempts,
        'checks': checks, 'verification': verification_counts(checks, verification),
        'first_repro_at': None, 'last_verified_at': None, 'repro_to_verified_seconds': None,
        'review_calls': {'agent': dict(agents), 'seat_starts': dict(seats), 'direct_worker_starts': worker_starts,
                         'skills': dict(skills), 'refused_starts': dict(refused), 'unknown_starts': dict(unknown),
                         'unknown_requests': unknown_requests},
        'tokens': {k: sum(int(u.get(k) or 0) for u in usage.values()) for k in TOKEN_FIELDS} if usage else None,
        'api_messages': len(usage),
        'cost_usd': round(sum(cost), 4) if cost else None,
        'interruptions': interruptions,
        'models': sorted(models), 'efforts': sorted(efforts),
        'hstack_base_dirs': hstack_dirs,
        'hstack_pinned': bool(hstack_dirs) and all(d.startswith(str(hstack_dir)) for d in hstack_dirs),
        'cwd': cwd, 'started_at': min(times, default=None), 'ended_at': max(times, default=None),
        'rows': rows,
    }


# --- workers ----------------------------------------------------------------

# A worker's session starts after its seat is requested, so it matches the
# earliest unused session in its folder that started within this window.
TIME_SLACK, START_WINDOW = timedelta(seconds=10), timedelta(minutes=5)
# Characters that end a path in a shell command or in JSON text.
PATH_STOP = re.compile(r'[\s"\'`$;|&<>(){}]')
RECEIPT = re.compile(r'"dispatchId":\s*"(\w+)".{0,2000}?"workspace":\s*"(?:[^"]*::)?(/[^"]+)"', re.S)


def parse_time(text):
    value = datetime.fromisoformat(str(text).replace('Z', '+00:00'))
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def home():
    return Path(os.environ.get('HOME') or Path.home())


def json_paths(text):
    """Every absolute or ~ path to a .json file in text, read backwards from each .json."""
    found = set()
    for match in re.finditer(r'\.json\b', text):
        window = text[max(0, match.start() - 400):match.start()]
        stop = PATH_STOP.search(window[::-1])
        path = window[len(window) - stop.start():] if stop else window
        if path[:1] in ('/', '~'):
            found.add(Path(path + '.json').expanduser())
    return found


def seat_records(text, named=()):
    """Run records the session may have written: hstack_seats.py's default folder and every .json path it names."""
    paths = set((home() / '.local/state/hm2/hstack/runs').glob('*.json')) | json_paths(text) | set(named)
    records = {}
    for path in paths:
        try:
            path = path.resolve()
            data = json.loads(path.read_text()) if path not in records and path.stat().st_size < 5_000_000 else None
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get('seats'), list):
            records[path] = data
    return sorted(records.items())


def unrecorded(role, reason):
    return {'role': role, 'cli': None, 'seat': None, 'phase': worker_phase(role, None), 'cwd': None,
            'requested': None, 'matched': False, 'reason': reason, 'rows': []}


def start_status(value):
    if value in ('failed', 'refused'):
        return 'refused'
    return 'started' if value == 'started' else 'unknown'


def transcript_outcomes(call):
    """Per-request evidence printed by start. An aggregate shell exit is never used for a batch."""
    lines = START_LINE.findall(call['output'])
    if lines:
        return [(None if request == 'none' else request, start_status(status)) for status, request in lines]
    requests = dict.fromkeys(re.findall(r'"request_id"\s*:\s*"([^"]+)"', call['output']))
    status = 'unknown'
    if len(call['starts']) == 1 and len(requests) <= 1:
        reading = start_exit_reading(call['subject'])
        if call['passed'] is True and reading:
            status = 'started'
        elif reading == 'any' and re.search(r'(?i)exit (?:code|status)[: ]+[12]\b', call['output']):
            status = 'refused'
    return [(request, status) for request in requests] or [(None, status)]


def resolve_starts(calls, text, times):
    """Join observed starts to durable request IDs before counting roles or assigning phases."""
    starts = [c for c in calls if c.get('starts')]
    named = set()
    slots_by_call = [(call, slot) for call in starts for slot in call['starts']]
    for call in starts:
        for slot in call['starts']:
            if slot['record']:
                path = Path(slot['record']).expanduser()
                if path.is_absolute() or call.get('cwd'):
                    slot['record'] = str((Path(call.get('cwd') or '/') / path).resolve())
                    named.add(Path(slot['record']))
    ids = set(re.findall(r'[\w-]+', text))
    workspaces = dict(RECEIPT.findall(text))
    records = {}
    if times:
        first, last = parse_time(min(times)) - timedelta(minutes=1), parse_time(max(times)) + timedelta(minutes=1)
        for path, record in seat_records(text, named):
            for entry in record['seats']:
                if not isinstance(entry, dict) or not entry.get('request_id') or not entry.get('role'):
                    continue
                try:
                    requested = parse_time(entry['requested'])
                except (KeyError, ValueError):
                    continue
                if not first <= requested <= last:
                    continue
                if path not in named and not any(entry.get(k) in ids for k in ('request_id', 'task_id', 'dispatch_id')):
                    continue
                records[entry['request_id']] = {
                    **{k: entry.get(k) for k in ('request_id', 'task_id', 'dispatch_id', 'role', 'task_title',
                                                 'requested', 'answered', 'worktree', 'seat')},
                    'status': start_status(entry.get('status')), 'record': str(path),
                    'workspace': workspaces.get(entry.get('dispatch_id'))}
    attempts, pending, seen = [], [], set()
    unrecorded_outcomes = []

    def observe(call, slot, evidence):
        attempt = {**slot, **evidence}
        attempt['phase'] = worker_phase(attempt['role'], attempt.get('task_title') or slot.get('task_title'), slot.get('skill'))
        if call:
            call.setdefault('seat_phases', set()).add(attempt['phase'])
        request = attempt.get('request_id')
        if not request or request not in seen:
            attempts.append(attempt)
            seen.add(request)

    for call in starts:
        slots = list(call['starts'])
        outcomes = transcript_outcomes(call)
        for index, (request, status) in enumerate(outcomes):
            if not request and not START_LINE.search(call['output']):
                slots[0]['status'] = status
                continue
            record = records.get(request, {})
            if not record:
                preferred = call['starts'][index] if len(outcomes) == len(call['starts']) else None
                unrecorded_outcomes.append((call, preferred, request, status))
                continue
            slot = next((s for s in slots if s['role'] == record.get('role')), None)
            if slot is None and slots:
                slot = slots[0]
            if slot:
                slots.remove(slot)
            observe(call, slot or call['starts'][-1], record)
        pending.extend((call, slot) for slot in slots)

    # A pipe can drop every byte of output. A named record, role and call window still
    # identify the request. Never claim unrelated entries just because the file is shared.
    for request, record in records.items():
        if request in seen:
            continue
        linked = any(record.get(k) in ids for k in ('request_id', 'task_id', 'dispatch_id'))
        match = None
        # Prefer an unexplained invocation. A shell loop can also send multiple
        # distinct requests from the same invocation before the pipeline returns.
        for call, slot in [*pending, *slots_by_call]:
            if slot['role'] != record['role'] or not call['at']:
                continue
            named_record = slot['record'] == record['record']
            if not named_record and (not linked or slot['record'] and Path(slot['record']) in named):
                continue
            begin = parse_time(call['at']).replace(microsecond=0)
            end = parse_time(call['completed_at'] or call['at'])
            if begin <= parse_time(record['requested']) <= end:
                match = (call, slot)
                break
        if match:
            if match in pending:
                pending.remove(match)
            observe(*match, record)
        elif linked:
            observe(None, {}, record)
    for call, preferred, request, status in unrecorded_outcomes:
        slots = [slot for owner, slot in pending if owner is call]
        slot = preferred if preferred in slots else next(iter(slots), call['starts'][-1])
        if slots:
            pending.remove((call, slot))
        observe(call, slot, {'status': status, 'request_id': request, 'record': None})
    for call, slot in pending:
        observe(call, slot, {'status': slot.get('status', 'unknown'), 'request_id': None, 'record': None})
    return attempts


def started_workers(session, cwd):
    workers = []
    for entry in session['seat_attempts']:
        if entry['status'] == 'refused':
            continue
        if not entry['record']:
            workers.append({**unrecorded(entry['role'], 'no matching seat record'), 'phase': entry['phase']})
            continue
        seat = entry.get('seat') or {}
        kind, _, selector = str(entry.get('worktree') or '').partition(':')
        folder = entry['workspace'] or {'path': selector, 'current': cwd}.get(kind)
        workers.append({**{k: entry[k] for k in ('request_id', 'role', 'phase', 'task_title', 'dispatch_id',
                                                   'worktree', 'requested', 'answered', 'record')},
                        'cli': seat.get('cli'), 'seat': ' '.join(str(seat[k]) for k in ('cli', 'model', 'effort') if seat.get(k)),
                        'start_status': entry['status'], 'cwd': folder, 'matched': False, 'reason': None, 'rows': []})
    workers += [unrecorded('orca orchestration worker-start', 'started without hstack_seats.py, so no run record names it')
                for _ in range(session['review_calls']['direct_worker_starts'])]
    return workers


def first_line(path):
    with open(path, errors='replace') as handle:
        try:
            return json.loads(handle.readline())
        except ValueError:
            return {}


def codex_homes():
    homes = [os.environ.get('CODEX_HOME'), os.environ.get('ORCA_CODEX_HOME'), home() / '.codex']
    return [Path(h) for h in homes if h] + sorted(home().glob('Library/Application Support/orca/codex-accounts/*/home'))


def codex_sessions(first, last):
    """Codex rollouts written between first and last, in ~/.codex and Orca's account homes."""
    days = [(first + timedelta(days=d)).date() for d in range(-1, (last - first).days + 2)]
    files = set()
    for codex in codex_homes():
        for day in days:
            files |= {f.resolve() for f in (codex / 'sessions' / f'{day:%Y/%m/%d}').glob('rollout-*.jsonl')}
            files |= {f.resolve() for f in (codex / 'archived_sessions').glob(f'rollout-{day:%Y-%m-%d}T*.jsonl')}
    found = []
    for path in sorted(files):
        meta = first_line(path)
        payload = meta.get('payload') or {}
        try:
            start = parse_time(payload.get('timestamp') or meta.get('timestamp'))
        except ValueError:
            continue
        if meta.get('type') == 'session_meta' and payload.get('cwd'):
            found.append({'id': payload.get('id'), 'parent': payload.get('parent_thread_id'), 'cwd': payload['cwd'],
                          'start': start, 'path': path})
    return found


def codex_rows(path):
    """A rollout's usage: total_token_usage of its last token_count event, which is cumulative."""
    last = None
    with open(path, errors='replace') as handle:
        for line in handle:
            if '"token_count"' not in line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            payload = event.get('payload') or {}
            total = (payload.get('info') or {}).get('total_token_usage')
            if payload.get('type') == 'token_count' and isinstance(total, dict):
                last = event, total
    if last is None:
        return []
    event, total = last
    tokens = {key: int(total.get(key) or 0) for key in ('input_tokens', 'cached_input_tokens', 'output_tokens')}
    return [(tokens, f'{path}#ordinal={event.get("ordinal", event.get("timestamp"))}')]


def claude_projects():
    return Path(os.environ.get('CLAUDE_CONFIG_DIR', home() / '.claude')) / 'projects'


def claude_sessions(cwd):
    """Top-level Claude Code transcripts started in cwd, found by Claude Code's folder name for it."""
    found = []
    for path in sorted((claude_projects() / re.sub(r'[^A-Za-z0-9]', '-', str(cwd))).glob('*.jsonl')):
        start = folder = None
        with open(path, errors='replace') as handle:
            for _, line in zip(range(50), handle):
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                folder, start = folder or entry.get('cwd'), start or entry.get('timestamp')
        if folder == str(cwd) and start:
            found.append({'id': path.stem, 'parent': None, 'cwd': folder, 'start': parse_time(start), 'path': path})
    return found


def claude_rows(paths):
    """One row per API message across a session and its subagents, each message once."""
    seen, rows = set(), []
    for path in paths:
        for entry in read_jsonl(path):
            message, key = entry.get('message') or {}, message_key(entry)
            if (entry.get('type') == 'assistant' and not entry.get('isVirtual') and isinstance(message.get('usage'), dict)
                    and key not in seen):
                seen.add(key)
                rows.append((claude_tokens(message['usage']), f'{path}#{key}'))
    return rows


def protobuf(data):
    """One protobuf message as {field number: [values]}: ints for varints, bytes otherwise."""
    fields, i = {}, 0

    def varint():
        nonlocal i
        value = shift = 0
        while True:
            byte = data[i]
            i += 1
            value |= (byte & 0x7f) << shift
            shift += 7
            if byte < 0x80:
                return value
    while i < len(data):
        key = varint()
        kind = key & 7
        if kind == 0:
            value = varint()
        elif kind in (1, 5):
            size = 8 if kind == 1 else 4
            value, i = data[i:i + size], i + size
        elif kind == 2:
            size = varint()
            value, i = data[i:i + size], i + size
        else:
            raise ValueError(f'protobuf wire type {kind}')
        fields.setdefault(key >> 3, []).append(value)
    return fields


def agy_query(path, sql):
    # immutable: read the file as it is, never write or lock it.
    db = sqlite3.connect(f'file:{quote(str(path))}?mode=ro&immutable=1', uri=True)
    try:
        return db.execute(sql).fetchall()
    finally:
        db.close()


def agy_sessions():
    """agy conversations with the workspace and start time in their trajectory_metadata_blob."""
    found = []
    for path in sorted((home() / '.gemini/antigravity-cli/conversations').glob('*.db')):
        try:
            meta = protobuf(agy_query(path, 'select data from trajectory_metadata_blob limit 1')[0][0])
            workspace = unquote(urlparse(protobuf(meta[1][0])[1][0].decode()).path)
            start = datetime.fromtimestamp(protobuf(meta[2][0])[1][0], timezone.utc)
        except (sqlite3.Error, IndexError, KeyError, TypeError, ValueError, UnicodeDecodeError):
            continue
        found.append({'id': path.stem, 'parent': None, 'cwd': workspace, 'start': start, 'path': path})
    return found


def agy_rows(path):
    """One row per model call in gen_metadata: field 1 holds the call's metadata and its field 4 the usage.

    The usage fields are exa.codeium_common_pb.ModelUsageStats, numbered as the
    descriptor in the agy binary gives them: input 2, output 3, cache write 4, cache read 5.
    """
    rows = []
    try:
        calls = agy_query(path, 'select idx, data from gen_metadata order by idx')
    except sqlite3.Error:
        return rows
    for idx, data in calls:
        try:
            usage = protobuf(protobuf(protobuf(data)[1][0])[4][0])
        except (IndexError, KeyError, TypeError, ValueError):
            continue

        def get(field):
            value = usage.get(field, [0])[0]
            return value if isinstance(value, int) else 0
        tokens = {'input_tokens': get(2) + get(4) + get(5), 'cached_input_tokens': get(5), 'output_tokens': get(3)}
        rows.append((tokens, f'{path}#gen_metadata/{idx}'))
    return rows


def worker_usage(workers, exclude=()):
    """Match each worker to the session its CLI wrote and read that session's usage.

    exclude lists the coordinator's own session ids, which share a folder with
    a worker started on --worktree current.
    """
    pending = [w for w in workers if not w['reason']]
    times = [parse_time(w['requested']) for w in pending]
    pools = {'codex': None, 'agy': None}
    taken = set()
    for w in sorted(pending, key=lambda w: parse_time(w['requested'])):
        if not w['cwd']:
            w['reason'] = f'the worktree {w["worktree"]} names no folder'
            continue
        if w['cli'] == 'codex':
            pools['codex'] = pools['codex'] if pools['codex'] is not None else codex_sessions(min(times), max(times))
            pool, read = pools['codex'], codex_rows
        elif w['cli'] == 'agy':
            pools['agy'] = pools['agy'] if pools['agy'] is not None else agy_sessions()
            pool, read = pools['agy'], agy_rows
        elif w['cli'] == 'claude':
            pool = [s for s in claude_sessions(w['cwd']) if s['id'] not in exclude]
            read = None
        else:
            w['reason'] = f'no usage reader for {w["cli"]}'
            continue
        requested = parse_time(w['requested'])
        until = parse_time(w['answered'] or w['requested']) + START_WINDOW
        folder = os.path.realpath(w['cwd'])
        found = [s for s in pool if not s['parent'] and s['path'] not in taken and os.path.realpath(s['cwd']) == folder
                 and requested - TIME_SLACK <= s['start'] <= until]
        if not found:
            w['reason'] = f'no {w["cli"]} session in {w["cwd"]} started between {requested:%Y-%m-%dT%H:%M:%S}Z and {until:%H:%M:%S}Z'
            continue
        session = min(found, key=lambda s: s['start'])
        taken.add(session['path'])
        w['matched'] = True
        if read is None:
            files = [session['path'], *sorted((session['path'].parent / session['id'] / 'subagents').glob('*.jsonl'))]
            usage = claude_rows(files)
        else:
            # Codex keeps a worker's own subagents in rollouts that name it as their parent.
            family, files = {session['id']}, [session['path']]
            for child in sorted(pool, key=lambda s: s['start']):
                if child['parent'] in family:
                    family.add(child['id'])
                    files.append(child['path'])
            usage = [row for path in files for row in read(path)]
        w['files'] = [str(f) for f in files]
        w['rows'] = [{'source': 'worker', 'seat': w['seat'], 'phase': w['phase'], **tokens, 'origin': origin}
                     for tokens, origin in usage]
        if not usage:
            w['reason'] = f'{w["cli"]} recorded no token usage in {session["path"]}'
    for w in workers:
        if w['reason']:
            w['rows'] = [{'source': 'worker', 'seat': w['seat'], 'phase': w['phase'], 'input_tokens': None,
                          'cached_input_tokens': None, 'output_tokens': None, 'origin': f'{UNMEASURED}: {w["reason"]}'}]
    return workers


def session_workers(session, cwd, exclude=()):
    """The workers a session started, each with its usage rows or the reason it reads 미측정."""
    return worker_usage(started_workers(session, cwd), exclude)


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
            for copy in (path, path.with_name(path.stem + '.meta.json')):
                if copy.is_file():
                    shutil.copy2(copy, target / 'subagents' / copy.name)
    if not (target / 'main.jsonl').is_file():
        return []
    return [target / 'main.jsonl', *sorted((target / 'subagents').glob('*.jsonl'))]


def codex_worker_calls(entries):
    """Read completed shell executions; ignore incomplete submissions and unknown result formats."""
    commands, completed, epochs = {}, {}, {}
    epoch = 0
    for entry in entries:
        event = entry.get('payload')
        if not isinstance(event, dict):
            continue
        kind, key = event.get('type'), event.get('call_id')
        item = event.get('item')
        if (kind == 'custom_tool_call' or kind == 'function_call' and event.get('name', '').split('.')[-1] != 'exec_command'
                or kind == 'item_completed' and isinstance(item, dict) and item.get('type') in ('FileChange', 'McpToolCall')):
            epoch += 1
            continue
        if kind == 'item_completed':
            if (entry.get('type') != 'event_msg' or not isinstance(item, dict) or item.get('type') != 'CommandExecution'
                    or item.get('status') not in ('completed', 'failed')):
                continue
            event, key = item, item.get('id')
        if not isinstance(key, str) or not key:
            continue
        if kind != 'item_completed' and key in completed:
            # A tool result or compatibility event can repeat a completed command.
            continue
        if kind == 'function_call' and event.get('name', '').split('.')[-1] == 'exec_command':
            try:
                command = json.loads(event['arguments'])['cmd']
            except (KeyError, TypeError, ValueError):
                continue
            if isinstance(command, str):
                commands[key] = command
                epochs[key] = epoch
        elif kind in ('item_completed', 'exec_command_end'):
            argv = event.get('command')
            if (not isinstance(argv, list) or not argv or not all(isinstance(arg, str) for arg in argv)
                    or type(event.get('exit_code')) is not int):
                continue
            commands[key] = argv[-1] if len(argv) >= 3 and argv[-2] in ('-c', '-lc') else shlex.join(argv)
            epochs.setdefault(key, epoch)
            completed[key] = (event['exit_code'], entry.get('timestamp'))
        elif kind == 'function_call_output' and key in commands and key not in completed:
            output = event.get('output', '')
            match = re.search(r'Process exited with code (\d+)', output) if isinstance(output, str) else None
            if match:
                completed[key] = (int(match[1]), entry.get('timestamp'))
    return [{'id': key, 'name': 'Bash', 'text': commands[key], 'commands': shell_commands(commands[key]),
             'epoch': epochs.get(key), 'passed': code == 0, 'completed_at': at} for key, (code, at) in completed.items()]


def include_worker_checks(session, workers, rules):
    checks = list(session['checks'])
    missing = []
    for worker in workers:
        cli, files = worker['cli'], worker.get('files', [])
        observed = False
        for path in files:
            if cli == 'claude':
                calls = tool_calls(read_jsonl(path))
            elif cli == 'codex':
                calls = codex_worker_calls(read_jsonl(path))
            else:
                continue
            checks.extend(verification_checks(calls, rules, path))
            observed = observed or bool(calls)
        if not files or cli not in ('claude', 'codex') or (cli == 'codex' and not observed):
            missing.append(worker['seat'] or worker['role'])
    session.update(checks=checks, verification=verification_counts(checks, rules), unmeasured_workers=missing)


def apply_timing(session, events):
    """Only the observer can identify a reproduction and the check proving the repair."""
    if not isinstance(events, dict):
        return
    times = []
    for phase in ('reproduced', 'verified'):
        event = events.get(phase)
        if not isinstance(event, dict):
            return
        matches = [c for c in session['checks'] if c['id'] == event.get('call_id') and c['completed_at']]
        if len(matches) != 1 or not isinstance(event.get('observed'), str) or not event['observed'].strip():
            return
        times.append(matches[0]['completed_at'])
    elapsed = seconds(*times)
    if elapsed >= 0 and events['reproduced']['call_id'] != events['verified']['call_id']:
        session.update(first_repro_at=times[0], last_verified_at=times[1], repro_to_verified_seconds=elapsed)


def grade_status(run, graded):
    if not graded:
        return 'not run'
    product = Path(run['product']).resolve()
    if (graded.get('case') != run['case'] or graded.get('product') != str(product)
            or not graded.get('product_digest') or not product.is_dir()
            or graded['product_digest'] != digest(product)):
        return 'unverified grade'
    return graded['status']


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
    # Only a launch whose transcript showed the command counts as a run.
    started = first.get('status') == 'started'
    grade_verdict = grade_status(run, graded)
    row = {'run': str(run_dir), 'case': run['case'], 'arm': run['arm'], 'hstack': run['hstack_source'],
           'session_id': first.get('session_id'),
           'product_commit': run['product_commit'], 'request_sha256': run['request_sha256'],
           'prompt_sha256': first.get('prompt_sha256'), 'prepared_prompt_sha256': run.get('prompt_sha256'),
           'orca_version': first.get('orca_version'), 'role_seats': first.get('role_seats'),
           'prepare_tool': run.get('tool'), 'grade_tool': graded.get('tool') if graded else None,
           'grader_image': graded.get('grader_image') if graded else None,
           'resume_conditions': [{key: entry.get(key) for key in
                                  ('model', 'effort', 'orca_version', 'claude_version', 'role_seats', 'prompt_sha256')}
                                 for entry in launches[1:]],
           'launch_status': first.get('status', 'unconfirmed') if launches else 'not launched',
           'launches': len(launches), 'resumes': sum(1 for entry in launches if entry.get('resume')),
           'model': first.get('model'), 'effort': first.get('effort'), 'claude_version': first.get('claude_version'),
           'grade': grade_verdict,
           'missed_regressions': graded['missed_regressions'] if graded and grade_verdict != 'unverified grade' else None,
           'decisions_changed': decisions.read_text().strip() if decisions.is_file() else '',
           'in_scratchpad': bool(SCRATCHPAD.search(run['product']))}
    transcripts = snapshot_transcripts(run_dir, first['session_id']) if started else []
    row['session'] = analyze(transcripts, case['verification'], run['hstack']) if transcripts else None
    row['workers'] = session_workers(row['session'], run['product'],
                                     {entry['session_id'] for entry in launches}) if row['session'] else None
    if row['session']:
        include_worker_checks(row['session'], row['workers'], case['verification'])
        apply_timing(row['session'], read_json(run_dir / 'verification-events.json'))
    return row


def phase_totals(rows):
    """Input plus output tokens per phase, over the rows that have a number."""
    totals = dict.fromkeys(PHASES, 0)
    for r in rows:
        if r['input_tokens'] is not None:
            totals[r['phase']] += r['input_tokens'] + r['output_tokens']
    return totals


def phases_cell(totals):
    return '; '.join(f'{phase} {n:,}' for phase, n in totals.items())


def usage_cells(s, workers):
    """The phase, worker and share columns. A missing number reads 미측정 and names its source."""
    session = phase_totals(s['rows'])
    unmeasured = [f'{w["role"]} {w["seat"] or ""}'.strip() for w in workers if w['reason']]
    note = f' ({UNMEASURED}: {", ".join(unmeasured)})' if unmeasured else ''
    measured = [r for w in workers for r in w['rows'] if r['input_tokens'] is not None]
    worker = phase_totals(measured)
    if not workers:
        worker_cell = 'no workers'
    elif measured:
        worker_cell = phases_cell(worker) + note
    else:
        worker_cell = f'{UNMEASURED}: {", ".join(unmeasured)}'
    total = sum(session.values()) + sum(worker.values())
    shares = {p: session[p] + worker[p] for p in ('review', 'verification')}
    share = (f'review {shares["review"] / total:.0%}, verification {shares["verification"] / total:.0%}{note}'
             if total else UNMEASURED + note)
    matched = sum(w['matched'] for w in workers)
    return {'session_phases': phases_cell(session) if s['rows'] else f'{UNMEASURED}: no API usage in the transcripts',
            'worker_phases': worker_cell, 'workers': f'{matched}/{len(workers) - matched}', 'share': share}


def describe(row):
    s = row['session']
    if s is None:
        return dict.fromkeys(('verification', 'reviews', 'time', 'tokens', 'cost', 'pinned', 'interruptions',
                              'session_phases', 'worker_phases', 'workers', 'share'), 'not run')
    ran = [f'{label} {v["passed"]}/{v["runs"]}' for label, v in s['verification'].items() if v['runs']]
    if s.get('unmeasured_workers'):
        ran.append(f'{UNMEASURED}: ' + ', '.join(s['unmeasured_workers']))
    calls = s['review_calls']
    reviews = [f'Agent {k} {v}' for k, v in sorted(calls['agent'].items())]
    for status, template in [('started', 'seat {} {}'), ('unknown', '{} {} (start unknown)')]:
        counts = Counter(a['role'] for a in s['seat_attempts'] if a['phase'] == 'review' and a['status'] == status)
        reviews.extend(template.format(k, v) for k, v in sorted(counts.items()))
    tokens = s['tokens']
    return {'verification': '; '.join(ran) or 'none ran',
            'reviews': '; '.join(reviews) or '0',
            'time': f'{s["repro_to_verified_seconds"]} s' if s['repro_to_verified_seconds'] is not None else UNMEASURED,
            'tokens': (f'{sum(tokens.values()):,} (cache read {tokens["cache_read_input_tokens"]:,}, '
                       f'output {tokens["output_tokens"]:,})') if tokens else UNMEASURED,
            'cost': f'{s["cost_usd"]} USD' if s['cost_usd'] is not None else UNMEASURED,
            'pinned': 'yes' if s['hstack_pinned'] else 'no: ' + (', '.join(s['hstack_base_dirs']) or 'no hstack skill loaded'),
            'interruptions': str(s['interruptions']),
            **usage_cells(s, row.get('workers') or [])}


def mismatches(rows, table_tool=None):
    """The conditions AC-5.1 holds equal across the arms of one case."""
    problems = []
    for case in sorted({r['case'] for r in rows}):
        arms = [r for r in rows if r['case'] == case]
        images = {r['grader_image'] for r in arms if r['grade'] != 'not run'}
        if len(images) > 1:
            problems.append(f'{case}: grader images differ across runs')
        by_arm = {}
        for r in arms:
            digest_value = r['hstack'].get('digest')
            if digest_value:
                by_arm.setdefault(r['arm'], set()).add(digest_value)
            else:
                problems.append(f'{case}/{r["arm"]}: hstack digest unmeasured')
        for arm, versions in by_arm.items():
            if len(versions) > 1:
                problems.append(f'{case}/{arm}: different hstack digests in repetitions')
        if by_arm.get('current', set()) & by_arm.get('candidate', set()):
            problems.append(f'{case}: current and candidate share an hstack digest')
        if 'control' in by_arm and 'current' in by_arm and by_arm['control'] != by_arm['current']:
            problems.append(f'{case}: A/A control and current have different hstack digests')
        for key in ('product_commit', 'request_sha256', 'prompt_sha256', 'model', 'effort', 'claude_version',
                    'orca_version', 'role_seats'):
            values = {json.dumps(r[key], sort_keys=True, ensure_ascii=False) if isinstance(r[key], dict) else str(r[key])
                      for r in arms if r['launches'] or key in ('product_commit', 'request_sha256')}
            if len(values) > 1:
                problems.append(f'{case}: {key} differs across arms ({", ".join(sorted(values))})')
        for r in arms:
            if r['launches']:
                for key in ('prompt_sha256', 'orca_version', 'role_seats'):
                    if not r[key]:
                        problems.append(f'{case}/{r["arm"]}: actual {key} unmeasured')
                if r['prompt_sha256'] and r['prompt_sha256'] != r['prepared_prompt_sha256']:
                    problems.append(f'{case}/{r["arm"]}: submitted prompt differs from prepared request')
                for resumed in r['resume_conditions']:
                    if resumed['prompt_sha256'] or any(resumed[k] != r[k] for k in resumed if k != 'prompt_sha256'):
                        problems.append(f'{case}/{r["arm"]}: resume changed conditions or supplied another prompt')
            for label in ('prepare_tool', 'grade_tool'):
                if label == 'grade_tool' and r['grade'] == 'not run':
                    continue
                if table_tool and r[label] != table_tool:
                    problems.append(f'{case}/{r["arm"]}: {label} differs from table or was not recorded')
            if r['grade'] == 'unverified grade':
                problems.append(f'{case}/{r["arm"]}: grade does not identify this product and its current contents')
            if r['launches'] and r['launch_status'] != 'started':
                problems.append(f'{case}/{r["arm"]}: launch status {r["launch_status"]}, so the run reads not run. '
                                f'Its transcript never showed {COMMAND} running')
            if r['launches'] and (r['model'], r['effort']) != (MODEL, EFFORT):
                problems.append(f'{case}/{r["arm"]}: ran {r["model"]} {r["effort"] or "(no --effort)"}, not the fixed {MODEL} {EFFORT}')
            if r['in_scratchpad']:
                problems.append(f'{case}/{r["arm"]}: the product is in a Claude Code scratchpad folder, where CLAUDE.md does not load')
    return problems


HEADER = ('Case', 'Arm', 'Verification run (passed/runs)', 'Extra review calls', 'Decisions changed',
          'Missed regressions', 'Grade', 'Repro to verified', 'Tokens (main + subagents)',
          'Main + subagent tokens by phase', 'Worker tokens by phase', 'Workers matched/unmatched',
          'Review and verification share of run tokens', 'Cost', 'Interruptions', 'Resumes', 'hstack pinned', 'hstack version / digest')


def arm_statistics(rows):
    groups = {}
    for row in rows:
        group = groups.setdefault((row['case'], row['arm']), [])
        if row['session'] is not None:
            group.append(row)
    summaries = []
    for (case, arm), group in groups.items():
        metrics = {name: [] for name in ('review_calls', 'verification_runs', 'session_tokens', 'total_tokens',
                                         'review_tokens', 'verification_tokens', 'repro_to_verified_seconds',
                                         'cost_usd', 'missed_regressions')}
        for row in group:
            session = row['session']
            reviews = sum(session['review_calls']['agent'].values()) + sum(
                a['phase'] == 'review' and a['status'] == 'started' for a in session['seat_attempts'])
            metrics['review_calls'].append(reviews)
            if not session.get('unmeasured_workers'):
                metrics['verification_runs'].append(sum(v['runs'] for v in session['verification'].values()))
            if session['tokens'] is not None:
                metrics['session_tokens'].append(sum(session['tokens'].values()))
                workers = row['workers'] or []
                if not any(w['reason'] for w in workers):
                    totals = phase_totals(session['rows'] + [r for w in workers for r in w['rows']])
                    metrics['total_tokens'].append(sum(totals.values()))
                    for phase in ('review', 'verification'):
                        metrics[f'{phase}_tokens'].append(totals[phase])
            for key in ('cost_usd', 'repro_to_verified_seconds'):
                if session[key] is not None:
                    metrics[key].append(session[key])
            if row['grade'] in ('passed', 'failed') and row['missed_regressions'] is not None:
                metrics['missed_regressions'].append(len(row['missed_regressions']))
        stats = {}
        for key, values in metrics.items():
            stats[key] = {'n': len(values)}
            if len(values) >= MIN_REPETITIONS:
                q1, _, q3 = quantiles(values, n=4, method='inclusive')
                stats[key].update(median=median(values), q1=q1, q3=q3, iqr=q3 - q1)
        summaries.append({'case': case, 'arm': arm, 'runs': len(group), 'metrics': stats})
    return summaries


def table(run_dirs):
    rows = sorted((summarize(d) for d in dict.fromkeys(Path(d).resolve() for d in run_dirs)), key=lambda r: (r['case'], r['arm']))
    sessions = [r['session_id'] for r in rows if r['session_id'] and r['session']]
    if len(sessions) != len(set(sessions)):
        raise ValueError('Each repetition needs an independent session; duplicate session ID in the supplied runs')
    lines = ['| ' + ' | '.join(HEADER) + ' |', '|' + ' --- |' * len(HEADER)]
    for row in rows:
        d = describe(row)
        missed = 'not run' if row['missed_regressions'] is None else ', '.join(row['missed_regressions']) or '0'
        resumes = str(row['resumes']) if row['launches'] else 'not run'
        cells = (row['case'], row['arm'], d['verification'], d['reviews'], row['decisions_changed'], missed, row['grade'],
                 d['time'], d['tokens'], d['session_phases'], d['worker_phases'], d['workers'], d['share'],
                 d['cost'], d['interruptions'], resumes, d['pinned'],
                 f'{row["hstack"].get("version") or "?"} / {(row["hstack"].get("digest") or UNMEASURED)[:12]}')
        lines.append('| ' + ' | '.join(str(c).replace('|', '\\|').replace('\n', ' ') for c in cells) + ' |')
    identity = tool_identity()
    problems = mismatches(rows, identity)
    summaries = arm_statistics(rows)
    lines += ['', f'Arm statistics (at least {MIN_REPETITIONS} observations per metric, inclusive quartiles)', '',
              '| Case / arm | Runs | Metric | n | Median | IQR (Q3 − Q1) |', '| --- | ---: | --- | ---: | ---: | ---: |']
    for group in summaries:
        for key, stats in group['metrics'].items():
            lines.append(f'| {group["case"]} / {group["arm"]} | {group["runs"]} | {key} | {stats["n"]} | '
                         f'{stats.get("median", UNMEASURED)} | {stats.get("iqr", UNMEASURED)} |')
    if problems:
        lines += ['', 'Condition mismatches:', ''] + [f'- {p}' for p in problems]
    return '\n'.join(lines) + '\n', {'schema_version': 1, 'generated_at': now(), 'tool': identity, 'rows': rows,
                                     'arm_statistics': summaries, 'mismatches': problems}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='action', required=True)
    cases = sorted(load_cases())
    p = sub.add_parser('plan', help='print a balanced, shuffled run order without launching sessions')
    p.add_argument('--case', choices=cases, action='append', help='repeat for multiple cases; defaults to all')
    p.add_argument('--comparison', choices=('ab', 'aa', 'both'), default='ab')
    p.add_argument('--repetitions', type=int, default=MIN_REPETITIONS)
    p.add_argument('--seed', type=int, help='replay a previously generated order')
    p = sub.add_parser('prepare', help='copy the product and the hstack version for one run')
    p.add_argument('--case', choices=cases, required=True)
    p.add_argument('--arm', choices=('current', 'candidate', 'control'), required=True)
    p.add_argument('--hstack', help=f'commit or plugin folder; current and its A/A control default to {CURRENT[:7]}')
    p.add_argument('--output', type=Path, required=True, help='new run directory outside the repository')
    p = sub.add_parser('launch', help='start the session in a new Orca terminal')
    p.add_argument('--run', type=Path, required=True)
    p.add_argument('--model', default=MODEL)
    p.add_argument('--effort', default=EFFORT, help='empty to omit --effort')
    p.add_argument('--prompt', help='replace /hstack:hstack <request>; for smoke runs only. '
                                    'A prompt that is not a slash command reads unchecked and never counts')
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
        if args.action == 'plan':
            seed = args.seed if args.seed is not None else random.SystemRandom().getrandbits(32)
            print(json.dumps(plan(list(dict.fromkeys(args.case or cases)), args.comparison, args.repetitions, seed), indent=2))
        elif args.action == 'prepare':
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
