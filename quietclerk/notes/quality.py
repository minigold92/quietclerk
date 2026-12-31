"""Local checks after ONE summary call; never regenerate or delete a model claim.

Cited lines are the only evidence for task fields and quantities. Calendar dates
are resolved from the recording date (Monday-start weeks), not the processing
clock. Lexical overlap is a conservative warning, not an entailment proof.
"""
import difflib
import re
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal

from ..fidelity import CONTRAST, DATE, DECIDED, NEGATIVE, OPEN, REVISION, overstates, question, spoken_forms
from ..postprocess import CITATION

TASK = re.compile(r'^\s*[-*] \[[ xX]\]\s+')
TASK_FIELDS = re.compile(r'\(([^()/\n]+)\s*/\s*([^/\n]+)\)(?=\s*(?:\[t\d|$|[.!]))')
UNASSIGNED = {'담당 미정', '미정', '없음', 'owner unassigned', 'unassigned', 'unknown', 'tbd', 'none'}
NO_DEADLINE = {'기한 미정', '미정', '없음', 'deadline unset', 'no deadline', 'not set', 'unknown', 'tbd', 'none'}
TENTATIVE = re.compile(r'가능하면|대략|상황\s*봐서|잠정|아마|목표|tentative|maybe|if possible|aim|around', re.I)
WEEKDAYS = ('월요일', '화요일', '수요일', '목요일', '금요일', '토요일', '일요일')
EN_WEEKDAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
DATE_EXPR = re.compile(
    r'\d{4}-\d{2}-\d{2}|\d{1,2}월\s*\d{1,2}일|'
    r'(?:(?:다다음|다음|이번)\s*주\s*)?[월화수목금토일]요일|모레|내일|오늘|'
    r'(?:(?:this|next|following)\s+week\s+|(?:this|next|following)\s+)?'
    r'(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)|'
    r'day after tomorrow|tomorrow|today', re.I)
# A date in a cited line counts as the task's date unless it is told as past ("수요일이었고").
PAST = re.compile(r'[었았였]|했(?!으면)|\b(?:was|were|did|had|last)\b', re.I)
# A speaker label is only an owner if that speaker took the task on in a cited line:
# first-person commitment (제가, ~겠습니다, ~할게요) or assent (네, 알겠습니다) to a request.
_COMMITTED = (r'(?<!알)겠습니다|(?<!알)겠어요|겠고|[가-힣]게요|[할볼줄갈올]게(?![가-힣])|드릴게|하기로|할 건데|할 거예요|맡|'
              r'\bI(?:\s+will|[’\']ll|\s+can)\b|\bwe(?:\s+will|[’\']ll)\b')
COMMITTED = re.compile(_COMMITTED, re.I)
VOLUNTEER = re.compile(r'제가|내가|저희가|알겠습니다|알겠어요|' + _COMMITTED, re.I)
# "제가" without a commitment still means work ("제가 정리해서 올리고"), unless it is done, impossible or asked.
_NOT_AHEAD = re.compile(r'수\s*(?:가|는|도)?\s*없|(?:이미|벌써)[^.?!]*[했됐렸냈겼였었았갔왔봤](?:습니다|어요|어|고요|는데요?)[.\s]*$')
_ACKNOWLEDGED = re.compile(r'알겠습니다|알겠어요')
ASSENT = re.compile(r'^\s*(?:네|예|넵|알겠습니다|알겠어요|좋아요|좋습니다|그럴게요|ok|okay|sure|yes)\b', re.I)
ASSIGNMENT = re.compile(r'담당|맡|주세요|주십시오|부탁|하기로|진행합니다|작성합니다|'
                        r'\b(?:please|assigned|will|responsible|agreed)\b', re.I)
# Work was asked for or planned ("보내 주시면", "정리해야 됩니다", "공유할 예정"). Enough for a checkbox, never for an owner.
REQUESTED = re.compile(r'주시[면고길겠]|주셔야|줘야|해\s*줘|달라고|[가-힣]야\s*(?:하|합|할|해|되|된|될|됩|돼|겠)|하시죠|[하합봅]시다|하자|하죠|세요|십시오|'
                       r'할\s*(?:거[고예야니]|겁니다|건데|예정|계획)|\b(?:need to|have to|should|let[’\']s|going to|plan to)\b', re.I)
