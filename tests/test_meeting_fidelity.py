"""Synthetic speech errors only. No recordings or provider credentials."""
import json
from datetime import datetime

import pytest

from quietclerk import postprocess, render
from quietclerk.fidelity import figures, overstates, question
from quietclerk.notes.quality import changed_facts, verify_summary
from quietclerk.transcript import turns


@pytest.mark.parametrize('original,guess', [
    ('내일 진행하지 않습니다', '내일 진행합니다'),
    ('다음 주 금요일이 목표입니다', '이번 주 금요일이 목표입니다'),
    ('시범 운영은 11일이 아니라 18일', '시범 운영은 18일이 아니라 11일'),
    ('승인되면 10건', '10건'), ('대상은 열두 명', '대상은 열 명'),
    ('0.4%p 인하', '0.4% 인하'), ('2억 원', '2만 원'),
    ('Can we ship Friday?', 'We can ship Friday.'),
    ('We cannot approve it yet.', 'We can approve it.'),
    ('금리 인상을 검토합니다', '금리 인하를 검토합니다'), ('H200 서버', 'H300 서버'), ('십월에 엽니다', '12월에 엽니다'),
    ('오십삼 퍼센트', '5.3 퍼센트'), ('서버 두 대, 화면 세 개', '서버 세 대, 화면 두 개'), ('이건 다음에 봅니다', '2건 다음에 봅니다'),
    ('안 시블로 배포합니다', '앤서블로 배포합니다'), ('예산은 3.2억 원입니다', '예산은 32억 원입니다'), ('금리는 1.5%입니다', '금리는 15%입니다'),
    ('삼지랑 사지로 나눕니다', '4G랑 3G로 나눕니다'), ('투지로 나눕니다', '3G로 나눕니다'), ('투지 두 개', '2G 세 개'),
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


@pytest.mark.parametrize('heard,written', [
    ('오시피 클러스터를 봅니다', 'OCP 클러스터를 봅니다'), ('에이치 이백 장비', 'H200 장비'), ('지피티 포 모델', 'GPT 4 모델'),
    ('일월에 엽니다', '1월에 엽니다'), ('이주 뒤에 봅니다', '2주 뒤에 봅니다'), ('유월 말', '6월 말'), ('팔로 바꿉니다', '8로 바꿉니다'),
    ('이건 게이트 웨이입니다', '이거는 게이트웨이입니다'), ('두 개발자가 봅니다', '두 개발자가 봅니다.'), ('네 시작하겠습니다', '네, 시작하겠습니다'),
    ('열두 명 참석', '12명 참석'), ('삼백 개', '300개'), ('일 분기 실적', '1분기 실적'), ('안나와요 화면이', '안 나와요 화면이'),
    ('아니까 넘어갑니다', '그러니까 넘어갑니다'),
    ('투지 투지 원지로 나눕니다', '2G 2G 1G로 나눕니다'), ('사지짜리랑 삼지 쪽', '4G짜리랑 3G 쪽'), ('트리지로 바꾼', '3G로 바꾼'),
    ('이십칠비 모델', '27B 모델'), ('투지의 67B', '2G의 67B'), ('53 버전', '5.3 버전'), ('1,000명 참석', '1000명 참석'),
])
def test_spelling_the_same_thing_is_not_a_changed_fact(heard, written):
    assert not changed_facts(heard, written)


@pytest.mark.parametrize('heard,written,changed', [
    ('슬랙은 안 돼요', 'Slack은 돼요', True), ('레그 안 씁니다', 'RAG 씁니다', True), ('안 시블 안 써요', 'Ansible 써요', True),
    ('슬랙은 못 써요', 'Slack은 써요', True), ('슬랙은 됩니다', 'Slack은 안 됩니다', True), ('3 건', 'OCP', True),
    ('앤 시블로 세 대 배포합니다', 'Ansible로 네 대 배포합니다', True),
    ('슬랙은 안 돼요', 'Slack은 안 돼요', False), ('앤 시블로 배포합니다', 'Ansible로 배포합니다', False),
    ('비 삼백 장비', 'B300 장비', False), ('엔브이 에프피 포', 'NVFP4', False), ('오 시피 클러스터', 'OCP 클러스터', False)])
def test_writing_a_listed_term_does_not_hide_a_changed_fact(monkeypatch, heard, written, changed):
    monkeypatch.setattr(postprocess.llm, 'complete',
                        lambda prompt, validate, **k: (validate(json.dumps([{'id': 0, 'text': written}])), 'local'))
    texts, notes = postprocess.correct([{'start': 0, 'end': 1, 'speaker': 'S1', 'text': heard}], [])
    assert texts == [heard if changed else written]
    assert any(n.startswith('correction_review') for n in notes) is changed


@pytest.mark.parametrize('source,claim,wrong', [
    ('진행하지 않습니다', '진행한다', True), ('배포는 아직 안 됩니다', '배포 완료', True), ('예산은 승인할 수 없습니다', '예산 승인', True),
    ('전면 도입은 보류입니다', '전면 도입한다', True), ('We cannot approve the budget.', 'Budget approved', True),
    ('진행하지 않습니다', '진행하지 않는다', False), ('문제 없이 배포했습니다', '배포를 마쳤다', False),
    ('이전할 수밖에 없습니다', '서버를 이전한다', False), ('메일 아니면 전화로 공유합니다', '메일로 공유한다', False),
    ('시간이 없어서 배포부터 합니다', '배포를 먼저 한다', False),
    ('로컬에서는 알림 안 하게 하죠', '로컬 알림을 비활성화한다', False), ('일정에 걸리면 이전 안 하고요', '일정에 걸리면 이전에서 뺀다', False),
])
def test_only_a_denied_word_repeated_as_fact_is_an_overstatement(source, claim, wrong):
    assert overstates(source, claim) is wrong


def test_needs_review_is_kept_for_decisions_and_key_figures():
    def needs(summary, *speech):
        text, reasons = check(summary, *speech)
        return render.needs_review(reasons), text, reasons
    noted, text, reasons = needs('## 핵심 요약\n- 배포를 마쳤다 [t1]\n## 확인 필요\n- 예산이 200인지 300인지 불분명 [t1]', '배포를 마쳤습니다.')
    assert not noted and not reasons and text.endswith('불분명 [t1]')   # the engine's own doubts are not marked again
    assert needs('## 핵심 요약\n- 예산은 300만원 [t1]', '예산은 이백만 원입니다.')[0]
    assert needs('## 결정 사항\n- 전면 도입한다 [t1]', '전면 도입은 보류입니다.')[0]
    noted, _, reasons = needs('## 안건별 논의\n- 예산은 300만원 [t1]', '예산은 이백만 원입니다.')
    assert not noted and 'unsupported_number' in reasons   # still marked on its line
    assert not needs('## 핵심 요약\n- 12월에 배포 [t1]', '다음 달에 배포합니다.')[0]
    assert render.needs_review(['correct 0-9: failed (x)']) and render.needs_review(['unknown_citation:t9'])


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
