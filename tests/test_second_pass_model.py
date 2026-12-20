"""`second_pass.model`: off (default), Cohere Transcribe 2 (2B) or whisper-large-v3-turbo as the second transcription.

Synthetic audio and fake models only; never touches recordings, the model cache or the network."""
import json
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import jsonschema
import pytest

from quietclerk import artifacts, config, models as downloads, postprocess, worker
from quietclerk.backends import Availability, InvalidOutput, mlx
from quietclerk.backends.quality import has_loop, token_limit
from quietclerk.server import settings as settings_api
from quietclerk.stages import models
from quietclerk.transcript import artifact_rows, window_text
from test_asr_model_choice import CTC, SR, asr_harness, ctx_for, fake_cohere as _fake_cohere, hub, keep, result, sequence   # noqa: F401
from test_server_screens import needs_node, run_ui, word_settings

COHERE_2_REVISION = '062c60e1cbad7fdb2591235b569fb8ba6b709f8b'


def fake_cohere(monkeypatch, generate, seconds=10, settings=None, silent=lambda a, b: False):
    """The decoding tests drive a Cohere 2 second pass, which is a choice: off is the default."""
    return _fake_cohere(monkeypatch, generate, seconds, {'second_pass.model': 'cohere-2', **(settings or {})}, silent)


# ---- the setting

def test_second_pass_model_default_values_and_where_it_is_read(tmp_path):
    assert config.DEFAULTS['second_pass.model'] == mlx.DEFAULT_SECOND_PASS == 'off'
    assert config.SECOND_PASS_MODELS == tuple(mlx.SECOND_PASS_ROLES) == ('off', 'cohere-2', 'whisper')
    env = {'QC_ROOT': str(tmp_path)}
    path = tmp_path / 'settings.toml'
    assert config.load(path, env).get('second_pass.model') == 'off'   # an installation without the key has it off
    path.write_text('[asr]\nmodel = "qwen3"\n')
    assert config.load(path, env).get('second_pass.model') == 'off'
    path.write_text('[second_pass]\nmodel = "off"\n')
    assert config.load(path, env).get('second_pass.model') == 'off'
    path.write_text('[second_pass]\nmodel = "whisper"\n')
    assert config.load(path, env).get('second_pass.model') == 'whisper'
    path.write_text('"second_pass.model" = "cohere-2"\n')
    assert config.load(path, env).get('second_pass.model') == 'cohere-2'


@pytest.mark.parametrize('bad', ['cohere-nano', 'qwen3', '', 'Whisper', 'Off', 'none', 'cohere', 0, 1, None, True, False, ['off']])
def test_second_pass_model_refuses_anything_but_the_three_choices(tmp_path, bad):
    with pytest.raises(config.SettingsError) as error:
        config._validate('second_pass.model', bad)
    assert error.value.field == 'second_pass.model'
    path = tmp_path / 'settings.toml'
    settings = config.load(path, {'QC_ROOT': str(tmp_path)})
    with pytest.raises(config.SettingsError):
        settings_api.save(settings, {'second_pass.model': bad}, environ={'QC_ROOT': str(tmp_path)})
    assert not path.exists()


def test_second_pass_model_is_saved_and_the_api_schema_knows_it(tmp_path):
    schema = json.loads((Path(config.__file__).parent / 'server' / 'schema.json').read_text())
    validator = jsonschema.Draft202012Validator({'$ref': '#/$defs/SettingsChanges', '$defs': schema['$defs']})
    assert validator.is_valid({'second_pass.model': 'whisper'}) and validator.is_valid({'second_pass': {'model': 'cohere-2'}})
    assert validator.is_valid({'second_pass.model': 'off'}) and validator.is_valid({'second_pass': {'model': 'off'}})
    assert not validator.is_valid({'second_pass.model': 'qwen3'}) and not validator.is_valid({'second_pass': {'engine': 'x'}})
    env = {'QC_ROOT': str(tmp_path)}
    updated = settings_api.save(config.load(tmp_path / 'settings.toml', env), {'second_pass': {'model': 'whisper'}}, environ=env)
    assert updated.get('second_pass.model') == 'whisper'
    assert config.load(tmp_path / 'settings.toml', env).get('second_pass.model') == 'whisper'


