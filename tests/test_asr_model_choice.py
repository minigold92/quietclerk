"""`asr.model`: Nano (default), Cohere 2, or Qwen3-ASR + aligner as the first transcription.

Synthetic audio and fake models only; never touches recordings, the model cache or the network."""
import json
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from quietclerk import artifacts, config, install, models as downloads, worker
from quietclerk.backends import Availability, InvalidOutput, mlx
from quietclerk.backends.quality import has_loop, token_limit
from quietclerk.server import settings as settings_api
from quietclerk.stages import models

NANO_REVISION = 'a672c2ff33b580749bd81473b4526a1a0b021e9f'
CTC = "Not enough audio frames for the transcript's CTC labels"


# ---- the setting

def test_asr_model_default_values_and_where_it_is_read(tmp_path):
    assert config.DEFAULTS['asr.model'] == mlx.DEFAULT_ASR == 'cohere-nano'
    env = {'QC_ROOT': str(tmp_path)}
    path = tmp_path / 'settings.toml'
    assert config.load(path, env).get('asr.model') == 'cohere-nano'
    path.write_text('[asr]\nmodel = "qwen3"\n')
    assert config.load(path, env).get('asr.model') == 'qwen3'
    path.write_text('"asr.model" = "cohere-nano"\n')
    assert config.load(path, env).get('asr.model') == 'cohere-nano'


@pytest.mark.parametrize('bad', ['whisper', '', 'Qwen3', 'cohere', 1, None, True, ['qwen3']])
def test_asr_model_refuses_unknown_choices(tmp_path, bad):
    with pytest.raises(config.SettingsError) as error:
        config._validate('asr.model', bad)
    assert error.value.field == 'asr.model'
    path = tmp_path / 'settings.toml'
    settings = config.load(path, {'QC_ROOT': str(tmp_path)})
    with pytest.raises(config.SettingsError):
        settings_api.save(settings, {'asr.model': bad}, environ={'QC_ROOT': str(tmp_path)})
    assert not path.exists()


def test_asr_model_is_saved_and_the_api_schema_knows_it(tmp_path):
    import jsonschema
    from pathlib import Path
    schema = json.loads((Path(config.__file__).parent / 'server' / 'schema.json').read_text())
    validator = jsonschema.Draft202012Validator({'$ref': '#/$defs/SettingsChanges', '$defs': schema['$defs']})
    assert validator.is_valid({'asr.model': 'qwen3'}) and validator.is_valid({'asr': {'model': 'cohere-nano'}})
    assert not validator.is_valid({'asr.model': 'whisper'}) and not validator.is_valid({'asr': {'engine': 'x'}})
    env = {'QC_ROOT': str(tmp_path)}
    updated = settings_api.save(config.load(tmp_path / 'settings.toml', env), {'asr': {'model': 'qwen3'}}, environ=env)
    assert updated.get('asr.model') == 'qwen3'
    assert config.load(tmp_path / 'settings.toml', env).get('asr.model') == 'qwen3'
    assert validator.is_valid({'asr': {'model': 'cohere-2'}})
    updated = settings_api.save(updated, {'asr.model': 'cohere-2'}, environ=env)
    assert updated.get('asr.model') == config.load(updated.path, env).get('asr.model') == 'cohere-2'


def test_beam_size_is_bounded_in_settings_and_both_api_spellings(tmp_path):
    import jsonschema
    schema = json.loads((Path(config.__file__).parent / 'server' / 'schema.json').read_text())
    validator = jsonschema.Draft202012Validator({'$ref': '#/$defs/SettingsChanges', '$defs': schema['$defs']})
    env = {'QC_ROOT': str(tmp_path)}
    path = tmp_path / 'settings.toml'
    settings = config.load(path, env)
    assert settings.get('asr.beam_size') == 4
    for value in (1, 8, 4, 0, 9, True, '4', 2.5, None, {}):
        valid = type(value) is int and 1 <= value <= 8
        for changes in ({'asr.beam_size': value}, {'asr': {'beam_size': value}}):
            assert validator.is_valid(changes) == valid
            if valid:
                settings = settings_api.save(settings, changes, environ=env)
                assert config.load(path, env).get('asr.beam_size') == value
            else:
                with pytest.raises(config.SettingsError) as error:
                    settings_api.save(settings, changes, environ=env)
                assert error.value.field == 'asr.beam_size'
                assert config.load(path, env).get('asr.beam_size') == 4


# ---- which models a stage uses

