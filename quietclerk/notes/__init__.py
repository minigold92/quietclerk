"""V2 note invariants: strict identity, sticky ownership, byte-preserved user body.

Malformed/duplicate frontmatter or markers and ambiguous/unsafe paths never write.
The publication journal and durable payload allow recovery without model calls.
"""
import ctypes
import errno
import logging
import hashlib
import html
import base64
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import yaml

from .. import render, store


class NoteConflict(ValueError):
    def __init__(self, reason='note_conflict'):
        super().__init__(reason)


class Loader(yaml.SafeLoader):
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise NoteConflict()
        return super().compose_node(parent, index)

Loader.yaml_implicit_resolvers = {
    key: [(tag, regex) for tag, regex in values if tag != 'tag:yaml.org,2002:timestamp']
    for key, values in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def _mapping(loader, node):
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node)
        if not isinstance(key, str) or key in result:
            raise NoteConflict()
        result[key] = loader.construct_object(value_node)
    return result


Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def parse_note(data):
    match = re.match(rb'\A---\r?\n(.*?)\r?\n---(?:\r?\n|\Z)', data, re.S)
    if not match:
        raise NoteConflict()
    try:
        props = yaml.load(match[1].decode('utf-8'), Loader=Loader)
        # Reject cyclic YAML aliases and non-JSON values; they cannot be owned safely.
        json.dumps(props, ensure_ascii=False, allow_nan=False)
    except (yaml.YAMLError, UnicodeError, TypeError, ValueError, RecursionError) as exc:
        raise NoteConflict() from exc
    if not isinstance(props, dict):
        raise NoteConflict()
    return props, data[match.end():]


def dump_frontmatter(props):
    return '---\n' + yaml.safe_dump(props, allow_unicode=True, sort_keys=False, default_flow_style=False) + '---\n'


def safe_path(root, path):
    root, path = Path(root).absolute(), Path(path).absolute()
    try:
        path.resolve().relative_to(root.resolve())
        parts = path.relative_to(root).parts
    except ValueError:
        return False
    # Only components inside root may not be links; root's own ancestors (e.g. macOS /tmp) may be.
    return not any(root.joinpath(*parts[:i]).is_symlink() for i in range(1, len(parts) + 1))


def safe_notes(root):
    if not root.is_dir() or root.is_symlink():
        return []
    return sorted(p for p in root.rglob('*.md') if '.quietclerk-tmp' not in p.relative_to(root).parts
                  and safe_path(root, p) and p.is_file())


def find_existing(output, job):
    matches = []
    for path in safe_notes(Path(output)):
        try:
            props, _ = parse_note(path.read_bytes())
        except ValueError:
            continue
        if (type(props.get('qc_schema')) is int and props['qc_schema'] == 2
                and props.get('job_id') == job['job_id'] and props.get('source_sha256') == job['sha256']):
            matches.append(path)
    if len(matches) > 1:
        raise NoteConflict()
    return matches[0] if matches else None


USER_FIELDS = {'project', 'attendees', 'status'}


def merge_fields(generated, current, records):
    """A changed engine value becomes user-owned until explicitly reset elsewhere."""
    merged = dict(current or {})
    changes = {}
    for field, value in generated.items():
        record = records.get(field)
        owner = record['owner'] if record else ('user' if field in USER_FIELDS or (
            current is not None and field in ('title', 'division')) else 'engine')
        if record and owner == 'engine' and current is not None:
            previous = json.loads(record['last_generated'])
            if field not in current or current[field] != previous:
                owner = 'user'
        if field == 'tags':
            tags = current.get('tags', []) if current else []
            if not isinstance(tags, list):
                raise NoteConflict()
            merged[field] = [t for t in tags if t != 'meeting-notes'] + ['meeting-notes']
            owner = 'engine'
        elif owner == 'engine' or current is None:
            merged[field] = value
        changes[field] = {'owner': owner, 'last_generated': json.dumps(value, ensure_ascii=False)}
    return merged, changes


