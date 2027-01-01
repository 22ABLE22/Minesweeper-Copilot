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


def test_unexpected_change_stops(monkeypatch):
    frame = dict(board=[[-2]*3],safe=[[0,0],[0,1],[0,2]],mines=[],region=[0,0,60,20],actions=[])
    monkeypatch.setattr(e.windowing,"require_target",Mock(return_value=9))
    monkeypatch.setattr(e,"click",Mock())
    with pytest.raises(RuntimeError,match="目标格异常变化"):
        e._batch(frame,Image.new("RGB",(60,20)),9,threading.Event(),False,
                 lambda _:Image.new("RGB",(20,20),"red"))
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
        with pytest.raises(RuntimeError, match="目标格异常变化"):
            process()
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
    if result == "blocked":
        with pytest.raises(RuntimeError, match="第 1 行、第 2 列"):
            process()
    else:
        process()
    if result == "cancel":
        fallback.assert_not_called()
    else:
        fallback.assert_called_once_with((59,183,39,39))
    assert e.click.call_count == (2 if result == "same" else 1)
    assert bool(frame.get("skipped_open")) == (result == "open")