def test_transcribe_models_follow_the_setting_and_other_stages_do_not():
    assert mlx.stage_models('transcribe', {}) == ('cohere_nano',)
    assert mlx.stage_models('transcribe', {'asr.model': 'cohere-nano'}) == ('cohere_nano',)
    assert mlx.stage_models('transcribe', {'asr.model': 'qwen3'}) == ('asr', 'aligner')
    assert mlx.stage_models('transcribe', {'asr.model': 'cohere-2'}) == ('cohere_2',)
    assert mlx.required_roles('cohere-2') == ('diarize', 'whisper', 'cohere_2')
    for stage in ('diarize', 'detect_language'):
        assert mlx.stage_models(stage, {'asr.model': 'qwen3'}) == mlx.stage_models(stage, {}) == mlx.STAGE_MODELS[stage]
    assert mlx.MODELS['cohere_nano'] == 'mlx-community/cohere-transcribe-2.0-nano-8bit'
    assert mlx.MODEL_REVISIONS[mlx.MODELS['cohere_nano']] == NANO_REVISION
    assert mlx.required_roles('cohere-nano', 'whisper') == ('diarize', 'whisper', 'cohere_nano')
    assert mlx.required_roles('qwen3', 'whisper') == ('diarize', 'asr', 'aligner', 'whisper')
    assert mlx.required_roles('cohere-nano') == ('diarize', 'whisper', 'cohere_nano')   # the default set: the second pass is off


def test_worker_reports_the_models_of_the_chosen_transcription(tmp_path, capsys):
    wav = tmp_path / 'audio.wav'
    import wave
    with wave.open(str(wav), 'wb') as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(16000)
        stream.writeframes(b'\0\0' * 16000)
    detection = tmp_path / 'language.json'
    detection.write_text('{"status":"decided","top":"ko"}')
    asked = []

    class Backend:
        def __init__(self, settings):
            self.settings = settings

        def available(self):
            return Availability(True, 'test')

        def transcribe(self, wav, lang):
            return {'words': [], 'dropped': []}

        def model_ids(self, roles=None):
            asked.append(roles)
            return {role: 'repo/' + role + '@' + 'a' * 40 for role in roles}

    for choice, roles in (('qwen3', ('asr', 'aligner')), ('cohere-nano', ('cohere_nano',)), ('cohere-2', ('cohere_2',))):
        settings = tmp_path / 'run-settings.json'
        settings.write_text(json.dumps({'asr.model': choice}))
        args = ['--run-settings', str(settings), '--stage', 'transcribe', '--in', str(wav), '--in', str(detection),
                '--out', str(tmp_path / 'asr.json')]
        assert worker.main(args, backend_factory=Backend) == 0
        assert asked[-1] == roles
        assert set(json.loads(capsys.readouterr().out.splitlines()[-1])['models']) == set(roles)


def test_backend_refuses_a_model_revision_that_differs_from_the_run(monkeypatch, tmp_path):
    monkeypatch.setattr(mlx, 'model_snapshot', lambda repo: (tmp_path, repo + '@' + 'b' * 40))
    backend = mlx.MLXBackend({'model_ids': {'cohere_nano': mlx.MODELS['cohere_nano'] + '@' + NANO_REVISION}})
    with pytest.raises(InvalidOutput):
        backend._model('cohere_nano')


# ---- changing the model redoes transcribe and what follows, nothing before it

def ctx_for(settings):
    return SimpleNamespace(settings={'language.mode': 'ko', **settings}, job={'language_override': None, 'duration_sec': 600}, paths={})


def keep(tmp_path, name, stage, params):
    out, part = tmp_path / name, tmp_path / (name + '.part')
    part.write_text('{}')
    artifacts.commit(out, part, stage=stage, run_id='old', inputs={}, params=params)
    return out


@pytest.mark.parametrize('before', ['qwen3', 'cohere-nano'])
def test_switching_to_cohere_2_invalidates_only_the_transcription_branch(tmp_path, monkeypatch, before):
    monkeypatch.setattr(models, '_identities',
                        lambda roles: {role: mlx.MODELS[role] + '@' + 'a' * 40 for role in roles})
    old = ctx_for({'asr.model': before, 'second_pass.model': 'whisper'})
    new = ctx_for({'asr.model': 'cohere-2', 'second_pass.model': 'whisper'})
    first = models._params('transcribe', old)
    cohere = models._params('transcribe', new)
    assert cohere['models'] == {'cohere_2': mlx.MODELS['cohere_2'] + '@' + 'a' * 40}
    assert cohere['cohere']['transcript_mode'] == 'verbatim' and cohere['cohere']['word_timestamps'] and 'alignment' not in cohere
    asr = keep(tmp_path, 'asr.json', 'transcribe', first)
    assert artifacts.reusable(asr, 'transcribe', {}, first)
    assert not artifacts.reusable(asr, 'transcribe', {}, cohere)
    for stage in ('diarize', 'detect_language', 'second_pass'):
        previous = keep(tmp_path, stage + '.json', stage, models._params(stage, old))
        assert artifacts.reusable(previous, stage, {}, models._params(stage, new))
    # a new revision of the same model is a new model, too
    monkeypatch.setattr(models, '_identities',
                        lambda roles: {role: mlx.MODELS[role] + '@' + 'c' * 40 for role in roles})
    assert not artifacts.reusable(asr, 'transcribe', {}, models._params('transcribe', old))


