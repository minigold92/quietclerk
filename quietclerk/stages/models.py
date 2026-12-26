"""Model stage parameters and subprocess error policy."""
import json
import logging
import subprocess
import sys

from .. import artifacts, config, procs, store
from ..backends import InvalidOutput, ModelMissing
from ..backends.mlx import (COHERE_SUBCHUNK_SEC, MLXBackend, QWEN_LANGUAGES, asr_model,
                            beam_size, second_pass_model, stage_models)
from ..executor import Stage, StageFailure, NoSpeech
from ..language import context_language, fixed_language, job_settings
from ..backends.quality import QUALITY_VERSION, vocabulary, replacements

log = logging.getLogger('quietclerk')
# The two passes have independent decoding rules: beam + word times vs greedy segment rows.
COHERE_RULE_VERSION = 2
COHERE_SECOND_PASS_RULE_VERSION = 1


def _identities(roles):
    try:
        return MLXBackend().model_ids(roles)
    except ModelMissing as exc:
        raise StageFailure(f'ModelMissing:{exc}', retryable=False) from exc


def _params(name, ctx):
    if name == 'diarize' and config.memo_mode(ctx.settings, ctx.job['duration_sec']):
        return {'backend': 'single_speaker', 'rule_version': 1, 'models': {},
                'duration_sec': ctx.job['duration_sec']}
    if name == 'second_pass' and second_pass_model(ctx.settings) == 'off':
        # No model, no language, no word list: nothing that could change the empty file this writes, so the
        # correction after it is redone only when the second pass is switched on (or back to a model).
        return {'backend': 'off', 'rule_version': 1, 'models': {}}
    roles = stage_models(name, ctx.settings)
    params = {'backend': 'mlx', 'rule_version': 3,
              'models': {} if name == 'detect_language' and fixed_language(job_settings(ctx)) else
                        _identities(roles)}
    if name == 'detect_language':
        params.update({'language.mode': fixed_language(job_settings(ctx)) or 'auto',
                       'language.default': ctx.settings.get('language.default', 'ko'), 'sampling_rule': 1})
    elif name in ('transcribe', 'second_pass'):
        params['language'] = context_language(ctx)
        cohere = (asr_model(ctx.settings) != 'qwen3' if name == 'transcribe' else second_pass_model(ctx.settings) == 'cohere-2')
        # Cohere takes no word list: its text does not change with the terms, so they stay out of its cache key.
        params.update({**({} if cohere else {'vocabulary.terms': vocabulary(ctx.settings)}),
                       'vocabulary.replace': replacements(ctx.settings),
                       'quality_rule_version': QUALITY_VERSION,
                       'token_budget': {'per_sec': 16, 'overhead': 32},
                       'chunk_max_sec': 60.0 if name == 'transcribe' else 30.0})
        if name == 'transcribe':
            params['chunk_rule_version'] = 3 if cohere else 2  # quiet cuts vs equal chunks
            if cohere:
                params['cohere'] = {'language': params['language'], 'transcript_mode': 'verbatim',
                                    'word_timestamps': True, 'retry_chunk_sec': COHERE_SUBCHUNK_SEC,
                                    'beam_size': beam_size(ctx.settings), 'rule_version': COHERE_RULE_VERSION}
            else:
                params['alignment'] = {'language': QWEN_LANGUAGES[params['language']]}
        elif cohere:
            # A whisper second pass keeps the cache key it had before `second_pass.model` existed.
            params['cohere'] = {'language': params['language'], 'transcript_mode': 'verbatim',
                                'word_timestamps': False, 'rows': 'segment', 'retry_chunk_sec': COHERE_SUBCHUNK_SEC,
                                'rule_version': COHERE_SECOND_PASS_RULE_VERSION}
        if name == 'second_pass' and ctx.settings.get('second_pass.focused'):
            from ..meeting_review import select_checks
            from ..transcript import turns
            rows = turns(ctx.load('transcribe'), ctx.load('diarize'))
            params['focus_spans'] = [[i, rows[i]['start'], rows[i]['end']] for i in select_checks(rows, 12)]
    return params