# ---- which models a stage uses

def test_second_pass_models_follow_the_setting_and_language_detection_keeps_whisper():
    assert mlx.MODELS['cohere_2'] == 'mlx-community/cohere-transcribe-2.0-8bit'
    assert mlx.MODEL_REVISIONS[mlx.MODELS['cohere_2']] == COHERE_2_REVISION
    assert mlx.stage_models('second_pass', {}) == ()   # off: no model at all
    assert mlx.stage_models('second_pass', {'second_pass.model': 'off'}) == ()
    assert mlx.stage_models('second_pass', {'second_pass.model': 'cohere-2'}) == ('cohere_2',)
    assert mlx.stage_models('second_pass', {'second_pass.model': 'whisper'}) == ('whisper',)
    for settings in ({}, {'second_pass.model': 'whisper'}, {'second_pass.model': 'cohere-2', 'asr.model': 'qwen3'}):
        assert mlx.stage_models('detect_language', settings) == ('whisper',)
        assert mlx.stage_models('diarize', settings) == ('diarize',)
    # the first transcription does not follow the second pass's setting
    assert mlx.stage_models('transcribe', {'second_pass.model': 'whisper'}) == ('cohere_nano',)
    assert mlx.required_roles('cohere-nano', 'off') == mlx.required_roles('cohere-nano') == ('diarize', 'whisper', 'cohere_nano')
    assert mlx.required_roles('qwen3', 'off') == ('diarize', 'asr', 'aligner', 'whisper')
    assert mlx.required_roles('cohere-nano', 'cohere-2') == ('diarize', 'whisper', 'cohere_nano', 'cohere_2')
    assert mlx.required_roles('qwen3', 'cohere-2') == ('diarize', 'asr', 'aligner', 'whisper', 'cohere_2')
    assert mlx.required_roles('qwen3', 'whisper') == ('diarize', 'asr', 'aligner', 'whisper')


def test_worker_reports_the_models_of_the_chosen_second_pass(tmp_path, capsys):
    wav = tmp_path / 'audio.wav'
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

        def second_pass(self, wav, lang):
            return {'words': [], 'dropped': []}

        def model_ids(self, roles=None):
            asked.append(roles)
            return {role: 'repo/' + role + '@' + 'a' * 40 for role in roles}

    for choice, roles in (('whisper', ('whisper',)), ('cohere-2', ('cohere_2',))):
        settings = tmp_path / 'run-settings.json'
        settings.write_text(json.dumps({'second_pass.model': choice}))
        args = ['--run-settings', str(settings), '--stage', 'second_pass', '--in', str(wav), '--in', str(detection),
                '--out', str(tmp_path / 'alt.json')]
        assert worker.main(args, backend_factory=Backend) == 0
        assert asked[-1] == roles
        assert set(json.loads(capsys.readouterr().out.splitlines()[-1])['models']) == set(roles)


# ---- changing the model redoes the second pass and what follows, nothing before it

def test_changing_the_second_pass_model_redoes_only_the_second_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(models, '_identities',
                        lambda roles: {role: mlx.MODELS[role] + '@' + 'a' * 40 for role in roles})
    cohere, whisper = ctx_for({'second_pass.model': 'cohere-2'}), ctx_for({'second_pass.model': 'whisper'})
    first, old = models._params('second_pass', cohere), models._params('second_pass', whisper)
    assert first['models'] == {'cohere_2': mlx.MODELS['cohere_2'] + '@' + 'a' * 40}
    assert old['models'] == {'whisper': mlx.MODELS['whisper'] + '@' + 'a' * 40}
    alt = keep(tmp_path, 'alt.json', 'second_pass', first)
    assert artifacts.reusable(alt, 'second_pass', {}, first)
    assert not artifacts.reusable(alt, 'second_pass', {}, old)
    asr = keep(tmp_path, 'asr.json', 'transcribe', models._params('transcribe', cohere))
    for stage in ('diarize', 'detect_language', 'transcribe'):
        assert models._params(stage, cohere) == models._params(stage, whisper)
    assert artifacts.reusable(asr, 'transcribe', {}, models._params('transcribe', whisper))
    # a new revision of the same model is a new model, too
    monkeypatch.setattr(models, '_identities',
                        lambda roles: {role: mlx.MODELS[role] + '@' + 'c' * 40 for role in roles})
    assert not artifacts.reusable(alt, 'second_pass', {}, models._params('second_pass', cohere))


