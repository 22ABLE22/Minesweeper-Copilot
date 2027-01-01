"""Win32 测试只用替身，不读取桌面也不触发鼠标操作。"""
from unittest import TestCase
from unittest.mock import Mock, patch

from minesweeper_copilot import windowing as w


class WindowTest(TestCase):
    def setUp(self):
        self.api = Mock()
        self.u = u = self.api.windll.user32
        u.GetForegroundWindow.return_value = 7
        u.IsIconic.return_value = False
        u.GetSystemMetrics.side_effect = [1920, 1080]
        u.SetThreadDpiAwarenessContext.return_value = 123
        self.api.windll.dwmapi.DwmGetWindowAttribute.return_value = 0
        self.region = (10, 20, 800, 600)
        for name, value in {
                "_win32": self.api, "_windows": [7],
                "_client_rect": self.region, "_process_name": "msedge.exe",
                "_title": "扫雷游戏网页版 - Minesweeper 和另外 5 个页面 - 个人 - Microsoft Edge",
        }.items():
            stub = patch.object(w, name, return_value=value)
            stub.start()
            self.addCleanup(stub.stop)

    def test_target(self):
        self.assertEqual(w.target_rect(7), self.region)
        self.assertEqual(w.require_target(self.region, expected=7), 7)
        self.u.SetThreadDpiAwarenessContext.assert_called_with(123)
        self.u.SetForegroundWindow.assert_not_called()

    def test_title(self):
        for suffix in ("", " - Google Chrome", " — Mozilla Firefox"):
            self.assertTrue(w._game_title("扫雷游戏网页版 - Minesweeper" + suffix))
        for title in ("检查扫雷程序可用性", "Minesweeper Copilot",
                      "22ABLE22/Minesweeper-Copilot · GitHub - Google Chrome",
                      "扫雷游戏网页版 - Minesweeper - GitHub - Microsoft Edge"):
            self.assertFalse(w._game_title(title))

    def test_edge_win32_zero_width_space(self):
        title = "扫雷游戏网页版 - Minesweeper 和另外 5 个页面 - 个人 - Microsoft\u200b Edge"
        w._title.return_value = title
        self.assertEqual(w.game_window(), (7, title))
        self.assertEqual(w.require_target(expected=7), 7)
        self.assertFalse(w._game_title(title.replace("个人", "Git\u200bHub")))
        self.assertFalse(w._game_title(title.replace("扫雷游戏网页版", "其他页面")))

    def test_wrong_process(self):
        w._process_name.return_value = "assistant.exe"
        self.assertEqual(w.game_window(), (None, None))
        self.assertRaises(RuntimeError, w.require_target)

    def test_minimized(self):
        self.u.IsIconic.return_value = True
        self.assertRaises(RuntimeError, w.require_target)

    def test_switch(self):
        self.assertRaises(RuntimeError, w.require_target, expected=8)
        self.u.GetForegroundWindow.side_effect = [7, 8]
        self.assertRaises(RuntimeError, w.require_target, self.region)

    def test_invalid_area(self):
        self.u.GetSystemMetrics.side_effect = lambda n: [1920, 1080][n]
        for area in ((9, 20, 800, 600), (10, 20, 800, 601), (10, 20, 0, 600),
                     (1, 2), (10, 20, 1.2, 30)):
            self.assertRaises(RuntimeError, w.require_target, area)
        w._client_rect.return_value = (-100, 0, 2000, 1200)
        self.assertRaises(RuntimeError, w.require_target, (-50, 0, 100, 100))

    def test_small_overlay(self):
        def rect(_, ptr):
            r = ptr._obj
            r.left, r.top, r.right, r.bottom = 50, 50, 52, 52
            return True
        w._windows.return_value = [42, 7]
        self.u.GetWindowRect.side_effect = rect
        self.assertRaisesRegex(RuntimeError, "遮挡", w.require_target, self.region)
        self.u.SetThreadDpiAwarenessContext.assert_called_with(123)

    def test_ambiguous(self):
        self.u.GetForegroundWindow.return_value = None
        w._windows.return_value = [7, 8]
        self.assertEqual(w.activate_game_window(), (None, False))
        self.u.SetForegroundWindow.assert_not_called()
