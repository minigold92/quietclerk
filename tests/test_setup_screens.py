"""The four-step setup wizard, the engine connect card, speed and accuracy, and the Settings tabs (design: docs/ui/redesign-0.0.17.html).

The real front-end modules run in node against a fake DOM (see test_server_screens.UPDATE_UI_HARNESS); the scenarios are in
ui_setup_scenarios.js. Every answer the engine gives is made up here, held against the API schema where the schema has the shape, except
the settings bodies of the three speed steps, which the real PUT /api/settings is asked to accept. Verification level: assumed answers in
a fake DOM; no browser, no running engine, no real Codex call.

| Input | Policy | Test |
|---|---|---|
| Wizard progress | four steps; the ones before the current one are done | test_the_wizard_has_four_steps |
| Engines installed (codex, claude, omp, ollama; signed in or out, unsupported, already in use, picked) | one is recommended: signed in first, then codex -> claude -> omp; ollama never; none says so | test_the_card_recommends_one_engine |
| Found engine | nothing is sent before the button; one consent; one save (order + the three default fields), one check, then connected | test_the_card_connects_with_one_consent_and_one_button |
| A check that fails (no safe version, no answer, 503, network, busy, policy, refused save) | one sentence in words, never a code; the button says Try again; the tick and the sentence survive a language switch | test_a_failed_connect_is_one_sentence |
| Engine signed out | the button asks for Terminal once, then the card reads the sign-in state and moves on by itself; a missing login route, a failed Terminal, a missing install, a dead engine are told in words | test_the_card_logs_in_and_moves_on, test_a_login_that_cannot_open_terminal_is_told |
| A screen that is left, a hidden tab | the login poll stops, resumes with the tab, gives up at its limit | test_the_login_poll_ends_with_the_screen, test_the_login_poll_pauses_in_a_hidden_tab |
| Speed and accuracy | each step is one PUT with exactly three keys; the engine accepts them; no step matches -> custom | test_speed_and_accuracy_steps_put_exactly_three_keys, test_the_engine_accepts_the_steps, test_a_state_that_matches_no_step_is_custom |
| Models (setup 1, bar over 2-4, Settings) | download starts once as the screen opens, nobody waits, polls end with the screen; no model routes -> the Terminal command; low disk in numbers | test_setup_1_*, test_models_*, test_a_second_pass_that_needs_models_says_so |
| Settings tabs | Basic by default, the last tab is remembered, a link under Advanced opens it, nothing of the old screen is lost | test_settings_tabs |
| Phone | three parts; the finished ones fold, the one to do is big, the next opens by itself, polls end with the screen | test_the_phone_parts_follow_the_connection |
"""
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from quietclerk import config
from test_server_screens import SCHEMA, UPDATE_UI_HARNESS, api, login, needs_node, run_ui, settings  # noqa: F401  (fixtures)

SCENARIOS = Path(__file__).with_name('ui_setup_scenarios.js')
GB = 1024 ** 3


@pytest.fixture(scope='module')
def setup_harness(tmp_path_factory):
    marker = 'const out = await scenarios[scenario](params);'
    assert UPDATE_UI_HARNESS.count(marker) == 1
    path = tmp_path_factory.mktemp('setup-ui') / 'harness.mjs'
    path.write_text(UPDATE_UI_HARNESS.replace(marker, SCENARIOS.read_text(encoding='utf-8') + '\n' + marker), encoding='utf-8')
    return path


def valid(name, body):
    Draft202012Validator(SCHEMA | {'$ref': f'#/$defs/{name}'}).validate(body)
    return body


def values(lang, **changes):
    """GET /api/settings `effective` of an engine with nothing connected yet."""
    return config.DEFAULTS | {'updates.check': False, 'ui.language': lang, 'server.port': 8765, 'since': '2026-11-09 23:00',
                              'inbox': '/home/me/QuietClerk/inbox', 'output': '/home/me/QuietClerk/notes'} | changes


def engine(name='codex', **changes):
    return valid('Provider', {'name': name, 'installed': True, 'logged_in': True, 'version': '0.170.0', 'tool_block': 'unverified',
                              'endpoint_class': 'external', 'tool_check': None} | changes)


def answer(status=200, **body):
    return {'status': status, 'body': body}


CHECK_OK = valid('ProviderCheck', {'ok': True, 'sent_fields': ['transcript'], 'synthetic': True, 'endpoint_class': 'external'})
DEFAULT_FIELDS = ['transcript', 'source_name', 'project_list']
INTERNAL_CODES = ('tool_check_failed', 'consent_or_provider_policy', 'no_verified_provider', 'not_installed', 'terminal_failed', 'no_login', 'disk_low')


# ---- the wizard

@needs_node
@pytest.mark.parametrize('lang', ['ko', 'en'])
@pytest.mark.parametrize('step', [1, 2, 3, 4])
def test_the_wizard_has_four_steps(setup_harness, lang, step):
    seen = run_ui(setup_harness, 'stepper', lang=lang, step=step)
    names = ['시작', '요약 엔진', '폰 연결', '시험 녹음'] if lang == 'ko' else ['Start', 'Summary engine', 'Phone', 'Test run']
    assert len(seen['steps']) == 4
    for index, (item, name) in enumerate(zip(seen['steps'], names), start=1):
        assert f'{index}/4' in item['text'] and name in item['text']
        assert item['cls'] == ('done' if index < step else 'now' if index == step else '')
        assert item['current'] == ('step' if index == step else None)