def _task_key(text):
    """Same task sentence regardless of which transcript lines a re-summary cites."""
    return ' '.join(re.sub(r'\[\[#\^t\d+\\?\|[^\]]*\]\]|\[\?t\d+\]', ' ', text).split())


_CITE_TIME = re.compile(r'\[\[#\^t\d+\\?\|([^\]]*)\]\]')
_CHECKBOX = re.compile(r'(?m)^\s*[-*] \[.\] (.+?)(?:[ \t]+\^[\w-]+)?[ \t\r]*$')
_TASK_EXTRAS = re.compile(r'\([^()]*/[^()]*\)|· (?:근거 확인|화자 확인|원음 확인|Check (?:source|speaker|audio))|숫자 확인|Check numbers')
SIMILAR_TASK = .5   # every pair above it in nine re-summarized meetings was the same work (2026-12-31)


def _task_words(text):
    """Character pairs of the work itself, without its links, owner, deadline and marks."""
    text = re.sub(r'\W', '', _TASK_EXTRAS.sub(' ', _task_key(text))).lower()
    return {text[i:i + 2] for i in range(len(text) - 1)}


def similar_task(a, b):
    """Probably the same work worded again: much the same words, from a speech both cite."""
    x, y = _task_words(a), _task_words(b)
    times, others = set(_CITE_TIME.findall(a)), set(_CITE_TIME.findall(b))
    return bool(x and y and times & others) and 2 * len(x & y) / (len(x) + len(y)) >= SIMILAR_TASK


def _same_labels(ctx, run_id):
    """Whether S1, S2, ... still mean what they meant in the run that wrote the tasks."""
    def rows(run):
        path = Path(ctx.settings['root']) / 'work' / ctx.job['job_id'] / 'runs' / str(run) / 'turns.json'
        return [(t['start'], t['speaker']) for t in json.loads(path.read_text(encoding='utf-8'))]
    try:
        return run_id == ctx.job['current_run_id'] or rows(run_id) == rows(ctx.job['current_run_id'])
    except (OSError, ValueError, TypeError, KeyError):
        return False


def task_names(con, job_id, rows=None):
    """Confirmed names as replace_speaker_names takes them, for a text that render.py already made safe."""
    from ..overrides import stored_names
    return {label: {**row, 'name': html.escape(render._inert_plugins(row['name']), quote=False)}
            for label, row in stored_names(con, job_id, rows).items()}


def _user_tasks(ctx, body):
    """(body with confirmed names in untouched task lines, texts of every task the user already has).

    A line is untouched only if it is exactly what the engine wrote; its checkbox may have changed.
    Lines the user edited, moved or removed stay as they are.
    """
    before = task_names(ctx.con, ctx.job['job_id'])
    extra = getattr(ctx, 'publication_extra', {})
    state = extra.get('overrides') or getattr(ctx, 'override_state', None)
    after = before if state is None else task_names(None, None, state['speakers'])
    start, end = record_span(body)
    head, known = body[:start], []
    for row in ctx.con.execute('SELECT task_id,first_run_id,text FROM note_tasks WHERE job_id=?', (ctx.job['job_id'],)):
        old, new = (render.replace_speaker_names(row['text'], names) for names in (before, after))
        known += [row['text'], old, new]
        if 'rewrite' in extra and old != new and _same_labels(ctx, row['first_run_id']):
            ident = row['task_id'].rsplit(':', 1)[-1]
            line = re.compile(rb'(?m)^(- \[[^\]\n]\] )' + re.escape(old.encode())
                              + rb'(?= \^' + re.escape(ident.encode()) + rb'\r?$)')
            head = line.sub(lambda match, new=new: match[1] + new.encode(), head, count=1)
    known += _CHECKBOX.findall((head + body[end:]).decode('utf-8'))
    return head + body[start:], known


