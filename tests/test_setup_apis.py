"""Exercise authenticated setup endpoints without opening a terminal or contacting the Hub."""
import json
import shlex
import shutil
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator
from starlette.testclient import TestClient

from quietclerk import config, models, store
from quietclerk.backends.mlx import MODELS, MODEL_REVISIONS, SNAPSHOT_FILES
from quietclerk.bootstrap_file import read_bootstrap
from quietclerk.providers import cli
from quietclerk.serve import Runtime
from quietclerk.server import create_app, integrations

MODELS_URL = '/api/setup/models'
DOWNLOAD_URL = MODELS_URL + '/download'


def valid_response(endpoint, response):
    schema = json.loads(Path('quietclerk/server/schema.json').read_text())
    name = schema['x-endpoints'][endpoint][str(response.status_code)]
    Draft202012Validator(schema | {'$ref': '#/$defs/' + name}).validate(response.json())


@pytest.fixture
def api(tmp_path, monkeypatch):
    # Use an isolated data root and no running scheduler/monitor. Tests can move the executor's queue forward.
    settings_path = tmp_path / 'settings.toml'
    settings_path.write_text('[ui]\nlanguage = "en"\n')
    settings = config.load(settings_path, environ={'QC_ROOT': str(tmp_path)})
    runtime = Runtime(settings, support=tmp_path / 'support')
    app = create_app(runtime, start_runtime=False)
    base = f'http://127.0.0.1:{settings.get("server.port")}'
    with TestClient(app, base_url=base) as client:
        assert client.get(MODELS_URL).status_code == 401
        token = read_bootstrap(runtime.support)['token']
        response = client.post('/api/session', json={'token': token}, headers={'Origin': base})
        assert response.status_code == 204
        client.headers.update({'Origin': base, 'X-CSRF-Token': response.headers['X-CSRF-Token']})
        yield client, runtime


