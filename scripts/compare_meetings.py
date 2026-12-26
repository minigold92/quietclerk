"""Generate private comparisons with the same summary path as QuietClerk.

Run with the engine Python: scripts/compare_meetings.py --root ROOT --job ID
--output NEW_DIRECTORY --use-configured-provider [--history]. The last switch
adds local references, never model input. The provider switch explicitly allows
the configured, consented engines to receive corrected text for the selected jobs.
No production job, note or transcript is changed.
"""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from quietclerk import config, executor, meeting_review, overrides, providers, search, store
from quietclerk.language import processing_language
from quietclerk.stages import text


def connect(root):
    db = root / 'state.sqlite3'
    if not stat.S_ISREG(db.lstat().st_mode) or db.stat().st_uid != os.getuid():
        raise ValueError('unsafe database')
    con = sqlite3.connect(db.as_uri() + '?mode=ro', uri=True, timeout=2)
    con.row_factory = sqlite3.Row
    con.execute('PRAGMA query_only=ON')
    return con


def sample(con, settings, job):
    root = Path(settings['root'])
    row, directory = meeting_review.published(con, root, job)
    turns = search._artifact(directory, 'turns.json')
    corrected = search._artifact(directory, 'corrected.json')
    meta = search._artifact(directory, 'classification.json')['meta']
    old = search._artifact(directory, 'summary.json')['text']
    detection = search._artifact(directory, 'language.json')
    if (meta.get('division') != 'work' or not isinstance(old, str) or not turns
            or len(turns) != len(corrected['texts'])):
        raise ValueError('expected a published work meeting')
    turns, texts, _, _ = overrides.read_view(con, row, turns, corrected['texts'])
    # Speaker confirmations are display-only. Never put them in a model prompt.
    meeting_review.apply_checks(turns, texts, corrected)
    lang = settings['notes.output_language']
    if lang == 'same':
        lang = processing_language(settings, detection, row['language_override'])
    return row, turns, texts, meta, old, lang, corrected.get('audio_checks', {})


def compare(con, settings, selected, history):
    from meeting_comparison import report
    row, turns, texts, meta, old, lang, checks = selected
    job = row['job_id']
    root = Path(settings['root'])

    class ComparisonContext(executor.Context):
        def checkpoint(self):
            current, _ = meeting_review.published(con, root, job)
            if (current['current_run_id'], current['updated_at']) != (row['current_run_id'], row['updated_at']):
                raise executor.Excluded()

    # The normal provider router records every attempt, including fallbacks. Keep
    # that audit isolated from the published run and disclose the sending engines.
    with closing(store.connect(':memory:')) as audit:
        store.add_job(audit, job, row['sha256'], row['source_name'], row['archive_path'],
                      row['duration_sec'], recorded_at=row['recorded_at'])
        claimed = store.claim(audit, 'comparison', settings)
        ctx = ComparisonContext(audit, claimed, 'comparison', settings, claimed['active_run_id'], root,
                                current_stage='summarize')
        result = text.summarize_meeting(ctx, turns, texts, meta, lang)
        ctx.checkpoint()
        sent = providers.external_text_to(store.provenance_rows(audit, ctx.run_id))
    return report(con, settings, row, turns, meta, old, result, checks, sent, history)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path)
    parser.add_argument('--job', action='append', required=True)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--history', action='store_true')
    parser.add_argument('--use-configured-provider', action='store_true', required=True)
    args = parser.parse_args()
    if len(args.job) > 5 or len(set(args.job)) != len(args.job):
        parser.error('choose up to five different meetings')
    root = args.root.resolve(strict=True)
    os.umask(0o077)
    from comparison_view import render
    with closing(connect(root)) as con:
        settings = config.load(root / 'settings.toml', environ={**os.environ, 'QC_ROOT': str(root)}).snapshot()
        selected = [sample(con, settings, job) for job in args.job]
        args.output.mkdir(mode=0o700)
        meetings = [compare(con, settings, item, args.history) for item in selected]
        page = render(meetings)
        for row, *_ in selected:
            current, _ = meeting_review.published(con, root, row['job_id'])
            if (current['current_run_id'], current['updated_at']) != (row['current_run_id'], row['updated_at']):
                raise executor.Excluded()
        with (args.output / 'comparison.html').open('x', encoding='utf-8') as stream:
            stream.write(page)
        print(json.dumps([m['counts'] for m in meetings]))


if __name__ == '__main__':
    try:
        main()
    except (executor.Blocked, executor.Excluded, executor.StageFailure, providers.ProviderError,
            OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        # Provider errors may contain output. Do not print the response or transcript.
        sys.exit('Comparison stopped: ' + type(exc).__name__)
