"""Prepare a pull request that brings an imported plugin to upstream's latest commit.

Runs `import_upstream.sync`, releases the result as the plugin's next patch
version, and writes the pull request body. It makes no commit and calls no
remote: the workflow that runs it owns the branch and the pull request.

Exit code 3 means no imported or unclassified path changed. Nothing was written.
"""
import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).parent))
import import_upstream  # noqa: E402

UNCHANGED = 3
GITHUB_BODY_LIMIT = 65_536
# Keep each skill section readable even when the whole PR would still fit.
INLINE_SKILL_FILE_CHARS = 4_096
UNRELEASED = re.compile(r'##[ \t]+(unreleased|\[unreleased\])[ \t]*', flags=re.I)


def bump_patch(version):
    major, minor, patch = re.fullmatch(r'(\d+)\.(\d+)\.(\d+)', version).groups()
    return f'{major}.{minor}.{int(patch) + 1}'


def rewrite_json(path, change):
    """Apply change to the parsed file and write it back with its own indentation."""
    raw = path.read_text(encoding='utf-8')
    data = json.loads(raw)
    change(data)
    indent = re.search(r'\n( +)"', raw)
    text = json.dumps(data, indent=len(indent.group(1)) if indent else 2, ensure_ascii=False)
    path.write_text(text + '\n', encoding='utf-8')


def planned_release(repo, plugin):
    """The plugin's name, next version and changelog, after reading every file a release rewrites.

    A release that stopped halfway would leave the lock at the new commit, and
    the next run would see nothing to do.
    """
    manifest = json.loads((plugin / '.claude-plugin/plugin.json').read_text(encoding='utf-8'))
    name, version = manifest['name'], str(manifest.get('version'))
    if not re.fullmatch(r'\d+\.\d+\.\d+', version):
        raise SystemExit(f'{name}: version {version} is not MAJOR.MINOR.PATCH')
    marketplace = json.loads(
        (repo / '.claude-plugin/marketplace.json').read_text(encoding='utf-8'))
    listed = [entry for entry in marketplace['plugins'] if entry['name'] == name]
    if len(listed) != 1:
        raise SystemExit(f'{name}: expected one marketplace entry, found {len(listed)}')
    try:
        notes = (plugin / 'CHANGELOG.md').read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as error:
        raise SystemExit(f'{name}: CHANGELOG.md cannot be read: {error}')
    return name, bump_patch(version), notes


def with_release(notes, version, date, note):
    """The changelog with a new newest release that also takes the Unreleased entries."""
    # Headings are read the way check_release_notes.py reads them.
    head, *sections = re.split(r'^(?=##[ \t])', notes, flags=re.M)
    carried = []
    for index, section in enumerate(sections):
        title, _, pending = section.partition('\n')
        if UNRELEASED.fullmatch(title):
            if pending.strip():
                carried.append(pending.strip())
            sections[index] = f'{title}\n\n'
    # Above the newest release, and below an Unreleased heading that leads the file.
    at = next((index for index, section in enumerate(sections)
               if not UNRELEASED.fullmatch(section.partition('\n')[0])),
              len(sections))
    entries = '\n'.join([f'- {note}', *carried])
    sections.insert(at, f'## {version} - {date}\n\n{entries}\n\n')
    if not (head + ''.join(sections[:at])).endswith('\n\n'):
        sections[at] = '\n' + sections[at]
    return head + ''.join(sections)


def release(repo, plugin, name, version, notes):
    """Write the version everywhere it is recorded, and the changelog."""
    rewrite_json(plugin / '.claude-plugin/plugin.json', lambda data: data.update(version=version))

    def in_marketplace(data):
        next(entry for entry in data['plugins'] if entry['name'] == name)['version'] = version
    rewrite_json(repo / '.claude-plugin/marketplace.json', in_marketplace)
    (plugin / 'CHANGELOG.md').write_text(notes, encoding='utf-8')


