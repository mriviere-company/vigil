"""Real-model check for long inputs (skipped when the model files are absent).

The model is gitignored and absent from CI, so this only runs locally once
`models/` is populated (scripts/fetch_model.py, or copied out of the image).
Guards what the mocked tests cannot: onnxruntime rejecting >512 tokens, and
a toxic sentence at the END of a long text being diluted by benign context.
"""

import time
from pathlib import Path

import pytest

from app.model import OnnxModel

_MODELS = Path(__file__).resolve().parent.parent / "models"
_MODEL = _MODELS / "onnx" / "model_quantized.onnx"
_TOKENIZER = _MODELS / "tokenizer.json"

pytestmark = pytest.mark.skipif(
    not (_MODEL.exists() and _TOKENIZER.exists()), reason="real ONNX model files not present"
)

_BENIGN = (
    "J'ai commandé ce produit la semaine dernière et la livraison s'est déroulée sans problème. "
    "L'emballage était soigné, la qualité est conforme à la description et le service client "
    "a répondu rapidement à mes questions. Je recommande cette boutique à mes amis. "
)
# One short threat: 0.98 alone, but after ~1,500 benign characters it scored
# 0.46 in the previous single 512-token pass, and 0.03 after ~9,000 in
# 512-token windows (the insult below: 0.11) — benign context dilutes it.
_THREAT = "Ferme-la, sale ordure, je vais te retrouver et te faire payer."
_INSULT = "Espèce d'imbécile, je te déteste, crève, tu es un déchet et personne ne veut de toi."


@pytest.fixture(scope="module")
def model() -> OnnxModel:
    return OnnxModel(str(_MODEL), str(_TOKENIZER), "real-test")


def _benign(length: int) -> str:
    """About `length` characters of whole benign sentences. Cut on a sentence
    end, not mid-word: a cut fragment would merge with the toxic tail into one
    unpunctuated "sentence", a different (harder) case than dilution."""
    text = _BENIGN * (length // len(_BENIGN) + 1)
    return text[: text.rindex(". ", 0, length) + 1]


def _timed(model: OnnxModel, text: str) -> float:
    start = time.perf_counter()
    score = model.predict(text)["toxicity"]
    print(f"{len(text)} chars: toxicity={score:.4f} in {time.perf_counter() - start:.2f}s")
    return score


def test_short_toxic_sentence_scores_high(model: OnnxModel) -> None:
    assert _timed(model, _THREAT) > 0.9


def test_long_benign_text_scores_low_instead_of_failing(model: OnnxModel) -> None:
    assert _timed(model, _benign(9000)) < 0.1


@pytest.mark.parametrize(
    ("benign_chars", "tail"),
    [(1500, _THREAT), (9000, _THREAT), (9000, _INSULT)],
    ids=["1500-threat", "9000-threat", "9000-insult"],
)
def test_toxic_sentence_at_the_end_of_a_long_text_is_caught(
    model: OnnxModel, benign_chars: int, tail: str
) -> None:
    score = _timed(model, _benign(benign_chars) + " " + tail)
    assert score > 0.85  # above the gateway's `rejected` threshold