@pytest.mark.parametrize('choice', ['cohere-nano', 'cohere-2'])
def test_cohere_cache_ignores_the_word_list_but_not_replacements(tmp_path, monkeypatch, choice):
    monkeypatch.setattr(models, '_identities', lambda roles: {role: 'repo@' + 'a' * 40 for role in roles})
    ctx = ctx_for({'asr.model': choice})
    params = models._params('transcribe', ctx)
    assert 'vocabulary.terms' not in params
    out = keep(tmp_path, 'asr.json', 'transcribe', params)
    ctx.settings['vocabulary.terms'] = ['책마루']   # Cohere cannot take it: its text is the same
    assert artifacts.reusable(out, 'transcribe', {}, models._params('transcribe', ctx))
    whisper = ctx_for({**ctx.settings, 'second_pass.model': 'whisper'})
    assert models._params('second_pass', whisper)['vocabulary.terms'] == ['책마루']
    ctx.settings['vocabulary.replace'] = [{'from': '책마루', 'to': '책나무'}]
    assert not artifacts.reusable(out, 'transcribe', {}, models._params('transcribe', ctx))


def test_qwen3_keeps_the_cache_key_it_had_before_the_setting_existed(monkeypatch):
    monkeypatch.setattr(models, '_identities', lambda roles: {role: 'repo@' + 'a' * 40 for role in roles})
    params = models._params('transcribe', ctx_for({'asr.model': 'qwen3', 'vocabulary.terms': ['책마루']}))
    assert params == {'backend': 'mlx', 'rule_version': 3, 'models': {'asr': 'repo@' + 'a' * 40, 'aligner': 'repo@' + 'a' * 40},
                      'language': 'ko', 'vocabulary.terms': ['책마루'], 'vocabulary.replace': [], 'quality_rule_version': 1,
                      'token_budget': {'per_sec': 16, 'overhead': 32}, 'chunk_max_sec': 60.0, 'chunk_rule_version': 2,
                      'alignment': {'language': 'Korean'}}


@pytest.mark.parametrize('choice,second', [('cohere-nano', 'cohere-2'), ('cohere-2', 'whisper'), ('qwen3', 'off')])
def test_beam_and_cut_rule_only_invalidate_cohere_first_pass(tmp_path, monkeypatch, choice, second):
    monkeypatch.setattr(models, '_identities', lambda roles: {role: 'repo@rev' for role in roles})
    before = ctx_for({'asr.model': choice, 'second_pass.model': second})
    after = ctx_for({**before.settings, 'asr.beam_size': 1})
    for name in ('diarize', 'detect_language', 'transcribe', 'second_pass'):
        params = models._params(name, before)
        cached = keep(tmp_path, name + '.json', name, params)
        if name == 'transcribe' and choice != 'qwen3':
            assert not artifacts.reusable(cached, name, {}, models._params(name, after))
            assert not artifacts.reusable(cached, name, {}, {**params, 'chunk_rule_version': 2})
            assert artifacts.reusable(cached, name, {}, artifacts.ANY_PARAMS)
        else:
            assert artifacts.reusable(cached, name, {}, models._params(name, after))


def test_the_stage_copies_worker_notes_to_the_log_without_text(tmp_path, monkeypatch, caplog):
    out = tmp_path / 'asr.json.part'

    def complete(*args, **kwargs):
        out.write_text('{}')
        return SimpleNamespace(stdout='{"type":"result","models":{"cohere_nano":"m@rev"}}\n',
                               stderr='noise\nQC_ASR_NOTE reason=align_failed chunk=3 fallback=segment_rows\n'
                                      'QC_ASR_NOTE reason=beam_fallback cause=version\n')
    monkeypatch.setattr(models.procs, 'run', complete)
    ctx = SimpleNamespace(checkpoint=lambda: None, record=lambda *a, **kw: None, work=tmp_path, settings={},
                          stage_params={'models': {'cohere_nano': 'm@rev'}, 'cohere': {'beam_size': 4}}, current_stage='transcribe',
                          job={'language_override': None, 'duration_sec': 1, 'job_id': 'job-7'},
                          paths={'convert': tmp_path / 'audio.wav', 'language': tmp_path / 'language.json'})
    with caplog.at_level('WARNING', logger='quietclerk'):
        models._model('transcribe')(ctx, out)
    assert [r.getMessage() for r in caplog.records] == [
        'transcribe job job-7 reason=align_failed chunk=3 fallback=segment_rows',
        'transcribe job job-7 reason=beam_fallback cause=version']
    # A degraded artifact may be kept by "Re-summarize only", but never as a normal beam result.
    cached = keep(tmp_path, 'asr.json', 'transcribe', ctx.stage_params)
    assert not artifacts.reusable(cached, 'transcribe', {}, {'models': {'cohere_nano': 'm@rev'}, 'cohere': {'beam_size': 4}})
    assert artifacts.reusable(cached, 'transcribe', {}, artifacts.ANY_PARAMS)


