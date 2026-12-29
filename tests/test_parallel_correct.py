"""Correction chunks are sent to the text engine up to `providers.parallel` at a time (contract 5.x, 8.x).

Synthetic transcripts only; the engines are fakes, the database in the last tests is a real SQLite file."""
import json
import re
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from quietclerk import artifacts, config, executor, postprocess, providers as llm, store
from quietclerk.providers import Completion, ProviderStatus
from quietclerk.stages.text import _legacy_llm

CHUNK = config.CORRECT_CHUNK_TURNS


def turns_of(count):
    return [{'start': i * 5.0, 'end': i * 5.0 + 4, 'speaker': 'S1', 'text': f'원문 {i}'} for i in range(count)]


def ids_in(prompt):
    body = prompt.split('교정할 전사(JSON):')[1].split('참고:')[0]
    return [int(x) for x in re.findall(r'"id": (\d+)', body)]


def reply(ids):
    return json.dumps([{'id': i, 'text': f'고친 {i}'} for i in ids], ensure_ascii=False)


class Probe:
    """Counts how many provider calls run at the same time and keeps the order in which they started and ended."""

    def __init__(self, behaviour):
        self.behaviour, self.lock = behaviour, threading.Lock()
        self.running = self.peak = 0
        self.started, self.ended = [], []

    def __call__(self, name, prompt):
        ids = ids_in(prompt)
        with self.lock:
            self.running += 1
            self.peak = max(self.peak, self.running)
            self.started.append(ids[0])
        try:
            return self.behaviour(name, ids, prompt)
        finally:
            with self.lock:
                self.running -= 1
                self.ended.append(ids[0])


def engines(monkeypatch, probe, names=('codex',)):
    class Fake:
        def __init__(self, name):
            self.name = name

        def endpoint_class(self):
            return 'external'

        def status(self):
            return ProviderStatus(True, True, 'test', 'verified')

        def complete(self, prompt, *, timeout):
            return Completion(probe(self.name, prompt), 'test', 'external', 0)

    monkeypatch.setattr(llm, 'registry', lambda settings: {n: Fake(n) for n in names})
    return {'providers.order': list(names), 'providers.consent': {n: ['transcript'] for n in names}}


class Recorder:
    """A context double whose record() is called from several threads, like the executor's context."""

    def __init__(self, settings):
        self.lock = threading.Lock()
        self.rows = []
        self.settings, self.current_stage, self.call_seq = settings, 'correct', 1
        self.checkpoint = lambda: None

    def record(self, method, *args, **kwargs):
        with self.lock:
            self.rows.append((method.__name__, threading.get_ident(), kwargs))


@pytest.fixture
def ctx(tmp_path):
    settings = config.load(environ={'QC_ROOT': str(tmp_path)}).snapshot()
    recorder = Recorder(settings)
    with llm.use_context(recorder):
        yield recorder


def run(ctx, monkeypatch, behaviour, count, parallel, names=('codex',)):
    probe = Probe(behaviour)
    ctx.settings.update(engines(monkeypatch, probe, names))
    started = time.monotonic()
    texts, notes = postprocess.correct(turns_of(count), [], parallel=parallel)
    return texts, notes, probe, time.monotonic() - started


def slow(seconds=.05):
    def behaviour(name, ids, prompt):
        time.sleep(seconds)
        return reply(ids)
    return behaviour


@pytest.mark.parametrize('parallel', [1, 2, 3, 4])
def test_at_most_parallel_calls_run_at_the_same_time(ctx, monkeypatch, parallel):
    _, _, probe, _ = run(ctx, monkeypatch, slow(), 8 * CHUNK, parallel)
    assert probe.peak == parallel
    assert sorted(probe.started) == [i * CHUNK for i in range(8)]


def test_parallel_one_is_the_sequential_path(ctx, monkeypatch):
    caller = threading.get_ident()
    threads = []

    def behaviour(name, ids, prompt):
        threads.append(threading.get_ident())
        return reply(ids)

    _, _, probe, _ = run(ctx, monkeypatch, behaviour, 4 * CHUNK, 1)
    assert set(threads) == {caller} and probe.started == [i * CHUNK for i in range(4)]


