import json
import shutil
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hstack_codex_preview as preview


class CodexPreviewTests(unittest.TestCase):
    def test_only_hm2_hstack_uses_the_generated_path(self):
        import codex_plugins
        entry = {'name': 'hstack', 'source': {'source': 'local', 'path': './codex/hstack'}}
        market = {'name': 'hm2', 'plugins': [entry]}
        self.assertEqual(codex_plugins.listed_plugins(market), ['hstack'])
        entry['source']['path'] = './plugins/hstack'
        with self.assertRaisesRegex(SystemExit, 'codex/hstack'):
            codex_plugins.listed_plugins(market)
        market['name'] = preview.MARKET
        self.assertEqual(codex_plugins.listed_plugins(market), ['hstack'])

    def test_hm2_release_refreshes_only_hstack_and_checks_drift(self):
        import sync_upstream_pr as sync
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp).resolve()
            source = repo / 'plugins/hstack'
            shutil.copytree(preview.SOURCE, source)
            preview.write_json(repo / '.claude-plugin/marketplace.json', json.loads(
                (preview.SOURCE.parents[1] / '.claude-plugin/marketplace.json').read_text()))
            catalog = repo / '.agents/plugins/marketplace.json'
            other = {'name': 'other', 'source': {'source': 'local', 'path': './plugins/other'}}
            preview.write_json(catalog, {'name': 'hm2', 'plugins': [other]})
            preview.publish(repo)
            target = repo / 'codex/hstack'
            manifest = target / '.codex-plugin/plugin.json'
            old = json.loads(manifest.read_text())['version']
            self.assertFalse((source / '.codex-plugin').exists())
            self.assertFalse((target / '.claude-plugin').exists())
            subprocess.run(['git', 'init', '-q'], cwd=repo, check=True)
            subprocess.run(['git', 'add', '.'], cwd=repo, check=True)
            subprocess.run(['git', '-c', 'user.email=test@example.org', '-c', 'user.name=Test',
                            'commit', '-qm', 'fixture'], cwd=repo, check=True)
            with patch.object(sync.import_upstream, 'upstream_changed', return_value=True), \
                    patch.object(sync.import_upstream, 'sync', return_value={'conflicts': []}), \
                    patch.object(sync, 'skill_decisions', return_value=([], set())), \
                    patch.object(sync, 'body', return_value='sync'):
                sync.prepare(repo, source, repo / 'upstream', '2026-12-14')
            preview.publish(repo, check=True)
            version = sync.bump_patch(old)
            self.assertEqual(json.loads(manifest.read_text())['version'], version)
            market = json.loads(catalog.read_text())
            sibling, entry = market['plugins']
            self.assertEqual(sibling, other)
            self.assertEqual(entry['source']['path'], './codex/hstack')
            self.assertEqual(entry['version'], version)
            entry['version'] = old
            preview.write_json(catalog, market)
            with self.assertRaisesRegex(ValueError, 'stale'):
                preview.publish(repo, check=True)
            preview.publish(repo)
            manifest.write_text('local edit')
            with self.assertRaisesRegex(ValueError, 'stale'):
                preview.publish(repo, check=True)
            with self.assertRaisesRegex(ValueError, 'preserve local changes'):
                preview.publish(repo)
            self.assertEqual(manifest.read_text(), 'local edit')

    def test_new_skill_without_an_adapter_needs_a_decision(self):
        with tempfile.TemporaryDirectory() as temp:
            plugin = Path(temp)
            docs = plugin / 'docs/harness'
            docs.mkdir(parents=True)
            for name in ('common', 'claude', 'codex'):
                (docs / f'{name}.md').write_text('# Adapter\n')
            skill = plugin / 'skills/new/SKILL.md'
            skill.parent.mkdir(parents=True)
            skill.write_text('# New skill\n')
            check = preview.import_upstream.host_entry_problems
            self.assertTrue(check(plugin, {}, 'claude'))
            lock = {'host_neutral_skills': ['new']}
            self.assertFalse(check(plugin, lock, 'claude'))
            self.assertTrue(check(plugin, lock, 'codex'))
            skill.write_text('[Common](../../docs/harness/common.md) [Codex](../../docs/harness/codex.md)')
            self.assertFalse(check(plugin, lock, 'codex'))
            claude = '[Claude](../../docs/harness/claude.md)'
            common = '[Common](../../docs/harness/common.md)'
            skill.write_text(skill.read_text() + ' ' + claude)
            self.assertTrue(check(plugin, lock, 'codex'))
            for name in ('hstack', 'correct'):
                target = plugin / f'skills/{name}/SKILL.md'
                target.parent.mkdir()
                skill = skill.rename(target)
                skill.write_text(common)
                self.assertEqual(bool(check(plugin, {}, 'claude')), name != 'correct')
                skill.write_text('')
                self.assertTrue(check(plugin, {}, 'claude'))
                if name == 'hstack':
                    skill.write_text(claude + ' ' + common)
                    self.assertTrue(check(plugin, {}, 'claude'))
                    skill.write_text(common + ' ' + claude)
                    self.assertFalse(check(plugin, {}, 'claude'))

    def test_staged_release_regenerates_both_versions_and_rejects_drift(self):
        import sync_upstream_pr as sync
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'plugins/hstack'
            shutil.copytree(preview.SOURCE, source)
            market = root / '.claude-plugin/marketplace.json'
            market.parent.mkdir()
            shutil.copyfile(preview.SOURCE.parents[1] / '.claude-plugin/marketplace.json', market)
            changelog = source / 'CHANGELOG.md'
            changelog.write_text('## Unreleased\n\n- Pending change\n\n' + changelog.read_text())
            preview.build(root / 'unreleased', source)
            self.assertTrue(preview.check_notes('0.0.0', changelog.read_text(), allow_unreleased=True))
            name, version, notes = sync.planned_release(root, source)
            sync.release(root, source, name, version, sync.with_release(notes, version, '2026-12-14', 'Sync'))
            candidate = root / 'candidate'
            preview.build(candidate, source)
            generated = candidate / 'plugins/hstack/.codex-plugin/plugin.json'
            self.assertEqual(json.loads(generated.read_text())['version'], version)
            catalog = json.loads((candidate / '.agents/plugins/marketplace.json').read_text())
            self.assertEqual(catalog['plugins'][0]['version'], version)
            shutil.copyfile(preview.SOURCE.parents[1] / '.claude-plugin/marketplace.json', market)
            with self.assertRaisesRegex(ValueError, 'marketplace version'):
                preview.build(root / 'drift', source)

    def test_deterministic_self_contained_explicit_skills(self):
        with tempfile.TemporaryDirectory() as temp:
            first, second = Path(temp) / 'a', Path(temp) / 'b'
            preview.build(first)
            preview.build(second)
            self.assertEqual(preview.snapshot(first), preview.snapshot(second))
            root = first / 'plugins/hstack'
            skills = list(root.glob('skills/*/SKILL.md'))
            self.assertEqual({p.parent.name for p in skills},
                             {p.parent.name for p in preview.SOURCE.glob('skills/*/SKILL.md')})
            self.assertFalse((root / '.claude-plugin').exists())
            self.assertTrue((root / 'docs/harness/codex.md').is_file())
            self.assertTrue((root / 'scripts/hstack_seats.py').is_file())
            entry = (root / 'skills/hstack/SKILL.md').read_text()
            for text in ('$hstack:hstack', '$hstack:setup-pstack', 'Autopilot-stack', 'Babysit'):
                self.assertIn(text, entry)
            for name in ('poteto-agent', 'comment-sicko'):
                self.assertTrue((root / 'upstream-agents' / f'{name}.md').is_file())
            for p in skills:
                with self.subTest(skill=p.parent.name):
                    content = p.read_text()
                    self.assertNotIn('disable-model-invocation', content.split('---', 2)[1])
                    body = content.split('---', 2)[2].lstrip()
                    self.assertTrue(body.startswith('Read the [shared policy](../../docs/harness/common.md), '))
                    self.assertIn('(../../docs/harness/codex.md)', body.splitlines()[0])
                    self.assertNotIn('In Claude Code, read [the Claude Code adapter]', body)
                    self.assertNotIn('(../../docs/harness/claude.md)', body)
                    agent = yaml.safe_load((p.parent / 'agents/openai.yaml').read_text())
                    self.assertIs(agent['policy']['allow_implicit_invocation'], False)
                    self.assertTrue(agent['interface']['short_description'])
            manifest = json.loads((root / '.codex-plugin/plugin.json').read_text())
            original = json.loads((preview.SOURCE / '.claude-plugin/plugin.json').read_text())
            self.assertEqual(manifest['version'], original['version'])
            catalog = json.loads((first / '.agents/plugins/marketplace.json').read_text())
            self.assertEqual(catalog['plugins'][0]['version'], original['version'])
            skills[0].write_text('manually edited')
            self.assertNotEqual(preview.snapshot(first), preview.snapshot(second))
