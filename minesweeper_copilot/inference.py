"""原始四步规则，返回一基坐标（保留上游接口）。"""
import numpy as np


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
