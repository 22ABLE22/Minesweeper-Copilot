# -*- coding: utf-8 -*-
"""游戏配置参数，也是整个项目唯一的参数入口。

包内其他模块（autoplay、net、solver、tools/*）都从这里读，
改参数只改这个文件，不要去改各脚本里的常量。

注意：下面所有数值都和「你的屏幕 + 浏览器窗口位置 + 页面缩放比例」强绑定。
换机器、移动/缩放窗口、改浏览器缩放之后，必须重新标定
（`python -m minesweeper_copilot.tools.calibrate`，见 README）。
"""

import os

from . import settings as _settings
from .paths import app_dir, resource_path

# ------------------------------------------------------------------ 棋盘区域
# BG_REGION: 游戏棋盘在屏幕上的像素区域 (x, y, w, h)
#   x, y : 棋盘左上角在屏幕上的坐标（要贴着第一格的左上角，不要把窗口边框算进去）
#   w, h : 棋盘整体的宽、高（只算棋盘，不含标题栏、工具栏、状态栏）
# 如果习惯用 (x1, y1, x2, y2) 表示，就写成 (x1, y1, x2 - x1, y2 - y1)
BG_REGION = (17, 184, 2500, 1172)

# 棋盘行数、列数（必须和游戏里设置的完全一致，否则格子会被切错）
ROWS = 30
COLS = 64

# 整盘雷数。只给 solver.py 算概率用：推不动时它会算出「点哪一格最安全」。
# 填 0（推荐）交给程序：每轮读网页左上角的「剩余雷数」，加上已插旗数得到整盘雷数；
# 读不到（窗口最小化、网页换皮肤、缩放太极端）才退回「按已翻开的数字估算」，会偏。
# 填正数则以你填的为准，适合不想让程序去抓窗口的情况。
TOTAL_MINES = 0

# ------------------------------------------------------------------ 编码表
# 编码和解码神经网络的输出。
# -1 旗子 / -2 未翻开 / 9 翻开的地雷 / 10 爆炸的红雷（踩中的那颗）/ 0-6 周围八格的地雷数
# 不含 7、8：实战中 7 需要周围八格里有七颗雷、8 需要八颗全雷，出现概率约 1e-5 与 1e-10，
# 且 7 与普通地雷同为纯黑，排色分不开。真遇到时会被识别成相邻的数字。
net_encoder = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 9: 7, 10: 10, -1: 8, -2: 9}
net_decoder = {v: k for k, v in net_encoder.items()}

# ------------------------------------------------------------------ 防炸雷复核
# 点击前的两道独立复核。原则是「宁可停下等你手动点，也不点错一格」。
#
# P1 颜色复核：用 minesweeper_copilot/tools/collect.py 的数字笔画配色独立复核 CNN。
#   颜色判据和神经网络完全无关，CNN 说某格是 4、颜色说是 6 时直接停住。
#   认错数字是踩雷的唯一来源（推理本身不会点雷），所以这条最划算。
VERIFY_BY_COLOR = True

# P0 概率复核：点击前用 solver.forced_safe() 独立再推一遍，只有「在它所在局部的
#   全部一致解里都不是雷」的格子才点。它只看每格周围的数字、不碰整盘雷数，
#   所以 TOTAL_MINES 填错也不会把可能是雷的格子说成安全（最坏是整盘无解、停下）。
#   推理给出的安全格与它对不上时，就说明有格子被认错了，本轮不点。
VERIFY_BY_PROB = True

# ------------------------------------------------------------ 用户配置覆盖
# 图形界面和打包后的 exe 改不了这份 Python 源码，所以把可调参数放在程序目录的
# config.json 里（源码运行时就是仓库根目录，打包后是 exe 所在目录）；有该文件时以下键优先于上面的默认值：
#   BG_REGION / ROWS / COLS / TOTAL_MINES / VERIFY_BY_COLOR / VERIFY_BY_PROB
# 优先级：MINESWEEPER_CONFIG 环境变量 > 程序目录 config.json > 本文件。
# 源码开发时继续直接改本文件即可（没有 config.json 时行为与以前完全一致）。
# 必须放在所有默认值之后，否则后面的赋值会把覆盖值又盖回去。
_user_config = _settings.load()
if _user_config:
    for _key in _settings.MUTABLE_KEYS:
        if _key in _user_config:
            globals()[_key] = _user_config[_key]
    print('[config] 已加载用户设置 config.json：%s' % _settings.describe(_user_config))

# 单个格子的像素尺寸（由最终生效的 BG_REGION / ROWS / COLS 推导，只读，不要手改）
row_size = BG_REGION[3] / ROWS
cols_size = BG_REGION[2] / COLS

# 自检：横竖格子尺寸必须几乎相等，否则说明 BG_REGION / ROWS / COLS 有一个填错了
if abs(row_size - cols_size) > 0.5:
    print(
        '[config] 警告：格子尺寸不一致（行高 %.2fpx vs 列宽 %.2fpx），'
        '请重新检查 BG_REGION / ROWS / COLS' % (row_size, cols_size)
    )

# ------------------------------------------------------------------ 路径
# 用户数据目录：源码运行时是仓库根，打包后是 exe 所在目录（见 paths.py）。
# 从任何工作目录启动都能找到这些目录。
BASE_DIR = app_dir()

# 随包只读资源：模型文件。打包后被解压到 _MEIPASS，源码运行时就是仓库里的 models/。
MODELS_DIR = resource_path('models')

# 训练集：每个类别一个子文件夹，文件夹名就是 net_encoder 的键（-2、-1、0..9）
TRAIN_PATH = os.path.join(BASE_DIR, 'data', 'imgs')

# tools.collect 采集新样本的目录（按数字颜色打标签，见 README）。
# 筛完并入 data/imgs 后再重训；samples/ 不入库。
SAMPLES_PATH = os.path.join(BASE_DIR, 'samples', 'auto')

# 按 R 键记录新样本的目录（同样按类别分子文件夹）
RECORD_PATH = os.path.join(BASE_DIR, 'dir')
