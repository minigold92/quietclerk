"""Offline setup status and one download task on the recording executor."""
import errno
import os
from threading import Lock

from .. import models
from ..backends import ModelMissing
from ..backends.mlx import model_snapshot

ERRORS = {
    'download_failed': ('모델을 받지 못했어요. 인터넷 연결을 확인하고 다시 시도해 주세요.',
                        'Could not download the models. Check your internet connection and try again.'),
    'disk_low': ('모델을 받을 공간이 부족해요. 공간을 비우고 다시 시도해 주세요.',
                 'There is not enough space to download the models. Free up space and try again.'),
}


def _blob_bytes(directory):
    # Approximation: the Hub grows .incomplete files under blobs, then renames them in place.
    # Count blobs once, not their symlinks in the snapshot. Other downloads can share these blobs.
    total = 0
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                try:
                    total += entry.stat(follow_symlinks=False).st_size
                except FileNotFoundError:
                    pass  # a blob was renamed after scandir saw its old name
    except FileNotFoundError:
        pass  # this repo has not started downloading yet
    return total


class ModelDownloads:
    def __init__(self, submit):
        self._submit = submit
        self._lock = Lock()
        self._state = 'idle'
        self._done = self._total = 0
        self._error = self._transfer = None

    def _items(self, settings):
        roles = models.required_roles(settings.get('asr.model'), settings.get('second_pass.model'))
        items = []
        for role in roles:
            repo = models.MODELS[role]
            try:
                model_snapshot(repo)
                present = True
            except ModelMissing:
                present = False
            items.append({'role': role, 'repo': repo, 'present': present, 'bytes': models.ROLE_BYTES[role]})
        return items

    def snapshot(self, settings):
        with self._lock:
            items = self._items(settings)
            done = self._done
            if self._transfer:
                blobs, start_bytes, size = self._transfer
                done += min(size, max(0, _blob_bytes(blobs) - start_bytes))
            error = ERRORS[self._error][settings.get('ui.language') == 'en'] if self._error else None
            return {'items': items, 'missing_bytes': sum(item['bytes'] for item in items if not item['present']),
                    'download': {'state': self._state, 'done_bytes': done, 'total_bytes': self._total, 'error': error}}

    def start(self, settings):
        accepted = {'state': 'running'}, 202
        with self._lock:
            if self._state == 'running':
                return accepted
            cache = models.cache_root()
            missing = {item['repo']: item['bytes'] for item in self._items(settings) if not item['present']}
            total = sum(missing.values())
            need = total + models.WORKING_BYTES
            free = models.cache_free(cache)
            if free < need:
                return {'reason': 'disk_low', 'need_bytes': need, 'free_bytes': free}, 409
            self._state = 'running' if missing else 'done'
            self._done, self._total, self._error = 0, total, None
            if missing:
                # Use the same executor queue as other maintenance: the current recording finishes
                # first, and a new claim (or update) cannot race the download for disk bandwidth.
                self._submit(lambda _: self._download(cache, missing, need))
            return accepted

    def _download(self, cache, missing, need):
        error = None
        try:
            # A recording could have consumed the free space while this task waited its turn.
            if models.cache_free(cache) < need:
                error = 'disk_low'
                return
            for repo, size in missing.items():
                blobs = cache / ('models--' + repo.replace('/', '--')) / 'blobs'
                with self._lock:
                    self._transfer = blobs, _blob_bytes(blobs), size
                models.fetch_snapshot(repo, max_workers=1)
                model_snapshot(repo)
                with self._lock:
                    self._transfer = None
                    self._done += size
        except Exception as exc:
            # Hub/network/filesystem failures must not escape the task or expose URLs or local paths.
            error = 'disk_low' if isinstance(exc, OSError) and exc.errno == errno.ENOSPC else 'download_failed'
        finally:
            with self._lock:
                self._transfer = None
                self._error = error
                self._state = 'failed' if error else 'done'