# ---- Cohere transcription

SR = 16000


def fake_cohere(monkeypatch, generate, seconds=10, settings=None, silent=lambda a, b: False):
    backend = mlx.MLXBackend({'asr.beam_size': 1, **(settings or {})})  # this fake only implements generate
    loaded, calls = [], []
    monkeypatch.setattr(mlx, 'read_audio', lambda wav: (np.full(round(seconds * SR), .1, dtype=np.float32), SR))
    monkeypatch.setattr(backend, '_model', lambda role: role)
    monkeypatch.setattr(backend, '_silence_check', lambda *args: silent)

    def one(piece, **options):
        calls.append({'seconds': len(piece) / SR, **options})
        return generate(len(piece) / SR, options)
    monkeypatch.setitem(sys.modules, 'mlx_audio.stt', SimpleNamespace(
        load=lambda role: loaded.append(role) or SimpleNamespace(generate=one)))
    return backend, calls, loaded


def sequence(*texts):
    """Different text on every call: the same sentence three times in a row is itself a repetition loop."""
    queue = iter(texts)
    return lambda: next(queue)


def result(seconds, text, *, aligned=True, tokens=10):
    words = text.split()
    segment = {'start': 0.0, 'end': seconds, 'text': text}
    if aligned:
        step = seconds / max(1, len(words))
        segment['words'] = [{'word': w, 'text': w, 'start': round(i * step, 3), 'end': round((i + 1) * step, 3)}
                            for i, w in enumerate(words)]
    return SimpleNamespace(segments=[segment], generation_tokens=tokens)


@pytest.mark.parametrize('lang', ['ko', 'en'])
@pytest.mark.parametrize('choice, role', [('cohere-nano', 'cohere_nano'), ('cohere-2', 'cohere_2')])
def test_cohere_decodes_each_quiet_chunk_with_the_fixed_options(monkeypatch, lang, choice, role):
    said = sequence('회의를 시작합니다', '안건을 설명합니다', '결정을 정리합니다')
    backend, calls, loaded = fake_cohere(
        monkeypatch, lambda seconds, options: result(seconds, said()), seconds=130,
        settings={'asr.model': choice, 'vocabulary.terms': ['책마루', '피그마']})
    out = backend.transcribe('fake.wav', lang)
    assert loaded == [role]
    assert [round(c['seconds'], 2) for c in calls] == [48.05, 48.05, 33.9]  # earliest frame on ties
    for call in calls:
        assert call['language'] == lang and call['transcript_mode'] == 'verbatim' and call['word_timestamps'] is True
        assert call['max_tokens'] == token_limit(min(35, call['seconds']))   # per 35 s window
        assert 'hotwords' not in call and 'initial_prompt' not in call   # a word list cannot be given to Cohere
    assert out['dropped'] == []
    assert [w['text'] for w in out['words']] == ['회의를', '시작합니다', '안건을', '설명합니다', '결정을', '정리합니다']
    starts = [w['start'] for w in out['words']]
    assert starts == sorted(starts) and starts[2] == pytest.approx(48.05) and starts[4] == pytest.approx(96.1)


def test_qwen3_choice_loads_the_qwen_models_not_cohere(monkeypatch):
    backend = mlx.MLXBackend({'asr.model': 'qwen3'})
    loaded = []
    monkeypatch.setattr(mlx, 'read_audio', lambda wav: ([.1] * SR, SR))
    monkeypatch.setattr(backend, '_model', lambda role: role)
    monkeypatch.setattr(backend, '_silence_check', lambda *args: lambda a, b: False)
    monkeypatch.setitem(sys.modules, 'numpy', SimpleNamespace(ascontiguousarray=lambda v: v))
    asr = SimpleNamespace(generate=lambda chunk, **o: SimpleNamespace(
        segments=[{'start': 0, 'end': 1, 'text': '네'}], generation_tokens=1))
    aligner = SimpleNamespace(generate=lambda **kw: [SimpleNamespace(start_time=0, end_time=1, text='네')])
    monkeypatch.setitem(sys.modules, 'mlx_audio.stt', SimpleNamespace(
        load=lambda role: loaded.append(role) or (asr if role == 'asr' else aligner)))
    assert backend.transcribe('fake.wav', 'ko')['words'] == [{'start': 0.0, 'end': 1.0, 'text': '네'}]
    assert loaded == ['asr', 'aligner']


