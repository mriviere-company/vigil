"""Model backends.

Design pattern — Strategy via typing.Protocol: `ModelBackend` is the seam
between HTTP layer and ML. `StubModel` is a deterministic, dependency-free
implementation used by every test and as the local default (MODEL_BACKEND=stub
requires zero setup). `OnnxModel` is the real implementation, selected in
production via the same env var. Neither the endpoint code nor the tests care
which one is behind the seam — that's the point of the interface.
"""

from typing import Any, Protocol

import numpy as np
from onnxruntime import InferenceSession
from tokenizers import Tokenizer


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

    # Long-input handling — sliding windows, max aggregation.
    # XLM-R has 512 position embeddings: a longer sequence makes onnxruntime
    # fail ("invalid expand shape", HTTP 500) while the API accepts up to
    # 10,000 characters (~2,500 French tokens). Truncating would silently let
    # toxic content at the end of a long review through, so instead the token
    # sequence is split into windows of at most MAX_SEQUENCE_LENGTH tokens
    # (special tokens included) and each is scored; the verdict keeps the MAX
    # score over windows: one toxic passage anywhere is enough to flag the
    # text, which is the right bias for moderation (a mean would dilute it).
    # Consecutive windows overlap by WINDOW_OVERLAP tokens (~ one long
    # sentence) so a sentence straddling a boundary is seen whole by at least
    # one window. 10,000 chars is ~6 windows, scored in one batched run.
    MAX_SEQUENCE_LENGTH = 512
    WINDOW_OVERLAP = 128
    # Caps peak memory on pathological inputs (e.g. 10,000 emoji ~ 10,000
    # tokens ~ 25 windows) by splitting very large batches into several runs.
    MAX_WINDOWS_PER_RUN = 8

    def __init__(self, model_path: str, tokenizer_path: str, model_version: str) -> None:
        self.model_version = model_version
        self._tokenizer = Tokenizer.from_file(tokenizer_path)
        # The tokenizer itself does the windowing: with stride set, tokens past
        # max_length come back as `encoding.overflowing`, each window already
        # carrying its own special tokens and the requested overlap.
        self._tokenizer.enable_truncation(
            max_length=self.MAX_SEQUENCE_LENGTH, stride=self.WINDOW_OVERLAP
        )
        # Padding id for batching windows of unequal length; masked out by the
        # attention mask but kept at the real <pad> id because XLM-R derives
        # its position ids from "token != pad".
        pad_id = self._tokenizer.token_to_id("<pad>")
        self._pad_id = pad_id if pad_id is not None else 0
        self._session = InferenceSession(model_path, providers=["CPUExecutionProvider"])
        self._input_names = {inp.name for inp in self._session.get_inputs()}

    def predict(self, content: str) -> dict[str, float]:
        encoding = self._tokenizer.encode(content)
        windows = [encoding, *encoding.overflowing]

        toxicity = 0.0
        for start in range(0, len(windows), self.MAX_WINDOWS_PER_RUN):
            batch = windows[start : start + self.MAX_WINDOWS_PER_RUN]
            toxicity = max(toxicity, self._score_batch(batch))

        return {"toxicity": toxicity, "spam": 0.0}

    def _score_batch(self, windows: list[Any]) -> float:
        """Max toxicity over a batch of windows, padded to the longest one."""
        width = max(len(w.ids) for w in windows)
        input_ids = np.full((len(windows), width), self._pad_id, dtype=np.int64)
        attention_mask = np.zeros((len(windows), width), dtype=np.int64)
        for row, window in enumerate(windows):
            input_ids[row, : len(window.ids)] = window.ids
            attention_mask[row, : len(window.ids)] = window.attention_mask

        feed: dict[str, Any] = {"input_ids": input_ids, "attention_mask": attention_mask}
        if "token_type_ids" in self._input_names:
            feed["token_type_ids"] = np.zeros_like(input_ids)

        (logits,) = self._session.run(None, feed)
        sigmoid = 1.0 / (1.0 + np.exp(-logits[:, self.TOXICITY_LABEL_INDEX]))
        return float(sigmoid.max())