REFUSAL = re.compile(r'(?:맡|하|되|진행|담당|작성)[가-힣]{0,2}지(?:는|도)?\s*(?:않|못)|(?<![가-힣])(?:안|못)\s*(?:맡|하|할|해|합)|'
                     r"\b(?:will not|won['’]t|can['’]t|cannot)\b", re.I)
UNVERIFIED = {'ko': '근거 확인', 'en': 'check source'}
OWNER_UNVERIFIED = {'ko': '담당 확인', 'en': 'check owner'}
# Spoken-English numerals in Korean ASR ("스프린트 포") and clock times said as "네 시 반".
TRANSLITERATED = {'원': 1, '투': 2, '쓰리': 3, '스리': 3, '포': 4, '파이브': 5, '식스': 6, '세븐': 7, '에잇': 8,
                  '나인': 9, '텐': 10}
SPOKEN_ENGLISH = re.compile(r'(?<![가-힣])(?P<value>' + '|'.join(sorted(TRANSLITERATED, key=len, reverse=True))
                            + r')(?=$|[\s.,!?]|에서|에|까지|부터|[은는이가을를도로의](?![가-힣]))')
HALF_HOUR = re.compile(r'(?P<hour>[0-9]{1,2}|' + '|'.join(sorted(
    ('한', '두', '세', '네', '다섯', '여섯', '일곱', '여덟', '아홉', '열', '열한', '열두'), key=len, reverse=True))
    + r')\s*시\s*반')

# Unit aliases only: do not convert scales/currencies or invent missing units.
UNIT_ALIASES = {'퍼센트': '%', '프로': '%', 'percent': '%', 'percentage': '%',
                'seconds': '초', 'second': '초', 'sec': '초', 'minutes': '분', 'minute': '분',
                'hours': '시간', 'hour': '시간', 'days': '일', 'day': '일',
                'months': '개월', 'month': '개월', 'won': '원', 'people': '명'}
UNITS = tuple(sorted((*UNIT_ALIASES, '%p', '%', 'bp', '만원', '억원', '천원', '조원', '개월', '시간', '명', '건', '분', '초', '일', '주', '월', '년',
                      '세', '원', '만', '억', '조', '천', '백', '개', '회', '배', '차', '시', '점', '위',
                      '쪽', '호', '층', '대', '장', '가지', '번', 'kg', 'km', 'ms', 'MB', 'GB'), key=len, reverse=True))
UNIT_PATTERN = '|'.join(map(re.escape, UNITS))
NUMBER = re.compile(r'(?<![\dA-Za-z_.])(?P<value>[-+]?\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<unit>' + UNIT_PATTERN + r')?', re.I)
SINO = {'영': 0, '공': 0, '일': 1, '이': 2, '삼': 3, '사': 4, '오': 5, '육': 6, '칠': 7, '팔': 8, '구': 9}
SMALL = {'십': 10, '백': 100, '천': 1000}
LARGE = {'만': 10000, '억': 100000000, '조': 1000000000000}
NATIVE = {'한': 1, '하나': 1, '두': 2, '둘': 2, '세': 3, '셋': 3, '네': 4, '넷': 4, '다섯': 5, '여섯': 6,
          '일곱': 7, '여덟': 8, '아홉': 9, '열': 10, '스무': 20, '스물': 20, '서른': 30, '마흔': 40}
KO_NUMBER = re.compile(r'(?<![가-힣])(?P<value>[영공일이삼사오육칠팔구십백천만억조]+|'
                       + '|'.join(sorted(NATIVE, key=len, reverse=True))
                       + r'(?:한|하나|두|둘|세|셋|네|넷|다섯|여섯|일곱|여덟|아홉)?)\s*(?P<unit>' + UNIT_PATTERN + r')')
NATIVE_WORD = re.compile(r'(?<![가-힣])(?P<value>' + '|'.join(sorted(NATIVE, key=len, reverse=True))
                         + r')(?=$|\s|[만은는이가을를도에의씩])')
SINO_LIST = re.compile(r'(?<![가-힣])[일이삼사오육칠팔구십](?:\s+[일이삼사오육칠팔구십](?=$|[\s.,]|에|의|까지|부터|번))+|'
                       r'(?<![가-힣])[일이삼사오육칠팔구십백]+(?=부터|까지|번)')
