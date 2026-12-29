"""Local checks on speech and generated text. A match is not proof of agreement."""
import re

NEGATIVE = re.compile(r'않|없|아니(?!까)|아닌|아닙|아닐|불가|미확정|미승인|취소|거절|보류|(?<![가-힣])(?:안(?:\s|돼|되|됩|해|하|했)|못(?:\s|하|해|했|합))|'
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


# What a negation denies: 진행하지 않-, 배포 안 됩니다, 승인할 수 없-, 확정이 아니-, 배포는 보류, cannot approve.
# "할 수밖에 없다" and "아니면" deny nothing.
_DENIED = (
    re.compile(r'([가-힣]{2,})지(?:는|도|를)?\s*(?:않|못|마|말)'),
    re.compile(r'([가-힣]{2,}(?:\s+[가-힣]{2,3})?)\s+(?:안|못)\s*(?:하|해|했|합|할|한|되|돼|됐|됩|될|된)'),   # 배포는 아직 안 됩니다
    re.compile(r'(?<![가-힣])(?:안|못)\s+([가-힣]{2,})'),
    re.compile(r'([가-힣]{2,})\s*(?:(?:수|필요|계획|예정|생각|적|것|거|게)(?:가|는|도|이|은)?\s*)?(?<!밖에)(?<!밖에\s)없'),
    re.compile(r'([가-힣]{2,})\s*(?:아니(?!까|면)|아닌|아닙|아닐)'),
    re.compile(r'([가-힣]{2,})\s*(?:불가|미확정|미승인|취소|거절|보류)'),
)
# A claim may keep the denial in another word: "컨슈머를 안 돌리게" written as "컨슈머 비활성화".
_LEFT_OUT = re.compile(r'비활성|미적용|미반영|미사용|제외|배제|중지|중단|차단|막[는고아기도]|끄[고기는도]|끈다|꺼|빼[고기는]|뺀|미루|미룬|미뤄|연기|'
                       r'\b(?:disabl|exclud|stop|block|postpon|skip|without)', re.I)
_ENDING = re.compile(r'(?:하|되|시키|할|될|한|된|해|돼|드리|받|으로|에서|에|은|는|이|가|을|를|도|의)$')
_DENIED_EN = re.compile(r"(?:\b(?:not|cannot|never|no|unable to)|n['’]t)\b\s+((?:\w+\s*){1,4})", re.I)


def denied(source, claim):
    """Whether the claim repeats, without any negation, a word that the source denies."""
    if NEGATIVE.search(claim) or OPEN.search(claim) or _LEFT_OUT.search(claim):
        return False
    words = {_ENDING.sub('', word) for pattern in _DENIED for m in pattern.finditer(source) for word in m[1].split()}
    if any(len(word) >= 2 and word in claim for word in words):
        return True
    said = {w[:5] for w in re.findall(r'[a-z]{4,}', claim.lower())}
    return any(w[:5] in said for m in _DENIED_EN.finditer(source) for w in re.findall(r'[a-z]{4,}', m[1].lower()))


def overstates(source, claim, *, decision=False):
    """Reject loss of a caveat, not legitimate compression of an explicit correction."""
    current = CONTRAST.split(source)[-1]
    if denied(current, claim):
        return True
    if (decision or DECIDED.search(claim)) and not (OPEN.search(claim) or NEGATIVE.search(claim)):
        return bool(OPEN.search(current) or question(current))
    return False
