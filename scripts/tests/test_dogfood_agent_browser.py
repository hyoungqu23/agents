"""Exercise the installed wrapper contract without requiring a browser."""
import hashlib
import json
import os
from pathlib import Path
import pty
import select
import subprocess
import tempfile
import time
import unittest


WRAPPER = Path(__file__).resolve().parents[2] / 'plugins/build/skills/dogfood/scripts/agent_browser.sh'
ENDPOINT = 'ws://127.0.0.1:4444/devtools/browser/private-test-token'
CREDENTIALS = 'user:secret@'
LAUNCH = ('launch', 'qa', 'open', 'about:blank', '--json')


class AgentBrowserTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.run_dir = self.root / 'run'
        self.run_dir.mkdir()
        self.config = self.root / '.agent-browser/config.json'
        self.config.parent.mkdir()
        self.log = self.root / 'calls'
        self.env = dict(PATH=tmp.name + ':' + os.environ['PATH'], HOME=tmp.name)
        self.response = self.root / 'response'
        self.reply_blank_launch()
        fake = self.root / 'agent-browser'
        fake.write_text("""#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
with (Path(__file__).parent / 'calls').open('a') as log:
    print(json.dumps([sys.argv[1:], {k:v for k,v in os.environ.items() if k.startswith('AGENT_BROWSER_')}]), file=log)
args = sys.argv[3:]
if args[:2] == ['--confirm-interactive', 'false']:
    args = args[2:]
if sys.argv[1:2] == ['--config'] and sys.argv[-1] == '--version':
    settings = json.loads(Path(sys.argv[2]).read_text())
    sys.exit(0 if isinstance(settings.get('headed', False), bool) else 1)
if args == ['session', 'list', '--json']:
    print(json.dumps({'success': True, 'data': {'sessions': os.getenv('ACTIVE_SESSIONS', '').split()}}))
elif args[:1] == ['confirm']:
    print(json.dumps({'success': True, 'data': {'confirmed': True, 'result': {'success': True, 'data': {'clicked': True}}}}))
elif args[:1] == ['deny']:
    print(json.dumps({'success': True, 'data': {'denied': True}}))
else:
    if os.getenv('GATE_START'):
        gate = Path(os.environ['GATE_START'])
        gate.with_suffix('.waiting').touch()
        while not gate.exists():
            time.sleep(0.01)
    print((Path(__file__).parent / 'response').read_text())
print('ws://localhost/private-test-token user:secret@', file=sys.stderr)
sys.exit(int(os.getenv('EXIT', '0')))
""")
        fake.chmod(0o755)

    def reply(self, **data):
        self.response.write_text(json.dumps({'success': True, 'data': data}))

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def reply_blank_launch(self, **lifecycle):
        self.reply(tabs=[{'tabId': 't1', 'active': True, 'targetId': 'original', 'url': 'about:blank', 'title': ''}],
                   lifecycle={'launched': True, 'reused': False, **lifecycle})

    def test_repeated_launch_never_sends_a_navigation(self):
        self.env['ACTIVE_SESSIONS'] = 'qa'
        self.invoke(*LAUNCH, ok=False)
        inventory = ['--session', 'qa', 'session', 'list', '--json']
        self.assertEqual([args for args, _ in self.calls()], [inventory])
        del self.env['ACTIVE_SESSIONS']
        # A second caller took the name between inventory and initialization.
        self.reply_blank_launch(launched=False, reused=True)
        self.invoke(*LAUNCH, ok=False)
        self.assertEqual([args for args, _ in self.calls()],
                         [inventory, ['--session', 'qa', '--no-auto-connect', 'tab', 'list', '--json']])
        self.reply(tabs=[{'targetId': 'ambiguous', 'active': True, 'url': 'about:blank'}])
        self.invoke(*LAUNCH, ok=False)

    def test_literal_text_never_changes_the_connection(self):
        for action in ('fill', 'type'):
            for value in ('-1', '-', '--profile=other', '--json', '한 글'):
                for args in ([value], [value, '--json'], ['--', value]):
                    self.invoke('run', 'qa', action, '@e1', *args)
                    argv, _ = self.calls()[-1]
                    self.assertEqual(argv, ['--session', 'qa', action, '@e1', '--json', '--', value])
            self.invoke('run', 'qa', action, '--json', '@e1', '-1')
            self.assertEqual(self.calls()[-1][0], ['--session', 'qa', action, '@e1', '--json', '--', '-1'])
            for extra in (['--cdp', '1922'], ['value', '--session', 'other']):
                self.invoke('run', 'qa', action, '@e1', *extra, ok=False)
                self.assertFalse(self.log.exists())

    def test_restrictions_use_effective_confirmation_setting(self):
        for config, env_value, expected in [
            ({'confirmInteractive': False}, None, False), ({}, '0', False),
            ({}, 'NO', False), ({}, 'False', False), ({}, '', False),
            ({'confirmInteractive': False, 'allowedDomains': []}, None, True),
        ]:
            with self.subTest(config=config, env=env_value):
                self.config.write_text(json.dumps(config))
                self.env.pop('AGENT_BROWSER_CONFIRM_INTERACTIVE', None)
                if env_value is not None:
                    self.env['AGENT_BROWSER_CONFIRM_INTERACTIVE'] = env_value
                result = json.loads(self.invoke(*LAUNCH))['data']
                self.assertIs(result['dogfood']['userRestrictions'], expected)
                self.assertEqual((result['targetId'], result['url']), ('original', 'about:blank'))

    def invoke(self, *args, ok=True):
        self.log.unlink(missing_ok=True)
        p = subprocess.run([WRAPPER, *args], cwd=self.run_dir, env=self.env, text=True, capture_output=True)
        self.assertEqual(p.returncode == 0, ok, p.stderr)
        for secret in (CREDENTIALS, 'private-test-token', ENDPOINT):
            self.assertNotIn(secret, p.stdout + p.stderr)
        return p.stdout

    def test_unreadable_existing_default_is_not_optional(self):
        self.config.write_text('{}')
        self.config.chmod(0)
        try:
            if os.access(self.config, os.R_OK):
                self.skipTest('process can read files with mode 000')
            for explicit in (False, True):
                if explicit:
                    self.env['AGENT_BROWSER_CONFIG'] = str(self.config)
                self.invoke(*LAUNCH, ok=False)
                self.assertFalse(self.log.exists())
        finally:
            self.config.chmod(0o600)

    def test_env_and_config_pass_through(self):
        allowed = ('ALLOWED_DOMAINS ACTION_POLICY CONFIRM_ACTIONS CONFIRM_INTERACTIVE CONTENT_BOUNDARIES '
                   'MAX_OUTPUT PROXY PROXY_BYPASS CA_CERT USE_SYSTEM_CA CONFIG').split()
        disallowed = 'AUTO_CONNECT CDP PROVIDER PROFILE STATE RESTORE SESSION_NAME ENGINE NAMESPACE SOCKET_DIR NEW_VAR'.split()
        self.env.update({'AGENT_BROWSER_' + k: k for k in allowed + disallowed})
        proxy = 'http://' + CREDENTIALS + 'example.invalid'
        self.env.update(AGENT_BROWSER_CONFIG=str(self.config), AGENT_BROWSER_PROXY=proxy,
                        AGENT_BROWSER_CONFIRM_INTERACTIVE='false')
        original = json.dumps({'proxy': proxy, 'allowedDomains': ['example.invalid']})
        self.config.write_text(original)
        self.reply_blank_launch(effectiveLaunch={'proxy': proxy})
        self.invoke(*LAUNCH)
        args, env = self.calls()[-1]
        self.assertEqual(args, ['--session', 'qa', '--no-auto-connect', 'tab', 'list', '--json'])
        self.assertEqual(env, {'AGENT_BROWSER_' + k: self.env['AGENT_BROWSER_' + k] for k in allowed})
        self.assertEqual(original, self.config.read_text())
        self.assertEqual(list(self.run_dir.iterdir()), [])

    def test_optional_absence_and_project_discovery(self):
        self.invoke(*LAUNCH)
        self.assertFalse(self.config.exists())
        project = self.run_dir / 'agent-browser.json'
        project.write_text('{"profile":"ignored","allowedDomains":["invalid"]}')
        self.invoke(*LAUNCH)
        self.assertNotIn('--config', self.calls()[-1][0])
        self.assertFalse(self.config.exists())

    def test_default_config_type_error_stops_before_session_commands(self):
        self.config.write_text(json.dumps({'proxy': 'http://proxy.invalid', 'headed': 'wrong type'}))
        self.invoke(*LAUNCH, ok=False)
        self.assertEqual([args for args, _ in self.calls()], [['--config', str(self.config), '--version']])
        self.config.write_text(json.dumps({'proxy': 'http://proxy.invalid', 'headed': False}))
        self.invoke(*LAUNCH)
        self.assertEqual(self.calls()[-1][0], ['--session', 'qa', '--no-auto-connect', 'tab', 'list', '--json'])

    def test_unusable_files_never_reach_cli(self):
        self.env['AGENT_BROWSER_CONFIG'] = str(self.config)
        self.invoke(*LAUNCH, ok=False)
        self.assertFalse(self.log.exists())
        for explicit in (True, False):
            if not explicit:
                del self.env['AGENT_BROWSER_CONFIG']
            self.config.mkdir()
            self.invoke(*LAUNCH, ok=False)
            self.assertFalse(self.log.exists())
            self.config.rmdir()
            for value in ('{', '[]', *[json.dumps({k: 'private'}) for k in ('profile', 'cdp', 'provider', 'restore', 'state')]):
                self.config.write_text(value)
                self.invoke(*LAUNCH, ok=False)
                self.assertFalse(self.log.exists())
            self.config.unlink()

    def test_configured_auto_connect_cannot_redirect_followup_queries(self):
        self.config.write_text('{"autoConnect":true}')
        for action in (LAUNCH, ('borrow', 'qa', '--auto-connect'), ('run', 'qa', 'tab', 'list'), ('fingerprint', 'qa')):
            self.invoke(*action, ok=False)
            self.assertFalse(self.log.exists())

    def test_borrow_and_run_arguments(self):
        for option in (['--auto-connect'], ['--cdp', '12345'], ['--profile', '/tmp/test profile']):
            self.invoke('borrow', 'qa', *option)
            self.assertEqual(self.calls()[-1][0], ['--session', 'qa', *option, 'tab', 'list', '--json'])
        for option in ([], ['--cdp'], ['--profile','--cdp'], ['--auto-connect','--auto-connect'],
                       ['--cdp','12','open','url'], ['--auto-connect','--profile','x']):
            self.invoke('borrow', 'qa', *option, ok=False)
            self.assertFalse(self.log.exists())
        self.invoke('run', 'qa', 'tab', 'list', '--json')
        self.assertEqual(self.calls()[-1][0], ['--session', 'qa', 'tab', 'list', '--json'])
        for flag in ('--no-auto-connect', '--session=other', '--config', '--profile'):
            self.invoke('run', 'qa', 'snapshot', flag, ok=False)
            self.assertFalse(self.log.exists())

    def test_borrow_rejects_an_existing_or_initializing_session(self):
        self.env['ACTIVE_SESSIONS'] = 'qa'
        self.invoke('borrow', 'qa', '--cdp', '12345', ok=False)
        self.assertEqual([a for a, _ in self.calls()], [['--session', 'qa', 'session', 'list', '--json']])
        del self.env['ACTIVE_SESSIONS']
        gate = self.root / 'continue'
        proc = subprocess.Popen([WRAPPER, *LAUNCH], cwd=self.run_dir, env={**self.env, 'GATE_START': str(gate)},
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 5
            while not gate.with_suffix('.waiting').exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(gate.with_suffix('.waiting').exists())
            self.invoke('borrow', 'qa', '--cdp', '12345', ok=False)
            self.assertFalse(self.log.exists())
        finally:
            gate.touch()
            proc.communicate(timeout=5)
        self.assertEqual(proc.returncode, 0)

    def test_interactive_confirmation_requires_a_terminal(self):
        for cfg, setting in [({'confirmInteractive': True}, '0'), ({}, 'yes')]:
            self.config.write_text(json.dumps(cfg))
            env = {**self.env, 'AGENT_BROWSER_CONFIRM_INTERACTIVE': setting}
            p = subprocess.run([WRAPPER, 'run', 'qa', 'click', '@e1'], cwd=self.run_dir, env=env,
                               stdin=subprocess.DEVNULL, capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn('terminal', p.stderr)
            self.assertTrue(all('--session' not in argv for argv, _ in self.calls()))

    def test_interactive_confirmation_shows_action_before_accepting_decision(self):
        self.env['AGENT_BROWSER_CONFIRM_INTERACTIVE'] = 'true'
        self.env['AGENT_BROWSER_CONFIRM_ACTIONS'] = 'click'
        self.reply(confirmation_required=True, confirmation_id='pending_1', description='Click Save ' + ENDPOINT)
        for answer, command in [(b'y\n', 'confirm'), (b'\n', 'deny')]:
            master, slave = pty.openpty()
            with os.fdopen(master, 'r+b', buffering=0) as terminal, os.fdopen(slave, 'rb') as child_terminal:
                proc = subprocess.Popen([WRAPPER, 'run', 'qa', 'click', '@e1'], stdin=child_terminal,
                                        stderr=child_terminal, stdout=subprocess.PIPE, env=self.env, cwd=self.run_dir)
                try:
                    output = b''
                    while b'[y/N]' not in output:
                        self.assertTrue(select.select([terminal], [], [], 5)[0], 'No visible confirmation prompt')
                        output += terminal.read(4096)
                    self.assertIn(b'Click Save', output)
                    self.assertNotIn(ENDPOINT.encode(), output)
                    terminal.write(answer)
                    stdout, _ = proc.communicate(timeout=5)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.communicate()
            argv, env = self.calls()[-1]
            self.assertEqual(argv, ['--session', 'qa', '--confirm-interactive', 'false', command, 'pending_1', '--json'])
            self.assertEqual(env['AGENT_BROWSER_CONFIRM_ACTIONS'], 'click')
            self.assertEqual(proc.returncode == 0, command == 'confirm')
            if command == 'confirm':
                self.assertTrue(json.loads(stdout)['data']['clicked'])
                self.assertTrue(json.loads(stdout)['data']['dogfood']['userRestrictions'])

    def test_operator_can_answer_a_pending_action_in_the_same_session(self):
        self.reply(confirmation_required=True, confirmation_id='c_8f3a1234')
        pending = json.loads(self.invoke('run', 'qa', 'click', '@e1'))
        token = pending['data']['confirmation_id']
        for decision in ('confirm', 'deny'):
            self.invoke('run', 'qa', decision, token)
            self.assertEqual(self.calls()[-1][0], ['--session', 'qa', decision, token, '--json'])
            self.invoke('run', 'qa', decision, '--session', 'other', ok=False)
            self.assertFalse(self.log.exists())

    def test_fingerprint_never_echoes_raw_output(self):
        self.reply(cdpUrl=ENDPOINT)
        self.assertEqual(self.invoke('fingerprint', 'qa').strip(), hashlib.sha256(ENDPOINT.encode()).hexdigest())
        self.env['EXIT'] = '1'
        self.invoke('fingerprint', 'qa', ok=False)
        del self.env['EXIT']
        self.response.write_text(json.dumps({'success': False, 'error': ENDPOINT}))
        self.invoke('fingerprint', 'qa', ok=False)

    def test_connection_change_stops_launch(self):
        for setting in ('cdp', 'auto-connect', 'provider'):
            self.reply_blank_launch(settings={'changes': [{'option': setting}]})
            self.invoke(*LAUNCH, ok=False)