def test_cohere_second_pass_cache_key_ignores_the_word_list_and_follows_replacements_and_rules(tmp_path, monkeypatch):
    monkeypatch.setattr(models, '_identities', lambda roles: {role: 'repo@' + 'a' * 40 for role in roles})
    ctx = ctx_for({'second_pass.model': 'cohere-2'})
    params = models._params('second_pass', ctx)
    assert 'vocabulary.terms' not in params   # Cohere takes no word list; its text does not change with the terms
    assert params['cohere'] == {'language': 'ko', 'transcript_mode': 'verbatim', 'word_timestamps': False,
                                'rows': 'segment', 'retry_chunk_sec': 15, 'rule_version': models.COHERE_SECOND_PASS_RULE_VERSION}
    assert params['chunk_max_sec'] == 30.0
    out = keep(tmp_path, 'alt.json', 'second_pass', params)
    ctx.settings['vocabulary.terms'] = ['책마루']
    assert artifacts.reusable(out, 'second_pass', {}, models._params('second_pass', ctx))
    ctx.settings['vocabulary.replace'] = [{'from': '책마루', 'to': '책나무'}]
    assert not artifacts.reusable(out, 'second_pass', {}, models._params('second_pass', ctx))


def test_whisper_second_pass_keeps_the_cache_key_it_had_before_the_setting_existed(monkeypatch):
    monkeypatch.setattr(models, '_identities', lambda roles: {role: 'repo@' + 'a' * 40 for role in roles})
    params = models._params('second_pass', ctx_for({'second_pass.model': 'whisper', 'vocabulary.terms': ['책마루']}))
    assert params == {'backend': 'mlx', 'rule_version': 3, 'models': {'whisper': 'repo@' + 'a' * 40},
                      'language': 'ko', 'vocabulary.terms': ['책마루'], 'vocabulary.replace': [], 'quality_rule_version': 1,
                      'token_budget': {'per_sec': 16, 'overhead': 32}, 'chunk_max_sec': 30.0}


# ---- Cohere 2 second pass

def rows_of(seconds, text):
    """What the port returns without word times: one segment per decode window, spanning the window."""
    return result(seconds, text, aligned=False)


def test_second_pass_decodes_30_second_chunks_as_segment_rows_without_word_times(monkeypatch):
    said = sequence('회의를 시작합니다', '안건을 설명합니다', '결정을 정리합니다')

    def generate(seconds, options):
        assert not options['word_timestamps']   # the alignment path (and its CTC errors) is never taken
        return rows_of(seconds, said())
    backend, calls, loaded = fake_cohere(monkeypatch, generate, seconds=80,
                                         settings={'second_pass.model': 'cohere-2', 'vocabulary.terms': ['책마루']})
    out = backend.second_pass('fake.wav', 'ko')
    assert loaded == ['cohere_2']   # not whisper, not Nano
    assert [round(c['seconds'], 2) for c in calls] == [26.67] * 3   # ceil(80/30) equal chunks
    for call in calls:
        assert call['language'] == 'ko' and call['transcript_mode'] == 'verbatim' and call['word_timestamps'] is False
        assert call['max_tokens'] == token_limit(call['seconds'])
        assert 'hotwords' not in call and 'initial_prompt' not in call   # a word list cannot be given to Cohere
    assert out['dropped'] == []
    assert out['words'] == [{'start': pytest.approx(i * 80 / 3, abs=1e-3), 'end': pytest.approx((i + 1) * 80 / 3, abs=1e-3),
                             'text': text} for i, text in enumerate(['회의를 시작합니다', '안건을 설명합니다', '결정을 정리합니다'])]


