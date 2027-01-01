import json
import logging
import os
import sys
import time

# TensorFlow 的启动噪音（"GPU support is not available"、oneDNN/AVX 编译提示）
# 都是无害的，而且必须在 import keras / tensorflow 之前生效：
#   TF_CPP_MIN_LOG_LEVEL=2        屏蔽 C++ 侧的 INFO / WARNING，保留 ERROR
#   logging ... setLevel(ERROR)   屏蔽 Python 侧的 Warning（GPU 那条就是它）
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '2'
os.environ['TF_ENABLE_ONEDNN_OPTS'] = '0'
logging.getLogger('tensorflow').setLevel(logging.ERROR)

import matplotlib.pyplot as plt
import numpy as np
import pyautogui
from PIL import Image
from keras.models import load_model
from multiprocess import Pool
from pynput.keyboard import KeyCode, Listener

from .config import *  # noqa: F401,F403  —— 全项目唯一的参数入口
from .counter import read_remaining as counter_read
# 窗口定位抽在 windowing.py：图形界面也要用，但不能 import autoplay（会拉起 TensorFlow）
from .windowing import (GAME_WINDOW_KEYWORDS, activate_game_window,
                        foreground_window, game_window)  # noqa: F401
from .solver import (build_constraints, forced_safe, hint as mine_hint,
                     solve_prob as mine_prob)
# P1 颜色复核用：label_by_color 只按笔画颜色判数字，与 CNN 完全是两条独立路径
from .tools.collect import (PALETTE as DIGIT_COLORS, ink_profile, label_by_color,
                             next_index, relief, structure)

# 目录都来自 config：源码运行时 ROOT_DIR 是仓库根，打包后是 exe 所在目录；
# 模型在只读资源目录 MODELS_DIR（打包后在 _MEIPASS 里）。
ROOT_DIR = BASE_DIR
MODEL_PATH = os.path.join(MODELS_DIR, 'recognize_new.keras')
# 盘面门禁拦下时会把当时那一屏存到这里，方便对着看「到底抓到了什么」
SCREENSHOT_DIR = os.path.join(ROOT_DIR, 'screenshots')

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
FLAG_RED_MIN = 0.08  # 旗子的红占笔画 0.15~0.17；黑地雷被认成旗子时红占比是 0.00
MINE_MIN = 0.40   # 地雷覆盖率实测 0.58~0.64
MINE_RED_MAX = 0.10  # 黑地雷的红占比是 0.00；红雷 0.25~0.39，被认成黑地雷时靠这条抓
RELIEF_UP = 5.0   # 立体感：未翻开 16.5~52.9，已翻开 -17.4~-9.0；取 5 两边都留 10 以上余量
# 盘面合理性门禁：异常格占比超过这个值就认为「抓到的不是扫雷」。
# 正常棋盘实测 0.31%，截到聊天/编辑器窗口时 71%，3% 落在中间，两侧都很宽。
BOARD_ANOMALY_MAX = 0.03

# 复核矛盾（颜色冲突 / 约束自相矛盾 / 独立复核对不上）时的自动重试策略：
# 不立刻停手，而是按「原命令 + 原来的自动标雷模式」重新抓屏再试；
# 连续 CONTRADICTION_MAX_ATTEMPTS 次都是矛盾才退出引擎，避免瞬时遮挡造成的误中断。
CONTRADICTION_MAX_ATTEMPTS = 3
CONTRADICTION_RETRY_DELAY = 0.3  # 秒；给界面刷新 / 遮挡物消失留一点时间
EXIT_CODE_CONTRADICTION = 2  # 连续矛盾退出引擎时的进程退出码（GUI 据此给出提示）


class EngineStop(Exception):
    """请求优雅地退出引擎：结束按键监听，并按 code 作为进程退出码。"""

    def __init__(self, code=0, reason=''):
        super().__init__(reason)
        self.code = code
        self.reason = reason


# 已训练的 CNN（Keras 3 的 .keras 格式）。由 main() 载入，不放模块顶层，
# 这样单独 import 本模块时不会顺带拉起 TensorFlow。
model = None

# 模型必须与 config 的类别表配套。只比类数不够：删掉一个类又加回另一个，
# 类数相同但下标全错位，模型会静默地给出错误结果。tools/train.py 会把训练时的
# 类别表写成同名的 .classes.json，这里逐项比对。
MODEL_CLASSES_PATH = os.path.join(MODELS_DIR, 'recognize_new.classes.json')


def check_model_classes(model):
    """模型类别表与 config 不一致时返回一句提示，一致或无从判断时返回 None。"""
    if int(model.layers[-1].units) != len(net_encoder):
        return ('当前模型输出 %d 类，config 里有 %d 类' % (
            int(model.layers[-1].units), len(net_encoder)))
    if not os.path.exists(MODEL_CLASSES_PATH):
        # 没有类别表就无从核对。类数相同但下标错位是最危险的情况，
        # 因此这里不当作通过，而是提醒重训。
        return '模型旁没有 %s，无法确认类别对应关系' % os.path.basename(MODEL_CLASSES_PATH)
    try:
        with open(MODEL_CLASSES_PATH, encoding='utf-8') as f:
            trained = {int(k): int(v) for k, v in json.load(f).items()}
    except Exception:
        return None
    if trained != net_encoder:
        return ('模型的类别表与 config 不一致，模型训练时的类别表是 %s' % trained)
    return None


