"""Single-monitor handoff. Real Qt widgets, no desktop capture or clicks."""
import os
from unittest.mock import Mock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from minesweeper_copilot import gui


@pytest.fixture
def setup(monkeypatch):
    app = QApplication.instance() or QApplication([])
    view = gui.Dashboard()
    control = gui.Controller(view)
    view.show()
    app.processEvents()
    monkeypatch.setattr(control, "start", Mock())
    monkeypatch.setattr(gui.windowing, "activate_game_window", Mock(return_value=(None, False)))
    monkeypatch.setattr(gui.windowing, "require_target", Mock(return_value=42))
    control.pipe = Mock()
    control.pipe.poll.return_value = False
    try:
        yield view, control
    finally:
        control.pipe = None
        view.close()
        app.processEvents()


def advance(control):
    assert control.focus_timer.isActive()
    control.focus_timer.stop()
    control.after_minimize()


def test_preview_after_delayed_focus(setup, monkeypatch):
    view, c = setup
    gui.windowing.require_target.side_effect = [RuntimeError("switching"),42]
    view.buttons["detect"].click()
    assert view.isMinimized() and not view.mini.isVisible()
    gui.windowing.activate_game_window.assert_not_called()
    advance(c)
    advance(c)
    c.pipe.send.assert_not_called()
    advance(c)
    assert c.pipe.send.call_args.args[0]["hwnd"] == 42
    assert c.detection_timeout.isActive()
    preview = Mock(side_effect=lambda *args: not view.isMinimized())
    monkeypatch.setattr(view, "_settings", preview)
    c.pipe.poll.side_effect = [True,True,False]
    c.pipe.recv.side_effect = [dict(type="detection",image="preview",config={}),dict(type="done")]
    c.poll()
    preview.assert_called_once_with({},"preview")
    assert not view.isMinimized() and c.busy is None and not c.detection_timeout.isActive()


def test_missing_browser_restores_window(setup):
    view, c = setup
    gui.windowing.require_target.side_effect = RuntimeError("missing")
    c.command({"action":"detect"})
    for _ in range(12):
        advance(c)
    assert not view.isMinimized() and c.busy is None
    assert "未能切回" in view.status.text()
    c.pipe.send.assert_not_called()


def test_cancel_before_focus(setup):
    view, c = setup
    c.command({"action":"detect"})
    c.command({"action":"stop"})
    c.after_minimize()
    assert not view.isMinimized() and not c.focus_timer.isActive()
    c.pipe.send.assert_not_called()


def test_detection_timeout(setup):
    view, c = setup
    c.command({"action":"detect"})
    advance(c)
    advance(c)
    c.detection_stalled()
    assert not view.isMinimized() and c.busy is None
    assert "15 秒" in view.status.text()


def test_silent_run_when_board_fills_screen(setup, monkeypatch):
    view, c = setup
    tray = Mock()
    monkeypatch.setattr(view, "tray", tray)
    monkeypatch.setattr("minesweeper_copilot.dashboard._free_corner", lambda *_: None)
    c.listener = Mock()
    c.command({"action":"run"})
    assert not view.isVisible() and not view.mini.isVisible()
    c.pipe.send.assert_not_called()
    advance(c)
    c.pipe.send.assert_not_called()
    advance(c)
    c.pipe.send.assert_called_once_with({"action":"run", "hwnd":42})
    view.on_event(dict(type="frame", state="waiting", message="等待"))
    view.on_event(dict(type="status", status="paused", message="暂停"))
    view.on_event(dict(type="error", message="识别冲突"))
    tray.showMessage.assert_not_called()
    tray.setToolTip.assert_called_with("识别冲突")
