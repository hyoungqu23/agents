"""Local agent-browser entry point. Keep configuration and endpoint values private."""
import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit


ALLOWED_ENV = {
    'ALLOWED_DOMAINS', 'ACTION_POLICY', 'CONFIRM_ACTIONS', 'CONFIRM_INTERACTIVE',
    'CONTENT_BOUNDARIES', 'MAX_OUTPUT', 'PROXY', 'PROXY_BYPASS', 'CA_CERT',
    'USE_SYSTEM_CA', 'CONFIG',
}
RESTRICTIONS = {
    'ALLOWED_DOMAINS': 'allowedDomains', 'ACTION_POLICY': 'actionPolicy',
    'CONFIRM_ACTIONS': 'confirmActions',
}
CONNECTION = {'cdp', 'auto-connect', 'provider', 'profile', 'state', 'restore'}
# Only per-action options may follow the command. Global flags can redirect a
# session or override user policy even when placed after a subcommand.
ACTION_FLAGS = {
    '--json', '-i', '--interactive', '-c', '--compact', '-d', '--depth',
    '-s', '--selector', '--full', '--annotate', '--stdin', '--text', '--url',
    '--load', '--fn', '--name', '--exact', '--first', '--last', '--nth',
    '--filter', '--method', '--status', '--type', '--timeout',
}


def fail(message):
    raise SystemExit(message)


def reject_constant(_):
    raise ValueError('Invalid JSON number')


def config(env):
    explicit = 'AGENT_BROWSER_CONFIG' in os.environ
    path = Path(os.environ['AGENT_BROWSER_CONFIG']) if explicit else Path.home() / '.agent-browser/config.json'
    try:
        path.lstat()
    except FileNotFoundError:
        if not explicit:
            return {}
        fail('Explicit agent-browser config is missing.')
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise ValueError()
        value = json.loads(path.read_text(encoding='utf-8'), parse_constant=reject_constant)
        if not isinstance(value, dict):
            raise ValueError()
    except (OSError, ValueError):
        fail('Cannot read or parse the selected agent-browser config.')
    if any(value.get(key) not in (None, False, '') for key in
           ('cdp', 'provider', 'profile', 'state', 'restore', 'sessionName', 'session', 'namespace')):
        fail('Selected config redirects the dogfood session.')
    if value.get('autoConnect'):
        fail('Configured autoConnect can redirect later commands. Cannot verify a stable session.')
    if not explicit:
        # Automatic discovery can silently discard the whole file on a type error.
        # Explicit selection is strict. Keep normal project discovery for real actions.
        probe = subprocess.run(['agent-browser', '--config', str(path), '--version'], env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if probe.returncode:
            fail('agent-browser cannot load the default config.')
    return value


def text_arguments(args):
    action, *parts = args
    if parts[:1] == ['--json']:
        parts.pop(0)
    if len(parts) < 2 or parts[0].startswith('-'):
        fail('Expected a selector and a text value.')
    selector, *tail = parts
    if '--' in tail and len(tail) > 1:
        delimiter = tail.index('--')
        if len(tail) != delimiter + 2:
            fail('Expected one literal value after --.')
        options, value = tail[:delimiter], tail[-1]
    else:
        if len(tail) > 1 and tail[-1] == '--json':
            tail.pop()
        options, value = tail[:-1], tail[-1]
    flags = []
    while options:
        option = options.pop(0)
        if option == '--json':
            continue
        if action == 'type' and option == '--clear':
            flags.append(option)
        elif action == 'type' and option == '--delay' and options and re.fullmatch(r'[0-9]+', options[0]):
            flags.extend((option, options.pop(0)))
        else:
            fail('Unsupported text action option.')
    return [action, selector, *flags, '--json', '--', value]


def arguments(mode, args):
    if mode == 'launch' and args == ['open', 'about:blank', '--json']:
        return ['--no-auto-connect', 'tab', 'list', '--json']
    if mode == 'borrow':
        if args == ['--auto-connect'] or (len(args) == 2 and args[0] in ('--cdp', '--profile')
                                          and args[1] and not args[1].startswith('-')):
            return [*args, 'tab', 'list', '--json']
    if mode == 'fingerprint' and not args:
        return ['get', 'cdp-url', '--json']
    if mode == 'run' and args:
        if args[0] in ('confirm', 'deny'):
            decision = args[:-1] if args[-1] == '--json' else args
            if len(decision) != 2 or not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_-]*', decision[1]):
                fail('Expected one confirmation ID.')
            return [*decision, '--json']
        if args[0] in ('fill', 'type'):
            return text_arguments(args)
        if args[0] not in ('tab', 'open', 'back', 'forward', 'reload', 'wait', 'snapshot',
                           'click', 'dblclick', 'press', 'keyboard', 'hover',
                           'select', 'check', 'uncheck', 'scroll', 'focus', 'find', 'get', 'eval',
                           'console', 'errors', 'network', 'screenshot', 'record', 'close', 'set', 'is'):
            fail('Unsupported dogfood action.')
        if any(arg.startswith('-') and arg not in ACTION_FLAGS for arg in args):
            fail('Unsupported action option.')
        if [v for v in args if v != '--json'][:2] == ['get', 'cdp-url']:
            if args != ['get', 'cdp-url', '--json'] or os.environ.get('DOGFOOD_ENDPOINT_PIPE') != '3':
                fail('Use fingerprint to inspect the endpoint identity.')
            stream_mode = os.fstat(3).st_mode
            if not (stat.S_ISFIFO(stream_mode) or stat.S_ISSOCK(stream_mode)):
                fail('A private endpoint pipe is required.')
        return args if '--json' in args else [*args, '--json']
    fail('Expected launch SESSION open about:blank --json, borrow SESSION CONNECTION, run SESSION ACTION, or fingerprint SESSION.')


