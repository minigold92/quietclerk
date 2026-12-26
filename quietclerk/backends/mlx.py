"""MLX implementation; model paths are pinned to local HF snapshot commits."""
import importlib.util
import platform
import os
import re
from pathlib import Path

from . import Availability, AudioDecodeError, ModelMissing, InvalidOutput, validate_output
from .. import config
from .beam import CohereDecoder
from .quality import (bias_terms, clean_rows, has_loop, prune_speakers,
                      token_limit)

MODELS = {'diarize': 'mlx-community/Nemotron-3-Diarization',
          'asr': 'mlx-community/Qwen3-ASR-1.7B-8bit',
          'aligner': 'mlx-community/Qwen3-ForcedAligner-0.6B-8bit',
          'whisper': 'mlx-community/whisper-large-v3-turbo',
          'cohere_nano': 'mlx-community/cohere-transcribe-2.0-nano-8bit',
          'cohere_2': 'mlx-community/cohere-transcribe-2.0-8bit'}
# Immutable snapshots shared by download sizing, prefetch and local inference.
MODEL_REVISIONS = {
    MODELS['diarize']: '59ed2dbfc1346dcea9d423c71306a3a2499c568f',
    MODELS['asr']: 'a8379a2e2f9e313c9292cdf1af4055ab56d50d55',
    MODELS['aligner']: '0e1a68e91d815300c7c9754b2a7639378b23db15',
    MODELS['whisper']: 'a4aaeec0636e6fef84abdcbe3544cb2bf7e9f6fb',
    MODELS['cohere_nano']: 'a672c2ff33b580749bd81473b4526a1a0b021e9f',
    MODELS['cohere_2']: '062c60e1cbad7fdb2591235b569fb8ba6b709f8b',
}
# Files from the Hub tree at the pins above. A partial cache may not have a Hub tree listing of its own.
_COMMON_FILES = ('.gitattributes', 'README.md', 'config.json')
_QWEN_FILES = ('chat_template.json', 'generation_config.json', 'merges.txt', 'model.safetensors',
               'model.safetensors.index.json', 'preprocessor_config.json', 'tokenizer_config.json', 'vocab.json')
_COHERE_FILES = ('alignment_tokenizer/tokenizer.json', 'alignment_tokenizer/tokenizer_config.json',
                 'chat_template.jinja', 'generation_config.json', 'model.safetensors', 'model.safetensors.index.json',
                 'processor_config.json', 'special_tokens_map.json', 'tokenizer.json', 'tokenizer_config.json')
SNAPSHOT_FILES = {
    MODELS['diarize']: _COMMON_FILES + ('model.safetensors',),
    MODELS['asr']: _COMMON_FILES + _QWEN_FILES,
    MODELS['aligner']: _COMMON_FILES + _QWEN_FILES,
    MODELS['whisper']: _COMMON_FILES + ('weights.safetensors',),
    MODELS['cohere_nano']: _COMMON_FILES + _COHERE_FILES,
    MODELS['cohere_2']: _COMMON_FILES + _COHERE_FILES,
}
QWEN_LANGUAGES = {'ko': 'Korean', 'en': 'English'}
# Models of the stages that do not depend on settings. The transcribe stage follows `asr.model`, the second pass
# `second_pass.model` (none when it is off); language detection keeps whisper whichever second-pass model is chosen.
STAGE_MODELS = {'diarize': ('diarize',), 'detect_language': ('whisper',)}
ASR_ROLES = {'cohere-nano': ('cohere_nano',), 'cohere-2': ('cohere_2',), 'qwen3': ('asr', 'aligner')}
DEFAULT_ASR = 'cohere-nano'
SECOND_PASS_ROLES = {'off': (), 'cohere-2': ('cohere_2',), 'whisper': ('whisper',)}   # off loads no model
DEFAULT_SECOND_PASS = 'off'
SECOND_PASS_CHUNK_SEC = 30    # the second pass decodes 30 s chunks (one decode window each) with either model
COHERE_SUBCHUNK_SEC = 15      # the retry size after a repetition loop or an alignment failure
COHERE_WINDOW_SEC = 35        # the port decodes 35 s windows, split at quiet points; max_tokens counts per window
# Alignment failures of the mlx-audio port (CTC labels outnumber audio frames, a piece outside the vocabulary,
# no feasible word boundaries). Any other ValueError is a real input or checkpoint problem and stays an error.
ALIGNMENT_ERROR = re.compile(r'CTC|word boundary alignment|word timestamp vocabulary')


