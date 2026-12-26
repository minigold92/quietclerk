"""Contract v2 settings: QC environment > settings.toml > installation defaults.

load() returns an independent snapshot; never mutate it during a run. File values and
locked environment keys are retained for the settings UI. REC_* is not consulted.
Installation defaults live in root/installation.json, atomically initialized under
an advisory lock so separate tick processes share one cutoff, port and language.
Importing this module is read-only; only an explicit load() initializes a root.
"""
import copy
import fcntl
import json
import locale
import os
import re
import socket
import subprocess
import tempfile
import tomllib
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

ENV_KEYS = {'root': 'QC_ROOT', 'inbox': 'QC_INBOX', 'output': 'QC_OUTPUT',
            'since': 'QC_SINCE', 'min_duration_sec': 'QC_MIN_DURATION_SEC',
            'stable_sec': 'QC_STABLE_SEC', 'language.mode': 'QC_LANGUAGE',
            'providers.local_only': 'QC_LOCAL_ONLY', 'server.port': 'QC_PORT',
            'extra_inboxes': 'QC_EXTRA_INBOXES'}
MAX_EXTRA_INBOXES = 8
LIST_SEPARATOR = os.pathsep   # QC_EXTRA_INBOXES is a PATH-style list; a path with ':' in it can only be set in settings.toml
DEFAULTS = {'root': str(Path.home() / 'QuietClerk'), 'inbox': None, 'output': None, 'extra_inboxes': [],
            'since': '', 'min_duration_sec': 300, 'stable_sec': 60,
            'language.mode': 'auto', 'language.default': 'en', 'asr.model': 'cohere-nano', 'asr.beam_size': 4,
            'second_pass.model': 'off', 'second_pass.focused': False, 'review.history': False,
            'notes.output_language': 'same', 'providers.order': [],
            'providers.local_only': False, 'providers.consent': {},
            'providers.allow_unverified': [], 'providers.ollama.model': '',
            'providers.ollama.endpoint': 'http://127.0.0.1:11434',
            'providers.omp.profile': 'quietclerk', 'providers.codex.model': 'gpt-6.2-sol',
            'providers.codex.effort': 'low', 'providers.codex.speed': 'standard',
            'providers.parallel': 3,
            'server.port': 0, 'retention.wav_days': 7, 'ui.language': 'en',
            'updates.check': True, 'vocabulary.terms': [], 'vocabulary.replace': [],
            'summary.sections': {}, 'summary.instructions': '',
            'memo.enabled': False, 'memo.min_sec': 10, 'daily_note.path': '', 'alerts.stuck_hours': 12}
ASR_MODELS = ('cohere-nano', 'cohere-2', 'qwen3')   # first = default; roles and downloads are in backends.mlx
SECOND_PASS_MODELS = ('off', 'cohere-2', 'whisper')   # first = default
PROVIDERS = ('codex', 'claude', 'gemini', 'ollama', 'omp')


class SettingsError(ValueError):
    def __init__(self, field, error):
        self.field = field
        super().__init__(f'{field}: {error}')


def _flatten(data, prefix=''):
    result = {}
    for key, value in data.items():
        name = f'{prefix}.{key}' if prefix else key
        if name == 'providers.agy' or name.startswith('providers.agy.'):
            _validate(name, value)  # Reject even an empty removed-provider table.
        if isinstance(value, dict) and name not in ('asr.beam_size', 'providers.consent', 'vocabulary.terms',
                                                    'vocabulary.replace', 'summary.sections'):
            result.update(_flatten(value, name))
        else:
            result[name] = _validate(name, value) if name.startswith('vocabulary.') else value
    return {key: _validate(key, value) if key.startswith(('summary.', 'memo.', 'daily_note.', 'alerts.'))
            else value for key, value in result.items()}


def _vocabulary_text(key, value):
    # Same rule as backends.quality._term: any Unicode "other" character (controls, format
    # characters such as zero-width or bidi marks, private use, surrogates) is refused.
    if (not isinstance(value, str) or not 1 <= len(value.strip()) <= 40 or
            any(unicodedata.category(c).startswith('C') for c in value.strip())):
        raise SettingsError(key, 'expected 1–40 characters without control characters')
    return value.strip()


