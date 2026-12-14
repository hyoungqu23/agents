"""Import a plugin's files from a checkout of its upstream repository.

A plugin that carries another repository's files records them in
`upstream.lock.json`. The lock's header says where the files come from and how
they are placed; its `files` list says what happened to each upstream file.

    sync   copy the upstream files named by the lock from a checkout, re-insert
           the generated line, merge upstream changes into patched files, and
           rewrite the lock
    check  compare the lock with the plugin folder, and with a checkout when
           one is given or fetched
    patch  record a hand-edited imported file as patched

Header fields this script reads:

    commit         the upstream commit the files were taken from
    upstream_root  the upstream folder that corresponds to the plugin folder
    skip           path prefixes under that folder that are not imported
    include        exact paths of new files reviewed for import, relative to that folder;
                   a successful sync clears these one-time decisions
    relocate       path prefixes under that folder and where they go instead
    inject         {"anchor": text, "line": line}: in every imported file, the
                   first line that contains the anchor text gets the line as
                   the next paragraph, with the file's own line ending. Lines
                   are compared without surrounding whitespace or a CR
    host_neutral_skills  reviewed skills that can run without a host adapter
    command_namespaces  plugin names that may qualify its slash commands, including upstream aliases
                        (defaults to the plugin directory name)
    version_file   a JSON file under that folder whose `version` is copied to
                   the lock's `version`

Hashes are git blob ids, so they can be compared with `git ls-tree` output or
the GitHub tree API without downloading a file. Upstream content, the file list
and the executable bit are read from the checkout's HEAD commit, never from its
working tree, so the commit in the lock reproduces the result.
"""
import argparse
import hashlib
import json
import subprocess
import posixpath
import re
import sys
import tempfile
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

LOCK_NAME = 'upstream.lock.json'
IMPORTED = ('verbatim', 'injected', 'patched')
CONFLICT_MARKERS = (b'<<<<<<< ', b'>>>>>>> ')


def blob_id(data):
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def read_lock(plugin):
    return json.loads((plugin / LOCK_NAME).read_text(encoding='utf-8'))


def write_lock(plugin, lock):
    lock['files'].sort(key=lambda entry: entry.get('upstream') or f"~{entry.get('path')}")
    text = json.dumps(lock, indent=2, ensure_ascii=False) + '\n'
    (plugin / LOCK_NAME).write_text(text, encoding='utf-8')


def under(path, prefix):
    """Whether path is prefix itself or inside the folder a trailing slash names."""
    return path.startswith(prefix) if prefix.endswith('/') else path == prefix


def placed(lock, relative):
    """Where an upstream file under the root sits in the plugin."""
    for prefix, target in lock.get('relocate', {}).items():
        if under(relative, prefix):
            return target + relative[len(prefix):]
    return relative


def inject_rule(lock):
    """The `inject` rule, or None when there is none or it lacks an anchor or a line."""
    rule = lock.get('inject')
    if isinstance(rule, dict) and all(
            isinstance(rule.get(key), str) and rule[key].strip() for key in ('anchor', 'line')):
        return rule
    return None


def inject_problems(lock):
    """An `inject` rule sync cannot follow. An empty anchor would match every line."""
    if lock.get('inject') is None or inject_rule(lock):
        return []
    return ['inject: needs a non-empty anchor and line']


def text_lines(data):
    return data.decode('utf-8', errors='surrogateescape').split('\n')


def joined(lines):
    return '\n'.join(lines).encode('utf-8', errors='surrogateescape')


def anchor_index(lock, lines):
    """Index of the first line that contains the inject anchor, or None."""
    rule = inject_rule(lock)
    if rule is None:
        return None
    return next((index for index, line in enumerate(lines) if rule['anchor'].strip() in line), None)


def has_generated_line(lock, data):
    """Whether a line of data reads as the generated line, ignoring surrounding whitespace."""
    rule = inject_rule(lock)
    return rule is not None and rule['line'].strip() in {line.strip() for line in text_lines(data)}


def injected(lock, data):
    """The file's content with the generated line inserted, or None when it has no anchor."""
    lines = text_lines(data)
    index = anchor_index(lock, lines)
    if index is None:
        return None
    line = inject_rule(lock)['line']
    if index + 1 == len(lines):
        # The anchor ends the file without a line break. It gets the ending the
        # rest of the file uses, and the generated line ends the file the same way.
        end = '\r' if '\r\n' in '\n'.join(lines) else ''
        lines[index:] = [lines[index] + end, end, line]
        return joined(lines)
    # A CRLF file keeps CRLF.
    end = '\r' if lines[index].endswith('\r') else ''
    added = [end, line + end]
    if lines[index + 1].strip():
        # Text right below the anchor would run on from the generated line.
        added.append(end)
    lines[index + 1:index + 1] = added
    return joined(lines)


