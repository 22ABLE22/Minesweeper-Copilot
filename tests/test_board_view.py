"""Read-only board rendering; no desktop or mouse automation required."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from minesweeper_copilot.board_view import BoardView


class BoardViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.view = BoardView()
        self.view.resize(640, 400)
        self.view.show()
        self.addCleanup(self.view.close)
        self.addCleanup(self.view.deleteLater)
        self.frame = {
            "board": [[-2] * 6, [-1, 0, 1, 8, 9, 10]],
            "safe": [[0, 0]], "mines": [[0, 1]], "conflicts": [[0, 2]],
            "recommended": [[0, 3]],
            "probabilities": [[0.0, 1.0, 0.0, 0.17, 0.0001, 0.5]],
            "confidence": [[0.98] * 6],
        }
        self.view.set_frame(self.frame)

    def test_marks_and_probabilities(self):
        v = self.view
        normal = v.grab().toImage()
        self.assertEqual([v._tile(0, i)[2] for i in range(4)], ["✓", "×", "!", "1"])
        self.assertIn("局部约束", v.describe_cell(0, 0))
        self.assertIn("冲突", v.describe_cell(0, 2))
        self.assertNotIn("中雷率", v.describe_cell(0, 2))
        self.assertIn("建议 #1，非确定安全格", v.describe_cell(0, 3))
        self.assertIn("17.0%", v.describe_cell(0, 3))
        self.assertIn("98.0%", v.describe_cell(0, 3))
        self.assertNotIn("中雷率", v.describe_cell(1, 2))
        v.set_heatmap(True)
        self.assertNotEqual(normal, v.grab().toImage())
        self.assertEqual(v._tile(0, 4)[2], "<0.1%")
        self.assertEqual(v._tile(0, 5)[2], "50.0%")

    def test_absent_and_invalid_probabilities(self):
        v = self.view
        v.set_heatmap(True)
        for probs in (None, [], [[None]], [[float("nan")]], [[-1]], [[2]]):
            v.set_frame({"board": [[-2]], "probabilities": probs})
            self.assertIn("未计算", v.describe_cell(0, 0))
            self.assertFalse(v.grab().isNull())
        for board in (None, [], [[0], []]):
            v.set_frame({"board": board})
            v.focus_cell(1, 1)
            self.assertIsNone(v._at(QPointF(20, 20)))
            self.assertFalse(v.grab().isNull())

    def test_focus_zoom_drag_and_reset(self):
        v = self.view
        frame = {"board": [[-2] * 64 for _ in range(30)]}
        v.set_frame(frame)
        initial = v._step()
        v.focus_cell(14, 20)
        self.assertGreater(v._step(), initial)
        center = v._viewport().center()
        self.assertEqual(v._at(center), (14, 20))
        v.set_frame(frame)
        wheel = QWheelEvent(center, center, QPoint(), QPoint(0, 120),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                            Qt.ScrollPhase.ScrollUpdate, False)
        before = v._step()
        self.app.sendEvent(v, wheel)
        self.assertGreater(v._step(), before)
        self.assertEqual(v._at(center), (14, 20))
        QTest.mousePress(v, Qt.MouseButton.LeftButton, pos=center.toPoint())
        dest = center.toPoint() + QPoint(52, 0)
        QTest.mouseMove(v, dest)
        QTest.mouseRelease(v, Qt.MouseButton.LeftButton, pos=dest)
        self.assertEqual(v._at(center), (14, 19))
        self.assertIn("R15 C21", v.toolTip())
        QTest.mouseDClick(v, Qt.MouseButton.LeftButton, pos=dest)
        self.assertEqual(v._step(), initial)
        v.focus_cell(29, 63)
        self.assertEqual(v._at(v._viewport().bottomRight() - QPointF(5, 5)), (29, 63))
        self.assertFalse(v.grab().isNull())
        v.set_frame(self.frame)
        self.assertEqual(v._zoom, 1)
        self.assertIsNone(v._focus)
