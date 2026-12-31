"""Local evidence selection for offline review of a published recording."""
import re
from collections import Counter
from pathlib import Path

from . import notes, render, search
from .postprocess import CITATION

from .fidelity import DATE, DECIDED, NEGATIVE, OPEN, REVISION, figures, question
from .notes.quality import DATE_EXPR, quantities, unsupported_quantities

ACRONYM = re.compile(r'(?<![a-zA-Z])[A-Z]{2,}[0-9]*(?![a-zA-Z])')
COMMITMENT = re.compile(r'맡겠습니다|하겠습니다|할게요|드릴게요|하기로 했|제가.{1,30}겠|\bI(?: will|[’\']ll)\b', re.I)
CHANGE = re.compile(r'변경|정정|취소|철회|미루|미뤘|앞당|연기|대신|아니라|보류|번복|재논의|바꾸|바꿔|수정했')


def select_checks(rows, limit=8):
    """Prioritize material claims, spreading a fixed local decode budget over time."""
    if not rows or limit < 1:
        return []
    candidates = []
    for i, row in enumerate(rows):
        text = row['text']
        if not 1 <= row['end'] - row['start'] <= 18:
            continue
        value = bool(DATE_EXPR.search(text) or quantities(text))
        term = bool(ACRONYM.search(text))
        action = bool(COMMITMENT.search(text) or DECIDED.search(text))
        overlap = row.get('uncertain_share', 0)
        if not (value or term or action or overlap or CHANGE.search(text)):
            continue
        score = 3 * value + 2 * term + 3 * action + 2 * bool(CHANGE.search(text)) + min(1, 3 * overlap)
        candidates.append((score, i))
    bins = set()
    chosen = []
    for _, i in sorted(candidates, key=lambda item: (-item[0], item[1])):
        slot = int(rows[i]['start'] * limit / max(1, rows[-1]['end']))
        if slot not in bins:
            bins.add(slot)
            chosen.append(i)
    if len(chosen) < limit:
        for _, i in sorted(candidates, reverse=True):
            if i not in chosen:
                chosen.append(i)
                if len(chosen) == limit:
                    break
    return sorted(chosen[:limit])


def disagreement(first, second):
    """Flag discrepancies, never substitute a second decoder's assertion for a fact."""
    if not second.strip():
        return ['no_speech']
    flags = []
    a, b = figures(first), figures(second)
    if (unsupported_quantities(first, second) or unsupported_quantities(second, first)
            or (a and b and a != b) or quantities(first) != quantities(second)):
        flags.append('number')
    if [m[0].replace(' ', '') for m in DATE.finditer(first)] != [m[0].replace(' ', '') for m in DATE.finditer(second)]:
        flags.append('date')
    if bool(NEGATIVE.search(first)) != bool(NEGATIVE.search(second)):
        flags.append('negation')
    if bool(OPEN.search(first)) != bool(OPEN.search(second)) or question(first) != question(second):
        flags.append('condition')
    if any(bool(cue.search(first)) != bool(cue.search(second)) for cue in (COMMITMENT, DECIDED, REVISION)):
        flags.append('commitment')
    if any(term.casefold() not in other.casefold().replace(' ', '') for a, other in ((first, second), (second, first))
           for term in ACRONYM.findall(a)):
        flags.append('term')
    return flags


def apply_checks(rows, texts, corrected):
    """Attach disagreements only to the matching, unedited transcription."""
    for ident, flags in corrected.get('audio_checks', {}).items():
        i = int(ident[1:]) - 1
        if flags and 0 <= i < len(rows) and texts[i] == corrected['texts'][i]:
            rows[i]['audio_check'] = flags


def terms(text):
    tokens = re.findall(r'[가-힣]{2,}|[a-z]{2,}[0-9]*', text.casefold())
    words = {re.sub(r'(?<=[가-힣]{2})(?:에서|으로|에게|까지|은|는|이|가|을|를|와|과|의|에|도|로)$', '', t) for t in tokens}
    return words - {'회의', '진행', '관련', '내용', '예정', '합니다', '대한', '확인', '필요', '검토', '미정', '기한', '담당', '작업', '방안', '변경', '결정', '정리', '계획', '문제', '사항', '다음', '이번', '위해', 'the', 'for', 'and'}


