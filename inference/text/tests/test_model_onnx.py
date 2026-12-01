"""Unit tests for OnnxModel, with the onnxruntime/tokenizers boundary mocked
out so this is fully testable without the real model file (fetched
separately by scripts/fetch_model.py, gitignored, not present in CI/dev).
"""

from typing import Any

import numpy as np
import pytest

from app.model import OnnxModel


class _FakeEncoding:
    def __init__(
        self,
        ids: list[int],
        attention_mask: list[int],
        overflowing: list["_FakeEncoding"] | None = None,
    ) -> None:
        self.ids = ids
        self.attention_mask = attention_mask
        self.overflowing = overflowing or []


class _FakeTokenizer:
    """Short fixed encoding by default; honours enable_truncation like the
    real `tokenizers` library (windows of <= max_length incl. special tokens,
    `stride` tokens of overlap, extra windows in `overflowing`) when a test
    gives it a body of content tokens via `body_length`.
    """

    BOS, EOS, PAD = 0, 2, 1

    def __init__(self, body_length: int | None = None) -> None:
        self.body_length = body_length
        self.max_length: int | None = None
        self.stride = 0

    def enable_truncation(self, max_length: int, stride: int = 0) -> None:
        self.max_length = max_length
        self.stride = stride

    def token_to_id(self, token: str) -> int | None:
        return self.PAD if token == "<pad>" else None

    def encode(self, content: str) -> _FakeEncoding:
        if self.body_length is None:
            # Fixed-length fake tokenization; content is irrelevant to the fake.
            return _FakeEncoding(ids=[101, 2000, 2001, 102], attention_mask=[1, 1, 1, 1])
        assert self.max_length is not None
        # Body tokens are 1000, 1001, ... so tests can tell windows apart.
        body = list(range(1000, 1000 + self.body_length))
        room = self.max_length - 2  # BOS + EOS
        step = room - self.stride
        windows: list[_FakeEncoding] = []
        for start in range(0, max(len(body) - self.stride, 1), step):
            ids = [self.BOS, *body[start : start + room], self.EOS]
            windows.append(_FakeEncoding(ids=ids, attention_mask=[1] * len(ids)))
            if start + room >= len(body):
                break
        first, *rest = windows
        first.overflowing = rest
        return first


class _FakeSession:
    def __init__(self, logits: list[list[float]]) -> None:
        self._logits = np.array(logits, dtype=np.float32)

    def get_inputs(self) -> list[Any]:
        class _Input:
            def __init__(self, name: str) -> None:
                self.name = name

        return [_Input("input_ids"), _Input("attention_mask")]

    def run(self, output_names: list[str] | None, feed: dict[str, Any]) -> list[np.ndarray]:
        assert "input_ids" in feed
        assert "attention_mask" in feed
        return [self._logits]