@pytest.fixture
def terminal(tmp_path, monkeypatch):
    monkeypatch.setattr(integrations.platform, 'system', lambda: 'Darwin')
    exe = tmp_path / "binary with ' and ; symbols"
    exe.touch(mode=0o700)
    shim = tmp_path / 'codex'
    shim.symlink_to(exe)
    monkeypatch.setattr(cli, 'executable', lambda name: str(shim) if name in ('codex', 'claude') else None)
    commands = []

    def launch(args, **kwargs):
        assert args[:3] == ['/usr/bin/open', '-b', 'com.apple.Terminal']
        assert kwargs['check'] and kwargs['timeout'] > 0
        script = Path(args[3])
        assert stat.S_IMODE(script.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(script.stat().st_mode) == 0o700
        commands.append(shlex.split(script.read_text().splitlines()[-1]))
        script.unlink()
        script.parent.rmdir()

    monkeypatch.setattr(integrations.subprocess, 'run', launch)
    return exe, commands


def test_login_allowlist_ignores_body_and_reuses_settings_security(api, terminal):
    client, _ = api
    exe, commands = terminal
    path = '/api/providers/codex/login'
    attack = {'command': 'different-binary', 'args': ['arbitrary flag'], 'name': 'claude'}
    assert client.post(path, json=attack, headers={'Origin': 'https://not-local.example'}).status_code == 403
    assert client.post(path, headers={'X-CSRF-Token': 'invalid'}).status_code == 403
    assert commands == []
    for _ in range(2):
        response = client.post(path, json=attack, headers={'Idempotency-Key': 'one-window'})
        assert response.status_code == 202
        assert response.json() == {'opened': True, 'command': 'codex login'}
        valid_response('POST /api/providers/{name}/login', response)
    assert commands == [['exec', str(exe), 'login']]
    response = client.post('/api/providers/claude/login')
    assert response.status_code == 202 and response.json()['command'] == 'claude'
    assert commands[-1] == ['exec', str(exe)]


@pytest.mark.parametrize(('name', 'code', 'reason'), [
    ('ollama', 400, 'no_login'), ('omp', 400, 'no_login'),
    ('unknown', 404, None), ('codex', 409, 'not_installed'),
])
def test_login_rejects_unsupported_and_missing_providers(api, terminal, monkeypatch, name, code, reason):
    client, _ = api
    monkeypatch.setattr(cli, 'executable', lambda _: None)
    response = client.post(f'/api/providers/{name}/login')
    assert response.status_code == code
    if reason:
        assert response.json() == {'reason': reason}
    valid_response('POST /api/providers/{name}/login', response)
    assert terminal[1] == []


def test_login_terminal_failure_does_not_leak_exception(api, terminal, monkeypatch, caplog):
    client, _ = api
    path = '/api/providers/codex/login'
    monkeypatch.setattr(integrations.platform, 'system', lambda: 'Linux')
    response = client.post(path)
    assert response.status_code == 500
    assert response.json() == {'reason': 'terminal_failed'} and terminal[1] == []
    monkeypatch.setattr(integrations.platform, 'system', lambda: 'Darwin')
    attempted = []

    def failed(args, **kwargs):
        attempted.append(Path(args[-1]))
        raise subprocess.CalledProcessError(1, args, stderr='private detail')

    monkeypatch.setattr(integrations.subprocess, 'run', failed)
    response = client.post(path)
    assert response.status_code == 500
    assert response.json() == {'reason': 'terminal_failed'} and 'private detail' not in caplog.text
    assert len(attempted) == 1 and not attempted[0].parent.exists()
    valid_response('POST /api/providers/{name}/login', response)


@pytest.fixture
def hub(tmp_path, monkeypatch):
    cache = tmp_path / 'hub'
    state = SimpleNamespace(free=20_000_000_000, downloads=[], before_complete=lambda repo: None)

    def repo_path(repo):
        return cache / ('models--' + repo.replace('/', '--'))

    def snapshot_path(repo):
        return repo_path(repo) / 'snapshots' / MODEL_REVISIONS[repo]

    def present(repo):
        path = snapshot_path(repo)
        path.mkdir(parents=True, exist_ok=True)
        for name in SNAPSHOT_FILES[repo]:
            file = path / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.touch()

    def blob(repo, name, size):
        directory = repo_path(repo) / 'blobs'
        directory.mkdir(parents=True, exist_ok=True)
        (directory / name).write_bytes(b'x' * size)

    def download(repo, *, revision, local_files_only=False, **kwargs):
        assert revision == MODEL_REVISIONS[repo]
        path = repo_path(repo) / 'snapshots' / revision
        if local_files_only:
            if not path.exists():
                raise OSError('no snapshot')
        else:
            state.downloads.append(repo)
            state.before_complete(repo)
            present(repo)
        return str(path)

    monkeypatch.setitem(sys.modules, 'huggingface_hub', SimpleNamespace(snapshot_download=download))
    monkeypatch.setitem(sys.modules, 'huggingface_hub.constants', SimpleNamespace(HF_HUB_CACHE=str(cache)))
    monkeypatch.setattr(models.shutil, 'disk_usage', lambda _: SimpleNamespace(free=state.free))
    state.present, state.blob, state.snapshot_path = present, blob, snapshot_path
    return state


def test_setup_models_reads_only_selected_local_snapshots(api, hub):
    client, _ = api
    hub.present(MODELS['diarize'])
    hub.present(MODELS['cohere_2'])  # not selected
    response = client.get(MODELS_URL)
    assert response.status_code == 200
    status = response.json()
    assert status['items'] == [
        {'role': role, 'repo': MODELS[role], 'present': role == 'diarize', 'bytes': models.ROLE_BYTES[role]}
        for role in ('diarize', 'whisper', 'cohere_nano')
    ]
    assert status['missing_bytes'] == models.ROLE_BYTES['whisper'] + models.ROLE_BYTES['cohere_nano']
    assert status['download'] == {'state': 'idle', 'done_bytes': 0, 'total_bytes': 0, 'error': None}
    valid_response('GET /api/setup/models', response)
    assert client.put('/api/settings', json={'asr.model': 'qwen3', 'second_pass.model': 'cohere-2'}).status_code == 200
    changed = client.get(MODELS_URL).json()
    assert [item['role'] for item in changed['items']] == ['diarize', 'asr', 'aligner', 'whisper', 'cohere_2']
    assert changed['items'][-1]['present'] and hub.downloads == []


def test_settings_refuse_duplicate_cohere_2_passes_without_saving(api):
    client, runtime = api
    original = runtime.settings.path.read_bytes()
    response = client.put('/api/settings', json={'asr.model': 'cohere-2', 'second_pass.model': 'cohere-2'})
    assert response.status_code == 400
    assert response.json() == {'field': 'second_pass.model', 'error': 'second_pass.model: Cohere 2 cannot be used for both passes'}
    assert runtime.settings.path.read_bytes() == original
    assert client.put('/api/settings', json={'asr.model': 'cohere-2'}).status_code == 200
    assert client.put('/api/settings', json={'second_pass.model': 'cohere-2'}).status_code == 400
    assert client.get('/api/settings').json()['effective']['second_pass.model'] == 'off'
    assert client.put('/api/settings', json={'asr.model': 'cohere-nano', 'second_pass.model': 'cohere-2'}).status_code == 200
    assert client.put('/api/settings', json={'asr.model': 'cohere-2'}).status_code == 400
    assert client.put('/api/settings', json={'asr.model': 'cohere-2', 'second_pass.model': 'off'}).status_code == 200


def test_setup_downloads_an_incomplete_pinned_snapshot(api, hub):
    client, runtime = api
    for role in ('diarize', 'whisper', 'cohere_2'):
        hub.present(MODELS[role])
    missing = MODELS['cohere_2']
    snapshot = hub.snapshot_path(missing)
    # A complete snapshot at another revision does not count.
    shutil.copytree(snapshot, snapshot.parent / ('a' * 40))
    (snapshot / 'README.md').unlink()
    assert client.put('/api/settings', json={'asr.model': 'cohere-2'}).status_code == 200
    status = client.get(MODELS_URL).json()
    assert [item['role'] for item in status['items'] if not item['present']] == ['cohere_2']
    assert status['missing_bytes'] == models.ROLE_BYTES['cohere_2']
    assert client.post(DOWNLOAD_URL).status_code == 202
    drain(runtime)
    assert hub.downloads == [missing]
    assert (snapshot / 'README.md').is_file()
    assert client.get(MODELS_URL).json()['missing_bytes'] == 0


def drain(runtime):
    with closing(store.connect(runtime.db)) as con:
        runtime._run_maintenance(con)


def test_concurrent_download_posts_share_one_queued_download_and_progress(api, hub):
    client, runtime = api
    missing = MODELS['whisper']
    hub.present(MODELS['diarize'])
    hub.present(MODELS['cohere_nano'])
    started, proceed = Event(), Event()

    def download_started(repo):
        hub.blob(repo, 'partial.incomplete', 32)
        started.set()
        assert proceed.wait(5)

    hub.before_complete = download_started
    with ThreadPoolExecutor(3) as workers:
        pending = [workers.submit(client.post, DOWNLOAD_URL) for _ in range(2)]
        for post in pending:
            response = post.result(5)
            assert response.status_code == 202 and response.json() == {'state': 'running'}
            valid_response('POST /api/setup/models/download', response)
        assert hub.downloads == []  # download waits for the executor's turn, rather than racing an active recording
        worker = workers.submit(drain, runtime)
        try:
            assert started.wait(5)
            status = client.get(MODELS_URL).json()['download']
            assert status == {'state': 'running', 'done_bytes': 32, 'total_bytes': models.ROLE_BYTES['whisper'], 'error': None}
        finally:
            proceed.set()
        worker.result(5)
    assert hub.downloads == [missing]
    status = client.get(MODELS_URL).json()
    assert status['missing_bytes'] == 0 and all(item['present'] for item in status['items'])
    assert status['download'] == {'state': 'done', 'done_bytes': models.ROLE_BYTES['whisper'],
                                  'total_bytes': models.ROLE_BYTES['whisper'], 'error': None}


def test_setup_download_reserves_working_space(api, hub):
    client, runtime = api
    need = sum(models.ROLE_BYTES[role] for role in ('diarize', 'whisper', 'cohere_nano')) + models.WORKING_BYTES
    hub.free = need - 1
    response = client.post(DOWNLOAD_URL)
    assert response.status_code == 409
    assert response.json() == {'reason': 'disk_low', 'need_bytes': need, 'free_bytes': need - 1}
    valid_response('POST /api/setup/models/download', response)
    drain(runtime)
    assert hub.downloads == [] and client.get(MODELS_URL).json()['download']['state'] == 'idle'


def test_setup_download_rechecks_space_when_executor_starts(api, hub):
    client, runtime = api
    assert client.post(DOWNLOAD_URL).status_code == 202
    hub.free = 0
    drain(runtime)
    download = client.get(MODELS_URL).json()['download']
    assert download['state'] == 'failed' and 'Free up space' in download['error']
    assert hub.downloads == []


def test_setup_download_failure_is_safe_and_partial_snapshot_is_retried(api, hub, caplog):
    client, runtime = api
    for role in ('whisper', 'cohere_nano'):
        hub.present(MODELS[role])
    repo = MODELS['diarize']

    def fail(repo):
        hub.present(repo)
        (hub.snapshot_path(repo) / 'model.safetensors').unlink()
        raise RuntimeError('private detail')

    hub.before_complete = fail
    assert client.post(DOWNLOAD_URL).status_code == 202
    drain(runtime)
    failure = client.get(MODELS_URL).json()
    assert failure['missing_bytes'] == models.ROLE_BYTES['diarize']
    assert failure['download']['state'] == 'failed' and 'try again' in failure['download']['error']
    assert 'private detail' not in json.dumps(failure) + caplog.text
    hub.before_complete = lambda _: None
    assert client.post(DOWNLOAD_URL).status_code == 202
    drain(runtime)
    assert client.get(MODELS_URL).json()['download']['state'] == 'done'
    assert hub.downloads == [repo, repo]
