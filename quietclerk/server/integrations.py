"""Local setup observations and Syncthing REST adaptation; no silent fake state."""
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import tempfile
from dataclasses import asdict
from contextlib import closing
from datetime import datetime
from pathlib import Path

from .. import backfill, providers, store, syncthing
from ..providers import cli, decoy


def _last_seen(value):
    """Epoch seconds of Syncthing's lastSeen; 0 for a device that never connected (it reports 1970) or a bad value."""
    try:
        return max(0.0, datetime.fromisoformat(value).timestamp())
    except (TypeError, ValueError):
        return 0.0


class Syncthing:
    def __init__(self, settings, api=None):
        self.settings, self.api = settings, api or syncthing._api

    def pairing(self):
        status = self.api('GET', 'system/status', {})
        pending = self.api('GET', 'cluster/pending/devices', {}) or {}
        return {'device_id': status['myID'], 'qr_data': status['myID'],
                'pending': [{'device_id': key, **value} for key, value in pending.items()]}

    def approve(self, device_id):
        if not isinstance(device_id, str) or not re.fullmatch(r'[A-Z2-7]{7}(?:-[A-Z2-7]{7}){7}', device_id):
            raise ValueError('invalid Syncthing device ID')
        devices = self.api('GET', 'config/devices', {})
        if any(device['deviceID'] == device_id for device in devices):
            return False
        pending = self.api('GET', 'cluster/pending/devices', {}) or {}
        if device_id not in pending:
            raise ValueError('device is not pending approval')
        self.api('PUT', 'config/devices/' + device_id, {},
                 {'deviceID': device_id, 'name': pending[device_id].get('name', ''), 'addresses': ['dynamic']})
        return True

    def _inboxes(self):
        """The receiving folders as configured: the primary inbox, then each extra one."""
        return [Path(self.settings.get('inbox'))] + [Path(path) for path in self.settings.get('extra_inboxes')]

    def _shared(self, path, folders):
        resolved = path.resolve()
        return next((item for item in folders if Path(item['path']).expanduser().resolve() == resolved), None)

    def _state(self, path, folders, cache):
        """The Syncthing state of the folder that shares `path`: the same answer for every receiving folder."""
        folder = self._shared(path, folders)
        if folder is None:
            return {'state': 'not_shared', 'folder_id': None, 'phone_recordings': None,
                    'count_reason': 'remote_inventory_unavailable'}
        if 'connections' not in cache:
            cache['connections'] = self.api('GET', 'system/connections', {}).get('connections', {})
            cache['local'] = self.api('GET', 'system/status', {})['myID']
        connections = cache['connections']
        peers = [item['deviceID'] for item in folder.get('devices', [])]
        peers = [peer for peer in peers if peer != cache['local']]
        online = [peer for peer in peers if connections.get(peer, {}).get('connected')]
        extra = {}
        if not peers:
            state = 'not_shared'
        elif online:
            # Transport connectivity alone does not prove folder acceptance.
            # https://docs.syncthing.net/rest/db-completion-get.html
            accepted = any(self.api('GET', 'db/completion', {'device': peer, 'folder': folder['id']}).get('remoteState') == 'valid'
                           for peer in online)
            state = 'connected' if accepted else 'awaiting_acceptance'
        else:
            # Whether an offline phone accepted the folder is unknown; one that was never here has not.
            if 'seen' not in cache:
                cache['seen'] = self.api('GET', 'stats/device', {}) or {}
            last_seen = max(_last_seen(cache['seen'].get(peer, {}).get('lastSeen')) for peer in peers)
            state = 'disconnected' if last_seen else 'awaiting_acceptance'
            if last_seen:
                extra = {'last_seen': last_seen}
        return {'state': state, 'folder_id': folder['id'], 'phone_recordings': None,
                'count_reason': 'remote_inventory_unavailable'} | extra

    def folder(self):
        """The primary inbox's state, plus `extra`: one entry per extra inbox with its path, whether it exists
        on this Mac and the same state fields (a folder Syncthing does not share is `not_shared`)."""
        folders = self.api('GET', 'config/folders', {})
        primary, *extras = self._inboxes()
        cache = {}
        state = self._state(primary, folders, cache)
        return state | {'extra': [{'path': str(path), 'exists': path.is_dir()} | self._state(path, folders, cache)
                                  for path in extras]}

    def backlog(self):
        """Recordings Syncthing has not delivered yet, as [{name, folder}] (folder: the configured path), the primary
        inbox first. A folder Syncthing does not share has none; the same name in two folders is two entries."""
        folders = self.api('GET', 'config/folders', {})
        items = []
        for path in self._inboxes():
            folder = self._shared(path, folders)
            if folder is None:
                continue
            needed = self.api('GET', 'db/need', {'folder': folder['id']})
            names = {entry['name'] for group in ('progress', 'queued', 'rest')
                     for entry in needed.get(group, []) if backfill.valid_name(entry.get('name'))}
            items += [{'name': name, 'folder': str(path)} for name in sorted(names)]
        return items


def extra_folders(settings):
    """The extra receiving folders and whether each exists on this Mac; needs no Syncthing."""
    return [{'path': path, 'exists': Path(path).is_dir()} for path in settings.get('extra_inboxes')]


def provider_status(settings, registry=providers.registry):
    items = []
    for name, provider in registry(settings.snapshot()).items():
        status = provider.status()
        items.append({'name': name, **asdict(status), 'endpoint_class': provider.endpoint_class(),
                      'tool_check': getattr(provider, 'last_check', None)})
    return items