def prior_links(points, earlier):
    """Local-only candidate links. Earlier notes never enter the generation prompt."""
    index = [(item, terms(item['text'])) for item in earlier]
    freq = Counter(term for _, keys in index for term in keys)
    links = []
    for point in points:
        keys = terms(point['text'])
        matches = []
        for item, old in index:
            common = keys & old
            if len(common) < 2 or len(common) / max(1, min(len(keys), len(old))) < .4:
                continue
            score = sum(1 / freq[w] for w in common) * len(common) / len(keys | old)
            matches.append((score, item))
        if matches:
            item = max(matches, key=lambda x: (x[0], x[1]['date']))[1]
            links.append({'source': point['source'], 'date': item['date'], 'kind': item['kind'], 'job_id': item.get('job_id'),
                          'change': bool(CHANGE.search(point['text'])), 'text': item['text']})
    return links


def published(con, root, job):
    row = con.execute('''SELECT j.* FROM jobs j JOIN runs r ON r.run_id=j.current_run_id AND r.job_id=j.job_id
        WHERE j.job_id=? AND j.status='done' AND NOT j.legacy AND NOT j.exclude_requested
        AND NOT EXISTS(SELECT 1 FROM tombstones t WHERE t.sha256=j.sha256)
        AND NOT EXISTS(SELECT 1 FROM meta WHERE key='delete_local:'||j.job_id)''', (job,)).fetchone()
    if not row or not all(re.fullmatch('[a-zA-Z0-9_-]+', k) for k in (job, row['current_run_id'])):
        raise ValueError('unpublished meeting')
    directory = Path(root) / 'work' / job / 'runs' / row['current_run_id']
    if not notes.safe_path(Path(root), directory):
        raise ValueError('unsafe run')
    return row, directory


def earlier_items(con, root, before, vault):
    """Read only verified, earlier work notes still in the selected vault."""
    if vault.is_symlink() or not vault.is_dir():
        return
    for job, in con.execute('''SELECT job_id FROM jobs WHERE recorded_at < ? AND status='done' AND NOT legacy
            AND NOT exclude_requested ORDER BY recorded_at DESC LIMIT 100''', (before,)):
        try:
            row, folder = published(con, root, job)
            path = Path(row['note_path'])
            if (not notes.safe_path(vault, path) or path.suffix != '.md' or not path.is_file()
                    or path.stat().st_size > 16 << 20):
                continue
            meta = search._artifact(folder, 'classification.json')['meta']
            if meta.get('division') != 'work' or meta.get('type') not in ('meeting', 'brainstorm', 'status_update'):
                continue
            props, body = notes.parse_note(path.read_bytes())
            if (props.get('job_id') != job or props.get('source_sha256') != row['sha256']
                    or props.get('division') != 'work'):
                continue
            start, _ = notes.record_span(body)
            current = set(body[:start].decode().splitlines())
            heading = ''
            info = {'job_id': job, 'date': row['recorded_at'][:8]}
            for line in search._artifact(folder, 'summary.json')['text'].splitlines():
                if line.startswith('## '):
                    heading = line[3:].strip()
                elif (heading in ('결정 사항', '결정사항', '결정', 'Decisions') and CITATION.search(line)
                      and not any(w in line for w in ('확인', '미정', '잠정', 'Check source', 'Check numbers'))):
                    yield {**info, 'kind': '이전 결정 초안', 'text': CITATION.sub('', line).lstrip('-* ')}
            names = notes.task_names(con, job)
            for ident, text in con.execute('SELECT task_id,text FROM note_tasks WHERE job_id=?', (job,)):
                text = render.replace_speaker_names(text, names)
                if f'- [ ] {text} ^{ident.split(":")[-1]}' in current:
                    yield {**info, 'kind': '미체크 업무', 'text': re.sub(r'\[\[#\^t\d+[^]]*\]\]', '', text).strip()}
        except (OSError, KeyError, ValueError, TypeError, AttributeError):
            # Missing, edited or stale sources are not evidence.
            continue


def history_for(con, root, vault, row, meta, summary):
    """Match locally after generation. Never put earlier notes into a prompt or cache."""
    if meta.get('division') != 'work' or meta.get('type') not in ('meeting', 'brainstorm', 'status_update'):
        return []
    points = []
    review = False
    for line in summary.splitlines():
        if line.startswith('## '):
            review = line[3:].strip() in ('확인 필요', 'Review needed')
        match = CITATION.search(line)
        if not review and match and not any(w in line for w in ('근거 확인', '담당 확인', '숫자 확인', '원음 확인', 'Check source', 'Check numbers', 'Check audio')):
            points.append({'source': re.search(r't\d+', match[0])[0], 'text': CITATION.sub('', line)})
    if not points:
        return []
    return prior_links(points, earlier_items(con, root, row['recorded_at'], Path(vault)))
