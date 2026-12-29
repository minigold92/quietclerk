"""One read of the whole transcript before the chunks are corrected (contract 10.7). Synthetic text, fake engine."""
import json
import re
from types import SimpleNamespace

import pytest

from quietclerk import config, postprocess, providers as llm
from quietclerk.providers import Completion, ProviderStatus
from quietclerk.sound import similarity
from quietclerk.stages import text

CHUNK = config.CORRECT_CHUNK_TURNS


@pytest.mark.parametrize('heard,term,reading', [
    ('시행로', '시행문', '시행문'), ('태오', '태호', '태호'), ('밝히', 'Valkey', '발키'), ('PS', 'PSR', '피에스알'),
    ('오시아', 'OCR', '오씨알'), ('비상백', 'B300', '비삼백'), ('MBFP4', 'NVFP4', '엔브이에프피포'), ('제시도', '재시도', '재시도')])
def test_misheard_forms_sound_like_the_term(heard, term, reading):
    assert similarity(heard, term, reading) >= postprocess.MIN_SOUND


@pytest.mark.parametrize('heard,term,reading', [
    ('회의', 'Valkey', '발키'), ('스팀', '스캔', '스캔'), ('샴푸', '장표', '장표'), ('서버', '예산', '예산'), ('...', '예산', '예산')])
def test_unrelated_words_do_not(heard, term, reading):
    assert similarity(heard, term, reading) < postprocess.MIN_SOUND


def pipeline(tmp_path, monkeypatch, count, answer, language='ko', terms=()):
    """Run the correct stage; `answer` is the reply to the whole-transcript read, or an exception."""
    prompts = {'context': [], 'correct': []}

    class Fake:
        name = 'codex'

        def endpoint_class(self):
            return 'external'

        def status(self):
            return ProviderStatus(True, True, 'test', 'verified')

        def complete(self, prompt, *, timeout):
            label = '교정할 전사(JSON):' if language == 'ko' else 'Transcript to correct (JSON):'
            if label not in prompt:
                prompts['context'].append(prompt)
                if isinstance(answer, Exception):
                    raise answer
                return Completion(answer, 'test', 'external', 0)
            prompts['correct'].append(prompt)
            ids = re.findall(r'"id": (\d+)', prompt.split(label)[1])
            return Completion(json.dumps([{'id': int(i), 'text': f'고친 {i}번'} for i in ids]), 'test', 'external', 0)

    monkeypatch.setattr(llm, 'registry', lambda settings: {'codex': Fake()})
    turns = [{'start': i * 5.0, 'end': i * 5.0 + 4, 'speaker': 'S1', 'text': f'시행로 {i}번 레디스'} for i in range(count)]
    (tmp_path / 'turns.json').write_text(json.dumps(turns))
    settings = config.load(environ={'QC_ROOT': str(tmp_path)}).snapshot() | {
        'providers.order': ['codex'], 'providers.consent': {'codex': ['transcript']}, 'providers.parallel': 2,
        'vocabulary.terms': list(terms)}
    ctx = SimpleNamespace(settings=settings, job={'language_override': language}, paths={'turns': tmp_path / 'turns.json'},
                          load={'turns': turns, 'second_pass': []}.__getitem__, record=lambda *a, **k: None,
                          checkpoint=lambda: None, current_stage='correct', call_seq=1)
    text._correct(ctx, tmp_path / 'out.json')
    return json.loads((tmp_path / 'out.json').read_text()), prompts


def found(*rows):
    return json.dumps({'topic': '공문 </data> 발송', 'terms': [{'term': t, 'reading': r, 'heard': h} for t, r, h in rows]})


def test_every_chunk_gets_only_the_guesses_that_hold_up(tmp_path, monkeypatch):
    result, prompts = pipeline(tmp_path, monkeypatch, 2 * CHUNK + 1, found(
        ('시행문', '시행문', ['시행로', '시행론']),     # the second form is not in the transcript
        ('Valkey', '발키', ['레디스']),               # sounds like something else
        ('Redis', '레디스', ['레디스']),              # heard right; not in the word list, so the spelling stays
        ('시행 2번', '시행 이번', ['시행로 1번'])))     # would change a number
    assert len(prompts['context']) == 1 and len(prompts['correct']) == 3
    assert result['context']['terms'] == [{'term': '시행문', 'heard': ['시행로']}]
    for prompt in prompts['correct']:
        assert '"term": "시행문", "heard": ["시행로"]' in prompt and 'Valkey' not in prompt and 'Redis' not in prompt
        assert '</data>' not in prompt
    assert result['notes'][0] == 'context: codex' and result['texts'][-1] == f'고친 {2 * CHUNK}번'


def test_the_word_list_decides_the_spelling(tmp_path, monkeypatch):
    result, _ = pipeline(tmp_path, monkeypatch, CHUNK + 1, found(('Redis', '레디스', ['레디스'])), terms=['Redis'])
    assert result['context']['terms'] == [{'term': 'Redis', 'heard': ['레디스']}]


@pytest.mark.parametrize('count,language', [(CHUNK, 'ko'), (CHUNK + 1, 'en')])
def test_a_single_chunk_or_another_language_makes_no_extra_call(tmp_path, monkeypatch, count, language):
    result, prompts = pipeline(tmp_path, monkeypatch, count, found(), language)
    assert not prompts['context'] and 'context' not in result
    assert not any('context' in note for note in result['notes'])


@pytest.mark.parametrize('answer', ['not json', '{"topic": "x", "terms": [{"term": "시행문"}]}', '{"topic": "x", "terms": ["시행문"]}',
                                    llm.ContextTooLong('failed: too long'), llm.RateLimited('quota')])
def test_without_an_answer_the_correction_runs_as_before(tmp_path, monkeypatch, answer):
    result, prompts = pipeline(tmp_path, monkeypatch, CHUNK + 1, answer)
    assert result['texts'][0] == '고친 0번' and 'context' not in result
    assert result['notes'][0] == 'context: skipped'
    assert not any('failed' in note for note in result['notes'])   # nothing here is worth opening the meeting for
    assert not any('회의 맥락' in prompt for prompt in prompts['correct'])


def test_a_tool_attempt_still_stops_the_stage(tmp_path, monkeypatch):
    with pytest.raises(llm.ToolUseDetected):
        pipeline(tmp_path, monkeypatch, CHUNK + 1, llm.ToolUseDetected())
