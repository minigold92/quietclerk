"""Offline regression fixtures, with invented audio timings and people only."""
from pathlib import Path

import pytest

from quietclerk.meeting_review import disagreement, prior_links, select_checks
from quietclerk.notes.quality import verify_summary
from quietclerk.transcript import turns


def test_long_turn_has_bounded_evidence_and_sentence_breaks():
    words = [{'start': i, 'end': i+1, 'text': f'발언{i}' + ('.' if i == 9 else '')} for i in range(60)]
    rows = turns(words, [{'speaker': 'a', 'start': 0, 'end': 60}])
    assert rows[0]['end'] == 10 and all(t['end']-t['start'] <= 18 for t in rows)
    assert ' '.join(t['text'] for t in rows) == ' '.join(w['text'] for w in words)
    assert {t['speaker'] for t in rows} == {'S1'}


def test_short_backchannel_does_not_discredit_a_whole_turn():
    diar = [{'speaker': 'a', 'start': 0, 'end': 5}, {'speaker': 'b', 'start': 1, 'end': 2}]
    words = [{'start': i, 'end': i+1, 'text': '설명'} for i in range(5)]
    row, = turns(words, diar)
    assert row['uncertain_share'] == .2 and not row.get('speaker_uncertain')
    words[1]['text'] = '제가'
    assert turns(words, diar)[0]['speaker_uncertain']


def test_other_speaker_cannot_supply_my_deadline():
    rows = [{'speaker': 'S1'}, {'speaker': 'S2'}]
    text, reasons = verify_summary('## 할 일\n- [ ] 문서 작성 (S1 / 내일) [t1, t2]', rows,
                                   ['제가 문서를 작성할게요.', '제가 내일까지 번역할게요.'], {}, '20261110-100000')
    assert 'unsupported_deadline' in reasons and '- [ ] 문서 작성 (S1 / 내일 · 근거 확인)' in text


def test_assigned_work_stays_in_the_checklist_with_its_doubt_marked():
    rows = [{'speaker': 'S1'}, {'speaker': 'S2', 'speaker_uncertain': True}]
    said = ['점검 문서는 다음 주까지 작성 부탁드립니다.', '제가 서버를 점검하겠습니다.']
    text, _ = verify_summary('## 할 일\n- [ ] 점검 문서 작성 (이지안 / 기한 미정) [t1]\n- [ ] 서버 3대 점검 (S2 / 기한 미정) [t2]', rows, said, {})
    assert '- [ ] 점검 문서 작성 (이지안 · 담당 확인 / 기한 미정) [t1]' in text
    assert '- [ ] 서버 3대 점검 (S2 · 담당 확인 / 기한 미정) [t2] · 화자 확인 ⚠ 숫자 확인' in text
    assert '## 확인 필요' not in text
    for speech in ('서버 점검해서 알려 주시면 됩니다.', '서버는 점검해야 됩니다.', '서버 점검할 예정입니다.'):   # asked for, by nobody in particular
        text, reasons = verify_summary('## 할 일\n- [ ] 서버 점검 (S1 / 기한 미정) [t1]', rows, [speech], {})
        assert '- [ ] 서버 점검 (S1 · 담당 확인 / 기한 미정)' in text and 'unsupported_owner' in reasons, speech
    for speech in ('서버를 점검할까요?', '서버를 점검해야 될까요?', '저는 서버 점검을 맡지 않겠습니다.', '서버 상태가 좋네요.'):
        text, _ = verify_summary('## 할 일\n- [ ] 서버 점검 (S1 / 기한 미정) [t1]', rows, [speech], {})
        assert '- [ ]' not in text and '## 확인 필요' in text, speech


@pytest.mark.parametrize('speech', ['네', '알겠습니다.', '네, 알겠습니다.', '제가 자료를 보낼 수 없습니다.', '자료는 제가 이미 보냈습니다.',
                                    '제가 자료를 보내 드릴까요? 검토가 필요합니다.'])
def test_assent_refusal_question_or_finished_work_is_not_a_task(speech):
    text, _ = verify_summary('## 할 일\n- [ ] 자료 공유 (S1 / 기한 미정) [t1]', [{'speaker': 'S1'}], [speech], {})
    assert '## 확인 필요' in text and '- [ ]' not in text


@pytest.mark.parametrize('speech', ['제가 자료를 보내겠습니다.', '자료는 제가 보낼게요.', '초안은 이미 보냈고 최종본은 제가 보내겠습니다.',
                                    '그러면 제가 자료 정리해서 공유하고 다음 주에 봅시다'])
