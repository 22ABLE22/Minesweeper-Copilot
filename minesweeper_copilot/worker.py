"""Private multiprocessing pipe; cancellation never queues behind inference."""
import multiprocessing as mp
from threading import Thread


def serve(pipe, cancel):
    # 初始化物理坐标和鼠标驱动，不在最后一次前台检查与点击之间导入。
    from .engine import Engine
    engine = Engine()
    parent = mp.parent_process()
    if parent is not None:
        def watch_parent():
            parent.join()
            cancel.set()
        Thread(target=watch_parent, daemon=True).start()
    try:
        while True:
            msg = pipe.recv()
            if msg["action"] == "shutdown":
                break
            try:
                if msg["action"] in ("step", "run"):
                    import pyautogui  # noqa: F401
                engine.run(msg, cancel, pipe.send)
            except Exception as exc:
                pipe.send(dict(type="error", message=str(exc) or type(exc).__name__))
            pipe.send(dict(type="done"))
    except (EOFError, BrokenPipeError, OSError):
        cancel.set()
    finally:
        pipe.close()