# ---- the engine connect card

def test_the_engine_fixtures_match_the_api_schema():
    for item in (engine(), engine('claude', logged_in=False), engine('omp', logged_in=None), engine('ollama', endpoint_class='local', tool_block='verified')):
        assert item['name']
    for body in (CHECK_OK, {'ok': False, 'reason': 'busy', 'sent_fields': [], 'endpoint_class': 'unknown'},
                 {'ok': False, 'reason': 'tool_check_failed:no_result', 'sent_fields': [], 'synthetic': True, 'endpoint_class': 'external'}):
        valid('ProviderCheck', body)


RECOMMEND = [
    ('all three signed in: codex first', [engine('codex'), engine('claude'), engine('omp')], {}, None, ('ready', 'codex', ['claude', 'omp'])),
    ('codex signed out, claude signed in: the one that works', [engine('codex', logged_in=False), engine('claude')], {}, None, ('ready', 'claude', ['codex'])),
    ('codex missing', [engine('codex', installed=False), engine('claude')], {}, None, ('ready', 'claude', [])),
    ('signed out only: it can be signed in from here', [engine('omp', logged_in=None), engine('codex', logged_in=False)], {}, None, ('login', 'codex', ['omp'])),
    ('sign-in unknown: still offered', [engine('omp', logged_in=None)], {}, None, ('ready', 'omp', [])),
    ('tool use unsupported: skipped', [engine('codex', tool_block='unsupported'), engine('claude')], {}, None, ('ready', 'claude', [])),
    ('ollama is never recommended', [engine('ollama', endpoint_class='local', tool_block='verified', logged_in=None)], {}, None, ('none', None, [])),
    ('nothing installed', [engine('codex', installed=False), engine('claude', installed=False)], {}, None, ('none', None, [])),
    ('no engines at all', [], {}, None, ('none', None, [])),
    ('an engine already in use stays the subject',
     [engine('codex'), engine('claude', tool_block='verified')],
     {'providers.order': ['claude'], 'providers.consent': {'claude': DEFAULT_FIELDS}}, None, ('connected', 'claude', ['codex'])),
    ('picked under other engines', [engine('codex'), engine('claude')], {}, 'claude', ('ready', 'claude', ['codex'])),
]


@needs_node
def test_the_card_recommends_one_engine(setup_harness):
    cases = [{'providers': providers, 'effective': values('ko', **effective), 'chosen': chosen} for _, providers, effective, chosen, _ in RECOMMEND]
    seen = run_ui(setup_harness, 'recommend', cases=cases)
    for (label, *_, expected), got in zip(RECOMMEND, seen):
        assert (got['kind'], got['name'], got['others']) == expected, label


T = {
    'ko': {'found': '요약은 Codex로 해요', 'login': 'Codex 로그인이 필요해요', 'connected': '연결됐어요', 'connect': '연결하고 확인', 'busy': '연결하는 중…', 'retry': '다시 시도',
           'tick': '동의에 체크하면 연결할 수 있어요.', 'next': '다음: 폰 연결', 'open': 'Codex 로그인 열기', 'opening': '여는 중…', 'recheck': '다시 확인',
           'waiting': '로그인 기다리는 중… 끝나면 저절로 넘어가요.', 'bubble_found': '이 Mac에서 Codex를 찾았어요. 동의하면 바로 연결할게요.', 'bubble_ok': '연결됐어요! 이제 폰을 연결해 볼까요?',
           'bubble_failed': '연결하지 못했어요.', 'sent': '음성은 보내지 않아요.', 'failed': '연결하지 못했어요.', 'sentence_unsafe': 'Codex의 이 버전은 안전 확인을 통과하지 못했어요. 다른 엔진을 쓰거나 Codex를 업데이트한 뒤 다시 시도해 주세요.',
           'sentence_silent': '시험 호출에 답이 오지 않았어요. 로그인이 풀렸는지 확인하고 다시 시도해 주세요.', 'sentence_503': 'Codex를 실행하지 못했어요. 로그인이 풀렸는지 확인해 주세요.',
           'sentence_network': '엔진에 닿지 못했어요. 엔진이 켜져 있는지 확인해 주세요.', 'sentence_busy': '다른 확인이 진행 중이에요. 잠시 뒤에 다시 시도해 주세요.',
           'sentence_policy': '이 버전은 안전 확인을 할 수 없어서 쓸 수 없어요. 아래 ‘고급’에서 이 엔진만 예외로 허용할 수 있어요.',
           'sentence_locked': '환경 변수로 정해진 설정이라 여기서 바꿀 수 없어요.', 'manual': '터미널에서 아래 명령을 실행해 로그인해 주세요.',
           'terminal_failed': '터미널을 열지 못했어요. 터미널을 직접 열어 아래 명령을 실행하고 로그인해 주세요.', 'not_installed': 'Codex가 설치돼 있지 않아요. 아래 설치 방법을 따라 해 주세요.',
           'open_failed': '터미널을 열지 못했어요. 엔진에 닿지 못했어요.', 'gave_up': '로그인이 끝났는지 더 이상 확인하지 않아요. 로그인한 뒤 ‘다시 확인’을 눌러 주세요.',
           'claude_login': 'Claude Code가 열리면 /login 을 입력해요.', 'none': '쓸 수 있는 요약 엔진을 찾지 못했어요'},
    'en': {'found': 'Summaries use Codex', 'login': 'Codex needs you to sign in', 'connected': 'Connected', 'connect': 'Connect and check', 'busy': 'Connecting…', 'retry': 'Try again',
           'tick': 'Tick the consent to connect.', 'next': 'Next: connect phone', 'open': 'Open Codex sign-in', 'opening': 'Opening…', 'recheck': 'Check again',
           'waiting': 'Waiting for the sign-in… this moves on by itself when it is done.', 'bubble_found': 'I found Codex on this Mac. Agree and I\'ll connect it right away.',
           'bubble_ok': 'Connected! Shall we connect the phone now?', 'bubble_failed': 'I couldn\'t connect it.', 'sent': 'Audio is never sent.', 'failed': 'Couldn\'t connect.',
           'sentence_unsafe': 'This version of Codex did not pass the safety check. Use another engine, or update Codex and try again.',
           'sentence_silent': 'The test call got no answer. Check that it is still signed in and try again.', 'sentence_503': 'Couldn\'t run Codex. Check that it is still signed in.',
           'sentence_network': 'Couldn\'t reach the engine. Check that it is running.', 'sentence_busy': 'Another check is running. Try again in a moment.',
           'sentence_policy': 'This version can\'t be safety-checked, so it can\'t be used. Under ‘Advanced’ below you can allow this one engine as an exception.',
           'sentence_locked': 'That setting is fixed by an environment variable, so it can\'t be changed here.', 'manual': 'In Terminal run this and sign in.',
           'terminal_failed': 'Terminal wouldn\'t open. Open it yourself, run this and sign in.', 'not_installed': 'Codex isn\'t installed. Follow the install steps below.',
           'open_failed': 'Couldn\'t open Terminal. Couldn\'t reach the engine.', 'gave_up': 'No longer checking for the sign-in. Sign in, then press ‘Check again’.',
           'claude_login': 'When Claude Code opens, type /login.', 'none': 'No usable summary engine found'},
}


