from dataclasses import dataclass
from pathlib import Path
from time import perf_counter_ns
from typing import Literal

import cv2
import numpy as np
import openvino as ov


EyeState = Literal["open", "closed"]
# The official gaze demo treats index 1 as open, matching the verified ONNX.
LABELS: tuple[EyeState, EyeState] = ("closed", "open")
DEFAULT_MODEL = (
    Path(__file__).resolve().parents[1]
    / "models" / "open-closed-eye-0001" / "open-closed-eye.onnx"
)


@dataclass
class EyePrediction:
    label: EyeState
    scores: dict[EyeState, float]
    inference_ms: float


class EyeClassifier:
    """Classify individual eye crops using the original ONNX model on CPU."""

    def __init__(self, model_path: str | Path = DEFAULT_MODEL) -> None:
        path = Path(model_path)
        if not path.is_file():
            raise FileNotFoundError(path)
        core = ov.Core()
        model = core.read_model(path)
        if tuple(model.input("input.1").shape) != (1, 3, 32, 32):
            raise ValueError("Unexpected eye model input shape.")
        if tuple(model.output("19").shape) != (1, 2, 1, 1):
            raise ValueError("Unexpected eye model output shape.")
        self._model = core.compile_model(model, "CPU")
        self._output = self._model.output("19")

    @staticmethod
    def preprocess(image: np.ndarray) -> np.ndarray:
        """Convert a nonempty HWC uint8 BGR crop to the model's float32 input."""
        if (image.ndim != 3 or image.shape[2] != 3
                or image.size == 0 or image.dtype != np.uint8):
            raise ValueError("Expected a nonempty uint8 BGR image with shape (H, W, 3).")
        resized = cv2.resize(image, (32, 32), interpolation=cv2.INTER_LINEAR)
        normalized = (resized.astype(np.float32) - 127.0) / 255.0
        return np.ascontiguousarray(normalized.transpose(2, 0, 1)[None])

    def classify(self, image: np.ndarray) -> EyePrediction:
        """Return raw Softmax scores and the elapsed synchronous inference time."""
        tensor = self.preprocess(image)
        request = self._model.create_infer_request()
        started = perf_counter_ns()
        result = request.infer([tensor])
        inference_ms = (perf_counter_ns() - started) / 1_000_000
        values = result[self._output].reshape(-1)
        scores = {label: float(value) for label, value in zip(LABELS, values, strict=True)}
        return EyePrediction(LABELS[int(values.argmax())], scores, inference_ms)