def test_own_commitment_is_a_task_with_its_owner(speech):
    text, reasons = verify_summary('## 할 일\n- [ ] 자료 공유 (S1 / 기한 미정) [t1]', [{'speaker': 'S1'}], [speech], {})
    assert '- [ ] 자료 공유 (S1 / 기한 미정)' in text and not reasons


def test_a_promise_after_a_refusal_keeps_its_checkbox():
    text, _ = verify_summary('## 할 일\n- [ ] 자료 공유 (S1 / 기한 미정) [t1]', [{'speaker': 'S1'}],
                             ['발표는 안 하는 걸로 하고 자료는 제가 공유해 놓을게요'], {})
    assert '- [ ] 자료 공유 (S1 · 담당 확인 / 기한 미정)' in text   # the owner check is stricter than the checkbox


def test_acknowledging_a_cited_request_is_a_task():
    text, reasons = verify_summary('## 할 일\n- [ ] 자료 공유 (S1 / 기한 미정) [t1, t2]', [{'speaker': 'S2'}, {'speaker': 'S1'}],
                                   ['자료 공유해 주세요.', '네, 알겠습니다.'], {})
    assert '- [ ] 자료 공유 (S1 / 기한 미정)' in text and not reasons
    text, _ = verify_summary('## 할 일\n- [ ] 자료 공유 (S1 / 기한 미정) [t1, t2]', [{'speaker': 'S2'}, {'speaker': 'S1'}],
                             ['자료 그거 공유 좀', '알겠습니다'], {})
    assert '- [ ] 자료 공유' in text


def test_review_does_not_hide_evidence_or_run_twice():
    rows = [{'start': 3*i, 'end': 3*i+2, 'text': 'API 일정은 다음 주가 목표예요.'} for i in range(38)]
    selected = select_checks(rows)
    assert len(set(selected)) == len(selected) == 8 and selected[-1] > 30
    assert 'number' not in disagreement('열 명', '10명')
    assert 'number' in disagreement('0.3%p', '0.3%')
    assert 'commitment' in disagreement('제가 맡겠습니다', '제가 말했습니다')
    assert 'negation' in disagreement('출시하지 않겠습니다', '출시하겠습니다')
    assert 'term' in disagreement('API를 보죠', '앱을 보죠')


def test_prior_link_requires_distinct_shared_terms_and_change_signal():
    older = [{'kind': '미체크 업무', 'date': '20261201', 'text': '도서관 반납 기한 연장'}]
    assert not prior_links([{'source': 0, 'text': '기한 변경'}], older)
    link, = prior_links([{'source': 1, 'text': '도서관 반납 일정 변경'}], older)
    assert link['change'] and link['date'] == '20261201' and link['kind'] == '미체크 업무'


def test_comparison_marks_unknown_sources_and_does_not_render_transcript(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / 'scripts'))
    from meeting_comparison import summary_items
    from comparison_view import point_html
    rows = [{'speaker': 'S1', 'start': 65, 'end': 70, 'text': '원문에만있는단어 금요일까지 가능할까요?'}]
    summary, _ = verify_summary('## 결정 사항\n- 금요일 확정 <script>bad()</script> [t1]\n- 추가 [t8]',
                                rows, [rows[0]['text']], {}, '20261110-100000')
    item, missing = summary_items(summary, rows)
    assert item['flags'] and missing['flags'] and not missing['times']
    output = point_html(item, [])
    assert '<script>' not in output and '&lt;script&gt;' in output and '원문에만있는단어' not in output and '01:05' in output


def test_focused_conflict_blocks_task_until_manually_corrected():
    from quietclerk.meeting_review import apply_checks
    speech = '제가 안내문을 작성하겠습니다.'
    corrected = {'texts': [speech], 'audio_checks': {'t1': ['negation']}}
    for value, disputed in [(speech, True), ('제가 안내문을 작성할게요.', False)]:
        rows = [{'speaker': 'S1'}]
        apply_checks(rows, [value], corrected)
        result, reasons = verify_summary('## 할 일\n- [ ] 안내문 작성 (S1 / 기한 미정) [t1]', rows, [value], {})
        assert ('audio_disagreement' in reasons) == disputed
        assert ('- [ ] 안내문 작성' not in result) == disputed


