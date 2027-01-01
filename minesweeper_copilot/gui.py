"""Qt 主线程只负责界面和命令；模型、识别、点击在隔离进程。"""
import multiprocessing as mp
import sys

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

from . import windowing
from .dashboard import Dashboard
from .worker import serve


class Controller(QObject):
    emergency = Signal()

    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.ctx = mp.get_context("spawn")
        self.cancel = self.ctx.Event()
        self.proc = self.pipe = self.busy = self.listener = None
        self.reason = None
        self.failed = False
        self.pending = None
        self.focus_timer = QTimer(self, singleShot=True)
        self.focus_timer.timeout.connect(self.after_minimize)
        self.detection_timeout = QTimer(self, singleShot=True)
        self.detection_timeout.timeout.connect(self.detection_stalled)
        self.timeout = QTimer(self, singleShot=True, interval=2500)
        self.timeout.timeout.connect(self.stop_stalled)
        self.timer = QTimer(self, interval=35)
        self.timer.timeout.connect(self.poll)
        self.timer.start()
        self.emergency.connect(lambda: self.command({"action": "stop"}))
        view.command.connect(self.command)

    def listen(self):
        from pynput.keyboard import Key, Listener

        def interrupt(key):
            if key == Key.esc and self.busy:
                self.cancel.set()
                self.emergency.emit()

        self.listener = Listener(on_press=interrupt)
        self.listener.start()
        self.listener.wait()

    def start(self):
        if self.proc is not None and self.proc.is_alive():
            return
        self.dispose()
        self.pipe, child = self.ctx.Pipe()
        self.proc = self.ctx.Process(target=serve, args=(child, self.cancel), daemon=True)
        self.proc.start()
        child.close()

    def dispose(self):
        if self.pipe is not None:
            self.pipe.close()
            self.pipe = None
        if self.proc is not None and self.proc.pid is not None:
            self.proc.join(timeout=0.5)
            if self.proc.is_alive():
                self.proc.terminate()
                self.proc.join(timeout=1)
            self.proc.close()
        self.proc = None

    def stop_stalled(self):
        if self.busy and self.cancel.is_set():
            self.dispose()
            self.busy = None
            self.cancel = self.ctx.Event()
            self.view._expand()
            self.view.on_event(dict(type="error", message="引擎未及时响应，已结束进程"))

    def close(self):
        self.focus_timer.stop()
        self.detection_timeout.stop()
        self.pending = None
        self.timeout.stop()
        self.timer.stop()
        self.cancel.set()
        if self.listener:
            self.listener.stop()
            self.listener = None
        if self.pipe and not self.busy:
            try:
                self.pipe.send(dict(action="shutdown"))
            except OSError:
                pass
        self.dispose()

    def command(self, cmd):
        action = cmd["action"]
        if action == "shutdown":
            self.close()
            return
        if action in ("pause", "stop"):
            self.cancel.set()
            if self.pending is not None:
                self.focus_timer.stop()
                self.pending = self.busy = None
                self.view._expand()
            elif self.busy:
                self.timeout.start()
            self.reason = "已暂停，可重新开始" if action == "pause" else "已停止"
            self.view.on_event(dict(type="status", message=self.reason))
            return
        if self.busy:
            self.view.on_event(dict(type="log", message="等待当前任务结束，不排队执行"))
            return
        self.reason = None
        try:
            if action in ("step", "run") and not (self.listener and self.listener.is_alive()):
                raise RuntimeError("紧急停止监听不可用，仅允许分析")
            self.cancel.clear()
            self.busy = action
            self.pending = dict(cmd)
            self.attempts = 0
            if action == "run":
                self.view._compact()
            else:
                self.view.mini.hide()
                self.view.showMinimized()
            # 连续模式也要等窗口动画结束，避免把助手本身截入首帧。
            self.focus_timer.start(400)
        except Exception as exc:
            self.fail(exc)

    def fail(self, exc):
        self.focus_timer.stop()
        self.pending = None
        self.cancel.set()
        self.busy = None
        self.view._expand()
        self.view.on_event(dict(type="error", message=str(exc)))

    def after_minimize(self):
        cmd = self.pending
        if cmd is None:
            return
        if self.cancel.is_set():
            self.fail("已取消")
            return
        try:
            self.attempts += 1
            if self.attempts == 1:
                # 系统通常已自动切回浏览器；只在用户发起操作时尝试一次激活。
                windowing.activate_game_window()
                self.focus_timer.start(180)
                return
            try:
                hwnd = windowing.require_target()
            except RuntimeError as exc:
                if self.attempts < 12:
                    self.focus_timer.start(120)
                    return
                raise RuntimeError("未能切回游戏。请让扫雷网页成为浏览器当前标签，保持浏览器展开，再从任务栏打开助手重试。") from exc
            self.pending = None
            self.dispatch(cmd, hwnd)
        except Exception as exc:
            self.fail(exc)

    def dispatch(self, cmd, hwnd):
        action = cmd["action"]
        if action == "calibrate":
            from .manual import manual
            result = manual(hwnd, cmd["config"])
            self.busy = None
            self.view._expand()
            if result:
                self.view.on_event(result)
            return
        self.start()
        self.busy = action
        self.failed = False
        self.view.on_event(dict(type="status", message="正在处理 · Esc 紧急停止"))
        self.pipe.send(dict(cmd, hwnd=hwnd))
        if action == "detect":
            self.detection_timeout.start(15000)

    def detection_stalled(self):
        if self.busy == "detect":
            self.cancel.set()
            self.dispose()
            self.cancel = self.ctx.Event()
            self.fail("定位超过 15 秒，请重试或手动标定")

    def poll(self):
        try:
            while self.pipe and self.pipe.poll():
                event = self.pipe.recv()
                if event["type"] in ("detection", "error", "done"):
                    self.detection_timeout.stop()
                if event["type"] == "done":
                    self.timeout.stop()
                    action, self.busy = self.busy, None
                    if self.reason:
                        self.view.on_event(dict(type="status", message=self.reason))
                    if action in ("step", "analyze", "detect") or self.reason or self.failed:
                        self.view._expand()
                elif not self.reason:
                    self.view.on_event(event)
                    if event.get("state") == "conflict":
                        self.view.on_event(dict(type="log", message="本轮未执行任何操作"))
                    self.failed = event.get("state") == "conflict"
                    if event["type"] == "error" or event.get("state") in ("waiting", "lost", "won", "blocked"):
                        self.reason = event["message"]
        except (EOFError, OSError):
            self.cancel.set()
            self.dispose()
            self.busy = None
            self.view._expand()
            self.view.on_event(dict(type="error", message="引擎异常退出，下次操作将重新加载"))


def main(argv=None):
    args = sys.argv if argv is None else argv
    app = QApplication.instance() or QApplication([sys.argv[0]])
    view = Dashboard()
    if "--selftest" in args:
        from .runtime import load_classifier
        from .vision import recognize
        from PIL import Image
        model = load_classifier()
        recognize(model, [[Image.new("RGB", (32, 32))]])
        view.show()
        app.processEvents()
        if view.grab().isNull():
            raise RuntimeError("界面渲染失败")
        view.close()
        print("selftest OK:", model.backend)
        return 0
    controller = Controller(view)
    try:
        controller.listen()
    except Exception as exc:
        view.on_event(dict(type="error", message=f"Esc 监听不可用：{exc}"))
    app.aboutToQuit.connect(controller.close)
    view.show()
    return app.exec()