# 获取截图：按 config 的几何抓一次屏，切成原分辨率的格子。
# 一次抓屏只切一遍，CNN 用它缩放到 32x32，颜色复核用它按原始像素判色——
# 两条识别路径看的是同一张图，所以复核的结论才真的独立可信。
# 窗口定位相关函数在 windowing.py，这里 import 进来供 game_once / 门禁使用。


def grab_cells(rows=ROWS, cols=COLS, region=BG_REGION):
    back_ground = np.array(pyautogui.screenshot(region=region))
    _LAST_ROUND['shot'] = back_ground  # 留着原图：门禁拦下时存盘给人看
    cells = []
    for j in range(rows):
        line = []
        for i in range(cols):
            l, u, r, d = [int(o) for o in
                          (i * cols_size, j * row_size, i * cols_size + cols_size, j * row_size + row_size)]
            line.append(Image.fromarray(back_ground[u:d + 1, l:r + 1]))
        cells.append(line)
    return cells


def screen_shoot(rows=ROWS, cols=COLS, region=BG_REGION):
    """把棋盘切成 32x32 的数组，供显示 / 训练样本记录使用。"""
    cells = grab_cells(rows, cols, region)
    return [[np.array(cell.resize((32, 32))) for cell in line] for line in cells]


# 使用cnn识别图像
def get_cnn_board(model, cells=None, rows=ROWS, cols=COLS, region=BG_REGION):
    # 将所有格子层叠排列，一起输入到cnn，比一个一个输入cnn计算速度快很多
    if cells is None:
        cells = grab_cells(rows, cols, region)
    # 模型要的是「一堆 32x32 的格子」这一条批次维度，必须摊平成一维；
    # 写成二维列表推导会得到 (行, 列, 32, 32, 3) 五维，模型会以
    # "input has incompatible shape" 直接报错。
    sq_board = np.array([np.array(cell.resize((32, 32)))
                         for line in cells for cell in line]) / 255.

    sq_pred = np.argmax(np.asarray(model(sq_board, training=False)), axis=1)  # 直接调用比 model.predict 快一倍多
    sq_pred = np.array([net_decoder[i] for i in sq_pred])  # 解码cnn的预测值
    sq_pred = sq_pred.reshape((rows, cols))
    return sq_pred


# 显示截图结果
def show_screen_shoot(board=None):
    if board is None:
        board = screen_shoot()
    b = np.zeros((ROWS * 32, COLS * 32, 3))
    for i in range(ROWS):
        for j in range(COLS):
            b[i * 32:i * 32 + 32, j * 32:j * 32 + 32] = board[i][j]
    b = b / 255
    plt.imshow(b)
    plt.show()


# 显示识别结果
def show_recognized(board):
    plt.imshow(board)
    plt.show()


# 将识别出来的图片保存到对应文件夹，可以增加训练样本
def record_board(model, path=RECORD_PATH):
    resize_shape = (32, 32)
    sq_board = []
    back_ground = pyautogui.screenshot(region=BG_REGION)
    back_ground = np.array(back_ground)
    crops = []
    for j in range(ROWS):
        crops_r = []
        for i in range(COLS):
            l, u, r, d = [int(o) for o in
                          (i * cols_size, j * row_size, i * cols_size + cols_size, j * row_size + row_size)]
            crop = back_ground[u:d + 1, l:r + 1]
            crops_r.append(Image.fromarray(crop))

            crop = Image.fromarray(crop).resize(resize_shape)
            crop = np.array(crop)
            sq_board.append(crop)
        crops.append(crops_r)
    sq_board = np.array(sq_board) / 255.  # 与推理端一致：模型输入是 0~1 的浮点
    sq_pred = np.argmax(np.asarray(model(sq_board, training=False)), axis=1)
    sq_pred = np.array([net_decoder[i] for i in sq_pred])
    sq_pred = sq_pred.reshape((ROWS, COLS))
    counters = {}
    for i in range(ROWS):
        for j in range(COLS):
            cls = int(sq_pred[i][j])
            folder = os.path.join(path, str(cls))
            os.makedirs(folder, exist_ok=True)
            # 按 <类别>_<四位序号>.png 连续编号，从目录里已有的最大编号往后接。
            # 早期版本拿 int(time() % 10000) 当文件名：同一秒内的同类格子全写进同一个
            # 文件，一趟下来只剩最后一张，采到的样本几乎全军覆没。
            if cls not in counters:
                counters[cls] = next_index(folder, cls)
            else:
                counters[cls] += 1
            crops[i][j].save(os.path.join(folder, '%d_%04d.png' % (cls, counters[cls])))


