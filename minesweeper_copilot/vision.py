"""Pure image decoding and independent pixel checks (no desktop I/O)."""
import json
import os

import numpy as np
from PIL import Image

from .config import MODELS_DIR, net_encoder, net_decoder, VERIFY_BY_COLOR
from .tools.collect import PALETTE as DIGIT_COLORS, ink_profile, label_by_color, relief, structure

# 爆炸的红雷：踩中的那颗雷在界面上是红底的，出现它说明本局已经结束
BOOM_CLASS = 10

# 其余几个形状类的编码值，颜色复核做「有没有笔画」判断时要用
FLAG_CLASS = -1
UNREVEALED_CLASS = -2
MINE_CLASS = 9

# 笔画量的几条线（实测 data/imgs 各类的分位数，两边都留足余量）
INK_MIN = 0.22    # 空块 / -2 是 0.00，旗子最低 0.31，数字最低 0.37：0.22 落在空档里
FLAG_MIN = 0.18   # 说「这里是旗子」却连 0.18 的笔画都没有，那就不可能是旗子
FLAG_MAX = 0.55   # 旗子覆盖率 0.31~0.35；红雷 0.95，被认成旗子时靠这条抓
FLAG_DARK_MIN = 0.08  # 旗杆及底座；实拍旗帜暗像素占比约 0.15
FLAG_RED_MIN = 0.08  # 旗子的红占笔画 0.15~0.17；黑地雷被认成旗子时红占比是 0.00
MINE_MIN = 0.40   # 地雷覆盖率实测 0.58~0.64
MINE_RED_MAX = 0.10  # 黑地雷的红占比是 0.00；红雷 0.25~0.39，被认成黑地雷时靠这条抓
RELIEF_UP = 5.0   # 立体感：未翻开 16.5~52.9，已翻开 -17.4~-9.0；取 5 两边都留 10 以上余量
# 盘面合理性门禁：异常格占比超过这个值就认为「抓到的不是扫雷」。
# 正常棋盘实测 0.31%，截到聊天/编辑器窗口时 71%，3% 落在中间，两侧都很宽。
BOARD_ANOMALY_MAX = 0.03



# 模型必须与 config 的类别表配套。只比类数不够：删掉一个类又加回另一个，
# 类数相同但下标全错位，模型会静默地给出错误结果。tools/train.py 会把训练时的
# 类别表写成同名的 .classes.json，这里逐项比对。
MODEL_CLASSES_PATH = os.path.join(MODELS_DIR, 'recognize_new.classes.json')