def record_span(body):
    """(start, end) byte offsets of the engine-owned record: from the single record heading
    line to the first notes heading after it. Anything else in the body is the user's."""
    lines, offset, record, end = body.split(b'\n'), 0, [], None
    record_lines = {h.encode() for h in render.RECORD_HEADINGS.values()}
    notes_lines = {h.encode() for h in render.NOTES_HEADINGS.values()}
    for line in lines:
        text = line.rstrip(b'\r')
        if text in record_lines:
            record.append(offset)
        elif record and end is None and text in notes_lines:
            end = offset
        offset += len(line) + 1
    if len(record) != 1 or end is None:
        raise NoteConflict()
    return record[0], end


def _record(header, generated, language):
    """Engine section; boundary headings inside model text are demoted so the span stays unique."""
    boundaries = {*render.RECORD_HEADINGS.values(), *render.NOTES_HEADINGS.values()}
    generated = '\n'.join('#' + line if line.strip() in boundaries else line for line in generated.split('\n'))
    return f'{render.RECORD_HEADINGS[language]}\n\n{header}\n\n{generated}\n\n'


def new_body(header, generated, task_texts, language='ko'):
    # Short note-local block IDs: Obsidian shows them in Live Preview, so a UUID is noise.
    tasks = [{'task_id': f'task-{i}', 'text': text} for i, text in enumerate(task_texts, 1)]
    task_lines = '\n'.join(f'- [ ] {t["text"]} ^{t["task_id"]}' for t in tasks)
    body = (f'{render.TASK_HEADINGS[language]}\n{task_lines}\n\n'
            f'{_record(header, generated, language)}{render.NOTES_HEADINGS[language]}\n')
    return body.encode('utf-8'), tasks


def merge_body(current, header, generated, tasks, language, similar=()):
    start, end = record_span(current)
    if tasks or similar:
        like = 'Like a task you already have: ' if language == 'en' else '기존 할 일과 비슷함: '
        generated += '\n\n## ' + ('Newly proposed tasks' if language == 'en' else '새로 제안된 할 일')
        generated += '\n' + '\n'.join(['- [ ] ' + task for task in tasks] + [f'- {like}{task}' for task in similar])
    return current[:start] + _record(header, generated, language).encode() + current[end:]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def durable_write(path, data):
    with path.open('xb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _payload_path(publication):
    return Path(publication['temp_path'] + '.json')


def _time_first_path(path, recorded_at):
    recorded = datetime.strptime(recorded_at, '%Y%m%d-%H%M%S')
    if path.name.startswith(f'{recorded:%Y-%m-%d_%H%M}_'):
        return path  # Already time-first, even if its title happens to end in HHMM.
    match = re.fullmatch(re.escape(f'{recorded:%Y-%m-%d}_') + r'(.+)_' +
                         re.escape(f'{recorded:%H%M}.md'), path.name)
    # Only a slug the old engine could emit is eligible. Keep its exact spelling.
    if not match or re.search(r'[\s\\/:*?"<>|#^\[\]%]', match[1]) or len(match[1]) > 165:
        return path
    target = path.with_name(f'{recorded:%Y-%m-%d_%H%M}_{match[1]}.md')
    return path if target.exists() or target.is_symlink() else target


def _rename_no_replace(source, target):
    """Atomic same-filesystem move, including collision checks on macOS/Linux."""
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == 'darwin':
        rename = libc.renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        result = rename(os.fsencode(source), os.fsencode(target), 0x4)  # RENAME_EXCL
    elif sys.platform.startswith('linux'):
        rename = libc.renameat2
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        result = rename(-100, os.fsencode(source), -100, os.fsencode(target), 1)  # AT_FDCWD, NOREPLACE
    else:
        raise OSError(errno.ENOTSUP, 'exclusive rename is unavailable')
    if result:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(target))


def _rename_daily(pending, target):
    source = pending.get('source_path')
    if not source or Path(source) == target:
        return
    from .. import daily
    try:
        daily.link(pending['daily_settings'], target, pending['daily_title'],
                   pending['recorded_at'], previous_stem=Path(source).stem)
    except Exception as exc:  # Same best-effort policy as the post-publication hook.
        logging.getLogger('rec').warning('daily note rename link failed: %s', exc)


