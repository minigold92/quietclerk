"""Compare two summaries against the very same published speaker turns."""
import re

from quietclerk.meeting_review import history_for
from quietclerk.notes.quality import TASK
from quietclerk.postprocess import CITATION

IMPORTANT = {'결정', '보류', '할 일', '결정 사항', '결정사항', '합의·할 일', '확인 필요', '미해결',
             'Decisions', 'Tasks', 'Review needed', 'Open issues'}


def summary_items(summary, turns):
    heading = '요약'
    for line in summary.splitlines():
        line = line.strip()
        if line.startswith('## '):
            heading = line[3:].strip()
            continue
        if not line:
            continue
        ids = [int(n)-1 for block in CITATION.findall(line) for n in re.findall(r't(\d+)', block)]
        times = sorted({int(turns[i]['start']) for i in ids if 0 <= i < len(turns)})
        text = re.sub(r'^[-*]\s*(?:\[[xX ]\]\s*)?', '', CITATION.sub('', line)).strip()
        text = re.sub(r'\s+([.,!?])', r'\1', text)
        if not text:
            continue
        flags = []
        if not times or any(not 0 <= i < len(turns) for i in ids):
            flags.append('근거 시각 확인')
        if any(x in text for x in ('근거 확인', '담당 확인', '숫자 확인', 'Check source', 'Check numbers', '원음 확인', 'Check audio')):
            flags.append('확인 필요')
        yield {'kind': '할 일' if TASK.match(line) else heading, 'text': text, 'times': times, 'flags': flags,
               'source': f't{ids[0]+1}' if ids else None}


def report(con, settings, row, turns, meta, old, result, checks, sent, history):
    first = list(summary_items(old, turns))
    second = list(summary_items(result['text'], turns))
    for item in first:
        item.pop('source')  # candidates belong only to the newly generated draft
    links = history_for(con, settings['root'], settings['output'], row, meta, result['text']) if history else []
    counts = dict(minutes=round(row['duration_sec']/60), old_points=len(first), new_points=len(second),
                  checks=len(checks), disagreements=sum(bool(flags) for flags in checks.values()),
                  history=len(links), engine=result['engine'], external_text_to=sent)
    attention = [int(t['start']) for t in turns if t.get('audio_check')]
    return dict(old=first, new=second, counts=counts, links=links, attention=attention)
