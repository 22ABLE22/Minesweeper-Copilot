"""读取扫雷网页左上角的「剩余雷数」计数器。

计数器是一个 3 位七段数码管（站点用 10 张 13x23 的精灵图逐位绘制，数值补零到 3 位）。
它只有三种像素：亮段 R=255、灭段留下的「鬼影」R=128、背景黑，所以单看红色通道就能把
数字和界面其它部分分开。识别用站点自带的七段精灵当模板做归一化互相关（NCC），
不靠字形猜测。

先把计数器那块黑底矩形找出来（宽高比 39:23，很好认），再按 39x23 的三等分逐位匹配。
万一是深色主题、黑底和背景糊在一起，就退回「红信号外接框 + 缩放/偏移网格搜索」，
两条路都失败就返回 None——调用方退回按已翻开的数字估算，绝不瞎猜。

几个约定：
- 读的是「剩余雷数」，不是整盘雷数；整盘雷数 = 剩余雷数 + 已插旗数。
- 用 PrintWindow 抓窗口内容，窗口被别的窗口盖住也能读到（但点格子仍然要求窗口在前台）。
"""

import base64

import numpy as np

SPRITE_W, SPRITE_H = 13, 23
DIGIT_SPRITES = {
    '0': ('AAH/F/TfZwc4OcHODnBzAZAEAAQBMBnBzg5wc4OcHN9l/R/wAAA=',
          'AAAAAAAAAAAAAAAAAAAAAAKgKoCoAAAAAAAAAAAAAAAAAAAAAAA='),
    '1': ('AAAAAAQAYAcAOAHADgBwAYAEAAABABgBwA4AcAOAHABgAQAAAAA=',
          'AACqEqBKBQAQAUAEAFABABKgKoSoEAFABABQAQAUAEoEqAqgAAA='),
    '2': ('AAH/B/QfYAcAOAHADgBwAYf0f8X8MAHADgBwA4AcAN8F/B/wAAA=',
          'AAAAEABABQAQAUAEAFABABAAAAABABABQAQAUAEAFABAAQAAAAA='),
    '3': ('AAH/B/QfYAcAOAHADgBwAYf0f8H9ABgBwA4AcAOAHB9h/R/wAAA=',
          'AAAAEABABQAQAUAEAFABABAAAAQAEAFABABQAQAUAEAEAAAAAAA='),
    '4': ('AAAAEATAZwc4OcHODnBzAZf0f8H9ABgBwA4AcAOAHABgAQAAAAA=',
          'AACqAqAKAAAAAAAAAAAAAAAAAAQAEAFABABQAQAUAEoEqAqgAAA='),
    '5': ('AAH/F/DfBwA4AcAOAHADABfwf8H9ABgBwA4AcAOAHB9h/R/wAAA=',
          'AAAAAAQAQAUAEAFABABQAQAEAAQAEAFABABQAQAUAEAEAAAAAAA='),
    '6': ('AAH/F/DfBwA4AcAOAHADABfwf8X9MBnBzg5wc4OcHN9l/R/wAAA=',
          'AAAAAAQAQAUAEAFABABQAQAEAAAAAAAAAAAAAAAAAAAAAAAAAAA='),
    '7': ('AAH/B/QfYAcAOAHADgBwAYAEAAABABgBwA4AcAOAHABgAQAAAAA=',
          'AAAAEABABQAQAUAEAFABABKgKoSoEAFABABQAQAUAEoEqAqgAAA='),
    '8': ('AAH/F/TfZwc4OcHODnBzAZf0f8X9MBnBzg5wc4OcHN9l/R/wAAA=',
          'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA='),
    '9': ('AAH/F/TfZwc4OcHODnBzAZf0f8H9ABgBwA4AcAOAHB9h/R/wAAA=',
          'AAAAAAAAAAAAAAAAAAAAAAAAAAQAEAFABABQAQAUAEAEAAAAAAA='),
}

MIN_SCORE = 0.55      # 单个数字的最低置信度，低于它就整串作废
MIN_MARGIN = 0.05     # 最高分与次高分的差，太近说明两个数字分不开
SEARCH_H = 320        # 计数器只可能在窗口左上角，搜索范围先砍到这个大小
SEARCH_W = 320


def _unpack(b64):
    """把压缩的 1 bit 掩膜解成 SPRITE_H x SPRITE_W 的布尔数组。"""
    bits = np.unpackbits(np.frombuffer(base64.b64decode(b64), dtype=np.uint8))
    return bits[:SPRITE_W * SPRITE_H].reshape(SPRITE_H, SPRITE_W).astype(bool)


_TEMPLATE_CACHE = {}


def templates():
    """每个数字一张 0/0.5/1 的浮点模板（亮段 1、鬼影 0.5、背景 0）。"""
    if not _TEMPLATE_CACHE:
        for d, (lit_b64, ghost_b64) in DIGIT_SPRITES.items():
            lit = _unpack(lit_b64)
            ghost = _unpack(ghost_b64) & ~lit
            _TEMPLATE_CACHE[d] = np.where(lit, 1.0, np.where(ghost, 0.5, 0.0))
    return _TEMPLATE_CACHE


