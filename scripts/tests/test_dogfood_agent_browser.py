"""Exercise the installed wrapper contract without requiring a browser."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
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
        self.reply()
        fake = self.root / 'agent-browser'
        fake.write_text("""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
(Path(__file__).parent / 'calls').write_text(json.dumps([sys.argv[1:], {k:v for k,v in os.environ.items() if k.startswith('AGENT_BROWSER_')}]))
print((Path(__file__).parent / 'response').read_text())
print('ws://localhost/private-test-token user:secret@', file=sys.stderr)
sys.exit(int(os.getenv('EXIT', '0')))
""")
        fake.chmod(0o755)

    def reply(self, **data):
        self.response.write_text(json.dumps({'success': True, 'data': data}))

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
        self.env.update(AGENT_BROWSER_CONFIG=str(self.config), AGENT_BROWSER_PROXY=proxy)
        original = json.dumps({'proxy': proxy, 'allowedDomains': ['example.invalid']})
        self.config.write_text(original)
        self.reply(lifecycle={'effectiveLaunch': {'proxy': proxy}})
        self.invoke(*LAUNCH)
        args, env = json.loads(self.log.read_text())
        self.assertEqual(args, ['--session', 'qa', '--no-auto-connect', *LAUNCH[2:]])
        self.assertEqual(env, {'AGENT_BROWSER_' + k: self.env['AGENT_BROWSER_' + k] for k in allowed})
        self.assertEqual(original, self.config.read_text())
        self.assertEqual(list(self.run_dir.iterdir()), [])

    def test_optional_absence_and_project_discovery(self):
        self.invoke(*LAUNCH)
        self.assertFalse(self.config.exists())
        project = self.run_dir / 'agent-browser.json'
        project.write_text('{"profile":"ignored","allowedDomains":["invalid"]}')
        self.invoke(*LAUNCH)
        self.assertNotIn('--config', json.loads(self.log.read_text())[0])
        self.assertFalse(self.config.exists())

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
        for action in (LAUNCH, ('run', 'qa', 'tab', 'list'), ('fingerprint', 'qa')):
            self.invoke(*action, ok=False)
            self.assertFalse(self.log.exists())

    def test_borrow_and_run_arguments(self):
        for option in (['--auto-connect'], ['--cdp', '12345'], ['--profile', '/tmp/test profile']):
            self.invoke('borrow', 'qa', *option)
            self.assertEqual(json.loads(self.log.read_text())[0], ['--session', 'qa', *option, 'tab', 'list', '--json'])
        for option in ([], ['--cdp'], ['--profile','--cdp'], ['--auto-connect','--auto-connect'],
                       ['--cdp','12','open','url'], ['--auto-connect','--profile','x']):
            self.invoke('borrow', 'qa', *option, ok=False)
            self.assertFalse(self.log.exists())
        self.invoke('run', 'qa', 'tab', 'list', '--json')
        self.assertEqual(json.loads(self.log.read_text())[0], ['--session', 'qa', 'tab', 'list', '--json'])
        for flag in ('--no-auto-connect', '--session=other', '--config', '--profile'):
            self.invoke('run', 'qa', 'snapshot', flag, ok=False)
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
            self.reply(lifecycle={'settings': {'changes': [{'option': setting}]}})
            self.invoke(*LAUNCH, ok=False)
