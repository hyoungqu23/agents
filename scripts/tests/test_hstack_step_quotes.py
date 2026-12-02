"""Check the Orca adapter's quotations against the steps it overrides."""
import re
import tempfile
import unittest
from pathlib import Path


ADAPTER = Path(__file__).resolve().parents[2] / 'plugins/hstack/docs/harness/orca.md'
TABLES = {'steps-this-replaces': 14, 'overrides': 13}
# Each source cell has one or more links separated by <br>. A link cites a
# numbered playbook step or a skill heading and can quote more than one phrase.
CITATION = re.compile(
    r'\[[^\]]+\]\((\.\./\.\./skills/[\w/-]+\.md)#([\w-]+)\)(?: step ([1-9]\d*))?, '
    r'("[^"]+"(?: and "[^"]+")*)'
)


def section(text, anchor):
    headings = re.split(r'^#{1,6} (.+)$', text, flags=re.MULTILINE)
    matches = [title + body for title, body in zip(headings[1::2], headings[2::2])
               if re.sub(r'[^\w -]', '', title.lower()).replace(' ', '-') == anchor]
    if len(matches) != 1:
        raise ValueError(f'expected one heading #{anchor}, found {len(matches)}')
    return matches[0]


def numbered_step(text, number):
    lines = text.splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith(f'{number}. ')]
    if len(starts) != 1:
        raise ValueError(f'expected one step {number}, found {len(starts)}')
    start, = starts
    body = [lines[start]]
    for line in lines[start + 1:]:
        if re.match(r'^(?:\d+\. |#{1,6} )', line):
            break
        if not body[-1].strip() and line and not line[0].isspace():
            break  # An unindented paragraph after a blank line is outside the list.
        body.append(line)
    return '\n'.join(body)


def citations(adapter, table):
    lines = section(adapter.read_text(), table).splitlines()
    _, header, separator, *rows = (line for line in lines if line.strip())
    if not header.startswith('| pstack ') or separator != '| --- | --- |':
        raise ValueError(f'{adapter.name}#{table}: expected the pstack source table')
    for row in rows:
        if not row.startswith('| ') or not row.endswith(' |'):
            raise ValueError(f'{adapter.name}#{table}: expected a table row: {row}')
        source, _ = row[2:-2].split(' | ', 1)
        for reference in source.split('<br>'):
            match = CITATION.fullmatch(reference)
            if not match:
                raise ValueError(f'{adapter.name}#{table}: invalid source citation: {reference}')
            path, anchor, number, phrases = match.groups()
            if '/playbooks/' in path and not number:
                raise ValueError(f'{adapter.name}#{table}: playbook citation needs a step: {reference}')
            for quote in re.findall(r'"([^"]+)"', phrases):
                yield path, anchor, number, quote


def missing_quotes(adapter, table):
    checked = 0
    problems = []
    for path, anchor, number, quote in citations(adapter, table):
        checked += 1
        location = f'{path}#{anchor}'
        if number:
            location += f' step {number}'
        try:
            scope = section((adapter.parent / path).read_text(), anchor)
            if number:
                scope = numbered_step(scope, number)
        except (OSError, ValueError) as error:
            problems.append(f'{location}: {error}')
            continue
        if quote not in ' '.join(scope.split()):
            problems.append(f'{location}: missing "{quote}"')
    return checked, problems


class AdapterStepQuoteTests(unittest.TestCase):
    def test_every_quote_in_the_shipped_tables(self):
        for table, expected in TABLES.items():
            with self.subTest(table=table):
                checked, problems = missing_quotes(ADAPTER, table)
                self.assertEqual(problems, [])
                self.assertEqual(checked, expected)

    def test_quote_moved_to_another_step_or_phase(self):
        # A file-wide search would pass both before and after these moves.
        with tempfile.TemporaryDirectory() as temp:
            plugin = Path(temp)
            adapter = plugin / 'docs/harness/orca.md'
            adapter.parent.mkdir(parents=True)
            adapter.write_text(
                '### Overrides\n\n| pstack text or step | Here |\n| --- | --- |\n'
                '| [Perf issue](../../skills/poteto-mode/playbooks/perf-issue.md#perf-issue) step 1, '
                '"via the matching control skill" | Run it |\n'
                '| [Phase C](../../skills/figure-it-out/SKILL.md#phase-c), '
                '"Pair delegated work with a judge" | Verify it |\n'
            )
            perf = plugin / 'skills/poteto-mode/playbooks/perf-issue.md'
            phases = plugin / 'skills/figure-it-out/SKILL.md'
            perf.parent.mkdir(parents=True)
            phases.parent.mkdir(parents=True)
            baseline = 'Capture a baseline trace via the matching control skill.'
            judge = 'Pair delegated work with a judge.'
            perf.write_text(f'### Perf issue\n1. {baseline}\n2. Trace the code.\n')
            phases.write_text(f'## Phase C\n{judge}\n## Phase D\nKeep the audit trail.\n')
            self.assertEqual(missing_quotes(adapter, 'overrides'), (2, []))

            perf.write_text(f'### Perf issue\n1. Trace the code.\n2. {baseline}\n')
            phases.write_text(f'## Phase C\nKeep the audit trail.\n## Phase D\n{judge}\n')
            _, problems = missing_quotes(adapter, 'overrides')
            self.assertEqual(problems, [
                '../../skills/poteto-mode/playbooks/perf-issue.md#perf-issue step 1: missing "via the matching control skill"',
                '../../skills/figure-it-out/SKILL.md#phase-c: missing "Pair delegated work with a judge"',
            ])
            adapter.write_text(adapter.read_text().replace(' step 1,', ','))
            with self.assertRaisesRegex(ValueError, 'playbook citation needs a step'):
                missing_quotes(adapter, 'overrides')


if __name__ == '__main__':
    unittest.main()