def ink_signal(rgb):
    """彩色笔画强度：最亮通道减最暗通道。黑底为 0，亮段约 255，鬼影约 128。

    不写死红色——站点的皮肤有红字也有蓝字，纯黑背景上「有彩」就是笔画，
    灰度界面（灰底白底的边框、文字）在这里是 0，不会混进来。
    """
    a = np.asarray(rgb, dtype=np.int16)
    hi = a.max(axis=2)
    lo = a.min(axis=2)
    return (hi - lo).astype(np.float32)


red_signal = ink_signal  # 旧名字，留作兼容


def _scale(arr, h, w):
    """把 13x23 的精灵缩放到 h x w。

    用双线性而不是最近邻：网页把精灵放大时是插值渲染的，模板跟着插值才对得上，
    否则整幅图会出现半像素的相位差，NCC 被拉低。
    """
    from PIL import Image
    img = Image.fromarray((np.asarray(arr) * 255.0).round().astype(np.uint8))
    return np.asarray(img.resize((w, h), Image.BILINEAR), dtype=np.float32) / 255.0


def _ncc(patch, tpl):
    """归一化互相关；两者都减均值再算余弦，避免亮度梯度影响。"""
    a = patch - patch.mean()
    b = tpl - tpl.mean()
    na = float(np.sqrt((a * a).sum()))
    nb = float(np.sqrt((b * b).sum()))
    if na < 1e-6 or nb < 1e-6:
        return -1.0
    return float((a * b).sum() / (na * nb))


def _cell_scores(patch, tpls, cache):
    """单格对 10 个模板各打一个分，返回 {数字: 分数}（模板按格子尺寸缓存）。"""
    h, w = patch.shape
    key = (h, w)
    if key not in cache:
        cache[key] = {d: _scale(t, h, w) for d, t in tpls.items()}
    return {d: _ncc(patch, cache[key][d]) for d in tpls}


def _decode(sig, x0, y0, cw, ch, tpls, jitter=1):
    """按给定格子尺寸与起点读 3 位；返回 (digits, 总分, 最差置信度, 最小分差)。"""
    cw = int(round(cw))
    ch = int(round(ch))
    cache = {}
    digits = []
    total = 0.0
    worst = 2.0
    margin = 2.0
    for i in range(3):
        cx = int(round(x0 + i * cw))
        best = {}  # 每个数字在所有偏移里的最高分
        for dy in range(-jitter, jitter + 1):
            for dx in range(-jitter, jitter + 1):
                yy, xx = y0 + dy, cx + dx
                if yy < 0 or xx < 0 or yy + ch > sig.shape[0] or xx + cw > sig.shape[1]:
                    continue
                patch = sig[yy:yy + ch, xx:xx + cw]
                if patch.max() < 60:
                    continue
                for d, sc in _cell_scores(patch, tpls, cache).items():
                    if sc > best.get(d, -2.0):
                        best[d] = sc
        if not best:
            return None, -1.0, -1.0, -1.0
        ranked = sorted(best.items(), key=lambda kv: kv[1], reverse=True)
        d0, s0 = ranked[0]
        s1 = ranked[1][1] if len(ranked) > 1 else -2.0
        digits.append((d0, s0, s1))
        total += s0
        worst = min(worst, s0)
        margin = min(margin, s0 - s1)
    return digits, total, worst, margin


def _runs(idx):
    """把一组下标切成若干连续段，[(起, 止), ...]。"""
    out = []
    if len(idx) == 0:
        return out
    start = prev = int(idx[0])
    for v in idx[1:]:
        v = int(v)
        if v == prev + 1:
            prev = v
            continue
        out.append((start, prev))
        start = prev = v
    out.append((start, prev))
    return out


def find_panel(rgb, sig):
    """找计数器那块「黑底 + 彩色数字」的矩形，返回 (x0, y0, 宽, 高) 或 None。

    计数器是网页里少有的「纯黑底 + 彩色笔画」组合，所以按矩形扫：
    先找连续的「黑或有彩」的行，再在行里找连续的列，最后用两条硬指标筛——
    宽高比必须是 39:23（三位数字的画布比例），框里必须有若干高饱和像素（数字）。
    浏览器的工具栏、网页正文都有彩色的图标和文字，但它们凑不成这个比例的黑块。
    """
    lum = np.asarray(rgb, dtype=np.uint8)[:SEARCH_H, :SEARCH_W].max(axis=2)
    sub = sig[:SEARCH_H, :SEARCH_W]
    inside = (lum < 25) | (sub > 25)
    for y0, y1 in _runs(np.where(inside.sum(axis=1) >= 20)[0]):
        bh = y1 - y0 + 1
        if bh < 12 or bh > SPRITE_H * 4:
            continue
        band = inside[y0:y1 + 1]
        need = max(6, int(0.9 * bh))
        for x0, x1 in _runs(np.where(band.sum(axis=0) >= need)[0]):
            bw = x1 - x0 + 1
            s = bh / float(SPRITE_H)
            if abs(bw - 3 * SPRITE_W * s) / (3 * SPRITE_W * s) > 0.25:
                continue
            if (sub[y0:y1 + 1, x0:x1 + 1] > 150).sum() < 15:
                continue
            return x0, y0, bw, bh
    return None