def messy(name, ids, prompt):
    """Chunk 60-119 only works in halves, 180-239 never works, 120-179 needs the second engine."""
    first = ids[0]
    if first == 3 * CHUNK:
        return reply(ids[:-1])                      # always one line short
    if name == 'codex' and first == 2 * CHUNK:
        raise llm.RateLimited('quota')
    if first == CHUNK and len(ids) > 30:
        return reply(ids[:-1])
    return reply(ids)


def test_result_is_byte_identical_to_the_sequential_run(ctx, monkeypatch):
    count = 5 * CHUNK + 7
    sequential = run(ctx, monkeypatch, messy, count, 1, names=('codex', 'claude'))[:2]
    parallel = run(ctx, monkeypatch, messy, count, 3, names=('codex', 'claude'))[:2]
    dump = lambda pair: json.dumps({'texts': pair[0], 'notes': pair[1]}, ensure_ascii=False, sort_keys=True)
    assert dump(parallel) == dump(sequential)
    notes = parallel[1]
    assert notes[:3] == ['correct 0-59: codex', 'correct 60-89: codex', 'correct 90-119: codex']
    assert notes[3] == 'correct 120-179: claude'
    assert any(n.startswith('correct 180-') and 'failed' in n for n in notes) and notes[-1] == 'correct 300-306: codex'
    assert parallel[0][3 * CHUNK] == '원문 180' and parallel[0][2 * CHUNK] == '고친 120'