# AI算法
def deal_board(board):
    to_flag = set()
    to_click = set()
    pad_board = np.pad(board, 1)
    row, col = board.shape
    while 1:
        action_nums = to_flag.__len__() + to_click.__len__()
        # 第一步，标记可以标记的旗子，把位置保存到to_flag
        for i in range(1, row + 1):
            for j in range(1, col + 1):
                if pad_board[i, j] > 0:
                    n9 = pad_board[i - 1:i + 2, j - 1:j + 2]
                    unknown_mask = (n9 == -2)
                    maybe_bomb = (n9 == -2) | (n9 == -10) | (n9 == -1)
                    if maybe_bomb.sum() == pad_board[i, j]:
                        n9[unknown_mask] = -1
                        for iii in range(3):
                            for jjj in range(3):
                                if unknown_mask[iii, jjj]:
                                    to_flag.add((iii + i - 1, jjj + j - 1))

        # 第二步消去旗子 用-10表示消去的旗子
        for i in range(1, row + 1):
            for j in range(1, col + 1):
                if pad_board[i, j] == -1:
                    pad_board[i, j] = -10
                    for ii in range(3):
                        for jj in range(3):
                            if pad_board[ii + i - 1, jj + j - 1] > 0:
                                pad_board[ii + i - 1, jj + j - 1] -= 1

        # 第三步，寻找可翻开的格子
        for i in range(1, row + 1):
            for j in range(1, col + 1):
                if pad_board[i, j] == 0:
                    for ii in range(3):
                        for jj in range(3):
                            if pad_board[ii + i - 1, jj + j - 1] == -2:
                                to_click.add((ii + i - 1, jj + j - 1))
                                pad_board[ii + i - 1, jj + j - 1] = -23

        # 第四步，正常办法解决不了，开启推理模式
        if action_nums == to_flag.__len__() + to_click.__len__():
            # 对每个没有翻开的格子a，如果周围有翻开的格子b1，那么将b1周围的所有未翻开的格子list1和b1的大小保存到一个列表，
            #                    如果周围有翻开的格子b2，那么将b2周围的所有未翻开的格子list2和b2的大小保存到一个列表，...
            # 最后得到一个关联关系  a的位置：与a有关的未翻开的格子的位置及隐藏地雷数量，保存到not_sure中
            not_sure = {}  # 每轮重建：跨轮累积会让同一个格子挂上旧约束，越跑越慢还可能误判
            for i in range(1, row + 1):
                for j in range(1, col + 1):
                    if pad_board[i, j] > 0:
                        not_sure_set = set()
                        for ii in range(3):
                            for jj in range(3):
                                if pad_board[ii + i - 1, jj + j - 1] == -2:
                                    not_sure_set.add((ii + i - 1, jj + j - 1))
                        for co_pos in not_sure_set:
                            not_sure[co_pos] = not_sure.get(co_pos, []) + ([[not_sure_set, pad_board[i, j]]])
            #        * * *             *   *  *   *   *
            #        * 1 ？            ？   4  ？  1   ？
            #        * 1 ？            ？   *  ？  *   ？
            #        * * ？            ？   *  *   *   ？
            # 用*代表墙壁，？代表未翻开的格子，上图左边可以推理出最下面的问号不是地雷，
            # 上图右边可以推理出左边三个问号是地雷，最右边三个问号不是地雷
            for k, v in not_sure.items():
                for i in range(len(v)):
                    for j in range(1, len(v)):
                        s1, n1 = v[i]
                        s2, n2 = v[j]
                        if s1 == s2: continue
                        if s1.issubset(s2):
                            minus_s = s2 - s1
                            if n2 - n1 == minus_s.__len__():
                                for p in minus_s:
                                    to_flag.add(p)
                            elif n2 == n1:
                                for p in minus_s:
                                    to_click.add(p)
                        if s2.issubset(s1):
                            minus_s = s1 - s2
                            if n1 - n2 == minus_s.__len__():
                                for p in minus_s:
                                    to_flag.add(p)
                            elif n2 == n1:
                                for p in minus_s:
                                    to_click.add(p)

                        # 推理模式增强版
                        mixed = s1 & s2
                        if n1 > n2 and s1.__len__() - mixed.__len__() == n1 - n2:
                            for p in s1 - mixed:
                                to_flag.add(p)
                            for p in s2 - mixed:
                                to_click.add(p)
                        if n1 < n2 and s2.__len__() - mixed.__len__() == n2 - n1:
                            for p in s2 - mixed:
                                to_flag.add(p)
                            for p in s1 - mixed:
                                to_click.add(p)

            if action_nums == to_flag.__len__() + to_click.__len__():
                break
    return to_click, to_flag


def click_cell(r, c, right=False, duration=0.01, interval=0.01):
    pos = (BG_REGION[0] + (c - 0.5) * cols_size, BG_REGION[1] + (r - 0.5) * row_size)
    if right:
        pyautogui.rightClick(pos, duration=duration)
    else:
        pyautogui.click(pos, duration=duration)
    pyautogui.sleep(interval)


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


def save_hint_image(board, entries):
    """把最安全的几格框在刚抓的那一屏上，存成图片，返回路径（出错返回 None）。

    只画框、绝不点击。格子坐标与 grab_cells 完全一致——第 r 行第 c 列正好是
    区域图上 (c*cols_size, r*row_size) 开始的那一格，所以框和棋盘严丝合缝。
    """
    shot = _LAST_ROUND.get('shot')
    if shot is None or not entries:
        return None
    try:
        from PIL import ImageDraw
    except Exception:
        return None
    try:
        img = Image.fromarray(shot).convert('RGB')
        draw = ImageDraw.Draw(img)
        # 只画框、不写字：最安全的三格常常就挨在一起，标签会互相压住，反而看不清。
        # 名次只靠颜色区分（1 红、2 橙、3 蓝），对应关系打在终端里。
        colors = [(255, 0, 0), (255, 140, 0), (0, 140, 255)]
        for i, (r, c, prob) in enumerate(entries, 1):
            x0 = int(c * cols_size) + 2
            y0 = int(r * row_size) + 2
            x1 = int((c + 1) * cols_size) - 2
            y1 = int((r + 1) * row_size) - 2
            col = colors[(i - 1) % len(colors)]
            for k in range(3):  # 描三圈，格子再小也看得清
                draw.rectangle([x0 + k, y0 + k, x1 - k, y1 - k], outline=col)
        os.makedirs(SCREENSHOT_DIR, exist_ok=True)
        p = os.path.join(SCREENSHOT_DIR, 'hint_%s.png' % time.strftime('%H%M%S'))
        img.save(p)
        return p
    except Exception:
        return None