def test_cohere_rejects_an_unsupported_language(monkeypatch):
    backend, calls, _ = fake_cohere(monkeypatch, lambda s, o: result(s, 'x'))
    with pytest.raises(InvalidOutput):
        backend.transcribe('fake.wav', 'ja')
    assert calls == []


@pytest.mark.parametrize('choice, role', [('cohere-nano', 'cohere_nano'), ('cohere-2', 'cohere_2')])
def test_cohere_loop_is_retried_once_on_15_second_pieces(monkeypatch, capsys, choice, role):
    said = sequence('첫째 구간입니다', '둘째 구간입니다', '셋째 구간입니다')
    backend, calls, loaded = fake_cohere(
        monkeypatch, lambda seconds, options: result(seconds, '반복 문장입니다 ' * 4 if seconds > 15 else said()),
        seconds=40, settings={'asr.model': choice})
    out = backend.transcribe('fake.wav', 'ko')
    assert loaded == [role]
    assert [round(c['seconds'], 1) for c in calls] == [40.0, 13.3, 13.3, 13.3]   # one retry, balanced pieces under 15 s
    assert [w['text'] for w in out['words']] == ['첫째', '구간입니다', '둘째', '구간입니다', '셋째', '구간입니다']
    assert out['dropped'] == []
    assert [w['start'] for w in out['words']][2] == pytest.approx(40 / 3, abs=1e-3)   # pieces keep their place in the recording
    notes = capsys.readouterr().out
    assert 'QC_ASR_NOTE reason=repetition chunk=0 retry=subchunks' in notes and '반복' not in notes


def test_cohere_loop_that_survives_the_retry_is_moved_to_dropped(monkeypatch):
    backend, calls, _ = fake_cohere(monkeypatch, lambda seconds, options: result(seconds, '반복 문장입니다 ' * 4), seconds=40)
    out = backend.transcribe('fake.wav', 'ko')
    assert len(calls) == 4   # never a second retry
    assert out['dropped'] and {row['why'] for row in out['dropped']} == {'repetition'}
    assert not has_loop(out['words']) and [w['text'] for w in out['words']][:2] == ['반복', '문장입니다']


def test_cohere_short_chunk_loop_is_dropped_without_a_pointless_retry(monkeypatch):
    backend, calls, _ = fake_cohere(monkeypatch, lambda seconds, options: result(seconds, '반복 문장입니다 ' * 4), seconds=10)
    out = backend.transcribe('fake.wav', 'ko')
    assert len(calls) == 1   # 10 s is already under the 15 s piece size
    assert out['dropped'][0]['why'] == 'repetition' and out['words'][0]['text'] == '반복'


def test_cohere_alignment_error_retries_on_pieces_and_keeps_the_text(monkeypatch, capsys):
    said = sequence('첫째 문장', '둘째 문장', '셋째 문장')

    def generate(seconds, options):
        if options['word_timestamps'] and seconds > 15:
            raise ValueError(CTC)
        return result(seconds, said())
    backend, calls, _ = fake_cohere(monkeypatch, generate, seconds=40)
    out = backend.transcribe('fake.wav', 'ko')
    assert [(round(c['seconds'], 1), c['word_timestamps']) for c in calls] == [(40.0, True)] + [(13.3, True)] * 3
    assert [w['text'] for w in out['words']] == ['첫째', '문장', '둘째', '문장', '셋째', '문장'] and out['dropped'] == []
    assert out['words'][2]['start'] == pytest.approx(40 / 3, abs=1e-3)
    assert 'reason=align_failed chunk=0 retry=subchunks' in capsys.readouterr().out


@pytest.mark.parametrize('choice, role', [('cohere-nano', 'cohere_nano'), ('cohere-2', 'cohere_2')])
def test_cohere_piece_that_cannot_be_aligned_stays_as_a_segment_row(monkeypatch, capsys, choice, role):
    said = sequence('정렬 못 하는 첫 문장', '정렬 못 하는 둘째 문장', '정렬 못 하는 셋째 문장')

    def generate(seconds, options):
        if options['word_timestamps']:
            raise ValueError(CTC)
        return result(seconds, said(), aligned=False)
    backend, _, loaded = fake_cohere(monkeypatch, generate, seconds=40, settings={'asr.model': choice})
    out = backend.transcribe('fake.wav', 'ko')
    assert loaded == [role]
    third = 40 / 3
    assert out['dropped'] == []
    assert out['words'] == [{'start': pytest.approx(i * third, abs=1e-3), 'end': pytest.approx((i + 1) * third, abs=1e-3), 'text': text}
                            for i, text in enumerate(['정렬 못 하는 첫 문장', '정렬 못 하는 둘째 문장', '정렬 못 하는 셋째 문장'])]   # one row per piece, at the segment's own times
    logged = capsys.readouterr().out
    assert logged.count('reason=align_failed') == 4 and 'fallback=segment_rows' in logged
    assert '정렬' not in logged   # reason codes and positions, never recording text