def check_model_classes(model):
    """模型类别表与 config 不一致时返回一句提示，一致或无从判断时返回 None。"""
    if int(model.output_shape[-1]) != len(net_encoder):
        return ('当前模型输出 %d 类，config 里有 %d 类' % (
            int(model.output_shape[-1]), len(net_encoder)))
    if not os.path.exists(MODEL_CLASSES_PATH):
        # 没有类别表就无从核对。类数相同但下标错位是最危险的情况，
        # 因此这里不当作通过，而是提醒重训。
        return '模型旁没有 %s，无法确认类别对应关系' % os.path.basename(MODEL_CLASSES_PATH)
    try:
        with open(MODEL_CLASSES_PATH, encoding='utf-8') as f:
            trained = {int(k): int(v) for k, v in json.load(f).items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return '无法读取模型类别表'
    if trained != net_encoder:
        return ('模型的类别表与 config 不一致，模型训练时的类别表是 %s' % trained)
    return None



def split_cells(image, rows, cols):
    w, h = image.size
    pixels = np.asarray(image.convert("RGB"))
    return [[Image.fromarray(pixels[r*h//rows:(r+1)*h//rows+1,
                                   c*w//cols:(c+1)*w//cols+1])
             for c in range(cols)] for r in range(rows)]


def recognize(model, cells):
    shape = len(cells), len(cells[0])
    batch = np.asarray([np.asarray(cell.resize((32, 32))) for row in cells for cell in row],
                       dtype=np.float32) / 255.0
    scores = np.asarray(model(batch, training=False))
    if (scores.shape != (len(batch), len(net_decoder)) or not np.isfinite(scores).all()
            or scores.min() < 0 or not np.allclose(scores.sum(axis=1), 1, atol=1e-3)):
        raise ValueError("模型输出不是有效的分类概率")
    board = np.array([net_decoder[k] for k in scores.argmax(axis=1)]).reshape(shape)
    top = np.partition(scores, -2, axis=1)[:, -2:]
    return board, top[:, 1].reshape(shape), (top[:, 1] - top[:, 0]).reshape(shape)


def inspect_cells(model, cells, verify):
    """同帧按尺寸和完整 RGB 字节去重，不跨帧缓存，不近似合并。"""
    rows, cols = len(cells), len(cells[0])
    if rows * cols < 32:
        board, confidence, gap = recognize(model, cells)
        issues = verify_by_color(board, cells, verify)
        bad, _ = board_anomalies(board, cells)
        return board, confidence, gap, {(r,c) for r,c,*_ in issues}, bad, board.size
    indices, unique, order = {}, [], []
    for line in cells:
        for cell in line:
            key = (cell.size, cell.tobytes())
            index = indices.setdefault(key, len(unique))
            if index == len(unique):
                unique.append(cell)
            order.append(index)
    index_map = np.asarray(order).reshape(rows, cols)
    labels, confidence, gap = recognize(model, [unique])
    issues = verify_by_color(labels, [unique], verify)
    mask = np.zeros(len(unique), dtype=bool)
    for _, i, *_ in issues:
        mask[i] = True
    conflicts = set(zip(*np.where(mask[index_map])))
    # 异常率仍按原始格数加权，而非按不同图样计数。
    weights = np.bincount(order)
    bad = sum(int(weights[i]) for i, cell in enumerate(unique)
              if board_anomalies(labels[:, i:i+1], [[cell]])[0])
    return (labels[0][index_map], confidence[0][index_map], gap[0][index_map],
            conflicts, bad, len(unique))


def same_covered_tile(original, tile):
    """允许分格取整带入的邻格灰边变化；格内、凸边和色彩仍须复核。"""
    if tile.size != original.size:
        return False
    a, b = np.asarray(original), np.asarray(tile)
    margin = max(1, min(tile.size) // 8)
    changed = np.any(a != b, axis=2)
    if not changed.any():
        return True
    if changed[margin:-margin, margin:-margin].any():
        return False
    for pixels in (a[changed], b[changed]):
        if pixels.min() < 110 or np.ptp(pixels, axis=1).max() > 3:
            return False
    # 翻开的空白格也可能与原图中心完全相同，不能仅比中心。
    return (relief(original) >= RELIEF_UP and relief(tile) >= RELIEF_UP
            and (b.min(axis=2) > 240).mean() >= .06)


def looks_open(tile):
    """只允许跳过经典灰底、失去凸边的已展开格；不据此产生点击。"""
    a = np.asarray(tile)
    grey = np.all((a >= 175) & (a <= 209), axis=2)
    return grey.mean() > .45 and relief(tile) < RELIEF_UP and (a.min(axis=2) > 240).mean() < .06


def find_boom(board):
    """返回爆炸的红雷坐标列表（棋盘第几行第几列，0 基数）。"""
    hits = np.argwhere(board == BOOM_CLASS)
    return [(int(r), int(c)) for r, c in hits]


def is_win_board(board):
    """判断棋盘是否为本局获胜后的终局。

    网页获胜时会把所有剩余地雷自动插旗，所有安全格已经翻开，所以棋盘上
    不应再有未翻开格（-2）、黑雷（9）或爆炸红雷（10），并且同时存在旗子和
    已翻开的数字/空白格。不能用计数器判断：获胜后网页会把剩余雷数重置为
    总雷数（例如 396），看起来像还没插旗。
    """
    if np.any(board == UNREVEALED_CLASS):
        return False
    if np.any(board == BOOM_CLASS) or np.any(board == MINE_CLASS):
        return False
    flags = int((board == FLAG_CLASS).sum())
    revealed = int(((board >= 0) & (board <= 6)).sum())
    return flags > 0 and revealed > 0


def board_anomalies(board, cells):
    """统计无法解释的高对比图案，不能只依赖数字调色板判断旗帜。"""
    bad = 0
    total = 0
    for r, line in enumerate(cells):
        for c, cell in enumerate(line):
            total += 1
            cover, red, dark = ink_profile(cell)
            if (board is not None and board[r][c] == FLAG_CLASS
                    and FLAG_MIN <= cover <= FLAG_MAX and red >= FLAG_RED_MIN
                    and dark >= FLAG_DARK_MIN and relief(cell) >= RELIEF_UP):
                continue
            if cover <= 0.05:
                continue
            if label_by_color(cell, min_cover=INK_MIN) is not None:
                continue
            if structure(cell) >= 25.0:
                bad += 1
    return bad, total


def verify_by_color(board, cells, enabled=VERIFY_BY_COLOR):
    """P1：不看神经网络，用格子的实际像素独立复核它的结论。

    返回冲突 [(行, 列, CNN 认成, 像素认为是)]，第四项要么是颜色判出的数字，
    要么是 'blank'（一格笔画都没有）/ 'ink'（明明有笔画却是空白类）/
    'blot'（说这里是旗子，可它一点也不红）/ 'solid'（笔画太满，不是旗子）/
    'red'（说是黑地雷，可它是红的）/ 'flat'（说是未翻开，可它没有凸起）/
    'raised'（说是已翻开的空格，可它是凸起的）。行列是 0 基数（直接索引 board）。

    判据全部来自 data/imgs 的实测分布，两条各管一半：
      1~6 —— 数字的颜色是固定的，笔画主色能独立判出是几，认错必然对不上；
      0 / -2 / -1 / 9 —— 靠笔画量和红色。空块与未翻开格覆盖率为 0.00，
        旗子 0.31~0.35 且红占比 0.15+，地雷 0.58~0.64 且不含红，红雷 0.95 且红 0.25+。
    只有 7 与 9 无法互相区分（同为纯黑），这里对它们只判「有没有笔画」。
    0 与 -2 都是空白，但未翻开的格子是凸起的，用 `relief()` 量立体感可以分开。
    """
    if not enabled:
        return []
    conflicts = []
    rows, cols = board.shape
    for r in range(rows):
        for c in range(cols):
            v = int(board[r, c])
            cell = cells[r][c]
            if v in DIGIT_COLORS:
                # 复核时把覆盖率门槛放宽到 INK_MIN：数字 1 的细笔画约 0.37，
                # 按采集用的 0.40 会被判成「判不出色」，白白少一道保险。
                color = label_by_color(cell, min_cover=INK_MIN)
                if color is not None:
                    if color != v:
                        conflicts.append((r, c, v, color))
                    continue
                # 颜色判不出来，还有一种是「这里根本没有笔画」：空白格被认成数字。
                # （数字 1 有约 8% 的样本因笔画太细判不出色，它们的覆盖率仍有 0.37+，
                #   所以只有覆盖率低于 INK_MIN 才算冲突，不会误伤正常的数字 1。）
                cover, _, _ = ink_profile(cell)
                if cover < INK_MIN:
                    conflicts.append((r, c, v, 'blank'))
                continue
            cover, red, _ = ink_profile(cell)
            if v in (0, UNREVEALED_CLASS):
                if cover >= INK_MIN:
                    conflicts.append((r, c, v, 'ink'))
                # 这一格有没有笔画，两者都是 0，只能看立体感：未翻开是凸起的。
                elif v == UNREVEALED_CLASS and relief(cell) < RELIEF_UP:
                    conflicts.append((r, c, v, 'flat'))
                elif v == 0 and relief(cell) >= RELIEF_UP:
                    conflicts.append((r, c, v, 'raised'))
            elif v == FLAG_CLASS:
                # 旗子是红色小旗：笔画既要有、又不能多、还必须是红的。
                # 地雷被认成旗子，要么一点红都没有（0.00），要么笔画太多（0.95）。
                if cover < FLAG_MIN:
                    conflicts.append((r, c, v, 'blank'))
                elif cover > FLAG_MAX:
                    conflicts.append((r, c, v, 'solid'))
                elif red < FLAG_RED_MIN:
                    conflicts.append((r, c, v, 'blot'))
            elif v == MINE_CLASS:
                # 地雷是纯黑的；红雷（爆炸后）覆盖率同样是 0.95，只有红色能分开。
                if cover < MINE_MIN:
                    conflicts.append((r, c, v, 'blank'))
                elif red >= MINE_RED_MAX:
                    conflicts.append((r, c, v, 'red'))
    return conflicts