def _model(name):
    def execute(ctx, out):
        ctx.checkpoint()
        params = ctx.stage_params
        if name == 'diarize' and params.get('backend') == 'single_speaker':
            artifacts.write_json(out, {'segments': [
                {'start': 0.0, 'end': ctx.job['duration_sec'], 'speaker': 'S1'}],
                'speaker_review': []})
            return 'not_run'
        if name == 'second_pass' and (params.get('backend') == 'off' or params.get('focus_spans') == []):
            artifacts.write_json(out, {'words': [], 'dropped': [], 'status': 'not_run'})
            return 'not_run'
        snapshot = ctx.work / 'run-settings.json'
        settings = {**job_settings(ctx), 'model_ids': params['models']}
        if 'focus_spans' in params:
            settings['focus_spans'] = params['focus_spans']
        snapshot.write_text(json.dumps(settings), encoding='utf-8')
        command = [sys.executable, '-m', 'quietclerk.worker', '--run-settings', str(snapshot),
                   '--stage', name, '--in', str(ctx.paths['convert'])]
        if name == 'detect_language':
            command.extend(['--in', str(ctx.paths['diarize'])])
        elif name in ('transcribe', 'second_pass'):
            command.extend(['--in', str(ctx.paths['language'])])
        command.extend(['--out', str(out)])
        for attempt in range(2):
            try:
                completed = procs.run(command,
                    timeout=procs.timeout_for(ctx.current_stage, ctx.job['duration_sec'] or 0),
                    stage=ctx.current_stage, capture_output=True, text=True, check=True)
                event = json.loads(completed.stdout.splitlines()[-1])
                if event.get('type') != 'result':
                    raise InvalidOutput('missing result event')
                expected_models = params['models']
                if name == 'detect_language' and json.loads(out.read_text())['status'] in ('not_run', 'no_speech'):
                    expected_models = {}
                if event.get('models') != expected_models:
                    raise InvalidOutput('worker model revisions differ from cache parameters')
                ctx.record(store.annotate_stage, name, backend='mlx', model=json.dumps(event['models']))
                # The worker's notes (reason codes and positions, never recording text) go to the engine log.
                notes = [line[len('QC_ASR_NOTE '):] for line in (completed.stderr or '').splitlines()
                         if line.startswith('QC_ASR_NOTE ')]
                for note in notes:
                    log.warning('%s job %s %s', name, ctx.job['job_id'], note)
                    if note.startswith('reason=beam_fallback '):
                        # Commit the degraded result for re-summary, never as a successful beam cache hit.
                        params['cohere']['beam_fallback'] = True
                break
            except subprocess.CalledProcessError as exc:
                try:
                    error = json.loads(exc.stderr.splitlines()[-1])['error']
                except (ValueError, IndexError, KeyError):
                    error = 'InvalidOutput'
                if error == 'InvalidOutput' and attempt == 0:
                    continue
                raise StageFailure(error, retryable=False) from exc
            except (InvalidOutput, ValueError, IndexError, KeyError) as exc:
                if attempt == 0:
                    continue
                raise StageFailure('InvalidOutput', retryable=False) from exc
        if name == 'detect_language':
            result = json.loads(out.read_text())
            if result['status'] == 'no_speech':
                raise NoSpeech()
            if result['status'] == 'unsupported':
                raise StageFailure('unsupported_language', retryable=False, artifact=True)
            if result['status'] == 'uncertain':
                ctx.review_reasons.append('언어가 섞여 있어요')
            if result['status'] == 'not_run':
                return 'not_run'
    return execute


def stages():
    return (
        Stage('diarize', 'diarize.json', ('convert',), lambda c: _params('diarize', c), _model('diarize')),
        Stage('detect_language', 'language.json', ('convert', 'diarize'),
              lambda c: _params('detect_language', c), _model('detect_language')),
        Stage('transcribe', 'asr.json', ('convert', 'language'),
              lambda c: _params('transcribe', c), _model('transcribe')),
        Stage('second_pass', 'alt.json', ('convert', 'language'),
              lambda c: _params('second_pass', c), _model('second_pass')),
    )