def labels(view):
    return [button['text'] for button in view['buttons']]


@needs_node
@pytest.mark.parametrize('lang', ['ko', 'en'])
@pytest.mark.parametrize('double', [False, True])
def test_the_card_connects_with_one_consent_and_one_button(setup_harness, lang, double):
    t = T[lang]
    codex = engine('codex')
    seen = run_ui(setup_harness, 'connect', lang=lang, settings=values(lang), providers=[codex, engine('claude')], double=double,
                  check=answer(**CHECK_OK), after=[engine('codex', tool_block='verified'), engine('claude')])
    first = seen['first']
    assert first['title'] == t['found'] and t['sent'] in first['body'] and t['bubble_found'] in seen['bubble']
    assert seen['writes'] == 0   # nothing is saved or sent before the button
    # the button waits for the consent, and says why
    assert first['consent'] == {'checked': False, 'disabled': False} and first['why'] == t['tick']
    connect = next(b for b in first['buttons'] if b['act'] == 'connect')
    assert connect['text'] == t['connect'] and connect['disabled']
    assert [b['text'] for b in first['buttons'] if b['act'].startswith('pick:')] == ['Claude Code']   # the other engine is one link away
    assert seen['ticked']['consent']['checked'] and not next(b for b in seen['ticked']['buttons'] if b['act'] == 'connect')['disabled']
    # one press: the saved settings (engine first, the three default fields, no word list), the check, the engine list again - once
    assert [(r['method'], r['path']) for r in seen['requests']] == [('PUT', '/api/settings'), ('POST', '/api/providers/codex/check'), ('GET', '/api/providers')]
    assert seen['requests'][0]['body'] == {'providers.order': ['codex'], 'providers.consent': {'codex': DEFAULT_FIELDS}}
    busy = next(b for b in seen['during']['buttons'] if b['act'] == 'connect')
    assert busy['text'] == t['busy'] and busy['disabled'] and seen['during']['consent']['disabled']
    after = seen['after']
    assert after['title'].endswith(t['connected']) and 'Codex 0.170.0' in after['body'] and t['bubble_ok'] in seen['bubbleAfter']
    assert [(b['text'], b['href']) for b in after['buttons'] if b['href']] == [(t['next'], '/setup/3')]
    assert not any(b['act'] == 'connect' for b in after['buttons']) and after['banner'] is None
    assert seen['announced'] == ('연결했어요.' if lang == 'ko' else 'Connected.')


FAILURES = {
    'unsafe': (answer(ok=False, reason='tool_check_failed:no_result', sent_fields=[], synthetic=True, endpoint_class='external'), None, None, 'sentence_unsafe'),
    'silent': (answer(ok=False, sent_fields=['transcript'], synthetic=True, endpoint_class='external'), [engine('codex', tool_block='verified')], None, 'sentence_silent'),
    '503': (answer(503, error='provider failed'), None, None, 'sentence_503'),
    'network': ('network', None, None, 'sentence_network'),
    'busy': (answer(ok=False, reason='busy', sent_fields=[], endpoint_class='unknown'), None, None, 'sentence_busy'),
    'policy': (answer(ok=False, reason='consent_or_provider_policy', sent_fields=[], endpoint_class='external'), None, None, 'sentence_policy'),
    'locked': (answer(), None, answer(409, error='locked', field='providers.order'), 'sentence_locked'),
}


