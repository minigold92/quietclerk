"""How alike two Korean or mixed spellings sound. Standard library only."""
import difflib
import re
import unicodedata

_LETTERS = dict(zip('abcdefghijklmnopqrstuvwxyz', (
    '에이 비 씨 디 이 에프 지 에이치 아이 제이 케이 엘 엠 엔 오 피 큐 알 에스 티 유 브이 더블유 엑스 와이 지').split()))
_DIGITS = dict(zip('0123456789', '영일이삼사오육칠팔구'))
# Sounds recognizers mix up share one symbol: tense and aspirated consonants, ㅐ and ㅔ, unreleased finals.
# The silent initial ㅇ and the weak ㅎ are left out, so "밝히" and "발키" are the same.
_INITIAL = dict(zip(map(chr, range(0x1100, 0x1113)), 'ㄱㄱㄴㄷㄷㄹㅁㅂㅂㅅㅅ-ㅈㅈㅈㄱㄷㅂ-'))
_VOWEL = dict(zip(map(chr, range(0x1161, 0x1176)), 'ㅏㅔㅑㅔㅓㅔㅕㅔㅗㅘㅞㅞㅛㅜㅝㅞㅟㅠㅡㅢㅣ'))
_FINAL = dict(zip(map(chr, range(0x11a8, 0x11c3)), (
    'ㄱ ㄱ ㄱ ㄴ ㄴㅈ ㄴ ㄷ ㄹ ㄹㄱ ㄹㅁ ㄹㅂ ㄹㅅ ㄹㄷ ㄹㅂ ㄹ ㅁ ㅂ ㅂ ㄷ ㄷ ㅇ ㄷ ㄷ ㄱ ㄷ ㅂ ㄷ').split()))
_JAMO = {**_INITIAL, **_VOWEL, **_FINAL}


def sounds(text):
    """The text as a string of sounds; Latin letters and digits are read out one by one."""
    spoken = ''.join(_LETTERS.get(c) or _DIGITS.get(c) or c for c in unicodedata.normalize('NFC', text).lower())
    return ''.join(_JAMO.get(c, '') for c in unicodedata.normalize('NFD', spoken)).replace('-', '')


def similarity(heard, term, reading=''):
    """0 to 1. `reading` is how a Latin term is said ("발키" for Valkey); a Hangul term is its own reading."""
    pairs = [(sounds(heard), sounds(term))]
    if re.search('[A-Za-z]', term):
        pairs.append((sounds(heard), sounds(reading)))
        if re.search('[A-Za-z]', heard):   # MBFP4, NVFP4
            pairs.append(tuple(re.sub(r'\W', '', x).lower() for x in (heard, term)))
    return max(difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() if a and b else 0 for a, b in pairs)
