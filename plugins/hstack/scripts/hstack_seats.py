"""hstack seats: which CLI and model each pstack role runs on, and the one way to start a worker.

    seats      print every role's seats as JSON, from the seats file or the defaults
               (--defaults: the defaults alone)
    validate   check the seats file; setup-pstack runs this before it finishes
    preflight  check that the seats of the named roles can start now
    start      check one seat, record the request, then start it as an Orca worker
    close-run  mark a completed run eligible for retention cleanup
    prune      remove completed runs older than the requested number of days
    finish     record a settled worker's finish time, usage and outcome by Dispatch or request

A seat is `<cli> [<model> [<effort>]]` with cli `claude`, `codex` or `agy`.
agy takes a Google model id that carries its own effort and nothing else.

`start` is the only place that calls `orca orchestration worker-start`. It runs
the preflight first and calls nothing when a check fails, and it writes the
request id to the run record before the call, so a lost response can be
looked up with `orca orchestration request-show` instead of starting a second
worker. The entry reads `starting` until Orca answers. A start that ended
without an answer is `unknown`, and so is one still `starting` after its
deadline or after its process ended, so no answer will come. While a
seat's start is unknown, `start` sends that seat no new request: it asks Orca
about the earlier one, records what Orca kept, and refuses. A start still
waiting for its answer does not stop another start of its seat.

Exit codes: 0 done, 1 the worker did not start, 2 refused before starting,
3 the start's outcome is unknown. The last line `start` prints to stdout says
the same for a reader that lost the exit code to a pipe:
`HSTACK_START status=<started|failed|refused|unknown> exit=<code> request=<id|none>`.
"""
import argparse
import contextlib
import datetime
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
import uuid
from pathlib import Path

CLIS = {'claude': 'claude', 'codex': 'codex', 'agy': 'antigravity'}
EFFORTS = ('low', 'medium', 'high', 'xhigh')
SINGLE = ('feature, refactoring', 'bug-fix', 'perf-issue', 'hillclimb',
          'judgment and prose', 'swarm workers', 'agy fallback')
PANELS = ('arena runners', 'arena cross-judge pool', 'interrogate reviewers')
ROLES = SINGLE[:-2] + PANELS[:2] + ('swarm workers',) + PANELS[2:] + ('agy fallback',)
FIXED_DEFAULTS = {
    'arena runners': 'claude claude-fable-5-2 high, codex, agy gemini-4-neon-xhigh',
    'arena cross-judge pool': 'codex, agy gemini-4-neon-xhigh, claude claude-opus-5-5 high',
    'interrogate reviewers': 'claude claude-fable-5-2 high, codex, agy gemini-4-neon-xhigh',
    'agy fallback': 'agy gemini-4-hydrogen-xhigh',
}
JUDGE_POOL = 'arena cross-judge pool'
CROSS_REVIEWS = ('implementation', 'design')


def default_role(role, host):
    if role in FIXED_DEFAULTS:
        seats, problems = parse_role(role, FIXED_DEFAULTS[role])
        if problems:
            raise ValueError('; '.join(problems))
    else:
        # An internal inheritance request is not a user-written bare Claude seat.
        seats = [{'cli': host, 'model': None, 'effort': None}]
    return {'seats': seats, 'source': 'default'}


def excluded_vendors(args):
    if args.purpose in CROSS_REVIEWS:
        if not args.author:
            raise ValueError('cross-review requires all contributing vendors via --author')
        return set(args.author)
    if args.author:
        raise ValueError('--author requires --purpose implementation or design')
    # Older invocations used the coordinator as the author.
    return set() if args.purpose == 'judge' else {args.host}


def check_review_args(args, roles):
    if args.purpose == 'judge' and roles != {JUDGE_POOL}:
        raise ValueError('judge requires the arena cross-judge pool')
    if args.purpose in CROSS_REVIEWS and not roles <= {JUDGE_POOL, 'interrogate reviewers'}:
        raise ValueError('select cross-judge pool or interrogate reviewers for a cross-review')
    excluded_vendors(args)


# Panel worktree names must not say which seat works there: an arena judge reads them,
# and the run record is the one place that maps a letter to a seat.
NAMED_ROLES = ('arena runners', 'interrogate reviewers')
# A panel compares seats, so it needs two to start.
PANEL_RUNNERS = ('arena runners', 'interrogate reviewers')
# A panel seat works in its own worktree, named with path: so start can check that no
# other seat uses it. An arm of swarm's model race (start --race) takes an arena runners
# seat but is not a panel seat: read-only arms start on current, the others on new-child.
PANEL_WORKTREES = ('path',)
RACE_WORKTREES = ('path', 'current', 'new-child')
# Match complete model/vendor tokens. These two compound project terms have a
# separate meaning and are allowed even when used as the worktree slug.
VENDOR_WORDS = re.compile(
    r'(?<![a-z])(?:claude|codex|agy|gemini|gpt|openai|anthropic|google(?![-_]sso(?![a-z]))'
    r'|opus|fable|sonnet|haiku|neon|argon|hydrogen|flash(?![-_]messages(?![a-z])))(?![a-z])', re.I)
REPORT_RULES = ('command(orca orchestration send)', 'command(orca orchestration check)')
# start's exit codes, as the last line of its output names them.
STATUSES = {0: 'started', 1: 'failed', 2: 'refused', 3: 'unknown'}
# Time a start may take after its call returns: one request-show and the record write.
ANSWER_SECONDS = 120
# Orca's own reading of a start (isLiveWorkerStart): a worker that is ready, or starting
# while Orca waits for its agent to type the task in, is live. Starting it again makes two.
LIVE_STATES = ('ready', 'starting')


def home():
    return Path(os.environ.get('HOME') or Path.home())


def seats_file():
    return home() / '.config/hstack/seats.md'


def state_dir():
    return home() / '.local/state/hm2/hstack/runs'


def parse_seat(text):
    """A seat dict, or a string naming what is wrong with it."""
    tokens = text.split()
    if not tokens or tokens[0] not in CLIS:
        return f'"{text}": starts with one of {", ".join(CLIS)}'
    cli, rest = tokens[0], tokens[1:]
    if cli == 'agy':
        if len(rest) != 1:
            return f'"{text}": agy takes exactly one model id, which carries its effort'
        model = rest[0]
        if not model.startswith('gemini-') or 'orchestrator' in model:
            return f'"{text}": agy seats take a gemini-* id without "orchestrator"'
        return {'cli': cli, 'model': model, 'effort': None}
    if len(rest) > 2:
        return f'"{text}": at most a model and an effort'
    model = rest[0] if rest else None
    effort = rest[1] if len(rest) > 1 else None
    if cli == 'codex' and model in ('auto', 'inherit-parent'):
        return f'"{text}": omit the model to use the default instead of {model}'
    if model in EFFORTS:
        return f'"{text}": an effort needs a model before it'
    if effort is not None and effort not in EFFORTS:
        return f'"{text}": effort is one of {", ".join(EFFORTS)}'
    if cli == 'claude' and not (model or '').startswith('claude-'):
        return f'"{text}": a claude seat takes a claude-* model id'
    return {'cli': cli, 'model': model, 'effort': effort}


def parse_role(role, value):
    seats, problems = [], []
    for part in value.split(','):
        seat = parse_seat(part.strip())
        (problems if isinstance(seat, str) else seats).append(seat)
    problems = [f'{role}: {problem}' for problem in problems]
    if role in SINGLE and len(seats) + len(problems) != 1:
        problems.append(f'{role}: takes one seat')
    if role in PANEL_RUNNERS and len(seats) + len(problems) < 2:
        problems.append(f'{role}: takes at least two seats')
    if role == 'agy fallback' and any(seat['cli'] != 'agy' for seat in seats):
        problems.append(f'{role}: takes an agy seat')
    return seats, problems


def read_seats(path=None, selected=None, host='claude'):
    """Return ({role: {'seats': [...], 'source': ...}}, problems)."""
    named = path is not None
    path = Path(path) if named else seats_file()
    lines = {}
    problems = []
    text = ''
    if path.exists() or path.is_symlink() or named:
        # Only the default file may be absent: a named one that is missing is a typo.
        try:
            text = path.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError) as error:
            problems.append(f'{path}: cannot be read: {error}')
    if text:
        for number, line in enumerate(text.splitlines(), 1):
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            role, colon, value = line.partition(':')
            role = role.strip()
            if selected is not None and role not in selected:
                continue
            if not colon or role not in ROLES:
                problems.append(f'{path.name}:{number}: unknown role "{role}"')
            elif role in lines:
                problems.append(f'{path.name}:{number}: {role} is listed twice')
            else:
                lines[role] = value.strip()
    roles = {}
    for role in ROLES:
        if selected is not None and role not in selected:
            continue
        if role not in lines:
            roles[role] = default_role(role, host)
            continue
        seats, found = parse_role(role, lines[role])
        problems += found
        roles[role] = {'seats': seats, 'source': 'file'}
    return roles, problems