@needs_node
@pytest.mark.parametrize('lang', ['ko', 'en'])
@pytest.mark.parametrize('kind', sorted(FAILURES))
def test_a_failed_connect_is_one_sentence(setup_harness, lang, kind):
    t = T[lang]
    check, after, refuse, sentence = FAILURES[kind]
    other = 'en' if lang == 'ko' else 'ko'
    seen = run_ui(setup_harness, 'connect', lang=lang, settings=values(lang), providers=[engine('codex')], check=check, after=after, refuse=refuse, relang=other)
    result = seen['after']
    assert result['banner'] == f"{t['failed']} {t[sentence]}"
    assert result['title'] == t['found'] and not result['title'].endswith(t['connected'])   # not shown as connected, even when the engine counts as such
    assert seen['bubbleAfter'].startswith(t['bubble_failed'])
    again = next(b for b in result['buttons'] if b['act'] == 'connect')
    assert again['text'] == t['retry'] and not again['disabled']
    for code in INTERNAL_CODES:
        assert code not in result['body'], code
    posted = [r['path'] for r in seen['requests'] if r['method'] == 'POST']
    assert posted == ([] if kind == 'locked' else ['/api/providers/codex/check'])   # a refused save stops before the check
    # the other language: the same card, the tick and the sentence kept
    assert seen['relang']['consent']['checked'] and seen['relang']['banner'].startswith(T[other]['failed'])
    assert T[other][sentence] in seen['relang']['banner']


@needs_node
@pytest.mark.parametrize('lang', ['ko', 'en'])
def test_the_card_logs_in_and_moves_on(setup_harness, lang):
    t = T[lang]
    seen = run_ui(setup_harness, 'login', lang=lang, settings=values(lang), providers=[engine('codex', logged_in=False)],
                  answer=answer(202, opened=True, command='codex login'))
    first = seen['first']
    assert first['title'] == t['login'] and first['consent'] is None   # no consent question while signed out
    assert [b['text'] for b in first['buttons'] if b['act'] in ('open-login', 'recheck')] == [t['open'], t['recheck']]
    opening = next(b for b in seen['opening']['buttons'] if b['act'] == 'open-login')
    assert opening['text'] == t['opening'] and opening['disabled']
    assert seen['posts'] == ['/api/providers/codex/login']   # asked for once, though the button was pressed twice
    assert seen['waiting']['waiting'] and t['waiting'] in seen['waiting']['body'] and seen['waiting']['code'] is None
    assert seen['polled'] >= 2   # the card reads the sign-in state on its own
    # signed in: the card is the found state without anyone pressing anything, and the polling is over
    assert seen['signedIn']['title'] == t['found'] and not seen['signedIn']['waiting']
    assert seen['moreReadsAfterwards'] == 0


LOGIN_ANSWERS = {
    'no route (404)': (answer(404, error='not found'), 'manual', True),
    'no login for this engine (400)': (answer(400, error='bad', reason='no_login'), 'manual', True),
    'terminal would not open (500)': (answer(500, error='terminal', reason='terminal_failed'), 'terminal_failed', True),
    'not installed (409)': (answer(409, error='gone', reason='not_installed'), 'not_installed', False),
    'engine unreachable': ('network', 'open_failed', False),
}


@needs_node
@pytest.mark.parametrize('lang', ['ko', 'en'])
@pytest.mark.parametrize('kind', sorted(LOGIN_ANSWERS))
def test_a_login_that_cannot_open_terminal_is_told(setup_harness, lang, kind):
    t = T[lang]
    reply, sentence, keeps_waiting = LOGIN_ANSWERS[kind]
    seen = run_ui(setup_harness, 'login', lang=lang, settings=values(lang), providers=[engine('codex', logged_in=False)], answer=reply, flip=keeps_waiting)
    after = seen['waiting']
    for code in INTERNAL_CODES:
        assert code not in after['body'], code
    if keeps_waiting:
        # the person signs in themselves with the command shown; the card still notices
        assert t[sentence] in after['body'] and after['code'] == 'codex login' and after['waiting']
        assert seen['polled'] >= 2 and seen['signedIn']['title'] == t['found'] and seen['moreReadsAfterwards'] == 0
    else:
        assert t[sentence] in (after['banner'] or '') and not after['waiting'] and seen['polled'] == 0
        assert next(b for b in after['buttons'] if b['act'] == 'open-login')['disabled'] is False   # and it can be tried again


@needs_node
def test_a_signed_out_engine_can_be_picked_while_another_one_is_offered(setup_harness):
    providers = [engine('codex', logged_in=False), engine('claude')]
    seen = run_ui(setup_harness, 'login', lang='ko', settings=values('ko'), providers=providers, answer=answer(202, opened=True, command='codex login'), pick='codex')
    assert seen['initial']['title'] == '요약은 Claude Code로 해요'   # the one that works now is the one offered
    assert seen['first']['title'] == T['ko']['login'] and seen['posts'] == ['/api/providers/codex/login']
    assert seen['signedIn']['title'] == T['ko']['found'] and seen['moreReadsAfterwards'] == 0   # the picked engine stays the subject


@needs_node
def test_claude_is_signed_in_from_its_own_first_screen(setup_harness):
    seen = run_ui(setup_harness, 'login', lang='ko', settings=values('ko'), providers=[engine('claude', logged_in=False)], name='claude',
                  answer=answer(404, error='not found'))
    assert T['ko']['claude_login'] in seen['waiting']['body'] and seen['waiting']['code'] == 'claude'