def test_second_pass_rejects_an_unsupported_language(monkeypatch):
    backend, calls, _ = fake_cohere(monkeypatch, lambda s, o: rows_of(s, 'x'), settings={'second_pass.model': 'cohere-2'})
    with pytest.raises(InvalidOutput):
        backend.second_pass('fake.wav', 'ja')
    assert calls == []


def test_second_pass_whisper_choice_loads_whisper_not_cohere(monkeypatch):
    backend, calls, loaded = fake_cohere(monkeypatch, lambda s, o: rows_of(s, 'x'), settings={'second_pass.model': 'whisper'})
    used = []
    monkeypatch.setitem(sys.modules, 'mlx_whisper', SimpleNamespace(transcribe=lambda chunk, **options: used.append(options) or {
        'segments': [{'start': 0, 'end': 1, 'tokens': [0], 'words': [{'start': 0, 'end': 1, 'word': '네'}]}]}))
    assert backend.second_pass('fake.wav', 'ko')['words'] == [{'start': 0, 'end': 1, 'text': '네'}]
    assert used[0]['path_or_hf_repo'] == 'whisper' and loaded == [] and calls == []


def test_second_pass_backend_off_loads_nothing(monkeypatch):
    backend, calls, loaded = fake_cohere(monkeypatch, lambda s, o: rows_of(s, 'x'), settings={'second_pass.model': 'off'})
    monkeypatch.setitem(sys.modules, 'mlx_whisper', SimpleNamespace(transcribe=lambda *a, **k: pytest.fail('whisper loaded')))
    assert backend.second_pass('fake.wav', 'ko') == {'words': [], 'dropped': []}
    assert loaded == [] and calls == []


def test_second_pass_loop_is_retried_once_on_15_second_pieces_with_finer_rows(monkeypatch, capsys):
    said = sequence('첫째 구간입니다', '둘째 구간입니다')
    backend, calls, _ = fake_cohere(
        monkeypatch, lambda seconds, options: rows_of(seconds, '반복 문장입니다 ' * 4 if seconds > 15 else said()), seconds=30)
    out = backend.second_pass('fake.wav', 'ko')
    assert [round(c['seconds'], 1) for c in calls] == [30.0, 15.0, 15.0]   # one retry
    assert [(w['start'], w['end'], w['text']) for w in out['words']] == [(0.0, 15.0, '첫째 구간입니다'), (15.0, 30.0, '둘째 구간입니다')]
    assert out['dropped'] == []
    assert 'QC_ASR_NOTE reason=repetition chunk=0 retry=subchunks' in capsys.readouterr().out


def test_second_pass_loop_that_survives_the_retry_is_cut_and_moved_to_dropped(monkeypatch):
    backend, calls, _ = fake_cohere(monkeypatch, lambda seconds, options: rows_of(seconds, '반복 문장입니다 ' * 4), seconds=30)
    out = backend.second_pass('fake.wav', 'ko')
    assert len(calls) == 3   # never a second retry
    assert out['dropped'] and {row['why'] for row in out['dropped']} == {'repetition'}
    assert not has_loop(out['words']) and out['words'][0]['text'] == '반복 문장입니다'   # the first copy stays


def test_second_pass_token_cap_moves_the_capped_window_to_dropped(monkeypatch):
    backend, calls, _ = fake_cohere(monkeypatch, lambda seconds, options: SimpleNamespace(
        segments=[{'start': 0.0, 'end': seconds, 'text': '끊긴 문장'}], generation_tokens=options['max_tokens']), seconds=20)
    out = backend.second_pass('fake.wav', 'ko')
    assert out['words'] == [] and len(calls) == 1
    assert out['dropped'] == [{'start': 0.0, 'end': 20.0, 'text': '끊긴 문장', 'why': 'token_cap'}]


