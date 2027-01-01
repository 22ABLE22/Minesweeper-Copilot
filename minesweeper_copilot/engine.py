"""单线程执行的引擎；调用方独立持有可随时设置的取消事件。"""
import time

import numpy as np
from PIL import ImageChops, ImageGrab

from . import config, settings, solver, vision, windowing
from .counter import read_remaining
from .detector import aligned
from .inference import deal_board
from .runtime import load_classifier


def options(values):
    cfg = {k: getattr(config, k) for k in settings.MUTABLE_KEYS}
    cfg.update(settings.normalize(values))
    rows, cols = cfg["ROWS"], cfg["COLS"]
    _, _, w, h = cfg["BG_REGION"]
    if min(w/cols, h/rows) < 8 or abs(w/cols - h/rows) > 0.5 or rows*cols > 10000:
        raise ValueError("棋盘格尺寸不合理，请重新标定（最小 8px，最多 10000 格）")
    if cfg["TOTAL_MINES"] >= rows*cols:
        raise ValueError("雷数必须小于格数")
    return cfg


def capture(region):
    x, y, w, h = region
    return ImageGrab.grab((x, y, x+w, y+h)).convert("RGB")


def coordinates(cells):
    return [[int(r), int(c)] for r, c in sorted(cells)]


def analyze(model, image, cfg, total=None, hints=True):
    """只分析传入的棋盘图；可用离线固定样本测试，不会移动鼠标。"""
    start = time.perf_counter()
    cells = vision.split_cells(image, cfg["ROWS"], cfg["COLS"])
    board, confidence, gap, conflicts, bad, unique = vision.inspect_cells(
        model, cells, cfg["VERIFY_BY_COLOR"])
    # 凸起空格的 softmax 通常仅 0.73~0.89，另有像素起伏复核。
    threshold = np.where(board == -2, 0.70, 0.90)
    weak = (confidence < threshold) | (gap < 0.25)
    conflicts.update(zip(*np.where(weak)))
    count = board.size
    now = time.perf_counter()
    frame = dict(type="frame", unique_tiles=unique, board=board.tolist(), region=list(cfg["BG_REGION"]),
                 safe=[], mines=[], conflicts=coordinates(conflicts), recommended=[],
                 confidence=confidence.round(5).tolist(), min_margin=float(gap.min()),
                 recognition_ms=round((now-start)*1000, 1), probabilities=None, actions=[],
                 backend=getattr(model, "backend", "unknown"))

    def finish(state, message):
        frame.update(state=state, message=message,
                     inference_ms=round((time.perf_counter()-now)*1000, 1))
        return frame

    frame["anomaly_count"] = bad
    if bad > count * vision.BOARD_ANOMALY_MAX:
        return finish("blocked", f"画面不像扫雷棋盘（异常 {bad}/{count} 格），请检查前台窗口与标定")
    if conflicts:
        return finish("conflict", f"{len(conflicts)} 格颜色冲突或置信度不足，未操作")
    if vision.find_boom(board) or np.any(board == vision.MINE_CLASS):
        return finish("lost", "识别到地雷，已停止")
    proof = solver.forced_moves(board)
    if proof is None:
        return finish("conflict", "局部约束矛盾或计算超限，请检查标旗和标定")
    if vision.is_win_board(board):
        return finish("won", "所有安全格已翻开")
    if not np.any(board >= 0):
        return finish("waiting", "请先手动打开第一格")
    safe, mines = proof
    clicks, flags = deal_board(board)
    if (not all((r-1, c-1) in safe for r, c in clicks) or
            not all((r-1, c-1) in mines for r, c in flags) or safe & mines):
        return finish("blocked", "四步推理与局部证明不一致，已停止")
    frame.update(safe=coordinates(safe), mines=coordinates(mines))
    flags_count = int(np.count_nonzero(board == -1))
    if total is not None:
        total += flags_count
    total = cfg["TOTAL_MINES"] or total
    frame["total_mines"] = total
    frame["estimated"] = total is None
    if total is not None and not flags_count+len(mines) <= total <= flags_count+int((board == -2).sum())-len(safe):
        return finish("blocked", "雷数与棋盘不一致，检查计数器或设置")
    note = ""
    if hints or not safe:
        info = {}
        p = solver.solve_prob(board, total if total is not None else solver.estimate_total_mines(board), info)
        if p is not None:
            frame["probabilities"] = p.tolist()
            if not safe:
                ranking = sorted((float(p[r,c]), r, c) for r,c in zip(*np.where(board == -2))
                                 if (r,c) not in mines and p[r,c] < 1)
                frame["recommended"] = [[int(r),int(c)] for _,r,c in ranking[:3]]
            if total is None:
                note = " · 雷数为估算，概率仅供参考"
        elif total is not None and info.get("reason") in ("infeasible", "flag_mismatch"):
            return finish("blocked", "总雷数与棋盘约束不相容")
        else:
            note = " · 无可靠全局概率"
    if not safe and not mines:
        return finish("waiting", "没有确定动作，请手动选择" + note)
    return finish("ready", f"已证明 {len(safe)} 格安全，{len(mines)} 格必雷" + note)


