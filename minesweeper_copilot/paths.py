# -*- coding: utf-8 -*-
"""运行目录与资源目录的唯一解析入口。

同一份代码要跑在三种环境里，目录规则必须写死在一处：

- 源码运行（python -m minesweeper_copilot）：仓库根目录既是用户数据目录也是资源目录；
- PyInstaller 打包后：exe 所在目录放用户数据（config.json / samples / screenshots / logs），
  随包只读资源（models/）放在 PyInstaller 的 _MEIPASS 里；
- 调试或自定义部署：环境变量 MINESWEEPER_HOME 可以强制指定用户数据目录。

其他模块不要再用 __file__ 自己推目录，统一从这里拿。
"""

import os
import sys


def is_frozen():
    """是否运行在 PyInstaller 打出来的可执行文件里。"""
    return bool(getattr(sys, 'frozen', False))


def app_dir():
    """用户数据目录：配置、截图、样本、日志都写在这里。"""
    env = os.environ.get('MINESWEEPER_HOME')
    if env:
        return os.path.abspath(env)
    if is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    # 源码运行：本文件在 <仓库根>/minesweeper_copilot/paths.py
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resource_dir():
    """随包只读资源目录：models/ 等。"""
    if is_frozen():
        return getattr(sys, '_MEIPASS', app_dir())
    return app_dir()


def resource_path(*parts):
    """拼出资源文件的绝对路径，例如 resource_path('models', 'recognize_new.keras')。"""
    return os.path.join(resource_dir(), *parts)
