"""Exercise the Cohere decode/argmax boundary with synthetic audio and NumPy only."""
import importlib.metadata
import json
import sys
import wave
from types import SimpleNamespace

import numpy as np
import pytest

from quietclerk import worker
from quietclerk.backends import Availability, mlx
from quietclerk.stages import note

SR = 16000


def test_quiet_cut_uses_the_lowest_energy_frame_in_the_last_twelve_seconds():
    audio = np.ones(80 * SR, dtype=np.float32)
    audio[47 * SR:48 * SR] = 0  # quieter but outside the search
    audio[54 * SR:54 * SR + SR // 10] = -.01
    audio[59 * SR:60 * SR] = .1
    cut = 54 * SR + SR // 20
    assert list(mlx.quiet_chunks(audio, SR)) == [(0, cut), (cut, len(audio))]


@pytest.mark.parametrize('samples', [60 * SR, 60 * SR + 1, 75 * SR, 117 * SR + 1, 301 * SR + 31])
def test_quiet_chunks_cover_every_sample_without_a_short_tail(samples):
    audio = np.ones(samples, dtype=np.float32)
    audio[-15 * SR - SR // 10:] = 0  # reserve the tail even if the latest possible frame wins
    chunks = list(mlx.quiet_chunks(audio, SR))
    assert chunks[0][0] == 0 and chunks[-1][1] == samples
    assert all(a[1] == b[0] for a, b in zip(chunks, chunks[1:]))
    assert all(15 * SR <= end - start <= 60 * SR for start, end in chunks)
    if samples == 60 * SR:
        assert chunks == [(0, samples)]
    if samples == 60 * SR + 1:
        assert chunks[-1][0] == samples - 15 * SR - SR // 20


class Port:
    """Token 1 wins the first step, but 2 → 3 → EOS wins on mean log probability."""
    config = SimpleNamespace(eos_token_id=0, vocab_size=10)

    def __init__(self, mode):
        self.mode = mode
        self.calls = []
        self.batches = []

    def decode(self, ids, memory, valid, cache):
        batch = len(ids)
        self.batches.append(batch)
        layer = cache[0]
        scores = np.full((batch, 1, self.config.vocab_size), -30., dtype=np.float32)
        if ids.shape[1] > 1:
            layer['self'] = SimpleNamespace(keys=ids, values=ids)
            layer['cross'] = (memory, memory)
            if self.mode == 'cache':
                del layer['self']  # old port can still run greedily, beam cannot reorder this cache
            scores[0, 0, 1:3] = np.log([.55, .45])
        else:
            if self.mode != 'cache':
                assert len(layer['self'].keys) == len(layer['self'].values) == len(layer['cross'][0]) == batch
            for i, token in enumerate(ids[:, 0]):
                if self.mode == 'budget':
                    scores[i, 0, 3] = 0
                elif token == 1:
                    scores[i, 0, :2] = np.log([.51, .49])
                else:
                    scores[i, 0, 3 if token == 2 else 0] = 0
        return scores

    def generate(self, audio, *, max_tokens, word_timestamps, **options):
        segments, count = [], 0
        duration = len(audio) / SR
        for start in range(0, len(audio), 35 * SR):
            ids, cache, tokens = np.array([[8, 9]]), [{}], []
            memory = np.array([[1.]])
            for _ in range(max_tokens):
                ids = self.decode(ids, memory, None, cache)[:, -1].argmax(axis=-1)[:, None]
                token = ids.item()
                if token == self.config.eos_token_id:
                    break
                tokens.append(token)
            self.calls.append((duration, word_timestamps, tokens))
            if self.mode == 'alignment' and word_timestamps:
                raise ValueError('not enough frames for CTC')
            count += len(tokens)
            text = 'one' if tokens == [1] else 'two three'
            if self.mode == 'repeat' and duration > 15:
                text = 'looped ' * 4
            row = {'start': start / SR, 'end': min(duration, start / SR + 35), 'text': text}
            if word_timestamps:
                row['words'] = [{'word': w, 'start': start / SR + .1 * i, 'end': start / SR + .1 * (i + 1)}
                                for i, w in enumerate(text.split())]
            segments.append(row)
        return SimpleNamespace(segments=segments, generation_tokens=count)


class LockedPort(Port):
    @property
    def decode(self):
        return super().decode


def fake(monkeypatch, *, settings=None, seconds=2, mode='', version='0.6.10'):
    model = (LockedPort if mode == 'locked' else Port)(mode)
    backend = mlx.MLXBackend(settings)
    monkeypatch.setattr(backend, '_model', lambda role: role)
    monkeypatch.setattr(mlx, 'read_audio', lambda _: (np.ones(SR * seconds, dtype=np.float32), SR))
    monkeypatch.setitem(sys.modules, 'mlx_audio.stt', SimpleNamespace(load=lambda role: model))
    mx = SimpleNamespace(array=np.array, arange=np.arange, repeat=np.repeat, float32=np.float32,
                         logsumexp=np.logaddexp.reduce)
    monkeypatch.setitem(sys.modules, 'mlx', SimpleNamespace(core=mx))
    monkeypatch.setitem(sys.modules, 'mlx.core', mx)
    original = importlib.metadata.version
    monkeypatch.setattr(importlib.metadata, 'version', lambda name: version if name == 'mlx-audio' else original(name))
    return backend, model


@pytest.mark.parametrize('choice', ['cohere-nano', 'cohere-2'])
@pytest.mark.parametrize('width', [1, 2, 4, 8])
def test_best_path_is_replayed_with_word_times_in_each_window(monkeypatch, choice, width):
    settings = {'asr.model': choice}
    if width != 4:  # use the actual default for the adopted width
        settings['asr.beam_size'] = width
    backend, model = fake(monkeypatch, settings=settings, seconds=40)
    result = backend.transcribe('fake.wav', 'ko')
    assert [c[2] for c in model.calls] == ([[1]] if width == 1 else [[2, 3]]) * 2
    assert max(model.batches) == width
    assert model.decode == Port.decode.__get__(model)
    assert not result.get('review_reasons') and not result['dropped']
    assert result['words'] == [{'text': text, 'start': offset + i * .1, 'end': offset + (i + 1) * .1}
                               for offset in (0, 35) for i, text in enumerate(['one'] if width == 1 else ['two', 'three'])]


@pytest.mark.parametrize('mode', ['repeat', 'alignment'])
def test_short_retries_and_unaligned_fallback_keep_the_beam(monkeypatch, mode):
    backend, model = fake(monkeypatch, mode=mode, seconds=24)
    result = backend.transcribe('fake.wav', 'ko')
    retry = [(12, True, [2, 3])]
    if mode == 'alignment':
        retry.append((12, False, [2, 3]))
    assert model.calls == [(24, True, [2, 3])] + retry * 2
    assert model.decode == Port.decode.__get__(model)
    assert not result['dropped'] and not result.get('review_reasons')
    assert result['words'][-1]['end'] == (24 if mode == 'alignment' else 12.2)


def test_beam_budget_still_drops_an_unfinished_segment(monkeypatch):
    backend, model = fake(monkeypatch, mode='budget')
    result = backend.transcribe('fake.wav', 'ko')
    assert max(model.batches) == 4 and len(model.calls[0][2]) == mlx.token_limit(2)
    assert result['words'] == [] and [r['why'] for r in result['dropped']] == ['token_cap']


@pytest.mark.parametrize('mode,version', [('locked', '0.6.10'), ('cache', '0.6.10'), ('', '0.6.12')])
def test_incompatible_hook_keeps_greedy_words_and_review_in_the_artifact(monkeypatch, tmp_path, capsys, mode, version):
    backend, model = fake(monkeypatch, mode=mode, version=version)
    monkeypatch.setattr(backend, 'available', lambda: Availability(True, 'test'))
    audio, language, output = (tmp_path / f for f in ('audio.wav', 'language.json', 'asr.json'))
    with wave.open(str(audio), 'wb') as wav:
        wav.setparams((1, 2, SR, 0, 'NONE', 'not compressed'))
        wav.writeframes(bytes(4 * SR))
    language.write_text('{"status":"decided","top":"ko"}')
    worker.run('transcribe', [audio, language], output, {}, backend)
    saved = json.loads(output.read_text())
    assert saved['words'] == [{'text': 'one', 'start': 0., 'end': .1}] and not saved['dropped']
    assert model.decode == Port.decode.__get__(model)
    assert saved['review_reasons'] == ['asr_beam_fallback']
    ctx = SimpleNamespace(paths={'transcribe': output}, load=lambda key: saved)
    assert note._quality_metadata(ctx)[2] == ['asr_beam_fallback']
    log = capsys.readouterr().out
    assert 'reason=beam_fallback cause=' in log and 'one' not in log


def test_cohere_second_pass_is_still_greedy(monkeypatch):
    backend, model = fake(monkeypatch, settings={'second_pass.model': 'cohere-2', 'asr.beam_size': 8})
    assert backend.second_pass('fake.wav', 'ko') == {'words': [{'text': 'one', 'start': 0., 'end': 2.}], 'dropped': []}
    assert model.calls == [(2, False, [1])]