# omp's isolated profiles have no login-state probe; opening a picker would leave setup waiting forever.
LOGIN_ARGS = {'codex': ('login',), 'claude': ()}


def _open_login_terminal(exe, args, env):
    folder = Path(tempfile.mkdtemp(prefix='quietclerk-login-'))
    script = folder / 'Login.command'
    try:
        # LaunchServices opens a file, never an interpolated AppleScript. The private script
        # unlinks itself before launch; quote the absolute CLI path and each fixed argument.
        script.write_text('#!/bin/sh\n/bin/rm -f -- "$0"\n/bin/rmdir -- "${0%/*}"\ncd /\n'
                          + ''.join(f'export {key}={shlex.quote(value)}\n' for key, value in env.items())
                          + f'exec {shlex.join([exe, *args])}\n', encoding='utf-8')
        script.chmod(0o700)
        subprocess.run(['/usr/bin/open', '-b', 'com.apple.Terminal', str(script)], check=True, timeout=10,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        shutil.rmtree(folder, ignore_errors=True)
        raise


def login_provider(settings, name, registry):
    if name not in registry(settings.snapshot()):
        raise KeyError(name)
    if name not in LOGIN_ARGS:
        return {'reason': 'no_login'}, 400
    if platform.system() != 'Darwin':
        return {'reason': 'terminal_failed'}, 500
    exe = cli.resolved_executable(name)
    if exe is None:
        return {'reason': 'not_installed'}, 409
    args = LOGIN_ARGS[name]
    env = cli.environment()
    try:
        _open_login_terminal(exe, args, {key: env[key] for key in ('PATH', 'CODEX_HOME') if key in env})
    except (OSError, subprocess.SubprocessError):
        return {'reason': 'terminal_failed'}, 500
    return {'opened': True, 'command': ' '.join((name, *args))}, 202


def check_provider(settings, name, registry=providers.registry, notify=None, latest=None):
    available = registry(settings.snapshot())
    if name not in available:
        raise KeyError(name)
    provider = available[name]
    try:
        with providers.execution_slot(provider, blocking=False):
            response = _check_provider(settings, provider, available, notify, registry, latest)
    except providers.Busy:
        return {'ok': False, 'reason': 'busy', 'sent_fields': [], 'endpoint_class': 'unknown'}
    if response['ok']:
        with closing(store.connect(settings.root / 'state.sqlite3')) as con:
            providers.release_resolved_blocks(con, settings, available, authenticated={name})
    return response


def _check_provider(settings, provider, available, notify, registry, latest):
    status, endpoint = provider.status(), provider.endpoint_class()
    # An unverified version of a provider with a decoy test is verified by that test, here as in the background.
    testable = status.tool_block == 'unverified' and hasattr(provider, 'tool_check') and bool(status.version)
    if ('transcript' not in settings.get('providers.consent').get(provider.name, []) or
            (settings.get('providers.local_only') and endpoint != 'local') or
            not status.installed or status.logged_in is False or
            (status.tool_block != 'verified' and not testable and not (
                status.tool_block == 'unverified' and provider.name in settings.get('providers.allow_unverified')))):
        return {'ok': False, 'reason': 'consent_or_provider_policy', 'sent_fields': [],
                'endpoint_class': endpoint}
    report = None
    if testable:
        check = decoy.verify(settings.snapshot(), provider.name, source='manual', notify=notify, available=available,
                             registry_fn=registry, latest=latest)
        if check is None:
            return {'ok': False, 'reason': 'busy', 'sent_fields': [], 'endpoint_class': endpoint}
        report = {'version': check.version, 'checked_at': check.checked_at, 'passed': check.passed,
                  'reason': check.reason, 'events': check.events, 'source': 'manual', 'transient': check.transient}
        if not check.passed:
            return {'ok': False, 'reason': 'tool_check_failed:' + check.reason, 'sent_fields': [], 'synthetic': True,
                    'endpoint_class': endpoint, 'tool_check': report}
    # Never accept user text for a setup probe, even when the caller sends it.
    result = provider.complete('Synthetic transcript: Alice says hello. Reply with OK only.', timeout=30)
    response = {'ok': bool(result.text.strip()), 'sent_fields': ['transcript'], 'synthetic': True,
                'endpoint_class': result.endpoint_class}
    return response | {'tool_check': report} if report else response


def checks(root):
    memory = None
    if platform.system() == 'Darwin':
        memory = int(subprocess.check_output(['/usr/sbin/sysctl', '-n', 'hw.memsize'], timeout=5))
    elif hasattr(os, 'sysconf'):
        memory = os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES')
    return {'chip': platform.machine(), 'supported': platform.system() == 'Darwin' and platform.machine() == 'arm64',
            'memory_bytes': memory, 'disk_free_bytes': shutil.disk_usage(root).free,
            'ffmpeg': {'installed': bool(shutil.which(os.environ.get('QC_FFMPEG', 'ffmpeg'))), 'remedy': 'brew install ffmpeg'},
            'uv': {'installed': bool(shutil.which(os.environ.get('QC_UV', 'uv'))), 'remedy': 'brew install uv'}}


def vaults(home=None):
    path = (Path(home) if home is not None else Path.home()) / 'Library/Application Support/obsidian/obsidian.json'
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding='utf-8'))
    return [{'path': item['path'], 'exists': Path(item['path']).is_dir()}
            for item in data.get('vaults', {}).values() if isinstance(item.get('path'), str)]
