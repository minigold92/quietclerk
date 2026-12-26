"""Combine ASR words with diarization segments into speaker turns."""
import re

# Pause/sentence breaks after eight seconds; never split an aligned word.
SOFT_LIMIT = 8
HARD_LIMIT = 18
BOUNDARY = re.compile(r'[.!?。？！][”’"\'）)]*$')
OWNERSHIP = re.compile(r'제가|저희가|맡|드릴게|할게|하겠습니다|께서|담당|\bI(?:[’\']ll| will)\b', re.I)


def artifact_rows(value, key='words'):
    """Read legacy list caches and current metadata envelopes without rewriting."""
    from .backends import InvalidOutput
    if isinstance(value, dict):
        value = value.get(key)
    if not isinstance(value, list):
        raise InvalidOutput(f'expected {key} artifact rows')
    return value


def assign_speakers(words, diar):
    """Give each word the diarization speaker it overlaps most; zero-overlap words take the nearest segment."""
    words, diar = artifact_rows(words), artifact_rows(diar, 'segments')
    out = []
    first = 0
    previous = None
    for w in words:
        # Both inputs are ordered by start time. A long segment can enclose a short one.
        while first < len(diar) and diar[first]['end'] <= w['start']:
            if previous is None or diar[first]['end'] > previous['end']:
                previous = diar[first]
            first += 1
        best, best_ov = None, 0.0
        competing = False
        for j in range(first, len(diar)):
            d = diar[j]
            if d['start'] >= w['end'] and d['start'] > w['start']:
                break
            ov = min(w['end'], d['end']) - max(w['start'], d['start'])
            if ov <= 0 and not (w['start'] == w['end'] and d['start'] <= w['start'] < d['end']):
                continue
            if best and best['speaker'] != d['speaker']:
                # A word straddling a speaker change isn't necessarily simultaneous speech.
                shared = min(best['end'], d['end'], w['end']) - max(best['start'], d['start'], w['start'])
                competing |= shared >= min(.08, (w['end'] - w['start']) / 2) or min(ov, best_ov) >= .4 * (w['end'] - w['start'])
            if best is None or ov > best_ov:
                best, best_ov = d, ov
        if best is None:
            mid = (w['start'] + w['end']) / 2
            following = diar[first] if first < len(diar) else None
            best = previous
            if following and (not best or following['start'] - mid < mid - best['end']):
                best = following
            competing = not best or max(mid - best['end'], best['start'] - mid) > .5
        row = {**w, 'speaker': best['speaker'] if best else None}
        if competing:
            row['speaker_uncertain'] = True
        out.append(row)
    return out


def turns(words, diar, gap=1.5):
    """Build bounded evidence spans without changing the order or duplicating words."""
    names, result = {}, []
    parts = []
    total = disputed = 0.0
    owner_risk = False

    def finish():
        if not parts:
            return
        text = ' '.join(parts)
        row = {'start': start, 'end': end, 'speaker': speaker, 'text': text}
        # A short backchannel should not invalidate an entire explanation. Keep
        # local uncertainty on ownership words even if the rest was clear.
        if disputed:
            row['uncertain_share'] = round(disputed / total, 4)
        if owner_risk or disputed >= total * .30 or text.count('안녕하세요') > 1:
            row['speaker_uncertain'] = True
        result.append(row)

    for word in assign_speakers(words, diar):
        text = word['text'].strip()
        if not text:
            continue
        label = names.setdefault(word['speaker'], f'S{len(names) + 1}')
        if parts:
            pause = word['start'] - end
            if (label != speaker or pause >= gap or word['end'] - start > HARD_LIMIT or
                    (end - start >= SOFT_LIMIT and (pause >= .35 or BOUNDARY.search(parts[-1])))):
                finish()
                parts.clear()
        if not parts:
            start = end = word['start']
            speaker = label
            total = disputed = 0.0
            owner_risk = False
        parts.append(text)
        end = max(end, word['end'])
        weight = max(.05, word['end'] - word['start'])
        total += weight
        if word.get('speaker_uncertain'):
            disputed += weight
            owner_risk |= bool(OWNERSHIP.search(text))
    finish()
    return result


def window_text(words, start, end, pad=5.0) -> str:
    """Text of the rows that lie mostly inside [start - pad, end + pad).

    A row counts when at least half of its own duration is inside the window, so a 30 s segment row of the second
    pass is neither pulled in whole by its start time near the far edge nor lost whole when it began just before the
    near edge. Word rows (a fraction of a second) behave as before up to the one word at each edge. A row without
    duration counts when its start is inside."""
    lo, hi = start - pad, end + pad
    keep = []
    for w in artifact_rows(words):
        first, last = w["start"], w.get("end", w["start"])
        if (lo <= first < hi) if last <= first else ((min(last, hi) - max(first, lo)) * 2 >= last - first):
            keep.append(w["text"].strip())
    return " ".join(keep).strip()


def stamp(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60:02d}:{sec % 60:02d}"
