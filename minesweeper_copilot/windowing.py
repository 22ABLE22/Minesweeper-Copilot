# -*- coding: utf-8 -*-
"""Windows 窗口定位：找到扫雷窗口、看前台是谁、尽力把它切到最前面。

单独拆出来是为了让图形界面也能用同一套逻辑，又不用 import autoplay
（autoplay 会拉起 TensorFlow，界面启动会慢十几秒）。
非 Windows 平台所有函数都安全地返回 None / False。
"""

import ctypes

GAME_WINDOW_KEYWORDS = ('扫雷', 'minesweeper')

# 浏览器进程名。扫雷网页的窗口标题里带「扫雷 / Minesweeper」，但助手对话
# 窗口的标题也可能带「扫雷」二字（比如本工具正在讨论扫雷）；只按标题枚举
# 会误把助手窗口当成游戏。因此优先选择浏览器进程的窗口，找不到浏览器
# 再回退到任意标题命中的可见窗口（覆盖桌面版扫雷程序）。
BROWSER_PROCESSES = (
    'msedge.exe', 'chrome.exe', 'firefox.exe', 'iexplore.exe',
    'brave.exe', 'opera.exe', 'vivaldi.exe', '360se.exe',
    '360chrome.exe', 'qqbrowser.exe', 'sogouexplorer.exe',
    'ucbrowser.exe', 'quark.exe', 'seamonkey.exe',
)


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


def _process_name(api, pid):
    """取进程可执行文件名（小写）；取不到返回 None。"""
    try:
        k = api.windll.kernel32
        k.OpenProcess.restype = api.wintypes.HANDLE
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return None
        try:
            buf = api.create_unicode_buffer(1024)
            size = api.wintypes.DWORD(1024)
            if k.QueryFullProcessImageNameW(h, 0, buf, api.byref(size)):
                return buf.value.replace('\\', '/').rsplit('/', 1)[-1].lower()
            return None
        finally:
            k.CloseHandle(h)
    except Exception:
        return None


def game_window():
    """标题命中 GAME_WINDOW_KEYWORDS 的可见窗口，返回 (句柄, 标题)；没有则 (None, None)。

    命中多个窗口时优先返回浏览器进程的窗口，避免把标题里恰好带「扫雷」的
    助手窗口误当成游戏。
    """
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
            return True

        u.EnumWindows(proto(cb), 0)
        if not found:
            return None, None
        for h, title in found:
            pid = api.wintypes.DWORD()
            u.GetWindowThreadProcessId(h, api.byref(pid))
            name = _process_name(api, pid.value)
            if name in BROWSER_PROCESSES:
                return h, title
        return found[0]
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
        # 只在最小化时还原。对最大化窗口调用 SW_RESTORE 会把它取消最大化，
        # 改变游戏页面大小和棋盘坐标，之前的标定就作废了。
        if u.IsIconic(h):
            u.ShowWindow(h, 9)  # SW_RESTORE
        u.SetForegroundWindow(h)
    except Exception:
        pass
    return title, u.GetForegroundWindow() == h
