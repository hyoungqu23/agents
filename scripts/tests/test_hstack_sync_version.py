"""Recheck the same open PR head after the base branch releases its version."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_hstack_sync_version as sync


def manifest_response(text):
    blob = {'__typename': 'Blob', 'text': text, 'isTruncated': False} if text is not None else None
    return {'data': {'repository': {'revision': {'__typename': 'Commit'}, 'manifest': blob}}}


class SyncVersionTests(unittest.TestCase):
    def test_main_overtakes_an_open_sync_pr(self):
        versions = {'main': '0.6.9', 'abc': '0.6.10'}
        published = []
        repo = 'owner/project'

        def api(endpoint, *options):
            if '/pulls?' in endpoint:
                return [{'head': {'repo': {'full_name': repo}, 'sha': 'abc'}}]
            if endpoint == 'graphql':
                fields = dict(option.split('=', 1) for option in options if option != '-f')
                self.assertEqual((fields['owner'], fields['name']), ('owner', 'project'))
                self.assertEqual(fields['path'], f"{fields['ref']}:plugins/hstack/.claude-plugin/plugin.json")
                return manifest_response(json.dumps({'version': versions[fields['ref']]}))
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

    def test_push_posts_failure_without_failing_the_main_commit(self):
        pull = {'head': {'repo': {'full_name': 'owner/project'}, 'sha': 'abc'}}
        with patch.object(sync, 'api', side_effect=[[pull], {}, {}]) as api, \
                patch.object(sync, 'version', return_value=(0, 6, 10)):
            sync.check('owner/project', 'url', event='push')
        self.assertIn('state=failure', api.call_args.args)
        self.assertEqual(api.call_args.args[0], 'repos/owner/project/statuses/abc')

    def test_invalid_pr_manifest_errors_on_the_pr_but_not_on_main_push(self):
        pull = {'head': {'repo': {'full_name': 'owner/project'}, 'sha': 'abc'}}
        main = manifest_response('{"version":"0.6.3"}')
        for raw in ('{"version":"0.7"}', '{}', 'bad json', None):
            manifest = manifest_response(raw)
            for event in ('push', 'pull_request'):
                responses = [[pull], {}, main, manifest, {}]
                with self.subTest(raw=raw, event=event), patch.object(sync, 'api', side_effect=responses) as api:
                    if event == 'push':
                        sync.check('owner/project', 'url', event=event)
                    else:
                        with self.assertRaises(ValueError):
                            sync.check('owner/project', 'url', event=event)
                    pending, final = api.call_args_list[1], api.call_args_list[-1]
                    self.assertIn('state=pending', pending.args)
                    self.assertIn('state=error', final.args)
                    self.assertEqual(pending.args[0], final.args[0])
                    self.assertIn('ref=abc', api.call_args_list[-2].args)

    def test_push_still_reports_failures_in_main_or_the_status_api(self):
        pull = {'head': {'repo': {'full_name': 'owner/project'}, 'sha': 'abc'}}
        valid = manifest_response('{"version":"0.7.0"}')
        invalid = manifest_response('{"version":"0.7"}')
        missing = manifest_response(None)
        unreadable = {'data': {'repository': {'revision': None, 'manifest': None}}}
        truncated = manifest_response('{"version":"0.7.0"}')
        truncated['data']['repository']['manifest']['isTruncated'] = True
        transport_error = sync.subprocess.CalledProcessError(1, 'gh')
        for responses, expected in (([invalid, {}], ValueError),
                                    ([missing, {}], ValueError),
                                    ([valid, unreadable, {}], ValueError),
                                    ([valid, truncated, {}], ValueError),
                                    ([transport_error, {}], sync.subprocess.CalledProcessError),
                                    ([valid, transport_error, {}], sync.subprocess.CalledProcessError),
                                    ([valid, invalid, transport_error], sync.subprocess.CalledProcessError)):
            calls = [[pull], {}, *responses]
            with self.subTest(responses=responses), patch.object(sync, 'api', side_effect=calls) as api:
                with self.assertRaises(expected):
                    sync.check('owner/project', 'url', event='push')
                self.assertIn('state=error', api.call_args.args)

    def test_read_errors_replace_pending_on_the_same_head(self):
        pull = {'head': {'repo': {'full_name': 'owner/project'}, 'sha': 'abc'}}
        for error in (ValueError('invalid version'), sync.subprocess.CalledProcessError(1, 'gh')):
            for values in ([error], [(0, 6, 10), error]):
                with self.subTest(values=values), patch.object(sync, 'version', side_effect=values), \
                        patch.object(sync, 'api', side_effect=[[pull], {}, {}]) as api:
                    with self.assertRaises((ValueError, sync.subprocess.CalledProcessError)):
                        sync.check('owner/project', 'url')
                    pending, final = api.call_args_list[1:]
                    self.assertIn('state=pending', pending.args)
                    self.assertIn('state=error', final.args)
                    self.assertEqual(pending.args[0], final.args[0])

    def test_no_same_repository_pr(self):
        for rows in ([], [{'head': {'repo': {'full_name': 'fork/project'}}}]):
            with patch.object(sync, 'api', return_value=rows) as api:
                sync.check('owner/project', 'url')
                self.assertEqual(api.call_count, 1)
