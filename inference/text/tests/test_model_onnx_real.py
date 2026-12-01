"""Real-model check for long inputs (skipped when the model files are absent).

The model is gitignored and absent from CI, so this only runs locally once
`models/` is populated (scripts/fetch_model.py, or copied out of the image).
Guards the regression the mocked tests cannot: onnxruntime rejecting >512
tokens, and toxic content at the END of a long text going unnoticed.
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
# Two short toxic sentences: a lone, mild one dilutes (~0.55) when buried in 9,000
# characters of benign context inside one window; this realistic abusive tail does not.
_TOXIC = (
    "Espèce d'imbécile, je te déteste, crève, tu es un déchet et personne ne veut de toi. "
    "Je vais te retrouver et te casser la gueule, sale con."
)


@pytest.fixture(scope="module")
def model() -> OnnxModel:
    return OnnxModel(str(_MODEL), str(_TOKENIZER), "real-test")


def _long_benign() -> str:
    return (_BENIGN * 30)[:9000]


def test_short_toxic_sentence_scores_high(model: OnnxModel) -> None:
    assert model.predict(_TOXIC)["toxicity"] > 0.9


def test_long_benign_text_scores_low_instead_of_failing(model: OnnxModel) -> None:
    start = time.perf_counter()
    score = model.predict(_long_benign())["toxicity"]
    print(f"benign 9000 chars: toxicity={score:.4f} in {time.perf_counter() - start:.2f}s")
    assert score < 0.1


def test_toxic_sentence_at_the_very_end_of_a_long_text_is_caught(model: OnnxModel) -> None:
    text = _long_benign() + " " + _TOXIC
    start = time.perf_counter()
    score = model.predict(text)["toxicity"]
    print(
        f"{len(text)} chars, toxic tail: toxicity={score:.4f} in {time.perf_counter() - start:.2f}s"
    )
    assert score > 0.85  # above the gateway's `rejected` threshold
