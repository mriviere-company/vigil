"""Unit tests for OnnxModel, with the onnxruntime/tokenizers boundary mocked
out so this is fully testable without the real model file (fetched
separately by scripts/fetch_model.py, gitignored, not present in CI/dev).
"""

import itertools
import re
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest

from app.model import OnnxModel


class _FakeEncoding:
    def __init__(self, ids: list[int], offsets: list[tuple[int, int]], special: list[int]) -> None:
        self.ids = ids
        self.offsets = offsets
        self.special_tokens_mask = special


class _FakeTokenizer:
    """One token per whitespace-separated word, wrapped in BOS ... EOS like
    XLM-R. Word n gets id 1000 + n (so tests can check coverage and order),
    except the word "TOXIC", which gets TOXIC_ID. Offsets include the
    preceding whitespace, as the real XLM-R tokenizer's "▁word" tokens do.
    """

    BOS, EOS, PAD = 0, 2, 1
    TOXIC_ID = 7

    def __init__(self) -> None:
        self.truncation_disabled = False
        self.padding_disabled = False

    def no_truncation(self) -> None:
        self.truncation_disabled = True

    def no_padding(self) -> None:
        self.padding_disabled = True

    def token_to_id(self, token: str) -> int | None:
        return self.PAD if token == "<pad>" else None

    def encode(self, content: str) -> _FakeEncoding:
        ids, offsets = [self.BOS], [(0, 0)]
        for n, word in enumerate(re.finditer(r"\S+", content)):
            ids.append(self.TOXIC_ID if word.group() == "TOXIC" else 1000 + n)
            start = word.start()
            offsets.append((start - 1 if start > 0 else start, word.end()))
        ids.append(self.EOS)
        offsets.append((0, 0))
        return _FakeEncoding(ids, offsets, [1, *[0] * (len(ids) - 2), 1])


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


def _sentences(count: int, words: int, toxic_at: int | None = None) -> str:
    """`count` sentences of `words` words each; sentence `toxic_at` is all TOXIC."""
    sentences = []
    for i in range(count):
        body = ["TOXIC" if i == toxic_at else "w"] * words
        sentences.append(" ".join(body) + ".")
    return " ".join(sentences)


class _RecordingSession:
    """Records every feed; each row's logit comes from `score_row(ids, mask)`."""

    def __init__(self, score_row: Callable[[np.ndarray, np.ndarray], float]) -> None:
        self.feeds: list[dict[str, Any]] = []
        self._score_row = score_row

    def get_inputs(self) -> list[Any]:
        class _Input:
            def __init__(self, name: str) -> None:
                self.name = name

        return [_Input("input_ids"), _Input("attention_mask")]

    def run(self, output_names: list[str] | None, feed: dict[str, Any]) -> list[np.ndarray]:
        self.feeds.append(feed)
        logits = [
            self._score_row(ids, mask)
            for ids, mask in zip(feed["input_ids"], feed["attention_mask"], strict=True)
        ]
        return [np.array(logits, dtype=np.float32)[:, None]]

    def rows(self) -> list[list[int]]:
        """Every scored sequence, padding stripped."""
        return [
            [int(t) for t in ids[mask == 1]]
            for feed in self.feeds
            for ids, mask in zip(feed["input_ids"], feed["attention_mask"], strict=True)
        ]


def _diluted(ids: np.ndarray, mask: np.ndarray) -> float:
    """Like the real model: toxic tokens are only noticed when they are a
    noticeable share (>= 20%) of the sequence, so benign context dilutes them."""
    attended = ids[mask == 1]
    share = float((attended == _FakeTokenizer.TOXIC_ID).sum()) / len(attended)
    return 6.0 if share >= 0.2 else -6.0


_HIGH = 1 / (1 + np.exp(-6.0))
_LOW = 1 / (1 + np.exp(6.0))


def _build(
    monkeypatch: pytest.MonkeyPatch, session: Any, tokenizer: _FakeTokenizer | None = None
) -> OnnxModel:
    fake_tokenizer = tokenizer or _FakeTokenizer()
    monkeypatch.setattr("app.model.Tokenizer.from_file", lambda _path: fake_tokenizer)
    monkeypatch.setattr("app.model.InferenceSession", lambda *_a, **_k: session)
    return OnnxModel(
        model_path="/fake/model.onnx", tokenizer_path="/fake/tokenizer.json", model_version="v1"
    )


def test_tokenizer_truncation_and_padding_are_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    # Chunking needs the full sequence: a truncation config shipped in
    # tokenizer.json would silently drop the tail of a long text.
    tokenizer = _FakeTokenizer()
    _build(monkeypatch, _RecordingSession(_diluted), tokenizer)

    assert tokenizer.truncation_disabled
    assert tokenizer.padding_disabled