def publish(ctx, props, generated, tasks, language, *, conversion=None):
    output = Path(ctx.settings['output']).absolute()
    existing = find_existing(output, ctx.job)
    if conversion is not None and existing != conversion['source']:
        raise NoteConflict('conversion_changed')
    current, body, old = None, None, None
    if existing:
        old = existing.read_bytes()
        current, body = parse_note(old)
        if conversion is not None:
            if existing != conversion['source'] or hashlib.sha256(old).hexdigest() != conversion['previous_hash']:
                raise NoteConflict('conversion_changed')
        else:
            try:
                record_span(body)
            except NoteConflict:
                if store.note_was_migrated(ctx.con, ctx.job['job_id'], output):
                    raise NoteConflict('note_update_blocked')
                raise
    records = store.note_field_records(ctx.con, ctx.job['job_id'])
    merged, fields = merge_fields(props, current, records)
    header = render.header(merged, language)
    if body is None or conversion is not None:
        body, new_tasks = new_body(header, generated, tasks, language)
        if conversion is not None:
            body += conversion['preserved']
    else:
        # Only tasks the user does not have yet are "new": the first summary's, under any name its speakers had
        # since, and the ones in the user's own list. A reworded one is shown without a second checkbox.
        body, known = _user_tasks(ctx, body)
        keys = {_task_key(text) for text in known}
        fresh = [t for t in tasks if _task_key(t) not in keys]
        similar = [t for t in fresh if any(similar_task(t, text) for text in known)]
        body = merge_body(body, header, generated, [t for t in fresh if t not in similar], language, similar)
        new_tasks = []
    target = existing or output / render.note_name(datetime.strptime(ctx.job['recorded_at'], '%Y%m%d-%H%M%S'),
                                                  merged.get('title'), 'Recording', mtype=merged.get('type'))
    if conversion is not None:
        target = conversion['target']
        if target != existing and (target.exists() or target.is_symlink()):
            raise NoteConflict('note_name_conflict')
    elif existing:
        target = _time_first_path(existing, ctx.job['recorded_at'])
    if not safe_path(output, target) or (not existing and target.exists()):
        raise NoteConflict()
    content = dump_frontmatter(merged).encode() + body
    ctx.checkpoint()
    temp_dir = output / '.quietclerk-tmp'
    if not safe_path(output, temp_dir):
        raise NoteConflict()
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp = temp_dir / (ctx.run_id + '.md')
    pending = {'fields': fields, 'tasks': new_tasks, 'review_reasons': merged.get('review_reasons', []),
               'output': str(output), 'previous_b64': base64.b64encode(old).decode('ascii') if old is not None else None}
    if conversion is not None:
        pending['conversion'] = True
    if existing and target != existing:
        pending.update(source_path=str(existing), daily_settings=dict(ctx.settings),
                       daily_title=merged.get('title') or target.stem, recorded_at=ctx.job['recorded_at'])
    pending.update(getattr(ctx, 'publication_extra', {}))
    if hasattr(ctx, 'override_state'):
        pending['overrides'] = ctx.override_state
    try:
        durable_write(temp, content)
        durable_write(Path(str(temp) + '.json'), json.dumps(pending, ensure_ascii=False).encode())
        sync_directory(temp_dir)
        previous_hash = hashlib.sha256(old).hexdigest() if old is not None else None
        ctx.record(store.prepare_publication, target, previous_hash, hashlib.sha256(content).hexdigest(), temp)
        ctx.checkpoint()
        source = existing or target
        if not safe_path(output, source) or not safe_path(output, target) or digest(source) != previous_hash:
            ctx.record(store.publication_conflict)
            raise NoteConflict()
        if existing and target != existing:
            try:
                _rename_no_replace(existing, target)
            except FileExistsError:
                if conversion is not None:
                    ctx.record(store.publication_conflict)
                    raise NoteConflict('note_name_conflict')
                # A file appeared after preparation. The old path is still ours;
                # retarget the same journal instead of overwriting the collision.
                target = existing
                ctx.record(store.retarget_publication, target)
            else:
                sync_directory(target.parent)
        temp.replace(target)
        sync_directory(target.parent)
        ctx.record(store.rename_publication)
        _rename_daily(pending, target)
        ctx.record(store.commit_publication, pending)
    except Exception:
        publication = ctx.con.execute('SELECT * FROM publications WHERE run_id=?', (ctx.run_id,)).fetchone()
        if publication is not None and publication['state'] == 'prepared':
            recover_publication(ctx.con, publication)
        elif publication is None or publication['state'] == 'conflict':
            temp.unlink(missing_ok=True)
            Path(str(temp) + '.json').unlink(missing_ok=True)
        raise
    Path(str(temp) + '.json').unlink(missing_ok=True)
    try:
        temp_dir.rmdir()  # leave no empty engine folder in the synced vault
    except OSError:
        pass  # another run's pending publication still lives there
    from ..hooks import after_publish
    after_publish(ctx.con, ctx.job['job_id'])
    return target, merged.get('review_reasons', [])