@needs_node
@pytest.mark.parametrize('lang', ['ko', 'en'])
def test_the_login_poll_ends_with_the_screen(setup_harness, lang):
    t = T[lang]
    providers = [engine('codex', logged_in=False)]
    seen = run_ui(setup_harness, 'loginLeaves', lang=lang, settings=values(lang), providers=providers)
    assert seen['whileShown'] >= 2 and seen['afterLeaving'] == 0
    # and it does not go on for ever on a screen that stays: it gives up and says so
    seen = run_ui(setup_harness, 'loginLeaves', lang=lang, settings=values(lang), providers=providers, limit=3, leave=False)
    assert seen['whileShown'] == 3 and seen['moreAfterGivingUp'] == 0
    assert t['gave_up'] in seen['gaveUp']['body'] and not seen['gaveUp']['waiting']


@needs_node
def test_the_login_poll_pauses_in_a_hidden_tab(setup_harness):
    seen = run_ui(setup_harness, 'loginTabs', lang='ko', settings=values('ko'), providers=[engine('codex', logged_in=False)])
    assert seen['shown'] >= 2   # reading while the Basic tab is open
    assert seen['hidden'] == 0   # nothing is read while the Advanced tab hides the card
    assert seen['back'] >= 2     # and it goes on when the tab is back
    assert seen['signedIn']['title'] == T['ko']['found']


@needs_node
@pytest.mark.parametrize('state', ['none', 'works'])
def test_home_shows_the_card_only_while_no_engine_works(setup_harness, state):
    works = state == 'works'
    providers = [engine('codex', tool_block='verified')]
    effective = values('ko', **({'providers.order': ['codex'], 'providers.consent': {'codex': DEFAULT_FIELDS}} if works else {}))
    status = {'engine': 'ready', 'paused': False, 'counts': {}, 'current_job': None, 'providers': providers, 'sync': {'state': 'connected'},
              'engine_version': '1.0', 'installation_method': 'cli', 'last_updated_at': None}
    seen = run_ui(setup_harness, 'homeCard', lang='ko', settings=effective, providers=providers, status=status)
    assert seen['card'] is (not works)
    if works:
        assert seen['view'] is None
    else:
        assert seen['view']['title'] == T['ko']['found'] and 'Home' not in seen['view']['body']
        assert any(b['act'] == 'connect' for b in seen['view']['buttons'])


# ---- speed and accuracy

STEPS = {
    'fast': {'asr.model': 'cohere-nano', 'second_pass.model': 'off', 'providers.codex.speed': 'fast', 'providers.parallel': 3},
    'balanced': {'asr.model': 'cohere-nano', 'second_pass.model': 'off', 'providers.codex.speed': 'standard', 'providers.parallel': 3},
    'accurate': {'asr.model': 'cohere-2', 'second_pass.model': 'off', 'providers.codex.speed': 'standard', 'providers.parallel': 3},
}
OPTIONS = {
    'ko': ['빠르게Cohere Nano · Codex 빠르게 (Codex 구독 사용량 2.5배)', '균형 (기본)Cohere Nano · 교정 조각 3개를 동시에',
           '정확하게Cohere 2로 받아쓰기 (모델 2.6GB, 1시간 회의당 약 1~2분 더)'],
    'en': ['FastCohere Nano · Codex fast (2.5x of your Codex plan usage)', 'Balanced (default)Cohere Nano · 3 correction pieces at once',
           'AccurateCohere 2 transcription (2.6 GB model, about 1–2 minutes more per hour of audio)'],
}


@needs_node
@pytest.mark.parametrize('lang', ['ko', 'en'])
@pytest.mark.parametrize('pick', sorted(STEPS))
def test_speed_and_accuracy_steps_put_exactly_four_keys(setup_harness, lang, pick):
    seen = run_ui(setup_harness, 'speed', lang=lang, settings=values(lang), pick=pick)
    assert seen['first']['checked'] == ['balanced'] and seen['first']['custom'] is None   # the defaults are the middle step
    assert seen['first']['options'] == OPTIONS[lang]   # the 2.5x of the Codex plan is said before anyone picks "fast"
    assert seen['puts'] == [STEPS[pick]]
    assert seen['after']['checked'] == [pick] and seen['after']['custom'] is None
    assert {key: seen['saved'][key] for key in STEPS[pick]} == STEPS[pick]


@needs_node
def test_the_engine_accepts_the_steps(setup_harness, api):
    """The three bodies the page sends are what PUT /api/settings accepts, and what it keeps is recognised as the same step."""
    client, runtime, base = api
    login(client, runtime, base)
    table = run_ui(setup_harness, 'presetTable', states=[])
    assert {step['id']: step['body'] for step in table['steps']} == STEPS and table['keys'] == list(STEPS['fast'])
    for name, body in STEPS.items():
        response = client.put('/api/settings', json=body)
        assert response.status_code == 200, (name, response.text)
        effective = response.json()['effective']
        assert {key: effective[key] for key in body} == body
        assert run_ui(setup_harness, 'presetTable', states=[effective])['states'] == [name]
    assert run_ui(setup_harness, 'presetTable', states=[config.DEFAULTS])['states'] == ['balanced']   # "(default)" is what a fresh install has


CUSTOM = [
    ({}, 'balanced'),
    ({'second_pass.model': 'whisper'}, 'custom'),
    ({'second_pass.model': 'cohere-2', 'providers.codex.speed': 'fast'}, 'custom'),   # fast and accurate together is not a step
    ({'providers.parallel': 2}, 'custom'),
    ({'providers.parallel': 4, 'providers.codex.speed': 'fast'}, 'custom'),
    ({'providers.codex.speed': 'fast'}, 'fast'),
    ({'second_pass.model': 'cohere-2'}, 'custom'),
    ({'asr.model': 'qwen3'}, 'custom'),
    ({'asr.model': 'cohere-2'}, 'accurate'),
    ({'asr.model': 'cohere-2', 'second_pass.model': 'whisper'}, 'custom'),
]