def without_injection(lock, data):
    """Undo `injected`: every upstream content that sync turns into data.

    There can be two, because sync adds the blank line after the generated line
    only when the anchor line had text right below it. There is none when the
    line is not where sync puts it.
    """
    lines = text_lines(data)
    index = anchor_index(lock, lines)
    if index is None or [line.strip() for line in lines[index + 1:index + 3]] != [
            '', inject_rule(lock)['line'].strip()]:
        return []
    kept = [lines[:index + 1] + lines[index + 3:], lines[:index + 1] + lines[index + 4:]]
    if index + 3 == len(lines):
        # The generated line ends the file, so the anchor may have ended it too,
        # and sync gave the anchor its line break.
        kept.append(lines[:index] + [lines[index].removesuffix('\r')])
    candidates = dict.fromkeys(joined(rest) for rest in kept)
    return [original for original in candidates if injected(lock, original) == data]


def git_output(source, *args):
    return subprocess.run(
        ['git', '-C', str(source), *args], check=True, capture_output=True).stdout


def upstream_files(source, commit, root):
    """Map each blob under root to its object ID and Git file mode."""
    listed = git_output(source, 'ls-tree', '-r', '-z', commit, '--', root).decode('utf-8')
    files = {}
    for record in filter(None, listed.split('\0')):
        meta, path = record.split('\t', 1)
        mode, kind, blob = meta.split()
        if kind == 'blob':
            files[path] = (blob, mode)
    return files


def checked_out_commit(source):
    return git_output(source, 'rev-parse', 'HEAD').decode().strip()


def is_executable(path):
    return bool(path.stat().st_mode & 0o100)


def misplaced_skips(lock):
    """`skip` prefixes written from the repository root, which would never match."""
    root = lock['upstream_root'].rstrip('/') + '/'
    return [f'skip: {prefix} starts with upstream_root; write it relative to {root}'
            for prefix in lock.get('skip', []) if prefix.startswith(root)]


def upstream_change_id(lock, source, revision='HEAD'):
    """Identify the relevant diff, including modes and blobs, independently of skipped files."""
    root = lock['upstream_root'].rstrip('/') + '/'
    raw = git_output(source, 'diff', '--raw', '--no-abbrev', '--no-renames', '-z',
                     lock['commit'], revision, '--', root)
    fields = iter(raw.split(b'\0')[:-1])
    known = {entry['upstream']: entry['status'] for entry in lock['files'] if entry.get('upstream')}
    relevant = hashlib.sha256()
    found = False
    for change, name in zip(fields, fields):
        old_mode, new_mode = change[1:].split()[:2]
        if {old_mode, new_mode} <= {b'000000', b'160000'}:
            continue  # Neither revision contains a blob the importer can read.
        path = name.decode('utf-8')
        skipped = (known[path] == 'skipped' if path in known else
                   any(under(path[len(root):], prefix) for prefix in lock.get('skip', [])))
        if not skipped:
            relevant.update(change + b'\0' + name + b'\0')
            found = True
    return relevant.hexdigest() if found else None


def upstream_changed(lock, source):
    return upstream_change_id(lock, source) is not None


def runtime_path(path):
    """Plugin configuration or a directory whose files the host can run."""
    relative = PurePosixPath(path.casefold()).as_posix()
    folder, _, rest = relative.partition('/')
    if folder in ('.claude', '.claude-plugin'):
        relative = rest
    return (relative.startswith(('hooks/', 'mcp/', 'commands/', 'settings/', 'bin/'))
            or relative in ('.mcp.json', 'mcp.json', '.lsp.json', 'hooks.json', 'settings.json',
                            'settings.local.json'))


def runtime_component(lock, relative, executable):
    """Whether the host loads or runs the file, where upstream has it or where it is placed."""
    return executable or runtime_path(relative) or runtime_path(placed(lock, relative))


def runtime_entry(lock, entry, relative, executable):
    """Whether an imported file is a runtime component now or was one when it was imported."""
    return (runtime_component(lock, relative, executable) or bool(entry.get('executable'))
            or runtime_path(entry.get('path', '')))