SINO_ALONE = re.compile(r'(?<![가-힣])(?P<value>[일삼사오육칠팔구십])(?=\s|$|[.,])')
ISO_DATE = re.compile(r'\d{4}-\d{2}-\d{2}')


def recording_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        for fmt in ('%Y%m%d-%H%M%S', '%Y-%m-%d', '%Y-%m-%dT%H:%M:%S'):
            try:
                return datetime.strptime(value, fmt).date()
            except ValueError:
                pass
    return None


def calendar_table(recorded, language='ko'):
    day = recording_date(recorded)
    if day is None:
        return ''
    monday = day - timedelta(days=day.weekday())
    rows = []
    for offset in range(21):
        current = day + timedelta(days=offset)
        week = (current - monday).days // 7
        relative = (('이번 주', '다음 주', '다다음 주', '3주 뒤')[week] if language == 'ko' else
                    ('this week', 'next week', 'following week', 'three weeks ahead')[week])
        label = WEEKDAYS[current.weekday()] if language == 'ko' else EN_WEEKDAYS[current.weekday()]
        near = (('오늘', '내일', '모레') if language == 'ko' else ('today', 'tomorrow', 'day after tomorrow'))
        rows.append(f'{current.isoformat()} {label} {relative}' + (f' ({near[offset]})' if offset < 3 else ''))
    return '\n'.join(rows)


def resolve_date(expression, recorded):
    day = recording_date(recorded)
    expression = expression.strip().lower()
    try:
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', expression):
            return date.fromisoformat(expression)
        if day is None:
            return None
        match = re.fullmatch(r'(\d{1,2})월\s*(\d{1,2})일', expression)
        if match:
            return date(day.year, int(match[1]), int(match[2]))
        offsets = {'오늘': 0, 'today': 0, '내일': 1, 'tomorrow': 1, '모레': 2, 'day after tomorrow': 2}
        if expression in offsets:
            return day + timedelta(days=offsets[expression])
        compact = re.sub(r'\s+', '', expression)
        for index, names in enumerate(zip(WEEKDAYS, EN_WEEKDAYS)):
            if any(compact.endswith(name.lower()) for name in names):
                if compact.startswith(('다다음주', 'following')):
                    week = 2
                elif compact.startswith(('다음주', 'next')):
                    week = 1
                elif compact.startswith(('이번주', 'this')):
                    week = 0
                else:
                    return day + timedelta(days=(index - day.weekday()) % 7)
                return day - timedelta(days=day.weekday()) + timedelta(days=7 * week + index)
    except ValueError:
        return None
    return None


def _sino_number(text):
    if text in NATIVE:
        return NATIVE[text]
    for tens in ('열', '스물', '서른', '마흔'):
        if text.startswith(tens) and text[len(tens):] in NATIVE:
            return NATIVE[tens] + NATIVE[text[len(tens):]]
    if any(c not in SINO and c not in SMALL and c not in LARGE for c in text):
        return None
    total = section = digit = 0
    for char in text:
        if char in SINO:
            digit = SINO[char]
        elif char in SMALL:
            section += (digit or 1) * SMALL[char]
            digit = 0
        else:
            total += (section + digit or 1) * LARGE[char]
            section = digit = 0
    return total + section + digit


def digit_quantities(text):
    """Figures written with digits: what an engine's summary uses. Hangul numerals in
    model prose are not parsed — "조사 대상" would read as 조+사 대."""
    values = set()
    for match in NUMBER.finditer(spoken_forms(CITATION.sub('', text))):
        value = format(Decimal(match['value'].replace(',', '')).normalize(), 'f')
        unit = (match['unit'] or '').lower()
        values.add((value, UNIT_ALIASES.get(unit, unit)))
    return values


def quantities(text):
    text = CITATION.sub('', text)
    values = digit_quantities(text)
    for match in KO_NUMBER.finditer(spoken_forms(text)):
        # Single-syllable numerals glued to units are ambiguous ordinary words
        # (구분, 일시, 공조). Require a separator instead of guessing their meaning.
        if match['value'] == '이' or (len(match['value']) == 1 and
                                      not any(c.isspace() for c in match.group())):
            continue
        number = _sino_number(match['value'])
        if number is not None:
            unit = match['unit'].lower()
            values.add((format(Decimal(number).normalize(), 'f'), UNIT_ALIASES.get(unit, unit)))
    return values


