"""一次识别应处理全部区域；用内存图像模拟浏览器连锁展开。"""
from unittest.mock import Mock, call
import threading

import numpy as np
from PIL import Image
import pytest

from minesweeper_copilot import engine as e, vision


def test_chain_expansion_stays_in_batch(monkeypatch):
    import mss.windows
    cfg = dict(BG_REGION=[0,0,200,20], ROWS=1, COLS=10, TOTAL_MINES=2,
               VERIFY_BY_COLOR=True, VERIFY_BY_PROB=True)
    board = np.array([[-1,1,-2,-2,-2,-2,-2,-2,1,-1]])
    # 目标列 2、7 分处棋盘两端，中间 3 由展开打开。
    board[0,4] = 0
    model = Mock(return_value=(board,np.ones_like(board),np.ones_like(board)))
    monkeypatch.setattr(vision,"recognize",model)
    monkeypatch.setattr(vision,"verify_by_color",Mock(return_value=[]))
    monkeypatch.setattr(vision,"board_anomalies",Mock(return_value=(0,10)))
    monkeypatch.setattr(e,"aligned",lambda *_: True)
    monkeypatch.setattr(e.windowing,"require_target",Mock(return_value=9))
    screen = Image.new("RGB",(200,20),"gray")
    monkeypatch.setattr(e,"capture",Mock(return_value=screen))
    monkeypatch.setattr(e,"click",Mock())
    def grab(box):
        x,y,r,b = box
        assert (r-x,b-y) == (20,20)
        return Mock(size=(20,20),bgra=bytes([192 if x==60 else 128]*4)*400)
    from contextlib import nullcontext
    local = Mock(grab=Mock(side_effect=grab))
    monkeypatch.setattr(mss.windows,"MSS",lambda: nullcontext(local))
    engine = e.Engine()
    engine.model = object()
    events = []
    engine.run(dict(action="step",config=cfg),threading.Event(),events.append)
    frame = events[-1]
    assert frame["state"] == "ready", frame["message"]
    assert frame["skipped_open"] == [[0,3]]
    assert e.click.call_args_list == [call(50,10,False),call(110,10,False),call(150,10,False)]
    assert model.call_count == 1 and e.capture.call_count == 2
    assert local.grab.call_count == 3


def test_unexpected_change_discards_remaining_targets(monkeypatch):
    frame = dict(board=[[-2]*3],safe=[[0,0],[0,1],[0,2]],mines=[],region=[0,0,60,20],actions=[])
    monkeypatch.setattr(e.windowing,"require_target",Mock(return_value=9))
    monkeypatch.setattr(e,"click",Mock())
    e._batch(frame,Image.new("RGB",(60,20)),9,threading.Event(),False,
             lambda _:Image.new("RGB",(20,20),"red"))
    assert frame["refresh_at"] == [0,1]
    assert e.click.call_count == 1


def test_duplicate_images_keep_positions_and_conflicts():
    cells = [[Image.new("RGB", (20,20), "gray") for _ in range(32)]]
    cells[0][4] = cells[0][20] = Image.new("RGB", (20,20), "blue")
    def classify(x, training=False):
        out = np.zeros((len(x),11))
        out[:,0] = 1
        return out
    expected = vision.recognize(classify,cells)
    board,conf,gap,issues,bad,count = vision.inspect_cells(classify,cells,True)
    for a,b in zip(expected,(board,conf,gap)):
        np.testing.assert_array_equal(a,b)
    assert count == 2 and issues == {(0,4),(0,20)}
    assert bad == vision.board_anomalies(board,cells)[0]

def raised_tile():
    tile = Image.new("RGB", (39, 39), (192,)*3)
    tile.paste((255,)*3, (0, 0, 39, 5))
    tile.paste((255,)*3, (0, 0, 5, 39))
    tile.paste((128,)*3, (34, 0, 39, 39))
    tile.paste((128,)*3, (0, 34, 39, 39))
    return tile