def print_safety_hint(board):
    """推不动了：算出所有未翻开格子的中雷概率，把最安全的几个列出来。

    只给建议，绝不自动点击——猜错了这局就结束了，决定权留给人。
    """
    entries, info = mine_hint(board, top=3, total_mines=_LAST_ROUND.get('total'))
    if info.get('error'):
        print('           算不出安全概率：%s' % info['error'])
        src = (_LAST_ROUND.get('total_src')
               or ('config.TOTAL_MINES' if TOTAL_MINES else '按已翻开的数字估算'))
        print('           整盘雷数 %d（%s）｜已插旗 %d｜未翻开 %d 格'
              % (info['total_mines'], src, info['flags'], info['unknown']))
        if info.get('reason') == 'flag_mismatch':
            print('           旗比雷还多只可能有两种原因：整盘雷数不对，或旗被识别成未翻开格。')
            print('           整盘雷数现在取自 %s；可让网页左上角的计数器露出来，'
                  '或把 config.py 的 TOTAL_MINES 填成开局雷数。' % src)
        return
    if info['contradictions']:
        # 约束自相矛盾说明棋盘识别有误（常见于 6 被认成 4），概率不可信。
        print('           注意：有 %d 条约束互相矛盾，棋盘识别可能有误，下面的概率仅供参考。'
              % info['contradictions'])
    print('           全盘剩余 %d 颗雷，%d 格未翻开；最安全的几格：'
          % (info['total_mines'] - info['flags'], info['unknown']))
    for i, (r, c, prob) in enumerate(entries, 1):
        mark = '（等于随便点，棋盘已无信息可用）' if prob >= 0.999 else ''
        print('             %d. 第 %2d 行第 %2d 列   中雷概率 %5.1f%% %s'
              % (i, r + 1, c + 1, 100.0 * prob, mark))
    pic = save_hint_image(board, entries)
    if pic:
        print('           已把这三格框在刚才那一屏上，打开下面这张图对着点，不用数格子：')
        print('           红框=1 橙框=2 蓝框=3（图上不写字，三格挨得再近也不会重叠）')
        print('             %s' % pic)


# ---------------------------------------------------------------- 点击前的两道复核
# 推理本身从不点雷（模拟验证里几万次点击零失误），炸雷全部来自「数字被认错」：
# 6 被读成 4，周围「还剩 2 颗雷」提前成立，于是把真雷判成安全格。所以能不能不炸雷，
# 取决于能不能在上鼠标之前发现识别错了。两道复核都只做一件事：发现不确定就停。
#
# 便宜的那道（P1）先跑：颜色只看笔画，和神经网络毫无关系，认错数字时几乎必然对不上。
# 贵的那道（P0）后跑：换一套完全独立的推理重算一遍，它说安全才算安全。


def board_anomalies(board, cells):
    """这一屏到底像不像扫雷：返回 (异常格数, 总格数)。

    异常格 = 「明显有图案，却用什么办法都归不进任何一类」的格子：
    笔画覆盖率 > 0.05（不是空白）、颜色判不出类别、灰度标准差 >= 25（确实有起伏）。
    正常棋盘实测 6/1920 = 0.31%；截到聊天/编辑器窗口时 300 格里有 212 格（71%）。
    3% 这条线落在两者中间，两侧都留了十倍以上余量，不会误伤正常盘面。
    """
    bad = 0
    total = 0
    for line in cells:
        for cell in line:
            total += 1
            cover, _red, _dark = ink_profile(cell)
            if cover <= 0.05:
                continue
            if label_by_color(cell, min_cover=INK_MIN) is not None:
                continue
            if structure(cell) >= 25.0:
                bad += 1
    return bad, total


def verify_by_color(board, cells):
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
    if not VERIFY_BY_COLOR:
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


def save_color_conflicts(conflicts, cells):
    """把复核发现的不一致格子存进 samples/，当白捡的难样本。

    数字冲突的标签是可信的（颜色直接给出是几），存进 samples/auto/<数字>/，
    筛一遍就能并入 data/imgs 重训。形状类冲突只能说明「这一格有/没有笔画」，
    不足以断定正确类别，所以单独存进 samples/review/，留给人看。
    """
    saved = 0
    for r, c, cnn, guess in conflicts:
        try:
            if isinstance(guess, int):
                folder = os.path.join(SAMPLES_PATH, str(guess))
                name = '%d_%04d.png' % (guess, next_index(folder, guess))
            else:
                folder = os.path.join(os.path.dirname(SAMPLES_PATH.rstrip(os.sep)), 'review')
                name = '%d_%04d.png' % (cnn, next_index(folder, cnn))
            os.makedirs(folder, exist_ok=True)
            cells[r][c].save(os.path.join(folder, name))
            saved += 1
        except Exception:
            pass
    return saved