def evidence_quantities(text):
    """Quantities the cited lines support, including spoken forms. Adding evidence
    forms can only remove false warnings; it never creates one."""
    values = set(quantities(text))
    for match in SPOKEN_ENGLISH.finditer(CITATION.sub('', text)):
        values.add((str(TRANSLITERATED[match['value']]), ''))
    plain = CITATION.sub('', text)
    # Native numerals before any noun ("여섯 자리", "탑 하나만", "한 두 장").
    for match in NATIVE_WORD.finditer(plain):
        values.add((str(NATIVE[match['value']]), ''))
    # A lone sino numeral word ("스프린트 삼 목표"); 이 is skipped, it is mostly "this".
    for match in SINO_ALONE.finditer(plain):
        values.add((str(SINO.get(match['value']) or SMALL[match['value']]), ''))
    # Sino numerals read out as a list or range ("일 이 삼 사", "일부터 십까지").
    for match in SINO_LIST.finditer(plain):
        for numeral in re.findall(r'[영공일이삼사오육칠팔구십백]+', match.group()):
            number = _sino_number(numeral)
            if number is not None:
                values.add((str(number), ''))
    for match in HALF_HOUR.finditer(text):
        hour = int(match['hour']) if match['hour'].isdigit() else _sino_number(match['hour'])
        if hour:
            values.update({(str(hour), '시'), ('30', '분')})
    for value, unit in list(values):
        # "네 시" in a meeting is 4 or 16 o'clock; both readings are evidence.
        if unit == '시' and value.isdigit() and 1 <= int(value) <= 12:
            values.add((str(int(value) + 12), '시'))
    return values


def unsupported_quantities(claim, evidence):
    # "2g" for a cited "투지": only that size counts as said, not a bare 2 elsewhere in the claim.
    said = set(_sizes(evidence))
    claim = _SIZE.sub(lambda m: ' ' if m['digits'] and _size(m) in said else m[0], claim)
    have = evidence_quantities(evidence)
    numbers = {value for value, _ in have}
    missing = set()
    # Calendar dates are checked as deadlines; in prose they are the engine's own
    # conversions from the recording-date table, not spoken figures.
    for value, unit in digit_quantities(ISO_DATE.sub('', claim)):
        if (value, unit) in have:
            continue
        # A unitless figure (a range start "10~15분", "스프린트 4") needs only the number;
        # never infer a rate or a currency multiplier from a bare number.
        if (unit == '' and value in numbers) or ((value, '') in have and unit not in ('%', '%p', 'bp', '만원', '억원', '천원', '조원')):
            continue
        missing.add((value, unit))
    return missing


# A unit ends at a word boundary or before a particle: "오 분에", not "두 개발자" or "네 시작".
_UNIT_END = re.compile(r'$|[^가-힣]|에|까지|부터|은|는|이|가|을|를|도|만|의|로|으로|와|과|랑|씩|정도|쯤|가량|간|미만|초과|동안|'
                       r'전|후|뒤|안|짜리|째|치|당|반|밖|보다|마다|인|입|였|예|면|고|나|든|요|하고|넘')
# Digits inside a product name (H200, GPT-6) are its spelling, not a quantity.
_NAME = re.compile(r'(?<![A-Za-z0-9])[A-Za-z]+-?\d+(?:\.\d+)*[A-Za-z]*')
_SINO_RUN = re.compile(r'[영공일이삼사오육칠팔구십백천만억]{2,}')
# One glued syllable is a numeral only with these units ("삼월", "오프로"); "오시피" and "이건" are words.
_GLUED_UNITS = {'월', '%', '개월', '시간'}
_NATIVE_UNITS = {'개', '명', '시', '시간', '건', '가지', '개월', '주'}
_THIS = {'건', '번', '분', '일', '점', '쪽', '장', '대', '시', '개', '명', '위', '회'}   # 이 건, 이번: "this", not 2
_EXACT_UNITS = {'%', '%p', 'bp', '만원', '억원', '천원', '조원'}
# Sizes read out letter by letter: 투지, 사지 = 2G, 4G; 이십칠비 = 27B.
_SIZE = re.compile(r'(?<![가-힣A-Za-z0-9.])(?:(?P<digits>\d+)\s?(?P<letter>[GBKT])(?![A-Za-z])|(?P<spoken>[일이삼사오육칠팔구십백]+|'
                   + '|'.join(sorted({*TRANSLITERATED, '트리', '에이트'}, key=len, reverse=True)) + r')\s?(?P<read>지|비|케이|티))', re.I)
