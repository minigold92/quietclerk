"""What the engine keeps consistent by itself: names in the user's task list, reworded tasks, old WAVs, backups.

Synthetic meetings, real files and SQLite; no audio, model or provider.
"""
import sqlite3
import time
from contextlib import closing
from dataclasses import replace

import pytest

from quietclerk import artifacts, executor, notes, retention, store
import test_overrides
from test_executor import engine, fake_registry, rerun   # noqa: F401  (fixture)
from test_notes import again, context, publish   # noqa: F401  (fixture)
from test_overrides import api, mutate, settings   # noqa: F401  (fixtures)

TASKS = '## Tasks\n- [ ] Draft the screen (S2 / deadline unset) [t2]\n- [ ] Book the room (S1 / deadline unset) [t1]'


@pytest.fixture(autouse=True)
def tasks_with_speakers(monkeypatch):
    monkeypatch.setattr(test_overrides, 'SUMMARY', '## Key summary\n- S1 asked S2 to draft the design [t1, t2].\n' + TASKS)


def checkboxes(target):
    return [line for line in target.read_text().splitlines() if line.startswith('- [')]


def test_a_confirmed_name_replaces_the_label_in_untouched_task_lines(api):
    client, target, *_ = api
    text = target.read_text()
    first, second = checkboxes(target)
    # The first is only ticked; the second is reworded by the user, who also wrote a line of their own.
    mine = '- [ ] Ask S2 about fonts'
    target.write_text(text.replace(first, first.replace('[ ]', '[x]') + '\n' + mine).replace('Book the room', 'Book the big room'))
    mutate(client, 'speakers/S2', {'name': 'Alice', 'confirmed': True})
    mutate(client, 'speakers/S1', {'name': 'Bob', 'confirmed': True})
    lines = checkboxes(target)
    assert lines[0].startswith('- [x] Draft the screen (Alice / deadline unset) ') and lines[0].endswith(' ^task-1')
    text = target.read_text()     # put the label back by hand: another speaker's name must not undo that
    target.write_text(text.replace(lines[0], first))
    mutate(client, 'speakers/S3', {'name': 'Carol', 'confirmed': True})
    assert checkboxes(target)[0] == first
    target.write_text(text)
    assert lines[1] == mine and lines[2].startswith('- [ ] Book the big room (S1 / ')
    assert len(lines) == 3   # nothing proposed again as a second checkbox
    mutate(client, 'speakers/S2', {'name': 'R&D <lead>', 'confirmed': True})
    assert '(R&amp;D &lt;lead&gt; / ' in checkboxes(target)[0] and len(checkboxes(target)) == 3
    mutate(client, 'speakers/S2', {'name': None, 'confirmed': False})
    assert checkboxes(target)[0] == first.replace('[ ]', '[x]')


def test_labels_of_another_speaker_separation_are_not_named(api):
    client, target, run_id, runtime, _ = api
    with closing(store.connect(runtime.db)) as con:   # the tasks came from a run whose turns are gone or differ
        con.execute("UPDATE note_tasks SET first_run_id='earlier'")
        con.commit()
    before = checkboxes(target)
    mutate(client, 'speakers/S2', {'name': 'Alice', 'confirmed': True})
    assert checkboxes(target) == before


def test_a_reworded_task_gets_no_second_checkbox_but_a_new_one_does(context):   # noqa: F811
    summary = '## Key summary\n- A new design [t1].\n## Tasks\n- [ ] {} (S1 / deadline unset) [t1]'
    target = publish(context, summary=summary.format('Draft the new design of the library app'))
    second = again(context)
    publish(second, summary=summary.format('Draft a new design for the library app')
            + '\n- [ ] Print the posters (S1 / deadline unset) [t1]')
    body = target.read_text()
    assert '- Like a task you already have: Draft a new design for the library app' in body
    assert len(checkboxes(target)) == 2 and 'Print the posters' in checkboxes(target)[1]
    # Moved into the user's list, the new one is known from then on.
    moved = checkboxes(target)[1]
    target.write_text(body.replace(checkboxes(target)[0], checkboxes(target)[0] + '\n' + moved, 1))
    publish(again(second), summary=summary.format('Print the posters'))
    assert target.read_text().count('Print the posters') == 1


@pytest.mark.parametrize('a, b, same', [
    ('초안을 공유한다 (S1 / 기한 미정) [[#^t3|00:20]]', '초안을 공유하기 (S1 · 담당 확인 / 2026-12-01) [[#^t9|00:20]] · 근거 확인', True),
    ('초안을 공유한다 [[#^t3|00:20]]', '초안을 공유하기 [[#^t3|09:20]]', False),        # from another part of the meeting
    ('초안을 공유한다 [[#^t3|00:20]]', '예산을 확인한다 [[#^t3|00:20]]', False),
    ('초안을 공유한다 [[#^t3|00:20]]', '초안을 공유한다', False)])     # the user's own line cites nothing
def test_similar_task(a, b, same):
    assert notes.similar_task(a, b) is same


