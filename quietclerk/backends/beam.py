"""Beam search for mlx-audio's Cohere 2 port. Keep its encoder, windowing and word alignment."""
from importlib import metadata


class _IncompatibleDecode(Exception):
    """Only a failure inside the decode hook, not a generation or CTC error."""


class CohereDecoder:
    """One worker owns one model. Install the hook for one generate call at a time, including retries."""

    def __init__(self, model, width):
        self.model = model
        self.width = width
        self.fallback = None
        if width == 1:
            return
        try:
            if metadata.version('mlx-audio') != '0.6.10':
                self.fallback = 'version'
                return
            from mlx import core as mx
            self.mx = mx
            self.decode = model.decode
            self.eos = model.config.eos_token_id
            self.vocab = mx.arange(model.config.vocab_size)
        except (ImportError, AttributeError, TypeError):
            self.fallback = 'missing_api'

    def generate(self, piece, **options):
        if self.width > 1 and not self.fallback:
            self.limit = options['max_tokens']
            self.path = None
            try:
                self.model.decode = self._replay
            except (AttributeError, TypeError, RuntimeError):
                self.fallback = 'hook_install'
            else:
                try:
                    result = self.model.generate(piece, **options)
                    if self.path is None:
                        self.fallback = 'hook_unused'
                    return result
                except _IncompatibleDecode:
                    self.fallback = 'decode_api'
                finally:
                    self.model.decode = self.decode
        # A failed hook may have changed the window cache. Start the piece afresh, without it.
        return self.model.generate(piece, **options)

    def _replay(self, ids, memory, valid, cache):
        try:
            # A multi-token prompt starts each internal window. generate() takes only argmax;
            # replaying the chosen path sends the same encoder states to its CTC aligner.
            if ids.shape[1] > 1:
                self.path = iter(self._search(ids, memory, valid, cache))
            token = next(self.path, self.eos)
            return (self.vocab == token)[None, None, :].astype(self.mx.float32)
        except (AttributeError, TypeError, KeyError, IndexError, ValueError) as exc:
            raise _IncompatibleDecode from exc

    def _search(self, ids, memory, valid, cache):
        import numpy as np
        mx, width = self.mx, self.width
        scores = mx.array([0.])
        order = list(range(width))
        history = []  # (parent indices, tokens) per step, not a copy of every prefix
        finished, best = 0, -float('inf')
        for step in range(self.limit):
            logits = self.decode(ids, memory, valid, cache)[:, -1].astype(mx.float32)
            log_probs = logits - mx.logsumexp(logits, axis=1, keepdims=True)
            total = np.asarray((scores[:, None] + log_probs).reshape(-1))
            # At most one EOS per live beam, so the top 2*width can refill the live set.
            k = min(total.size, 2 * width)
            top = np.argpartition(total, -k)[-k:]
            parents, tokens, values = [], [], []
            for pos in top[np.argsort(-total[top])]:
                parent, token = divmod(int(pos), logits.shape[-1])
                value = float(total[pos])
                if token == self.eos:
                    finished += 1
                    score = value / (step + 1)  # EOS counts in the normalized score but not in the transcript
                    if score > best:
                        best, length, winner = score, step, parent
                elif len(tokens) < width:
                    parents.append(parent)
                    tokens.append(token)
                    values.append(value)
            live = values[0] / (step + 1)
            if finished >= width and best >= live:
                break
            history.append((parents, tokens))
            if step + 1 == self.limit:
                if not finished or live > best:
                    length, winner = self.limit, 0  # leave a capped path full-length for the normal token guard
                break
            if parents != order:
                index = mx.array(parents)
                for layer in cache:
                    # Preserve KV offsets and capacity. All paths share the same encoder output.
                    kv = layer['self']
                    kv.keys, kv.values = kv.keys[index], kv.values[index]
                    if not step:
                        layer['cross'] = tuple(mx.repeat(x, len(parents), axis=0) for x in layer['cross'])
            ids = mx.array(tokens)[:, None]
            scores = mx.array(values)

        path = [0] * length
        for i in reversed(range(length)):
            parents, tokens = history[i]
            path[i] = tokens[winner]
            winner = parents[winner]
        return path
