"""Model backends.

Design pattern — Strategy via typing.Protocol: `ModelBackend` is the seam
between HTTP layer and ML. `StubModel` is a deterministic, dependency-free
implementation used by every test and as the local default (MODEL_BACKEND=stub
requires zero setup). `OnnxModel` is the real implementation, selected in
production via the same env var. Neither the endpoint code nor the tests care
which one is behind the seam — that's the point of the interface.
"""

import re
from bisect import bisect_right
from typing import Any, Protocol

import numpy as np
from onnxruntime import InferenceSession, SessionOptions
from tokenizers import Encoding, Tokenizer


class ModelBackend(Protocol):
    """Anything that can score text content for toxicity/spam."""

    model_version: str

    def predict(self, content: str) -> dict[str, float]:
        """Return {"toxicity": <0..1>, "spam": <0..1>} for the given content."""
        ...


class StubModel:
    """Deterministic, no-I/O backend. Keyword-driven so tests can exercise
    both the "high score" and "low score" paths without a real model.
    """

    model_version = "stub-1"

    def predict(self, content: str) -> dict[str, float]:
        lowered = content.lower()
        toxicity = 0.95 if "hate" in lowered else 0.05
        spam = 0.95 if "buy now" in lowered else 0.05
        return {"toxicity": toxicity, "spam": spam}