def wav_engine(calls, audio):
    """The fake pipeline with a real audio.wav output whose bytes a newer ffmpeg may change."""
    def convert(ctx, out):
        calls.append('convert')
        out.write_bytes(audio['bytes'])
    return tuple(replace(stage, output='audio.wav', execute=convert) if stage.name == 'convert' else stage
                 for stage in fake_registry(calls))


def test_resummary_after_the_wav_was_deleted_keeps_the_transcript(engine):   # noqa: F811
    con, config, row = engine
    calls, audio = [], {'bytes': b'one'}
    run = lambda: executor.Executor(con, 'boot', config, wav_engine(calls, audio)).run_one()
    assert run()['status'] == 'done'
    runs = config.root / 'work' / row['job_id'] / 'runs'
    for change in (b'two', None, b'three', None):     # None: summarized again while the new WAV is still there
        if change:
            for wav in runs.glob('*/audio.wav'):
                wav.unlink()
                artifacts.metadata(wav).unlink()
            audio['bytes'] = change
        calls.clear()
        store.request_process(con, row['job_id'], 'resummarize')
        assert run()['status'] == 'done'
        assert calls == ['convert'] * bool(change) + ['classify', 'summarize', 'render']


def published(engine, tmp_path, *, archive=True, age=8 * 86400):
    con, config, row = engine
    result = rerun(con, config, row, [])
    source = tmp_path / 'source.m4a'
    source.write_bytes(b'recording')
    con.execute('UPDATE jobs SET archive_path=?,sha256=? WHERE job_id=?', (str(source), artifacts.sha256(source), row['job_id']))
    if not archive:
        source.unlink()
    con.execute("INSERT INTO publications VALUES(?,?,'/note',NULL,'x','/tmp/x','committed',?)",
                (result['current_run_id'], row['job_id'], time.time() - age))
    con.commit()
    runs = config.root / 'work' / row['job_id'] / 'runs'
    first, second = runs / result['current_run_id'], runs / 'older'
    second.mkdir()
    for directory in (first, second):
        (directory / 'audio.wav').write_bytes(b'pcm')
        artifacts.metadata(directory / 'audio.wav').write_text('{}')
        (directory / 'turns.json').write_text('[]')
    return con, config, row, (first, second)


def test_old_wavs_of_every_run_go_and_nothing_else(engine, tmp_path):   # noqa: F811
    con, config, _, runs = published(engine, tmp_path)
    kept = {p for p in config.root.rglob('*') if 'audio.wav' not in p.name}
    assert retention.delete_old_wavs(con, config) == 2
    assert not list(config.root.rglob('audio.wav*')) and kept <= set(config.root.rglob('*'))
    assert retention.delete_old_wavs(con, config) == 0


@pytest.mark.parametrize('case', ['recent', 'no_recording', 'damaged_recording', 'queued', 'outside'])
def test_wavs_that_may_still_be_needed_stay(engine, tmp_path, case):   # noqa: F811
    con, config, row, runs = published(engine, tmp_path, archive=case != 'no_recording', age=6 * 86400 if case == 'recent' else 8 * 86400)
    if case == 'queued':
        store.request_process(con, row['job_id'], 'resummarize')
    elif case == 'outside':
        elsewhere = tmp_path / 'elsewhere'
        runs[0].parent.rename(elsewhere)
        runs[0].parent.symlink_to(elsewhere)
    elif case == 'damaged_recording':
        (tmp_path / 'source.m4a').write_bytes(b'')
    assert retention.delete_old_wavs(con, config) == 0
    assert all((run / 'audio.wav').exists() for run in runs)


def test_daily_backups_open_again_and_only_three_stay(engine):   # noqa: F811
    con, config, row = engine
    now = time.time()
    mine = config.root / 'state.sqlite3.bak-manual-20261201'
    mine.write_bytes(b'kept by hand')
    first = retention.back_up(con, config, now)
    assert first.stat().st_mode & 0o777 == 0o600
    assert retention.back_up(con, config, now + 3600) is None
    con.execute("UPDATE jobs SET source_name='changed.m4a'")
    con.commit()
    with closing(sqlite3.connect(first)) as copy:
        assert copy.execute('SELECT job_id,source_name FROM jobs').fetchall() == [(row['job_id'], 'sample.m4a')]
        assert copy.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    later = [retention.back_up(con, config, now + day * 86400 + 1) for day in (1, 2, 3)]
    assert sorted(config.root.glob('state.sqlite3.bak-*')) == sorted([*later, mine])


def test_an_odd_syncthing_answer_does_not_stop_the_service(tmp_path, monkeypatch, caplog):
    from quietclerk import config
    from quietclerk.serve import Runtime
    from quietclerk.server.integrations import Syncthing
    (tmp_path / '.ops').mkdir()
    runtime = Runtime(config.load(environ={'QC_ROOT': str(tmp_path)}), support=tmp_path / 'support', label_check=lambda _: False)
    monkeypatch.setattr(runtime, '_ops', lambda *args: None)
    monkeypatch.setattr(Syncthing, 'folder', lambda self: {}['myID'])
    monkeypatch.setattr(runtime.stopping, 'wait', lambda _: runtime.stopping.set())
    runtime._monitor()
    assert 'phone metric error: KeyError' in caplog.text
