# -*- coding: utf-8 -*-
"""Minesweeper Copilot 统一入口。

用法：
    python -m minesweeper_copilot                # 启动图形界面（默认）
    python -m minesweeper_copilot --gui          # 同上，显式指定
    python -m minesweeper_copilot --engine       # 运行命令行快捷键引擎
    python -m minesweeper_copilot --calibrate    # 打开独立标定工具

命令行版的原用法保持不变：--engine 等同于原来的 python -m minesweeper_copilot。
"""
import sys


def _force_utf8_stdio():
    """把标准输出/错误固定成 UTF-8。

    Windows 下重定向到管道时 Python 默认用 GBK，引擎打印窗口标题等含罕见
    字符的文本会抛 UnicodeEncodeError（在 pynput 回调里会直接带崩进程）。
    图形界面就是用管道读引擎输出的，所以入口处统一改成 UTF-8。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            # line_buffering：打包后用管道/文件接输出时默认是块缓冲，
            # 图形界面会等好几 KB 才看到第一行日志，看起来像卡住。
            stream.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)
        except Exception:
            pass


def main(argv=None):
    import multiprocessing
    multiprocessing.freeze_support()
    _force_utf8_stdio()
    args = list(sys.argv[1:] if argv is None else argv)

    if '--engine' in args:
        sys.argv = [sys.argv[0]] + [a for a in args if a != '--engine']
        print('[engine] 正在导入运行库…', flush=True)
        from .autoplay import main as engine_main
        print('[engine] 运行库就绪', flush=True)
        return engine_main()

    if '--calibrate' in args:
        sys.argv = [sys.argv[0]] + [a for a in args if a != '--calibrate']
        from .tools.calibrate import main as calibrate_main
        return calibrate_main()

    sys.argv = [sys.argv[0]] + [a for a in args if a != '--gui']
    from .gui import main as gui_main
    return gui_main(args)


if __name__ == '__main__':
    sys.exit(main())