@pytest.fixture
def patched_onnx(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.model.Tokenizer.from_file", lambda _path: _FakeTokenizer())


def test_toxicity_is_the_label_zero_logit(
    monkeypatch: pytest.MonkeyPatch, patched_onnx: None
) -> None:
    # unitary/multilingual-toxic-xlm-roberta's config.json has a single
    # output label (id2label={"0": "toxic"}), unlike the old toxic-bert
    # backend's six per-category logits. Single-label output means
    # "toxicity" is just sigmoid(logits[0]).
    monkeypatch.setattr(
        "app.model.InferenceSession",
        lambda *_args, **_kwargs: _FakeSession(logits=[[3.0]]),
    )

    model = OnnxModel(
        model_path="/fake/model.onnx", tokenizer_path="/fake/tokenizer.json", model_version="v1"
    )
    scores = model.predict("some content")

    assert scores["toxicity"] == pytest.approx(1 / (1 + pow(2.718281828, -3.0)), abs=1e-3)


def test_toxicity_reads_label_index_zero_specifically_not_the_max(
    monkeypatch: pytest.MonkeyPatch, patched_onnx: None
) -> None:
    # Pins the mapping to "index 0", not "whichever logit is largest": a
    # session that (contrary to the real checkpoint) returned extra logits
    # with a bigger value at another index must still be read at index 0.
    # This guards against silently reintroducing toxic-bert's max-over-labels
    # reduction, which would be wrong for this single-label model.
    monkeypatch.setattr(
        "app.model.InferenceSession",
        lambda *_args, **_kwargs: _FakeSession(logits=[[0.5, 5.0]]),
    )

    model = OnnxModel(
        model_path="/fake/model.onnx", tokenizer_path="/fake/tokenizer.json", model_version="v1"
    )
    scores = model.predict("some content")

    assert scores["toxicity"] == pytest.approx(1 / (1 + pow(2.718281828, -0.5)), abs=1e-3)


def test_spam_is_always_zero(monkeypatch: pytest.MonkeyPatch, patched_onnx: None) -> None:
    monkeypatch.setattr(
        "app.model.InferenceSession",
        lambda *_args, **_kwargs: _FakeSession(logits=[[5.0, 5.0]]),
    )

    model = OnnxModel(
        model_path="/fake/model.onnx", tokenizer_path="/fake/tokenizer.json", model_version="v1"
    )
    scores = model.predict("anything")

    assert scores["spam"] == 0.0


def test_model_version_comes_from_constructor(
    monkeypatch: pytest.MonkeyPatch, patched_onnx: None
) -> None:
    monkeypatch.setattr(
        "app.model.InferenceSession",
        lambda *_args, **_kwargs: _FakeSession(logits=[[0.0]]),
    )

    model = OnnxModel(
        model_path="/fake/model.onnx",
        tokenizer_path="/fake/tokenizer.json",
        model_version="toxic-bert-onnx-1",
    )

    assert model.model_version == "toxic-bert-onnx-1"


class _WindowSession:
    """Scores each batch row by its own content so aggregation is observable:
    a row is "toxic" (logit 6) iff it contains TOXIC_TOKEN, else logit -6.
    Records every feed so tests can inspect batching, padding and mask.
    """

    TOXIC_TOKEN = 1500

    def __init__(self) -> None:
        self.feeds: list[dict[str, Any]] = []

    def get_inputs(self) -> list[Any]:
        class _Input:
            def __init__(self, name: str) -> None:
                self.name = name

        return [_Input("input_ids"), _Input("attention_mask")]

    def run(self, output_names: list[str] | None, feed: dict[str, Any]) -> list[np.ndarray]:
        self.feeds.append(feed)
        toxic = (feed["input_ids"] == self.TOXIC_TOKEN).any(axis=1)
        return [np.where(toxic, 6.0, -6.0).astype(np.float32)[:, None]]


def _build(monkeypatch: pytest.MonkeyPatch, tokenizer: _FakeTokenizer, session: Any) -> OnnxModel:
    monkeypatch.setattr("app.model.Tokenizer.from_file", lambda _path: tokenizer)
    monkeypatch.setattr("app.model.InferenceSession", lambda *_a, **_k: session)
    return OnnxModel(
        model_path="/fake/model.onnx", tokenizer_path="/fake/tokenizer.json", model_version="v1"
    )


def test_truncation_with_overlap_is_enabled_on_the_tokenizer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tokenizer = _FakeTokenizer()
    _build(monkeypatch, tokenizer, _WindowSession())

    assert tokenizer.max_length == 512
    assert tokenizer.stride == OnnxModel.WINDOW_OVERLAP > 0


def test_short_input_is_a_single_unpadded_window(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _WindowSession()
    model = _build(monkeypatch, _FakeTokenizer(body_length=100), session)

    model.predict("short")

    assert len(session.feeds) == 1
    feed = session.feeds[0]
    assert feed["input_ids"].shape == (1, 102)
    assert feed["attention_mask"].all()


def test_long_input_is_split_into_overlapping_windows_within_512(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _WindowSession()
    model = _build(monkeypatch, _FakeTokenizer(body_length=1200), session)

    model.predict("long")

    assert len(session.feeds) == 1  # all windows batched in a single run
    ids = session.feeds[0]["input_ids"]
    mask = session.feeds[0]["attention_mask"]
    assert ids.shape[0] >= 3
    assert ids.shape[1] <= 512
    # Consecutive windows share exactly WINDOW_OVERLAP body tokens.
    for a, a_mask, b in zip(ids[:-1], mask[:-1], ids[1:], strict=True):
        tail = a[: int(a_mask.sum())][1:-1][-OnnxModel.WINDOW_OVERLAP :]
        head = b[1:][: OnnxModel.WINDOW_OVERLAP]
        assert list(tail) == list(head)
    # Every body token is covered by some window.
    covered = {int(t) for row in ids for t in row if t >= 1000}
    assert covered == set(range(1000, 2200))


def test_padding_is_masked_and_uses_the_pad_token(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _WindowSession()
    model = _build(monkeypatch, _FakeTokenizer(body_length=700), session)

    model.predict("long")

    ids = session.feeds[0]["input_ids"]
    mask = session.feeds[0]["attention_mask"]
    assert ids.shape[0] == 2
    assert mask[1].sum() < mask[0].sum()  # last window is shorter, hence padded
    assert (ids[mask == 0] == _FakeTokenizer.PAD).all()


def test_score_is_the_max_over_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    # Toxic token (1500) only falls in the 2nd window of a 1200-token body:
    # a first-window-only (truncating) implementation would score ~0.
    model = _build(monkeypatch, _FakeTokenizer(body_length=1200), _WindowSession())
    assert model.predict("long")["toxicity"] == pytest.approx(0.9975, abs=1e-3)

    clean = _build(monkeypatch, _FakeTokenizer(body_length=480), _WindowSession())
    assert clean.predict("long")["toxicity"] == pytest.approx(0.0025, abs=1e-3)


def test_huge_inputs_are_scored_in_bounded_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _WindowSession()
    model = _build(monkeypatch, _FakeTokenizer(body_length=9000), session)

    scores = model.predict("huge")

    assert len(session.feeds) > 1
    assert all(f["input_ids"].shape[0] <= OnnxModel.MAX_WINDOWS_PER_RUN for f in session.feeds)
    assert all(f["input_ids"].shape[1] <= 512 for f in session.feeds)
    assert scores["toxicity"] == pytest.approx(0.9975, abs=1e-3)  # max across batches too
