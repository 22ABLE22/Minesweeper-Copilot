"""离屏运行，不启动引擎、不连接系统托盘、不访问用户配置。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    import PySide6
except ImportError:
    raise unittest.SkipTest("未安装 PySide6")

from PySide6.QtCore import QRect, QSettings, QSize, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QSystemTrayIcon

from minesweeper_copilot.dashboard import Dashboard, SettingsDialog, _free_corner
from minesweeper_copilot import settings


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enter_patch(patch.dict(os.environ, {"MINESWEEPER_HOME": tmp.name,
                                              "MINESWEEPER_CONFIG": str(Path(tmp.name) / "config.json")}))
        self.enter_patch(patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=False))
        settings.save(dict(BG_REGION=[80, 80, 200, 200], ROWS=10, COLS=10,
                           TOTAL_MINES=10, VERIFY_BY_PROB=True, VERIFY_BY_COLOR=True))
        self.prefs = QSettings(str(Path(tmp.name) / "prefs.ini"), QSettings.Format.IniFormat)
        self.w = Dashboard(preferences=self.prefs)
        self.addCleanup(self.w.close)
        self.messages = []
        self.w.command.connect(self.messages.append)
        self.w.show()
        self.app.processEvents()

    def enter_patch(self, context):
        self.addCleanup(context.stop)
        return context.start()

    def test_actions(self):
        self.assertTrue(self.w.auto_flag.isChecked())
        self.assertEqual(self.w.auto_flag.text(), "自动标雷")
        self.assertFalse(self.w.auto_guess.isChecked())
        self.w.auto_guess.setChecked(True)
        self.w.record.setChecked(True)
        for name in ("analyze", "step", "detect", "calibrate", "pause", "stop", "run"):
            self.w.buttons[name].click()
            self.assertEqual(self.messages[-1], dict(action=name, auto_flag=True, auto_guess=True, record=True, config=settings.load()))
        self.w.close()
        self.assertEqual(self.messages[-1]["action"], "shutdown")

    def test_preview_and_safety(self):
        original = settings.load()
        candidate = dict(original, ROWS=7, BG_REGION=[80, 80, 200, 140])
        with patch.object(SettingsDialog, "exec", return_value=QDialog.DialogCode.Rejected):
            self.w._settings(candidate)
        self.assertEqual(original, settings.load())
        dlg = SettingsDialog(self.w, candidate)
        dlg.inputs[6].setValue(70)
        dlg.save()
        self.assertEqual(settings.load(), original)
        dlg.inputs[6].setValue(1)
        dlg.checks["VERIFY_BY_COLOR"].setChecked(False)
        dlg.save()
        self.assertEqual(settings.load()["ROWS"], 7)
        self.w._request("step")
        self.assertFalse(self.messages)
        self.w._request("analyze")
        self.assertEqual(self.messages[-1]["action"], "analyze")

    def test_statistics_and_focus(self):
        event = dict(type="frame", board=[[1, -1], [-2, -2]], probabilities=[[0, 1], [.125, .875]],
                     recommended=[[1, 0]], confidence=[[1, 1], [.9, .95]], safe=[[1, 0]])
        self.w.on_event(event)
        self.assertEqual([s.text() for s in self.w.stats], ["1", "1", "1", "0", "0"])
        self.assertIn("12.5%", self.w.picks[0].text())
        with patch.object(self.w.board, "focus_cell") as focus:
            self.w.picks[0].click()
            focus.assert_called_once_with(1, 0)
        self.w.on_event(dict(event, conflicts=[[0, 0]]))
        self.assertNotIn("%", self.w.picks[0].text())
        self.assertFalse(self.messages)

    def test_theme_log_and_replay(self):
        self.w.dark.setChecked(True)
        self.assertTrue(self.prefs.value("dark", type=bool))
        self.w.on_event(dict(type="log", message="test"))
        self.assertIn("test", self.w.log.toPlainText())
        from minesweeper_copilot.replay import save_record
        save_record({"board": [[-2, 1]], "message": "test"})
        QTimer.singleShot(0, lambda: self.app.activeModalWidget().reject())
        self.w._replay()
        self.assertFalse(self.messages)

    def test_board_avoidance(self):
        screen = QRect(0, 0, 1280, 720)
        size = QSize(320, 220)
        self.assertIsNone(_free_corner(screen, size, screen))
        board = QRect(600, 0, 680, 720)
        corner = _free_corner(screen, size, board)
        self.assertIsNotNone(corner)
        self.assertFalse(QRect(corner, size).intersects(board))