def test_comparison_uses_existing_consent_and_fallback_without_changing_publication(tmp_path, monkeypatch):
    from contextlib import closing
    from quietclerk import artifacts, config, executor, providers
    from test_overrides import seed
    from test_providers import Fake
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / 'scripts'))
    import compare_meetings as compare
    from comparison_view import render

    settings = config.load(tmp_path / 'settings.toml', {'QC_ROOT': str(tmp_path)})
    note, run, _ = seed(settings)
    before = note.read_bytes()
    path = tmp_path / 'work/meeting/runs' / run / 'language.json'
    part = path.with_suffix('.part')
    artifacts.write_json(part, {'status': 'decided', 'top': 'en'})
    artifacts.commit(path, part, stage='detect_language', run_id=run, inputs={}, params={})
    first = Fake('codex', [providers.RateLimited()])
    second = Fake('claude', ['## Key summary\n- Draft the screen [t2]'])
    monkeypatch.setattr(providers, 'registry', lambda settings: {'codex': first, 'claude': second})
    values = settings.snapshot() | {'providers.order': ['codex', 'claude'], 'providers.consent': {}}
    with closing(compare.connect(tmp_path)) as con:
        selected = compare.sample(con, values, 'meeting')
        with pytest.raises(executor.Blocked):
            compare.compare(con, values, selected, False)
        values['providers.consent'] = {'codex': ['transcript'], 'claude': ['transcript']}
        values['providers.local_only'] = True
        with pytest.raises(executor.Blocked):
            compare.compare(con, values, selected, False)
        assert not first.calls and not second.calls
        values['providers.local_only'] = False
        data = compare.compare(con, values, selected, False)
        assert data['counts']['engine'] == 'claude'
        assert data['counts']['external_text_to'] == ['claude', 'codex']
        assert 'I will draft the screen.' in second.calls[0]
        assert 'I will draft the screen.' not in render([data])
        assert data['new'][0]['times'] == [22]
        assert con.execute('SELECT current_run_id FROM jobs').fetchone()[0] == run
    assert note.read_bytes() == before


def test_focused_check_does_not_send_separate_passages_as_context(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from quietclerk import config, providers
    from quietclerk.stages import text
    from test_providers import Fake

    engine = Fake('codex', ['[{"id":0,"text":"다음 주에 API를 배포합니다."}]'])
    monkeypatch.setattr(providers, 'registry', lambda settings: {'codex': engine})
    settings = config.load(tmp_path / 'settings.toml', {'QC_ROOT': str(tmp_path)}).snapshot()
    settings.update({'providers.order': ['codex'], 'providers.consent': {'codex': ['transcript']}, 'language.mode': 'ko'})
    rows = [{'speaker': 'S1', 'start': 7, 'end': 9, 'text': '다음 주에 API를 배포합니다.'}]
    alt = {'words': [{'start': 7, 'end': 9, 'text': '보조전사 전용. 배포하지 않습니다.'}],
           'focus_spans': [[0, 7, 9]], 'dropped': []}
    path = tmp_path / 'turns.json'
    path.write_text(json.dumps(rows))
    ctx = SimpleNamespace(settings=settings, paths={'turns': path}, job={'language_override': None},
                          current_stage='correct', call_seq=1, checkpoint=lambda: None, record=lambda *a, **kw: None,
                          load={'turns': rows, 'second_pass': alt}.__getitem__)
    out = tmp_path / 'correct.json'
    text._correct(ctx, out)
    result = json.loads(out.read_text())
    assert '보조전사 전용' not in engine.calls[0] and 'API' in result['texts'][0]
    assert 'negation' in result['audio_checks']['t1']
    alt['focus_spans'][0][1] = 3
    with pytest.raises(ValueError, match='evidence changed'):
        text._correct(ctx, out)


def test_history_respects_current_checkboxes_and_deleted_jobs(tmp_path):
    from contextlib import closing
    from quietclerk import config, meeting_review, store
    from test_overrides import seed
    settings = config.load(tmp_path / 'settings.toml', {'QC_ROOT': str(tmp_path)})
    path, _, _ = seed(settings)
    with closing(store.connect(tmp_path / 'state.sqlite3')) as con:
        def prior():
            return list(meeting_review.earlier_items(con, tmp_path, '20261201-120000', path.parent))
        assert any('Draft the screen' in item['text'] for item in prior())
        original = path.read_bytes()
        path.write_bytes(original.replace(b'- [ ]', b'- [x]'))
        assert not prior()
        path.write_bytes(original)
        con.execute("INSERT INTO tombstones VALUES ('meeting-hash', 1)")
        assert not prior()