def test_short_text_is_one_unpadded_pass_on_the_whole_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # <= SINGLE_PASS_TOKENS: exactly the original single-pass behaviour
    # (latency and benchmark numbers of short texts must not change).
    session = _RecordingSession(_diluted)
    model = _build(monkeypatch, session)
    text = _sentences(count=5, words=20)  # 100 words + BOS/EOS = 102 tokens

    model.predict(text)

    assert len(session.feeds) == 1
    feed = session.feeds[0]
    assert feed["input_ids"].shape == (1, 102)
    assert feed["input_ids"][0].tolist() == _FakeTokenizer().encode(text).ids
    assert feed["attention_mask"].all()


@pytest.mark.parametrize(
    ("words", "feeds"),
    [(OnnxModel.SINGLE_PASS_TOKENS - 2, 1), (OnnxModel.SINGLE_PASS_TOKENS - 1, 2)],
    ids=["at-the-limit", "one-over"],
)
def test_single_pass_limit_counts_special_tokens(
    monkeypatch: pytest.MonkeyPatch, words: int, feeds: int
) -> None:
    # words + BOS/EOS: exactly SINGLE_PASS_TOKENS stays one pass; one more
    # token adds the chunks (scored in their own batch, apart from the whole).
    session = _RecordingSession(_diluted)
    model = _build(monkeypatch, session)

    model.predict(" ".join(["w"] * words))

    assert len(session.feeds) == feeds


def test_medium_text_is_scored_whole_and_by_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _RecordingSession(_diluted)
    model = _build(monkeypatch, session)
    text = _sentences(count=16, words=20)  # 320 words: > 128, <= 512 tokens
    whole = _FakeTokenizer().encode(text).ids

    model.predict(text)

    rows = session.rows()
    assert whole in rows  # the whole text, as one sequence
    chunks = [row for row in rows if row != whole]
    assert len(chunks) >= 3
    assert all(len(row) <= OnnxModel.CHUNK_TOKENS for row in chunks)
    # The whole text never shares a batch with (and pads) the short chunks.
    assert all(
        feed["input_ids"].shape[1] <= OnnxModel.CHUNK_TOKENS
        for feed in session.feeds
        if feed["input_ids"].shape[1] != len(whole)
    )
    assert any(feed["input_ids"].shape == (1, len(whole)) for feed in session.feeds)


def test_toxic_sentence_diluted_in_the_whole_text_is_caught_by_its_chunk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 20 toxic tokens in 322: diluted (6%) as a whole, 33% of their chunk.
    text = _sentences(count=16, words=20, toxic_at=13)
    model = _build(monkeypatch, _RecordingSession(_diluted))
    assert model.predict(text)["toxicity"] == pytest.approx(_HIGH, abs=1e-6)

    clean = _build(monkeypatch, _RecordingSession(_diluted))
    assert clean.predict(_sentences(count=16, words=20))["toxicity"] == pytest.approx(
        _LOW, abs=1e-6
    )


def test_score_is_the_max_of_whole_text_and_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    text = _sentences(count=16, words=20)
    whole_len = len(_FakeTokenizer().encode(text).ids)

    # Whole text scores higher (cross-sentence context): the whole text wins.
    def whole_high(ids: np.ndarray, mask: np.ndarray) -> float:
        return 2.0 if int(mask.sum()) == whole_len else -2.0

    model = _build(monkeypatch, _RecordingSession(whole_high))
    assert model.predict(text)["toxicity"] == pytest.approx(1 / (1 + np.exp(-2.0)), abs=1e-6)

    # One chunk scores higher than the whole text: that chunk wins.
    def one_chunk_high(ids: np.ndarray, mask: np.ndarray) -> float:
        if int(mask.sum()) == whole_len:
            return -2.0
        return 3.0 if 1000 + 200 in ids else -4.0

    model = _build(monkeypatch, _RecordingSession(one_chunk_high))
    assert model.predict(text)["toxicity"] == pytest.approx(1 / (1 + np.exp(-3.0)), abs=1e-6)


def test_sentences_are_packed_whole_into_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    # 20-word sentences, 62 body tokens per chunk: 3 sentences (60 tokens)
    # per chunk, never a sentence cut in two.
    session = _RecordingSession(_diluted)
    model = _build(monkeypatch, session)
    text = _sentences(count=16, words=20)

    model.predict(text)

    whole = _FakeTokenizer().encode(text).ids
    chunks = [row for row in session.rows() if row != whole]
    assert [len(row) - 2 for row in chunks] == [60, 60, 60, 60, 60, 20]
    for row in chunks:
        assert row[0] == _FakeTokenizer.BOS
        assert row[-1] == _FakeTokenizer.EOS
        assert (row[1] - 1000) % 20 == 0  # each chunk starts on a sentence


def test_newline_is_a_sentence_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _RecordingSession(_diluted)
    model = _build(monkeypatch, session)
    text = "\n".join(" ".join(["w"] * 50) for _ in range(4))  # no punctuation at all

    model.predict(text)

    whole = _FakeTokenizer().encode(text).ids
    chunks = [row for row in session.rows() if row != whole]
    assert [len(row) - 2 for row in chunks] == [50, 50, 50, 50]