def test_cohere_short_chunk_alignment_error_goes_straight_to_the_segment_row(monkeypatch):
    def generate(seconds, options):
        if options['word_timestamps']:
            raise ValueError(CTC)
        return result(seconds, '짧은 문장', aligned=False)
    backend, calls, _ = fake_cohere(monkeypatch, generate, seconds=10)
    assert backend.transcribe('fake.wav', 'ko')['words'] == [{'start': 0.0, 'end': 10.0, 'text': '짧은 문장'}]
    assert [c['word_timestamps'] for c in calls] == [True, False]


def test_cohere_other_value_errors_are_not_swallowed(monkeypatch):
    def generate(seconds, options):
        raise ValueError('This checkpoint does not contain word timestamp heads')
    backend, calls, _ = fake_cohere(monkeypatch, generate)
    with pytest.raises(ValueError, match='word timestamp heads'):
        backend.transcribe('fake.wav', 'ko')
    assert len(calls) == 1


def test_cohere_segment_with_text_but_no_words_is_kept_at_segment_time(monkeypatch):
    backend, _, _ = fake_cohere(monkeypatch, lambda seconds, options: SimpleNamespace(
        segments=[{'start': 0.0, 'end': seconds, 'text': '1.5', 'words': []}], generation_tokens=3))
    assert backend.transcribe('fake.wav', 'ko')['words'] == [{'start': 0.0, 'end': 10.0, 'text': '1.5'}]


def test_cohere_token_cap_moves_the_last_segment_to_dropped(monkeypatch):
    def generate(seconds, options):
        return SimpleNamespace(segments=[
            {'start': 0.0, 'end': 4.0, 'text': '온전한 문장', 'words': [{'word': '온전한', 'start': 0.0, 'end': 2.0},
                                                                    {'word': '문장', 'start': 2.0, 'end': 4.0}]},
            {'start': 4.0, 'end': 10.0, 'text': '끊긴 문장', 'words': [{'word': '끊긴', 'start': 4.0, 'end': 7.0},
                                                                   {'word': '문장', 'start': 7.0, 'end': 10.0}]}],
            generation_tokens=options['max_tokens'])
    backend, calls, _ = fake_cohere(monkeypatch, generate)
    out = backend.transcribe('fake.wav', 'ko')
    assert [w['text'] for w in out['words']] == ['온전한', '문장']
    assert out['dropped'] == [{'start': 4.0, 'end': 10.0, 'text': '끊긴 문장', 'why': 'token_cap'}]
    assert len(calls) == 1


def test_cohere_silence_phrase_is_dropped_by_word_times(monkeypatch):
    backend, _, _ = fake_cohere(monkeypatch, lambda seconds, options: result(seconds, '실제 발화 Thanks for watching'),
                                silent=lambda a, b: a >= 4)
    out = backend.transcribe('fake.wav', 'ko')
    assert [w['text'] for w in out['words']] == ['실제', '발화']
    assert [(row['why'], row['text']) for row in out['dropped']] == [('silence_phrase', 'Thanks for watching')]


# ---- what is downloaded

@pytest.fixture
def hub(tmp_path, monkeypatch):
    """Offline hub: every pinned repo is 100 + 2 bytes and starts uncached."""
    cached, fetched = {}, []
    state = SimpleNamespace(free=10_000_000_000, offline=False)

    def info(repo, *, revision, files_metadata):
        if state.offline:
            raise OSError('offline')
        assert revision == mlx.MODEL_REVISIONS[repo]
        return SimpleNamespace(siblings=[SimpleNamespace(rfilename='weights.bin', size=100),
                                         SimpleNamespace(rfilename='config.json', size=2)])

    def lookup(repo, name, *, revision):
        return cached.get((repo, name))

    def download(repo, *, revision, **kwargs):
        fetched.append(repo)
        return str(tmp_path / revision)
    monkeypatch.setitem(sys.modules, 'huggingface_hub', SimpleNamespace(
        HfApi=lambda: SimpleNamespace(model_info=info), try_to_load_from_cache=lookup, snapshot_download=download))
    monkeypatch.setitem(sys.modules, 'huggingface_hub.constants', SimpleNamespace(HF_HUB_CACHE=str(tmp_path)))
    monkeypatch.setattr(downloads.shutil, 'disk_usage', lambda path: SimpleNamespace(free=state.free))
    return SimpleNamespace(fetched=fetched, state=state)