_LETTERS = {'지': 'g', '비': 'b', '케이': 'k', '티': 't'}
OPPOSITES = (('인상', '인하'), ('증가', '감소'), ('상승', '하락'), ('상향', '하향'), ('확대', '축소'), ('찬성', '반대'),
             ('포함', '제외'), ('최대', '최소'), ('이상', '이하'), ('이전', '이후'), ('수입', '지출'), ('매수', '매도'),
             ('increase', 'decrease'), ('include', 'exclude'), ('before', 'after'), ('minimum', 'maximum'))


def _size(m):
    if m['digits']:
        return m['digits'], m['letter'].lower()
    value = TRANSLITERATED.get(m['spoken']) or {'트리': 3, '에이트': 8}.get(m['spoken']) or _sino_number(m['spoken'])
    return str(value), _LETTERS[m['read']]


def _sizes(text):
    return [_size(m) for m in _SIZE.finditer(text)
            if m['digits'] or _UNIT_END.match(text, m.end()) or text.startswith(('용', '쪽'), m.end())]


def _stated(text):
    """(quantities certainly said, in order; every other possible reading; digits inside product names)."""
    names = [re.search(r'\d[\d.]*', m[0])[0] for m in _NAME.finditer(text)]
    text = spoken_forms(_NAME.sub(' ', text))
    sure, maybe = [], evidence_quantities(text)
    for match in NUMBER.finditer(text):
        unit = (match['unit'] or '').lower()
        if unit and re.search('[가-힣]', unit) and not _UNIT_END.match(text, match.end()):
            unit = ''
        sure.append((match.start(), format(Decimal(match['value'].replace(',', '')).normalize(), 'f'), UNIT_ALIASES.get(unit, unit)))
    for match in KO_NUMBER.finditer(text):
        word, number = match['value'], _sino_number(match['value'])
        if number is None:
            continue
        unit = UNIT_ALIASES.get(match['unit'].lower(), match['unit'].lower())
        value = format(Decimal(number).normalize(), 'f')
        if word != '이' or unit not in _THIS:
            maybe.add((value, unit))
        glued = match.end('value') == match.start('unit')
        if word in NATIVE and len(word) == 1:
            certain = unit in _NATIVE_UNITS or not glued and word != '한'   # 한 번, 한 분 are idioms
        elif len(word) == 1:
            certain = word != '이' and (not glued or unit in _GLUED_UNITS)
        else:   # 조사, 공사, 이사 are words: digits alone need a scale
            certain = bool(set(word) - set('영공일이삼사오육칠팔구조'))
        if certain and _UNIT_END.match(text, match.end()):
            sure.append((match.start(), value, unit))
    for match in _SINO_RUN.finditer(text):
        run = match[0]
        maybe.add((str(_sino_number(run)) if re.search('[십백천만억]', run) else
                   str(int(''.join(str(SINO[c]) for c in run))), ''))
    maybe.update((str(SINO[m[0]]), '') for m in re.finditer(r'(?<![가-힣])[일삼사오육칠팔구](?=(?:으?로|에|은|을|과|까지|부터|번)(?![가-힣]))', text))
    maybe.update((value, '') for value, _ in _sizes(text))
    maybe.update((value, '월') for word, value in (('유월', '6'), ('시월', '10')) if word in text)
    if re.search(r'(?<![가-힣])네(?![가-힣])', text):
        maybe.add(('4', ''))   # "네, 시간" / "네 시간"
    maybe.update((format(Decimal(n.rstrip('.')).normalize(), 'f'), '') for n in names if n.count('.') < 2)
    return [(value, unit) for _, value, unit in sorted(sure)], maybe, names


