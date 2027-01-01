"""Offline tests; no game window or mouse required."""
import unittest
from unittest.mock import patch

import numpy as np

from minesweeper_copilot import runtime as rt


class RuntimeTests(unittest.TestCase):
    def test_unknown_backend_fails(self):
        with self.assertRaises(ValueError):
            rt.load_classifier(backend="invalid")

    def test_outdated_export_falls_back_only_in_auto(self):
        with patch.object(rt, "_metadata", return_value={}), patch.object(rt, "KerasClassifier") as keras:
            self.assertIs(rt.load_classifier(backend="auto"), keras.return_value)
            with self.assertRaises(ValueError):
                rt.load_classifier(backend="lite")
            keras.assert_called_once_with(rt.MODEL)

    def test_class_table_mismatch_is_fatal(self):
        with patch.object(rt, "net_encoder", {}), self.assertRaises(ValueError):
            rt.load_classifier(backend="auto")

    def test_lite_shapes_and_probabilities(self):
        try:
            lite = rt.load_classifier(backend="lite")
        except ImportError as exc:
            self.skipTest(str(exc))
        self.assertEqual(lite.output_shape, (None, len(rt.net_encoder)))
        with self.assertRaises(ValueError):
            lite(np.zeros((2, 16, 16, 3)))
        x = np.random.default_rng(1337).random((129, 32, 32, 3))
        p = lite(x, training=False)
        np.testing.assert_allclose(p.sum(1), 1, atol=1e-6)
        np.testing.assert_allclose(p[:2], lite(x[:2]), atol=1e-5)
        try:
            keras = rt.load_classifier(backend="keras")
        except ImportError as exc:
            self.skipTest(str(exc))
        np.testing.assert_allclose(p, keras(x), atol=1e-4)