def test_download_size_counts_only_the_chosen_transcription_models(hub):
    assert set(downloads.download_sizes('cohere-nano', 'whisper')) == {
        mlx.MODELS['diarize'], mlx.MODELS['whisper'], mlx.MODELS['cohere_nano']}
    assert set(downloads.download_sizes('qwen3', 'whisper')) == {
        mlx.MODELS['diarize'], mlx.MODELS['whisper'], mlx.MODELS['asr'], mlx.MODELS['aligner']}
    assert sum(downloads.download_sizes('cohere-nano', 'whisper').values()) == 3 * 102
    assert sum(downloads.download_sizes('qwen3', 'whisper').values()) == 4 * 102


def test_prefetch_fetches_the_chosen_models_and_says_how_many(hub, capsys):
    downloads.prefetch(app_progress=True, asr_model='cohere-nano', second_pass='whisper')
    assert hub.fetched == [mlx.MODELS['diarize'], mlx.MODELS['whisper'], mlx.MODELS['cohere_nano']]
    assert '3/3' in capsys.readouterr().out
    hub.fetched.clear()
    downloads.prefetch(asr_model='qwen3', second_pass='whisper')
    assert hub.fetched == [mlx.MODELS[r] for r in ('diarize', 'asr', 'aligner', 'whisper')]


def test_prefetch_follows_settings_toml_and_defaults_to_nano(hub, tmp_path, monkeypatch):
    settings = tmp_path / 'settings.toml'
    monkeypatch.setenv('QC_SETTINGS', str(settings))
    assert downloads.configured_asr_model() == 'cohere-nano'   # no file
    settings.write_text('[asr]\nmodel = "qwen3"\n')
    assert downloads.configured_asr_model() == 'qwen3'
    downloads.prefetch()
    assert mlx.MODELS['asr'] in hub.fetched and mlx.MODELS['cohere_nano'] not in hub.fetched
    assert mlx.MODELS['cohere_2'] not in hub.fetched   # the second pass is off unless its own setting says otherwise
    settings.write_text('"asr.model" = "nonsense"\n')
    assert downloads.configured_asr_model() == 'cohere-nano'
    settings.write_text('this is not toml')
    assert downloads.configured_asr_model() == 'cohere-nano'
    assert downloads.selected_repos() == [mlx.MODELS[r] for r in ('diarize', 'whisper', 'cohere_nano')]


def test_unreadable_hub_metadata_reserves_the_size_of_the_chosen_set(hub, capsys):
    hub.state.offline = True
    hub.state.free = downloads.full_model_bytes('cohere-nano', 'whisper') + downloads.WORKING_BYTES - 1
    with pytest.raises(OSError, match='requires 4.45 GB'):
        downloads.prefetch(asr_model='cohere-nano', second_pass='whisper')
    assert '전체 크기 2.45 GB' in capsys.readouterr().err and hub.fetched == []
    with pytest.raises(OSError, match='requires 7.65 GB'):
        downloads.prefetch(asr_model='qwen3', second_pass='whisper')
    assert '전체 크기 5.65 GB' in capsys.readouterr().err


def test_prefetch_command_line_takes_the_model(monkeypatch):
    asked = []
    monkeypatch.setattr(downloads, 'prefetch', lambda **kw: asked.append(kw))
    monkeypatch.setattr(sys, 'argv', ['models', 'prefetch', '--asr', 'cohere-2'])
    downloads.main()
    monkeypatch.setattr(sys, 'argv', ['models', 'prefetch'])
    downloads.main()
    assert asked == [{'app_progress': False, 'asr_model': 'cohere-2', 'second_pass': None},
                     {'app_progress': False, 'asr_model': None, 'second_pass': None}]