def listing(title, items, empty):
    lines = [f'### {title}', '']
    lines += [f'- `{item}`' for item in items] or [f'- {empty}']
    return lines + ['']


def upstream_tree_url(lock, relative=''):
    path = '/'.join(part.strip('/') for part in (lock['upstream_root'], relative) if part)
    repository = lock['repository'].rstrip('/').removesuffix('.git')
    return f"{repository}/tree/{lock['commit']}/{quote(path)}"


def skill_decisions(plugin, lock, report):
    root = lock['upstream_root'].rstrip('/') + '/'
    paths = sorted(path.removeprefix(root) for path in report['unclassified'] + report['new'])
    names = [match[1] for path in paths if (match := import_upstream.SKILL_FILE.fullmatch(path))]
    if not names:
        return [], set()
    # Runtime and symlink decisions keep their own sections and instructions.
    special = set(report['new_runtime'] + report['runtime_changes'] + report['new_symlinks'])
    grouped = set()
    references = import_upstream.skill_references(plugin, lock, names)
    states = {entry.get('upstream'): entry['status'] for entry in lock['files']}
    lines = ['### 새 스킬 분류', '',
             '이 PR의 원문 커밋에서 스킬별로 결정합니다. 가져올 파일은 `include`에 정확한 경로를 각각 적고 '
             '`sync`를 실행합니다. 실행 구성요소는 아래 별도 검토 목록에서도 확인합니다. '
             '심볼릭 링크는 `skip`에 적습니다. 다른 미분류 파일은 그대로 남습니다.', '',
             '제외할 때는 스킬 폴더를 끝의 `/`까지 `skip`에 적고 `sync`를 실행합니다. '
             '도움말과 가이드에서 해당 스킬의 호출 예시와 링크를 제거합니다. 원문에서 가져온 파일은 `patch`로 기록하고 `local` 문서는 직접 수정합니다. '
             '마지막으로 `check --source`로 확인합니다.', '']
    for name in names:
        folder = f'skills/{name}/'
        state = states.get(root + folder + 'SKILL.md')
        decision = '제외' if state == 'skipped' else '가져옴' if state else '결정 필요'
        files = [path for path in paths if path.startswith(folder) and root + path not in special]
        grouped.update(root + path for path in files)
        file_list = ', '.join(f'`{path}`' for path in files) or '없음'
        if len(file_list) > INLINE_SKILL_FILE_CHARS:
            file_list = f'{len(files)}개 · [고정 커밋의 스킬 폴더]({upstream_tree_url(lock, folder)})'
        lines += [f'#### {name} · {decision}', '', f'- 폴더: `{folder}`',
                  '- 일반 파일: ' + file_list,
                  '- 참조 위치: ' + (', '.join(f'`{path}:{number}`' for path, number in references[name]) or '없음'), '']
    return lines, grouped