class OnnxModel:
    """Real backend: an ONNX model run via onnxruntime (CPU) with
    tokenization via `tokenizers`. Kept to onnxruntime + tokenizers only (no
    torch/transformers) to stay inside the container size budget.

    Ships unitary/multilingual-toxic-xlm-roberta (XLM-R base, quantized to
    int8), which replaced the earlier Xenova/toxic-bert backend to add
    French (and 5 other languages) support — see benchmarks/README.md for
    the FR/EN comparison that motivated the swap.

    `toxicity` is `sigmoid(logits[TOXICITY_LABEL_INDEX])`. Unlike
    toxic-bert (one logit per toxic category — toxic/severe_toxic/obscene/
    threat/insult/identity_hate — reduced via max-over-labels), this
    checkpoint's HF config.json declares a single output label,
    `id2label={"0": "toxic"}` (verified against the actual classifier
    weights, not just the config, since the two can disagree for
    community re-exports of this model family). Reading index 0 explicitly
    — rather than reusing a max-over-labels reduction that would
    coincidentally give the same answer for a singleton output — keeps the
    mapping correct if a future model swap reintroduces multiple heads.

    `spam` is hardcoded to 0.0: this model has no spam signal at all — spam
    detection would need a second, different model, which is out of scope
    here (the ML is deliberately not the point of this project).
    """

    TOXICITY_LABEL_INDEX = 0

    # Long-input handling — sentence chunks of <= 64 tokens, max aggregation.
    # The classifier scores a sequence as a whole, so benign context dilutes
    # one toxic sentence: measured on the real model, "Ferme-la, sale ordure,
    # je vais te retrouver et te faire payer." scores 0.98 alone but 0.46 after
    # ~1,500 characters of benign French (one 512-token pass) and 0.03 after
    # ~9,000 (512-token windows). Scoring short units restores the signal, so
    # the text is split into sentences (language-agnostic regex: . ! ? … then
    # whitespace, or a newline) packed greedily into chunks of at most
    # CHUNK_TOKENS tokens; a longer sentence (no punctuation) is cut into
    # overlapping CHUNK_TOKENS windows. 64 rather than 128: a 128-token chunk
    # still gives the threat up to ~100 tokens of benign company, and it then
    # scored 0.37 to 0.91 depending on where it sat in 9,000 characters (0.37
    # mid-text, under even the 0.5 `flagged` threshold) where 64 gives 0.86 to
    # 0.99; 9,000 benign characters stay at 0.000 and the cost is the same
    # (~0.8 s for 9,000 characters on one thread: same tokens, shorter
    # attention).
    # The verdict is the MAX over chunks: one toxic sentence anywhere is
    # enough to flag the text, the right bias for moderation (a mean would
    # dilute it again). When the whole text fits the model's 512 positions it
    # is ALSO scored as one sequence: cross-sentence context is kept and the
    # score is never lower than the previous single-pass behaviour. Longer
    # texts (XLM-R cannot take > 512 tokens) are scored by chunks only:
    # 512-token windows diluted just the same and doubled the cost.
    # Up to SINGLE_PASS_TOKENS, the text is one pass on the whole text exactly
    # as before, so short-text latency and the benchmark numbers are unchanged.
    MAX_SEQUENCE_LENGTH = 512
    SINGLE_PASS_TOKENS = 128
    CHUNK_TOKENS = 64  # special tokens included
    # Overlap between consecutive windows of one over-long sentence, so a
    # phrase straddling a cut is seen whole by at least one window.
    CHUNK_OVERLAP = 16
    # Caps peak memory on pathological inputs (e.g. 10,000 emoji ~ 10,000
    # tokens ~ 160 chunks) by splitting very large batches into several runs.
    MAX_SEQUENCES_PER_RUN = 8

    # Sentence boundary: the cut is at the START of the whitespace, because
    # XLM-R's offsets attach the leading space ("▁word") to the next token.
    _SENTENCE_BREAK = re.compile(r"(?<=[.!?…])\s+|\n\s*")

    def __init__(
        self,
        model_path: str,
        tokenizer_path: str,
        model_version: str,
        intra_op_threads: int = 0,
    ) -> None:
        self.model_version = model_version
        self._tokenizer = Tokenizer.from_file(tokenizer_path)
        # Chunking works on the full token sequence; a truncation/padding
        # config carried by tokenizer.json would silently drop the tail.
        self._tokenizer.no_truncation()
        self._tokenizer.no_padding()
        # Number of special tokens the post-processor wraps around a text
        # (<s> ... </s> for XLM-R), so every chunk gets the same wrapping.
        probe = self._tokenizer.encode("a").special_tokens_mask
        self._n_prefix = probe.index(0)
        self._n_suffix = probe[::-1].index(0)
        # Padding id for batching sequences of unequal length; masked out by
        # the attention mask but kept at the real <pad> id because XLM-R
        # derives its position ids from "token != pad".
        pad_id = self._tokenizer.token_to_id("<pad>")
        self._pad_id = pad_id if pad_id is not None else 0
        self._session = InferenceSession(
            model_path,
            sess_options=_session_options(intra_op_threads),
            providers=["CPUExecutionProvider"],
        )
        self._input_names = {inp.name for inp in self._session.get_inputs()}

    def predict(self, content: str) -> dict[str, float]:
        encoding = self._tokenizer.encode(content)
        ids = encoding.ids
        if len(ids) <= self.SINGLE_PASS_TOKENS:
            return {"toxicity": self._score([ids]), "spam": 0.0}

        # Scored separately (never in one batch) so a 64-token chunk is not
        # padded up to the whole text's length.
        toxicity = self._score(self._chunks(encoding, content))
        if len(ids) <= self.MAX_SEQUENCE_LENGTH:
            toxicity = max(toxicity, self._score([ids]))
        return {"toxicity": toxicity, "spam": 0.0}

    def _chunks(self, encoding: Encoding, content: str) -> list[list[int]]:
        """Token sequences of at most CHUNK_TOKENS covering every token:
        whole sentences packed greedily, over-long sentences windowed.

        Sentences are mapped onto the one encoding `predict` already has (via
        token offsets) rather than re-tokenized one by one: no second
        tokenizer pass, and every token is covered by construction."""
        ids = encoding.ids
        end = len(ids) - self._n_suffix
        prefix, body, suffix = ids[: self._n_prefix], ids[self._n_prefix : end], ids[end:]
        starts = [offset[0] for offset in encoding.offsets[self._n_prefix : end]]
        room = self.CHUNK_TOKENS - len(prefix) - len(suffix)

        # Sentences as contiguous [start, end) ranges of body tokens.
        cuts = [match.start() for match in self._SENTENCE_BREAK.finditer(content)]
        sentence_of = [bisect_right(cuts, start) for start in starts]
        sentences: list[tuple[int, int]] = []
        first = 0
        for i in range(1, len(body)):
            if sentence_of[i] != sentence_of[i - 1]:
                sentences.append((first, i))
                first = i
        sentences.append((first, len(body)))

        spans: list[tuple[int, int]] = []
        chunk_start = chunk_end = 0
        for start, stop in sentences:
            if stop - start > room:
                if chunk_end > chunk_start:
                    spans.append((chunk_start, chunk_end))
                step = room - self.CHUNK_OVERLAP
                for window in range(start, stop - self.CHUNK_OVERLAP, step):
                    spans.append((window, min(window + room, stop)))
                chunk_start = chunk_end = stop
            elif stop - chunk_start > room:
                spans.append((chunk_start, chunk_end))
                chunk_start, chunk_end = start, stop
            else:
                chunk_end = stop
        if chunk_end > chunk_start:
            spans.append((chunk_start, chunk_end))

        return [prefix + body[start:stop] + suffix for start, stop in spans]

    def _score(self, sequences: list[list[int]]) -> float:
        """Max toxicity over sequences, in runs of at most MAX_SEQUENCES_PER_RUN."""
        toxicity = 0.0
        for start in range(0, len(sequences), self.MAX_SEQUENCES_PER_RUN):
            batch = sequences[start : start + self.MAX_SEQUENCES_PER_RUN]
            toxicity = max(toxicity, self._score_batch(batch))
        return toxicity

    def _score_batch(self, sequences: list[list[int]]) -> float:
        """Max toxicity over a batch, padded to its longest sequence."""
        width = max(len(sequence) for sequence in sequences)
        input_ids = np.full((len(sequences), width), self._pad_id, dtype=np.int64)
        attention_mask = np.zeros((len(sequences), width), dtype=np.int64)
        for row, sequence in enumerate(sequences):
            input_ids[row, : len(sequence)] = sequence
            attention_mask[row, : len(sequence)] = 1

        feed: dict[str, Any] = {"input_ids": input_ids, "attention_mask": attention_mask}
        if "token_type_ids" in self._input_names:
            feed["token_type_ids"] = np.zeros_like(input_ids)

        (logits,) = self._session.run(None, feed)
        sigmoid = 1.0 / (1.0 + np.exp(-logits[:, self.TOXICITY_LABEL_INDEX]))
        return float(sigmoid.max())


def _session_options(intra_op_threads: int) -> SessionOptions:
    """0 keeps onnxruntime's default (one thread per visible core). On a
    fractional vCPU (Fargate 0.5) those threads fight over the CPU quota:
    9,000 characters took 1.6 s with one thread vs 3.8 s with the default."""
    options = SessionOptions()
    if intra_op_threads > 0:
        options.intra_op_num_threads = intra_op_threads
        options.inter_op_num_threads = intra_op_threads
    return options
