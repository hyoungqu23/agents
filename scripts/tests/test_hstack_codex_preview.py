import json
from pathlib import Path
import sys
import tempfile
import unittest

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hstack_codex_preview as preview


class CodexPreviewTests(unittest.TestCase):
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
            skills[0].write_text('manually edited')
            self.assertNotEqual(preview.snapshot(first), preview.snapshot(second))