@needs_node
def test_a_state_that_matches_no_step_is_custom(setup_harness):
    seen = run_ui(setup_harness, 'presetTable', states=[values('ko', **changes) for changes, _ in CUSTOM])
    assert seen['states'] == [expected for _, expected in CUSTOM]


@needs_node
@pytest.mark.parametrize('lang', ['ko', 'en'])
@pytest.mark.parametrize('changes, shown', [({'second_pass.model': 'whisper'}, ['Whisper', 'Codex']),
                                          ({'providers.parallel': 2}, ['2']), ({'asr.model': 'qwen3'}, ['Qwen3'])])
def test_custom_settings_are_shown_as_custom_with_no_step_chosen(setup_harness, lang, changes, shown):
    first = run_ui(setup_harness, 'speed', lang=lang, settings=values(lang, **changes))['first']
    assert first['checked'] == [] and first['custom'] == ('직접 설정' if lang == 'ko' else 'Custom')
    assert ('고급' if lang == 'ko' else 'Advanced') in first['customText']   # says where the values came from
    assert all(word in first['customText'] for word in shown)
    # choosing a step brings it back to one of the three
    seen = run_ui(setup_harness, 'speed', lang=lang, settings=values(lang, **changes), pick='balanced')
    assert seen['after']['checked'] == ['balanced'] and seen['after']['custom'] is None and seen['puts'] == [STEPS['balanced']]


@needs_node
@pytest.mark.parametrize('lang', ['ko', 'en'])
def test_accurate_preset_that_needs_models_says_so(setup_harness, lang):
    models = {'missing': int(2.6 * GB), 'total': int(2.6 * GB), 'only': 'cohere-2'}
    seen = run_ui(setup_harness, 'speed', lang=lang, settings=values(lang), pick='accurate', models=models, after='download')
    assert seen['first']['notice'] is None   # the middle step needs nothing more
    needed = seen['after']['notice']
    assert needed and ('2.6GB' if lang == 'ko' else '2.6 GB') in needed
    assert [b['act'] for b in seen['after']['strip']] == ['models-start']
    assert seen['download']['posts'] == 1 and seen['download']['bar']
    # a step that needs nothing more never says it
    seen = run_ui(setup_harness, 'speed', lang=lang, settings=values(lang, **{'asr.model': 'cohere-2'}), pick='fast', models=models)
    assert seen['after']['notice'] is None and seen['after']['checked'] == ['fast']


@needs_node
def test_without_model_routes_accurate_preset_points_to_the_terminal_command(setup_harness):
    seen = run_ui(setup_harness, 'speed', lang='ko', settings=values('ko'), pick='accurate')
    assert seen['first']['hint'] is None and seen['after']['notice'] is None and seen['after']['strip'] == []
    assert 'python -m quietclerk.models prefetch' in seen['after']['hint'] and '2.6GB' in seen['after']['hint']


# ---- the models (setup 1, the bar over steps 2-4)

CHECKS = valid('Checks', {'chip': 'Apple M2', 'supported': True, 'memory_bytes': 16 * GB, 'disk_free_bytes': 63 * GB,
                          'ffmpeg': {'installed': True, 'remedy': 'brew install ffmpeg'}, 'uv': {'installed': True, 'remedy': 'brew install uv'}})
VAULTS = valid('Vaults', {'items': [{'path': '/home/me/Sync', 'exists': True}, {'path': '/home/me/Gone', 'exists': False}]})['items']
MODELS = {'missing': int(2.4 * GB), 'total': int(2.4 * GB)}
PREFETCH = 'python -m quietclerk.models prefetch'


@needs_node
@pytest.mark.parametrize('lang', ['ko', 'en'])
def test_setup_1_folds_a_passing_check_and_starts_the_models_once(setup_harness, lang):
    ko = lang == 'ko'
    seen = run_ui(setup_harness, 'start', lang=lang, settings=values(lang), checks=CHECKS, vaults=VAULTS, models=MODELS, relang='en' if ko else 'ko')
    first = seen['first']
    # the five rows are behind one line, closed
    assert ('이 Mac 점검 통과' if ko else 'This Mac passed the check') in first['pass']['text']
    assert first['pass']['open'] is False and first['pass']['rows'] == 5 and first['red'] == [] and first['alert'] is None
    assert ('이 Mac은 준비됐어요' if ko else 'This Mac is ready') in first['bubble']
    # the download started by itself, once, and nobody has to wait for it: the next step is open while it runs
    assert first['posts'] == 1 and first['bar'] and ('받아쓰기 모델 받는 중' if ko else 'Downloading the transcription models') in first['models']
    assert first['next']['disabled'] is False and first['why'] is None
    # the recommended vault is chosen, with a notes folder inside it; the vault that is gone cannot be chosen
    assert first['radios'] == [{'checked': True, 'disabled': False}, {'checked': False, 'disabled': True}, {'checked': False, 'disabled': False}]
    assert first['example'].startswith('/home/me/Sync/회의록/')
    # it ends: ready, no bar, and the polling stops
    assert seen['later']['bar'] is False and seen['later']['posts'] == 1 and ('받아쓰기 모델이 준비돼 있어요' if ko else 'Transcription models are ready') in seen['later']['models']
    assert seen['moreModelReadsAfterDone'] == 0
    # the other language redraws the screen; it does not start a second download
    assert seen['relang']['posts'] == 1
    assert ('This Mac is ready' if ko else '이 Mac은 준비됐어요') in seen['relang']['bubble']


