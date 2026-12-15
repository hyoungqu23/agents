"""Check the shared policy's quotations against the steps it overrides."""
import re
import tempfile
import unittest
from pathlib import Path


ADAPTER = Path(__file__).resolve().parents[2] / 'plugins/hstack/docs/harness/common.md'
TABLES = {'steps-this-replaces': 20, 'overrides': 15}
# Each source cell has one or more links separated by <br>. A link cites a
# numbered playbook step or a skill heading and can quote more than one phrase.
CITATION = re.compile(
    r'\[[^\]]+\]\((\.\./\.\./skills/[\w/-]+\.md)#([\w-]+)\)(?: step ([1-9]\d*))?, '
    r'("[^"]+"(?: and "[^"]+")*)'
)


HEADING = re.compile(r'^ {0,3}(#{1,6})[ \t]+(.+)$')


def prose_lines(lines, *, list_indent=None):
    """Yield Markdown lines outside code blocks, preserving their original offsets."""
    fence = ''
    indented_code = False
    block_start = True
    list_columns = []
    for i, line in enumerate(lines):
        expanded = line.expandtabs(4)
        if list_indent is None and not fence and expanded.strip():
            indent = len(expanded) - len(expanded.lstrip(' '))
            while list_columns and indent < list_columns[-1]:
                list_columns.pop()
        column = list_columns[-1] if list_columns else list_indent or 0
        if column and expanded.startswith(' ' * column):
            expanded = expanded[column:]
        if not fence:
            if expanded.startswith('    ') and (indented_code or block_start):
                indented_code = True
                continue
            if expanded.strip():
                indented_code = False
        marker = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', expanded)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ''
                block_start = True
        elif marker and (marker[1][0] == '~' or '`' not in marker[2]):
            fence = marker[1]
        else:
            if list_indent is None:
                item = re.match(r'^ {0,3}(?:[-+*]|\d+[.)]) {1,4}(?=\S)', expanded)
                if item:
                    list_columns.append(column + item.end())
            block_start = not expanded.strip() or bool(HEADING.match(expanded))
            yield i, line


# Match inline code as a unit, before interpreting any comment delimiters
# inside it. Backtick runs must have equal length. A span can wrap a line
# within its Markdown block but cannot cross a blank line or an ATX heading.
CODE_OR_COMMENT = re.compile(
    r'(?<!`)(?P<ticks>`+)(?!`)(?:[^\n]|\n(?![ \t]*(?:\n|#{1,6}(?:\s|$))))*?'
    r'(?<!`)(?P=ticks)(?!`)|(?P<comment><!--.*?(?:-->|\Z))', re.S)


def section(text, anchor, *, include_subsections=False):
    # A comment may start before the cited heading or step. Mask code examples
    # first so a literal comment opener in example code cannot hide later prose.
    lines = text.splitlines()
    prose = dict(prose_lines(lines))
    structural = '\n'.join(prose.get(i, '') for i in range(len(lines)))
    visible = CODE_OR_COMMENT.sub(lambda m: '\n' * m[0].count('\n') if m['comment'] else m[0], structural)
    lines = [visible_line if i in prose else line
             for i, (visible_line, line) in enumerate(zip(visible.split('\n'), lines))]
    headings = []
    for i, line in prose_lines(lines):
        match = HEADING.match(line)
        if match:
            headings.append((i, len(match[1]), match[2]))
    matches = [n for n, (_, _, title) in enumerate(headings)
               if re.sub(r'[^\w -]', '', title.lower()).replace(' ', '-') == anchor]
    if len(matches) != 1:
        raise ValueError(f'expected one heading #{anchor}, found {len(matches)}')
    n, = matches
    start, level, _ = headings[n]
    end = next((i for i, depth, _ in headings[n + 1:]
                if not include_subsections or depth <= level), len(lines))
    return '\n'.join(lines[start:end])