def verify_by_prob(board, to_click):
    """P0：点击前独立复核，只放行「在它所在分量的全部一致解里都不是雷」的格子。

    返回 (放行的格子, 被拦下的 [(行, 列, 中雷概率)], info)。
    info['reason'] 非空表示整轮都不该点：'contra' 约束自相矛盾、
    'too_hard' 分量解数超上限算不出、'normal' 正常放行。

    判据是 solver.forced_safe()：只看每格周围的数字，不碰整盘雷数。这是关键——
    早期版本用「全盘概率 p<=0」把关，而 p 依赖整盘雷数，TOTAL_MINES 填小了会把
    「还剩 0 颗雷」当成合法约束，算出一整片假 p=0，把地雷当安全格放过去。
    现在即使雷数填错，最坏也只是整盘无解、程序停下，不会把可能是雷的格子放行。

    被拦下的格子会附上全盘概率，纯粹是为了打印出来给人看。
    """
    info = {'reason': 'normal', 'checked': VERIFY_BY_PROB}
    if not VERIFY_BY_PROB or not to_click:
        return list(to_click), [], info
    _, _, contradictions = build_constraints(board)
    if contradictions:
        # 约束互斥只可能是识别错或标旗错，此时任何「安全」结论都不可信。
        info['reason'] = 'contra'
        info['contradictions'] = contradictions
        return [], [], info
    safe_set = forced_safe(board)
    if safe_set is None:
        info['reason'] = 'too_hard'
        return [], [], info
    # 只有被拦下时才去算全盘概率，用来在提示里显示「其实有多危险」。
    probs = None
    safe, risky = [], []
    for r, c in to_click:
        if (r - 1, c - 1) in safe_set:  # deal_board 的坐标是 1 基数
            safe.append((r, c))
            continue
        if probs is None:
            probs = mine_prob(board, _LAST_ROUND.get('total'))
        prob = 1.0 if probs is None else float(probs[r - 1, c - 1])
        risky.append((r, c, prob))
    return safe, risky, info


_LAST_ROUND = {'sig': None}  # 上一轮实际执行的 (点击, 标雷) 组合，用于兜底检测空转


def solver_safe_cells(board):
    """用 P0 的局部枚举额外找可点的格子，返回 1 基坐标列表（算不出就是空列表）。

    deals_board 的四步推理只认几种固定型态，认不出来就死局；但「这一格在周围数字
    允许的所有摆法里都不是雷」这个判据是完备的——局部的度数约束一旦互相咬住，
    结论往往比四步推理多。模拟里 26 次死局有 6 次能靠它继续走，救回的 14 格全部
    是真安全格。所以四步推理空手而归时，再问它一次。
    """
    safe = forced_safe(board)
    if not safe:
        return []
    return [(r + 1, c + 1) for r, c in sorted(safe) if board[r, c] == UNREVEALED_CLASS]


def read_total_mines(board):
    """整盘雷数：优先读网页左上角的「剩余雷数」，读不到就返回 None 交给 solver 估算。

    网页计数器显示的是「还有多少颗雷没被标出来」，插一面旗它就减一，所以
        整盘雷数 = 剩余雷数 + 已经插上的旗
    这比估算准，因为数字是游戏自己算的。填了 config.TOTAL_MINES 时以你填的为准。

    读不到（窗口最小化、网页换皮肤、缩放太极端）只返回 None：推理本身不依赖整盘
    雷数，这里只是为了「推不动时算概率」更准，所以读失败绝不该影响点击。
    """
    if TOTAL_MINES > 0:
        _LAST_ROUND['total'] = TOTAL_MINES
        _LAST_ROUND['total_src'] = 'config.TOTAL_MINES'
        return TOTAL_MINES
    remaining, info = counter_read()
    if remaining is None:
        _LAST_ROUND['total'] = None
        _LAST_ROUND['total_src'] = '按已翻开的数字估算'
        reason = info.get('reason') or 'unknown'
        if _LAST_ROUND.get('counter_fail') != reason:
            _LAST_ROUND['counter_fail'] = reason
            print('[counter] 读不到网页上的剩余雷数（%s），本轮按已翻开的数字估算。' % reason)
        return None
    _LAST_ROUND['counter_fail'] = None
    flags = int((board == FLAG_CLASS).sum())
    total = remaining + flags
    if total <= 0 or total >= ROWS * COLS:
        _LAST_ROUND['total'] = None
        _LAST_ROUND['total_src'] = '按已翻开的数字估算'
        return None
    _LAST_ROUND['total'] = total
    _LAST_ROUND['total_src'] = '网页计数器（剩余 %d + 已插旗 %d）' % (remaining, flags)
    pair = (remaining, flags)
    if _LAST_ROUND.get('counter_pair') != pair:
        _LAST_ROUND['counter_pair'] = pair
        conf = ' '.join('%s@%.2f' % (d[0], d[1]) for d in info.get('digits') or [])
        print('[counter] 网页剩余雷数 %d（%s）｜已插旗 %d｜整盘雷数 %d'
              % (remaining, conf or '无置信度', flags, total))
    return total