def _same_quantities(before, after):
    """Whether both lines state the same amounts, however they are written ("일월" and "1월", "에이치 이백" and "H200")."""
    first, maybe_first, names_first = _stated(before)
    second, maybe_second, names_second = _stated(after)

    def supported(item, readings, stated=()):
        value, unit = item
        if item in readings or unit == '' and any(value == v for v, _ in readings):
            return True
        # A bare numeral supports any count, unless that numeral belongs to another unit ("세 개" is not "세 대").
        return (unit not in _EXACT_UNITS and (value, '') in readings
                and not any(value == v and u not in ('', unit) for v, u in stated))

    a, b = Counter(first), Counter(second)
    if (any(not supported(x, maybe_first, first) for x in b - a) or
            any(not supported(x, maybe_second, second) for x in a - b)):
        return False
    if a == b and first != second:   # 11일이 아니라 18일 -> 18일이 아니라 11일
        return False
    sizes, others = _sizes(before), _sizes(after)
    if len(sizes) == len(others) and sizes != others:   # 삼지, 사지 -> 4G, 3G
        return False
    gone, came = Counter(names_first) - Counter(names_second), Counter(names_second) - Counter(names_first)
    if gone:   # H200 -> H300; a name that was only spelled out before has nothing to contradict
        return not any(not supported((n, ''), maybe_first) for n in came) and all(supported((n, ''), maybe_second) for n in gone)
    return True


def _spelling(text):
    """Without spaces and punctuation, but with the point in 3.2; the comma in 1,000 is only spelling."""
    return re.sub(r'[\s!]|(?<!\d)[.,]|[.,](?!\d)|,(?=\d{3}(?!\d))', '', text).casefold()


def _respelled(before, after):
    """`before` in the spelling of `after` where only the spacing changed ("안나와" -> "안 나와").

    A decimal point may come back ("53" -> "5.3": recognizers drop it) but not disappear.
    """
    a, b = before.split(), after.split()
    result = []
    for tag, i, j, x, y in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        old, new = ' '.join(a[i:j]), ' '.join(b[x:y])
        if _spelling(old) in (_spelling(new), _spelling(new).replace('.', '')):
            result.append(new)
        elif old:
            result.append(old)
    return ' '.join(result)


def changed_facts(before, after):
    """Whether a same-language correction changed what was said rather than how it is spelled.

    A word-list term gets no exception: "슬랙은 안 돼요" -> "Slack은 돼요" also only writes a listed term.
    """
    if before == after:
        return False
    before = _respelled(before, after)

    def dates(text):
        return [re.sub(r'\s+', '', m[0].lower()) for m in DATE.finditer(text)]

    def flipped(one, other):
        return before.count(one) > after.count(one) and after.count(other) > before.count(other)

    return (not _same_quantities(before, after) or dates(before) != dates(after)
            or question(before) != question(after)
            or any(flipped(x, y) or flipped(y, x) for x, y in OPPOSITES)
            or any(bool(pattern.search(before)) != bool(pattern.search(after))
                   for pattern in (NEGATIVE, OPEN, CONTRAST, DECIDED, REVISION)))


def _grams(text):
    text = re.sub(r'[^\w가-힣]', '', text.lower())
    return {text[i:i + 2] for i in range(len(text) - 1)}


def _owner_lines(owner, cited, turns, texts, meta):
    """Return the actual assignment evidence, not every line on the same topic."""
    if owner.lower() in UNASSIGNED:
        return cited
    supported = []
    mention = re.compile(r'(?<![\w])' + re.escape(owner)
                         + r'(?:\s*(?:님|씨))?(?:은|는|이|가|에게|께서|을|를)?(?=$|[\s.,:;!?])')
    for index in cited:
        if turns[index].get('speaker_uncertain'):
            continue
        label = turns[index]['speaker']
        speaker = meta.get('speakers', {}).get(label, {})
        own = owner == label or (owner == speaker.get('name') and speaker.get('name_id'))
        for statement in re.split(r'(?<=[.!?。？])\s+', CONTRAST.split(texts[index])[-1]):
            if question(statement) or NEGATIVE.search(statement):
                continue
            explicit = mention.search(statement)
            if explicit and ASSIGNMENT.search(statement[explicit.end():]):
                supported.append(index)
                break
            if own and not speaker.get('split_suspect') and (VOLUNTEER.search(statement) or ASSENT.search(statement)):
                supported.append(index)
                break
    return supported