@pytest.mark.parametrize("change", ["edge", "flag", "flat", "overlay", "center"])
def test_auto_flag_after_first_click(monkeypatch, change):
    tile = raised_tile()
    image = Image.new("RGB", (156, 39))
    for x in (0, 39, 78):
        image.paste(tile, (x, 0))
    frame = dict(board=[[-2]*4], safe=[[0,0],[0,1],[0,2]], mines=[[0,3]],
                 region=[20,183,156,39], actions=[])
    changed = tile.copy()
    if change == "edge":
        changed.paste((192,)*3, (0,0,4,39))
    elif change == "flat":
        changed.paste((192,)*3, (0,0,39,39))
    elif change == "overlay":
        changed.paste("red", (0,0,4,39))
    elif change == "center":
        changed.putpixel((19,19), (191,)*3)
    else:
        changed.paste("red", (12,10,25,24))
    monkeypatch.setattr(e.windowing, "require_target", Mock())
    monkeypatch.setattr(e, "click", Mock())
    def process():
        e._batch(frame, image, 9, threading.Event(), True,
                 lambda box: changed if box[0] == 59 else tile)
    if change in ("flag", "overlay", "center"):
        process()
        assert frame["refresh_at"] == [0,1]
        assert e.click.call_count == 1
    else:
        process()
        assert [a[2] for a in frame["actions"]] == ([0,2] if change == "flat" else [0,1,2])
        assert all(not c.args[2] for c in e.click.call_args_list)


@pytest.mark.parametrize("result", ["same", "open", "blocked", "cancel"])
def test_auto_recheck(monkeypatch, result):
    image = Image.new("RGB", (78, 39))
    tile = raised_tile()
    image.paste(tile, (0, 0))
    image.paste(tile, (39, 0))
    frame = dict(board=[[-2,-2]], safe=[[0,0],[0,1]], mines=[],
                 region=[20,183,78,39], actions=[])
    cancel = threading.Event()
    blocked = Image.new("RGB", tile.size, "red")
    def local(box):
        if result == "cancel":
            cancel.set()
        return blocked
    fallback = Mock(return_value={"same": tile, "open": Image.new("RGB", tile.size, (192,)*3)}.get(result, blocked))
    monkeypatch.setattr(e.windowing, "require_target", Mock())
    monkeypatch.setattr(e, "click", Mock())
    def process():
        e._batch(frame, image, 9, cancel, True, local, fallback)
    process()
    if result == "blocked":
        assert frame["refresh_at"] == [0,1]
    if result == "cancel":
        fallback.assert_not_called()
    else:
        fallback.assert_called_once_with((59,183,39,39))
    assert e.click.call_count == (2 if result == "same" else 1)
    assert bool(frame.get("skipped_open")) == (result == "open")


@pytest.mark.parametrize("mode, progress", [("run", True), ("run", False), ("step", True)])
def test_changed_target_discards_batch_and_replans(monkeypatch, mode, progress):
    import mss.windows
    from contextlib import nullcontext
    region = [20, 183, 2500, 1172]
    cfg = dict(BG_REGION=region, ROWS=30, COLS=64, TOTAL_MINES=396,
               VERIFY_BY_COLOR=True, VERIFY_BY_PROB=True)
    image = Image.new("RGB", (2500, 1172), "gray")
    def screen(box):
        return image if tuple(box) == tuple(region) else Image.new("RGB", box[2:], "red")
    def grab(box):
        x, y, r, b = box
        value = 192 if x in (59, 98) else 128
        pixel = bytes((0, 0, 255, 0)) if (x,y) == (488,534) else bytes([value]*4)
        return Mock(size=(r-x,b-y), bgra=pixel*((r-x)*(b-y)))
    first = [[0,c] for c in range(17)] + [[9,12],[9,13]]
    def frame(targets, changed=False):
        board = [[-2]*64 for _ in range(30)]
        if changed:
            board[0][0] = 1
        return dict(state="ready", message="ok", board=board, safe=targets, mines=[],
                    actions=[], region=region)
    analyze = Mock(side_effect=[frame(first), frame([[2,3]], progress),
                                dict(state="won", board=[], message="ok", actions=[])])
    monkeypatch.setattr(e, "analyze", analyze)
    monkeypatch.setattr(e, "capture", screen)
    monkeypatch.setattr(e, "aligned", lambda *_: True)
    monkeypatch.setattr(e.windowing, "require_target", Mock(return_value=9))
    monkeypatch.setattr(mss.windows, "MSS", lambda: nullcontext(Mock(grab=grab)))
    monkeypatch.setattr(e, "click", Mock())
    engine = e.Engine()
    engine.model = object()
    events = []
    engine.run(dict(action=mode, config=cfg, auto_flag=True), threading.Event(), events.append)
    assert events[0]["refresh_at"] == [9,12]
    assert len(events[0]["actions"]) == 15 and len(events[0]["skipped_open"]) == 2
    if mode == "step":
        assert analyze.call_count == 1 and e.click.call_count == 15
    elif progress:
        assert events[-1]["state"] == "won" and e.click.call_count == 16
        assert events[1]["actions"] == [["open",2,3]]
    else:
        assert events[-1]["state"] == "blocked" and e.click.call_count == 15