def _extra_inboxes(key, value):
    """Absolute, expanded, lexically normalized (never resolved, like `inbox`); the checks against the other
    folders need the whole configuration and run in load()."""
    if not isinstance(value, list):
        raise SettingsError(key, 'expected a list of paths')
    if len(value) > MAX_EXTRA_INBOXES:
        raise SettingsError(key, f'expected at most {MAX_EXTRA_INBOXES} folders')
    result = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise SettingsError(key, 'expected nonempty paths')
        path = Path(item.strip()).expanduser()
        if not path.is_absolute():
            raise SettingsError(key, f'expected absolute paths (or ~/...): {item}')
        if '..' in path.parts:
            raise SettingsError(key, f'expected no .. in paths: {item}')
        if str(path) in result:
            raise SettingsError(key, f'duplicate folder: {path}')
        result.append(str(path))
    return result


# What the engine keeps directly under `root`: a receiving folder must not be, or be inside, one of these (or a hidden
# folder there, like .venvs and .ops), nor `root` itself. A sibling such as <root>/inbox-interpreter is fine: the
# primary inbox is <root>/inbox by default and installations that adopted ~/rec keep every receiving folder there.
ENGINE_DIRS = ('archive', 'work', 'quarantine', 'logs', 'note-backups', 'app', 'src')


def _inside(path, base):
    """Whether `path` is `base` or below it, by the written path and by where each really points."""
    path, base = Path(path), Path(base)
    return path.is_relative_to(base) or path.resolve().is_relative_to(base.resolve())


def _engine_owned(path, root):
    """Whether `path` is `root`, or inside an engine folder (or hidden folder) directly under it (written path and real path)."""
    for candidate, base in ((Path(path), Path(root)), (Path(path).resolve(), Path(root).resolve())):
        if candidate.is_relative_to(base):
            parts = candidate.relative_to(base).parts
            if not parts or parts[0] in ENGINE_DIRS or parts[0].startswith('.'):
                return True
    return False


def _check_extra_inboxes(values):
    inbox = Path(values['inbox'])
    seen = []
    for item in values['extra_inboxes']:
        path = Path(item)
        if path == inbox or path.resolve() == inbox.resolve():
            raise SettingsError('extra_inboxes', f'same folder as the primary inbox: {item}')
        if _engine_owned(path, values['root']):
            raise SettingsError('extra_inboxes', f'a receiving folder must not be the data folder or one of its engine folders: {item}')
        if _inside(path, values['output']):
            raise SettingsError('extra_inboxes', f'a receiving folder must not be inside the notes folder: {item}')
        if any(path.resolve() == other.resolve() for other in seen):
            raise SettingsError('extra_inboxes', f'duplicate folder: {item}')
        seen.append(path)