def _gives_work(evidence):
    """Whether the cited speech gives someone work. Loose on purpose: a wrong yes is one checkbox to delete,
    a wrong no hides work under Review needed."""
    for said in re.split(r'(?<=[.!?。？])\s+|\n', evidence):
        for refusal in REFUSAL.finditer(said):   # only what follows it: "이건 안 하는 걸로 하고 그건 제가 해 놓을게요"
            said = re.sub(r'^\S*', '', refusal.string[refusal.end():])
        if COMMITTED.search(said) or ASSIGNMENT.search(said):
            return True
        if not question(said) and (REQUESTED.search(said)
                                   or re.search('제가|내가|저희가', said) and not _NOT_AHEAD.search(said)):
            return True
    # "알겠습니다" accepts whatever else is cited, and nothing when it stands alone.
    return bool(_ACKNOWLEDGED.search(evidence) and re.sub(r'네|예|넵|\W', '', _ACKNOWLEDGED.sub('', evidence)))


def _deadline(deadline, evidence, recorded, language):
    """Normalize a supported deadline; never erase what the model wrote."""
    unset = 'deadline unset' if language == 'en' else '기한 미정'
    if deadline.lower().strip() in NO_DEADLINE:
        return unset, True
    bare = re.sub(r'\s*·\s*(?:확정|잠정|confirmed|tentative)\s*$', '', deadline.strip())
    unverified = f"{bare} · {UNVERIFIED['en' if language == 'en' else 'ko']}"
    requested = DATE_EXPR.search(deadline)
    if requested is None:
        # Free phrases ("배포 전", "필요 발생 시"): keep them when the cited lines say them.
        grams = _grams(re.sub(r'[·]\s*(?:확정|잠정|confirmed|tentative)', '', deadline))
        if grams and len(grams & _grams(evidence)) / len(grams) >= .5:
            return deadline.strip(), True
        return unverified, False
    rest = (deadline[:requested.start()] + deadline[requested.end():])
    rest = re.sub(r'\s*·\s*(?:확정|잠정|confirmed|tentative)\s*$', '', rest).strip(' ,·')
    wanted = resolve_date(requested.group(), recorded)
    for candidate in DATE_EXPR.finditer(evidence):
        # Mentioning a past date or weekday is not itself a deadline.
        line_start = evidence.rfind('\n', 0, candidate.start()) + 1
        line_end = evidence.find('\n', candidate.end())
        statement = evidence[line_start:line_end if line_end >= 0 else len(evidence)]
        if question(statement) or NEGATIVE.search(statement):
            continue
        if PAST.search(evidence[candidate.start():candidate.end() + 8]):
            continue
        found = resolve_date(candidate.group(), recorded)
        if (wanted is not None and wanted == found or
                wanted is None and requested.group().lower() == candidate.group().lower()):
            tentative = bool(TENTATIVE.search(statement) or OPEN.search(statement))
            label = ('tentative' if tentative else 'confirmed') if language == 'en' else ('잠정' if tentative else '확정')
            when = found.isoformat() if found else candidate.group()
            return f"{when}{' ' + rest if rest else ''} · {label}", True
    return unverified, False