def numbered_step(text, number):
    lines = text.splitlines()
    starts = [i for i, line in prose_lines(lines) if line.startswith(f'{number}. ')]
    if len(starts) != 1:
        raise ValueError(f'expected one step {number}, found {len(starts)}')
    start, = starts
    body = [lines[start]]
    content_indent = len(number) + 2  # The width of "1. " or "10. ".
    for line in lines[start + 1:]:
        expanded = line.expandtabs(4)
        content = expanded.lstrip(' ')
        if content and len(expanded) - len(content) < content_indent:
            if re.fullmatch(r'(?:(?:\*[ \t]*){3,}|(?:_[ \t]*){3,}|(?:-[ \t]*){3,})', content):
                break  # A thematic break interrupts a list without a blank line.
            if not body[-1].strip() or re.match(r'(?:[-*+]|\d+[.)]|#{1,6})(?:\s|$)|>|`{3,}|~{3,}', content):
                break  # A peer block ends this step; an indented child belongs to it.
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
            scope = section((adapter.parent / path).read_text(), anchor, include_subsections=number is None)
            if number:
                scope = numbered_step(scope, number)
        except (OSError, ValueError) as error:
            problems.append(f'{location}: {error}')
            continue
        list_indent = len(number) + 2 if number else None
        instructions = ' '.join(line for _, line in prose_lines(scope.splitlines(), list_indent=list_indent))
        if quote not in ' '.join(instructions.split()):
            problems.append(f'{location}: missing "{quote}"')
    return checked, problems


def table_problems(adapter, table, expected):
    checked, problems = missing_quotes(adapter, table)
    if checked != expected:
        # A dropped row or quote changes the count, so removing one takes an edit here too.
        problems.append(
            f'{adapter.name}#{table}: {checked} quotes, but TABLES in {Path(__file__).name} '
            f'expects {expected}. Set it to {checked} if you added or removed a row or quote on purpose.')
    return problems


