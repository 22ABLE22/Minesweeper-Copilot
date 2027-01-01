# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：Minesweeper Copilot（onedir）。

onedir 而不是 onefile：TensorFlow 体量大，onefile 每次启动都要解压一遍，
又慢又占内存；onedir 启动快，也方便把 config.json 放在 exe 旁边。

打包：
    D:/ProgramData/miniconda3/envs/mine-sweeping/python.exe -m PyInstaller \
        packaging/MinesweeperCopilot.spec --noconfirm

产物：
    dist/MinesweeperCopilot/MinesweeperCopilot.exe
"""
import os
import sys

from PyInstaller.utils.hooks import collect_dynamic_libs

ROOT = os.path.dirname(SPECPATH)
LITE = os.getenv('MINESWEEPER_LITE_BUILD') == '1'

# conda 把运行时 DLL 放在 Library/bin，而不是和 python.exe 同级；PyInstaller
# 分析扩展模块时能找到这些 .pyd，却不会顺着依赖把 Library/bin 里的 DLL 收进来。
# 少了它们，exe 会在 import _ctypes/_tkinter/pyexpat/ssl 时依次报 DLL load failed，
# 所以这里显式打包一组运行时 DLL（名字按 conda 环境实测）。
CONDA_BIN = os.path.join(os.path.dirname(sys.executable), 'Library', 'bin')
RUNTIME_DLLS = [
    'ffi.dll', 'ffi-7.dll', 'ffi-8.dll',
    'tcl86t.dll', 'tk86t.dll',
    'libexpat.dll', 'expat.dll',
    'libssl-3-x64.dll', 'libcrypto-3-x64.dll',
    'sqlite3.dll', 'libbz2.dll', 'bzip2.dll', 'liblzma.dll',
    'concrt140.dll', 'msvcp140_1.dll', 'msvcp140_2.dll',
    'msvcp140_atomic_wait.dll', 'msvcp140_codecvt_ids.dll',
    'vcamp140.dll', 'vccorlib140.dll',
]

# 普通 python.org 安装（比如 GitHub Actions 的 windows runner）没有 conda 的
# Library/bin；tkinter/ssl/sqlite 等 DLL 由 PyInstaller 自动收集，这里只补充
# 真正存在的 conda 运行时文件，缺什么就跳过。
runtime_binaries = collect_dynamic_libs('ai_edge_litert')
if os.path.isdir(CONDA_BIN):
    for _name in RUNTIME_DLLS:
        _path = os.path.join(CONDA_BIN, _name)
        if os.path.isfile(_path):
            runtime_binaries.append((_path, '.'))

a = Analysis(
    [os.path.join(ROOT, 'packaging', 'launcher.py')],
    pathex=[ROOT],
    binaries=runtime_binaries,
    datas=[
        (os.path.join(ROOT, 'minesweeper_copilot', 'mine.ico'), 'minesweeper_copilot'),
        (os.path.join(ROOT, 'models', 'recognize_new.tflite'), 'models'),
        (os.path.join(ROOT, 'models', 'recognize_new.tflite.json'), 'models'),
        (os.path.join(ROOT, 'models', 'recognize_new.keras'), 'models'),
        (os.path.join(ROOT, 'models', 'recognize_new.classes.json'), 'models'),
    ],
    hiddenimports=[
        'tkinter',
        'tkinter.scrolledtext',
        'tkinter.messagebox',
        'PIL._tkinter_finder',
        'pynput.keyboard._win32',
        'pynput.mouse._win32',
    ],
    hookspath=[],
    hooksconfig={'matplotlib': {'backends': ['QtAgg']}},
    runtime_hooks=[],
    excludes=['tensorflow', 'keras', 'tensorboard', 'scipy', 'pandas', 'IPython', 'torch', 'jax'] if LITE else [],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    icon=os.path.join(ROOT, 'minesweeper_copilot', 'mine.ico'),
    exclude_binaries=True,
    name='MinesweeperCopilot',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name='MinesweeperCopilot',
)
