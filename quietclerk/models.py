"""Download the pinned MLX models the chosen transcription models need: python -m quietclerk.models prefetch."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tomllib

from . import config
from .backends import ModelMissing
from .backends.mlx import MODELS, MODEL_REVISIONS, DEFAULT_ASR, DEFAULT_SECOND_PASS, model_snapshot, required_roles

# Same decimal 2 GB floor as the engine's processing-space contract.
WORKING_BYTES = 2_000_000_000
# Conservative upper bound per pinned snapshot, in bytes (measured 0.20, 2.47, 1.28, 1.61, 0.57 and 2.57 GB, including small
# files, rounded up); the sum over the chosen set is used only when the hub's file sizes cannot be read.
# The default set measures 2.38 GB; replacing Nano with Cohere 2 brings it to about 4.4 GB.
ROLE_BYTES = {'diarize': 200_000_000, 'asr': 2_500_000_000, 'aligner': 1_300_000_000, 'whisper': 1_650_000_000,
              'cohere_nano': 600_000_000, 'cohere_2': 2_600_000_000}


def full_model_bytes(asr_model=None, second_pass=None):
    """Upper bound of the whole pinned set for these two choices."""
    return sum(ROLE_BYTES[role] for role in required_roles(asr_model or configured_asr_model(),
                                                           second_pass or configured_second_pass_model()))


def _configured(key, default, environ=None):
    """`key` from settings.toml (QC_SETTINGS, else QC_ROOT or ~/QuietClerk), read without creating anything.

    The installers run before the engine has loaded its settings, so an unreadable or missing file means the
    default."""
    env = os.environ if environ is None else environ
    root = Path(env.get('QC_ROOT', config.DEFAULTS['root'])).expanduser()
    path = Path(env.get('QC_SETTINGS', root / 'settings.toml')).expanduser()
    try:
        return config._validate(key, config._flatten(tomllib.loads(path.read_text(encoding='utf-8'))).get(key, default))
    except (OSError, ValueError):
        return default


def configured_asr_model(environ=None):
    return _configured('asr.model', DEFAULT_ASR, environ)


def configured_second_pass_model(environ=None):
    return _configured('second_pass.model', DEFAULT_SECOND_PASS, environ)


def selected_repos(asr_model=None, second_pass=None):
    return [MODELS[role] for role in required_roles(asr_model or configured_asr_model(),
                                                    second_pass or configured_second_pass_model())]


def download_sizes(asr_model=None, second_pass=None):
    """Return missing bytes per immutable snapshot; never mutate the HF cache."""
    from huggingface_hub import HfApi, try_to_load_from_cache

    sizes = {}
    try:
        api = HfApi()
        for repo in selected_repos(asr_model, second_pass):
            revision = MODEL_REVISIONS[repo]
            info = api.model_info(repo, revision=revision, files_metadata=True)
            if not info.siblings:
                raise ValueError('missing file metadata')
            missing = 0
            for file in info.siblings:
                if file.size is None or file.size < 0:
                    raise ValueError('missing file size')
                cached = try_to_load_from_cache(repo, file.rfilename, revision=revision)
                if not isinstance(cached, str) or not Path(cached).is_file() or Path(cached).stat().st_size != file.size:
                    missing += file.size
            sizes[repo] = missing
    except Exception as exc:
        # Metadata failure cannot justify subtracting unverified cached bytes.
        full = full_model_bytes(asr_model, second_pass)
        print(f'모델 메타데이터 조회 실패: 전체 크기 {full / 1e9:g} GB로 보수적 점검 / '
              f'Model metadata unavailable: conservatively checking the full {full / 1e9:g} GB: {exc}',
              file=sys.stderr, flush=True)
        return None
    return sizes


def cache_root():
    os.environ.setdefault('HF_HUB_DISABLE_XET', '1')
    from huggingface_hub.constants import HF_HUB_CACHE

    return Path(HF_HUB_CACHE).expanduser()


def cache_free(cache):
    while not cache.exists():
        cache = cache.parent
    return shutil.disk_usage(cache).free


def fetch_snapshot(repo, **kwargs):
    from huggingface_hub import snapshot_download

    return snapshot_download(repo, revision=MODEL_REVISIONS[repo], **kwargs)


def prefetch(*, app_progress=False, asr_model=None, second_pass=None):
    cache = cache_root()

    asr_model = asr_model or configured_asr_model()
    second_pass = second_pass or configured_second_pass_model()
    repos = selected_repos(asr_model, second_pass)
    sizes = download_sizes(asr_model, second_pass)
    missing = full_model_bytes(asr_model, second_pass) if sizes is None else sum(sizes.values())
    required = missing + WORKING_BYTES
    free = cache_free(cache)
    if free < required:
        ko = f'모델 설치에 필요 {required / 1e9:.2f} GB, 남은 {free / 1e9:.2f} GB'
        en = f'Model installation requires {required / 1e9:.2f} GB, available {free / 1e9:.2f} GB'
        if app_progress:
            print(json.dumps({'ko': ko, 'en': en, 'error': ko + ' / ' + en}), flush=True)
        raise OSError(ko + ' / ' + en)
    for index, repo in enumerate(repos, 1):
        cached = False
        if sizes is None or sizes[repo] == 0:
            try:
                model_snapshot(repo, cache=cache)
                cached = True
            except ModelMissing:
                pass
        if app_progress:
            ko = '이미 있음' if cached else '받는 중'
            en = 'already present' if cached else 'downloading'
            print(json.dumps({'ko': f'모델 {index}/{len(repos)} {ko}: {repo}',
                              'en': f'Model {index}/{len(repos)} {en}: {repo}'}), flush=True)
        else:
            print('already present' if cached else 'fetching', repo, flush=True)
        if not cached:
            fetch_snapshot(repo)
        if app_progress:
            print(json.dumps({'ko': f'모델 {index}/{len(repos)} 완료: {repo}',
                              'en': f'Model {index}/{len(repos)} complete: {repo}'}), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=('prefetch',))
    parser.add_argument('--app-progress', action='store_true')
    parser.add_argument('--asr', choices=config.ASR_MODELS,
                        help='transcription model to fetch for (default: asr.model in settings.toml)')
    parser.add_argument('--second-pass', choices=config.SECOND_PASS_MODELS,
                        help='second-pass model to fetch for (default: second_pass.model in settings.toml)')
    args = parser.parse_args()
    prefetch(app_progress=args.app_progress, asr_model=args.asr, second_pass=args.second_pass)


if __name__ == '__main__':
    main()
