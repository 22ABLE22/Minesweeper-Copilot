# -*- coding: utf-8 -*-
"""Windows 窗口定位：找到扫雷窗口、看前台是谁、尽力把它切到最前面。

单独拆出来是为了让图形界面也能用同一套逻辑，又不用 import autoplay
（autoplay 会拉起 TensorFlow，界面启动会慢十几秒）。
非 Windows 平台所有函数都安全地返回 None / False。
"""

import ctypes

GAME_WINDOW_KEYWORDS = ('扫雷', 'minesweeper')


def _win32():
    """取 ctypes（仅 Windows 有用）；其它平台返回 None，让窗口相关的功能自动跳过。"""
    try:
        import ctypes.wintypes  # noqa: F401  —— EnumWindows 的回调签名要用到
        return ctypes
    except Exception:
        return None


def foreground_window():
    """当前最前面那个窗口的标题；取不到（非 Windows / 无窗口）时返回 None。"""
    api = _win32()
    if api is None:
        return None
    try:
        u = api.windll.user32
        h = u.GetForegroundWindow()
        n = u.GetWindowTextLengthW(h)
        buf = api.create_unicode_buffer(n + 1)
        u.GetWindowTextW(h, buf, n + 1)
        return buf.value or None
    except Exception:
        return None


def game_window():
    """标题命中 GAME_WINDOW_KEYWORDS 的可见窗口，返回 (句柄, 标题)；没有则 (None, None)。"""
    api = _win32()
    if api is None:
        return None, None
    try:
        u = api.windll.user32
        found = []
        proto = api.WINFUNCTYPE(api.c_bool, api.wintypes.HWND,
                                api.wintypes.LPARAM)

        def cb(h, _l):
            if not u.IsWindowVisible(h) or u.IsIconic(h):
                return True
            n = u.GetWindowTextLengthW(h)
            buf = api.create_unicode_buffer(n + 1)
            u.GetWindowTextW(h, buf, n + 1)
            if any(k.lower() in buf.value.lower() for k in GAME_WINDOW_KEYWORDS):
                found.append((h, buf.value))
                return False
            return True

        u.EnumWindows(proto(cb), 0)
        return found[0] if found else (None, None)
    except Exception:
        return None, None


def activate_game_window():
    """尽力把扫雷窗口切到最前面，返回 (标题, 是否成功切过去)。

    已经是前台就不动。系统只在「调用进程本来就在前台」时才允许抢前台，
    所以从后台进程调用常常失败——失败不要紧，盘面门禁会兜底并打印当时的前台窗口。
    图形界面里由按钮触发时，界面自己就是前台，成功率高一些。
    """
    api = _win32()
    h, title = game_window()
    if api is None or h is None:
        return None, False
    u = api.windll.user32
    if u.GetForegroundWindow() == h:
        return title, True
    try:
        u.ShowWindow(h, 9)  # SW_RESTORE：最小化的窗口先还原
        u.SetForegroundWindow(h)
    except Exception:
        pass
    return title, u.GetForegroundWindow() == h
