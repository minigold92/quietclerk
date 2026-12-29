"""Turn building and LLM text adapters, parameters, and legacy provider bridge."""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from .. import artifacts, config, overrides, providers as llm, postprocess, procs, render, store
from ..executor import Blocked, Excluded, Stage
from ..language import context_language
from ..transcript import artifact_rows as _artifact_rows, turns as build_turns


def _providers(ctx):
    consent = ctx.settings.get('providers.consent', {})
    return [p for p in ctx.settings.get('providers.order', []) if p in consent]


processing_language = context_language


def output_language(ctx):
    value = ctx.settings.get('notes.output_language', 'same')
    return processing_language(ctx) if value == 'same' else value


def _llm_params(ctx):
    return {'language': processing_language(ctx), 'providers': _providers(ctx),
            'local_only': ctx.settings.get('providers.local_only', False),
            'consent': ctx.settings.get('providers.consent', {}),
            'vocabulary_terms': ctx.settings.get('vocabulary.terms', []),
            'models': {'codex.model': ctx.settings.get('providers.codex.model', config.DEFAULTS['providers.codex.model']),
                       'codex.effort': ctx.settings.get('providers.codex.effort', 'low'),
                       'codex.speed': ctx.settings.get('providers.codex.speed', 'standard'),
                       'ollama.model': ctx.settings.get('providers.ollama.model', '')}}


@contextmanager
def _legacy_llm(ctx):
    """Bind immutable run settings without mutating module-global providers."""
    from ..providers import use_context
    with use_context(ctx):
        yield


def _turns(ctx, out):
    artifacts.write_json(out, build_turns(_artifact_rows(ctx.load('transcribe')),
                                          _artifact_rows(ctx.load('diarize'), 'segments')))


def _correct(ctx, out):
    turns, alt = ctx.load('turns'), ctx.load('second_pass')
    spans = alt.get('focus_spans') if isinstance(alt, dict) else None
    if spans is not None and any(not 0 <= i < len(turns) or
                                 (turns[i]['start'], turns[i]['end']) != (start, end)
                                 for i, start, end in spans):
        raise ValueError('second pass evidence changed')
    # Disjoint snippets aren't continuous context. Compare them locally instead
    # of concatenating unrelated utterances into the correction prompt.
    language, terms = processing_language(ctx), ctx.settings.get('vocabulary.terms', [])
    context, context_notes = None, []
    with _legacy_llm(ctx):
        if language == 'ko' and len(turns) > config.CORRECT_CHUNK_TURNS:   # one chunk already sees everything
            context, note = postprocess.meeting_context(turns, terms)
            context_notes.append(note)
        texts, notes = postprocess.correct(
            turns, _artifact_rows(alt) if spans is None else [], language,
            parallel=ctx.settings.get('providers.parallel', config.DEFAULTS['providers.parallel']),
            terms=terms, context=context)
    result = {'texts': texts, 'notes': context_notes + notes, 'turns_sha256': artifacts.sha256(ctx.paths['turns'])}
    if context:
        result['context'] = context
    if spans is not None:
        from ..meeting_review import disagreement
        from ..transcript import window_text
        checks = {}
        for i, start, end in spans:
            other = window_text(alt, start, end, pad=0)
            flags = disagreement(texts[i], other)
            if any(d['start'] < end and d['end'] > start for d in alt['dropped']):
                flags.append('truncated')
            checks[postprocess.line_id(i)] = flags
        result['audio_checks'] = checks
    artifacts.write_json(out, result)


def _classify(ctx, out):
    turns, texts, _, _ = overrides.stage_view(ctx)
    if config.memo_mode(ctx.settings, ctx.job['duration_sec']):
        artifacts.write_json(out, {'meta': postprocess.memo_metadata(turns, texts, output_language(ctx)),
                                   'engine': None})
        return 'not_run'
    with _legacy_llm(ctx):
        meta, engine = postprocess.classify(turns, texts,
                                            ctx.job['source_name'], render.known_projects(Path(ctx.settings['output'])),
                                            output_language(ctx))
    artifacts.write_json(out, {'meta': meta, 'engine': engine})


def summarize_meeting(ctx, turns, texts, meta, language):
    """One policy, prompt and verification path for published and comparison drafts."""
    reasons = []
    with _legacy_llm(ctx):
        text, engine = postprocess.summarize(turns, texts, meta, language,
                                             recorded_at=ctx.job['recorded_at'], review_reasons=reasons,
                                             settings=ctx.settings)
    return {'text': text, 'engine': engine, 'review_reasons': reasons}


def _summarize(ctx, out):
    meta = ctx.load('classify')['meta']
    turns, texts, _, _ = overrides.stage_view(ctx, meta)
    artifacts.write_json(out, summarize_meeting(ctx, turns, texts, meta, output_language(ctx)))


def stages():
    return (
        Stage('turns', 'turns.json', ('transcribe', 'diarize'), lambda c: {'rule_version': 3, 'gap_sec': 1.5}, _turns),
        Stage('correct', 'corrected.json', ('turns', 'second_pass'), lambda c: {
            **_llm_params(c), 'prompt_version': postprocess.CORRECT_PROMPT_VERSION,
            'chunk_turns': config.CORRECT_CHUNK_TURNS}, _correct),
        Stage('classify', 'classification.json', ('correct', 'source_name'), lambda c: {
            **_llm_params(c), 'prompt_version': postprocess.CLASSIFY_PROMPT_VERSION, 'overrides': overrides.fingerprint(c),
            'projects_hash': artifacts.value_hash(sorted(render.known_projects(Path(c.settings['output'])))),
            'output_language': output_language(c),
            'memo': config.memo_mode(c.settings, c.job['duration_sec'])}, _classify),
        Stage('summarize', 'summary.json', ('correct', 'classify'), lambda c: {
            **_llm_params(c), 'prompt_version': postprocess.SUMMARY_PROMPT_VERSION, 'overrides': overrides.fingerprint(c),
            'template_version': postprocess.SUMMARY_TEMPLATE_VERSION, 'output_language': output_language(c),
            'recorded_at': c.job['recorded_at'],
            'summary.sections': c.settings.get('summary.sections', {}),
            'summary.instructions': c.settings.get('summary.instructions', '')}, _summarize),
    )