def run(*command, timeout=60, env=None):
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout, env=env)


def agy_models():
    """Model ids `agy models` lists, or None when it cannot be asked."""
    try:
        result = run('agy', 'models')
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return {line.split()[0] for line in result.stdout.splitlines()
            if line.strip() and not line.startswith('Fetching')}


def agy_rules():
    path = home() / '.gemini/antigravity-cli/settings.json'
    try:
        return json.loads(path.read_text(encoding='utf-8')).get('permissions', {}).get('allow', [])
    except (OSError, ValueError, AttributeError):
        return []


def orca_agents():
    """Agent ids this machine's Orca can start, or None when it cannot be asked."""
    try:
        listed = json.loads(run('orca', 'agent', 'installed', '--environment', 'local',
                                '--json').stdout)
        return {agent['id'] for agent in listed['result']['agents']}
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        return None


def covered(path, rules):
    """Whether a read_file rule opens path without asking."""
    target = Path(path).resolve()
    for rule in rules:
        found = re.fullmatch(r'read_file\((.+)\)', rule)
        if found:
            if found.group(1) == '*':
                return True
            folder = Path(found.group(1)).resolve()
            if target == folder or folder in target.parents:
                return True
    return False


def preflight(seats, reads=(), *, panel_quorum=False, excluded=('claude',)):
    """Everything that stops these seats from starting now, as sentences."""
    problems = []
    try:
        status = json.loads(run('orca', 'status', '--environment', 'local', '--json').stdout)
        runtime = status['result']['runtime']
        if not (status.get('ok') and runtime.get('reachable') and runtime.get('state') == 'ready'):
            problems.append(f'Orca runtime is not ready: {json.dumps(runtime)[:300]}')
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        problems.append(f'cannot reach Orca with `orca status --json`: {error}')
    if not os.environ.get('ORCA_TERMINAL_HANDLE'):
        problems.append('this session is not in an Orca terminal (no ORCA_TERMINAL_HANDLE), '
                        'so Orca has no one to wake with the workers\' reports')
    models = None
    agents = orca_agents() if seats else set()
    if agents is None:
        problems.append('`orca agent installed` failed, so the seats cannot be checked')
        agents = set(CLIS.values())
    rules = agy_rules() if any(seat['cli'] == 'agy' for seat in seats) else []
    checked = {}
    for seat in seats:
        cli = seat['cli']
        issues = []
        if seat.get('contributor'):
            issues.append(f'{cli} contributed to the reviewed change')
        elif shutil.which(cli) is None:
            issues.append(f'{cli} is not installed on this computer')
        elif CLIS[cli] not in agents:
            issues.append(f'Orca cannot start the {CLIS[cli]} agent here; enable it in Orca settings')
        elif cli == 'agy':
            if models is None:
                models = agy_models()
            if models is None:
                issues.append('`agy models` failed, so the agy model cannot be checked')
            elif seat['model'] not in models:
                allowed = sorted(m for m in models if m.startswith('gemini-') and 'orchestrator' not in m)
                issues.append(f'agy does not offer {seat["model"]}; it offers {", ".join(allowed)}')
            for rule in REPORT_RULES:
                if rule not in rules:
                    issues.append(f'agy cannot report without asking: add "{rule}" to permissions.allow')
            for path in reads:
                if not covered(path, rules):
                    issues.append(f'agy would ask before reading {path}: add a read_file rule for its folder')
        checked.setdefault(seat.get('role'), []).append((seat, issues))

    for role, results in checked.items():
        available = [s['cli'] for s, issues in results if not issues]
        proceed = panel_quorum and role in PANEL_RUNNERS and len(available) >= 2
        if proceed and not any(cli not in excluded for cli in available):
            problems.append(f'{role}: no independent seat available')
        for seat, issues in results:
            for issue in issues:
                message = f'{role} seat {seat["index"]}: {issue}' if role else issue
                if proceed:
                    print(f'dropout: {message}', file=sys.stderr)
                else:
                    problems.append(message)
    return list(dict.fromkeys(problems))


@contextlib.contextmanager
def locked(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(path.suffix + '.lock'), 'w') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def write_record(path, record):
    """Replace the record atomically while the caller holds its lock."""
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.record-')
    with os.fdopen(fd, 'w', encoding='utf-8') as handle:
        json.dump(record, handle, indent=2, ensure_ascii=False)
        handle.write('\n')
    os.replace(temporary, path)


def update_record(path, change, *, native=False):
    with locked(path):
        record = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {
            'created': now(), 'base_commit': base_commit(Path.cwd() if native else coordinator_root()),
            'run_id': None, 'seats': []}
        change(record)
        write_record(path, record)
        return record


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')


