"""Synthetic file/record regressions; no browser/defect-detection quality claims."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

ROOT = Path(__file__).resolve().parents[2]
_module = importlib.util.spec_from_file_location('dogfood_result', ROOT / 'plugins/build/skills/dogfood/scripts/dogfood_result.py')
gate = importlib.util.module_from_spec(_module)
_module.loader.exec_module(gate)


def png(width=2, height=2):
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress((b'\0' + b'\xff\xff\xff' * width) * height)) + chunk(b'IEND', b'')


class DogfoodResultTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.source, self.state = self.root / 'source', self.root / 'run'
        self.source.mkdir(); self.state.mkdir()
        (self.source / 'app.js').write_text('Source before QA')
        self.run_path = self.state / 'run.json'
        self.before, self.after = self.state / 'before.json', self.state / 'after.json'
        (self.state / 'screen.png').write_bytes(png())
        (self.state / 'trace.txt').write_text('Synthetic mechanical-test trace, not actual image inspection')
        self.entries = [{'path': f, 'sha256': hashlib.sha256((self.state / f).read_bytes()).hexdigest()} for f in ('screen.png', 'trace.txt')]
        self.run = {'schema_version': 1, 'browser': {'driver': 'orca', 'ownership': 'own', 'browserPageId': 'page'},
                    'target': {'url': 'http://127.0.0.1/', 'environment': 'fixture', 'role': 'anonymous',
                               'backend': 'fixture', 'served_build': 'test', 'local_root': str(self.source)},
                    'journeys': [{'id': 'J-1', 'goal': 'Inspect fixture'}],
                    'checks': [{'id': 'C-1', 'journey': 'J-1', 'required': True, 'axis': 'visual', 'purpose': 'Visibility',
                                'expectation': {'source': 'request', 'text': 'Readable content', 'certainty': 'confirmed'},
                                'status': 'passed', 'detail': 'Synthetic normal record', 'evidence': self.entries,
                                'visual': {'image': 'screen.png', 'inspected': True, 'inspection_trace': 'trace.txt',
                                           'pixels': [2, 2], 'css_viewport': [2, 2], 'dpr': 1, 'scale': 1,
                                           'capture': 'viewport', 'comparison_scope': 'Full synthetic fixture', 'observation': 'Synthetic image record'}}],
                    'issues': [], 'data_operations': []}
        self.recapture()

    def write(self, path, value):
        path.write_text(json.dumps(value))

    def recapture(self):
        self.write(self.run_path, self.run)
        snapshot = gate.capture(self.run_path)
        self.write(self.before, snapshot); self.write(self.after, snapshot)
        for c in self.run['checks']:
            c['target'] = snapshot.get('check_targets', {}).get(c['id'], snapshot['digest'])
        self.run['target_evidence'] = {'target': snapshot.get('observation_target', snapshot['digest']), 'evidence': [self.entries[1]]}
        for i in self.run['issues']:
            i['target'] = next(c['target'] for c in self.run['checks'] if c['id'] == i['check'])

    def assess(self):
        self.write(self.run_path, self.run)
        return gate.assess(self.run_path, self.before, self.after)

    def issue(self, classification='reproduced'):
        return {'id': 'I-1', 'check': 'C-1', 'target': self.run['checks'][0]['target'], 'expected': 'Readable',
                'actual': 'Clipped', 'steps': 'Open page with stated viewport/data', 'impact': 'Cannot read result',
                'attempts': 2, 'classification': classification, 'evidence': self.entries}

    def test_missing_nofollow_reports_cli_error(self):
        import contextlib
        import io
        error = io.StringIO()
        args = ['dogfood_result', 'capture', '--run', str(self.run_path), '--output', str(self.state / 'unused.json')]
        with patch.object(gate.os, 'O_NOFOLLOW', None, create=True), patch.object(sys, 'argv', args), contextlib.redirect_stderr(error):
            self.assertEqual(gate.main(), 1)
        self.assertEqual(error.getvalue().strip(), 'Unsupported platform: safe input reads require O_NOFOLLOW')

    def test_complete_and_no_issues_observed(self):
        self.assertEqual(self.assess()['status'], 'complete')
        self.assertEqual(self.assess()['product_result'], 'no_issues_observed')

    def test_standalone_install_captures_and_assesses_from_another_directory(self):
        scripts = self.root / '설치 경로' / 'scripts'
        shutil.copytree(ROOT / 'plugins/build/skills/dogfood/scripts', scripts)
        command = [sys.executable, '-B', scripts / 'dogfood_result.py']
        self.write(self.run_path, self.run)
        before = self.state / 'installed-before.json'
        after = self.state / 'installed-after.json'
        for path in (before, after):
            subprocess.run(command + ['capture', '--run', self.run_path, '--output', path],
                           cwd=self.source, check=True, capture_output=True)
        output = self.state / 'installed-assessment.json'
        subprocess.run(command + ['assess', '--run', self.run_path, '--before', before, '--after', after,
                                  '--output', output], cwd=self.source, check=True, capture_output=True)
        self.assertEqual(json.loads(output.read_text())['status'], 'complete')

    def test_complete_and_issues_found_are_independent(self):
        self.run['checks'][0]['status'] = 'failed'; self.run['issues'] = [self.issue()]
        value = self.assess()
        self.assertEqual((value['status'], value['product_result']), ('complete', 'issues_found'))

    def test_blocked_required_check_is_not_complete(self):
        self.run['checks'][0].update(status='blocked', reason='Image viewer unavailable')
        self.assertEqual(self.assess()['status'], 'blocked')

    def test_skip_requires_reason_and_remains_gap(self):
        self.run['checks'][0].update(status='skipped', reason='Tool unavailable')
        self.assertNotEqual(self.assess()['status'], 'complete')
        del self.run['checks'][0]['reason']
        self.assertEqual(self.assess()['status'], 'invalid')

    def test_source_change_invalidates_record(self):
        (self.source / 'app.js').write_text('Source after QA')
        self.assertEqual(self.assess()['status'], 'invalid')

    def test_new_source_file_is_in_inventory(self):
        (self.source / 'new.js').write_text('new behavior')
        self.assertEqual(self.assess()['status'], 'invalid')

    def test_target_or_role_change_invalidates(self):
        self.run['target']['role'] = 'other-role'
        self.assertEqual(self.assess()['status'], 'invalid')

    def test_required_scope_cannot_be_removed_or_weakened(self):
        self.run['checks'][0]['required'] = False
        self.assertEqual(self.assess()['status'], 'invalid')

    def test_added_exploration_checks_are_allowed_after_recapture(self):
        prior_check = copy.deepcopy(self.run['checks'][0])
        prior_target_evidence = copy.deepcopy(self.run['target_evidence'])
        self.run['checks'].append({**self.run['checks'][0], 'id': 'C-2', 'axis': 'functional'})
        self.write(self.run_path, self.run)
        target = gate.capture(self.run_path); self.write(self.after, target)
        self.run['checks'][-1]['target'] = target['digest']
        self.assertEqual(self.assess()['status'], 'complete')
        self.assertEqual(self.run['checks'][0], prior_check)
        self.assertEqual(self.run['target_evidence'], prior_target_evidence)

    def test_repeated_exploration_preserves_prior_checks_and_issues(self):
        self.run['checks'][0]['status'] = 'failed'
        self.run['issues'] = [self.issue('observed_once')]
        for number in (2, 3):
            prior_checks = copy.deepcopy(self.run['checks'])
            prior_issues = copy.deepcopy(self.run['issues'])
            added = {**self.run['checks'][0], 'id': f'C-{number}', 'axis': 'functional', 'status': 'passed'}
            self.run['checks'].append(added)
            self.write(self.run_path, self.run)
            target = gate.capture(self.run_path); self.write(self.after, target)
            added['target'] = target['check_targets'][added['id']]
            self.assertEqual(self.assess()['status'], 'complete')
            self.assertEqual(self.run['checks'][:-1], prior_checks)
            self.assertEqual(self.run['issues'], prior_issues)

    def test_check_target_binds_its_definition_and_journey(self):
        original = gate.capture(self.run_path)
        for field in ('expectation', 'journey'):
            with self.subTest(field=field):
                changed = copy.deepcopy(self.run)
                if field == 'expectation':
                    changed['checks'][0]['expectation']['text'] = 'Another outcome'
                else:
                    changed['journeys'][0]['goal'] = 'Another journey'
                self.write(self.run_path, changed)
                target = gate.capture(self.run_path)
                self.assertEqual(target['observation_target'], original['observation_target'])
                self.assertNotEqual(target['check_targets']['C-1'], original['check_targets']['C-1'])

    def test_browser_identity_binds_initial_capture_and_observations(self):
        original = {'driver': 'agent-browser', 'ownership': 'own', 'session': 'qa', 'tabId': 't1',
                    'targetId': 'first', 'cdpFingerprint': 'a' * 64}
        self.run['browser'] = original.copy()
        self.recapture()
        old_check = self.run['checks'][0]['target']
        old_target = self.run['target_evidence']['target']
        self.run['browser']['capabilities'] = ['screenshots']
        self.assertEqual(self.assess()['status'], 'complete')
        for field, replacement in [('targetId', 'second'), ('cdpFingerprint', 'b' * 64), ('session', 'other')]:
            self.run['browser'] = {**original, field: replacement}
            self.write(self.run_path, self.run)
            new = gate.capture(self.run_path)
            self.assertNotEqual(new['observation_target'], old_target)
            self.assertNotEqual(new['check_targets']['C-1'], old_check)
            self.write(self.after, new)
            self.run['target_evidence']['target'] = new['observation_target']
            self.run['checks'][0]['target'] = new['check_targets']['C-1']
            self.assertEqual(self.assess()['status'], 'invalid')  # Unchanged original before.

    def test_orca_page_or_ownership_change_invalidates_resume(self):
        self.run['browser'] = {'driver': 'orca', 'ownership': 'own', 'browserPageId': 'one', 'orcaVersion': '1'}
        self.recapture()
        self.run['browser']['browserPageId'] = 'two'
        self.assertEqual(self.assess()['status'], 'invalid')
        self.run['browser'].update(browserPageId='one', ownership='borrowed')
        self.assertEqual(self.assess()['status'], 'invalid')
        del self.run['browser']
        self.assertEqual(self.assess()['status'], 'invalid')

    def test_borrowed_tab_binds_without_endpoint(self):
        self.run['browser'] = {'driver': 'agent-browser', 'ownership': 'borrowed', 'session': 'qa',
                               'tabId': 't1', 'targetId': 'first'}
        self.recapture()
        self.assertEqual(self.assess()['status'], 'complete')
        self.run['browser']['targetId'] = 'replacement'
        self.assertEqual(self.assess()['status'], 'invalid')

    def test_recorded_endpoint_must_be_a_sha256_digest(self):
        browser = {'driver': 'agent-browser', 'session': 'qa', 'tabId': 't1', 'targetId': 'first'}
        for ownership in ('own', 'borrowed'):
            for fingerprint in ('unknown', 'a' * 63, 'g' * 64, 123):
                with self.subTest(ownership=ownership, fingerprint=fingerprint):
                    self.run['browser'] = {**browser, 'ownership': ownership, 'cdpFingerprint': fingerprint}
                    self.recapture()
                    assessed = self.assess()
                    self.assertEqual(assessed['status'], 'partial')
                    self.assertIn({'reason': 'browser_identity_unverified'}, assessed['gaps'])

    def test_unbound_visual_issue_needs_an_independent_failure_for_issues_found(self):
        self.run.pop('browser')
        self.run['checks'][0]['status'] = 'failed'
        self.run['issues'] = [self.issue('observed_once')]
        self.recapture()
        assessed = self.assess()
        self.assertEqual((assessed['status'], assessed['product_result']), ('partial', 'undetermined'))
        self.assertIn({'reason': 'browser_identity_unverified'}, assessed['gaps'])

        self.run['checks'].append({**self.run['checks'][0], 'id': 'C-2', 'axis': 'functional'})
        self.run['issues'].append({**self.issue(), 'id': 'I-2', 'check': 'C-2'})
        self.recapture()
        assessed = self.assess()
        self.assertEqual((assessed['status'], assessed['product_result']), ('partial', 'issues_found'))

    def test_legacy_browser_snapshot_does_not_vouch_for_new_tab_identity(self):
        self.run['browser'] = {'driver': 'agent-browser', 'ownership': 'own', 'session': 'qa',
                               'tabId': 't1', 'targetId': 'first', 'cdpFingerprint': 'a' * 64}
        self.write(self.run_path, self.run)
        legacy = gate.capture(self.run_path, schema_version=1)
        self.write(self.before, legacy); self.write(self.after, legacy)
        self.run['checks'][0]['target'] = legacy['check_targets']['C-1']
        self.run['target_evidence']['target'] = legacy['observation_target']
        self.assertIn('browser_identity_unverified', str(self.assess()['gaps']))

    def test_new_check_cannot_borrow_another_checks_target(self):
        self.run['checks'].append({**self.run['checks'][0], 'id': 'C-2', 'axis': 'functional'})
        self.write(self.run_path, self.run)
        self.write(self.after, gate.capture(self.run_path))
        self.assertEqual(self.assess()['status'], 'invalid')

    def test_changed_added_check_requires_fresh_observation(self):
        added = {**self.run['checks'][0], 'id': 'C-2', 'axis': 'functional'}
        self.run['checks'].append(added)
        self.write(self.run_path, self.run)
        captured = gate.capture(self.run_path); self.write(self.after, captured)
        added['target'] = captured['check_targets']['C-2']
        self.assertEqual(self.assess()['status'], 'complete')
        added['expectation'] = {**added['expectation'], 'text': 'A changed expected outcome'}
        self.write(self.run_path, self.run)
        self.write(self.after, gate.capture(self.run_path))
        self.assertEqual(self.assess()['status'], 'invalid')

    def test_visual_observation_requires_supported_browser(self):
        for browser in (None, {'driver': 'typo'}):
            self.run['browser'] = browser
            self.recapture()
            self.assertIn('browser_identity_unverified', str(self.assess()['gaps']))

    def test_legacy_captures_and_full_digest_observations_remain_readable(self):
        del self.run['browser']
        self.write(self.run_path, self.run)
        value = gate.capture(self.run_path, schema_version=1)
        for key in ('digest', 'observation_target', 'check_targets'):
            value.pop(key, None)
        value['digest'] = gate.digest(value)
        self.write(self.before, value); self.write(self.after, value)
        self.run['checks'][0]['target'] = value['digest']
        self.run['target_evidence']['target'] = value['digest']
        self.assertEqual(self.assess()['status'], 'complete')

    def test_new_check_cannot_claim_legacy_initial_scope_digest(self):
        value = gate.capture(self.run_path, schema_version=1)
        for key in ('digest', 'observation_target', 'check_targets'):
            value.pop(key, None)
        value['digest'] = gate.digest(value)
        self.write(self.before, value)
        self.run['checks'][0]['target'] = value['digest']
        self.run['checks'].append({**self.run['checks'][0], 'id': 'C-2', 'axis': 'functional'})
        self.write(self.run_path, self.run)
        self.write(self.after, gate.capture(self.run_path))
        self.assertEqual(self.assess()['status'], 'invalid')

    def test_stale_evidence_not_retargeted_automatically(self):
        self.run['checks'][0]['target'] = 'old target'
        self.assertEqual(self.assess()['status'], 'invalid')

    def test_missing_or_changed_image_fails(self):
        (self.state / 'screen.png').write_bytes(b'')
        self.assertEqual(self.assess()['status'], 'invalid')

    def test_visual_dom_only_cannot_pass(self):
        self.run['checks'][0].pop('visual')
        self.assertEqual(self.assess()['status'], 'invalid')

    def test_wrong_capture_dimensions_fail(self):
        self.run['checks'][0]['visual']['pixels'] = [3, 2]
        self.assertEqual(self.assess()['status'], 'invalid')

    def test_missing_image_inspection_trace_fails(self):
        self.run['checks'][0]['visual']['inspection_trace'] = 'not-captured.txt'
        self.assertEqual(self.assess()['status'], 'invalid')

    def test_jpeg_host_capture_metadata_is_supported_without_conversion(self):
        header = b'\xff\xd8\xff\xc0' + struct.pack('>HBHHBBB', 11, 8, 4, 6, 1, 1, 0) + b'\xff\xd9'
        self.assertEqual(gate.image_dimensions(header), [6, 4])
        with self.assertRaises(gate.RecordError):
            gate.image_dimensions(header[:7])

    def test_evidence_path_escape_and_symlink_fail(self):
        self.run['checks'][0]['evidence'] = [{'path': '../source/app.js', 'sha256': 'wrong'}]
        self.assertEqual(self.assess()['status'], 'invalid')
        link = self.state / 'link.txt'; link.symlink_to(self.source / 'app.js')
        self.run['checks'][0]['evidence'] = [{'path': 'link.txt', 'sha256': 'wrong'}]
        self.assertEqual(self.assess()['status'], 'invalid')

    def test_unknown_intent_is_not_no_issues_pass(self):
        self.run['checks'][0]['expectation']['certainty'] = 'needs_intent'
        self.recapture()
        value = self.assess()
        self.assertNotEqual(value['status'], 'complete')
        self.assertEqual(value['product_result'], 'undetermined')

    def test_observed_once_is_retained(self):
        self.run['checks'][0]['status'] = 'failed'; self.run['issues'] = [self.issue('observed_once')]
        self.assertEqual(self.assess()['product_result'], 'issues_found')

    def test_failed_check_without_observed_issue_is_invalid(self):
        self.run['checks'][0]['status'] = 'failed'
        self.assertEqual(self.assess()['status'], 'invalid')

    def test_uncertain_write_and_pending_cleanup_are_gaps(self):
        self.run['data_operations'] = [{'id': 'D-1', 'created_ids': [], 'outcome': 'unknown', 'cleanup': 'pending', 'detail': 'Lost response; requery needed'}]
        self.assertEqual(self.assess()['status'], 'partial')
        self.run['data_operations'][0].update(outcome='confirmed', created_ids=['exact-id'], cleanup='done', evidence=[self.entries[1]])
        self.assertEqual(self.assess()['status'], 'complete')

    def test_confirmed_har_export_with_unverified_removal_is_partial(self):
        self.run['data_operations'] = [{'id': 'HAR-1', 'created_ids': ['/private/tmp/run.har'],
                                        'outcome': 'confirmed', 'cleanup': 'pending',
                                        'detail': 'Export confirmed, removal unverified', 'evidence': [self.entries[1]]}]
        self.assertEqual(self.assess()['status'], 'partial')
        self.run['data_operations'][0]['cleanup'] = 'done'
        self.assertEqual(self.assess()['status'], 'complete')

    def test_mocked_or_unqueried_persistence_cannot_complete(self):
        self.run['checks'].append({**self.run['checks'][0], 'id': 'C-2', 'axis': 'persistence'})
        self.recapture()
        self.assertIn('real_persistence_unverified', str(self.assess()))
        self.run['checks'][1]['persistence'] = {'mode': 'real_api', 'requery_trace': 'trace.txt'}
        self.assertEqual(self.assess()['status'], 'complete')

    def test_unknown_served_build_cannot_confirm_a_revision(self):
        self.run['target'].update(desired_revision='specified-commit', served_build='unknown')
        self.recapture()
        self.assertIn('served_revision_unverified', str(self.assess()))

    def test_target_observation_is_required(self):
        self.run.pop('target_evidence')
        self.assertIn('target_unverified', str(self.assess()))

    def test_known_build_without_served_revision_cannot_confirm_requested_code(self):
        self.run['target'].update(desired_revision='commit:' + '1' * 40, served_build='commit:' + '2' * 40)
        self.recapture()
        self.assertIn('served_revision_unverified', str(self.assess()))
        self.assertNotEqual(self.assess()['status'], 'complete')

    def test_known_wrong_served_revision_invalidates_target(self):
        self.run['target'].update(desired_revision='1' * 40, served_revision='2' * 40, served_build='deployment-42')
        self.recapture()
        self.assertEqual(self.assess()['status'], 'invalid')

    def test_matching_revision_with_distinct_deployment_id_can_complete(self):
        revision = 'abcdef0123' * 4
        self.run['target'].update(desired_revision=' commit:' + revision.upper() + ' ', served_revision=revision, served_build='deployment-42')
        self.recapture()
        self.assertEqual(self.assess()['status'], 'complete')

    def test_unknown_served_revision_does_not_match_known_build_id(self):
        for served in ('unknown', 'commit:unknown'):
            with self.subTest(served=served):
                self.run['target'].update(desired_revision='1' * 40, served_revision=served, served_build='deployment-42')
                self.recapture()
                self.assertIn('served_revision_unverified', str(self.assess()))

    def test_passed_check_and_confirmed_failure_are_contradictory(self):
        for classification in ('reproduced', 'observed_once', 'intermittent'):
            with self.subTest(classification=classification):
                issue = self.issue(classification)
                issue['expected'] = self.run['checks'][0]['expectation']['text']
                self.run['issues'] = [issue]
                self.assertEqual(self.assess()['status'], 'invalid')

    def test_unverified_exploration_lead_does_not_turn_a_pass_into_failure(self):
        self.run['issues'] = [self.issue('unverified')]
        value = self.assess()
        self.assertEqual((value['status'], value['product_result']), ('complete', 'undetermined'))

    def test_empty_revision_after_prefix_normalization_is_invalid(self):
        for field in ('desired_revision', 'served_revision'):
            with self.subTest(field=field):
                run = copy.deepcopy(self.run)
                run['target'][field] = 'commit:   '
                self.write(self.run_path, run)
                with self.assertRaises(gate.RecordError):
                    gate.capture(self.run_path)


if __name__ == '__main__':
    unittest.main()