def _validate(key, value):
    if (key.startswith('providers.agy') or
            (key in ('providers.order', 'providers.allow_unverified', 'providers.consent') and
             isinstance(value, (list, dict)) and 'agy' in value)):
        raise SettingsError(key, 'agy was removed: its tool execution cannot be disabled safely; choose a supported provider')
    if key not in DEFAULTS:
        raise SettingsError(key, 'unknown setting')
    default = DEFAULTS[key]
    if key == 'extra_inboxes':
        return _extra_inboxes(key, value)
    if key in ('root', 'inbox', 'output'):
        if not isinstance(value, str) or not value:
            raise SettingsError(key, 'expected a nonempty path')
        return str(Path(value).expanduser())
    if type(value) is not type(default):
        raise SettingsError(key, f'expected {type(default).__name__}')
    options = {'language.mode': ('auto', 'ko', 'en'), 'language.default': ('ko', 'en'),
               'notes.output_language': ('same', 'ko', 'en'), 'ui.language': ('ko', 'en')}
    if key in options and value not in options[key]:
        raise SettingsError(key, 'invalid language')
    if key == 'asr.model' and value not in ASR_MODELS:
        raise SettingsError(key, 'expected cohere-nano, cohere-2 or qwen3')
    if key == 'asr.beam_size' and not 1 <= value <= 8:
        raise SettingsError(key, 'expected a beam size of 1–8')
    if key == 'second_pass.model' and value not in SECOND_PASS_MODELS:
        raise SettingsError(key, 'expected off, cohere-2 or whisper')
    if key == 'summary.sections':
        types = {'meeting', 'status_update', 'presentation', 'lecture', 'one_on_one', 'brainstorm', 'other'}
        if set(value) - types:
            raise SettingsError(key, 'expected existing meeting types')
        result = {}
        for kind, headings in value.items():
            if not isinstance(headings, list) or not 1 <= len(headings) <= 12:
                raise SettingsError(key, 'expected 1–12 headings per type')
            result[kind] = [_vocabulary_text(key, heading) for heading in headings]
        return result
    if key in ('summary.instructions', 'daily_note.path'):
        value = value.strip()
        limit = 500 if key == 'summary.instructions' else 4096
        if len(value) > limit or any(unicodedata.category(c).startswith('C') for c in value):
            raise SettingsError(key, f'expected at most {limit} characters without control characters')
        if key == 'daily_note.path' and value:
            from .daily import template_path
            try:
                template_path(value, datetime(2000, 1, 1))
            except ValueError as exc:
                raise SettingsError(key, str(exc)) from exc
        return value
    if key == 'memo.min_sec' and not 5 <= value <= 299:
        raise SettingsError(key, 'expected 5–299 seconds')
    if key == 'alerts.stuck_hours' and not 1 <= value <= 168:
        raise SettingsError(key, 'expected 1–168 hours')
    if key.startswith('vocabulary.'):
        if len(value) > 200:
            raise SettingsError(key, 'expected at most 200 entries')
        if key == 'vocabulary.terms':
            return list(dict.fromkeys(_vocabulary_text(key, term) for term in value))
        result, seen = [], {}
        for row in value:
            if not isinstance(row, dict) or set(row) != {'from', 'to'}:
                raise SettingsError(key, 'expected {from, to} entries')
            source, target = (_vocabulary_text(key, row[field]) for field in ('from', 'to'))
            if source in seen and seen[source] != target:
                raise SettingsError(key, 'conflicting replacements')
            if source not in seen:
                result.append({'from': source, 'to': target})
            seen[source] = target
        return result
    if key == 'providers.codex.model' and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', value):
        raise SettingsError(key, 'expected a model ID starting with a letter or number, using only ASCII letters, digits, dots, underscores or hyphens')
    if key == 'providers.codex.speed' and value not in ('standard', 'fast'):
        raise SettingsError(key, 'expected standard or fast')
    if key == 'providers.parallel' and not 1 <= value <= 4:
        raise SettingsError(key, 'expected 1–4 parallel calls')
    if key == 'since':
        try:
            datetime.strptime(value, '%Y-%m-%d %H:%M')
        except ValueError as exc:
            raise SettingsError(key, 'expected YYYY-MM-DD HH:MM') from exc
    if type(value) is int and (value < 0 or (key == 'server.port' and not 1 <= value <= 65535)):
        raise SettingsError(key, 'out of range')
    if key in ('providers.order', 'providers.allow_unverified') and (
            any(not isinstance(x, str) or x not in PROVIDERS for x in value) or
            len(set(value)) != len(value)):
        raise SettingsError(key, 'expected distinct provider names')
    if key == 'providers.consent':
        for provider, fields in value.items():
            if provider not in PROVIDERS or not isinstance(fields, list) or any(
                    field not in ('transcript', 'source_name', 'project_list', 'vocabulary') for field in fields):
                raise SettingsError(key, 'expected provider field lists')
    return value


@dataclass(frozen=True)
class Settings:
    _values: dict
    file_values: dict
    environment_keys: frozenset
    path: Path

    def get(self, key):
        return copy.deepcopy(self._values[key])

    def snapshot(self):
        return copy.deepcopy(self._values)

    @property
    def root(self):
        return Path(self._values['root'])