def click(x, y, right):
    import pyautogui
    pyautogui.click(x=x, y=y, button="right" if right else "left", _pause=False)


def plan_guess(frame, auto_flag):
    """只在没有可执行的确定动作时，单独规划一次猜测。"""
    if (frame["state"] not in ("waiting", "ready") or frame["safe"]
            or (frame["mines"] and not auto_flag) or not frame.get("recommended")):
        return
    r, c = frame["recommended"][0]
    risk = frame["probabilities"][r][c]
    if frame["board"][r][c] != -2 or [r, c] in frame["mines"] or not 0 <= risk < 1:
        return
    frame.update(state="ready", guess=[r, c],
                 message=f"自动猜测 · 第 {r+1} 行第 {c+1} 列，预计中雷率 {risk:.1%}")


def execute(frame, image, hwnd, cancel, auto_flag):
    """仅消费本轮内存中的计划。动作前再次核对窗口、原图及目标格。"""
    if frame["state"] != "ready" or cancel.is_set():
        return
    region = tuple(frame["region"])
    windowing.require_target(region, hwnd)
    if ImageChops.difference(image, capture(region)).getbbox():
        raise RuntimeError("识别期间棋盘变化，已取消本轮")
    from contextlib import ExitStack
    from PIL import Image

    with ExitStack() as stack:
        screen = None

        def read_tile(box):
            nonlocal screen
            if screen is None:
                from mss.windows import MSS
                screen = stack.enter_context(MSS())
            tx, ty, tw, th = box
            shot = screen.grab((tx, ty, tx+tw, ty+th))
            return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

        _batch(frame, image, hwnd, cancel, auto_flag, read_tile, recheck=capture)


