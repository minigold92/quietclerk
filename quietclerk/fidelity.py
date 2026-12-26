"""Local checks on speech and generated text. A match is not proof of agreement."""
import re

NEGATIVE = re.compile(r'않|없|아니|아닌|아닙|아닐|불가|미확정|미승인|취소|거절|보류|(?<![가-힣])(?:안(?:\s|돼|되|됩|해|하|했)|못(?:\s|하|해|했|합))|'
                      r"\b(?:not|cannot|never|no|unable|cancelled|canceled|rejected)\b|n['’]t\b", re.I)
OPEN = re.compile(r'미정|잠정|조건부|검토\s*중|논의\s*중|제안|가능하면|상황\s*봐서|목표|가정|승인.{0,8}(?:필요|되면|나면|받으면)|'
                  r'\b(?:tentative|maybe|might|proposed|pending|target|if|subject to)\b', re.I)
DECIDED = re.compile(r'확정|합의|결정|승인(?:함|했|완료|됐다)|하기로|진행한다|\b(?:decided|confirmed|agreed|approved|will)\b', re.I)
REVISION = re.compile(r'^(?:정정(?:할게요|합니다|하겠습니다)?|(?:아니(?:요|고)?[,， ]+|sorry[, ]+).{0,30}(?:아니라|말고|정정|I mean)|correction[,: ]+|I meant\b)', re.I)
CONTRAST = re.compile(r'(?<!뿐만 )(?<!뿐만)(?:아니라|아니고|말고)\s*')
DATE = re.compile(r'(?:다다음|다음|이번|지난)\s*주|[월화수목금토일]요일|오늘|내일|모레|오전|오후|'
                  r'\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|today|tomorrow|next week|this week)\b', re.I)
_DIGITS = 'zero one two three four five six seven eight nine'.split()
_NUMBERS = {word: str(i) for i, word in enumerate(_DIGITS + ['ten', 'eleven', 'twelve'])}
_MONTHS = 'january february march april may june july august september october november december'.split()
_NUMBERS.update({word: str(i) for i, word in enumerate(_MONTHS, 1)})
_ENGLISH = re.compile(r'\b(?:' + '|'.join(_NUMBERS) + r')\b', re.I)
_DECIMAL = re.compile(r'(?<![\w.])(?:(\d+)\s+)?point\s+(\d(?:\s+\d\b)*)\b', re.I)
_HANGUL = '영일이삼사오육칠팔구'
_KO_DECIMAL = re.compile(r'(?<![가-힣])([영공일이삼사오육칠팔구])\s*점\s*([영공일이삼사오육칠팔구]+)(?=\s|퍼센트|프로|%|$|[.,])')
_KO_TABLE = str.maketrans(_HANGUL + '공점', '01234567890.')
_KO_COUNT = re.compile(r'(?<![가-힣])(?:[영공일이삼사오육칠팔구십백천만억조]+|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열[한두세네]?)'
                       r'\s*(?:퍼센트(?:\s*포인트)?|프로(?!젝트|그램)|원|명|건|시간|개월|주|월|일|개|배|분|초|시)')
_UNIT = re.compile(r'(?:퍼센트|프로(?!젝트|그램)|%|percent(?:age)?)(?:\s*(?:포인트|points?\b|p(?![a-z])))?|(?:basis\s+points?|bps?)\b|베이시스\s*포인트', re.I)
_FIGURE = re.compile(r'(?<![\d.])([-+]?\d+(?:\.\d+)?)(?:\s*(%p|%|bp|[천만억조]\s*원|원|명|건|개월|시간|월|일|주|개|배|분|초))?', re.I)


def spoken_forms(text):
    """Normalize common decimal and rate forms, keeping percent and points distinct."""
    def number(m):
        word = m[0].lower()
        if word in _MONTHS and not re.match(r'\s+\d', text[m.end():m.end() + 8]):
            return m[0]  # in particular, the modal verb 'may'
        return _NUMBERS[word]

    def rate(m):
        if not re.search(r'\d\s*$', m.string[max(0, m.start() - 6):m.start()]):
            return m[0]
        if re.match(r'b|베', m[0], re.I):
            return 'bp'
        return '%p' if re.search(r'포인트|point|p$', m[0], re.I) else '%'

    text = _ENGLISH.sub(number, text)
    text = _DECIMAL.sub(lambda m: (m[1] or '0') + '.' + ''.join(m[2].split()), text)
    text = _KO_DECIMAL.sub(lambda m: ''.join(m[0].split()).translate(_KO_TABLE), text)
    return _UNIT.sub(rate, re.sub(r'(?<=\d),(?=\d{3}(?!\d))', '', text))


def figures(text):
    return [(m[1], (m[2] or '').replace(' ', '').lower()) for m in _FIGURE.finditer(spoken_forms(text))]


def question(text):
    return bool(re.search(r'[?？]\s*$|(?:까요|나요|습니까|실래요|시겠어요)[.。! ]*$', text)
                or re.match(r'^(?:who|when|why|what|where|how|can|could|would|should|do|does|is|are)\b', text, re.I)
                and not re.search(r'[?？]\s*\S', text))


def changed_facts(before, after):
    """For same-language corrections: preserve order and multiplicity, not just a set."""
    if before == after:
        return False
    def anchors(text):
        return [re.sub(r'\s+', '', m[0].lower()) for pattern in (DATE, _KO_COUNT)
                for m in pattern.finditer(text)]
    return (figures(before) != figures(after) or anchors(before) != anchors(after)
            or question(before) != question(after)
            or any(bool(pattern.search(before)) != bool(pattern.search(after))
                   for pattern in (NEGATIVE, OPEN, CONTRAST, DECIDED, REVISION)))


def overstates(source, claim, *, decision=False):
    """Reject loss of a caveat, not legitimate compression of an explicit correction."""
    current = CONTRAST.split(source)[-1]
    if NEGATIVE.search(current) and not (NEGATIVE.search(claim) or OPEN.search(claim)):
        return True
    if (decision or DECIDED.search(claim)) and not (OPEN.search(claim) or NEGATIVE.search(claim)):
        return bool(OPEN.search(current) or question(current))
    return False
