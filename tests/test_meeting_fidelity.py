"""Synthetic speech errors only. No recordings or provider credentials."""
import json
from datetime import datetime

import pytest

from quietclerk import postprocess, render
from quietclerk.fidelity import changed_facts, figures, question
from quietclerk.notes.quality import verify_summary
from quietclerk.transcript import turns


@pytest.mark.parametrize('original,guess', [
    ('내일 진행하지 않습니다', '내일 진행합니다'),
    ('다음 주 금요일이 목표입니다', '이번 주 금요일이 목표입니다'),
    ('시범 운영은 11일이 아니라 18일', '시범 운영은 18일이 아니라 11일'),
    ('승인되면 10건', '10건'), ('대상은 열두 명', '대상은 열 명'),
    ('0.4%p 인하', '0.4% 인하'), ('2억 원', '2만 원'),
    ('Can we ship Friday?', 'We can ship Friday.'),
    ('We cannot approve it yet.', 'We can approve it.'),
])
def test_correction_preserves_only_the_disputed_line(monkeypatch, original, guess):
    def correction(prompt, validate, **kwargs):
        return validate(json.dumps([{'id': 1, 'text': '책마루 검토'}, {'id': 0, 'text': guess}])), 'local'
    monkeypatch.setattr(postprocess.llm, 'complete', correction)
    rows = [{'start': i, 'end': i + 1, 'speaker': 'S1', 'text': t} for i, t in enumerate([original, '책 마루 검토'])]
    texts, notes = postprocess.correct(rows, [])
    assert texts == [original, '책마루 검토']
    now = datetime(2026, 11, 10)
    job = {'source_name': 'demo.m4a', 'job_id': 'demo', 'sha256': 'demo', 'duration_sec': 2}
    props, body, _ = render.components(job, now, rows, texts, {'type_confidence': 'high'}, '', notes, {}, now)
    assert props['review_reasons'] == ['correction_review']
    assert '00:00] S1 · 원음 확인' in body and '00:01] S1 · 원음 확인' not in body


def test_rate_value_unit_and_spoken_decimal():
    assert figures('point three or point four percentage points') == [('0.3', ''), ('0.4', '%p')]
    assert figures('영 점 삼 퍼센트포인트') == [('0.3', '%p')]
    assert not changed_facts('2.9 percent', '2.9%')
    assert not question('Do you agree? We are still checking.')
    assert question('이대로 진행할까요?')


def check(line, *speech):
    rows = [{'speaker': 'S1', 'start': 2*i, 'end': 2*i+1} for i in range(len(speech))]
    return verify_summary(line, rows, speech, {}, '20261110-100000')


def test_retracted_value_and_unit_are_not_evidence():
    evidence = '증가폭은 0.3%가 아니라 영 점 사 퍼센트포인트입니다.'
    for value in ('0.3%', '0.4%', '0.4bp'):
        assert 'unsupported_number' in check(f'- 증가폭 {value} [t1]', evidence)[1]
    assert 'unsupported_number' not in check('- 증가폭 0.4%p [t1]', evidence)[1]


def test_following_correction_revokes_but_cannot_supply_a_deadline():
    speech = ('제가 금요일까지 보낼게요.', '정정합니다. 제가 월요일까지 보낼게요.')
    for deadline in ('금요일', '월요일'):
        text, reasons = check(f'- [ ] 송부 (S1 / {deadline}) [t1]', *speech)
        assert 'unsupported_deadline' in reasons and 'claim_review' in reasons and '· 확정' not in text
    assert '2026-11-16 · 확정' in check('- [ ] 송부 (S1 / 월요일) [t1, t2]', *speech)[0]


@pytest.mark.parametrize('speech', ['제가 금요일까지 맡을까요?', '제가 금요일까지 맡지 않겠습니다.'])
def test_question_and_refusal_are_not_assignments(speech):
    _, reasons = check('- [ ] 진행 (S1 / 금요일) [t1]', speech)
    assert {'unsupported_owner', 'unsupported_deadline', 'claim_review'} <= set(reasons)


