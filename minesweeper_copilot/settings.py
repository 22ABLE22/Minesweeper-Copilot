# -*- coding: utf-8 -*-
"""用户设置的读写：config.json 优先于 config.py 里的内置默认值。

为什么要多这一层：
- 源码运行时改 config.py 很方便，但打包成 exe 后 Python 源码是只读的；
- 图形界面也需要一个「保存设置」的落点，不能去正则替换 Python 源码。

优先级：MINESWEEPER_CONFIG 指定的文件 > 程序目录下的 config.json > config.py 默认值。
config.json 只允许出现下面 MUTABLE_KEYS 里的键，其他键忽略，避免拼错一个键就整份失效。
"""

import json
import os
import tempfile

from .paths import app_dir

FILENAME = 'config.json'

# 允许用户在图形界面/配置文件里覆盖的键。net_encoder 这类结构性配置不开放，
# 改错会让模型输出整体错位，只能改代码并重训。
MUTABLE_KEYS = ('BG_REGION', 'ROWS', 'COLS', 'TOTAL_MINES',
                'VERIFY_BY_COLOR', 'VERIFY_BY_PROB')


def config_path():
    """config.json 的完整路径。"""
    env = os.environ.get('MINESWEEPER_CONFIG')
    if env:
        return os.path.abspath(env)
    return os.path.join(app_dir(), FILENAME)


def _check(key, value):
    """校验一个键，返回规范化后的值；不合法就抛 ValueError。"""
    if key == 'BG_REGION':
        if not isinstance(value, (list, tuple)) or len(value) != 4:
            raise ValueError('BG_REGION 必须是 4 个整数 (x, y, w, h)')
        try:
            region = tuple(int(v) for v in value)
        except (TypeError, ValueError):
            raise ValueError('BG_REGION 必须是 4 个整数 (x, y, w, h)')
        if region[2] <= 0 or region[3] <= 0:
            raise ValueError('BG_REGION 的宽和高必须大于 0')
        return region
    if key in ('ROWS', 'COLS'):
        try:
            n = int(value)
        except (TypeError, ValueError):
            raise ValueError('%s 必须是整数' % key)
        if not 1 <= n <= 500:
            raise ValueError('%s 必须在 1~500 之间' % key)
        return n
    if key == 'TOTAL_MINES':
        try:
            n = int(value)
        except (TypeError, ValueError):
            raise ValueError('TOTAL_MINES 必须是整数')
        if n < 0:
            raise ValueError('TOTAL_MINES 不能是负数（0 表示让程序读网页计数器）')
        return n
    if key in ('VERIFY_BY_COLOR', 'VERIFY_BY_PROB'):
        if isinstance(value, str):
            return value.strip().lower() in ('1', 'true', 'yes', 'on')
        return bool(value)
    raise ValueError('不认识的配置项：%s' % key)


def normalize(values):
    """把外部传入的 dict 校验成可写入的配置。"""
    if not isinstance(values, dict):
        raise ValueError('配置必须是一个 JSON 对象')
    out = {}
    for key in MUTABLE_KEYS:
        if key in values:
            out[key] = _check(key, values[key])
    return out


def load(path=None):
    """读取用户配置；文件不存在或损坏时返回空 dict（并提示一次）。"""
    path = path or config_path()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception as exc:
        print('[config] %s 读取失败（%s），改用内置默认值' % (path, exc))
        return {}
    try:
        return normalize(data)
    except ValueError as exc:
        print('[config] %s 里有不合法的项（%s），该文件被忽略' % (path, exc))
        return {}


def save(values, path=None):
    """合并写入 config.json（原子替换，写一半断电也不会留下半个文件）。"""
    path = path or config_path()
    patch = normalize(values)
    if not patch:
        raise ValueError('没有可保存的配置项')
    current = {}
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                current = json.load(f)
        except Exception:
            current = {}
    if not isinstance(current, dict):
        current = {}
    current.update(patch)
    folder = os.path.dirname(os.path.abspath(path)) or '.'
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.config-', suffix='.json', dir=folder)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(current, f, ensure_ascii=False, indent=2)
            f.write('\n')
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return path


def describe(values):
    """给日志/界面用的一行摘要。"""
    parts = []
    if 'BG_REGION' in values:
        parts.append('区域=%s' % (tuple(values['BG_REGION']),))
    for key, label in (('ROWS', '行'), ('COLS', '列'), ('TOTAL_MINES', '雷数')):
        if key in values:
            parts.append('%s=%s' % (label, values[key]))
    return '，'.join(parts) if parts else '（空）'