def _play_once(duration=0.01, interval=0.01, auto_flag=False):
    """执行一次「抓屏 → 识别 → 复核 → 点击」。

    返回 'continue'（本轮有动作，可以继续下一轮）、'stop'（正常停手）、
    'contra'（复核发现矛盾，一格都没点，可以按原命令重试）。
    """
    # 先把游戏切到最前面：否则抓屏抓到的是盖在上面的那个窗口
    title, ok = activate_game_window()
    if title is None:
        pass  # 非 Windows 或没找到扫雷窗口，交给下面的门禁兜底
    elif not ok and not _LAST_ROUND.get('warned'):
        _LAST_ROUND['warned'] = True
        print('[window] 找到「%s」，但系统不允许后台进程抢前台；' % title)
        print('         请自己点一下游戏窗口，让它在最前面。这条只提示一次。')

    _LAST_ROUND['fg'] = foreground_window()  # 记录抓屏那一刻最前面是谁，报错时用
    cells = grab_cells()  # 只抓一次屏：CNN 和颜色复核看同一张图
    board = get_cnn_board(model, cells)

    # 盘面合理性门禁：抓屏抓的是「屏幕上那一块区域」，不是「游戏窗口」。
    # 游戏一旦失去前台（切到聊天窗口后再按 B/Z 就会这样），抓到的是别的窗口，
    # 后面的推理会把文字当成格子乱判。先花零点几秒确认这一屏是棋盘，不对就停手。
    # 必须放在 find_boom 之前：别的窗口里的红色元素会被当成爆炸的红雷而直接退出。
    bad, total = board_anomalies(board, cells)
    if total and bad > total * BOARD_ANOMALY_MAX:
        print('[gate] 这一屏不像扫雷：%d/%d 格（%.1f%%）认不出类别却明显有图案。'
              % (bad, total, 100.0 * bad / total))
        if _LAST_ROUND.get('fg'):
            print('       抓屏那一刻最前面的窗口是「%s」。' % _LAST_ROUND['fg'])
        print('       多半是游戏窗口不在最前面，被别的窗口挡住了同一块区域。')
        shot = _LAST_ROUND.get('shot')
        if shot is not None:
            try:
                os.makedirs(SCREENSHOT_DIR, exist_ok=True)
                p = os.path.join(SCREENSHOT_DIR, 'gate_%s.png' % time.strftime('%H%M%S'))
                Image.fromarray(shot).save(p)
                print('       已把这一屏存成 %s，可以直接打开看抓到的是什么。' % p)
            except Exception:
                pass
        print('       请把游戏切到前台、确认那片区域显示的是棋盘，再按 B 重试（自动标雷模式按 Z）。')
        return 'stop'

    boom = find_boom(board)
    if boom:
        r, c = boom[0]
        print('[boom] 第 %d 行第 %d 列识出爆炸的红雷，本局已结束，程序退出' % (r + 1, c + 1))
        raise EngineStop(0, 'boom')
    if is_win_board(board):
        flags = int((board == FLAG_CLASS).sum())
        revealed = int(((board >= 0) & (board <= 6)).sum())
        print('[win] 本局已获胜：棋盘上没有未翻开的格子（%d 格已翻开、%d 面旗），程序退出。'
              % (revealed, flags))
        raise EngineStop(0, 'win')
    read_total_mines(board)  # 读网页计数器：概率复核和「推不动时的安全格」都要用它

    to_click, to_flag = deal_board(board)
    if not to_click:
        # 四步推理认不出的型态，局部枚举可能已经证出来了：这里不改判据，只是把
        # 同一个 P0 判据拿来当「点击来源」，让本来会死局的局面继续走下去。
        extra = solver_safe_cells(board)
        if extra:
            print('[solver] 四步推理没结论，但局部枚举能证明 %d 格必然不是雷，改点它们'
                  % len(extra))
            to_click = extra

    print('click_pos', to_click)
    print('flag_pos', to_flag, '(自动标雷：旗由游戏插)' if auto_flag else '')

    if to_click:  # 没有要点的格子时不必复核，直接走下面的死局分支
        # P1 颜色复核：CNN 与笔画配色不一致，说明至少有一格认错了。
        # 认错的那格可能正是被当成「安全」的雷，所以整轮放弃，一格都不点。
        conflicts = verify_by_color(board, cells)
        if conflicts:
            print('[verify] 颜色复核发现 %d 处识别冲突，本轮不点击：' % len(conflicts))
            bulk = len(conflicts) > max(12, ROWS * COLS // 100)
            # 整屏都不对时，这些「冲突格」是别的窗口的文字，收进 samples/ 只会污染训练集
            saved = 0 if bulk else save_color_conflicts(conflicts, cells)
            if bulk:
                print('           冲突占全盘 %.1f%%，这么多不可能是零星认错，'
                      '基本可以断定抓到的不是游戏画面。'
                      % (100.0 * len(conflicts) / float(ROWS * COLS)))
                if _LAST_ROUND.get('fg'):
                    print('           抓屏那一刻最前面的窗口是「%s」。' % _LAST_ROUND['fg'])
                print('           游戏窗口多半不在最前面，被别的窗口挡住了同一块区域。')
                print('           请把游戏切到前台、确认那片区域显示的是棋盘（程序会按原命令自动重试）。')
            else:
                for r, c, cnn, guess in conflicts[:6]:
                    if isinstance(guess, int):
                        note = '笔画颜色说明是 %d' % guess
                    elif guess == 'blank':
                        note = '这一格连笔画都没有，不可能是它'
                    elif guess == 'solid':
                        note = '这一格的笔画满得像爆炸后的红雷，不是小旗'
                    elif guess == 'blot':
                        note = '说是小旗却一点红都没有，更像黑地雷'
                    elif guess == 'red':
                        note = '说是黑地雷，可它是红的'
                    elif guess == 'flat':
                        note = '说是还没翻开，可它平整得没有立体感，更像已翻开的空白格'
                    elif guess == 'raised':
                        note = '说是已翻开的空白格，可它是凸起来的，其实还没翻开'
                    elif guess == 'ink':
                        note = '这一格明明有一片笔画，不可能是空白格'
                    else:
                        note = '这一格明明有一片笔画，不可能是空白格'
                    print('           第 %2d 行第 %2d 列：CNN 认成 %d，%s'
                          % (r + 1, c + 1, cnn, note))
                if len(conflicts) > 6:
                    print('           ……另有 %d 处' % (len(conflicts) - 6))
            if saved:
                print('           已把这 %d 格存进 samples/ 当难样本，筛完并入 data/imgs/ 可重训。' % saved)
            if not bulk:
                print('           请手动确认这几格，或检查标定 / 窗口是否被遮挡（程序会按原命令自动重试）。')
            return 'contra'

        # P0 概率复核：只放行「在所有一致解里都不是雷」的格子。
        safe, risky, pinfo = verify_by_prob(board, to_click)
        if pinfo['reason'] == 'contra':
            print('[verify] 棋盘约束自相矛盾 %d 处，说明有格子被认错，本轮不点击。'
                  % pinfo['contradictions'])
            print('         程序会按原命令自动重试；若反复出现，请核对棋盘并检查标定与窗口缩放。')
            print_safety_hint(board)
            return 'contra'
        if pinfo['reason'] == 'too_hard':
            print('[verify] 局面太大（局部解数超上限），无法确认安全，本轮不点击。')
            print('         可以直接按 B 跳过复核（改 config.VERIFY_BY_PROB = False），但会失去这层保险。')
            return 'stop'
        if risky:
            print('[verify] 独立复核拦下 %d 格（推理说是安全，但按周围数字推不出这个结论）：'
                  % len(risky))
            for r, c, prob in risky[:6]:
                print('           第 %2d 行第 %2d 列   全盘估计中雷概率 %5.1f%%'
                      % (r + 1, c + 1, 100.0 * prob))
            if safe:
                print('         其余 %d 格在所属局部的全部解里都不是雷，照常点击。' % len(safe))
            else:
                print('         没有一格能这样确认，本轮不点击。')
                print('         这说明推理和局部约束对不上，多半是格子被认错了，请看一眼棋盘。')
                print_safety_hint(board)
                return 'contra'
            to_click = safe

    for lc in sorted(to_click):
        click_cell(lc[0], lc[1], duration=duration, interval=interval)
    # 自动标雷模式下不发右键：网页的右键是「插旗 / 取消旗」的开关，
    # 游戏刚替你插好的旗再点一次就会被取消，下一轮又插回来。
    if not auto_flag:
        for lc in sorted(to_flag):
            click_cell(lc[0], lc[1], right=True, duration=duration, interval=interval)

    # 判断「这一轮到底有没有动手」。自动标雷模式下不发右键，所以旗子不算动作：
    # 如果只推得出旗、推不出可点的安全格，这一轮一次鼠标都不会动，棋盘不会有任何
    # 变化，下一轮必然得到完全相同的结果 —— 那就是死循环，必须在这里停住。
    sig = (tuple(sorted(to_click)), tuple(sorted(to_flag)) if not auto_flag else ())
    repeated = sig == _LAST_ROUND['sig']
    _LAST_ROUND['sig'] = sig

    actions = len(to_click) + (0 if auto_flag else len(to_flag))
    if actions == 0:
        if to_flag:
            print('[deadlock] 只推得出 %d 个雷，没有可以确定安全、可以点开的格子。' % len(to_flag))
            print('           自动标雷模式下旗子由游戏插，程序不发右键，所以这一轮无事可做。')
        else:
            print('[deadlock] 没有能确定推理的格子。')
        print_safety_hint(board)
        print('           请自己猜开一格（上面有概率提示就挑最安全的那个），然后按 B 继续；'
              '或按 Z 只点安全格。')
        print('           Z/X 自动标雷模式需要先在游戏里打开「自动标雷」，否则旗子插不上，会一直停在这里。')
        return 'stop'
    # 兜底：动作一模一样地重复，说明点了也没生效（坐标标定不对、窗口被遮挡、
    # 或游戏已经结束）。再跑下去就是无限循环，停住让人看一眼。
    if repeated:
        print('[stuck] 连续两轮要执行的动作完全相同 %d 个，点了没有产生任何变化。' % actions)
        print('        常见原因：标定坐标与实际棋盘不符、游戏窗口被别的窗口挡住、本局已经结束。')
        print('        请先跑 python -m minesweeper_copilot.tools.calibrate 重新标定，'
              '或手动点开一格后按 B 继续。')
        return 'stop'
    return 'continue'


def game_once(duration=0.01, interval=0.01, auto_flag=False):
    """执行一轮；遇到复核矛盾时保持原命令与自动标雷模式自动重试。

    每次调用期间连续 CONTRADICTION_MAX_ATTEMPTS 次复核都是矛盾（一格都没点）时，
    才抛 EngineStop 退出引擎；重试成功则继续当前命令（单步就是完成这一次，
    连续就是回到 game_all 的循环里继续走）。任何一次正常停手都会结束本次命令，
    不会把非矛盾的情况误算进「连续矛盾」次数。
    """
    contradictions = 0
    mode = '自动标雷模式' if auto_flag else '普通模式'
    while True:
        result = _play_once(duration=duration, interval=interval, auto_flag=auto_flag)
        if result != 'contra':
            return result == 'continue'
        contradictions += 1
        if contradictions >= CONTRADICTION_MAX_ATTEMPTS:
            print('[contra] 连续 %d 次复核都是矛盾，均已停止点击；退出引擎。' % contradictions)
            print('         请核对棋盘、窗口是否被遮挡及标定区域后，再重新开始监听。')
            raise EngineStop(EXIT_CODE_CONTRADICTION, 'consecutive contradictions')
        print('[retry] 复核出现矛盾（连续第 %d/%d 次），本轮不点击；'
              '%.1f 秒后保持原命令重试（%s）。'
              % (contradictions, CONTRADICTION_MAX_ATTEMPTS,
                 CONTRADICTION_RETRY_DELAY, mode))
        time.sleep(CONTRADICTION_RETRY_DELAY)


def game_all(auto_flag=False):
    _LAST_ROUND['sig'] = None  # 每次按 B/Z 都是一次新的连续执行，重复检测从零开始
    while game_once(auto_flag=auto_flag):
        pass
    if auto_flag:
        print('[done] 已停止。猜完一步后按 Z 继续（单步自动标雷按 X，普通模式按 B）。')
    else:
        print('[done] 已停止。猜完一步后按 B 继续（自动标雷模式按 Z）。')


# 连续矛盾退出时由 on_press 设置，start_listen 结束后由 main 作为进程退出码退出。
_ENGINE_EXIT_CODE = 0


def on_press(key):
    # print(key,str(key))
    global _ENGINE_EXIT_CODE
    if isinstance(key, KeyCode):
        ch = key.char
        try:
            if ch == 'a':
                game_once(auto_flag=False)

            elif ch == 'x':  # 单步 + 自动标雷模式（只左键点安全格，旗由游戏自己插）
                game_once(auto_flag=True)

            elif ch == 'b':
                game_all(auto_flag=False)

            elif ch == 'z':  # 连续 + 自动标雷模式：只左键点安全格，旗由游戏自己插
                game_all(auto_flag=True)

            elif ch == 'r':
                record_board(model, path=RECORD_PATH)

            elif ch == 's':  # 显示识别结果
                pool = Pool(1)
                pool.apply_async(show_recognized, args=(get_cnn_board(model),))
                pool.close()
                pool.join()

            elif ch == 'c':  # 显示截图结果
                pool = Pool(1)
                pool.apply_async(show_screen_shoot)
                pool.close()
                pool.join()

            elif ch == 'q':
                return False
        except EngineStop as exc:
            # 连续矛盾等需要退出引擎的情况：让 pynput 正常结束监听，再在 main 里按退出码退出。
            # 不在回调里直接 sys.exit，是因为 SystemExit 不会被 pynput 的异常包装捕获。
            _ENGINE_EXIT_CODE = exc.code
            if exc.reason == 'boom':
                _ENGINE_EXIT_CODE = 0
            return False


def start_listen():
    global _ENGINE_EXIT_CODE
    _ENGINE_EXIT_CODE = 0
    with Listener(on_press=on_press) as listener:
        listener.join()
    return _ENGINE_EXIT_CODE


KEY_HELP = (
    '开始监听,按 A 键截图并执行脚本一次（普通模式）,\n'
    '按 X 键截图并执行脚本一次（自动标雷模式，需先在游戏里打开该选项）,\n'
    '按 B 键截图并执行脚本直到无法推理（普通模式）,\n'
    '按 Z 键同上，但用「自动标雷」模式（需先在游戏里打开该选项）,\n'
    '按 C 键截图并显示截图结果,\n'
    '按 S 键截图并显示预测结果,\n'
    '按 R 键截图并保存截图到文件夹,\n'
    '按 Q 键退出,\n'
    '注：1.遇到颜色冲突/约束矛盾时会按原命令自动重试，连续 3 次矛盾才退出引擎\n'
    '2.如果鼠标失去控制，快速移动鼠标，将鼠标移出屏幕左上角会强制退出程序\n'
    '3.显示截图结果和预测结果与主线程冲突，需要开启新进程，响应会比较慢'
)


def main():
    """加载模型、核对类别表、打印按键说明，然后进入按键监听。"""
    global model
    print('[model] 正在加载模型：%s' % MODEL_PATH, flush=True)
    model = load_model(MODEL_PATH)
    print('[model] 模型加载完成', flush=True)
    mismatch = check_model_classes(model)
    if mismatch:
        print('[model] %s；请用 python -m minesweeper_copilot.tools.train 重训后再运行' % mismatch)
    print(KEY_HELP)
    code = start_listen()
    if code:
        sys.exit(code)


if __name__ == '__main__':
    main()