def returned_components(lock, known, files, previous):
    """Imported runtime components the lock's commit lacked and the checkout has again.

    Sync reported each one as deleted upstream and its entry is still here. The
    file now at its path was never reviewed, the same as after the entry is
    removed, so it needs a new `include`.
    """
    root = lock['upstream_root'].rstrip('/') + '/'
    candidates = {upstream for upstream, entry in known.items()
                  if entry['status'] in IMPORTED and upstream in files
                  and runtime_entry(lock, entry, upstream[len(root):],
                                    files[upstream][1] == '100755')}
    if not candidates or not lock.get('commit'):
        return set()
    if previous is None:
        raise SystemExit(
            f"nothing was written: the checkout lacks the lock's commit {lock['commit']}, "
            'which tells whether an imported runtime component was deleted upstream; fetch it')
    # Older locks could retain the last approved blob while advancing the commit
    # past an undecided return. Preserve that outstanding decision on upgrade.
    returned = candidates - previous.keys()
    for path in candidates & previous.keys():
        old_blob, mode = previous[path]
        if mode != '120000' and (old_blob != known[path]['upstream_blob']
                                 or (mode == '100755') != bool(known[path].get('executable'))):
            returned.add(path)
    return returned


def unmatched_skips(lock, files, root):
    """`skip` prefixes that match no upstream file, such as a folder without its slash."""
    return [prefix for prefix in lock.get('skip', [])
            if not any(under(path[len(root):], prefix) for path in files)]


def lock_warnings(lock, files, known, root, declined):
    warnings = [f'skip: {prefix} matches no upstream file (end folder prefixes with /)'
                for prefix in unmatched_skips(lock, files, root) if prefix not in lock.get('retired_skip', [])]
    for prefix in lock.get('skip', []):
        for path in sorted(files):
            if (under(path[len(root):], prefix) and path in known
                    and path not in declined and known[path]['status'] in IMPORTED):
                warnings.append(f'skip: {prefix} matches already imported {path}; it stays imported')
    warnings += [f'include: {path} matches no upstream file'
                 for path in lock.get('include', []) if root + path not in files]
    return warnings


def merged(plugin, source, lock, entry, new):
    """Merge upstream's change into a patched file. Returns (content, conflicted)."""
    try:
        old = git_output(source, 'cat-file', 'blob', entry['upstream_blob'])
    except subprocess.CalledProcessError:
        raise SystemExit(
            f"{entry['path']}: the checkout lacks the old upstream content "
            f"{entry['upstream_blob']}; fetch the lock's commit {lock['commit']} into it")
    with tempfile.TemporaryDirectory() as directory:
        names = []
        # The patch was made on the injected text, so both upstream sides get
        # the generated line before they are compared with it.
        for label, data in (('ours', (plugin / entry['path']).read_bytes()),
                            ('base', injected(lock, old) or old),
                            ('theirs', injected(lock, new) or new)):
            names.append(str(Path(directory) / label))
            Path(names[-1]).write_bytes(data)
        result = subprocess.run(
            ['git', 'merge-file', '-p', '-L', 'this repository', '-L', 'old upstream',
             '-L', 'new upstream', *names], capture_output=True)
    if result.returncode < 0 or result.returncode > 127:
        raise SystemExit(f"{entry['path']}: merge failed: {result.stderr.decode()}")
    return result.stdout, result.returncode > 0


