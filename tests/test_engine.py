"""Desktop-free integration tests: no real foreground, keyboard or mouse access."""
import multiprocessing as mp
import threading
from unittest.mock import Mock

import numpy as np
from PIL import Image
import pytest

from minesweeper_copilot import engine as e, worker


@pytest.fixture
def session(monkeypatch):
    image = Image.new("RGB", (40, 20), "gray")
    model = Mock(backend="test")
    cancel = threading.Event()
    events = []
    cfg = dict(BG_REGION=[80, 100, 40, 20], ROWS=1, COLS=2, TOTAL_MINES=1,
               VERIFY_BY_COLOR=True, VERIFY_BY_PROB=True)
    engine = e.Engine()
    engine.model = model
    monkeypatch.setattr(e.windowing, "require_target", Mock(return_value=42))
    monkeypatch.setattr(e, "capture", Mock(return_value=image))
    monkeypatch.setattr(e, "click", Mock())
    monkeypatch.setattr(e, "read_remaining", Mock(side_effect=AssertionError))
    monkeypatch.setattr(e.vision, "verify_by_color", Mock(return_value=[]))
    monkeypatch.setattr(e.vision, "board_anomalies", lambda *_: (0, 2))
    monkeypatch.setattr(e.vision, "recognize", Mock(return_value=(
        np.array([[1,-2]]), np.ones((1,2)), np.ones((1,2)))))

    def invoke(action="step", **kw):
        engine.run(dict(action=action, config=cfg, **kw), cancel, events.append)
        return events[-1]
    return invoke, cancel, cfg


def test_flag_only_verified(session):
    run, _, _ = session
    assert run()["actions"] == [["flag",0,1]]
    e.vision.verify_by_color.assert_called_once()
    e.click.assert_called_once_with(110,110,True)
    e.click.reset_mock()
    assert run(auto_flag=True)["state"] == "waiting"
    e.click.assert_not_called()


def test_flag_conflict(session):
    run, _, _ = session
    e.vision.verify_by_color.return_value = [(0,0,1,2)]
    assert run()["state"] == "conflict"
    assert e.vision.verify_by_color.call_count == 3
    e.click.assert_not_called()


def test_disagreement(session, monkeypatch):
    run, _, _ = session
    monkeypatch.setattr(e.solver, "forced_moves", lambda b: (set(),set()))
    assert run()["state"] == "blocked"
    e.click.assert_not_called()


def test_no_click_analysis(session):
    run, _, cfg = session
    assert run("analyze")["mines"] == [[0,1]]
    cfg["VERIFY_BY_COLOR"] = False
    with pytest.raises(RuntimeError):
        run()
    assert run("analyze")["actions"] == []
    e.click.assert_not_called()


def test_repeated_before_click(session):
    run, _, _ = session
    assert run("run")["state"] == "blocked"
    assert e.click.call_count == 1


def test_switch_before_click(session):
    run, _, _ = session
    e.windowing.require_target.side_effect = [42]*4+[RuntimeError("changed")]
    assert run()["state"] == "blocked"
    e.click.assert_not_called()


def test_changed_image(session):
    run, _, _ = session
    e.capture.side_effect = [Image.new("RGB",(40,20),c) for c in ["gray","red"]]
    assert run()["state"] == "blocked"
    e.click.assert_not_called()


def test_cancel_between_clicks(session):
    _, cancel, _ = session
    frame = dict(state="ready",region=[80,100,40,20],board=[[-2,-2]],
                 safe=[[0,0],[0,1]],mines=[],actions=[])
    e.click.side_effect = lambda *_: cancel.set()
    e.execute(frame,e.capture(),42,cancel,False)
    e.click.assert_called_once_with(90,110,False)


def test_confidence_and_game_over(session):
    run, _, _ = session
    board, confidence, margin = e.vision.recognize.return_value
    margin[0,0] = .1
    assert run("analyze")["conflicts"] == [[0,0]]
    margin.fill(1)
    board[0,1] = 10
    assert run()["state"] == "lost"
    board[0,1] = -1
    assert run()["state"] == "won"
    e.click.assert_not_called()


def test_worker_pipe():
    ctx = mp.get_context("spawn")
    parent, child = ctx.Pipe()
    proc = ctx.Process(target=worker.serve, args=(child,ctx.Event()))
    proc.start()
    child.close()
    try:
        parent.send({"action":"invalid"})
        assert parent.poll(15)
        assert parent.recv()["type"] == "error"
        assert parent.recv()["type"] == "done"
        parent.send({"action":"shutdown"})
        proc.join(5)
        assert proc.exitcode == 0
    finally:
        parent.close()
        if proc.is_alive():
            proc.terminate()
            proc.join()