def test_completion_order_does_not_change_the_result(ctx, monkeypatch):
    count = 6 * CHUNK

    def reversed_speed(name, ids, prompt):
        time.sleep(.04 * (5 - ids[0] // CHUNK))     # the first chunk answers last
        return reply(ids)

    expected = run(ctx, monkeypatch, slow(0), count, 1)[:2]
    texts, notes, probe, _ = run(ctx, monkeypatch, reversed_speed, count, 3)
    assert probe.ended != sorted(probe.ended)       # they really did finish out of order
    assert (texts, notes) == expected
    assert notes == [f'correct {i * CHUNK}-{i * CHUNK + CHUNK - 1}: codex' for i in range(6)]


def test_failed_chunk_is_split_inside_its_own_task(ctx, monkeypatch):
    def behaviour(name, ids, prompt):
        time.sleep(.02)
        return reply(ids[:-1]) if ids[0] == CHUNK and len(ids) > 30 else reply(ids)

    texts, notes, probe, _ = run(ctx, monkeypatch, behaviour, 3 * CHUNK, 3)
    assert notes == ['correct 0-59: codex', 'correct 60-89: codex', 'correct 90-119: codex', 'correct 120-179: codex']
    assert texts == [f'고친 {i}' for i in range(3 * CHUNK)]
    assert probe.started.count(CHUNK) == 3          # the whole chunk twice (structure retry), then its first half
    assert 90 in probe.started


@pytest.mark.parametrize('error, expected', [
    (llm.AuthExpired('login'), executor.Blocked),
    (llm.ToolUseDetected(), llm.ToolUseDetected),
    (llm.ContextTooLong('long'), executor.StageFailure)])
def test_fatal_error_starts_no_waiting_chunk(ctx, monkeypatch, error, expected):
    def behaviour(name, ids, prompt):
        if ids[0] == 0:
            raise error
        time.sleep(.3)
        return reply(ids)

    probe = Probe(behaviour)
    ctx.settings.update(engines(monkeypatch, probe))
    with pytest.raises(expected) as caught:
        postprocess.correct(turns_of(6 * CHUNK), [], parallel=2)
    if isinstance(error, llm.AuthExpired):
        assert caught.value.reason == 'auth'
    assert 0 in probe.started and set(probe.started) <= {0, CHUNK}   # nothing past the chunks already running began
    assert probe.running == 0                        # and no call is still running when the error surfaces


def test_rate_limit_keeps_the_existing_rules(ctx, monkeypatch):
    def behaviour(name, ids, prompt):
        if ids[0] == 0:
            raise llm.RateLimited('quota')           # only the piece that starts at line 0 can never be answered
        return reply(ids)

    sequential = run(ctx, monkeypatch, behaviour, 4 * CHUNK, 1)[:2]
    parallel = run(ctx, monkeypatch, behaviour, 4 * CHUNK, 3)[:2]
    assert parallel == sequential
    assert parallel[1][0].startswith('correct 0-14: failed')
    assert parallel[0][:15] == [f'원문 {i}' for i in range(15)] and parallel[0][15:] == [f'고친 {i}' for i in range(15, 4 * CHUNK)]


def test_run_records_and_chunk_map_are_consistent(ctx, monkeypatch):
    def behaviour(name, ids, prompt):
        time.sleep(.02)
        return reply(ids[:-1]) if ids[0] in (CHUNK, 3 * CHUNK) and len(ids) > 30 else reply(ids)

    count = 5 * CHUNK
    run(ctx, monkeypatch, behaviour, count, 4)
    starts = [kw for name, _, kw in ctx.rows if name == 'start_stage']
    finishes = [kw for name, _, kw in ctx.rows if name == 'finish_stage']
    seqs = [kw['seq'] for kw in starts]
    assert len(seqs) == len(set(seqs)) and sorted(seqs) == list(range(2, 2 + len(seqs)))   # 1 is the stage's own row
    assert sorted(kw['seq'] for kw in finishes) == sorted(seqs)
    assert all(kw['sent_fields'] == [] for kw in starts)
    by_chunk = {}
    for kw in starts:
        by_chunk.setdefault(kw['chunk'], []).append(kw)
    # The two halves of a split chunk point at the first call that tried the whole chunk; the rest point at the stage.
    for chunk, rows in by_chunk.items():
        lo, hi = map(int, chunk.split('-'))
        if hi - lo + 1 == CHUNK:
            assert {kw['parent_seq'] for kw in rows} == {1}
        else:
            whole = min(r['seq'] for r in by_chunk[f'{lo // CHUNK * CHUNK}-{lo // CHUNK * CHUNK + CHUNK - 1}'])
            assert {kw['parent_seq'] for kw in rows} == {whole}
    spans = ctx._provider_chunks
    assert sorted(spans) == sorted(tuple(map(int, c.split('-'))) for c in by_chunk)
    assert all(spans[tuple(map(int, c.split('-')))] == min(r['seq'] for r in rows) for c, rows in by_chunk.items())


def test_a_database_connection_is_never_shared_between_threads(tmp_path, monkeypatch):
    """The real executor context: every worker thread writes its own run records through its own connection."""
    settings = config.load(tmp_path / 'settings.toml', {'QC_ROOT': str(tmp_path), 'QC_SINCE': '1970-01-01 00:00'})
    con = store.connect(tmp_path / 'state.sqlite3')
    row = store.add_job(con, '20261109-101500-aaaaaaaa', 'a' * 64, 'sample.m4a', '/synthetic/source.m4a', 600)
    snapshot = settings.snapshot()
    probe = Probe(slow(.03))
    snapshot.update(engines(monkeypatch, probe))
    result = {}

    def correct(ctx, out):
        with _legacy_llm(ctx):
            result['texts'], result['notes'] = postprocess.correct(turns_of(5 * CHUNK), [], parallel=3)
        artifacts.write_json(out, result)

    finish = replace(executor.Stage('render', 'render.json', ('correct',), {}, None),
                     execute=lambda ctx, out: (artifacts.write_json(out, {}),
                                               setattr(ctx, 'note_path', Path(ctx.settings['output']) / 'n.md')))
    stages = (executor.Stage('correct', 'correct.json', ('archive',), {}, correct), finish)
    done = executor.Executor(con, 'boot', snapshot, stages).run_one()
    assert done['status'] == 'done', done['last_error']
    assert probe.peak == 3
    rows = con.execute("SELECT * FROM stage_runs WHERE stage='correct' AND parent_seq=1 ORDER BY seq").fetchall()
    assert sorted(r['chunk'] for r in rows) == sorted(f'{i * CHUNK}-{i * CHUNK + CHUNK - 1}' for i in range(5))
    assert {r['status'] for r in rows} == {'done'} and all(json.loads(r['sent_fields']) == ['transcript'] for r in rows)
    assert len({r['seq'] for r in rows}) == 5 and all(r['provider'] == 'codex' and r['model'] == 'test' for r in rows)
    assert result['texts'] == [f'고친 {i}' for i in range(5 * CHUNK)]
    con.close()


def test_a_user_exclusion_stops_the_remaining_chunks(tmp_path, monkeypatch):
    settings = config.load(tmp_path / 'settings.toml', {'QC_ROOT': str(tmp_path), 'QC_SINCE': '1970-01-01 00:00'})
    con = store.connect(tmp_path / 'state.sqlite3')
    row = store.add_job(con, '20261109-101500-aaaaaaaa', 'a' * 64, 'sample.m4a', '/synthetic/source.m4a', 600)
    snapshot = settings.snapshot()

    def behaviour(name, ids, prompt):
        if ids[0] == 0:
            other = store.connect(tmp_path / 'state.sqlite3')   # the user presses "exclude" while the first chunk runs
            store.exclude(other, row['job_id'])
            other.close()
        time.sleep(.1)
        return reply(ids)

    probe = Probe(behaviour)
    snapshot.update(engines(monkeypatch, probe))

    def correct(ctx, out):
        with _legacy_llm(ctx):
            postprocess.correct(turns_of(6 * CHUNK), [], parallel=2)
        artifacts.write_json(out, {})

    done = executor.Executor(con, 'boot', snapshot, (executor.Stage('correct', 'correct.json', ('archive',), {}, correct),)).run_one()
    assert done['status'] == 'skipped'
    assert 2 * CHUNK not in probe.started and set(probe.started) <= {0, CHUNK}
    con.close()


def test_the_setting_is_not_part_of_the_cache_key(tmp_path):
    from quietclerk.stages import text
    correct = next(s for s in text.stages() if s.name == 'correct')

    def params(parallel):
        settings = config.load(environ={'QC_ROOT': str(tmp_path)}).snapshot() | {'providers.parallel': parallel}
        return correct.params(SimpleNamespace(settings=settings, paths={}, job={'language_override': None}))

    assert params(1) == params(4)
    assert 'parallel' not in json.dumps(params(3))


@pytest.mark.parametrize('parallel', [1, 4])
def test_the_stage_hands_the_setting_to_the_correction(tmp_path, monkeypatch, parallel):
    from quietclerk.stages import text
    seen = []
    monkeypatch.setattr(text.postprocess, 'correct', lambda turns, alt, language, **kw: seen.append(kw) or ([], []))
    work = tmp_path / 'w'
    work.mkdir()
    for name in ('turns', 'second_pass'):
        (work / f'{name}.json').write_text('[]')
    settings = config.load(environ={'QC_ROOT': str(tmp_path)}).snapshot() | {'providers.parallel': parallel, 'vocabulary.terms': ['OCP']}
    ctx = SimpleNamespace(settings=settings, paths={'turns': work / 'turns.json', 'second_pass': work / 'second_pass.json'},
                          job={'language_override': None}, load=lambda n: [], record=None, checkpoint=None,
                          current_stage='correct', call_seq=1)
    text._correct(ctx, work / 'out.json')
    assert seen == [{'parallel': parallel, 'terms': ['OCP'], 'context': None}]


def test_pipeline_calls_share_a_slot_and_a_provider_check_needs_it_alone():
    codex, ollama = SimpleNamespace(name='codex'), SimpleNamespace(name='ollama')
    inside, release = threading.Event(), threading.Event()

    def holder(provider):
        with llm.execution_slot(provider, exclusive=False):
            inside.set()
            release.wait(5)

    thread = threading.Thread(target=holder, args=(codex,))
    thread.start()
    inside.wait(5)
    try:
        with llm.execution_slot(codex, exclusive=False, blocking=False):   # a second pipeline call fits
            pass
        with pytest.raises(llm.Busy):                                    # a tool check does not
            with llm.execution_slot(codex, blocking=False):
                pass
    finally:
        release.set()
        thread.join()
    with llm.execution_slot(codex, blocking=False):                        # free again; re-entry in the same thread works
        with llm.execution_slot(codex, blocking=False):
            pass
    inside.clear()
    release.clear()
    thread = threading.Thread(target=holder, args=(ollama,))
    thread.start()
    inside.wait(5)
    try:
        with pytest.raises(llm.Busy):                                    # one local model call at a time
            with llm.execution_slot(ollama, exclusive=False, blocking=False):
                pass
    finally:
        release.set()
        thread.join()