def test_installer_hands_its_settings_file_to_the_model_check(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(install.subprocess, 'run', lambda argv, **kw: calls.append((argv, kw)) or SimpleNamespace(stdout=''))
    install.MacAdapter().check_models(tmp_path / 'venv', tmp_path, tmp_path / 'rec' / 'settings.toml')
    assert [argv[3:5] for argv, _ in calls][0] == ['quietclerk.models', 'prefetch']
    assert all(kw['env']['QC_SETTINGS'] == str(tmp_path / 'rec' / 'settings.toml') for _, kw in calls)
    assert 'selected_repos' in calls[1][0][-1]   # verifies the chosen set, not every pinned model


def app_adapter(tmp_path, monkeypatch, *, download, verify_fails):
    from quietclerk import app_install
    adapter = app_install.AppAdapter.__new__(app_install.AppAdapter)   # no bundle to unpack for a model check
    adapter.download_models = download
    ran = []

    def command(argv, **kwargs):
        ran.append('prefetch' if 'prefetch' in argv else 'verify')
        if ran[-1] == 'verify' and verify_fails.pop(0):
            raise install.InstallError('missing')
    monkeypatch.setattr(adapter, 'command', command)
    return adapter, ran


def test_app_update_fetches_a_model_the_new_version_needs_but_not_ones_it_has(tmp_path, monkeypatch):
    adapter, ran = app_adapter(tmp_path, monkeypatch, download=False, verify_fails=[False])
    adapter.check_models(tmp_path, tmp_path)
    assert ran == ['verify']   # everything is there: no download on an update
    adapter, ran = app_adapter(tmp_path, monkeypatch, download=False, verify_fails=[True, False])
    adapter.check_models(tmp_path, tmp_path)
    assert ran == ['verify', 'prefetch', 'verify']   # Cohere Nano is missing on a Mac installed before it
    adapter, ran = app_adapter(tmp_path, monkeypatch, download=False, verify_fails=[True, True])
    with pytest.raises(install.InstallError):
        adapter.check_models(tmp_path, tmp_path)


def test_first_install_downloads_then_verifies_once(tmp_path, monkeypatch):
    adapter, ran = app_adapter(tmp_path, monkeypatch, download=True, verify_fails=[True])
    with pytest.raises(install.InstallError):
        adapter.check_models(tmp_path, tmp_path)
    assert ran == ['prefetch', 'verify']


# ---- the settings screen (real front-end modules in node against a fake DOM, assumed engine answers)

from pathlib import Path   # noqa: E402

from test_server_screens import UPDATE_UI_HARNESS, needs_node, run_ui, word_settings   # noqa: E402

ASR_TEXT = {
    'ko': {'nav': '받아쓰기 모델', 'section': '받아쓰기 모델', 'help': '녹음을 글자로 옮기는 첫 단계', 'apply': '다음 녹음부터 적용',
           'options': ['Cohere Nano (빠름)', 'Cohere 2 (정확도 우선)', 'Qwen3 (이전 방식)'],
           'one_line': '두 Cohere 모델은 단어장을 받지 못해요',
           'conflict': 'Cohere 2를 첫 받아쓰기에 쓰면 2차 받아쓰기는 끄거나 Whisper를 골라 주세요.'},
    'en': {'nav': 'Model', 'section': 'Transcription model', 'help': 'The first step, from speech to text', 'apply': 'Applies from the next recording',
           'options': ['Cohere Nano (fast)', 'Cohere 2 (accuracy first)', 'Qwen3 (earlier)'],
           'one_line': 'Neither Cohere model takes a word list',
           'conflict': 'If Cohere 2 is your first transcription model, turn off the second pass or choose Whisper.'},
}


@pytest.fixture(scope='module')
def asr_harness(tmp_path_factory):
    marker = 'const out = await scenarios[scenario](params);'
    assert UPDATE_UI_HARNESS.count(marker) == 1
    path = tmp_path_factory.mktemp('asr-ui') / 'harness.mjs'
    scenarios = Path(__file__).with_name('ui_asr_scenarios.js').read_text(encoding='utf-8')
    path.write_text(UPDATE_UI_HARNESS.replace(marker, scenarios + '\n' + marker), encoding='utf-8')
    return path


@needs_node
@pytest.mark.parametrize('lang', ['ko', 'en'])
def test_advanced_beam_size_refuses_bad_values_and_saves_an_integer(asr_harness, lang):
    seen = run_ui(asr_harness, 'beamSize', lang=lang, settings=word_settings(lang))
    assert seen['initial'] == '4' and ('빔 크기' if lang == 'ko' else 'beam size') in seen['label']
    assert ('1~8' if lang == 'ko' else '1–8') in seen['error']
    assert seen['saved'] == [{'asr.beam_size': 1}]


@needs_node
@pytest.mark.parametrize('lang', ['ko', 'en'])
def test_settings_screen_offers_cohere_2_and_explains_the_duplicate_pass_error(asr_harness, lang):
    t = ASR_TEXT[lang]
    seen = run_ui(asr_harness, 'asrModel', lang=lang, settings=word_settings(lang))
    assert t['nav'] in seen['nav'] and seen['section'] == t['section'] and seen['label'] == t['section'] and seen['help'] == t['help']
    assert t['apply'] in seen['tags'] and 'asr.model' not in seen['tags']
    assert t['one_line'] in seen['explain']   # the word-list difference is on the screen, in the display language
    assert [(r['value'], r['label']) for r in seen['initial']] == list(zip(['cohere-nano', 'cohere-2', 'qwen3'], t['options']))
    assert [r['checked'] for r in seen['initial']] == [True, False, False]
    assert seen['chosen']['bar'] != seen['bar']
    assert seen['saved']['bodies'] == [{'asr.model': 'cohere-2'}] and seen['saved']['saveOff']
    assert seen['refused']['saves'] == 2 and t['conflict'] in seen['refused']['field']
