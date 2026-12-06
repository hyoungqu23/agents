"""Recheck the same open PR head after the base branch releases its version."""
import base64
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_hstack_sync_version as sync


class SyncVersionTests(unittest.TestCase):
    def test_main_overtakes_an_open_sync_pr(self):
        versions = {'main': '0.6.9', 'abc': '0.6.10'}
        published = []
        repo = 'owner/project'

        def api(endpoint, *options):
            if '/pulls?' in endpoint:
                return [{'head': {'repo': {'full_name': repo}, 'sha': 'abc'}}]
            if '/contents/' in endpoint:
                version = versions[endpoint.split('ref=')[1]]
                return {'content': base64.b64encode(json.dumps({'version': version}).encode())}
            self.assertEqual(endpoint, 'repos/owner/project/statuses/abc')
            published.append(next(arg for arg in options if arg.startswith('state=')))

        with patch.object(sync, 'api', api):
            sync.check(repo, 'https://example.com/run')
            for current in ('0.6.10', '0.7.0'):
                versions['main'] = current
                with self.assertRaises(SystemExit):
                    sync.check(repo, 'https://example.com/run')
            versions['abc'] = '0.7.1'
            sync.check(repo, 'https://example.com/run')
        self.assertEqual(published[1::2], ['state=success', 'state=failure', 'state=failure', 'state=success'])

    def test_no_same_repository_pr(self):
        for rows in ([], [{'head': {'repo': {'full_name': 'fork/project'}}}]):
            with patch.object(sync, 'api', return_value=rows) as api:
                sync.check('owner/project', 'url')
                self.assertEqual(api.call_count, 1)