def _batch(frame, image, hwnd, cancel, auto_flag, read_tile, recheck=None):
    x, y, w, h = region = tuple(frame["region"])
    rows, cols = len(frame["board"]), len(frame["board"][0])
    opened = False
    # 先标旗再打开，避免展开空白格后误点已经翻开的数字。
    opens = [frame["guess"]] if "guess" in frame else frame["safe"]
    for right, targets in ((True, [] if auto_flag else frame["mines"]), (False, opens)):
        for r, c in targets:
            if cancel.is_set():
                return
            left, top = c*w//cols, r*h//rows
            cw, ch = (c+1)*w//cols-left, (r+1)*h//rows-top
            if frame["actions"]:
                box = (x+left, y+top, cw, ch)
                original = image.crop((left, top, left+cw, top+ch))
                tile = read_tile(box)
                same = vision.same_covered_tile(original, tile)
                can_skip = opened and not right
                if not same and can_skip and vision.looks_open(tile):
                    frame.setdefault("skipped_open", []).append([r, c])
                    continue
                if not same and recheck is not None:
                    # 疑似异常时等一帧，再用首帧后端排除瞬时重绘或取像差异。
                    if cancel.wait(0.035):
                        return
                    windowing.require_target(region, hwnd)
                    tile = recheck(box)
                    same = vision.same_covered_tile(original, tile)
                    if not same and can_skip and vision.looks_open(tile):
                        frame.setdefault("skipped_open", []).append([r, c])
                        continue
                if not same:
                    # 只作废旧计划。run 的下一轮重新取像、推理，并检查棋盘进度。
                    frame["refresh_at"] = [r, c]
                    frame["message"] = f"第 {r+1} 行、第 {c+1} 列有变化，本轮剩余操作已取消"
                    return
            windowing.require_target(region, hwnd)
            if cancel.is_set():
                return
            click(x+left+cw//2, y+top+ch//2, right)
            frame["actions"].append(["flag" if right else "open", r, c])
            opened = opened or not right
            if cancel.wait(0.025):
                return


def detect_board(hwnd):
    from .detector import detect
    rect = windowing.target_rect(hwnd)
    windowing.require_target(rect, hwnd)
    screen = capture(rect)
    windowing.require_target(rect, hwnd)
    result = detect(screen)
    x, y, w, h = result["BG_REGION"]
    rows, cols = result["ROWS"], result["COLS"]
    region = [rect[0]+x, rect[1]+y, w, h]
    windowing.require_target(region, hwnd)
    return preview_grid(screen.crop((x, y, x+w, y+h)), region, rows, cols)


def preview_grid(preview, region, rows, cols):
    from .replay import save_preview
    from PIL import ImageDraw
    w, h = preview.size
    pen = ImageDraw.Draw(preview)
    for i in range(1, rows):
        pen.line((0, i*h//rows, w, i*h//rows), fill="#00B7C3")
    for j in range(1, cols):
        pen.line((j*w//cols, 0, j*w//cols, h), fill="#00B7C3")
    return dict(type="detection", image=str(save_preview(preview)),
                config=dict(BG_REGION=region, ROWS=rows, COLS=cols),
                message=f"定位到 {rows} 行 × {cols} 列，请核对网格再保存")


class Engine:
    def __init__(self):
        self.model = None

    def run(self, command, cancel, emit):
        action = command["action"]
        if action not in ("analyze", "step", "run", "detect"):
            raise ValueError("未知命令")
        hwnd = windowing.require_target(expected=command.get("hwnd"))
        if action == "detect":
            if not cancel.is_set():
                emit(detect_board(hwnd))
            return
        cfg = options(command.get("config", {}))
        region = cfg["BG_REGION"]
        auto_flag = bool(command.get("auto_flag"))
        if action != "analyze" and not (cfg["VERIFY_BY_COLOR"] and cfg["VERIFY_BY_PROB"]):
            raise RuntimeError("执行操作需同时开启颜色与概率复核；可使用仅分析")
        if self.model is None:
            emit(dict(type="log", message="正在加载识别模型…"))
            self.model = load_classifier()
        previous = None
        retries = 0
        while not cancel.is_set():
            windowing.require_target(region, hwnd)
            image = capture(region)
            windowing.require_target(region, hwnd)
            if not aligned(image, cfg["ROWS"], cfg["COLS"]):
                raise RuntimeError("格距或位置已改变，请检查浏览器缩放并重新定位")
            remaining = None if cfg["TOTAL_MINES"] else read_remaining(hwnd)[0]
            frame = analyze(self.model, image, cfg, remaining, hints=action != "run")
            if cancel.is_set():
                return
            signature = frame["board"]
            if action in ("step", "run") and command.get("auto_guess") is True:
                plan_guess(frame, auto_flag)
            if action != "analyze" and frame["state"] == "ready":
                if signature == previous:
                    frame.update(state="blocked", message="棋盘未更新，已阻止重复点击")
                elif auto_flag and not frame["safe"] and "guess" not in frame:
                    frame.update(state="waiting", message="只有必雷格，自动标雷模式不发送右键。" + frame["message"])
                else:
                    try:
                        execute(frame, image, hwnd, cancel, auto_flag)
                        if action == "run" and "refresh_at" in frame and not cancel.is_set():
                            frame["message"] += "，正在重新分析棋盘"
                    except Exception as exc:
                        frame.update(state="blocked", message=f"已中止：{exc}")
            if command.get("record"):
                from .replay import save_record
                save_record(frame, image)
            if frame["actions"]:
                frame["message"] += f" · 已发送 {len(frame['actions'])} 次操作"
            if frame.get("skipped_open"):
                frame["message"] += f" · 跳过 {len(frame['skipped_open'])} 个已展开格"
            emit(frame)
            if frame["state"] == "conflict" and action != "analyze" and retries < 2:
                retries += 1
                cancel.wait(0.3)
                continue
            if action != "run" or not frame["actions"] or frame["state"] != "ready":
                return
            previous = signature
            retries = 0
            cancel.wait(0.10)
