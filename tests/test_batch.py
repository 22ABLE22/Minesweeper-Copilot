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
