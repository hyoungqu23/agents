"""Local agent-browser entry point. Keep configuration and endpoint values private."""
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
    'CONFIRM_ACTIONS': 'confirmActions', 'CONFIRM_INTERACTIVE': 'confirmInteractive',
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


def config():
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
        return value
    except (OSError, ValueError):
        fail('Cannot read or parse the selected agent-browser config.')


def arguments(mode, args):
    if mode == 'launch' and args == ['open', 'about:blank', '--json']:
        return ['--no-auto-connect', *args]
    if mode == 'borrow':
        if args == ['--auto-connect'] or (len(args) == 2 and args[0] in ('--cdp', '--profile')
                                          and args[1] and not args[1].startswith('-')):
            return [*args, 'tab', 'list', '--json']
    if mode == 'fingerprint' and not args:
        return ['get', 'cdp-url', '--json']
    if mode == 'run' and args:
        if args[0] not in ('tab', 'open', 'back', 'forward', 'reload', 'wait', 'snapshot',
                           'click', 'dblclick', 'fill', 'type', 'press', 'keyboard', 'hover',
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


def call(session, args):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith('AGENT_BROWSER_') or k[len('AGENT_BROWSER_'):] in ALLOWED_ENV}
    proc = subprocess.run(['agent-browser', '--session', session, *args], env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if proc.returncode:
        fail('agent-browser command failed. Check action policy, session and installed CLI help.')
    result = json.loads(proc.stdout)
    if result.get('success') is not True or not isinstance(result.get('data'), dict):
        fail('agent-browser did not confirm the action.')
    return result


def changes(data):
    settings = data.get('lifecycle', {}).get('settings', {})
    return [change['option']
            for change in settings.get('changes', [])]


def restricted(cfg):
    return any(key in cfg or 'AGENT_BROWSER_' + env in os.environ for env, key in RESTRICTIONS.items())


def main():
    if len(sys.argv) < 3:
        fail('Expected mode and a short session name.')
    mode, session, *args = sys.argv[1:]
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,39}', session):
        fail('Invalid dogfood session name.')
    command = arguments(mode, args)
    cfg = config()
    if any(cfg.get(key) not in (None, False, '') for key in
           ('cdp', 'provider', 'profile', 'state', 'restore', 'sessionName', 'session', 'namespace')):
        fail('Selected config redirects the dogfood session.')
    if cfg.get('autoConnect') and not (mode == 'borrow' and args == ['--auto-connect']):
        fail('Configured autoConnect can redirect later commands. Cannot verify a stable session.')
    endpoint_pipe = mode == 'run' and args == ['get', 'cdp-url', '--json']
    if endpoint_pipe and restricted(cfg):
        fail('Direct capture is blocked by session restrictions.')
    result = call(session, command)
    data = result['data']
    keys = changes(data)
    if mode == 'launch' and (CONNECTION.intersection(keys) or data.get('lifecycle', {}).get('reused')):
        fail('Launch did not establish a fresh dedicated session.')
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
    data['dogfood'] = {'settingsChanged': keys, 'userRestrictions': restricted(cfg)}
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