def checked_response(result):
    if result.get('success') is not True or not isinstance(result.get('data'), dict):
        fail('agent-browser did not confirm the action.')
    return result


def call(cli, args, env):
    proc = subprocess.run([*cli, *args], env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if proc.returncode:
        fail('agent-browser command failed. Check action policy, session and installed CLI help.')
    return checked_response(json.loads(proc.stdout))


def start_session(session, invoke, command):
    state_dir = Path.home() / '.agent-browser'
    state_dir.mkdir(mode=0o700, exist_ok=True)
    # A byte-range lock per session lets unrelated launches proceed and avoids
    # accumulating a lock file for every random name. Process exit releases it.
    slot = int.from_bytes(hashlib.sha256(session.encode()).digest()[:4], 'big')
    with (state_dir / 'dogfood-start.lock').open('a') as lock:
        try:
            fcntl.lockf(lock, fcntl.LOCK_EX | fcntl.LOCK_NB, 1, slot)
        except BlockingIOError:
            fail('Session initialization is already in progress.')
        sessions = invoke(['session', 'list', '--json'])['data']['sessions']
        if not isinstance(sessions, list) or not all(isinstance(name, str) for name in sessions):
            fail('Cannot verify active sessions.')
        if session in sessions:
            fail('Session name is already in use. Resume with the recorded identity.')
        return invoke(command)


def ask_operator(result, cli, env):
    data = result['data']
    while data.get('confirmation_required') is True:
        token = data.get('confirmation_id')
        description = data.get('description') or data.get('action')
        if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_-]*', token):
            fail('Cannot identify the action awaiting confirmation.')
        if not isinstance(description, str) or not description.strip():
            fail('Missing description for the action awaiting confirmation.')
        label = json.dumps(public_values(description), ensure_ascii=False)
        print(f'Allow {label}? [y/N] ', file=sys.stderr, end='', flush=True)
        allowed = sys.stdin.readline().strip().lower() in ('y', 'yes')
        reply = call(cli, ['confirm' if allowed else 'deny', token, '--json'], env)
        if not allowed:
            fail('Action denied.')
        result = checked_response(reply['data']['result'])
        data = result['data']
    return result


def changes(data):
    settings = data.get('lifecycle', {}).get('settings', {})
    return [change['option']
            for change in settings.get('changes', [])]


