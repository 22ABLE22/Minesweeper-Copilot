"""Inference adapters for the paired Keras / float32 Lite models.

MINESWEEPER_RUNTIME=auto (prefer standalone Lite), lite or keras.
A Lite-only package needs .tflite, .tflite.json and .classes.json.
"""
import hashlib
import json
import logging
import os
from pathlib import Path
from threading import Lock

import numpy as np

from .config import MODELS_DIR, net_encoder

MODEL = Path(MODELS_DIR) / "recognize_new.keras"


def _check_classes(path):
    labels = json.loads(path.with_suffix(".classes.json").read_text(encoding="utf-8"))
    if labels != {str(k): v for k, v in net_encoder.items()}:
        raise ValueError("模型类别表与配置不一致，请重新训练并导出模型")


def _metadata(path, data):
    return {"keras_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "lite_sha256": hashlib.sha256(data).hexdigest(),
            "classes": {str(k): v for k, v in net_encoder.items()}}


def _checked_bytes(path):
    data = path.with_suffix(".tflite").read_bytes()
    meta = json.loads(path.with_suffix(".tflite.json").read_text(encoding="utf-8"))
    if (meta.get("classes") != {str(k): v for k, v in net_encoder.items()}
            or meta.get("lite_sha256") != hashlib.sha256(data).hexdigest()
            or (path.exists() and meta != _metadata(path, data))):
        raise ValueError("轻量模型已过期或不匹配，请重新导出")
    return data


def _interpreter():
    try:
        from ai_edge_litert.interpreter import Interpreter
    except ImportError:
        try:
            from tflite_runtime.interpreter import Interpreter
        except ImportError:
            import tensorflow as tf
            return tf.lite.Interpreter
    return Interpreter


class LiteClassifier:
    """Serialize resize/invoke; cap peak workspace even on a 64 × 30 board."""
    backend = "lite"

    def __init__(self, data):
        self._engine = _interpreter()(model_content=data, num_threads=4)
        inp, = self._engine.get_input_details()
        out, = self._engine.get_output_details()
        if (inp["dtype"] != np.float32 or out["dtype"] != np.float32
                or tuple(inp["shape_signature"]) != (-1, 32, 32, 3)
                or tuple(out["shape_signature"]) != (-1, len(net_encoder))):
            raise ValueError("轻量模型输入或输出不匹配")
        self.output_shape = (None, len(net_encoder))
        self._input = inp["index"]
        self._output = out["index"]
        self._lock = Lock()
        self._size = 0

    def __call__(self, batch, training=False):
        x = np.asarray(batch, dtype=np.float32, order="C")
        if training or x.ndim != 4 or x.shape[1:] != (32, 32, 3) or not len(x):
            raise ValueError("需要非空的 (N,32,32,3) RGB 推理批次")
        result = np.empty((len(x), self.output_shape[1]), np.float32)
        with self._lock:
            for i in range(0, len(x), 128):
                part = x[i:i + 128]
                if self._size != len(part):
                    self._engine.resize_tensor_input(self._input, part.shape, strict=True)
                    self._engine.allocate_tensors()
                    self._size = len(part)
                self._engine.set_tensor(self._input, part)
                self._engine.invoke()
                result[i:i + len(part)] = self._engine.get_tensor(self._output)
        return result


class KerasClassifier:
    backend = "keras"

    def __init__(self, path):
        from keras.models import load_model
        self._model = load_model(str(path), compile=False)
        self.output_shape = self._model.output_shape
        if self.output_shape != (None, len(net_encoder)):
            raise ValueError("Keras 模型输出类别数不匹配")

    def __call__(self, batch, training=False):
        if training:
            raise ValueError("仅支持推理")
        return np.asarray(self._model(batch, training=False))


def load_classifier(path=None, *, backend=None):
    """Auto falls back only during initialization, never during a running batch."""
    path = Path(path or MODEL)
    backend = backend or os.getenv("MINESWEEPER_RUNTIME", "auto").lower()
    if backend not in ("auto", "lite", "keras"):
        raise ValueError("MINESWEEPER_RUNTIME 应为 auto、lite 或 keras")
    _check_classes(path)
    if backend == "lite" or (backend == "auto" and path.with_suffix(".tflite").exists()):
        try:
            return LiteClassifier(_checked_bytes(path))
        except (ImportError, OSError, ValueError, RuntimeError, AttributeError) as exc:
            if backend == "lite" or not path.exists():
                raise
            logging.getLogger(__name__).info("轻量模型不可用，改用 Keras: %s", exc)
    return KerasClassifier(path)