def sync(plugin, source, accept_new=False):
    """Bring the plugin to the checkout's commit. Returns a report dict."""
    lock = read_lock(plugin)
    refused = plugin_problems(plugin, lock, syncing=True)
    if refused:
        raise SystemExit('nothing was written:\n' + '\n'.join(refused))
    root = lock['upstream_root'].rstrip('/') + '/'
    known = {entry['upstream']: entry for entry in lock['files'] if entry.get('upstream')}

    report = {'updated': [], 'new': [], 'removed': [], 'unclassified': [],
              'patched': [], 'conflicts': [], 'changed_to_symlink': [], 'new_symlinks': [],
              'new_runtime': [], 'runtime_changes': [], 'skipped_changed': []}
    # Resolved once: the checkout may move while this runs, and the lock must
    # name the commit the files were read from.
    commit = checked_out_commit(source)
    files = upstream_files(source, commit, root.rstrip('/'))
    retired_before = lock.get('retired_skip', [])
    guarded_skills = set(lock.get('reviewed_skill_skips', []))
    unmatched = unmatched_skips(lock, files, root)
    # A previously matched exclusion stays valid while its upstream files are
    # gone. Keep that history across syncs, since the lock drops absent files.
    retired = {prefix for prefix in unmatched
               if prefix in lock.get('retired_skip', []) or any(
                   entry['status'] == 'skipped' and under(path[len(root):], prefix)
                   for path, entry in known.items())}
    # An exact file exclusion cannot cover a directory that replaces the file.
    retired -= {prefix for prefix in retired if not prefix.endswith('/')
                and any(path.startswith(root + prefix + '/') for path in files)}
    unmatched = [prefix for prefix in unmatched if prefix not in retired]
    if retired:
        lock['retired_skip'] = sorted(retired)
    else:
        lock.pop('retired_skip', None)
    if accept_new and unmatched:
        # Such a prefix leaves out nothing, so --accept-new would import the
        # files it was written for.
        raise SystemExit('nothing was written:\n' + '\n'.join(
            f'skip: {prefix} matches no upstream file; end a folder prefix with / '
            'or remove the prefix before --accept-new' for prefix in unmatched))
    version = lock.get('version')
    if lock.get('version_file'):
        # Read before anything is written, so a bad manifest changes nothing.
        try:
            manifest = git_output(source, 'show', f"{commit}:{root}{lock['version_file']}")
            version = json.loads(manifest)['version']
        except (subprocess.CalledProcessError, ValueError, KeyError, TypeError):
            raise SystemExit(
                f"nothing was written: {root}{lock['version_file']} has no readable version")
    entries = [entry for entry in lock['files'] if not entry.get('upstream')]
    anchor = (inject_rule(lock) or {}).get('anchor')
    included = set(lock.get('include', []))
    previous_files = {}
    if lock.get('commit'):
        try:
            previous_files = upstream_files(source, lock['commit'], root.rstrip('/'))
        except subprocess.CalledProcessError:
            previous_files = None
    returned = returned_components(lock, known, files, previous_files)
    returned.update(path for path, entry in known.items()
                    if entry.get('needs_include') and entry['status'] in IMPORTED)
    # A folder skip does not reclassify existing imports. An exact skip can
    # decline a returned component while preserving its previously approved bytes.
    skipped_paths = {root + relative for relative in lock.get('skip', [])}
    declined = returned & skipped_paths & files.keys()
    conflicts = declined & {root + relative for relative in included}
    if conflicts:
        raise SystemExit('nothing was written: choose skip or include for ' + ', '.join(sorted(conflicts)))
    report['warnings'] = lock_warnings(lock, files, known, root, declined)
    writes = []
    for upstream, (blob, mode) in sorted(files.items()):
        executable = mode == '100755'
        relative = upstream[len(root):]
        entry = known.get(upstream)
        runtime = runtime_component(lock, relative, executable)
        if entry is None:
            if any(under(relative, prefix) for prefix in lock.get('skip', [])):
                entry = {'upstream': upstream, 'status': 'skipped'}
            elif mode != '120000' and (relative in included or (accept_new and not runtime)):
                entry = {'upstream': upstream, 'status': 'verbatim'}
            else:
                report['unclassified'].append(upstream)
                if runtime:
                    report['new_runtime'].append(upstream)
                if mode == '120000':
                    report['new_symlinks'].append(upstream)
                continue
            report['new'].append(upstream)
            if runtime and entry['status'] != 'skipped':
                report['runtime_changes'].append(upstream)
        elif upstream in declined:
            entries.append({'path': entry['path'], 'status': 'local'})
            entry = {'upstream': upstream, 'status': 'skipped'}
            report['skipped_changed'].append(upstream)
        elif upstream in returned and (mode == '120000' or relative not in included):
            # Kept as the reviewed file it was until the new one is included.
            report['unclassified'].append(upstream)
            report['new_runtime'].append(upstream)
            if mode == '120000':
                report['new_symlinks'].append(upstream)
            entries.append({**entry, 'needs_include': True})
            continue
        elif entry['status'] == 'skipped':
            # Listed apart, so a skipped change does not read as imported.
            old_file = previous_files.get(upstream) if previous_files else None
            if entry.get('upstream_blob') != blob or (old_file and old_file[1] != mode):
                report['skipped_changed'].append(upstream)
        elif mode != '120000' and (entry.get('upstream_blob') != blob
                                   or bool(entry.get('executable')) != executable):
            report['updated'].append(upstream)
            # A file that loses its executable bit, or that the lock places
            # where the host loads it, is reviewed the same way.
            if runtime_entry(lock, entry, relative, executable):
                report['runtime_changes'].append(upstream)

        entry.pop('needs_include', None)
        if mode == '120000' and entry['status'] != 'skipped':
            report['changed_to_symlink'].append(relative)
            entries.append(entry)
            continue
        if entry['status'] == 'patched':
            report['patched'].append(entry['path'])
            target = plugin / entry['path']
            # Content and the executable bit change independently upstream.
            if not refused and (entry.get('upstream_blob') != blob
                                or bool(entry.get('executable')) != executable):
                content, conflicted = target.read_bytes(), False
                if entry.get('upstream_blob') != blob:
                    content, conflicted = merged(
                        plugin, source, lock, entry, git_output(source, 'cat-file', 'blob', blob))
                    if (has_generated_line(lock, target.read_bytes())
                            and not has_generated_line(lock, content)):
                        refused.append(
                            f"{entry['path']}: upstream no longer has a line with {anchor}, so "
                            'the merge would drop the generated line; change inject.anchor, or '
                            'remove the line here and record the file with `patch` to drop it')
                if conflicted:
                    report['conflicts'].append(entry['path'])
                entry = {**entry, 'upstream_blob': blob, 'applied_blob': blob_id(content)}
                entry.pop('executable', None)
                if executable:
                    entry['executable'] = True
                writes.append((entry['path'], content, executable, upstream))
            entries.append(entry)
            continue

        previous = entry['status']
        entry = {'upstream': upstream, 'status': previous, 'upstream_blob': blob}
        if (previous == 'skipped' and lock.get('commit') and upstream not in known
                and (skill := SKILL_FILE.fullmatch(relative))
                and not any(under(relative, prefix) for prefix in retired_before)):
            guarded_skills.add(skill[1])
        if entry['status'] != 'skipped':
            entry['path'] = placed(lock, relative)
            data = git_output(source, 'cat-file', 'blob', blob)
            content = injected(lock, data)
            if content is None and previous == 'injected':
                # Writing the file verbatim would drop the line without a trace.
                refused.append(
                    f"{entry['path']}: upstream no longer has a line with {anchor}, so the "
                    'generated line would be lost; change inject.anchor, or set the status '
                    'to verbatim, remove applied_blob and restore the file from upstream_blob '
                    'to drop the line')
            entry['status'] = 'verbatim' if content is None else 'injected'
            if content is not None:
                entry['applied_blob'] = blob_id(content)
            if executable:
                entry['executable'] = True
            writes.append(
                (entry['path'], data if content is None else content, executable, upstream))
        entries.append(entry)

    # Nothing is written until every destination is known to be safe: one
    # upstream file must not replace another, a file written here, or anything
    # outside the plugin folder. A destination belongs to the upstream file the
    # lock already places there, including one that is kept without a write.
    owner = {entry['path']: upstream for upstream, entry in known.items() if entry.get('path')}
    local = {entry['path'] for entry in entries if not entry.get('upstream')}
    seen = set()
    for path, _, _, upstream in writes:
        parts = PurePosixPath(path).parts
        target = plugin / path
        if PurePosixPath(path).is_absolute() or '..' in parts or not parts:
            refused.append(f'{path}: leaves the plugin folder')
        elif path in seen:
            refused.append(f'{path}: two upstream files are placed here')
        elif path in local or path == LOCK_NAME:
            refused.append(f'{path}: is a file written in this repository')
        elif owner.get(path, upstream) != upstream:
            refused.append(f'{path}: already holds the upstream file {owner[path]}')
        elif path not in owner and (target.exists() or target.is_symlink()):
            refused.append(f'{path}: exists but the lock does not list it as imported')
        elif target.is_dir() and not target.is_symlink():
            refused.append(f'{path}: is a folder here; remove it first')
        else:
            # A file upstream turned into a folder leaves the old file in the way.
            for parent in list(target.relative_to(plugin).parents)[:-1]:
                blocker = plugin / parent
                if blocker.is_symlink() or (blocker.exists() and not blocker.is_dir()):
                    refused.append(
                        f'{path}: {parent.as_posix()} is a file here; remove it first')
        seen.add(path)
    if refused:
        raise SystemExit('nothing was written:\n' + '\n'.join(refused))

    for path, content, executable, _ in writes:
        target = plugin / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        target.chmod(0o755 if executable else 0o644)

    for upstream, entry in sorted(known.items()):
        if upstream not in files and entry['status'] == 'skipped':
            # Nothing of it is here, so there is nothing for a person to decide.
            continue
        if upstream not in files:
            # Deleting here would hide the removal. A person deletes the file
            # and its lock entry, or keeps the file as a local entry without
            # `upstream`; `check --source` fails until then.
            report['removed'].append(upstream)
            entries.append(entry)

    # Keep an explicit exclusion across upstream deletion and reintroduction.
    # Existing skipped skills retain the help policy they had before this check.
    if guarded_skills:
        lock['reviewed_skill_skips'] = sorted(guarded_skills)
    lock['files'] = entries
    # Approval covers this sync's inputs only. A missing file or symbolic link
    # may later become a different, importable file at the same path.
    lock.pop('include', None)
    lock['commit'] = commit
    if version is not None:
        lock['version'] = version
    write_lock(plugin, lock)
    return report


