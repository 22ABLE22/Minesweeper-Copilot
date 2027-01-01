"""旗帜不是数字；棋盘门禁应独立核对红旗、深色旗杆和凸边。"""
import tarfile
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from minesweeper_copilot import vision as v


@pytest.fixture(scope="module")
def flags():
    path = Path(__file__).resolve().parents[1] / "data" / "imgs.tar.gz"
    with tarfile.open(path) as archive:
        return [Image.open(archive.extractfile(item)).convert("RGB") for item in archive
                if item.isfile() and item.name.endswith(".png") and Path(item.name).parent.name == "-1"]


def test_real_flags_are_not_board_anomalies(flags):
    assert len(flags) >= 400
    labels = np.full((1, len(flags)), v.FLAG_CLASS)
    assert v.board_anomalies(labels, [flags]) == (0, len(flags))


@pytest.mark.parametrize("count", [8, 1920])
def test_flag_gate_requires_visual_evidence_and_label(flags, monkeypatch, count):
    flag = next(t for t in flags if v.label_by_color(t, min_cover=v.INK_MIN) is None)
    labels = np.full((1, count), v.FLAG_CLASS)
    def recognize(model, cells):
        shape = (1, len(cells[0]))
        return np.full(shape, v.FLAG_CLASS), np.ones(shape), np.ones(shape)
    monkeypatch.setattr(v, "recognize", recognize)
    assert v.inspect_cells(None, [[flag]*count], True)[4] == 0
    assert v.board_anomalies(np.zeros_like(labels), [[flag]*count])[0] == count
    fake = Image.new("RGB", flag.size, "black")
    assert v.inspect_cells(None, [[fake]*count], True)[3]
    noise = Image.fromarray(np.repeat((np.indices((40,40)).sum(axis=0)%2*192).astype(np.uint8)[:,:,None],3,axis=2))
    assert v.inspect_cells(None, [[noise]*count], True)[4] == count