def body(old, new, report, version, skills=(), grouped=()):
    """The pull request description, in the language this repository's PRs use."""
    repository = new['repository']
    root = new['upstream_root']
    lines = [
        '## Summary',
        '',
        f"`{root}`가 원문 저장소에서 바뀌어 다시 들여왔습니다. 자동 병합은 하지 않습니다.",
        '',
        f"- 기준 커밋: `{old['commit'][:7]}` → `{new['commit'][:7]}`",
        f"- 원문 버전: {old.get('version', '?')} → {new.get('version', '?')}",
        f'- 플러그인 버전: {version}',
        f"- 원문 변경 내역: {repository}/compare/{old['commit']}...{new['commit']}",
        '',
        '## 병합 전에 할 일',
        '',
        '1. 이 PR의 `validate` 실행이 승인 대기 중이면 "Approve workflows to run"을 누릅니다.',
        '2. "충돌이 남은 파일" 목록의 각 파일에서 충돌을 해소하고 저장합니다. 파일마다 '
        '`python3 scripts/import_upstream.py patch --plugin <플러그인 경로> --path <목록의 경로>`를 '
        '실행해 해결한 내용을 잠금 파일에 기록합니다.',
        '3. "원문에서 지워진 파일"은 파일과 잠금 파일의 항목을 함께 지웁니다. 남겨 둘 파일은 '
        '항목에서 `upstream`, `upstream_blob`, `applied_blob`을 빼고 `status`를 `local`로 바꿉니다.',
        f"4. 아래 \"분류되지 않은 새 원문 파일\"을 분류합니다. 먼저 원문 체크아웃을 이 PR의 기준 커밋 "
        f"`{new['commit']}`로 맞춥니다. 더 새로운 커밋에서 돌리면 이 목록에 없는 파일까지 들어옵니다. "
        '새 스킬이 있으면 먼저 아래 스킬별 안내에 따라 분류합니다. 나머지 파일 중 들이지 않을 경로를 아래에 '
        '적힌 그대로 먼저 잠금 파일의 `skip`에 더합니다. 실행 구성요소는 내용을 검토한 뒤 가져올 파일의 '
        '정확한 경로를 잠금 파일의 `include` 배열에 한 개씩 적습니다. 삭제 후 돌아온 실행 파일의 새 버전을 '
        '거절하려면 그 파일의 정확한 경로를 `skip`에 적습니다. 마지막으로 승인한 파일은 `local`로 남습니다. '
        '나머지 일반 파일을 모두 가져오기로 결정한 뒤에만 '
        '`python3 scripts/import_upstream.py sync --accept-new --plugin <플러그인 경로> '
        '--source <원문 체크아웃 경로>`를 실행합니다. 로컬 사본도 필요 없으면 동기화 후 파일과 해당 `local` 항목을 함께 지웁니다.',
        '',
    ]
    lines.extend(skills)
    # Keep paths ready to paste into skip or include, both relative to the root.
    new_symlinks = set(report['new_symlinks'])
    new_runtime = set(report['new_runtime'])
    ordinary_items, runtime_items = [], []
    for path in report['unclassified']:
        if path in grouped:
            continue
        relative = path.removeprefix(root.rstrip('/') + '/')
        item = f'- `{relative}`'
        if path in new_symlinks:
            item += ' — 새 심볼릭 링크. 잠금 파일의 `skip`에 등록하세요.'
        items = runtime_items if path in new_runtime else ordinary_items
        items.append(item)
    lines += [f'### 분류되지 않은 새 원문 파일 (`{root}` 기준 경로)', '']
    if ordinary_items:
        lines += ordinary_items
    elif any(path in grouped for path in report['unclassified']):
        lines.append('- 위 새 스킬 목록 참고')
    else:
        lines.append('- 없음')
    lines.append('')
    if runtime_items:
        lines += [f'### 별도 검토가 필요한 새 실행 구성요소 (`{root}` 기준 경로)', '']
        lines += runtime_items + ['']
    # Kept out of the lists below, which read like routine imports.
    runtime_changes = set(report['runtime_changes'])
    lines += listing('들여왔거나 바뀐 실행 구성요소', report['runtime_changes'], '없음')
    if runtime_changes:
        lines += ['병합하면 플러그인을 업데이트한 사용자 환경에서 실행될 수 있습니다. '
                  '파일마다 바뀐 내용과 실행 권한을 확인하세요.', '']
    if report['warnings']:
        lines += ['### skip·include 경고', '', *(f'- {warning}' for warning in report['warnings']), '']
    if report['changed_to_symlink']:
        lines += listing('심볼릭 링크로 바뀐 파일 (수동 분류)', report['changed_to_symlink'], '없음')
        lines += ['기존 파일과 잠금 항목을 삭제하거나 로컬 파일로 전환하세요. '
                  '위 경로를 잠금 파일의 `skip`에 추가하고 같은 커밋에서 `sync`를 다시 실행하세요.', '']
    lines += listing('원문에서 지워진 파일', report['removed'], '없음')
    lines += listing('충돌이 남은 파일', report['conflicts'], '없음')
    lines += listing('사람이 고쳐 둔 파일 (`patched`)', report['patched'], '없음')
    lines += listing('내용 또는 실행 권한이 바뀐 원문 파일',
                     [path for path in report['updated'] if path not in runtime_changes], '없음')
    lines += listing('잠금 파일에 새로 적은 원문 파일',
                     [path for path in report['new'] if path not in runtime_changes and path not in grouped], '없음')
    if report['skipped_changed']:
        lines += listing('바뀌었지만 `skip`이라 들이지 않은 원문 파일', report['skipped_changed'], '없음')
    return '\n'.join(lines)