def mark_patched(plugin, path):
    """Record the file's current content as a reviewed patch of its upstream file."""
    lock = read_lock(plugin)
    for entry in lock['files']:
        if entry.get('path') == path and entry.get('status') in IMPORTED:
            entry['status'] = 'patched'
            entry['applied_blob'] = blob_id((plugin / path).read_bytes())
            write_lock(plugin, lock)
            return
    raise SystemExit(f'{path}: not an imported file in {LOCK_NAME}')


def fetched(lock, directory):
    """Fetch the lock's commit into directory, without file contents, and check it out."""
    if directory.exists() and (not directory.is_dir() or any(directory.iterdir())):
        # `git init` in an existing checkout would reuse it, and the update-ref
        # below would then detach that checkout's HEAD.
        raise SystemExit(f'{directory}: --fetch needs a new or empty directory')
    directory.mkdir(parents=True, exist_ok=True)
    git_output(directory, 'init', '-q')
    git_output(directory, 'fetch', '-q', '--depth', '1', '--filter=blob:none',
               lock['repository'], lock['commit'])
    # `check` reads tree entries only, so nothing is checked out.
    git_output(directory, 'update-ref', '--no-deref', 'HEAD', 'FETCH_HEAD')
    return directory


def plugin_problems(plugin, lock, syncing=False):
    """Validate the recorded files, including ones the new upstream tree has deleted."""
    problems = misplaced_skips(lock) + inject_problems(lock)
    namespaces = lock.get('command_namespaces', [])
    if not isinstance(namespaces, list) or not all(
            isinstance(name, str) and re.fullmatch(r'[\w-]+', name) for name in namespaces):
        problems.append('command_namespaces: expected a list of plugin names')
    include = lock.get('include', [])
    if not isinstance(include, list) or not all(
            isinstance(path, str) and path and path == PurePosixPath(path).as_posix()
            and not PurePosixPath(path).is_absolute() and '..' not in PurePosixPath(path).parts
            for path in include):
        problems.append('include: needs a list of exact file paths relative to upstream_root')
    elif not syncing:
        # Sync removes these. One left behind would let a later file at the
        # same path in without review.
        problems += [f'include: {path} has not been consumed; run `sync` or remove it from include'
                     for path in include]
    listed = set()
    upstream_paths = set()
    for entry in lock['files']:
        status, path = entry.get('status'), entry.get('path')
        upstream = entry.get('upstream')
        name = path or upstream
        if entry.get('needs_include') and status in IMPORTED and not syncing:
            problems.append(f'{upstream}: returned runtime component needs an exact skip or include')
        if status == 'local' and 'upstream' in entry:
            problems.append(f'{path}: a local file has no upstream path')
        elif status in (*IMPORTED, 'skipped'):
            if not upstream:
                problems.append(f'{name}: {status} needs an upstream path')
            elif upstream in upstream_paths:
                problems.append(f'{upstream}: listed twice')
            upstream_paths.add(upstream)
            if status in IMPORTED and not entry.get('upstream_blob'):
                problems.append(f'{name}: {status} needs an upstream_blob')
        if status == 'skipped':
            if path:
                problems.append(f'{name}: a skipped file has no path')
            continue
        if status not in (*IMPORTED, 'local') or not path:
            problems.append(f'{name}: needs a path and a known status')
            continue
        location = PurePosixPath(path)
        if location.is_absolute() or '..' in location.parts or not location.parts:
            problems.append(f'{path}: leaves the plugin folder')
            continue
        if path != location.as_posix() or path == LOCK_NAME:
            problems.append(f'{path}: not a plugin file path for the lock')
            continue
        if path in listed:
            problems.append(f'{path}: listed twice')
        listed.add(path)
        target = plugin / path
        # The last parent is the plugin folder itself, which may be a link.
        if (any((plugin / parent).is_symlink() for parent in list(location.parents)[:-1])
                or not target.is_file() or target.is_symlink()):
            problems.append(f'{path}: listed as {status} but is not a regular file')
            continue
        if status == 'local':
            continue
        data = target.read_bytes()
        if any(line.startswith(CONFLICT_MARKERS) for line in data.split(b'\n')):
            problems.append(f'{path}: has a merge conflict marker')
        key = 'upstream_blob' if status == 'verbatim' else 'applied_blob'
        if entry.get(key) != blob_id(data):
            message = f'{path}: content does not match {key}'
            if syncing:
                if status == 'patched':
                    message = f'{path}: differs from the recorded patch'
                message += '; restore it or record it with `patch` first'
            problems.append(message)
        if is_executable(target) != bool(entry.get('executable')):
            problems.append(f'{path}: executable bit does not match the lock')
        # The current rule can differ from the one used for the recorded files.
        # Sync reapplies it after verifying the previous bytes and mode.
        if not syncing and status == 'verbatim' and injected(lock, data) is not None:
            problems.append(f'{path}: has the anchor line, so sync would insert the generated line')
        if status == 'injected':
            # The hash alone cannot vouch for an injected file: whoever edits
            # the file can update applied_blob. Taking the generated line back
            # out must give exactly the upstream content.
            originals = without_injection(lock, data)
            if not originals and not syncing:
                problems.append(f'{path}: the generated line does not follow the anchor line')
            elif originals and entry.get('upstream_blob') not in map(blob_id, originals):
                problems.append(f'{path}: differs from upstream by more than the generated line')
        if (status == 'patched' and anchor_index(lock, text_lines(data)) is not None
                and not has_generated_line(lock, data)):
            # Also what a patch made before inject.line changed looks like: the
            # merge keeps the old line.
            problems.append(f'{path}: has the anchor line but not the generated line')

    for found in sorted(plugin.rglob('*')):
        relative = found.relative_to(plugin).as_posix()
        if found.is_file() and relative != LOCK_NAME and relative not in listed:
            problems.append(f'{relative}: not listed in {LOCK_NAME}')
    return problems