def asr_model(settings):
    return (settings or {}).get('asr.model', DEFAULT_ASR)


def beam_size(settings):
    return settings.get('asr.beam_size', config.DEFAULTS['asr.beam_size'])


def second_pass_model(settings):
    return (settings or {}).get('second_pass.model', DEFAULT_SECOND_PASS)


def stage_models(stage, settings=None):
    """Model roles one stage loads: fixed per stage, except transcribe (`asr.model`) and second_pass (`second_pass.model`)."""
    if stage == 'transcribe':
        return ASR_ROLES[asr_model(settings)]
    if stage == 'second_pass':
        return SECOND_PASS_ROLES[second_pass_model(settings)]
    return STAGE_MODELS[stage]


def required_roles(model=DEFAULT_ASR, second_pass=DEFAULT_SECOND_PASS):
    """Every role a processed recording needs for these two choices, in MODELS order."""
    needed = {*STAGE_MODELS['diarize'], *STAGE_MODELS['detect_language'], *ASR_ROLES[model], *SECOND_PASS_ROLES[second_pass]}
    return tuple(role for role in MODELS if role in needed)


def balanced_chunks(samples, sample_rate, max_sec=60):
    """Exactly ceil(duration/max_sec) equal sample ranges; no tiny tail chunks."""
    count = max(1, (samples + sample_rate * max_sec - 1) // (sample_rate * max_sec))
    return [(samples * i // count, samples * (i + 1) // count) for i in range(count)]


def quiet_chunks(audio, sr):
    """Cut 16 kHz mono audio at quiet frame centres, shifting the search back to protect the tail."""
    import numpy as np
    first, width = 0, sr // 10
    while len(audio) - first > 60 * sr:
        hi = min(first + 60 * sr, len(audio) - 15 * sr)
        lo = hi - 12 * sr
        frames = audio[lo:hi].reshape(-1, width)
        # Same width throughout, so sum of squares has the same minimum as mean square.
        energies = np.einsum('ij,ij->i', frames, frames)
        last = lo + int(energies.argmin()) * width + width // 2
        yield first, last
        first = last
    yield first, len(audio)


def model_snapshot(repo, *, cache=None):
    """Open a complete local snapshot of a pinned model without consulting the network."""
    revision = MODEL_REVISIONS[repo]
    try:
        if cache is None:
            from huggingface_hub.constants import HF_HUB_CACHE
            cache = Path(HF_HUB_CACHE).expanduser()
        path = cache / ('models--' + repo.replace('/', '--')) / 'snapshots' / revision
        missing = [name for name in SNAPSHOT_FILES[repo] if not (path / name).is_file()]
    except (ImportError, OSError) as exc:
        raise ModelMissing(f'{repo}: {exc}') from exc
    if missing:
        raise ModelMissing(f'{repo}@{revision}: missing files: {", ".join(missing)}')
    return path, f'{repo}@{revision}'


def read_audio(wav):
    try:
        import soundfile as sf
        audio, sr = sf.read(wav, dtype='float32')
        if sr != 16000 or audio.ndim != 1 or len(audio) == 0:
            raise ValueError('expected nonempty 16kHz mono WAV')
        return audio, sr
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        raise AudioDecodeError(str(exc)) from exc


JITTER_SEC = 0.1


def smooth_order(words):
    """Pull a word that starts at most JITTER_SEC before the previous one up to it.

    Real aligner output (56-min meeting, 2026-11-10) stepped back 0.02 s twice at segment
    seams, which failed the whole recording. Larger steps back stay invalid."""
    out, previous = [], None
    for word in words:
        if previous is not None and previous - JITTER_SEC <= word['start'] < previous:
            word = {**word, 'start': previous, 'end': max(word['end'], previous)}
        out.append(word)
        previous = word['start']
    return out


class MLXBackend:
    name = 'mlx'

    def __init__(self, settings=None):
        self.settings = settings or {}
        self._used = {}

    def available(self):
        if platform.system() != 'Darwin' or platform.machine() != 'arm64':
            return Availability(False, 'MLX requires Apple Silicon macOS')
        missing = [name for name in ('mlx', 'mlx_audio', 'mlx_whisper', 'soundfile')
                   if importlib.util.find_spec(name) is None]
        if missing:
            return Availability(False, 'missing dependencies: ' + ', '.join(missing))
        import mlx.core as mx
        if not mx.metal.is_available():
            return Availability(False, 'Metal device unavailable')
        return Availability(True, f'Apple Silicon; memory={os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")}')

    def _model(self, role):
        expected = self.settings.get('model_ids', {}).get(role)
        path, identity = model_snapshot(MODELS[role])
        if expected and identity != expected:
            raise InvalidOutput('model revision differs from run settings')
        self._used[role] = identity
        return str(path)

    def model_ids(self, roles=None):
        roles = MODELS if roles is None else roles
        return {role: self._used[role] if role in self._used else model_snapshot(MODELS[role])[1]
                for role in roles}

    def diarize(self, wav):
        import mlx.core as mx
        import numpy as np
        from mlx_audio.vad import load
        audio, sr = read_audio(wav)
        model = load(self._model('diarize'))
        result = model.generate(mx.array(audio), sample_rate=sr)
        probs = getattr(result, 'speaker_probs', None)
        probs = np.asarray(probs) if probs is not None else None
        # Pinned Nemotron outputs one probability frame per hop * subsampling.
        stride = (model._processor_config.hop_length / sr *
                  model.config.output_subsampling_factor) if probs is not None else None
        segments = []
        for segment in result.segments:
            row = {'start': float(segment.start), 'end': float(segment.end),
                   'speaker': str(segment.speaker)}
            if probs is not None:
                index = int(str(segment.speaker).rsplit('_', 1)[-1])
                first, last = int(row['start'] / stride), int(np.ceil(row['end'] / stride))
                values = probs[first:last, index]
                if values.size:
                    confidence = float(values.mean())
                    if not np.isfinite(confidence) or not 0 <= confidence <= 1:
                        raise InvalidOutput('invalid speaker probability')
                    row['confidence'] = confidence
            segments.append(row)
        segments = validate_output(segments, len(audio) / sr)
        segments, review = prune_speakers(segments)
        return {'segments': segments, 'speaker_review': review}

    def detect_language(self, wav, windows):
        if not windows:
            return []
        import mlx.core as mx
        audio, sr = read_audio(wav)
        from mlx_whisper.audio import log_mel_spectrogram, pad_or_trim
        from mlx_whisper.load_models import load_model
        from mlx_whisper.decoding import detect_language
        model = load_model(self._model('whisper'), dtype=mx.float16)
        scores = []
        for window in windows:
            piece = audio[int(window['start'] * sr):int(window['end'] * sr)]
            mel = log_mel_spectrogram(pad_or_trim(mx.array(piece)), n_mels=model.dims.n_mels)
            _, probabilities = detect_language(model, mel)
            scores.append({lang: float(score) for lang, score in probabilities.items()})
        return scores

    def _silence_check(self, audio, sr):
        import numpy as np
        # Relative to the recording's voiced 100-ms frames, not whole-file RMS.
        width = sr // 10
        frames = audio[:len(audio) // width * width].reshape(-1, width)
        rms = np.sqrt(np.mean(frames * frames, axis=1)) if len(frames) else np.array([])
        voiced = rms[rms > .001]
        reference = float(np.median(voiced)) if len(voiced) else 0
        threshold = max(.0001, reference * .1)

        def silent(start, end):
            piece = audio[max(0, int(start * sr)):min(len(audio), int(end * sr))]
            # No evidence for zero-length alignments: never silently delete them.
            return bool(len(piece) and np.sqrt(np.mean(piece * piece)) < threshold)
        return silent

    def transcribe(self, wav, lang):
        if lang not in QWEN_LANGUAGES:
            raise InvalidOutput('unsupported transcription language')
        choice = asr_model(self.settings)
        if choice == 'qwen3':
            return self._transcribe_qwen(wav, lang)
        return self._transcribe_cohere(wav, lang, role=ASR_ROLES[choice][0])

    def _transcribe_qwen(self, wav, lang):
        import numpy as np
        from mlx_audio.stt import load
        audio, sr = read_audio(wav)
        language = QWEN_LANGUAGES[lang]
        asr = load(self._model('asr'))
        aligner = load(self._model('aligner'))
        terms = bias_terms(self.settings)
        words, dropped = [], []
        silent = self._silence_check(audio, sr)
        for first, last in balanced_chunks(len(audio), sr):
            chunk = audio[first:last]
            limit = token_limit(len(chunk) / sr)
            options = {'language': language, 'chunk_duration': 60.0, 'max_tokens': limit}
            if terms and len(chunk) >= sr:
                options['hotwords'] = terms
            for attempt in range(2):
                result = asr.generate(chunk, **options)
                segments = validate_output([
                    {'start': float(segment['start']), 'end': float(segment['end']),
                     'text': segment.get('text') or ''} for segment in result.segments],
                    len(chunk) / sr, words=True)
                if not has_loop(segments) or attempt:
                    break
                print('ASR repetition: retrying chunk once without bias, repetition_penalty=1.15')
                options.pop('hotwords', None)
                options['repetition_penalty'] = 1.15
            if getattr(result, 'generation_tokens', 0) >= limit and segments:
                dropped.append({**segments.pop(), 'why': 'token_cap'})
                dropped[-1]['start'] += first / sr
                dropped[-1]['end'] += first / sr
            segments, removed = clean_rows(segments, lambda a, b: silent(first / sr + a, first / sr + b))
            dropped.extend({**r, 'start': r['start'] + first / sr, 'end': r['end'] + first / sr} for r in removed)
            for segment in segments:
                start, end = segment['start'], segment['end']
                piece = np.ascontiguousarray(chunk[int(start * sr):int(end * sr)])
                if not len(piece):
                    continue
                for word in aligner.generate(audio=piece, text=segment['text'], language=language):
                    words.append({'start': first / sr + start + float(word.start_time),
                                  'end': first / sr + start + float(word.end_time), 'text': word.text})
        words, removed = clean_rows(smooth_order(words), silent)
        return {'words': words, 'dropped': sorted(dropped + removed, key=lambda r: r['start'])}

    def _note(self, reason, **fields):
        """One line the stage wrapper copies to the engine log: reason codes and positions only, never text."""
        print('QC_ASR_NOTE ' + ' '.join([f'reason={reason}'] + [f'{k}={v}' for k, v in fields.items()]), flush=True)

    def _cohere_piece(self, model, piece, sr, language, offset, chunk, *, split, words=True):
        """Rows (seconds from the chunk start), token-capped rows and whether 15 s pieces were used, for one piece.

        With `words`, the port aligns while it decodes, so an alignment error loses the whole call. Never lose the
        text: retry on 15 s pieces, and when a piece still cannot be aligned keep its segments as rows of segment
        length (decoding again without alignment). Without `words` there is nothing to align: one row per decode
        window, spanning the window."""
        limit = token_limit(min(len(piece) / sr, COHERE_WINDOW_SEC))
        options = {'language': language, 'transcript_mode': 'verbatim', 'max_tokens': limit}
        aligned = words
        try:
            result = model.generate(piece, word_timestamps=words, **options)
        except ValueError as exc:
            if not words or not ALIGNMENT_ERROR.search(str(exc)):
                raise
            if split and len(piece) > COHERE_SUBCHUNK_SEC * sr:
                self._note('align_failed', chunk=chunk, retry='subchunks')
                rows, capped = self._cohere_split(model, piece, sr, language, offset, chunk, words=words)
                return rows, capped, True
            self._note('align_failed', chunk=chunk, start=round(offset, 1), fallback='segment_rows')
            aligned = False
            result = model.generate(piece, word_timestamps=False, **options)
        segments = []
        for segment in result.segments:
            rows = [{'start': offset + float(w['start']), 'end': offset + float(w['end']), 'text': w['word']}
                    for w in (segment.get('words') or [])] if aligned else []
            text = (segment.get('text') or '').strip()
            if text and not rows:
                rows = [{'start': offset + float(segment['start']), 'end': offset + float(segment['end']),
                         'text': text}]
            segments.append(rows)
        capped = []
        if getattr(result, 'generation_tokens', 0) >= limit and segments:
            last = segments.pop()
            if last:
                capped.append({'start': last[0]['start'], 'end': last[-1]['end'],
                               'text': ' '.join(r['text'] for r in last), 'why': 'token_cap'})
        return [row for rows in segments for row in rows], capped, False

    def _cohere_split(self, model, chunk, sr, language, offset, chunk_index, *, words=True):
        rows, capped = [], []
        for first, last in balanced_chunks(len(chunk), sr, COHERE_SUBCHUNK_SEC):
            piece_rows, piece_capped, _ = self._cohere_piece(
                model, chunk[first:last], sr, language, offset + first / sr, chunk_index, split=False, words=words)
            rows.extend(piece_rows)
            capped.extend(piece_capped)
        return rows, capped

    def _second_windows(self, samples, sr):
        spans = self.settings.get('focus_spans')
        if spans is None:
            return balanced_chunks(samples, sr, SECOND_PASS_CHUNK_SEC)
        return [(round(start * sr), round(end * sr)) for _, start, end in spans]

    def _transcribe_cohere(self, wav, lang, *, role, words=True):
        """First pass: quiet cuts, beam search and word times. Second pass: greedy 30 s segment rows."""
        from mlx_audio.stt import load
        audio, sr = read_audio(wav)
        model = CohereDecoder(load(self._model(role)), beam_size(self.settings) if words else 1)
        chunks = quiet_chunks(audio, sr) if words else self._second_windows(len(audio), sr)
        rows_all, dropped = [], []
        silent = self._silence_check(audio, sr)
        for index, (first, last) in enumerate(chunks):
            chunk = audio[first:last]
            rows, capped, subdivided = self._cohere_piece(model, chunk, sr, lang, 0.0, index, split=True, words=words)
            if has_loop(rows) and not subdivided and len(chunk) > COHERE_SUBCHUNK_SEC * sr:
                self._note('repetition', chunk=index, retry='subchunks')
                rows, capped = self._cohere_split(model, chunk, sr, lang, 0.0, index, words=words)
            rows = validate_output(smooth_order(rows), len(chunk) / sr, words=True)
            rows, removed = clean_rows(rows, lambda a, b: silent(first / sr + a, first / sr + b))
            rows_all.extend({**r, 'start': r['start'] + first / sr, 'end': r['end'] + first / sr} for r in rows)
            dropped.extend({**r, 'start': r['start'] + first / sr, 'end': r['end'] + first / sr}
                           for r in capped + removed)
        rows_all, removed = clean_rows(smooth_order(rows_all), silent)
        result = {'words': rows_all, 'dropped': sorted(dropped + removed, key=lambda r: r['start'])}
        if model.fallback:
            self._note('beam_fallback', cause=model.fallback)
            result['review_reasons'] = ['asr_beam_fallback']
        return result

    def second_pass(self, wav, lang):
        choice = second_pass_model(self.settings)
        if choice == 'off':
            return {'words': [], 'dropped': []}   # the stage skips the worker when off; no model is loaded either way
        if lang not in QWEN_LANGUAGES:
            raise InvalidOutput('unsupported transcription language')
        if choice == 'whisper':
            return self._second_pass_whisper(wav, lang)
        # Segment rows, not word times: the second pass is only read as text per time window (transcript.window_text),
        # and without alignment the port's word-alignment errors on repetition loops cannot occur.
        return self._transcribe_cohere(wav, lang, role='cohere_2', words=False)

    def _second_pass_whisper(self, wav, lang):
        import mlx_whisper
        audio, sr = read_audio(wav)
        terms = bias_terms(self.settings)
        silent = self._silence_check(audio, sr)
        words, dropped = [], []
        for first, last in self._second_windows(len(audio), sr):
            chunk = audio[first:last]
            limit = token_limit(len(chunk) / sr, whisper=True)
            options = {'path_or_hf_repo': self._model('whisper'), 'language': lang,
                       'word_timestamps': True, 'condition_on_previous_text': False,
                       'sample_len': limit, 'temperature': 0.0}
            if terms and len(chunk) >= sr:
                options['initial_prompt'] = ', '.join(terms)
            for attempt in range(2):
                result = mlx_whisper.transcribe(chunk, **options)
                rows = validate_output(smooth_order([
                    {'start': w['start'], 'end': w['end'], 'text': w['word']}
                    for segment in result['segments'] for w in segment.get('words', [])]),
                    len(chunk) / sr, words=True)
                if not has_loop(rows) or attempt:
                    break
                print('Whisper repetition: retrying chunk once without bias, temperature=0.2')
                options.pop('initial_prompt', None)
                options['temperature'] = 0.2
            # Whisper's decode limit includes timestamp/special tokens. Discard only
            # the final possibly incomplete segment when generation exhausts it.
            generated = sum(len(s.get('tokens', [])) for s in result['segments'])
            if generated >= limit and rows:
                boundary = result['segments'][-1]['start']
                tail = [r for r in rows if r['start'] >= boundary]
                rows = [r for r in rows if r['start'] < boundary]
                if tail:
                    dropped.append({'start': first / sr + tail[0]['start'],
                                    'end': first / sr + tail[-1]['end'],
                                    'text': ' '.join(r['text'] for r in tail), 'why': 'token_cap'})
            rows, removed = clean_rows(rows, lambda a, b: silent(first / sr + a, first / sr + b))
            words.extend({**r, 'start': r['start'] + first / sr, 'end': r['end'] + first / sr} for r in rows)
            dropped.extend({**r, 'start': r['start'] + first / sr, 'end': r['end'] + first / sr} for r in removed)
        return {'words': smooth_order(words), 'dropped': sorted(dropped, key=lambda r: r['start'])}