def recover_publication(con, publication):
    """store.recover hook. No provider calls; hash mismatch is never overwritten."""
    target, temp = Path(publication['target_path']), Path(publication['temp_path'])
    pending_path = _payload_path(publication)
    try:
        pending = json.loads(pending_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        store.recover_publication_conflict(con, publication['run_id'])
        return
    output = Path(pending['output'])
    if not safe_path(output, target) or not safe_path(output, temp) or not safe_path(output, pending_path):
        store.recover_publication_conflict(con, publication['run_id'])
        return
    source = Path(pending.get('source_path', target))
    if not safe_path(output, source):
        store.recover_publication_conflict(con, publication['run_id'])
        return
    if publication['state'] == 'prepared':
        # A kill between either filesystem move and the renamed commit rolls back.
        if source != target:
            if source.exists():
                # No move happened; an independently-created target belongs to its user.
                if digest(source) != publication['prev_hash']:
                    store.recover_publication_conflict(con, publication['run_id'])
                    return
            else:
                actual = digest(target)
                if actual not in (publication['prev_hash'], publication['new_hash']):
                    store.recover_publication_conflict(con, publication['run_id'])
                    return
                if actual != publication['prev_hash']:
                    temp.unlink(missing_ok=True)
                    durable_write(temp, base64.b64decode(pending['previous_b64'], validate=True))
                    temp.replace(target)
                    sync_directory(target.parent)
                try:
                    _rename_no_replace(target, source)
                except FileExistsError:
                    store.recover_publication_conflict(con, publication['run_id'])
                    return
                sync_directory(source.parent)
        elif not temp.exists() and digest(target) == publication['new_hash']:
            if pending['previous_b64'] is None:
                target.unlink()
            else:
                durable_write(temp, base64.b64decode(pending['previous_b64'], validate=True))
                temp.replace(target)
            sync_directory(target.parent)
        temp.unlink(missing_ok=True)
        pending_path.unlink(missing_ok=True)
        store.discard_prepared_publication(con, publication['run_id'])
        if 'rewrite' in pending:
            from ..overrides import rollback_rewrite
            rollback_rewrite(con, publication['run_id'], pending['rewrite'])
        if pending.get('conversion'):
            store.abort_note_conversion(con, publication['run_id'])
    elif publication['state'] == 'renamed':
        if digest(target) != publication['new_hash']:
            store.recover_publication_conflict(con, publication['run_id'])
            return
        _rename_daily(pending, target)
        store.finish_recovered_publication(con, publication['run_id'], pending)
        pending_path.unlink(missing_ok=True)
        from ..hooks import after_publish
        after_publish(con, publication['job_id'])