SKILL_FILE = re.compile(r'skills/([a-zA-Z0-9_-]+)/SKILL\.md')
SLASH_COMMAND = re.compile(r'(?<![\w/.:-])/(?:(?P<namespace>[\w-]+):)?(?P<name>[\w-]+)(?![\w:/-])')
CODEX_MENTION = re.compile(
    r'(?<![\w$\\])\$(?:(?P<namespace>[\w-]+):)?(?P<name>[\w-]+)(?![\w:/-])')
NAMED_SKILL = re.compile(r'\*\*([a-z][a-z0-9-]*)\*\* (skill|principle)\b')


def named_skill(name, kind, known):
    principle = f'principle-{name}'
    return principle if kind == 'principle' and (principle in known or name not in known) else name


def codex_mentions(line, namespaces):
    """Qualified Codex commands, or an explicit skill mention in prose."""
    for match in CODEX_MENTION.finditer(line):
        namespace, name = match.groups()
        before = line[:match.start()]
        if namespace:
            if namespace in namespaces:
                yield name
        elif re.search(r'(?:\b(?:use|invoke|run|skill|select|call)\s+|^\s*(?:(?:[-+*]|\d+[.)])\s+)?)\x60?$', before, re.I):
            yield name


def skill_references(plugin, lock, names):
    """Locations in shipped Markdown that link to or invoke a reviewed skill."""
    locations = {name: [] for name in names}
    if not locations:
        return locations
    namespaces = set(lock.get('command_namespaces', [plugin.resolve().name]))
    known = set(locations).union(lock.get('external_skills', []), lock.get('reviewed_skill_skips', []))
    root = lock['upstream_root'].rstrip('/') + '/'
    for entry in lock['files']:
        path = entry.get('path') or entry['upstream'].removeprefix(root)
        match = SKILL_FILE.fullmatch(path)
        if match:
            known.add(match[1])
    for entry in lock['files']:
        path = entry.get('path', '')
        if entry['status'] == 'skipped' or not path.lower().endswith('.md'):
            continue
        shell_fence = None
        for number, line in enumerate((plugin / path).read_text(encoding='utf-8', errors='replace').splitlines(), 1):
            if shell_fence and line.strip().startswith(shell_fence):
                shell_fence = None
            elif not shell_fence and (fence := re.match(r'^\s*(\x60{3,}|~{3,})(?:bash|sh|zsh|shell|console)\b', line)):
                shell_fence = fence[1]
            found = {name for namespace, name in SLASH_COMMAND.findall(line)
                     if name in locations and (not namespace or namespace in namespaces)}
            if not shell_fence:
                found.update(name for name in codex_mentions(line, namespaces) if name in locations)
            for name, kind in NAMED_SKILL.findall(line):
                skill = named_skill(name, kind, known)
                if skill in locations:
                    found.add(skill)
            for destination in re.findall(r'\]\(<?([^\s#)>]+)', line):
                try:
                    url = urlsplit(destination)
                except ValueError:
                    continue
                if url.scheme or url.netloc or not url.path or url.path.startswith('/'):
                    continue
                target = posixpath.normpath(posixpath.join(posixpath.dirname(path), unquote(url.path)))
                parts = target.split('/', 2)
                if len(parts) >= 2 and parts[0] == 'skills' and parts[1] in locations:
                    found.add(parts[1])
            for name in found:
                if not path.startswith(f'skills/{name}/'):
                    locations[name].append((path, number))
    return locations


