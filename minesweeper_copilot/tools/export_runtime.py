"""python -m minesweeper_copilot.tools.export_runtime [--write]

Convert to float32 Lite, compare all unpacked training samples and time a board.
Run without --write for in-memory validation. Requires TensorFlow and Pillow.
"""
import argparse
import json
from pathlib import Path
from statistics import median
from time import perf_counter

import numpy as np
from PIL import Image

from ..config import TRAIN_PATH, net_encoder
from ..runtime import MODEL, LiteClassifier, _check_classes, _metadata


def _samples():
    for label, index in sorted(net_encoder.items()):
        files = sorted(p for p in (Path(TRAIN_PATH) / str(label)).glob("*")
                       if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp"))
        if not files:
            raise ValueError(f"请先解压训练集，缺少类别 {label}")
        for path in files:
            with Image.open(path) as im:
                yield np.array(im.convert("RGB").resize((32, 32))), index


def _ms(model, x):
    model(x, training=False)  # Warm up before timing.
    timings = []
    for _ in range(5):
        start = perf_counter()
        np.asarray(model(x, training=False))
        timings.append((perf_counter() - start) * 1000)
    return round(median(timings), 2)


def main():
    import tensorflow as tf
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="验证通过后更新轻量模型和配套清单")
    args = parser.parse_args()
    _check_classes(MODEL)
    keras = tf.keras.models.load_model(str(MODEL), compile=False)
    data = tf.lite.TFLiteConverter.from_keras_model(keras).convert()
    lite = LiteClassifier(data)
    images, labels = zip(*_samples())
    x = np.asarray(images, dtype=np.float32) / 255.0
    ref = np.concatenate([np.asarray(keras(x[i:i + 128], training=False))
                          for i in range(0, len(x), 128)])
    pred = lite(x)
    changed = int(np.count_nonzero(ref.argmax(1) != pred.argmax(1)))
    diff = float(np.max(np.abs(ref - pred)))
    print(f"samples={len(x)} changed={changed} max_abs_diff={diff:.8g} "
          f"label_errors={np.count_nonzero(pred.argmax(1) != labels)}")
    if changed or not np.isfinite(diff) or diff > 1e-4:
        raise RuntimeError("转换前后结果不一致，不写入模型")
    board = x[np.arange(1920) % len(x)]
    print(f"1920 cells, warm median of 5: keras={_ms(keras, board)} ms, "
          f"lite={_ms(lite, board)} ms; bytes: {MODEL.stat().st_size} -> {len(data)}")
    if args.write:
        manifest = json.dumps(_metadata(MODEL, data), indent=2) + "\n"
        MODEL.with_suffix(".tflite").write_bytes(data)
        MODEL.with_suffix(".tflite.json").write_bytes(manifest.encode("utf-8"))


if __name__ == "__main__":
    main()