def test_second_pass_silence_phrase_is_dropped_when_the_row_is_silent(monkeypatch):
    backend, calls, _ = fake_cohere(monkeypatch, lambda seconds, options: rows_of(seconds, '실제 발화 Thanks for watching'),
                                    seconds=20, silent=lambda a, b: True)
    out = backend.second_pass('fake.wav', 'ko')
    assert [w['text'] for w in out['words']] == ['실제 발화']
    assert [(row['why'], row['text'], row['start'], row['end']) for row in out['dropped']] == [
        ('silence_phrase', 'Thanks for watching', 0.0, 20.0)]
    # The row spans the whole chunk, so the acoustic check judges the chunk: speech elsewhere in it keeps the phrase.
    backend, _, _ = fake_cohere(monkeypatch, lambda seconds, options: rows_of(seconds, '실제 발화 Thanks for watching'),
                                seconds=20, silent=lambda a, b: False)
    kept = backend.second_pass('fake.wav', 'ko')
    assert [w['text'] for w in kept['words']] == ['실제 발화 Thanks for watching'] and kept['dropped'] == []


def test_second_pass_other_value_errors_are_not_swallowed(monkeypatch):
    def generate(seconds, options):
        raise ValueError(CTC)   # only the alignment path raises this: it must not be mistaken for a retryable error
    backend, calls, _ = fake_cohere(monkeypatch, generate)
    with pytest.raises(ValueError, match='CTC'):
        backend.second_pass('fake.wav', 'ko')
    assert len(calls) == 1


# ---- how the second pass is read: window_text on segment rows

def segment_rows():
    return [{'start': 30.0 * i, 'end': 30.0 * (i + 1), 'text': f'구간{i}'} for i in range(6)]   # 0:00 ... 3:00


def test_window_text_takes_a_segment_row_by_how_much_of_it_is_inside_the_window():
    rows = segment_rows()
    # window 60-70 s plus 5 s each side = 55-75 s: row 60-90 has 15 of its 30 s inside, row 30-60 has 5
    assert window_text(rows, 60, 70) == '구간2'
    # window 100-110 s = 95-115 s: row 90-120 has 20 of 30 s inside (its start, 90 s, is before 95 s), the rest almost none
    assert window_text(rows, 100, 110) == '구간3'
    # window 0-26 s = -5-31 s: row 30-60 starts inside the padded window but only 1 s of it is
    assert window_text(rows, 0, 26) == '구간0'
    # a long window takes every row it covers; the edge rows 0-30 and 120-150 have only 10 s inside the 20-130 s window
    assert window_text(rows, 25, 125) == '구간1 구간2 구간3'
    assert window_text(rows, 200, 300) == ''


def test_window_text_neighbouring_windows_do_not_lose_a_row_between_them():
    rows = segment_rows()
    seen = set()
    for lo, hi in ((0, 40), (40, 80), (80, 120), (120, 160), (160, 180)):
        seen.update(window_text(rows, lo, hi).split())
    assert seen == {r['text'] for r in rows}


def test_window_text_word_rows_differ_from_the_old_start_rule_by_at_most_the_word_at_each_edge():
    words = [{'start': 4.9, 'end': 5.2, 'text': '앞'}, {'start': 10.0, 'end': 10.4, 'text': '안'},
             {'start': 14.8, 'end': 15.1, 'text': '뒤'}, {'start': 15.2, 'end': 15.5, 'text': '밖'}]
    assert window_text(words, 10, 10) == '앞 안 뒤'   # window 5-15: one word at each edge counts by where most of it is
    assert window_text([{'start': 3.0, 'end': 3.0, 'text': '점'}], 0, 1) == '점'
    assert window_text([{'start': 6.0, 'end': 6.0, 'text': '점'}], 0, 1) == ''


# ---- off (the default): no model, no hypothesis, nothing for the correction to read

def off_stage_context(tmp_path, settings=None):
    paths = {'convert': tmp_path / 'audio.wav', 'language': tmp_path / 'language.json'}
    ctx = SimpleNamespace(settings={'language.mode': 'ko', **(settings or {})}, job={'language_override': None, 'duration_sec': 600},
                          paths=paths, work=tmp_path, current_stage='second_pass', checkpoint=lambda: None, record=None)
    ctx.stage_params = models._params('second_pass', ctx)
    return ctx