def interactive_confirmation(cfg):
    interactive = os.environ.get('AGENT_BROWSER_CONFIRM_INTERACTIVE', '').lower()
    return cfg.get('confirmInteractive', False) is not False or interactive not in ('', '0', 'false', 'no')


def main():
    if len(sys.argv) < 3:
        fail('Expected mode and a short session name.')
    mode, session, *args = sys.argv[1:]
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,39}', session):
        fail('Invalid dogfood session name.')
    command = arguments(mode, args)
    env = {k: v for k, v in os.environ.items()
           if not k.startswith('AGENT_BROWSER_') or k[len('AGENT_BROWSER_'):] in ALLOWED_ENV}
    cfg = config(env)
    interactive = interactive_confirmation(cfg)
    restricted = interactive or any(key in cfg or 'AGENT_BROWSER_' + name in env for name, key in RESTRICTIONS.items())
    endpoint_pipe = mode == 'run' and args == ['get', 'cdp-url', '--json']
    if endpoint_pipe and restricted:
        fail('Direct capture is blocked by session restrictions.')
    cli = ['agent-browser', '--session', session]
    if interactive:
        if not (sys.stdin.isatty() and sys.stderr.isatty()):
            fail('Interactive confirmation requires terminal input and output. Run this command in a terminal.')
        # Request structured pending actions so only the redacted prompt reaches the terminal.
        # The daemon still enforces the original action policy and confirmation categories.
        cli.extend(['--confirm-interactive', 'false'])

    def invoke(args):
        result = call(cli, args, env)
        if not interactive:
            return result
        if args[0] == 'confirm' and result['data'].get('confirmed') is True:
            data = result['data']
            data['result'] = ask_operator(checked_response(data['result']), cli, env)
            return result
        return ask_operator(result, cli, env)

    result = start_session(session, invoke, command) if mode in ('launch', 'borrow') else invoke(command)
    data = result['data']
    keys = changes(data)
    if mode == 'launch':
        # Both supported CLIs open a blank tab on the first tab list. A racing
        # caller can only inspect the winner's tab; it never navigates it.
        lifecycle = data.get('lifecycle', {})
        fresh = lifecycle.get('launched') is True and lifecycle.get('reused') is False
        if not fresh or CONNECTION.intersection(keys):
            fail('Launch did not establish a fresh dedicated session.')
        active = [tab for tab in data['tabs'] if tab.get('active') is True]
        if len(active) != 1 or active[0].get('url') != 'about:blank' or not active[0].get('targetId'):
            fail('Launch did not identify a fresh blank tab.')
        data = result['data'] = {key: active[0].get(key) for key in ('url', 'title', 'targetId')}
    if mode == 'fingerprint' or endpoint_pipe:
        if CONNECTION.intersection(keys):
            fail('Endpoint lookup changed the connection.')
        endpoint = data['cdpUrl']
        if urlsplit(endpoint).scheme not in ('ws', 'wss') or not urlsplit(endpoint).hostname:
            fail('Invalid CDP endpoint.')
        if endpoint_pipe:
            with os.fdopen(3, 'wb') as private:
                private.write(endpoint.encode())
        print(hashlib.sha256(endpoint.encode()).hexdigest())
        return
    # Lifecycle settings can contain full proxy URLs, policy paths and endpoints.
    data.pop('lifecycle', None)
    data['dogfood'] = {'settingsChanged': keys, 'userRestrictions': restricted}
    print(json.dumps(public_values(result), ensure_ascii=False))


def public_values(value):
    if isinstance(value, dict):
        return {k: public_values(v) for k, v in value.items()}
    if isinstance(value, list):
        return [public_values(v) for v in value]
    if isinstance(value, str):
        value = re.sub(r'wss?://[^\s"<>]+', '[private endpoint]', value, flags=re.I)
        return re.sub(r'[^/\s":]+:[^/\s"@]*@', '[private credentials]@', value)
    return value


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        fail('Unable to verify agent-browser configuration or response.')