def git_env():
    """The environment for a Git command run with -C: a coordinator in a Git hook can
    have GIT_DIR set, which overrides -C."""
    return {key: value for key, value in os.environ.items()
            if key not in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR', 'GIT_INDEX_FILE')}


def base_commit(directory, ref='HEAD'):
    try:
        result = run('git', '-C', str(directory), 'rev-parse', '--verify', ref, env=git_env())
        return result.stdout.strip() if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def worktree_path(selector):
    if not isinstance(selector, str) or not selector.startswith('path:'):
        return None
    if selector == 'path:':
        raise ValueError('path: needs a worktree directory')
    return Path(selector[5:]).expanduser().resolve()


def existing_worktree_path(selector):
    """Resolve an existing Orca selection once, then start on that exact path."""
    try:
        result = run('orca', 'worktree', 'show', '--environment', 'local', '--worktree', selector, '--json')
        reply = json.loads(result.stdout)
        if result.returncode or not reply['ok']:
            raise ValueError('Orca could not identify a unique worktree')
        folder = reply['result']['worktree']['path']
        if not isinstance(folder, str) or not os.path.isabs(folder):
            raise ValueError('Orca did not return an absolute worktree path')
        return Path(folder).resolve()
    except (OSError, KeyError, TypeError, ValueError, subprocess.TimeoutExpired) as error:
        raise ValueError(f'cannot resolve worktree {selector}: {error}') from error


def worktree_root(path):
    """The top of the Git worktree that holds path, or path itself outside Git."""
    try:
        result = run('git', '-C', str(path), 'rev-parse', '--show-toplevel', env=git_env())
    except (OSError, subprocess.TimeoutExpired):
        return path
    top = result.stdout.strip()
    return Path(top).resolve() if result.returncode == 0 and top else path


def same_folder(one, other):
    # samefile also catches case aliases on a case-insensitive filesystem.
    try:
        return one == other or (one.exists() and other.exists() and one.samefile(other))
    except OSError:
        return False


def panel_seat(role, race):
    """Whether a start with this role is a panel seat, not an arm of swarm's model race."""
    return role in PANEL_RUNNERS and not race


def coordinator_root():
    """worker-start's current selector belongs to the terminal, even after a shell cd."""
    try:
        result = run('orca', 'terminal', 'show', '--environment', 'local', '--terminal',
                     os.environ['ORCA_TERMINAL_HANDLE'], '--json')
        reply = json.loads(result.stdout)
        if result.returncode or not reply['ok']:
            raise ValueError('Orca could not identify the coordinator terminal')
        folder = reply['result']['terminal']['worktreePath']
        if not isinstance(folder, str) or not os.path.isabs(folder):
            raise ValueError('Orca did not return an absolute worktree path')
        return worktree_root(Path(folder).resolve())
    except (KeyError, TypeError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        raise ValueError(f'cannot resolve the coordinator worktree: {error}') from error


def shared_worktree(data, role, index, race, root, unit=None):
    """An earlier seat in the worktree at root, when either of the two
    is a panel seat. A seat is its role, its index and whether it is a race arm, and keeps
    its worktree across retries and fallback of the same logical unit. Race arms and seats outside a panel may share."""
    for seen in data['seats']:
        # Before the race flag, an arena runner could be either a panel seat or a race arm.
        seen_role = seen.get('role')
        seen_race = seen.get('race', None if seen_role == 'arena runners' else False)
        if not (panel_seat(role, race) or panel_seat(seen_role, seen_race)):
            continue
        same_unit = (unit == seen.get('work_unit_id') if seen.get('explicit_unit') else unit is None)
        if same_unit and (seen_role, seen.get('index'), seen_race) == (role, index, race):
            continue
        previous = seen.get('worktree_root')
        if not previous:
            path = worktree_path(seen.get('worktree'))
            if path is not None:
                previous = worktree_root(path)
            elif seen.get('worktree') and seen.get('status') != 'failed':
                # Older records kept only the selector. The commit cannot identify a worktree.
                kept = kept_answer(seen) if seen.get('request_id') else None
                previous = kept.get('worktree_root') if isinstance(kept, dict) else None
                if not previous:
                    raise ValueError(f'cannot confirm the worktree for {seen.get("worktree")}; '
                                     'check the earlier worker before starting a panel in this record')
        if previous and same_folder(Path(previous), root):
            return seen
    return None


def answered_folder(receipt):
    """The worker's folder that Orca's answer names, as `<repo>::<path>` or a path, or None."""
    workspace = find(receipt, 'workspace')
    if not isinstance(workspace, str):
        effects = find(receipt, 'effects')
        if isinstance(effects, list):
            workspace = next((effect['id'] for effect in effects
                              if isinstance(effect, dict) and effect.get('kind') == 'worktree'
                              and isinstance(effect.get('id'), str)), None)
    if not isinstance(workspace, str):
        return None
    folder = workspace.rpartition('::')[2]
    return Path(folder) if folder.startswith('/') else None


def find(data, *keys):
    """The first value under any of keys, anywhere in a nested receipt."""
    if isinstance(data, dict):
        for key in keys:
            if data.get(key) is not None:
                return data[key]
        values = data.values()
    elif isinstance(data, list):
        values = data
    else:
        return None
    for value in values:
        found = find(value, *keys)
        if found is not None:
            return found
    return None


def kickoff(seat, instructions, body):
    """The worker's spec. agy reads nothing outside its workspace without asking, so it gets the text."""
    if not instructions:
        return body
    if seat['cli'] == 'agy':
        text = Path(instructions).read_text(encoding='utf-8').strip()
        return f'{text}\n\n---\n\n{body}'
    return f'Read {Path(instructions).resolve()} before anything else.\n\n{body}'


def pick_seat(roles, args):
    """(index in the role, seat) to start, or a sentence saying why there is none.

    A fallback keeps the index of the seat it replaces.
    """
    seats = roles[args.role]['seats']
    index = args.index
    if index is None and args.fallback:
        # Only an agy seat falls back; with more than one, say which.
        agy = [number for number, seat in enumerate(seats) if seat['cli'] == 'agy']
        if len(agy) != 1:
            return f'{args.role} has {len(agy)} agy seats; give --index for the one that stopped'
        index = agy[0]
    if index is None:
        index = 0
        if args.role == JUDGE_POOL:
            excluded = excluded_vendors(args)
            index = next((i for i, seat in enumerate(seats) if seat['cli'] not in excluded), 0)
    if not 0 <= index < len(seats):
        return f'{args.role} has {len(seats)} seats; there is no seat {index}'
    reviewing = args.role == JUDGE_POOL or args.purpose in CROSS_REVIEWS
    if reviewing and seats[index]['cli'] in excluded_vendors(args):
        return f'{args.role} seat {index} is ineligible for this review'
    if args.fallback:
        if seats[index]['cli'] != 'agy':
            return f'seat {index} of {args.role} is not an agy seat, so it has no fallback'
        return index, roles['agy fallback']['seats'][0]
    return index, seats[index]


def checked_arguments(args):
    """What is wrong with the arguments for a new worker, before anything is written.

    None of these name the seat, so recovering an earlier start does not wait for them.
    """
    problems = []
    if args.timeout_ms is not None and args.timeout_ms <= 0:
        problems.append('--timeout-ms must be a positive number of milliseconds')
    for flag, value in (('--spec-file', args.spec_file), ('--instructions', args.instructions)):
        if value:
            try:
                Path(value).read_text(encoding='utf-8')
            except (OSError, UnicodeDecodeError) as error:
                problems.append(f'{flag} {value} cannot be read: {error}')
    if bool(args.task) != bool(args.retry_of):
        problems.append('--task and --retry-of go together: a retry continues the failed Task')
    if args.fallback and not args.task:
        problems.append('--fallback is another attempt at the failed Task; give --task and --retry-of')
    if args.task and (args.spec_file or args.instructions):
        problems.append('a retry reuses its Task\'s spec; leave out --spec-file and --instructions')
    if not args.task and not args.spec_file:
        problems.append('a new worker needs --spec-file')
    if args.race and args.role != 'arena runners':
        problems.append('--race starts an arm of swarm\'s model race, which takes arena runners seats')
    kinds = RACE_WORKTREES if args.race else PANEL_WORKTREES if args.role in PANEL_RUNNERS else ()
    kind = 'path' if args.worktree.startswith('path:') else args.worktree
    if kinds and (kind not in kinds or args.worktree == 'path'):
        allowed = ' or '.join('path:<its own worktree>' if kind == 'path' else kind for kind in kinds)
        hint = ('; an arm of swarm\'s model race adds --race'
                if args.role == 'arena runners' and not args.race else '')
        problems.append(f'{args.role} takes --worktree {allowed}, not {args.worktree}{hint}')
    if args.role in NAMED_ROLES:
        # The judge reads candidates by path, so no name on the way may say who wrote one.
        kind, _, selector = args.worktree.partition(':')
        if kind == 'path':
            # The folders above the worktree belong to the project, not the candidate.
            selector = Path(selector).name
        for label in (args.name, args.display_name, selector):
            if label and VENDOR_WORDS.search(label):
                problems.append(f'"{label}" says which seat works there; '
                                'name it like candidate-a or adversary-a')
    return problems


def strings(data, keys):
    """Every string under any of keys, anywhere in a nested receipt."""
    if isinstance(data, dict):
        for key, value in data.items():
            if key in keys and isinstance(value, str):
                yield value
            yield from strings(value, keys)
    elif isinstance(data, list):
        for value in data:
            yield from strings(value, keys)


def outcome(returncode, receipt):
    """started, failed (Orca says nothing ran) or unknown."""
    if not isinstance(receipt, dict):
        return 'unknown'
    # Every value, not the first: a timed-out request says so in its recovery
    # advice, after an ordinary error code.
    states = set(strings(receipt, {'disposition', 'state', 'outcome', 'status', 'code'}))
    if 'outcome_unknown' in states:
        return 'unknown'
    # A live worker has started, even if a later step such as --keep-open failed
    # and made the command exit 1. Only the worker's own state counts, not a
    # nested step's.
    result = receipt.get('result')
    state = result.get('state') if isinstance(result, dict) else receipt.get('state')
    if (returncode == 0 and receipt.get('ok', True)) or state in LIVE_STATES:
        return 'started'
    # Refused before acting, such as a bad argument, or a start Orca saw fail.
    if receipt.get('error') or 'failed' in states:
        return 'failed'
    return 'unknown'


def answer_fields(status, receipt, entry):
    """Read the same placement and IDs from a direct or recovered start receipt."""
    fields = {'status': status, 'answered': now(),
              'run_id': find(receipt, 'runId', 'run_id') or entry.get('run_id'),
              'task_id': find(receipt, 'taskId', 'task_id') or entry.get('task_id'),
              'dispatch_id': find(receipt, 'dispatchId', 'dispatch_id'),
              'worker': find(receipt, 'terminal'),
              'stage': find(receipt, 'failedStage', 'stage') if status != 'started' else None}
    if status == 'started' and not entry.get('worktree_root'):
        folder = answered_folder(receipt)
        if folder:
            fields['worktree_root'] = str(worktree_root(folder))
        if 'worktree_head' not in entry:
            # Setup and the worker can commit before even a direct start response arrives.
            oid = entry.get('requested_base_oid')
            fields['worktree_head'] = base_commit(folder, f'{oid}^{{commit}}') if folder and oid else None
    return fields


def known_ids(fields):
    """The ids an answer names, which a record keeps even when the outcome stays unknown."""
    return {key: fields[key] for key in ('run_id', 'task_id', 'dispatch_id', 'worker')
            if fields.get(key)}


def unconfirmed(entry):
    """Whether a start's outcome is unknown: it ended without an answer, or it is still
    starting after its process ended or its deadline passed, so no answer will come."""
    status = entry.get('status')
    if status != 'starting':
        return status == 'unknown'
    try:
        overdue = datetime.datetime.fromisoformat(entry['deadline']) <= \
            datetime.datetime.now(datetime.timezone.utc)
    except (KeyError, TypeError, ValueError):
        return True
    return overdue or gone(entry.get('pid'))


def gone(pid):
    """Whether no process has this id, so the start it ran can no longer write its answer.

    A reused id only looks alive, which leaves the deadline to decide.
    """
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:  # alive, but another user's
        return False
    return False


def mark_unknown(record, request, error):
    """Record that a start ended without a written answer, if nothing else did."""
    def ended(data):
        for seen in data['seats']:
            if seen.get('request_id') == request and seen.get('status') == 'starting':
                seen.update(status='unknown', ended=now(),
                            error=(str(error) or type(error).__name__)[-2000:])
    # The record may be what failed; the deadline still marks the start unknown then.
    with contextlib.suppress(Exception):
        update_record(record, ended)


def kept_answer(entry):
    """What Orca kept for an earlier start, as record fields, or a sentence saying why it cannot tell.

    request-show only reads, so it is safe after any lost response. A replay with
    --retry-request is not: Orca runs it as a new start when the receipt is gone, and
    an absent receipt does not prove that nothing started.
    """
    try:
        answer = run('orca', 'orchestration', 'request-show', '--request', entry['request_id'],
                     '--environment', 'local', '--json', timeout=30)
        shown = json.loads(answer.stdout).get('result')
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired) as error:
        return f'Orca could not be asked: {error}'
    if not isinstance(shown, dict):
        return f'Orca gave no answer: {(answer.stdout or answer.stderr).strip()[-300:]}'
    state, receipt, method = shown.get('state'), shown.get('receipt'), shown.get('method')
    if method not in (None, 'orchestration.workerStart'):
        return 'Orca kept no worker-start receipt for it'
    if state == 'pending' and isinstance(receipt, dict):
        # Still running or cut off. Its receipt may already name the Dispatch Orca
        # accepted (receipt.accepted.dispatchId), which the record keeps.
        return {**answer_fields('unknown', receipt, entry),
                'reason': 'Orca reports the request pending'}
    if state != 'completed':
        return f'Orca reports the request {state}'
    if not isinstance(receipt, dict):
        return 'Orca kept no worker-start receipt for it'
    # Read the receipt as the start's own answer would have been read.
    live = receipt.get('state') in LIVE_STATES
    status = outcome(0 if live else 1, {'ok': live, 'result': receipt})
    return {**answer_fields(status, receipt, entry),
            'recovered': 'request-show'}


def start_line(code, request):
    """The last line of start's output, which a pipe that hides the exit code keeps."""
    return f'HSTACK_START status={STATUSES[code]} exit={code} request={request or "none"}'


def start(args):
    # Once the start may have reached Orca, no failure can mean it did not start.
    attempt = {'request': None, 'sent': False}
    try:
        code = start_checked(args, attempt)
    except Exception:  # every failure still ends with the status line
        traceback.print_exc()
        code = 3 if attempt['sent'] else 2
    try:
        print(start_line(code, attempt['request']), flush=True)
    except (OSError, ValueError):
        if attempt['sent']:
            code = 3
    return code


def identify(data, entry, unit, executor, host):
    """Assign local identities before dispatch. Orca's IDs remain provider-owned."""
    if unit is not None and not unit.strip():
        raise ValueError('--unit cannot be empty')
    workflow = data.setdefault('workflow_id', str(uuid.uuid4()))
    entry.update(workflow_id=workflow, work_unit_id=unit or entry['request_id'],
                 attempt_id=str(uuid.uuid4()), explicit_unit=unit is not None, executor=executor, host=host,
                 vendor=entry['seat']['cli'])


def blocked_unit(data, unit):
    if not unit:
        return []
    return [seat for seat in data.get('seats', []) if seat.get('work_unit_id') == unit
            and seat.get('status') in ('starting', 'unknown', 'started')
            and not seat.get('finished')]


def native_seat(seat, role, host):
    return role in SINGLE and role != 'agy fallback' and seat['cli'] == host


def verify_checkout(root, commit):
    if not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', commit):
        raise ValueError('verification needs a full commit ID')
    coordinator = worktree_root(Path.cwd())
    if same_folder(root, coordinator) or coordinator in root.parents or root in coordinator.parents:
        raise ValueError('verification needs a separate checkout')
    if base_commit(root) != commit:
        raise ValueError('verification checkout is not at the requested commit')
    # status can hide tracked edits. With -v, lowercase means assume-unchanged
    # and S (or s when both flags are set) means skip-worktree.
    tags = subprocess.run(['git', '-C', str(root), 'ls-files', '-v', '-z'],
                          capture_output=True, timeout=60, env=git_env())
    if tags.returncode or any(row[:1] == b'S' or row[:1].islower()
                              for row in tags.stdout.split(b'\0')):
        raise ValueError('verification needs an inspectable index without assume-unchanged or skip-worktree')
    result = run('git', '-C', str(root), 'status', '--porcelain', '--untracked-files=all',
                 '--ignore-submodules=none', env=git_env())
    if result.returncode or result.stdout:
        raise ValueError('verification needs a clean checkout')


def native_options(parser):
    for field in ('model', 'effort'):
        parser.add_argument(f'--native-{field}', action='store_true',
                            help=f'the current spawn tool can honor the requested {field}')


def native_selection(args, seat, source):
    missing = [field for field in ('model', 'effort')
               if seat[field] is not None and not getattr(args, 'native_' + field)]
    if missing:
        raise ValueError(f"native worker cannot honor explicit {', '.join(missing)}; "
                         "remove the role line to inherit or approve a supported external route")
    return {'source': source, 'seat': seat,
            'selection': 'inherit' if source == 'default' else 'explicit'}


def route(args):
    """Choose an executor from capabilities confirmed by the calling session."""
    if args.verify_commit is not None and (not args.isolated or not args.role):
        return refuse(['commit verification requires an isolated checkout and a role'])
    if args.role is None:
        if args.required or args.index or args.parallel:
            return refuse(['give a role for a required or parallel delegation'])
        print(json.dumps({'executor': 'direct', 'host': args.host, 'parallel': False}))
        return 0
    roles, problems = read_seats(args.seats, {args.role}, args.host)
    if problems:
        return refuse(problems)
    seats = roles[args.role]['seats']
    if not 0 <= args.index < len(seats):
        return refuse([f'{args.role}: unknown seat {args.index}'])
    seat = seats[args.index]
    selection = {'seat': seat, 'source': roles[args.role]['source']}
    if not native_seat(seat, args.role, args.host):
        # No Orca probing here. Actual readiness and independence belong to preflight.
        executor = 'orca'
    elif args.native_available:
        try:
            selection = native_selection(args, seat, roles[args.role]['source'])
        except ValueError as error:
            return refuse([str(error)])
        executor = 'native'
    elif args.required or roles[args.role]['source'] == 'file':
        return refuse(['required or explicitly selected native agent unavailable'])
    else:
        executor = 'direct'
    parallel = args.parallel and executor != 'direct' and (args.read_only or args.isolated)
    print(json.dumps({'executor': executor, 'host': args.host, 'parallel': parallel, **selection}))
    return 0


def observation_key(host, field, value):
    """Claude may append its context window to the same resolved model ID."""
    if host == 'claude' and field == 'model':
        return value.removesuffix('[1m]')
    return value


def record_observations(entry, args):
    """Only add evidence. A host may report the model and effort at different times."""
    values = {'model': args.observed_model, 'effort': args.observed_effort}
    supplied = {k: v for k, v in values.items() if v is not None}
    if not supplied and args.observed_from is None:
        return
    if not args.worker or not supplied or not (args.observed_from or '').strip():
        raise ValueError('observations need a worker, a value and --observed-from')
    observed = entry.setdefault('observed', {})
    for field, value in supplied.items():
        key = observation_key(entry['host'], field, value)
        if not key.strip():
            raise ValueError(f'empty observed {field}')
        if entry['host'] == 'claude' and field == 'model' and key in ('opus', 'sonnet', 'haiku', 'fable'):
            raise ValueError('a Claude family alias cannot verify the observed model ID')
        if field in observed:
            if observation_key(entry['host'], field, observed[field]['value']) != key:
                raise ValueError(f'conflicting observed {field}; kept original evidence')
        requested = entry['seat'].get(field)
        comparison = 'UNVERIFIED'
        if requested is not None:
            comparison = 'MATCH' if key == observation_key(entry['host'], field, requested) else 'MISMATCH'
        # Recheck older comparisons on replay without replacing the first evidence.
        evidence = observed.setdefault(field, {'value': value, 'from': args.observed_from})
        evidence['comparison'] = comparison


def native_mismatch(entry):
    return entry.get('executor') == 'native' and any(
        field.get('comparison') == 'MISMATCH' for field in entry.get('observed', {}).values())


def invalidate_acceptance(data, entry):
    """Keep the worker settled, but require a new decision about its contribution."""
    if not native_mismatch(entry) or not entry.get('outcome', {}).get('accepted'):
        return
    entry['invalidated_outcome'] = entry['outcome']
    entry['outcome'] = {'accepted': None, 'rejected': None,
                        'reason': 'explicit seat mismatch requires reassessment'}
    if data.get('completed'):
        data['invalidated_completion'] = data.pop('completed')


def closed_to_starts(data):
    # Reassessing an already closed run never permits additional worker launches.
    return bool(data.get('completed') or data.get('invalidated_completion'))


def native_request(args):
    """Persist an intent before calling the host tool. Confirm the observed response separately."""
    record = args.record.resolve()
    try:
        if args.command == 'native-confirm':
            if not record.is_file():
                raise ValueError('no native record')
            def confirm(data):
                entry = find_attempt(data, args.attempt)
                if entry.get('executor') != 'native' or entry['host'] != args.host:
                    raise ValueError('confirm on the originating native host')
                if args.worker is not None and not args.worker.strip():
                    raise ValueError('empty native worker id')
                status = 'started' if args.worker else 'failed'
                if entry['status'] != 'unknown':
                    if (entry['status'], entry.get('worker')) != (status, args.worker):
                        raise ValueError('conflicting native result')
                    record_observations(entry, args)
                    invalidate_acceptance(data, entry)
                    return
                if args.worker and any(s.get('executor') == 'native' and s.get('worker') == args.worker
                                       and s['host'] == args.host for s in data['seats']):
                    raise ValueError('this native worker already belongs to an attempt')
                entry.update(status=status, worker=args.worker, confirmed=now())
                record_observations(entry, args)
            saved = update_record(record, confirm, native=True)
            observed = find_attempt(saved, args.attempt).get('observed', {})
            for field, result in observed.items():
                if result['comparison'] == 'MISMATCH':
                    print(f"explicit {field} mismatch: observed {result['value']}", file=sys.stderr)
            return 0

        roles, problems = read_seats(args.seats, {args.role}, args.host)
        if problems:
            return refuse(problems)
        seat = roles[args.role]['seats'][0]
        if not native_seat(seat, args.role, args.host):
            raise ValueError('external seats require Orca')
        selection = native_selection(args, seat, roles[args.role]['source'])
        path = args.path.resolve(strict=True)
        if not path.is_dir():
            raise ValueError('a checkout directory is required')
        root = worktree_root(path)
        entry = dict(role=args.role, index=0, **selection, status='unknown', request_id=str(uuid.uuid4()),
                     requested=now(), worktree=f'path:{path}', worktree_root=str(root),
                     worktree_head=base_commit(root), read_only=args.read_only)

        def reserve(data):
            if closed_to_starts(data):
                raise ValueError('record is closed')
            if blocked_unit(data, args.unit):
                raise ValueError(f'{args.unit} already has an unsettled attempt')
            if any(s.get('executor') != 'native' and unconfirmed(s) and
                   (not data.get('run_id') or not s.get('work_unit_id')) for s in data['seats']):
                raise ValueError('recover the previous Orca start first')
            if shared_worktree(data, args.role, 0, False, root):
                raise ValueError('a panel already owns this checkout')
            if args.verify_commit is not None:
                verify_checkout(root, args.verify_commit)
                entry['verify_commit'] = args.verify_commit
                entry['worktree_head'] = args.verify_commit
            check_native_overlap(data, root, args.read_only and args.verify_commit is None)
            identify(data, entry, args.unit, 'native', args.host)
            data['seats'].append(entry)
        update_record(record, reserve, native=True)
        print(json.dumps(entry, ensure_ascii=False))
        return 0
    except (ValueError, TypeError, KeyError, OSError, RuntimeError) as error:
        if args.command == 'native-confirm':
            print(f'cannot confirm native attempt: {error}', file=sys.stderr)
            return 2
        return refuse([str(error)])


def check_native_overlap(data, root, read_only=False, *, orca=False):
    for prior in data['seats']:
        if prior.get('status') not in ('starting', 'unknown', 'started') or prior.get('finished'):
            continue
        if orca and prior.get('executor') != 'native' and not (
                prior.get('explicit_unit') and unconfirmed(prior)):
            continue
        if read_only and prior.get('read_only') and not prior.get('verify_commit'):
            continue
        previous = prior.get('worktree_root')
        if previous and root and not same_folder(Path(previous), root):
            old_root = Path(previous).resolve()
            if not (old_root in root.parents or root in old_root.parents):
                continue
        raise ValueError('an unsettled write may share this checkout')


def find_attempt(data, attempt):
    entries = [entry for entry in data['seats'] if entry.get('attempt_id') == attempt]
    if len(entries) != 1:
        raise ValueError('expected a unique attempt id')
    return entries[0]


def start_checked(args, attempt):
    if args.unit and not args.record:
        return refuse(['--unit requires a stable --record path'])
    if args.unit and args.record:
        path = Path(args.record).resolve()
        current = peek(path)
        if args.run and current.get('run_id') and current['run_id'] != args.run:
            return refuse(['record belongs to a different Run'])
        pending = blocked_unit(current, args.unit)
        if pending:
            return recover_unit(path, pending, attempt)
    selected = {args.role}
    if args.fallback:
        selected.add('agy fallback')
    roles, problems = read_seats(args.seats, selected, args.host)
    if args.role not in roles:
        problems.append(f'unknown role "{args.role}"')
    if problems:
        return refuse(problems)
    picked = pick_seat(roles, args)
    if isinstance(picked, str):
        return refuse([picked])
    index, seat = picked
    # Orca takes only a UUID here.
    request = str(uuid.uuid4())
    record = Path(args.record).resolve() if args.record else state_dir() / f'hstack-{request}.json'
    same_seat = seat_matcher(args.role, index, args.fallback, args.race, args.unit)
    data = peek(record)
    if closed_to_starts(data):
        return refuse([f"{record} is closed; start a new run with a new record"])
    # A start that names another Run must not touch this record, not even to recover it.
    if args.run and data.get('run_id') and args.run != data['run_id']:
        return refuse([f'{record} belongs to Run {data["run_id"]}, not {args.run}'])
    # An earlier start in the way comes before the checks for a new worker. Asking Orca
    # about it needs only the record and the seat: no spec, Task, name, agent, model or
    # read rule, any of which may have changed since that start.
    blocking = in_the_way(data, same_seat, bound=False)
    if blocking:
        return recover(record, blocking, same_seat, attempt)
    if native_seat(seat, args.role, args.host):
        return refuse([f'use a native {args.host} agent for {args.role}'])
    try:
        path = worktree_path(args.worktree)
        is_panel = panel_seat(args.role, args.race)
        coordinator = coordinator_root() if args.worktree == 'current' or (is_panel and path) else None
        if (path is None and args.role not in PANEL_RUNNERS and not args.race
                and args.worktree not in ('current', 'new-child', 'new-top-level')):
            path = existing_worktree_path(args.worktree)
    except (OSError, RuntimeError, ValueError) as error:
        return refuse([str(error)])
    root = None
    if path is not None:
        args.worktree = f'path:{path}'
        root = worktree_root(path)
    elif args.worktree == 'current':
        root = coordinator
    refused = checked_arguments(args)
    if args.read_only and args.worktree != 'current':
        refused.append('--read-only requires --worktree current')
    if is_panel and root is not None and (same_folder(root, coordinator)
                                          or same_folder(root, worktree_root(Path.cwd()))):
        refused.append(f'{args.worktree} is in {root}, the coordinator or the checkout start runs in; '
                       'give each panel seat its own worktree')
    refused += preflight([dict(seat, role=args.role, index=index)], args.reads)
    if refused:
        return refuse(refused)

    with contextlib.ExitStack() as binding:
        return start_worker(args, seat, index, binding, attempt, request, record, same_seat,
                            path, root)


def seat_matcher(role, index, fallback, race, unit=None):
    """Identify the seat to recover. Older records may not distinguish race arms."""
    def same_seat(seen):
        if unit and seen.get('explicit_unit'):
            return unit == seen.get('work_unit_id')
        return (seen.get('role') == role and seen.get('index') == index
                and bool(seen.get('fallback')) == bool(fallback)
                and ('race' not in seen or seen['race'] == race))
    return same_seat


def peek(record):
    """The record as it is now, without waiting for a start in progress; empty when unreadable."""
    try:
        data = json.loads(record.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def in_the_way(data, same_seat, bound):
    """Earlier starts that keep this one from sending a request.

    A start whose outcome is unknown may have started a worker. Until Orca says what
    happened, its seat gets no new request. A start still waiting for its answer stops
    nothing: a seat such as swarm workers runs several at once. A record without a Run
    gets no request while any start is unknown, since that start may have made the Run.
    Every start holds the binding lock until its answer is written, so under that lock
    (bound) one still starting there was cut off.
    """
    seats = [seen for seen in data.get('seats') or []
             if isinstance(seen, dict) and seen.get('executor') != 'native']
    if data.get('run_id'):
        return [seen for seen in seats if same_seat(seen) and unconfirmed(seen)]
    if bound:
        return [seen for seen in seats if seen.get('status') in ('unknown', 'starting')]
    return [seen for seen in seats if unconfirmed(seen)]


def recover_unit(record, pending, attempt):
    unresolved = [s for s in pending if s.get('executor') != 'native' and unconfirmed(s)]
    if unresolved:
        return recover(record, unresolved, lambda entry: True, attempt)
    return refuse([f"inspect existing {s['executor']} attempt {s['attempt_id']} before restarting"
                   for s in pending])


class Unconfirmed(Exception):
    """Earlier starts whose outcome is unknown, which this start must not go around."""

    def __init__(self, entries):
        super().__init__(f'{len(entries)} unconfirmed starts')
        self.entries = entries


def start_worker(args, seat, index, binding, attempt, request, record, same_seat, path, root):
    command = ['orca', 'orchestration', 'worker-start', '--environment', 'local',
               '--agent', CLIS[seat['cli']], '--worktree', args.worktree,
               '--retry-request', request, '--json']
    wait = args.timeout_ms / 1000 + 120 if args.timeout_ms else 900
    entry = {'request_id': request, 'role': args.role, 'index': index, 'seat': seat,
             'fallback': args.fallback, 'race': args.race, 'worktree': args.worktree,
             'name': args.name,
             'run_id': args.run, 'status': 'starting', 'pid': os.getpid()}
    entry['host'] = args.host
    entry['read_only'] = args.read_only
    if args.purpose:
        entry['purpose'] = args.purpose
        entry['authors'] = sorted(set(args.author))
    if args.worktree in ('new-child', 'new-top-level') and args.base_branch and re.fullmatch(
            r'(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})', args.base_branch):
        entry['requested_base_oid'] = args.base_branch
    if args.task:
        # Another attempt at the same Task keeps Orca's retry chain and its breaker.
        command += ['--task', args.task, '--retry-of', args.retry_of]
        entry.update(task_id=args.task, retry_of=args.retry_of)
    else:
        title = f'{args.task_title} · {request[-8:]}'
        spec = record.with_name(f'{record.stem}.{request[-8:]}.spec.md')
        spec.parent.mkdir(parents=True, exist_ok=True)
        # Private from the start, like the record: it holds the task and worker.md.
        fd = os.open(spec, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(kickoff(seat, args.instructions,
                                 Path(args.spec_file).read_text(encoding='utf-8')))
        command += ['--spec-file', str(spec), '--task-title', title]
        entry.update(task_title=title, spec=str(spec))
    if seat['model']:
        command += ['--model', seat['model']]
    if seat['effort']:
        command += ['--effort', seat['effort']]
    for flag, value in (('--name', args.name), ('--repo', args.repo),
                        ('--base-branch', args.base_branch), ('--display-name', args.display_name),
                        ('--timeout-ms', args.timeout_ms)):
        if value:
            command += [flag, str(value)]
    if args.keep_open:
        command.append('--keep-open')

    # Written before the call: if the response is lost, these ids are how to ask.
    def request_first(data):
        if closed_to_starts(data):
            raise ValueError(f"{record} is closed; use a new record")
        known = data.get('run_id')
        if args.run and known and args.run != known:
            raise ValueError(f'{record} belongs to Run {known}, not {args.run}')
        pending = blocked_unit(data, args.unit)
        if pending:
            raise ValueError(f'{args.unit} already has an unsettled attempt')
        if args.worktree not in ('new-child', 'new-top-level'):
            check_native_overlap(data, root, args.read_only, orca=True)
        blocking = in_the_way(data, same_seat, bound=True)
        if blocking:
            raise Unconfirmed(blocking)
        shared = (shared_worktree(data, args.role, index, args.race, root, args.unit)
                  if root is not None else None)
        if shared:
            kind = 'race arm' if shared.get('race') else 'seat'
            raise ValueError(f'{args.worktree} is in {root}, which {kind} {shared.get("index")} of '
                             f'{shared.get("role")} already uses in this record; '
                             'give each panel seat its own worktree')
        if root is not None:
            entry['worktree_root'] = str(root)
            entry['worktree_head'] = base_commit(path or root)
        # Counted from now, not from before the wait for the binding lock: past the
        # deadline, a start still marked starting has stopped without an answer.
        requested = datetime.datetime.now(datetime.timezone.utc)
        deadline = requested + datetime.timedelta(seconds=wait + ANSWER_SECONDS)
        entry.update(requested=requested.isoformat(timespec='seconds'),
                     deadline=deadline.isoformat(timespec='seconds'))
        entry['run_id'] = data['run_id'] = known or args.run
        identify(data, entry, args.unit, 'orca', args.host)
        if args.revision:
            entry.update(revision=args.revision, subject=args.subject or args.unit)
        data['seats'].append(entry)

    try:
        # The first implicit start learns its Run from Orca's response. Other
        # starts must wait for that response before claiming this record.
        binding.enter_context(locked(record.with_name(record.name + '.binding')))
        update_record(record, request_first)
    except Unconfirmed as blocked:
        if not args.task:
            spec.unlink(missing_ok=True)
        return recover(record, blocked.entries, same_seat, attempt)
    except (OSError, ValueError, AttributeError) as error:
        if not args.task:
            spec.unlink(missing_ok=True)
        return refuse([str(error)])
    attempt['request'] = request
    if entry['run_id']:
        binding.close()
        command += ['--run', entry['run_id']]

    attempt['sent'] = True
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=wait)
    except KeyboardInterrupt as error:
        # Stopped by hand: leave asking Orca to Resuming.
        mark_unknown(record, request, error)
        print(json.dumps({'record': str(record), 'request_id': request, 'status': 'unknown',
                          'error': type(error).__name__}, ensure_ascii=False))
        return 3
    except Exception as error:  # the call ended without an answer, so ask what Orca kept
        result = error
    try:
        return answered(args, record, entry, result)
    except Exception as error:  # Orca answered, so the worker may run whatever failed here
        mark_unknown(record, request, error)
        with contextlib.suppress(OSError, ValueError):
            print(f'Orca answered start {request}, but recording or printing the answer failed: '
                  f'{type(error).__name__}: {error}. Treat it as unknown and look it up as '
                  'Resuming in the Orca adapter says.', file=sys.stderr)
        return 3


def answered(args, record, entry, result):
    """Record and print Orca's answer to a start, or the error that ended its call
    without one; the exit code it means."""
    request = entry['request_id']
    lost = result if isinstance(result, Exception) else None
    stdout = '' if lost else result.stdout
    try:
        receipt = json.loads(stdout)
    except json.JSONDecodeError:
        receipt = None
    status = 'unknown' if lost else outcome(result.returncode, receipt)
    found = answer_fields(status, receipt, entry)
    if lost:
        found['error'] = (str(lost) or type(lost).__name__)[-2000:]
    if status == 'started' and result.returncode != 0:
        found['warning'] = (find(receipt, 'message', 'lastError')
                            or 'the worker started but the command reported an error')
        # Orca writes why and how to recover there.
        if result.stderr.strip():
            found['stderr'] = result.stderr.strip()[-2000:]
    if status == 'unknown':
        # Orca reads its own receipt after a timeout only for a start sent without
        # --retry-request. This start always sends one, so it asks once itself.
        kept = kept_answer(entry)
        if isinstance(kept, dict) and kept['status'] != 'unknown':
            status, found = kept['status'], {**found, **kept}
        elif isinstance(kept, dict):
            found.update(known_ids(kept))

    def answer(data):
        for seen in data['seats']:
            if seen['request_id'] == request:
                seen.update(found)
        data['run_id'] = data.get('run_id') or found['run_id']
    update_record(record, answer)
    print(json.dumps({'record': str(record), 'request_id': request, 'attempt_id': entry['attempt_id'],
                      'workflow_id': entry['workflow_id'], 'work_unit_id': entry['work_unit_id'], **found,
                      'receipt': receipt if receipt is not None else stdout[-2000:]},
                     ensure_ascii=False, indent=2), flush=True)
    return {'started': 0, 'failed': 1}.get(status, 3)


def recover(record, entries, same_seat, attempt):
    """Ask Orca about earlier starts whose outcome is unknown, record what it kept, start nothing.

    start cannot tell a second try at the same worker from another worker on a seat
    that takes several, so it never starts one here, even when Orca settles them all.
    """
    answers = [(seen, kept_answer(seen)) for seen in entries]
    kept_by_request = {seen['request_id']: kept for seen, kept in answers if isinstance(kept, dict)}
    settled = {request: kept for request, kept in kept_by_request.items()
               if kept['status'] != 'unknown'}
    asked = {seen['request_id'] for seen in entries}

    def fill(data):
        for seen in data['seats']:
            request = seen.get('request_id')
            if request not in asked or seen.get('status') not in ('unknown', 'starting'):
                continue
            if request in settled:
                seen.update(settled[request])
            else:
                # Cut off before its answer was written, so it is no longer starting,
                # but the ids Orca kept for it are known.
                seen['status'] = 'unknown'
                seen.update(known_ids(kept_by_request.get(request, {})))
        data['run_id'] = data.get('run_id') or next(
            (kept['run_id'] for kept in kept_by_request.values() if kept.get('run_id')), None)
    update_record(record, fill)
    problems, open_requests = [], []
    for seen, kept in answers:
        request = seen['request_id']
        where = (f'seat {seen.get("index")} of {seen.get("role")}'
                 + (' (agy fallback)' if seen.get('fallback') else ''))
        if not same_seat(seen):
            where = f'{record} has no Run yet, and {where}'
        status = kept['status'] if request in settled else 'unknown'
        if status == 'started':
            problems.append(f'{where}: its earlier start {request} started, as Orca\'s receipt says, '
                            'and the record now says so. Start this seat again only for another worker')
        elif status == 'failed':
            stage = f' at {kept["stage"]}' if kept.get('stage') else ''
            problems.append(f'{where}: its earlier start {request} did not start{stage}, and the '
                            'record now says so. start can start this seat again')
        else:
            open_requests.append(request)
            why = kept if isinstance(kept, str) else kept.get('reason', 'Orca\'s receipt does not say')
            problems.append(f'{where}: its earlier start {request} is still unconfirmed ({why}). '
                            'Do not start it again; resume it as the Orca adapter\'s Resuming says')
    attempt['request'] = (open_requests or list(settled))[0]
    return refuse(['this start sent nothing, because an earlier start in its way has an unknown outcome',
                   *problems])


def refuse(problems):
    print('refused before starting anything:', file=sys.stderr)
    for problem in problems:
        print(f'- {problem}', file=sys.stderr)
    return 2


def finish(args):
    counts = (args.accepted, args.rejected)
    outcome = {'accepted': args.accepted, 'rejected': args.rejected, 'reason': args.reason.strip()}
    if args.dropout:
        outcome['dropout'] = True
    # A start that failed before Orca named a Dispatch has only its request id.
    key, label, value = (('dispatch_id', 'Dispatch', args.dispatch) if args.dispatch is not None
                         else ('request_id', 'request', args.request))

    if args.attempt is not None:
        key, label, value = 'attempt_id', 'attempt', args.attempt

    def settle(data):
        entries = [entry for entry in data['seats'] if entry.get(key) == value]
        if len(entries) != 1:
            raise ValueError(f'expected one entry for {label} {value}, found {len(entries)}')
        entry = entries[0]
        if key == 'request_id' and (entry.get('status') != 'failed' or entry.get('dispatch_id')):
            raise ValueError('--request requires a confirmed failed start without a Dispatch')
        if key in ('dispatch_id', 'attempt_id') and entry.get('status') not in ('started', 'failed'):
            raise ValueError('confirm the execution before finishing it')
        if entry.get('purpose') and entry.get('status') == 'started':
            if args.actual_vendor != entry['vendor'] or args.actual_vendor in entry.get('authors', []):
                raise ValueError('missing or ineligible reviewer vendor')
            if args.revision != entry.get('revision'):
                raise ValueError('reviewed revision changed')
            if entry['purpose'] == 'judge':
                candidates = [s for s in data['seats'] if s.get('role') == 'arena runners' and not s.get('race')]
                if not entry.get('dispatch_id') or any(
                        entry['dispatch_id'] == s.get('dispatch_id') or
                        (entry.get('worker') and entry['worker'] == s.get('worker')) for s in candidates):
                    raise ValueError('judge must be a separate worker')
            entry['actual_vendor'] = args.actual_vendor
        if args.evidence:
            if entry.get('evidence') not in (None, args.evidence):
                raise ValueError('conflicting evidence')
            entry['evidence'] = args.evidence
        if native_mismatch(entry):
            if args.accepted:
                raise ValueError('explicit seat mismatch: cannot accept this contribution')
            # Records written before this check may still contain a final acceptance.
            invalidate_acceptance(data, entry)
            if entry.get('invalidated_outcome') and args.accepted is None:
                raise ValueError('record a new decision with --accepted 0 and --rejected N')
        prior = entry.get('outcome')
        if prior and prior['accepted'] is not None and prior != outcome:
            raise ValueError(f'this {label} already has a final outcome')
        if args.usage is not None and entry.get('usage') not in (None, args.usage):
            raise ValueError(f'this {label} already has different usage')
        entry.setdefault('finished', now())
        entry['usage'] = args.usage if args.usage is not None else entry.get('usage')
        entry['outcome'] = outcome

    try:
        record = args.record.resolve()
        if not record.is_file():
            raise ValueError(f'no run record at {args.record}')
        if not value:
            raise ValueError(f'--{label.lower()} needs an id')
        if args.dropout and counts != (0, 0):
            raise ValueError('--dropout requires zero accepted and rejected counts')
        if counts.count(None) == 1 or any(count < 0 for count in counts if count is not None):
            raise ValueError('give --accepted and --rejected together as nonnegative counts')
        if not outcome['reason']:
            raise ValueError('--reason needs a description of the decision')
        if args.usage is not None:
            if not isinstance(args.usage, dict):
                raise ValueError('--usage needs a JSON object of measured usage')
            json.dumps(args.usage, allow_nan=False)
            for metric, amount in args.usage.items():
                if metric.endswith('_tokens') and (type(amount) is not int or amount < 0):
                    raise ValueError(f'{metric} must be a nonnegative integer')
                if metric == 'cost_usd' and (type(amount) not in (int, float) or amount < 0):
                    raise ValueError('cost_usd must be a nonnegative finite number')
        update_record(record, settle)
    except (OSError, KeyError, ValueError, TypeError, AttributeError) as error:
        print(f'cannot finish: {error}', file=sys.stderr)
        return 2
    return 0


def settled_run(data):
    entries = data.get('seats')
    return bool(entries) and all(
        entry.get('status') in ('started', 'failed') and entry.get('finished')
        and isinstance(entry.get('outcome'), dict)
        and all(type(entry['outcome'].get(key)) is int for key in ('accepted', 'rejected'))
        and not (entry['outcome']['accepted'] and native_mismatch(entry))
        for entry in entries)


def close_run(record):
    def complete(data):
        for entry in data.get('seats', []):
            if native_mismatch(entry) and entry.get('outcome', {}).get('accepted') != 0:
                raise ValueError('explicit seat mismatch: reassess with finish --accepted 0 --rejected N')
        if not settled_run(data):
            raise ValueError('every seat needs a known final status and a finished decision')
        data.setdefault('completed', now())

    try:
        if not record.is_file():
            raise ValueError(f'no record at {record}')
        update_record(record, complete)
    except (OSError, ValueError, TypeError, AttributeError) as error:
        print(f'cannot close run: {error}', file=sys.stderr)
        return 2
    return 0


def prune_scope(record, data):
    scope = record.with_name(record.stem + '-scope')
    token = data.get('pruning_scope')
    if token is None and not os.path.lexists(scope):
        return
    if token is not None and (not isinstance(token, str) or not re.fullmatch('[0-9a-f]{32}', token)):
        raise ValueError(f'invalid pending snapshot in {record}')
    destination_id = token or uuid.uuid4().hex
    pending = record.with_name(f'.{record.stem}-scope-{destination_id}')
    if os.path.lexists(scope):
        formats = (('coordinator.json', 'paths.json'), ('head', 'scope.index', 'scope.files'))
        if (scope.is_symlink() or not scope.is_dir() or not any(
                all((scope / name).is_file() and not (scope / name).is_symlink() for name in markers)
                for markers in formats)):
            raise ValueError(f'unrecognized panel snapshot at {scope}')
        if os.path.lexists(pending):
            raise ValueError(f'both original and pending snapshots exist for {record}')
        # Save the destination first: a retry can finish the rename or continue
        # removing the private directory after its format markers disappeared.
        if token is None:
            data['pruning_scope'] = destination_id
            write_record(record, data)
        scope.rename(pending)
    if os.path.lexists(pending):
        if pending.is_symlink() or not pending.is_dir():
            raise ValueError(f'unrecognized pending snapshot at {pending}')
        shutil.rmtree(pending)


def prune(days):
    if days < 1:
        return refuse(['--older-than must be a positive number of days'])
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
    failures = []
    for record in sorted(state_dir().resolve().glob('*.json')):
        if record.is_symlink() or not record.is_file():
            continue
        try:
            # Only lock a record eligible for deletion. Read it again under the same
            # lock used by start and finish before touching its recovery material.
            if not json.loads(record.read_text()).get('completed'):
                continue
            with locked(record):
                if not record.exists():
                    continue
                data = json.loads(record.read_text())
                completed = data.get('completed')
                if not completed or not settled_run(data) or datetime.datetime.fromisoformat(completed) >= cutoff:
                    continue
                prune_scope(record, data)
                for entry in data['seats']:
                    request = entry.get('request_id', '')
                    if re.fullmatch(r'[a-zA-Z0-9-]*[a-fA-F0-9]{8}', request):
                        spec = record.with_name(f'{record.stem}.{request[-8:]}.spec.md')
                        saved = Path(entry.get('spec') or '')
                        if saved.is_absolute() and saved.name == spec.name and saved.parent.resolve() == record.parent:
                            spec.unlink(missing_ok=True)
                record.unlink()
                print(record)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
            failures.append(f'{record}: {error}')
    for message in failures:
        print(message, file=sys.stderr)
    return int(bool(failures))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--host', choices=['claude', 'codex'], default='claude')
    parser.add_argument('--seats', type=Path, help='seats file (default ~/.config/hstack/seats.md)')
    commands = parser.add_subparsers(dest='command', required=True)
    listed = commands.add_parser('seats')
    listed.add_argument('--role', action='append', choices=ROLES, help='list only the selected roles')
    listed.add_argument('--defaults', action='store_true',
                        help="hstack's defaults, whatever the seats file says")
    check = commands.add_parser('validate')
    check.add_argument('--offline', action='store_true',
                       help='skip asking agy which models it offers')
    ready = commands.add_parser('preflight')
    ready.add_argument('--role', action='append', required=True)
    ready.add_argument('--reads', nargs='*', default=[], help='paths agy seats will read')
    ready.add_argument('--judge-index', type=int,
                       help='the arena cross-judge pool seat to check, as start --index takes it')
    begin = commands.add_parser('start')
    for command in (begin, ready):
        command.add_argument('--purpose', choices=(*CROSS_REVIEWS, 'judge'))
        command.add_argument('--author', action='append', choices=CLIS, default=[])
    begin.add_argument('--role', required=True)
    begin.add_argument('--index', type=int,
                       help="the seat's place in the role's list; the judge pool skips ineligible seats")
    begin.add_argument('--fallback', action='store_true', help='use the agy fallback seat')
    begin.add_argument('--read-only', action='store_true', help='ordinary shared reads on current only')
    begin.add_argument('--race', action='store_true',
                       help="an arm of swarm's model race on an arena runners seat, not a panel seat")
    begin.add_argument('--unit', help='stable logical request across host changes and retries')
    begin.add_argument('--subject', help='behavior under review')
    begin.add_argument('--revision', help='content digest of the reviewed behavior')
    begin.add_argument('--task-title', default='hstack worker')
    begin.add_argument('--spec-file')
    begin.add_argument('--task', help='retry: the Task whose attempt failed')
    begin.add_argument('--retry-of', help='retry: the failed Dispatch')
    begin.add_argument('--run', help='the Orca Run, when this session is bound to another')
    begin.add_argument('--instructions', help='worker.md, prepended to the spec')
    begin.add_argument('--worktree', required=True,
                       help='Orca selector: current, new-top-level, path:<path>, ...')
    begin.add_argument('--name')
    begin.add_argument('--repo')
    begin.add_argument('--base-branch')
    begin.add_argument('--display-name')
    begin.add_argument('--timeout-ms', type=int)
    begin.add_argument('--keep-open', action='store_true')
    begin.add_argument('--reads', nargs='*', default=[], help='paths an agy seat will read')
    begin.add_argument('--record', help='run record file; one is created when omitted')
    routing = commands.add_parser('route', help='select direct, native or Orca without launching a worker')
    routing.add_argument('--role', choices=ROLES)
    routing.add_argument('--index', type=int, default=0)
    routing.add_argument('--required', action='store_true')
    routing.add_argument('--native-available', action='store_true', help='host permits spawn and result collection')
    native_options(routing)
    routing.add_argument('--parallel', action='store_true')
    routing.add_argument('--read-only', action='store_true')
    routing.add_argument('--isolated', action='store_true', help='a separate checkout is confirmed')
    routing.add_argument('--verify-commit', metavar='SHA')
    status = commands.add_parser('review-status', help='list independent results covering this revision')
    status.add_argument('--record', required=True, type=Path)
    status.add_argument('--purpose', required=True, choices=CROSS_REVIEWS)
    status.add_argument('--author', required=True, action='append', choices=CLIS)
    status.add_argument('--subject', required=True)
    status.add_argument('--revision', required=True)
    native = commands.add_parser('native-reserve', help='record intent before native delegation')
    native_options(native)
    native.add_argument('--record', type=Path, required=True)
    native.add_argument('--unit', required=True)
    native.add_argument('--role', choices=SINGLE, required=True)
    native.add_argument('--path', type=Path, required=True)
    native.add_argument('--read-only', action='store_true')
    native.add_argument('--verify-commit', metavar='SHA')
    confirm = commands.add_parser('native-confirm', help='confirm a native worker or a definite launch failure')
    confirm.add_argument('--record', type=Path, required=True)
    confirm.add_argument('--attempt', required=True)
    confirm.add_argument('--observed-model')
    confirm.add_argument('--observed-effort', help='raw worker effort, independent of the seat vocabulary')
    confirm.add_argument('--observed-from', help='evidence for the supplied worker values')
    decision = confirm.add_mutually_exclusive_group(required=True)
    decision.add_argument('--worker')
    decision.add_argument('--failed', action='store_true')
    close = commands.add_parser('close-run', help='mark a fully settled run complete')
    close.add_argument('--record', required=True, type=Path)
    cleanup = commands.add_parser('prune', help='remove old completed runs from the hstack state directory')
    cleanup.add_argument('--older-than', type=int, default=30, metavar='DAYS')
    end = commands.add_parser('finish')
    end.add_argument('--record', required=True, type=Path, help='existing run record file')
    named = end.add_mutually_exclusive_group(required=True)
    named.add_argument('--dispatch', help='the settled worker Dispatch')
    named.add_argument('--request', help='the start request id, for a start without a Dispatch')
    named.add_argument('--attempt')
    end.add_argument('--revision')
    end.add_argument('--actual-vendor', choices=CLIS)
    end.add_argument('--dropout', action='store_true', help='worker settled without a result')
    end.add_argument('--evidence')
    end.add_argument('--usage', type=json.loads, help='JSON object of measured usage, if available')
    end.add_argument('--accepted', type=int, help='number of accepted findings or contributions')
    end.add_argument('--rejected', type=int, help='number rejected; omit both counts until decided')
    end.add_argument('--reason', required=True, help='reason for the decision or pending counts')
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        # A start that cannot read its arguments still ends with the line a script reads.
        if stop.code == 2 and 'start' in (sys.argv[1:] if argv is None else argv):
            print(start_line(2, None))
        raise

    if args.command == 'route':
        return route(args)
    if args.command == 'review-status':
        entries = peek(args.record.resolve()).get('seats', [])
        matches = [s for s in entries if s.get('purpose') == args.purpose and s.get('subject') == args.subject
                   and s.get('revision') == args.revision and s.get('status') == 'started'
                   and s.get('finished') and s.get('outcome', {}).get('accepted') is not None
                   and not s['outcome'].get('dropout')
                   and set(s.get('authors', [])) == set(args.author)
                   and s.get('actual_vendor') in CLIS and s['actual_vendor'] not in args.author]
        print(json.dumps([s['attempt_id'] for s in matches]))
        return 0 if matches else 2
    if args.command in ('native-reserve', 'native-confirm'):
        return native_request(args)
    if args.command in ('start', 'preflight'):
        try:
            check_review_args(args, {args.role} if args.command == 'start' else set(args.role))
            if args.command == 'start' and args.purpose and not (args.unit and args.revision):
                raise ValueError('review attempts require --unit and --revision')
        except ValueError as error:
            if args.command == 'start':
                print(start_line(2, None))
            return refuse([str(error)])
    if args.command == 'start':
        return start(args)
    if args.command == 'prune':
        return prune(args.older_than)
    if args.command == 'close-run':
        return close_run(args.record.resolve())
    if args.command == 'finish':
        return finish(args)
    if args.command == 'seats' and args.defaults:
        print(json.dumps({role: default_role(role, args.host)
                          for role in ROLES if not args.role or role in args.role}, indent=2))
        return 0
    selected = getattr(args, 'role', None)
    roles, problems = read_seats(args.seats, selected, args.host)
    if args.command == 'seats':
        for problem in problems:
            print(problem, file=sys.stderr)
        print(json.dumps(roles, indent=2))
        return 1 if problems else 0
    if args.command == 'validate':
        if not args.offline and not problems:
            used = [s for name, r in roles.items() if name != 'agy fallback'
                    for s in r['seats'] if s['cli'] == 'agy']
            # The fallback matters only when an agy seat can fall back, or the file names it.
            if used or roles['agy fallback']['source'] == 'file':
                used += roles['agy fallback']['seats']
            agy = used
            if agy:
                models = agy_models()
                if models is None:
                    problems.append('`agy models` failed; run again, or with --offline')
                else:
                    problems += [f'agy does not offer {s["model"]}'
                                 for s in agy if s['model'] not in models]
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1 if problems else 0
    seats = []
    requested_roles = dict.fromkeys(args.role)
    for role in requested_roles:
        if role == 'arena cross-judge pool' and role in roles:
            # One judge runs, chosen as start chooses it; the rest of the pool is not used.
            picked = pick_seat(roles, argparse.Namespace(role=role, index=args.judge_index,
                                                         fallback=False, host=args.host,
                                                         purpose=args.purpose, author=args.author))
            if isinstance(picked, str):
                problems = problems + [picked]
            else:
                seats.append(dict(picked[1], role=role, index=picked[0]))
        else:
            for i, seat in enumerate(roles.get(role, {'seats': []})['seats']):
                contributor = args.purpose in CROSS_REVIEWS and seat['cli'] in args.author
                seats.append(dict(seat, role=role, index=i, contributor=contributor))
    unknown = [role for role in requested_roles if role not in roles]
    found = problems + [f'unknown role "{role}"' for role in unknown]
    found += preflight(seats, args.reads, panel_quorum=True, excluded=excluded_vendors(args))
    for problem in found:
        print(problem, file=sys.stderr)
    return 2 if found else 0


if __name__ == '__main__':
    code = main()
    try:
        # With stdout closed (1>&-), Python sets sys.stdout to None and print writes nothing.
        if sys.stdout is not None:
            sys.stdout.flush()
    except OSError:
        # A reader that closed the pipe early, or a stdout that takes no writes, must not
        # turn the exit code into 120 when Python flushes it again on the way out.
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except (OSError, ValueError):
            os._exit(code)
    sys.exit(code)