class AdapterStepQuoteTests(unittest.TestCase):
    def test_upstream_model_rules_explicitly_yield_to_inheritance(self):
        table = section(ADAPTER.read_text(), 'steps-this-replaces')
        for phrase in ('Defaults for every `Task` call', 'Match the model to the job',
                       'Verification always runs', 'Pick the worker model'):
            with self.subTest(phrase=phrase):
                row, = [line for line in table.splitlines() if phrase in line]
                self.assertIn('omit both model and effort', row.split(' | ')[-1])

    def test_every_quote_in_the_shipped_tables(self):
        for table, expected in TABLES.items():
            with self.subTest(table=table):
                self.assertEqual(table_problems(ADAPTER, table, expected), [])

    def test_literal_comment_openers_leave_later_headings_visible(self):
        for example in ('`<!--`', '``a ` <!-- token``', '`one\n<!-- two`', '\n\n    <!--'):
            with self.subTest(example=example):
                doc = f'Example: {example}.\n## First\nKeep this.\n<!-- hide\n## Hidden\n-->\n## Phase C\nUse a judge.'
                self.assertIn('Keep this.', section(doc, 'first'))
                self.assertEqual(section(doc, 'phase-c'), '## Phase C\nUse a judge.')
                with self.assertRaisesRegex(ValueError, 'found 0'):
                    section(doc, 'hidden')

        for prefix in ('## Example\n    <!--', '1. Example\n\n       <!--'):
            with self.subTest(prefix=prefix):
                self.assertEqual(section(prefix + '\n## Phase C\nUse a judge.', 'phase-c'),
                                 '## Phase C\nUse a judge.')

    def test_count_mismatch_names_the_constant_to_update(self):
        with tempfile.TemporaryDirectory() as temp:
            plugin = Path(temp)
            adapter = plugin / 'docs/harness/orca.md'
            phases = plugin / 'skills/figure-it-out/SKILL.md'
            adapter.parent.mkdir(parents=True)
            phases.parent.mkdir(parents=True)
            phases.write_text('## Phase C\nPair delegated work with a judge.\n')
            row = ('| [Phase C](../../skills/figure-it-out/SKILL.md#phase-c), '
                   '"Pair delegated work with a judge" | Verify it |\n')
            adapter.write_text('### Overrides\n\n| pstack text or step | Here |\n| --- | --- |\n' + row * 2)
            self.assertEqual(table_problems(adapter, 'overrides', 2), [])
            self.assertEqual(table_problems(adapter, 'overrides', 1), [
                'orca.md#overrides: 2 quotes, but TABLES in test_hstack_step_quotes.py expects 1. '
                'Set it to 2 if you added or removed a row or quote on purpose.',
            ])

    def test_phase_citations_include_descendants_but_not_the_next_phase(self):
        with tempfile.TemporaryDirectory() as temp:
            plugin = Path(temp)
            adapter = plugin / 'docs/harness/orca.md'
            skill = plugin / 'skills/figure-it-out/SKILL.md'
            adapter.parent.mkdir(parents=True)
            skill.parent.mkdir(parents=True)
            adapter.write_text('### Overrides\n\n| pstack text or step | Here |\n| --- | --- |\n'
                               '| [Phase C](../../skills/figure-it-out/SKILL.md#phase-c), "Use a judge" | Verify |\n')
            phase = '## Phase C\n### Delegation\n#### Verification\n'
            for where, valid in [('', True), ('## Phase D\n', False), ('# Appendix\n', False),
                                 (' ## Phase D\n', False), ('   ## Phase D\n', False)]:
                with self.subTest(where=where):
                    skill.write_text(phase + where + 'Use a judge.\n')
                    count, missing = missing_quotes(adapter, 'overrides')
                    self.assertEqual(count, 1)
                    self.assertEqual(bool(missing), not valid)

    def test_a_peer_list_ends_the_step_but_a_nested_list_belongs_to_it(self):
        for bullet in ('-', '*', '+'):
            with self.subTest(bullet=bullet):
                text = f'1. Capture a baseline.\n   {bullet} Keep this detail.\n{bullet} Separate advice.\n2. Continue.'
                self.assertEqual(numbered_step(text, '1'),
                                 f'1. Capture a baseline.\n   {bullet} Keep this detail.')

    def test_numbered_examples_do_not_count_as_the_cited_step(self):
        for fence in ('```', '~~~~'):
            with self.subTest(fence=fence):
                text = (f'### Playbook\n{fence}text\n### Playbook\n1. Old instruction.\n{fence}\n'
                        '1. Current instruction.\n2. Continue.\n')
                self.assertEqual(numbered_step(section(text, 'playbook'), '1'), '1. Current instruction.')
                with self.assertRaisesRegex(ValueError, 'found 0'):
                    numbered_step(section(text.replace('1. Current instruction.', ''), 'playbook'), '1')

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

            perf.write_text(f'### Perf issue\n1. Measure locally. <!--\n   {baseline} -->\n2. Continue.\n')
            self.assertEqual(len(missing_quotes(adapter, 'overrides')[1]), 1)
            perf.write_text(f'### Perf issue\n1. Measure locally.\n\n    <!-- {baseline} -->\n2. Continue.\n')
            self.assertEqual(len(missing_quotes(adapter, 'overrides')[1]), 1)

            for separator in ('***', '- - -', '____', '  ***'):
                with self.subTest(separator=separator):
                    perf.write_text(f'### Perf issue\n1. Measure locally.\n{separator}\n{baseline}\n2. Continue.\n')
                    self.assertEqual(len(missing_quotes(adapter, 'overrides')[1]), 1)

            # Four spaces beyond the list content column introduce a code block
            # after a blank line. Extra indentation in a running paragraph is prose.
            for before, missing in [('\n', 1), ('', 0)]:
                with self.subTest(paragraph_break=bool(before)):
                    perf.write_text(f'### Perf issue\n1. Measure locally.\n{before}       {baseline}\n2. Continue.\n')
                    self.assertEqual(len(missing_quotes(adapter, 'overrides')[1]), missing)

            for spaces in (3, 4, 6):
                with self.subTest(fence_indent=spaces):
                    indent = ' ' * spaces
                    perf.write_text(f'### Perf issue\n1. Measure locally.\n\n'
                                    f'{indent}```text\n{indent}{baseline}\n{indent}```\n2. Continue.\n')
                    count, problems = missing_quotes(adapter, 'overrides')
                    self.assertEqual(count, 2)
                    self.assertEqual(len(problems), 1)
                    self.assertIn('step 1: missing "via the matching control skill"', problems[0])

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
