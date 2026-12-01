"""CommonSettings: the shared fields/config every service's Settings
inherits, exercised directly (each service's own tests cover its subclass's
additional fields and env overrides)."""

import pytest
from pydantic import ValidationError

from vigil_common.settings import CommonSettings


def test_defaults() -> None:
    settings = CommonSettings()

    assert settings.model_backend == "stub"
    assert settings.model_path is None
    assert settings.onnx_intra_op_threads == 0  # 0 = onnxruntime's default


def test_model_backend_is_read_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MODEL_BACKEND", "onnx")

    assert CommonSettings().model_backend == "onnx"


def test_model_path_is_read_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MODEL_PATH", "/some/model.onnx")

    assert CommonSettings().model_path == "/some/model.onnx"


def test_onnx_intra_op_threads_is_read_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ONNX_INTRA_OP_THREADS", "1")

    assert CommonSettings().onnx_intra_op_threads == 1


def test_negative_onnx_intra_op_threads_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ONNX_INTRA_OP_THREADS", "-1")

    with pytest.raises(ValidationError):
        CommonSettings()


def test_field_names_starting_with_model_do_not_raise() -> None:
    # Regression guard for the protected_namespaces=() setting: pydantic
    # would otherwise warn/raise on "model_*" field names colliding with
    # BaseModel's own namespace.
    CommonSettings()