@needs_node
def test_setup_1_shows_only_the_red_rows_and_keeps_going_with_the_models(setup_harness):
    broken = valid('Checks', CHECKS | {'ffmpeg': {'installed': False, 'remedy': 'brew install ffmpeg'}})
    seen = run_ui(setup_harness, 'start', lang='ko', settings=values('ko'), checks=broken, vaults=VAULTS, models=MODELS, fix=CHECKS)
    first = seen['first']
    assert first['pass'] is None and len(first['red']) == 1 and 'brew install ffmpeg' in first['red'][0]   # only what is red, with how to fix it
    assert '이 Mac에서는 아직 시작할 수 없어요' in first['alert'] and first['next']['disabled'] and '빨간 항목' in first['why']
    assert first['posts'] == 1   # a missing tool does not stop the download: it runs while ffmpeg is installed
    fixed = seen['afterFix']
    assert fixed['pass'] and fixed['red'] == [] and fixed['alert'] is None and fixed['next']['disabled'] is False and fixed['posts'] == 1   # and is not started twice


@needs_node
@pytest.mark.parametrize('name, changes', [('no Apple Silicon', {'supported': False, 'chip': 'x86_64'}), ('not enough disk', {'disk_free_bytes': 3 * GB})])
def test_setup_1_downloads_nothing_for_a_mac_that_cannot_run_the_models(setup_harness, name, changes):
    first = run_ui(setup_harness, 'start', lang='en', settings=values('en'), checks=valid('Checks', CHECKS | changes), vaults=[], models=MODELS)['first']
    assert first['pass'] is None and first['red'] and first['next']['disabled'] and first['posts'] == 0
    assert first['modelsHidden'] is (name == 'no Apple Silicon')   # no download card for a Mac that cannot use it


@needs_node
@pytest.mark.parametrize('lang', ['ko', 'en'])
def test_setup_1_without_model_routes_says_the_terminal_command(setup_harness, lang):
    seen = run_ui(setup_harness, 'start', lang=lang, settings=values(lang), checks=CHECKS, vaults=VAULTS)['first']
    assert PREFETCH in seen['models'] and seen['bar'] is False and seen['posts'] == 0
    assert seen['modelReads'] == 1   # asked once: there is nothing to follow
    assert seen['next']['disabled'] is False   # the old way: the models are not checked here, so nothing blocks the step
    # and the bar over the later steps is simply absent
    bar = run_ui(setup_harness, 'engineStepBar', lang=lang, settings=values(lang), providers=[engine('codex')])
    assert not bar['first']['text'] and bar['first']['progress'] is False


@needs_node
def test_setup_1_low_disk_is_told_in_numbers_and_not_retried(setup_harness):
    models = MODELS | {'disk': {'need': int(2.4 * GB), 'free': int(1.0 * GB)}}
    seen = run_ui(setup_harness, 'start', lang='ko', settings=values('ko'), checks=CHECKS, vaults=VAULTS, models=models)
    first = seen['first']
    assert '저장 공간이 모자라요' in first['models'] and '2.4GB' in first['models'] and '1GB' in first['models']
    assert first['bar'] is False and first['posts'] == 1 and seen['later']['posts'] == 1   # not started again by itself
    assert [b['act'] for b in first['buttons']] == ['models-start'] and not first['buttons'][0]['disabled']
    assert first['next']['disabled'] is False


@needs_node
def test_the_bar_over_step_2_follows_the_download_and_ends(setup_harness):
    seen = run_ui(setup_harness, 'engineStepBar', lang='ko', settings=values('ko'), providers=[engine('codex')],
                  models=MODELS | {'state': 'running'})
    assert '받아쓰기 모델 받는 중' in seen['first']['text'] and seen['first']['progress']
    assert not seen['done']['text'] and seen['done']['progress'] is False   # finished: the bar is gone and the step is as before


@needs_node
def test_models_are_not_asked_about_once_the_screen_is_left(setup_harness):
    seen = run_ui(setup_harness, 'modelsLeave', lang='ko', settings=values('ko'), checks=CHECKS, models=MODELS)
    assert seen['readsAfterLeaving'] == 0 and seen['posts'] == 0


@needs_node
@pytest.mark.parametrize('refuse', [None, answer(400, error='a notes folder must not be inside the data folder: /x', field='output')])
def test_setup_1_saves_the_folder_before_the_next_step(setup_harness, refuse):
    seen = run_ui(setup_harness, 'startNext', lang='ko', settings=values('ko'), checks=CHECKS, vaults=VAULTS, refuse=refuse)
    assert seen['enabled'] and seen['puts'] == [{'output': '/home/me/Sync/회의록'}]
    if refuse:
        assert seen['nav'] == [] and '이 폴더로 정할 수 없어요' in seen['error']   # stays here with the engine's reason
    else:
        assert seen['nav'] == ['/setup/2'] and seen['error'] is None


# ---- Settings tabs

BASIC_ROWS = ['b-folder', 'b-language', 's-engine', 'b-speed', 'b-phone', 'b-update']