def host_entry_problems(plugin, lock, host):
    """The reviewed exemption list is explicit so an anchorless new skill needs a decision."""
    neutral = lock.get('host_neutral_skills', [])
    if not isinstance(neutral, list) or not all(isinstance(name, str) for name in neutral):
        return ['host_neutral_skills must list skill names']
    problems = []
    for doc in ('common', host):
        if not (plugin / 'docs/harness' / f'{doc}.md').is_file():
            problems.append(f'missing {doc} adapter')
    for path in sorted(plugin.glob('skills/*/SKILL.md')):
        name = path.parent.name
        body = path.read_text(encoding='utf-8')
        if host == 'claude' and name in neutral:
            continue
        shared_only = host == 'claude' and name == 'correct'
        common = re.search(r'\(\.\./\.\./docs/harness/common\.md(?:#[\w-]+)?\)', body)
        host_link = body.find(f'(../../docs/harness/{host}.md)')
        if host == 'codex' and '(../../docs/harness/claude.md)' in body:
            problems.append(f'{path.relative_to(plugin)}: remove the Claude adapter from the Codex entry')
        if not common or (not shared_only and host_link < common.end()):
            problems.append(f'{path.relative_to(plugin)}: check the shared policy and {host} entry '
                            'or explicitly classify a host-neutral skill')
    return problems