def test_long_text_is_scored_by_chunks_only_covering_every_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _RecordingSession(_diluted)
    model = _build(monkeypatch, session)
    text = _sentences(count=50, words=30)  # 1,500 words: > 512 tokens

    model.predict(text)

    rows = session.rows()
    assert all(len(row) <= OnnxModel.CHUNK_TOKENS for row in rows)  # no 512-token pass
    assert all(f["input_ids"].shape[1] <= OnnxModel.CHUNK_TOKENS for f in session.feeds)
    covered = {t for row in rows for t in row if t >= 1000}
    assert covered == set(range(1000, 2500))


def test_unpunctuated_long_sentence_is_split_into_overlapping_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _RecordingSession(_diluted)
    model = _build(monkeypatch, session)
    text = " ".join(["w"] * 600)  # one 600-token "sentence"

    model.predict(text)

    rows = session.rows()
    assert len(rows) >= 5
    assert all(len(row) <= OnnxModel.CHUNK_TOKENS for row in rows)
    bodies = [row[1:-1] for row in rows]
    for a, b in itertools.pairwise(bodies):
        assert a[-OnnxModel.CHUNK_OVERLAP :] == b[: OnnxModel.CHUNK_OVERLAP]
    assert {t for body in bodies for t in body} == set(range(1000, 1600))


def test_overlong_sentence_between_short_ones_keeps_order_and_coverage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _RecordingSession(_diluted)
    model = _build(monkeypatch, session)
    text = " ".join(["a b c.", " ".join(["w"] * 300) + ".", "d e f."])

    model.predict(text)

    whole = _FakeTokenizer().encode(text).ids
    chunks = [row[1:-1] for row in session.rows() if row != whole]
    assert chunks[0] == [1000, 1001, 1002]  # the short sentence, flushed alone
    assert chunks[-1] == [1303, 1304, 1305]
    assert {t for body in chunks for t in body} == set(range(1000, 1306))


def test_padding_is_masked_and_uses_the_pad_token(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _RecordingSession(_diluted)
    model = _build(monkeypatch, session)

    model.predict(_sentences(count=16, words=20))  # chunks of 62 x 5 and 22 tokens

    padded = [f for f in session.feeds if f["input_ids"].shape[0] > 1]
    assert padded
    for feed in padded:
        ids, mask = feed["input_ids"], feed["attention_mask"]
        assert not mask.all()
        assert (ids[mask == 0] == _FakeTokenizer.PAD).all()


def test_huge_inputs_are_scored_in_bounded_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _RecordingSession(_diluted)
    model = _build(monkeypatch, session)
    text = _sentences(count=300, words=30, toxic_at=299)  # toxic in the very last batch

    scores = model.predict(text)

    assert len(session.feeds) > 1
    assert all(f["input_ids"].shape[0] <= OnnxModel.MAX_SEQUENCES_PER_RUN for f in session.feeds)
    assert scores["toxicity"] == pytest.approx(_HIGH, abs=1e-6)  # max across batches too


def _captured_session_options(monkeypatch: pytest.MonkeyPatch, threads: int) -> Any:
    captured: dict[str, Any] = {}

    def fake_session(*_args: Any, **kwargs: Any) -> _FakeSession:
        captured.update(kwargs)
        return _FakeSession(logits=[[0.0]])

    monkeypatch.setattr("app.model.Tokenizer.from_file", lambda _path: _FakeTokenizer())
    monkeypatch.setattr("app.model.InferenceSession", fake_session)
    OnnxModel(
        model_path="/fake/model.onnx",
        tokenizer_path="/fake/tokenizer.json",
        model_version="v1",
        intra_op_threads=threads,
    )
    return captured["sess_options"]


def test_thread_count_reaches_session_options(monkeypatch: pytest.MonkeyPatch) -> None:
    options = _captured_session_options(monkeypatch, threads=1)

    assert options.intra_op_num_threads == 1
    assert options.inter_op_num_threads == 1


def test_zero_threads_keeps_onnxruntime_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    options = _captured_session_options(monkeypatch, threads=0)

    assert options.intra_op_num_threads == 0  # 0 = let onnxruntime decide
    assert options.inter_op_num_threads == 0


def test_thread_setting_is_read_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from app import main

    captured: dict[str, Any] = {}
    monkeypatch.setattr(main, "OnnxModel", lambda **kwargs: captured.update(kwargs))
    monkeypatch.setenv("MODEL_BACKEND", "onnx")
    monkeypatch.setenv("MODEL_PATH", "/fake/model.onnx")
    monkeypatch.setenv("TOKENIZER_PATH", "/fake/tokenizer.json")
    monkeypatch.setenv("ONNX_INTRA_OP_THREADS", "1")

    main._load_backend()

    assert captured["intra_op_threads"] == 1