@needs_node
@pytest.mark.parametrize('lang', ['ko', 'en'])
def test_settings_tabs(setup_harness, lang):
    names = ['기본', '고급'] if lang == 'ko' else ['Basic', 'Advanced']
    seen = run_ui(setup_harness, 'tabs', lang=lang, settings=values(lang), pickAdvanced=True)
    # Basic by default, with the six things people change
    assert seen['first'] == {'selected': ['tab-basic'], 'hidden': ['advanced'], 'stored': None, 'tabs': names}
    assert seen['basicRows'] == BASIC_ROWS
    assert seen['advancedSections'] == []   # every section of the old screen is still there, under Advanced
    assert seen['advanced'] == {'selected': ['tab-advanced'], 'hidden': ['basic'], 'stored': 'advanced', 'tabs': names}
    assert seen['basic']['selected'] == ['tab-basic'] and seen['basic']['stored'] == 'basic'
    # the last tab comes back
    remembered = run_ui(setup_harness, 'tabs', lang=lang, settings=values(lang), stored='advanced')['first']
    assert remembered['selected'] == ['tab-advanced'] and remembered['hidden'] == ['basic']
    # a link to something under Advanced opens it, without changing what is remembered; one to the engine stays on Basic
    linked = run_ui(setup_harness, 'tabs', lang=lang, settings=values(lang), stored='basic', hash='#s-vocab')['first']
    assert linked['selected'] == ['tab-advanced'] and linked['stored'] == 'basic'
    linked = run_ui(setup_harness, 'tabs', lang=lang, settings=values(lang), stored='advanced', hash='#s-engine')['first']
    assert linked['selected'] == ['tab-basic'] and linked['hidden'] == ['advanced'] and linked['stored'] == 'advanced'


# ---- the phone

@needs_node
@pytest.mark.parametrize('lang', ['ko', 'en'])
def test_the_phone_parts_follow_the_connection(setup_harness, lang):
    ko = lang == 'ko'
    seen = run_ui(setup_harness, 'phone', lang=lang)
    titles = (['폰과 이 Mac 짝짓기', '녹음 폴더를 Mac으로 보내기', '폰에 이미 있는 녹음'] if ko
              else ['Pair your phone with this Mac', 'Send the recordings folder to the Mac', 'Recordings already on the phone'])
    kinds = lambda view: [part['kind'] for part in view['parts']]   # noqa: E731
    marks = lambda view: [part['mark'] for part in view['parts']]   # noqa: E731
    # 1. not paired: the pairing is the big part, with the QR; the device ID is behind "can't scan"; the rest waits
    first = seen['first']
    assert kinds(first) == ['now', 'locked', 'locked'] and marks(first) == ['1', '2', '3'] and [p['title'] for p in first['parts']] == titles
    assert first['qr'] and first['phones'] == 0 and first['parts'][0]['waiting']
    assert first['parts'][0]['folds'] == [{'summary': 'QR이 안 되면' if ko else 'Can\'t scan?', 'open': False}]
    assert [b['text'] for b in first['footer']] == (['이전', '나중에 연결하기', '다음: 시험 녹음'] if ko else ['Back', 'Connect later', 'Next: test run'])
    assert first['footer'][0]['href'] == '/setup/2' and first['footer'][1]['href'] == '/setup/4' and first['footer'][2]['disabled'] and first['why']
    # 2. a request arrives by itself
    assert len(seen['request']['approve']) == 1 and 'SM-S938N' in seen['request']['approval']
    # 3. approved: the pairing folds into one line (QR and ID behind "show again"), the folder part is big and waits inside itself
    assert [post['path'] for post in seen['approvedPosts']] == ['/api/sync/pairing/approve']
    assert seen['approvedPosts'][0]['body'] == {'device_id': 'BBBBBBB-CCCCCCC-DDDDDDD-EEEEEEE-FFFFFFF-GGGGGGG-HHHHHHH-AAAAAAA'}
    approved = seen['approved']
    assert kinds(approved) == ['done', 'now', 'locked'] and marks(approved) == ['✓', '2', '3']
    assert approved['parts'][0]['note'] == ('SM-S938N 연결됨' if ko else 'SM-S938N connected')
    assert approved['parts'][0]['folds'] == [{'summary': '다시 보기' if ko else 'Show again', 'open': False}]
    assert approved['phones'] == 3 and approved['parts'][1]['waiting'] and approved['footer'][-1]['disabled']
    assert [f['summary'] for f in approved['parts'][1]['folds']] == (['✓(저장)가 회색이면?', '통역 녹음 폴더도 보내기'] if ko else ['If ✓ (Save) stays grey', 'Send the interpreter recordings folder too'])
    # 4. the Mac got the folder: the next part opens by itself and the way on opens
    connected = seen['connected']
    assert kinds(connected) == ['done', 'done', 'now'] and marks(connected) == ['✓', '✓', '3']
    assert connected['footer'][-1]['disabled'] is False and connected['footer'][-1]['href'] == '/setup/4' and connected['why'] is None
    assert seen['readsAfterLeaving'] == 0   # nothing is asked after the screen was left
    valid('Pairing', seen['served']['pairing'])
    valid('FolderState', {k: v for k, v in seen['served']['folder'].items() if k != 'extra'})


@needs_node
def test_the_phone_step_says_so_when_syncthing_cannot_be_reached(setup_harness):
    seen = run_ui(setup_harness, 'phone', lang='ko', pairingFails=True)
    assert seen['first']['parts'][0]['kind'] == 'now' and seen['first']['qr'] is False
    assert 'Syncthing에 연결하지 못했어요' in seen['alert']
