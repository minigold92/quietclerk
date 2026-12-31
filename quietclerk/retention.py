"""What the engine deletes and backs up by itself (contract 9.3). Runs between jobs on the executor thread.

Only the converted WAV of finished meetings is ever deleted. The recording copy it was made from stays in
archive/, so a later run converts it again.
"""
import os
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from . import artifacts

BACKUPS = 3
BACKUP_INTERVAL = 86400


def delete_old_wavs(con, settings, now=None):
    """Delete the WAV files of meetings whose note was last written more than retention.wav_days ago."""
    limit = (time.time() if now is None else now) - settings.get('retention.wav_days') * 86400
    work = settings.root / 'work'
    deleted = 0
    for row in con.execute('''SELECT job_id,archive_path,sha256 FROM jobs WHERE status='done' AND active_run_id IS NULL
                              AND archive_path IS NOT NULL
                              AND (SELECT max(updated_at) FROM publications
                                   WHERE publications.job_id=jobs.job_id AND state='committed') < ?''', (limit,)).fetchall():
        runs = work / row['job_id'] / 'runs'
        if runs.resolve() != work.resolve() / row['job_id'] / 'runs':
            continue   # a link leads out of the engine's own folder
        wavs = [wav for wav in runs.glob('*/audio.wav') if not wav.parent.is_symlink()]
        source = Path(row['archive_path'])
        # Only while the very recording is there to convert again; a damaged copy makes the WAV the last good audio.
        if not wavs or not source.is_file() or artifacts.sha256(source) != row['sha256']:
            continue
        for wav in wavs:
            wav.unlink()
            artifacts.metadata(wav).unlink(missing_ok=True)
            deleted += 1
    return deleted


def _backups(root):
    """The engine's own copies, newest first; a copy someone named differently is theirs."""
    found = {int(m[1]): p for p in root.iterdir() if (m := re.fullmatch(r'state\.sqlite3\.bak-(\d+)', p.name)) and p.is_file()}
    return [(stamp, found[stamp]) for stamp in sorted(found, reverse=True)]


def back_up(con, settings, now=None):
    """One copy of the database a day, the newest BACKUPS kept. Same names as the copy made by the v1 migration."""
    now = time.time() if now is None else now
    earlier = _backups(settings.root)
    if earlier and now - earlier[0][0] / 1e9 < BACKUP_INTERVAL:
        return None
    target = settings.root / f'state.sqlite3.bak-{int(now * 1e9)}'
    part = target.with_name(target.name + '.part')
    try:
        os.close(os.open(part, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600))
        with closing(sqlite3.connect(part)) as copy:
            con.backup(copy)
            if copy.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise sqlite3.DatabaseError('unreadable backup')
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
    for _, old in _backups(settings.root)[BACKUPS:]:
        old.unlink(missing_ok=True)
    return target
