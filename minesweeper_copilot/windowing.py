"""定位已知扫雷浏览器窗口。查询失败返回空值；执行前的强校验则抛 RuntimeError。"""

import ctypes
import re
from contextlib import contextmanager
from ctypes import wintypes as wt
from operator import index

GAME_WINDOW_KEYWORDS = ('扫雷', 'minesweeper')  # 保留旧入口引用

BROWSER_PROCESSES = (
    'msedge.exe', 'chrome.exe', 'firefox.exe', 'iexplore.exe',
    'brave.exe', 'opera.exe', 'vivaldi.exe', '360se.exe',
    '360chrome.exe', 'qqbrowser.exe', 'sogouexplorer.exe',
    'ucbrowser.exe', 'quark.exe', 'seamonkey.exe',
)


def _game_title(title):
    """匹配目标网页完整标题及浏览器生成的页数、配置名后缀，不匹配仓库或助手。"""
    # Edge 的 Win32 标题可能在 Microsoft 后含 U+200B；UIA 会隐藏它。
    title = title.replace("\u200b", "")
    return bool(re.fullmatch(
        r"扫雷游戏网页版\s*[-–—]\s*Minesweeper"
        r"(?:\s*(?:和另外\s*\d+\s*个页面|and \d+ more (?:pages?|tabs?)))?"
        r"(?:\s+[-–—]\s+(?:[^-–—]+\s+[-–—]\s+)?"
        r"(?:Microsoft Edge|Google Chrome|Mozilla Firefox|Brave|Opera|Vivaldi|Chromium))?",
        title.strip(), re.IGNORECASE)) and not re.search(r"github|copilot", title, re.I)


def _win32():
    try:
        u, k = ctypes.windll.user32, ctypes.windll.kernel32
        u.GetForegroundWindow.restype = wt.HWND
        k.OpenProcess.restype = wt.HANDLE
        k.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
        k.CloseHandle.argtypes = [wt.HANDLE]
        return ctypes
    except (AttributeError, OSError):
        return None


def _title(u, h):
    buf = ctypes.create_unicode_buffer(u.GetWindowTextLengthW(h) + 1)
    if not u.GetWindowTextW(h, buf, len(buf)):
        return ""
    return buf.value


def foreground_window():
    api = _win32()
    if api is not None:
        u = api.windll.user32
        return _title(u, u.GetForegroundWindow()) or None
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


def _matches(api, h):
    u = api.windll.user32
    if not h or not u.IsWindowVisible(h) or u.IsIconic(h) or not u.IsWindowEnabled(h):
        return False
    if not _game_title(_title(u, h)):
        return False
    pid = wt.DWORD()
    return bool(u.GetWindowThreadProcessId(h, ctypes.byref(pid)) and
                _process_name(api, pid.value) in BROWSER_PROCESSES)


def _windows(u):
    # EnumWindows 按 Z 顺序枚举；只在回调里收集句柄，避免 ctypes 吞掉回调异常。
    result = []
    callback = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)(
        lambda h, _: result.append(h) is None)
    if not u.EnumWindows(callback, 0):
        raise RuntimeError("无法检查窗口遮挡")
    return result


def game_window():
    """优先当前窗口；有多个后台游戏窗口时不擅自选择。"""
    api = _win32()
    if api is not None:
        u = api.windll.user32
        try:
            h = u.GetForegroundWindow()
            if _matches(api, h):
                return h, _title(u, h)
            candidates = [w for w in _windows(u) if _matches(api, w)]
            if len(candidates) == 1:
                return candidates[0], _title(u, candidates[0])
        except (OSError, RuntimeError):
            pass
    return None, None


def activate_game_window():
    """仅在用户发起操作时尝试激活；执行中应使用 require_target，不能抢回焦点。"""
    api = _win32()
    h, title = game_window()
    if not api or not h:
        return None, False
    u = api.windll.user32
    if u.GetForegroundWindow() != h:
        u.SetForegroundWindow(h)
    return title, u.GetForegroundWindow() == h and _matches(api, h)