def test_disputed_tasks_are_preserved_without_new_checkboxes():
    text, reasons = check('## 할 일\n- [ ] 배포 (S1 / 내일) [t1]\n- [ ] 조사 (S1 / 기한 미정) [t2]',
                          '내일 배포할까요?', '제가 조사하겠습니다.')
    tasks, rest = render.split_tasks(text)
    assert len(tasks) == 1 and '조사' in tasks[0]
    assert '배포' in rest and '[t1]' in rest and '## 확인 필요' in rest and '- [ ] 배포' not in text
    assert 'unsupported_deadline' in reasons


def test_calendar_is_not_deadline_evidence(monkeypatch):
    def complete(prompt, validate, **kwargs):
        assert '2026-11-21' not in prompt
        return validate('## 핵심 요약  \n- 화면 개편 마감 2026-11-21 [t1]  \n할 일:\n- 화면 개편 [t1]\n'
                        '미해결:\n- 개편 배경 [t1]\n## 확인 필요'), 'local'
    monkeypatch.setattr(postprocess.llm, 'complete', complete)
    text, _ = postprocess.summarize([{'speaker': 'S1'}], ['오늘은 화면 개편 배경을 말씀드립니다.'],
                                    {'type': 'meeting'}, recorded_at='20261110-100000')
    assert '2026-11-21 [t1] · 근거 확인' in text
    assert '- 화면 개편 [t1]' in text.split('## 확인 필요')[1]
    assert text.count('## 확인 필요') == 1 and '## 할 일' not in text and '## 미해결\n- 개편 배경' in text


def test_decision_is_not_a_target_and_each_claim_needs_a_source():
    text, reasons = check('## 결정 사항\n- 신규 배포 [t1]\n- 전면 도입', '신규 배포는 다음 주가 목표입니다.')
    assert text.count('근거 확인') == 2 and 'claim_review' in reasons


def test_simultaneous_speakers_do_not_prove_ownership():
    diar = [{'start': 0, 'end': 6, 'speaker': 'A'}, {'start': 1, 'end': 2, 'speaker': 'B'}]
    words = [{'start': 1, 'end': 2, 'text': '제가 맡겠습니다.'}, {'start': 4, 'end': 5, 'text': '다음 안건.'}]
    rows = turns(words, diar)
    assert rows[0]['speaker_uncertain'] and not rows[1].get('speaker_uncertain')
    summary, reasons = verify_summary('- [ ] 작성 (S1 / 기한 미정) [t1]', rows, [r['text'] for r in rows], {})
    assert '화자 확인' in summary and {'unsupported_owner', 'speaker_uncertain'} <= set(reasons)


def test_speaker_boundaries_gaps_and_zero_duration():
    diar = [{'start': 0, 'end': 2, 'speaker': 'A'}, {'start': 2, 'end': 3, 'speaker': 'B'}]
    words = [{'start': a, 'end': b, 'text': '발언'} for a, b in [(1.7, 2.01), (2, 2), (5, 6)]]
    rows = turns(words, diar)
    assert [(r['speaker'], bool(r.get('speaker_uncertain'))) for r in rows] == [('S1', False), ('S2', False), ('S2', True)]


def test_a_real_line_number_does_not_prove_a_name(monkeypatch):
    def classify(prompt, validate, **kwargs):
        return validate(json.dumps({'type': 'meeting', 'division': 'work', 'type_confidence': 'high',
            'type_basis_id': 't1', 'topics': [], 'speakers': [{'label': 'S1', 'name': '이지안', 'name_id': 't1'}]})), 'local'
    monkeypatch.setattr(postprocess.llm, 'complete', classify)
    for uncertain, text, expected in [(False, '다음 안건입니다', None), (True, '이지안입니다', None), (False, '이지안입니다', '이지안')]:
        meta, _ = postprocess.classify([{'speaker': 'S1', 'speaker_uncertain': uncertain}], [text], 'demo', [])
        assert meta['speakers']['S1']['name'] == expected