def check(plugin, source=None):
    """List what disagrees between the lock, the plugin folder and a checkout."""
    lock = read_lock(plugin)
    problems = plugin_problems(plugin, lock)
    if not problems and 'host_neutral_skills' in lock:
        problems += host_entry_problems(plugin, lock, 'claude')
    if not problems:
        shipped = {entry['path']: entry['status'] for entry in lock['files'] if entry.get('path')}
        installed = {match[1] for path in shipped if (match := SKILL_FILE.fullmatch(path))}
        excluded = set(lock.get('reviewed_skill_skips', [])) - installed
        for name, references in skill_references(plugin, lock, excluded).items():
            for path, line in references:
                action = 'edit the local file' if shipped[path] == 'local' else 'record the patch'
                problems.append(f'{path}:{line}: remove the reference to excluded skill {name}; {action}')
    if source is not None:
        problems += compare_with_source(lock, source)
    return problems


def compare_with_source(lock, source):
    problems = []
    if checked_out_commit(source) != lock['commit']:
        return [f"checkout is not at the lock's commit {lock['commit']}"]
    root = lock['upstream_root'].rstrip('/')
    files = upstream_files(source, lock['commit'], root)
    known = {entry['upstream']: entry for entry in lock['files'] if entry.get('upstream')}
    for upstream in sorted(files.keys() - known.keys()):
        problems.append(f'{upstream}: upstream file is not classified in the lock')
    for upstream in sorted(known.keys() - files.keys()):
        problems.append(f'{upstream}: listed but absent upstream; delete it or mark it local')
    for upstream in sorted(files.keys() & known.keys()):
        blob, mode = files[upstream]
        executable = mode == '100755'
        entry = known[upstream]
        if mode == '120000' and entry['status'] != 'skipped':
            problems.append(f'{upstream}: a symbolic link must be skipped')
        if entry.get('upstream_blob') != blob:
            problems.append(f'{upstream}: upstream_blob does not match upstream')
        if entry['status'] != 'skipped' and bool(entry.get('executable')) != executable:
            problems.append(f'{upstream}: executable bit does not match upstream')
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('sync', 'check', 'patch'):
        command = commands.add_parser(name)
        command.add_argument('--plugin', required=True, type=Path)
    for name in ('sync', 'check'):
        commands.choices[name].add_argument(
            '--source', type=Path, required=name == 'sync',
            help='checkout of the upstream repository')
    commands.choices['check'].add_argument(
        '--fetch', type=Path, metavar='DIR',
        help="fetch the lock's commit into DIR and compare with it")
    commands.choices['patch'].add_argument(
        '--path', required=True, help='imported file, relative to the plugin folder')
    commands.choices['sync'].add_argument(
        '--accept-new', action='store_true',
        help='also import ordinary unclassified files; runtime components need an exact include')
    args = parser.parse_args(argv)

    if args.command == 'sync':
        report = sync(args.plugin, args.source, args.accept_new)
        json.dump(report, sys.stdout, indent=2)
        print()
        return 0
    if args.command == 'patch':
        mark_patched(args.plugin, args.path)
        return 0
    source = args.source
    if args.fetch:
        source = fetched(read_lock(args.plugin), args.fetch)
    problems = check(args.plugin, source)
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