def system_language():
    """'ko' or 'en' from the user's macOS language order, else the POSIX locale.

    The app and launchd children run without LANG, so the POSIX locale alone reports English on
    a Korean Mac (seen on the first real app install, 2026-11-11).
    """
    try:
        listed = subprocess.run(['/usr/bin/defaults', 'read', '-g', 'AppleLanguages'],
                                capture_output=True, text=True, timeout=5, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        listed = ''
    first = re.search(r'[A-Za-z]{2,3}', listed.partition('(')[2])
    code = first.group(0) if first else (locale.getlocale()[0] or '')
    return 'ko' if code.lower().startswith('ko') else 'en'


def _installation_defaults(root):
    root.mkdir(parents=True, exist_ok=True)
    path = root / 'installation.json'
    with (root / 'installation.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.exists():
            try:
                values = json.loads(path.read_text(encoding='utf-8'))
                return {key: _validate(key, values[key]) for key in
                        ('since', 'server.port', 'language.default', 'ui.language')}
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise SettingsError('installation', 'invalid persisted defaults') from exc
        language = system_language()
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        values = {'since': datetime.now().strftime('%Y-%m-%d %H:%M'), 'server.port': port,
                  'language.default': language, 'ui.language': language}
        fd, temporary = tempfile.mkstemp(prefix='.installation-', suffix='.part', dir=root)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump(values, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return values


def load(path=None, environ=None):
    env = dict(os.environ if environ is None else environ)
    # QC_SETTINGS selects the configuration file, not a persisted setting.
    root = Path(env.get('QC_ROOT', DEFAULTS['root'])).expanduser()
    path = Path(path or env.get('QC_SETTINGS', root / 'settings.toml')).expanduser()
    file_values = _flatten(tomllib.loads(path.read_text(encoding='utf-8'))) if path.is_file() else {}
    values = copy.deepcopy(DEFAULTS)
    for key, value in file_values.items():
        values[key] = _validate(key, value)
    locked = set()
    for key, name in ENV_KEYS.items():
        if name not in env:
            continue
        value = env[name]
        if key == 'extra_inboxes':
            value = [part for part in value.split(LIST_SEPARATOR) if part]
        elif type(DEFAULTS[key]) is int:
            try:
                value = int(value)
            except ValueError as exc:
                raise SettingsError(key, 'expected integer') from exc
        elif type(DEFAULTS[key]) is bool:
            if value.lower() not in ('true', 'false'):
                raise SettingsError(key, 'expected true or false')
            value = value.lower() == 'true'
        values[key] = _validate(key, value)
        locked.add(key)
    for key, suffix in (('inbox', 'inbox'), ('output', 'notes')):
        if values[key] is None:
            values[key] = str(Path(values['root']) / suffix)
    _check_extra_inboxes(values)
    if values['asr.model'] == values['second_pass.model'] == 'cohere-2':
        raise SettingsError('second_pass.model', 'Cohere 2 cannot be used for both passes')
    if values['daily_note.path']:
        # Only the template here: a vault that is briefly unavailable (sync, unmounted
        # disk) must not stop the service. Saving checks the vault (check_daily_note).
        from .daily import template_path
        try:
            template_path(values['daily_note.path'], datetime(2000, 1, 1))
        except (OSError, ValueError) as exc:
            raise SettingsError('daily_note.path', str(exc)) from exc
    defaults = _installation_defaults(Path(values['root']))
    for key, value in defaults.items():
        if key not in file_values and key not in locked:
            values[key] = value
    return Settings(values, copy.deepcopy(file_values), frozenset(locked), path)


def env_text(value):
    """A setting value as its QC_* environment variable spells it (lists are PATH-style)."""
    if isinstance(value, list):
        return LIST_SEPARATOR.join(map(str, value))
    return str(value).lower() if type(value) is bool else str(value)


def memo_mode(settings, duration):
    """A short recording is a memo only in this immutable settings snapshot."""
    return bool(settings.get('memo.enabled') and duration is not None and
                (settings.get('memo.min_sec') or 10) <= duration < settings.get('min_duration_sec'))


MAX_DURATION_SEC = 3 * 3600
MAX_BYTES = 1 << 30
CORRECT_CHUNK_TURNS = 60


def check_daily_note(values):
    """Full daily-note checks (enclosing vault, links) for a settings save."""
    if values.get('daily_note.path'):
        from .daily import destination
        try:
            destination(values, datetime(2000, 1, 1))
        except (OSError, ValueError) as exc:
            raise SettingsError('daily_note.path', str(exc)) from exc