def prepare(repo, plugin, source, date):
    old = import_upstream.read_lock(plugin)
    if not import_upstream.upstream_changed(old, source):
        return None
    name, version, notes = planned_release(repo, plugin)
    report = import_upstream.sync(plugin, source)
    new = import_upstream.read_lock(plugin)
    note = (f"Sync with `{new['repository'].removeprefix('https://github.com/')}` at "
            f"`{new['commit'][:7]}` (upstream version {new.get('version', 'unknown')}).")
    release(repo, plugin, name, version, with_release(notes, version, date, note))
    text = body(old, new, report, version, *skill_decisions(plugin, new, report))
    if name == 'hstack':
        from hstack_codex_preview import publish
        # Keep the review PR available when an import needs a manual decision.
        if report['conflicts'] or import_upstream.check(plugin):
            text += ('\n\nCodex 배포본 갱신 보류. 원문 충돌과 검사 오류를 해결한 뒤 '
                     '`python3 scripts/hstack_codex_preview.py --hm2`를 실행하세요.\n')
        else:
            publish(repo)
    return text


def write_pr_body(path, report, lock, *, run_url=None):
    """Write a publishable body and keep the complete report when GitHub cannot hold it."""
    oversized = len(report) > GITHUB_BODY_LIMIT
    if oversized:
        if run_url:
            notice = f'전체 분류 목록과 검사 결과는 [워크플로 실행]({run_url})의 `hstack-sync-report` 아티팩트에서 확인하세요.'
        else:
            full = path.with_name(path.name + '.full.md')
            full.write_text(report, encoding='utf-8')
            notice = f'PR을 열 때 `{full.name}` 파일을 첨부하거나 전체 보고서를 읽을 수 있는 링크를 본문에 추가하세요.'
            print(f'{notice}\n{full}', file=sys.stderr)
        notice += f' [고정 커밋의 원문 파일]({upstream_tree_url(lock)})\n\n'
        # Preserve complete lines. Put the notice first in case a later code fence is cut.
        preview = report[:GITHUB_BODY_LIMIT - len(notice)].rpartition('\n')[0]
        report = notice + preview
    path.write_text(report, encoding='utf-8')
    return oversized


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--plugin', required=True, type=Path)
    parser.add_argument('--source', required=True, type=Path,
                        help="upstream checkout at the new commit that also has the lock's commit")
    parser.add_argument('--date', required=True, help='release date, YYYY-MM-DD')
    output = parser.add_mutually_exclusive_group(required=True)
    output.add_argument('--body-file', type=Path, help='size-limited GitHub PR body')
    output.add_argument('--report-file', type=Path, help='complete report for the workflow to append its checks')
    args = parser.parse_args(argv)
    repo = Path(__file__).resolve().parents[1]
    text = prepare(repo, args.plugin, args.source, args.date)
    if text is None:
        print('no imported or unclassified upstream file changed')
        return UNCHANGED
    if args.report_file:
        args.report_file.write_text(text, encoding='utf-8')
    else:
        write_pr_body(args.body_file, text, import_upstream.read_lock(args.plugin))
    return 0


if __name__ == '__main__':
    sys.exit(main())
