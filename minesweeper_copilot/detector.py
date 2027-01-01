"""Locate a complete, classic minesweeper.cn board in a window image.

All coordinates are relative to the image, not to the desktop. No screen or
input APIs are used here. A partial periodic pattern alone is not a board:
require all four sides of the recessed frame, then fit the grid inside it.
"""

import numpy as np
from PIL import Image


def _shadows(gray):
    """Find inner ends of long dark frame strips; collapse consecutive lines."""
    dark = (gray >= 116) & (gray <= 140)
    y, x = np.nonzero(np.diff(np.pad(dark, ((0, 0), (1, 1))), axis=1))
    starts, ends = x[::2], x[1::2]
    strips = {}
    for i in np.flatnonzero(ends - starts >= 60):
        line, start, end = int(y[2 * i]), int(starts[i]), int(ends[i])
        # The 45 degree join can shorten each successive line by one.
        strips.pop((line - 1, start), None)
        strips[line, start] = end
    return [(line + 1, start, end) for (line, start), end in strips.items()]


def _highlight(lines, predicted):
    """Find the inside of the white right/bottom lip near the shadow end."""
    for pos in range(max(0, predicted - 3), min(len(lines), predicted + 3)):
        if np.mean(lines[pos] >= 236) >= .98:
            return pos
    return None


def _frames(gray):
    top, left = _shadows(gray), _shadows(gray.T)
    # Index by outer corner rather than testing all pairs of grid lines.
    corners = {}
    for x, y0, bottom in left:
        corners.setdefault(y0, []).append((x, bottom))
    for y, x0, right in top:
        for y0 in range(y - 8, y):
            for x, bottom in corners.get(y0, ()):
                if not (1 <= x - x0 <= 8):
                    continue
                x2 = _highlight(gray[y:bottom].T, right)
                y2 = _highlight(gray[:, x:right], bottom)
                if x2 is not None and y2 is not None:
                    yield x, y, x2 - x, y2 - y


def aligned(image, rows, cols):
    """每轮检查预期网格处是否仍有边缘；不依赖网页外框或全屏截图。"""
    gray = np.asarray(image.convert("L"), dtype=np.int16)
    for lines, n in ((gray, rows), (gray.T, cols)):
        if n < 5:  # 短轴没有足够的重复结构
            continue
        pitch = len(lines) / n
        radius = max(1, min(4, round(pitch * .11)))
        indices = np.rint(np.arange(1, n) * pitch).astype(int) - 1
        edges = np.abs(np.diff(lines, axis=0)).mean(axis=1)
        values = edges[indices[:, None] + np.arange(-radius, radius + 1)].max(axis=1)
        if np.mean(values >= 14) < .85:
            return False
    return True


def _count(lines):
    """Fit integer cell counts directly to avoid accumulating pitch drift.

    Unopened cells have a dark-to-white jump; opened cells have a thinner
    grey seam. Require support at nearly every predicted boundary. Weight
    by sqrt(count) so a subgrid at twice the true pitch cannot win a tie.
    """
    length = len(lines)
    edges = np.abs(np.diff(lines.astype(np.int16), axis=0)).mean(axis=1)
    best, score = None, 0.0
    for n in range(5, min(500, length // 10) + 1):
        pitch = length / n
        radius = max(1, round(.07 * pitch))
        if radius > 12:
            continue
        loc = np.rint(np.arange(1, n) * pitch).astype(int) - 1
        strength = edges[loc[:, None] + np.arange(-radius, radius + 1)].max(axis=1)
        if np.mean(strength >= 18) < .92:
            continue
        quality = np.minimum(strength, 80).mean() * np.sqrt(n)
        if quality > score:
            best, score = n, quality
    return best


def _visible(board, rows, cols):
    # The frame may be intact even when a dialog covers the centre. Every
    # playable tile in the classic theme has some neutral grey background.
    h, w = board.shape
    y = np.rint(np.linspace(0, h, rows + 1)).astype(int)
    x = np.rint(np.linspace(0, w, cols + 1)).astype(int)
    mask = (board >= 176) & (board <= 208)
    counts = np.add.reduceat(mask, y[:-1], axis=0, dtype=np.int32)
    counts = np.add.reduceat(counts, x[:-1], axis=1)
    return np.all(counts >= .12 * np.outer(np.diff(y), np.diff(x)))


def detect(image: Image.Image) -> dict:
    """Return a settings patch (image-relative BG_REGION, ROWS, COLS).

    Require a single classic framed board with square cells. If the game is
    cropped, obscured, or ambiguous the caller must offer manual calibration.
    """
    if not isinstance(image, Image.Image) or min(image.size) < 62:
        raise ValueError("窗口截图无效或过小")
    gray = np.asarray(image.convert("L"))
    matches = []
    for x, y, w, h in _frames(gray):
        board = gray[y:y + h, x:x + w]
        if np.mean((board >= 177) & (board <= 207)) < .32:
            continue
        rows, cols = _count(board), _count(board.T)
        if not rows or not cols or abs(w / cols - h / rows) > max(.5, .025 * w / cols):
            continue
        if not _visible(board, rows, cols):
            continue
        matches.append(dict(BG_REGION=[x, y, w, h], ROWS=rows, COLS=cols))
    if not matches:
        raise ValueError("未识别到完整棋盘，请露出经典灰色棋盘四边，或手动标定")
    if len(matches) != 1:
        raise ValueError("检测到多个棋盘，请只保留一个或手动标定")
    return matches[0]