def verify_summary(summary, turns, texts, meta, recorded=None, language='ko'):
    """Return marked text and stable review codes. Do not change the transcript.

    priority_review is the one code about how much a mark matters: a decision without support, or a wrong
    figure in the key summary or a decision."""
    reasons, output = [], []
    decision = tasks = headline = pending = False
    disputed = []
    review = 'Review needed' if language == 'en' else '확인 필요'
    review_heading = '## ' + review
    pending_heading = None
    # A following correction can invalidate a citation, never supply new facts for it.
    revised = {i - 1 for i in range(1, len(texts)) if REVISION.match(texts[i].strip())
               and turns[i].get('start', 0) - turns[i - 1].get('end', 0) <= 10}
    def flag(code):
        if code not in reasons:
            reasons.append(code)
    for original in summary.splitlines():
        line = original
        if line.endswith((':', '：')) and line[:-1].casefold() in (
                '할 일', '합의·할 일', 'tasks', '결정 사항', 'decisions', '미해결', 'open issues', '확인 필요', 'review needed'):
            line = '## ' + line[:-1]
        if line.startswith('## '):
            section = line[3:].strip().casefold()
            decision = section in ('결정', '결정 사항', '결정사항', '합의', 'decisions')
            tasks = section in ('할 일', '합의·할 일', 'tasks')
            headline = section in ('핵심 요약', 'key summary')
            pending = line == review_heading
            if tasks or pending:
                pending_heading = line
                continue
            pending_heading = None
        if not line.strip() or line.lstrip().startswith('#'):
            if pending_heading is None:
                output.append(line)
            continue
        if pending and not TASK.match(line):   # the engine already says it is unsure here
            if pending_heading:
                output.append(pending_heading)
                pending_heading = None
            output.append(line)
            continue
        identifiers = [int(ident[1:]) - 1 for cite in CITATION.findall(line) for ident in re.findall(r't\d+', cite)]
        cited = sorted({i for i in identifiers if 0 <= i < len(texts)})
        current = [i for i in cited if i not in revised]
        evidence = '\n'.join(CONTRAST.split(texts[i])[-1] for i in current)
        claim = CITATION.sub('', line)
        task = bool(TASK.match(line))
        fields = TASK_FIELDS.search(line) if task else None
        unverified = doubtful = tasks and not task   # doubtful: the work itself may never have been given to anyone
        if task:
            if fields:
                owner, due = fields[1].strip(), fields[2].strip()
                owner_lines = _owner_lines(owner, current, turns, texts, meta)
                if not owner_lines and owner.lower() not in UNASSIGNED:
                    # Keep the engine's guess visible but marked, like a deadline.
                    owner = f"{owner} · {OWNER_UNVERIFIED['en' if language == 'en' else 'ko']}"
                    flag('unsupported_owner')
                    unverified = True
                # Another speaker's separate commitment cannot lend its deadline.
                due_lines = [i for i in current if not owner_lines or i in owner_lines or
                             not (VOLUNTEER.search(texts[i]) or ASSIGNMENT.search(texts[i]))]
                due_source = '\n'.join(CONTRAST.split(texts[i])[-1] for i in due_lines)
                due, supported = _deadline(due, due_source, recorded, language)
                if not supported:
                    flag('unsupported_deadline')
                    unverified = True
                line = line[:fields.start()] + f'({owner} / {due})' + line[fields.end():]
                claim = CITATION.sub('', original[:fields.start()] + original[fields.end():])
            else:
                # Missing/malformed fields must never look like a verified assignment.
                unverified = True
                line += ' (owner unassigned / deadline unset)' if language == 'en' else ' (담당 미정 / 기한 미정)'
                flag('unsupported_owner')
                flag('unsupported_deadline')
        dates = ISO_DATE.findall(claim)
        missing_date = False
        if dates:
            known = {resolve_date(m[0], recorded) for m in DATE_EXPR.finditer(evidence)}
            missing_date = any(not (day := resolve_date(d, recorded)) or day not in known for d in dates)
        doubtful = (doubtful or not current or len(cited) < len(set(identifiers)) or task and not _gives_work(evidence)
                    or overstates(evidence, claim, decision=decision or task))
        if doubtful or missing_date:
            if not unverified or not task:
                line += ' · Check source' if language == 'en' else ' · 근거 확인'
            flag('claim_review')
            unverified = True
        if any(turns[i].get('speaker_uncertain') for i in current):
            line += ' · Check speaker' if language == 'en' else ' · 화자 확인'
            flag('speaker_uncertain')
        if any(turns[i].get('audio_check') for i in current):
            line += ' · Check audio' if language == 'en' else ' · 원음 확인'
            flag('audio_disagreement')
            unverified = doubtful = True
        wrong = unsupported_quantities(claim, evidence)
        if wrong:
            unverified = True
            line += ' ⚠ Check numbers' if language == 'en' else ' ⚠ 숫자 확인'
            flag('unsupported_number')
            if headline and any(unit not in ('년', '월', '일') for _, unit in wrong):   # dates are often worked out from "next month"
                flag('priority_review')
        if decision and unverified:
            flag('priority_review')
        # Work that was given to someone stays in the checklist, with its owner, deadline or figures marked.
        # A question, a refusal, an uncited line or disputed audio keeps its text and links but gets no checkbox.
        if (task or tasks) and doubtful:
            disputed.append(TASK.sub('- ', line))
        else:
            if pending_heading:
                output.append(pending_heading)
                pending_heading = None
            output.append(line)
    if disputed:
        if meta.get('type') == 'memo':
            output[1:1] = [f'- {review}: ' + item.removeprefix('- ') for item in disputed]
        elif review_heading in output:
            pos = output.index(review_heading) + 1
            output[pos:pos] = disputed
        else:
            output.extend(['', review_heading, *disputed])
    return '\n'.join(output), reasons