def test_historical_frame_when_available(monkeypatch, tmp_path):
    from pathlib import Path
    from minesweeper_copilot import detector, replay
    from minesweeper_copilot.counter import read_panel
    path = Path(__file__).resolve().parents[1] / "screenshots" / "_now_full.png"
    if not path.exists():
        pytest.skip("未附带本机历史截图")
    screen = Image.open(path).convert("RGB")
    cfg = detector.detect(screen)
    cfg.update(TOTAL_MINES=0, VERIFY_BY_COLOR=True, VERIFY_BY_PROB=True)
    x,y,w,h = cfg["BG_REGION"]
    remaining, _ = read_panel(np.asarray(screen))
    assert remaining == 394
    crop = screen.crop((x,y,x+w,y+h))
    assert detector.aligned(crop,30,64)
    assert not detector.aligned(crop,25,55)
    assert not detector.aligned(Image.new('RGB',crop.size),30,64)
    monkeypatch.setattr(replay, "app_dir", lambda: str(tmp_path))
    monkeypatch.setattr(e, "capture", lambda _:screen.crop((x,y,x+w,y+h)))
    monkeypatch.setattr(e, "read_remaining", lambda _: (remaining, {}))
    monkeypatch.setattr(e.windowing, "require_target", Mock(return_value=42))
    monkeypatch.setattr(e, "click", Mock(side_effect=AssertionError))
    events = []
    engine = e.Engine()
    engine.run(dict(action="analyze",config=cfg,record=True), threading.Event(),events.append)
    f = events[-1]
    assert f["state"] == "ready" and f["total_mines"] == 396
    assert len(f["safe"]) == 14 and len(f["mines"]) == 6
    assert f["actions"] == [] and f["conflicts"] == []
    assert f["probabilities"] is not None
    assert replay.load_record(replay.list_records()[0]) == f
    e.click.assert_not_called()


def test_low_information_board_never_auto_guesses(session):
    run, _, cfg = session
    cfg.update(COLS=3,BG_REGION=[0,0,60,20])
    e.vision.recognize.return_value = (np.array([[-2,1,-2]]),np.ones((1,3)),np.ones((1,3)))
    f = run("run")
    assert f["state"] == "waiting" and len(f["recommended"]) == 2
    assert f["probabilities"][0][0] == pytest.approx(.5)
    e.click.assert_not_called()


def recognition(row):
    return np.array([row]), np.ones((1, len(row))), np.ones((1, len(row)))


@pytest.mark.parametrize("last, state", [([0, 1, -1], "won"), ([10, 1, -2], "lost"),
                                         ([-2, 1, -2], "blocked")])
def test_guess_then_rescan(session, last, state):
    run, _, cfg = session
    cfg.update(COLS=3, BG_REGION=[0, 0, 60, 20])
    e.vision.recognize.side_effect = [recognition([-2, 1, -2]), recognition(last)]
    assert run("run", auto_guess=True, auto_flag=True)["state"] == state
    e.click.assert_called_once_with(10, 10, False)


def test_guess_rank_and_read_only(session):
    run, _, cfg = session
    cfg.update(COLS=4, BG_REGION=[0, 0, 80, 20])
    e.capture.return_value = Image.new("RGB", (80, 20), "gray")
    e.vision.recognize.return_value = recognition([-2, 1, -2, -2])
    assert run("analyze", auto_guess=True)["actions"] == []
    f = run("step", auto_guess=True)
    assert f["guess"] == f["recommended"][0] == [0, 3]
    assert not f["safe"]
    e.click.assert_called_once_with(70, 10, False)


def test_guess_respects_flag_priority(session, monkeypatch):
    monkeypatch.setattr(e, "aligned", lambda *_: True)
    run, _, cfg = session
    cfg.update(COLS=5, BG_REGION=[0, 0, 100, 20], TOTAL_MINES=2)
    e.capture.return_value = Image.new("RGB", (100, 20), "gray")
    e.vision.recognize.return_value = recognition([1, -2, -2, 1, -2])
    assert run(auto_guess=True)["actions"] == [["flag", 0, 1]]
    assert run(auto_guess=True, auto_flag=True)["actions"] == [["open", 0, 2]]


def test_guess_never_falls_back_to_random(session, monkeypatch):
    run, _, cfg = session
    cfg.update(COLS=3, BG_REGION=[0, 0, 60, 20])
    e.vision.recognize.return_value = recognition([-2, 1, -2])
    monkeypatch.setattr(e.solver, "solve_prob", lambda *_: None)
    assert run("run", auto_guess=True)["state"] == "waiting"
    e.click.assert_not_called()


def test_qt_controller_rejects_missing_listener(monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from minesweeper_copilot.gui import Controller, Dashboard
    app = QApplication.instance() or QApplication([])
    view = Dashboard()
    controller = Controller(view)
    monkeypatch.setattr(e.windowing, "activate_game_window", Mock(side_effect=AssertionError))
    try:
        controller.command({"action":"run"})
        assert "紧急停止" in view.status.text()
        assert controller.proc is None
        e.windowing.activate_game_window.assert_not_called()
        controller.command({"action":"stop"})
        assert controller.cancel.is_set()
        app.processEvents()
    finally:
        view.close()
        controller.close()