@contextmanager
def _physical(u):
    # 只切换调用线程，避免修改 Qt 或其他线程的 DPI 策略。
    try:
        switch = u.SetThreadDpiAwarenessContext
        switch.restype = wt.HANDLE
        switch.argtypes = [wt.HANDLE]
        previous = switch(-4)  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
    except (AttributeError, OSError) as exc:
        raise RuntimeError("无法使用物理像素，请使用新版 Windows") from exc
    if not previous:
        raise RuntimeError("切换物理像素坐标失败")
    try:
        yield
    finally:
        switch(previous)


def _client_rect(u, h):
    rect, origin = wt.RECT(), wt.POINT()
    if (not u.GetClientRect(h, ctypes.byref(rect)) or
            not u.ClientToScreen(h, ctypes.byref(origin)) or
            rect.right <= 0 or rect.bottom <= 0):
        raise RuntimeError("无法读取游戏客户区")
    return origin.x, origin.y, rect.right, rect.bottom


def target_rect(hwnd):
    """浏览器客户区在屏幕上的物理像素 (x, y, width, height)，含浏览器工具栏。"""
    api = _win32()
    if not api or not _matches(api, hwnd):
        raise RuntimeError("找不到可用的扫雷网页")
    with _physical(api.windll.user32):
        return _client_rect(api.windll.user32, hwnd)


def _contains(outer, inner):
    x, y, w, h = outer
    a, b, c, d = inner
    return c > 0 and d > 0 and x <= a and y <= b and a + c <= x + w and b + d <= y + h


def _uncovered(api, target, region):
    """检查整个区域，而非仅检测四角；保守拒绝覆盖棋盘的小窗口。"""
    u = api.windll.user32
    x, y, w, h = region
    for other in _windows(u):
        if other == target:
            return True
        if not u.IsWindowVisible(other) or u.IsIconic(other):
            continue
        rect = wt.RECT()
        if not u.GetWindowRect(other, ctypes.byref(rect)):
            return False
        if max(rect.left, x) >= min(rect.right, x+w) or max(rect.top, y) >= min(rect.bottom, y+h):
            continue
        # 虚拟桌面上被 DWM 隐藏的窗口不会遮住当前桌面。
        cloaked = wt.DWORD()
        if (api.windll.dwmapi.DwmGetWindowAttribute(wt.HWND(other), 14, ctypes.byref(cloaked),
                                                  ctypes.sizeof(cloaked)) != 0 or not cloaked.value):
            return False
    return False


def require_target(region=None, expected=None):
    """验证前台 HWND 与可选的物理棋盘区域；不激活窗口，不点击。

    不传 region 时仅验证窗口身份，供定位前使用；自动点击必须传入完整棋盘区域。
    标题不能证明 URL 或棋盘内容，调用方还须验证截图并在每次操作前重新检查。
    """
    api = _win32()
    if not api:
        raise RuntimeError("仅支持 Windows 前台游戏窗口")
    u = api.windll.user32
    h = u.GetForegroundWindow()
    if (expected is not None and h != expected) or not _matches(api, h):
        raise RuntimeError("请将扫雷游戏网页版切到前台，保持同一窗口")
    if region is not None:
        try:
            x, y, w, height = map(index, region)
        except (TypeError, ValueError) as exc:
            raise RuntimeError("棋盘区域必须为四个整数") from exc
        area = x, y, w, height
        with _physical(u):
            screen = (0, 0, u.GetSystemMetrics(0), u.GetSystemMetrics(1))
            if not _contains(screen, area) or not _contains(_client_rect(u, h), area):
                raise RuntimeError("棋盘超出主屏幕或浏览器客户区，请重新标定")
            if not _uncovered(api, h, area):
                raise RuntimeError("棋盘被遮挡或无法确认，已暂停")
    if not _matches(api, h) or u.GetForegroundWindow() != h:
        raise RuntimeError("检查期间游戏窗口发生变化")
    return h
