"""命令行快捷键。所有自动操作与 Qt 共享 Engine，无第二条点击路径。"""
import os
import threading

import numpy as np

from . import windowing
from .config import BG_REGION, ROWS, COLS, RECORD_PATH
from .engine import Engine, capture
from .inference import deal_board  # noqa: F401 兼容原导入
from .tools.collect import next_index
from .vision import (recognize, split_cells, verify_by_color, board_anomalies,
                     find_boom, is_win_board, check_model_classes)  # noqa: F401


def grab_cells(rows=ROWS, cols=COLS, region=BG_REGION):
    hwnd = windowing.require_target(region)
    image = capture(region)
    windowing.require_target(region, hwnd)
    return split_cells(image, rows, cols)


def get_cnn_board(model, cells=None, rows=ROWS, cols=COLS, region=BG_REGION):
    return recognize(model, cells if cells is not None else grab_cells(rows, cols, region))[0]


def record_board(model, path=RECORD_PATH):
    cells = grab_cells()
    board = get_cnn_board(model, cells)
    counters = {}
    for (r, c), value in np.ndenumerate(board):
        cls = int(value)
        folder = os.path.join(path, str(cls))
        os.makedirs(folder, exist_ok=True)
        if cls not in counters:
            counters[cls] = next_index(folder, cls)
        cells[r][c].save(os.path.join(folder, f"{cls}_{counters[cls]:04d}.png"))
        counters[cls] += 1


def report(event):
    print(event.get("message", ""), flush=True)
    for r, c in event.get("recommended", []):
        print("第 %d 行第 %d 列：中雷概率 %.1f%%" % (r+1, c+1, 100*event["probabilities"][r][c]))


def main():
    import pyautogui  # noqa: F401 预加载驱动
    from pynput.keyboard import Key, Listener
    from .runtime import load_classifier
    engine = Engine()
    engine.model = load_classifier()
    cancel, busy = threading.Event(), threading.Lock()

    def task(key):
        try:
            if key == "r":
                record_board(engine.model)
            elif key in ("s", "c"):
                from PIL import Image
                cells = grab_cells()
                if key == "s":
                    print(get_cnn_board(engine.model, cells))
                else:
                    Image.fromarray(np.vstack([np.hstack([np.asarray(tile.resize((32, 32)))
                                                         for tile in row]) for row in cells])).show()
            else:
                engine.run(dict(action="run" if key in "bz" else "step",
                                auto_flag=key in "xz"), cancel, report)
        except Exception as exc:
            print("[stop]", exc, flush=True)
        finally:
            busy.release()

    def on_press(key):
        ch = (getattr(key, "char", None) or "").lower()
        if key == Key.esc or ch == "q":
            cancel.set()
            return False if ch == "q" else None
        if ch and ch in "abxzrcs" and busy.acquire(False):
            cancel.clear()
            threading.Thread(target=task, args=(ch,), daemon=True).start()

    print("开始监听：前台游戏 A/X 单步，B/Z 连续（X/Z 由网页标雷），Esc 停止，Q 退出，S 矩阵，C 棋盘，R 采样", flush=True)
    try:
        with Listener(on_press=on_press) as listener:
            listener.join()
    finally:
        cancel.set()
        if busy.acquire(timeout=2):
            busy.release()