def _search_fallback(sig, tpls):
    """黑底和背景糊在一起时的退路：用红信号外接框 + 缩放/偏移网格搜索。"""
    ys, xs = np.where(sig[:SEARCH_H, :SEARCH_W] > 60)
    if ys.size == 0:
        return [], -1.0, []
    lx, ty = int(xs.min()), int(ys.min())
    bh = int(ys.max()) - ty + 1
    s0 = bh / float(SPRITE_H)
    best = ([], -1.0, [])
    for k in range(6):
        s = s0 * (0.88 + 0.045 * k)
        ch = int(round(SPRITE_H * s))
        cw = int(round(SPRITE_W * s))
        if ch < 10 or cw < 6:
            continue
        step = max(1, int(cw / 6))
        for off in range(0, int(cw) + 1, step):
            digits, total, _w, _m = _decode(sig, lx - cw + off, ty - int(0.1 * ch),
                                            cw, ch, tpls, jitter=1)
            if digits and total > best[1]:
                best = (digits, total, [lx - cw + off, ty - int(0.1 * ch), cw, ch])
    return best[0], best[1], best[2]


def read_panel(rgb):
    """从一张窗口截图里读 3 位数字，返回 (数值或 None, 说明字典)。

    说明字典里 digits 是逐位的 (数字, 置信度, 次高分)，panel 是判定出来的矩形。
    """
    sig = ink_signal(rgb)
    tpls = templates()
    info = {'digits': [], 'panel': None, 'reason': ''}
    panel = find_panel(rgb, sig)
    digits = None
    if panel is not None:
        x0, y0, bw, bh = panel
        info['panel'] = panel
        digits, _t, _w, _m = _decode(sig, x0, y0, bw / 3.0, bh, tpls, jitter=2)
    if not digits:
        digits, _t, box = _search_fallback(sig, tpls)
        if digits and box:
            info['panel'] = tuple(box)
    if not digits:
        info['reason'] = 'no_panel'
        return None, info
    info['digits'] = digits
    if min(d[1] for d in digits) < MIN_SCORE:
        info['reason'] = 'low_confidence'
        return None, info
    if min(d[1] - d[2] for d in digits) < MIN_MARGIN:
        info['reason'] = 'ambiguous'
        return None, info
    info['reason'] = 'ok'
    return int(''.join(d[0] for d in digits)), info


def grab_window(hwnd):
    """用 PrintWindow 抓窗口内容（被遮挡也行），返回 RGB numpy 数组或 None。"""
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        g = ctypes.windll.gdi32
        rect = wintypes.RECT()
        if not u.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        w, h = rect.right - rect.left, rect.bottom - rect.top
        if w <= 0 or h <= 0:
            return None
        hdc = u.GetWindowDC(hwnd)
        mdc = g.CreateCompatibleDC(hdc)
        bmp = g.CreateCompatibleBitmap(hdc, w, h)
        g.SelectObject(mdc, bmp)
        ok = u.PrintWindow(hwnd, mdc, 2)  # 2 = PW_RENDERFULLCONTENT

        class HDR(ctypes.Structure):
            _fields_ = [('biSize', wintypes.DWORD), ('biWidth', wintypes.LONG),
                        ('biHeight', wintypes.LONG), ('biPlanes', wintypes.WORD),
                        ('biBitCount', wintypes.WORD), ('biCompression', wintypes.DWORD),
                        ('biSizeImage', wintypes.DWORD), ('biXPelsPerMeter', wintypes.LONG),
                        ('biYPelsPerMeter', wintypes.LONG), ('biClrUsed', wintypes.DWORD),
                        ('biClrImportant', wintypes.DWORD)]

        bi = HDR()
        bi.biSize = ctypes.sizeof(HDR)
        bi.biWidth = w
        bi.biHeight = -h  # 负高度：自上而下，省得再翻转
        bi.biPlanes = 1
        bi.biBitCount = 32
        bi.biCompression = 0  # BI_RGB
        buf = ctypes.create_string_buffer(w * h * 4)
        got = g.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
        g.DeleteObject(bmp)
        g.DeleteDC(mdc)
        u.ReleaseDC(hwnd, hdc)
        if not ok or got == 0:
            return None
        arr = np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 4)[:, :, :3]
        return np.ascontiguousarray(arr)
    except Exception:
        return None


def read_remaining(hwnd=None):
    """读「剩余雷数」；hwnd 为 None 时自己找扫雷窗口。返回 (数值或 None, 说明)。"""
    from .windowing import game_window  # 延迟导入，避免循环引用
    if hwnd is None:
        hwnd, _title = game_window()
    if hwnd is None:
        return None, {'reason': 'no_window', 'digits': [], 'panel': None}
    img = grab_window(hwnd)
    if img is None:
        return None, {'reason': 'no_image', 'digits': [], 'panel': None}
    value, info = read_panel(img)
    info['image'] = img
    return value, info