def test_off_second_pass_loads_no_model_and_leaves_an_empty_hypothesis(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('the second pass is off: no worker, no model identity lookup')
    monkeypatch.setattr(models.procs, 'run', forbidden)
    monkeypatch.setattr(models, '_identities', forbidden)
    monkeypatch.setattr(models, 'MLXBackend', forbidden)
    for settings in ({}, {'second_pass.model': 'off'}, {'second_pass.model': 'off', 'asr.model': 'qwen3', 'vocabulary.terms': ['책마루']}):
        ctx = off_stage_context(tmp_path, settings)
        assert ctx.stage_params['models'] == {}
        out = tmp_path / 'alt.json'
        assert models._model('second_pass')(ctx, out) == 'not_run'   # the executor records the stage as not_run
        assert json.loads(out.read_text()) == {'words': [], 'dropped': [], 'status': 'not_run'}
        assert not (tmp_path / 'run-settings.json').exists()


def test_off_second_pass_is_the_same_file_whatever_else_is_set(tmp_path, monkeypatch):
    """The correction depends on this file by hash: it must not change unless the second pass itself does."""
    monkeypatch.setattr(models, '_identities', lambda roles: {role: mlx.MODELS[role] + '@' + 'a' * 40 for role in roles})
    first = models._params('second_pass', ctx_for({}))
    for changed in ({'vocabulary.terms': ['책마루']}, {'vocabulary.replace': [{'from': 'a', 'to': 'b'}]}, {'asr.model': 'qwen3'},
                    {'language.mode': 'en'}):
        assert models._params('second_pass', ctx_for(changed)) == first


def test_switching_the_second_pass_redoes_it_and_what_follows_but_nothing_before(tmp_path, monkeypatch):
    monkeypatch.setattr(models, '_identities', lambda roles: {role: mlx.MODELS[role] + '@' + 'a' * 40 for role in roles})
    off, cohere = ctx_for({'second_pass.model': 'off'}), ctx_for({'second_pass.model': 'cohere-2'})
    whisper = ctx_for({'second_pass.model': 'whisper'})
    kept_off = keep(tmp_path, 'alt.json', 'second_pass', models._params('second_pass', off))
    assert artifacts.reusable(kept_off, 'second_pass', {}, models._params('second_pass', ctx_for({})))   # unset is off
    assert not artifacts.reusable(kept_off, 'second_pass', {}, models._params('second_pass', cohere))
    assert not artifacts.reusable(kept_off, 'second_pass', {}, models._params('second_pass', whisper))
    kept_cohere = keep(tmp_path, 'alt2.json', 'second_pass', models._params('second_pass', cohere))
    assert not artifacts.reusable(kept_cohere, 'second_pass', {}, models._params('second_pass', off))
    # what comes before is shared in both directions
    for stage in ('diarize', 'detect_language', 'transcribe'):
        assert models._params(stage, off) == models._params(stage, cohere) == models._params(stage, whisper)
    # and the correction is redone because it reads this stage's file: off writes the same bytes every time,
    # a real second pass writes a different file, so the correction's input hash differs
    ctx = off_stage_context(tmp_path)
    models._model('second_pass')(ctx, tmp_path / 'a.json')
    models._model('second_pass')(ctx, tmp_path / 'b.json')
    assert artifacts.sha256(tmp_path / 'a.json') == artifacts.sha256(tmp_path / 'b.json')
    assert artifacts.sha256(tmp_path / 'a.json') != artifacts.sha256(kept_cohere)


def test_correction_asks_without_a_reference_paragraph_when_the_second_pass_is_off(tmp_path, monkeypatch):
    prompts = []

    def complete(prompt, validate, **_):
        prompts.append(prompt)
        return validate(json.dumps([{'id': 0, 'text': '회의를 시작합니다'}], ensure_ascii=False)), 'fake'
    monkeypatch.setattr(postprocess.llm, 'complete', complete)
    turns = [{'start': 1.0, 'end': 4.0, 'speaker': 'S1', 'text': '회의를 시작합니다'}]
    models._model('second_pass')(off_stage_context(tmp_path), tmp_path / 'alt.json')
    off_rows = artifact_rows(json.loads((tmp_path / 'alt.json').read_text()))
    for language in ('ko', 'en'):
        postprocess.correct(turns, off_rows, language)
    assert len(prompts) == 2
    assert not any('참고' in p or 'Reference transcription' in p for p in prompts)
    # control: a second pass that has text does add the paragraph, in each language
    reading = [{'start': 0.0, 'end': 5.0, 'text': '회의를 시작합니다'}]
    postprocess.correct(turns, reading, 'ko')
    postprocess.correct(turns, reading, 'en')
    assert '참고: 같은 구간의 보조 전사' in prompts[2] and 'Reference transcription of the same interval' in prompts[3]


# ---- what is downloaded

def test_download_size_counts_the_second_pass_model_only_when_chosen(hub):
    default = {mlx.MODELS[r] for r in ('diarize', 'whisper', 'cohere_nano')}   # whisper stays for language detection
    assert set(downloads.download_sizes()) == set(downloads.download_sizes('cohere-nano', 'off')) == default
    assert set(downloads.download_sizes('cohere-nano', 'whisper')) == default
    assert set(downloads.download_sizes('cohere-nano', 'cohere-2')) == default | {mlx.MODELS['cohere_2']}
    assert set(downloads.download_sizes('qwen3', 'off')) == {mlx.MODELS[r] for r in ('diarize', 'asr', 'aligner', 'whisper')}
    assert set(downloads.download_sizes('qwen3', 'cohere-2')) == {
        mlx.MODELS[r] for r in ('diarize', 'asr', 'aligner', 'whisper', 'cohere_2')}
    assert sum(downloads.download_sizes().values()) == 3 * 102
    assert sum(downloads.download_sizes('cohere-nano', 'cohere-2').values()) == 4 * 102


def test_the_size_bounds_cover_the_measured_snapshots_and_stay_close():
    # bytes of the pinned snapshots measured 2026-12-09 on the local cache (the hub's own file sizes), per role
    measured = {'diarize': 198_636_662, 'asr': 2_467_859_030, 'aligner': 1_276_475_979, 'whisper': 1_613_979_758,
                'cohere_nano': 568_353_821, 'cohere_2': 2_571_374_304}
    assert set(downloads.ROLE_BYTES) == set(mlx.MODELS) == set(measured)
    for role, size in measured.items():
        assert size <= downloads.ROLE_BYTES[role] <= size * 1.1
    assert downloads.full_model_bytes('cohere-nano', 'off') == downloads.full_model_bytes() == 2_450_000_000   # the default, measured 2.38 GB
    assert downloads.full_model_bytes('cohere-nano', 'cohere-2') == 5_050_000_000   # measured 4.95 GB
    assert downloads.full_model_bytes('qwen3', 'off') == 5_650_000_000   # measured 5.56 GB
    assert downloads.full_model_bytes('qwen3', 'cohere-2') == 8_250_000_000   # measured 8.13 GB


def test_prefetch_fetches_only_what_the_choices_need_and_says_how_many(hub, capsys):
    downloads.prefetch(app_progress=True)
    assert hub.fetched == [mlx.MODELS[r] for r in ('diarize', 'whisper', 'cohere_nano')]
    assert '3/3' in capsys.readouterr().out
    hub.fetched.clear()
    downloads.prefetch(app_progress=True, asr_model='cohere-nano', second_pass='cohere-2')
    assert hub.fetched == [mlx.MODELS[r] for r in ('diarize', 'whisper', 'cohere_nano', 'cohere_2')]
    assert '4/4' in capsys.readouterr().out


def test_prefetch_follows_settings_toml_for_the_second_pass(hub, tmp_path, monkeypatch):
    settings = tmp_path / 'settings.toml'
    monkeypatch.setenv('QC_SETTINGS', str(settings))
    assert downloads.configured_second_pass_model() == 'off'   # no file
    downloads.prefetch()
    assert mlx.MODELS['cohere_2'] not in hub.fetched
    settings.write_text('[asr]\nmodel = "cohere-nano"\n')
    assert downloads.configured_second_pass_model() == 'off'   # a settings file written before the setting existed
    settings.write_text('[second_pass]\nmodel = "cohere-2"\n')
    assert downloads.configured_second_pass_model() == 'cohere-2'
    hub.fetched.clear()
    downloads.prefetch()
    assert mlx.MODELS['cohere_2'] in hub.fetched
    settings.write_text('[second_pass]\nmodel = "whisper"\n')
    assert downloads.configured_second_pass_model() == 'whisper'
    hub.fetched.clear()
    downloads.prefetch()
    assert mlx.MODELS['cohere_2'] not in hub.fetched and mlx.MODELS['cohere_nano'] in hub.fetched
    settings.write_text('"second_pass.model" = "nonsense"\n')
    assert downloads.configured_second_pass_model() == 'off'
    settings.write_text('this is not toml')
    assert downloads.configured_second_pass_model() == 'off'


def test_an_update_fetches_the_second_pass_model_only_for_an_installation_that_chose_it(hub, tmp_path, monkeypatch):
    """The app update runs prefetch against the installation's settings.toml: models already present are not touched."""
    settings = tmp_path / 'settings.toml'
    monkeypatch.setenv('QC_SETTINGS', str(settings))
    for text, extra in (('', []), ('[second_pass]\nmodel = "cohere-2"\n', ['cohere_2'])):
        settings.write_text(text)
        hub.fetched.clear()
        downloads.prefetch()
        assert hub.fetched == [mlx.MODELS[r] for r in ('diarize', 'whisper', 'cohere_nano', *extra)]


def test_prefetch_command_line_takes_the_second_pass_model(monkeypatch):
    asked = []
    monkeypatch.setattr(downloads, 'prefetch', lambda **kw: asked.append(kw))
    for choice in ('off', 'whisper', 'cohere-2'):
        monkeypatch.setattr(sys, 'argv', ['models', 'prefetch', '--second-pass', choice])
        downloads.main()
    assert [a['second_pass'] for a in asked] == ['off', 'whisper', 'cohere-2']
    monkeypatch.setattr(sys, 'argv', ['models', 'prefetch', '--second-pass', 'qwen3'])
    with pytest.raises(SystemExit):
        downloads.main()


# ---- the settings screen (real front-end modules in node against a fake DOM, assumed engine answers)

SECOND_PASS_TEXT = {
    'ko': {'label': '2차 받아쓰기', 'help': '교정할 때 참고하는 둘째 받아쓰기', 'apply': '다음 녹음부터 적용',
           'options': ['끔 (빠름, 기본)', 'Cohere 2 (정확도 우선)', 'Whisper (이전 방식)'],
           'cost': '회의당 약 2분', 'size': '2.6GB 더', 'default': '끄는 게 기본',
           'one_line': '언어 감지는 어느 쪽이든 Whisper가 해요'},
    'en': {'label': 'Second pass', 'help': 'A second reading used as a reference when correcting', 'apply': 'Applies from the next recording',
           'options': ['Off (fast, default)', 'Cohere 2 (accuracy first)', 'Whisper (earlier)'],
           'cost': 'about 2 minutes per meeting', 'size': '2.6 GB more', 'default': 'off by default',
           'one_line': 'Language detection uses Whisper either way'},
}


@needs_node
@pytest.mark.parametrize('lang', ['ko', 'en'])
def test_settings_screen_offers_off_cohere_2_and_whisper_saves_the_choice_and_says_what_it_costs(asr_harness, lang):
    t = SECOND_PASS_TEXT[lang]
    # the engine's default (settings.toml without the key) is what the screen shows selected
    seen = run_ui(asr_harness, 'secondPassModel', lang=lang, settings=word_settings(lang))
    assert seen['label'] == t['label'] and seen['help'] == t['help'] and t['apply'] in seen['tags']
    for phrase in (t['one_line'], t['cost'], t['size'], t['default']):
        assert phrase in seen['explain']
    assert [(r['value'], r['label']) for r in seen['initial']] == [
        ('off', t['options'][0]), ('cohere-2', t['options'][1]), ('whisper', t['options'][2])]
    assert [r['checked'] for r in seen['initial']] == [True, False, False]
    assert seen['chosen']['bar'] != seen['bar']
    assert seen['saved']['bodies'] == [{'second_pass.model': 'cohere-2'}] and seen['saved']['saveOff']
    assert seen['refused']['saves'] == 2 and seen['refused']['banner']
