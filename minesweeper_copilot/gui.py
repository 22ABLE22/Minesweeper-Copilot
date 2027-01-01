# -*- coding: utf-8 -*-
"""Minesweeper Copilot 图形界面。

设计原则：界面只做「进程守护 + 参数编辑 + 日志展示」，不碰识别与点击逻辑。
真正的引擎仍然是 python -m minesweeper_copilot（打包后是同一个 exe 的 --engine 模式），
跑在一个独立子进程里。这样做的好处：

- 界面崩了不影响引擎，引擎崩了也不会带崩界面，日志还留在窗口里；
- 现有命令行用法完全不变，界面只是多一个入口；
- 停止、重启都很干脆，不会留下半截状态。

启动方式：
    源码：python -m minesweeper_copilot.gui
    打包：双击 MinesweeperCopilot.exe
"""

import importlib
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from . import __version__, config as config_module
from . import settings as settings_store
from .paths import app_dir, is_frozen
from .windowing import activate_game_window, game_window

APP_TITLE = 'Minesweeper Copilot'
IS_WINDOWS = os.name == 'nt'
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0

FONT = 'Microsoft YaHei UI'
MONO_FONT = 'Consolas'

# 浅色卡片式配色：背景、卡片、描边、主文字、次要文字、主色。
BG = '#F3F5F9'
CARD = '#FFFFFF'
BORDER = '#E1E6EF'
TEXT = '#1F2937'
MUTED = '#667085'
ACCENT = '#2563EB'
ACCENT_ACTIVE = '#1D4ED8'
ACCENT_PRESSED = '#1E40AF'
SUCCESS = '#15803D'
WARNING = '#B45309'
DANGER = '#B91C1C'


def engine_command():
    """引擎子进程的命令行：源码用 -m，打包后复用同一个 exe 的 --engine 分支。"""
    if is_frozen():
        return [sys.executable, '--engine']
    # 必须带 --engine：不带参数启动的是图形界面本身，子进程再开一个界面就会互相卡死
    return [sys.executable, '-m', 'minesweeper_copilot', '--engine']


def calibrate_command():
    """标定工具的命令行；--json 保证写进图形界面同款的 config.json。"""
    if is_frozen():
        return [sys.executable, '--calibrate', '--json']
    return [sys.executable, '-m', 'minesweeper_copilot.tools.calibrate', '--json']


def _popopen(cmd, console=False):
    """启动一个辅助进程，返回 Popen；界面线程不阻塞。"""
    env = os.environ.copy()
    env['PYTHONIOENCODING'] = 'utf-8'
    env['PYTHONUNBUFFERED'] = '1'
    return subprocess.Popen(
        cmd, cwd=app_dir(), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding='utf-8', errors='replace', bufsize=1,
        creationflags=0 if console else CREATE_NO_WINDOW,
    )


def _make_checkbutton(parent, text, variable, command=None, bold=False):
    """创建勾选符号为对钩的复选框。

    全局 ttk 主题用 clam，它的 TCheckbutton 选中时画出来像叉号；经典
    tk.Checkbutton 在 Windows 上画的是对钩，所以所有复选框统一用它。
    """
    return tk.Checkbutton(
        parent, text=text, variable=variable, command=command,
        bg=CARD, fg=TEXT, activebackground=CARD, activeforeground=TEXT,
        selectcolor=CARD, highlightthickness=0, bd=0,
        font=(FONT, 11 if bold else 10, 'bold' if bold else 'normal'),
        cursor='hand2', anchor='w', justify='left', padx=0, pady=2,
    )


class App:
    def __init__(self, root):
        self.root = root
        self.engine = None
        self.reader = None
        self.log_queue = queue.Queue()
        self._closing = False
        self._action_buttons = []

        root.title('%s %s' % (APP_TITLE, __version__))
        root.geometry('980x800')
        root.minsize(760, 640)
        root.configure(bg=BG)
        try:
            root.iconname(APP_TITLE)
        except Exception:
            pass

        self._init_styles()
        self._build_ui()
        self._refresh_form()
        self._on_auto_flag_change()
        self.root.after(100, self._poll_log)
        self.root.protocol('WM_DELETE_WINDOW', self.on_close)

    # ------------------------------------------------------------ 样式
    def _init_styles(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use('clam')
        except Exception:
            pass
        self.style = style
        style.configure('.', font=(FONT, 10), background=BG, foreground=TEXT)
        style.configure('Root.TFrame', background=BG)
        style.configure('Card.TFrame', background=CARD)
        style.configure('Card.TLabel', background=CARD, foreground=TEXT)
        style.configure('CardMuted.TLabel', background=CARD, foreground=MUTED)
        style.configure('CardTitle.TLabel', background=CARD, foreground=TEXT,
                        font=(FONT, 12, 'bold'))
        style.configure('CardHint.TLabel', background=CARD, foreground=MUTED,
                        font=(FONT, 9))
        style.configure('Section.TLabelframe', background=CARD, bordercolor=BORDER,
                        lightcolor=CARD, darkcolor=CARD, relief='solid')
        style.configure('Section.TLabelframe.Label', background=CARD, foreground=TEXT,
                        font=(FONT, 10, 'bold'))
        style.configure('TNotebook', background=BG, borderwidth=0, tabmargins=(0, 6, 0, 0))
        style.configure('TNotebook.Tab', background='#E7ECF4', foreground='#475467',
                        padding=(20, 10), font=(FONT, 10, 'bold'), borderwidth=0)
        style.map('TNotebook.Tab',
                  background=[('selected', CARD), ('active', '#DCE5F3')],
                  foreground=[('selected', ACCENT), ('active', TEXT)])
        style.configure('Primary.TButton', background=ACCENT, foreground='#FFFFFF',
                        borderwidth=0, focusthickness=0, padding=(16, 9),
                        font=(FONT, 10, 'bold'))
        style.map('Primary.TButton',
                  background=[('disabled', '#B9C5D8'), ('active', ACCENT_ACTIVE),
                              ('pressed', ACCENT_PRESSED)],
                  foreground=[('disabled', '#F8FAFC')])
        style.configure('Secondary.TButton', background='#E8EDF5', foreground=TEXT,
                        borderwidth=0, focusthickness=0, padding=(14, 9),
                        font=(FONT, 10))
        style.map('Secondary.TButton',
                  background=[('disabled', '#F1F4F9'), ('active', '#D7E0EC'),
                              ('pressed', '#C8D4E5')],
                  foreground=[('disabled', '#98A2B3')])
        style.configure('Danger.TButton', background='#FEE2E2', foreground=DANGER,
                        borderwidth=0, focusthickness=0, padding=(14, 9),
                        font=(FONT, 10, 'bold'))
        style.map('Danger.TButton',
                  background=[('disabled', '#F5F5F5'), ('active', '#FECACA'),
                              ('pressed', '#FCA5A5')],
                  foreground=[('disabled', '#B8B8B8')])
        style.configure('Action.TButton', background='#F8FAFC', foreground=TEXT,
                        bordercolor='#CBD5E1', lightcolor=CARD, darkcolor=CARD,
                        borderwidth=1, focusthickness=0, padding=(26, 13),
                        font=(FONT, 12, 'bold'))
        style.map('Action.TButton',
                  background=[('disabled', '#F4F6FA'), ('active', '#EEF4FF'),
                              ('pressed', '#DBEAFE')],
                  foreground=[('disabled', '#98A2B3'), ('active', ACCENT)])
        style.configure('TEntry', fieldbackground='#FFFFFF', bordercolor='#CBD5E1',
                        lightcolor='#CBD5E1', darkcolor='#CBD5E1', padding=5)
        style.configure('TSpinbox', fieldbackground='#FFFFFF', bordercolor='#CBD5E1',
                        lightcolor='#CBD5E1', darkcolor='#CBD5E1', padding=4)

    def _card(self, parent, expand=False):
        card = tk.Frame(parent, bg=CARD, highlightbackground=BORDER,
                        highlightcolor=BORDER, highlightthickness=1, bd=0)
        inner = ttk.Frame(card, style='Card.TFrame', padding=16)
        inner.pack(fill='both', expand=True)
        return card, inner

    # ------------------------------------------------------------ 界面
    def _build_ui(self):
        outer = ttk.Frame(self.root, style='Root.TFrame')
        outer.pack(fill='both', expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=1)

        header = tk.Frame(outer, bg='#0F172A')
        header.grid(row=0, column=0, sticky='ew')
        header.columnconfigure(0, weight=1)
        tk.Label(header, text='Minesweeper Copilot', bg='#0F172A', fg='#FFFFFF',
                 font=(FONT, 17, 'bold')).grid(row=0, column=0, sticky='w',
                                             padx=20, pady=(14, 0))
        tk.Label(header, text='扫雷助手 · 智能识别 / 推理 / 点击前复核', bg='#0F172A',
                 fg='#94A3B8', font=(FONT, 9)).grid(row=1, column=0, sticky='w',
                                                  padx=20, pady=(2, 14))
        self.status_var = tk.StringVar(value='● 未启动')
        self.status_label = tk.Label(header, textvariable=self.status_var,
                                     bg='#475569', fg='#F8FAFC',
                                     font=(FONT, 9, 'bold'), padx=12, pady=5)
        self.status_label.grid(row=0, column=1, rowspan=2, sticky='e',
                               padx=(0, 20), pady=14)

        self.notebook = ttk.Notebook(outer)
        self.notebook.grid(row=2, column=0, sticky='nsew', padx=16, pady=(12, 16))

        self.run_tab = ttk.Frame(self.notebook, padding=16, style='Root.TFrame')
        self.settings_tab = ttk.Frame(self.notebook, padding=16, style='Root.TFrame')
        self.help_tab = ttk.Frame(self.notebook, padding=16, style='Root.TFrame')
        self.notebook.add(self.run_tab, text='  运行  ')
        self.notebook.add(self.settings_tab, text='  设置  ')
        self.notebook.add(self.help_tab, text='  说明  ')

        self._build_run_tab()
        self._build_settings_tab()
        self._build_help_tab()

    def _build_run_tab(self):
        tab = self.run_tab
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(2, weight=1)

        # ---- 控制卡：启动 / 停止 / 重新标定
        card, inner = self._card(tab)
        card.grid(row=0, column=0, sticky='ew')
        inner.columnconfigure(0, weight=1)
        ttk.Label(inner, text='引擎控制', style='CardTitle.TLabel').grid(
            row=0, column=0, sticky='w')
        self.config_summary_var = tk.StringVar(value='')
        ttk.Label(inner, textvariable=self.config_summary_var,
                  style='CardHint.TLabel').grid(row=1, column=0, sticky='w', pady=(4, 0))

        bar = ttk.Frame(inner, style='Card.TFrame')
        bar.grid(row=0, column=1, rowspan=2, sticky='e')
        self.start_btn = ttk.Button(bar, text='▶  开始监听', style='Primary.TButton',
                                    command=self.start_engine)
        self.start_btn.pack(side='left')
        self.stop_btn = ttk.Button(bar, text='■  停止', style='Secondary.TButton',
                                   command=self.stop_engine, state='disabled')
        self.stop_btn.pack(side='left', padx=(8, 0))
        ttk.Button(bar, text='重新标定…', style='Secondary.TButton',
                   command=self.run_calibrate).pack(side='left', padx=(8, 0))

        # ---- 操作卡：自动标雷勾选 + 单步 / 连续 / 退出
        card2, inner2 = self._card(tab)
        card2.grid(row=1, column=0, sticky='ew', pady=(12, 0))
        inner2.columnconfigure(0, weight=1)

        top = ttk.Frame(inner2, style='Card.TFrame')
        top.grid(row=0, column=0, sticky='ew')
        top.columnconfigure(0, weight=1)
        ttk.Label(top, text='操作', style='CardTitle.TLabel').grid(row=0, column=0, sticky='w')
        self.var_auto_flag = tk.BooleanVar(value=False)
        self.auto_check = _make_checkbutton(
            top, '自动标雷', self.var_auto_flag,
            command=self._on_auto_flag_change, bold=True)
        self.auto_check.grid(row=0, column=1, sticky='e')
        ttk.Label(top, text='需同时勾选网页里的「自动标雷」；开启后程序只左键点安全格，旗帜交给游戏插。',
                  style='CardHint.TLabel', wraplength=620, justify='right').grid(
            row=1, column=0, columnspan=2, sticky='e', pady=(2, 0))

        keys = ttk.Frame(inner2, style='Card.TFrame')
        keys.grid(row=1, column=0, sticky='w', pady=(12, 0))
        self.step_btn = ttk.Button(keys, text='单步', style='Action.TButton', width=14,
                                   command=self._do_step, state='disabled')
        self.step_btn.pack(side='left')
        self.continue_btn = ttk.Button(keys, text='连续', style='Action.TButton', width=14,
                                       command=self._do_continue, state='disabled')
        self.continue_btn.pack(side='left', padx=(12, 0))
        self.exit_btn = ttk.Button(keys, text='退出', style='Action.TButton', width=14,
                                   command=self._do_exit, state='disabled')
        self.exit_btn.pack(side='left', padx=(12, 0))
        self._action_buttons = [self.step_btn, self.continue_btn, self.exit_btn]

        self.mode_hint_var = tk.StringVar(value='')
        ttk.Label(inner2, textvariable=self.mode_hint_var,
                  style='CardHint.TLabel').grid(row=2, column=0, sticky='w', pady=(10, 0))

        # ---- 日志卡
        card3, inner3 = self._card(tab)
        card3.grid(row=2, column=0, sticky='nsew', pady=(12, 0))
        inner3.columnconfigure(0, weight=1)
        inner3.rowconfigure(1, weight=1)
        log_head = ttk.Frame(inner3, style='Card.TFrame')
        log_head.grid(row=0, column=0, sticky='ew', pady=(0, 8))
        log_head.columnconfigure(0, weight=1)
        ttk.Label(log_head, text='运行日志', style='CardTitle.TLabel').grid(row=0, column=0, sticky='w')
        ttk.Button(log_head, text='清空', style='Secondary.TButton',
                   command=self.clear_log).grid(row=0, column=1, sticky='e')

        self.log = ScrolledText(inner3, height=18, wrap='word', state='disabled',
                                font=(MONO_FONT, 9), background='#0B1220',
                                foreground='#E2E8F0', insertbackground='#FFFFFF',
                                relief='flat', borderwidth=0, padx=10, pady=8)
        self.log.grid(row=1, column=0, sticky='nsew')
        self.log.tag_configure('warn', foreground='#FCA5A5')
        self.log.tag_configure('notice', foreground='#FDBA74')
        self.log.tag_configure('info', foreground='#93C5FD')
        self.log.tag_configure('muted', foreground='#94A3B8')
        self.log.tag_configure('success', foreground='#86EFAC')

        self._append('[gui] 就绪。点「开始监听」启动引擎；引擎的输出会实时显示在这里。\n', 'muted')

    def _build_settings_tab(self):
        tab = self.settings_tab
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(0, weight=1)

        # 设置页用可滚动容器，避免小窗口下底部按钮被挤出界面。
        canvas = tk.Canvas(tab, bg=BG, highlightthickness=0)
        vbar = ttk.Scrollbar(tab, orient='vertical', command=canvas.yview)
        body = ttk.Frame(canvas, style='Root.TFrame')
        body.columnconfigure(0, weight=1)
        body.bind('<Configure>', lambda e: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas_window = canvas.create_window((0, 0), window=body, anchor='nw')
        canvas.configure(yscrollcommand=vbar.set)
        canvas.bind('<Configure>', lambda e: canvas.itemconfigure(canvas_window, width=e.width))
        canvas.grid(row=0, column=0, sticky='nsew')
        vbar.grid(row=0, column=1, sticky='ns')

        # ---- 棋盘区域
        card, inner = self._card(body)
        card.grid(row=0, column=0, sticky='ew', pady=(0, 12))
        ttk.Label(inner, text='棋盘区域（BG_REGION）', style='CardTitle.TLabel').grid(
            row=0, column=0, columnspan=8, sticky='w', pady=(0, 10))
        for i, (name, key) in enumerate((('左上角 x', 'x'), ('左上角 y', 'y'), ('宽度', 'w'), ('高度', 'h'))):
            ttk.Label(inner, text=name, style='Card.TLabel').grid(
                row=1, column=i * 2, sticky='w', padx=(0 if i == 0 else 14, 6))
            var = tk.StringVar()
            setattr(self, 'var_region_' + key, var)
            ttk.Entry(inner, textvariable=var, width=9).grid(row=1, column=i * 2 + 1, sticky='w')
        ttk.Label(inner, text='单位：屏幕物理像素。区域要贴着第一格的左上角，不要把窗口边框算进去。',
                  style='CardHint.TLabel').grid(row=2, column=0, columnspan=8, sticky='w', pady=(8, 0))

        # ---- 行列与雷数
        card2, inner2 = self._card(body)
        card2.grid(row=1, column=0, sticky='ew', pady=(0, 12))
        inner2.columnconfigure(1, weight=1)
        ttk.Label(inner2, text='棋盘与雷数', style='CardTitle.TLabel').grid(
            row=0, column=0, columnspan=3, sticky='w', pady=(0, 10))
        self.var_rows = tk.StringVar()
        self.var_cols = tk.StringVar()
        self.var_mines = tk.StringVar()
        for r, (label, var, top, hint) in enumerate((
            ('行数 ROWS', self.var_rows, 500, ''),
            ('列数 COLS', self.var_cols, 500, ''),
            ('整盘雷数 TOTAL_MINES', self.var_mines, 9999, '填 0 = 自动读网页左上角的剩余雷数'),
        ), start=1):
            ttk.Label(inner2, text=label, style='Card.TLabel').grid(
                row=r, column=0, sticky='w', pady=5)
            ttk.Spinbox(inner2, from_=1 if r < 3 else 0, to=top,
                        textvariable=var, width=9).grid(row=r, column=1, sticky='w', pady=5)
            if hint:
                ttk.Label(inner2, text=hint, style='CardHint.TLabel').grid(
                    row=r, column=2, sticky='w', padx=(12, 0))

        # ---- 复核选项
        card3, inner3 = self._card(body)
        card3.grid(row=2, column=0, sticky='ew', pady=(0, 12))
        ttk.Label(inner3, text='点击前复核', style='CardTitle.TLabel').grid(
            row=0, column=0, sticky='w', pady=(0, 8))
        self.var_color = tk.BooleanVar(value=True)
        self.var_prob = tk.BooleanVar(value=True)
        _make_checkbutton(inner3, '颜色复核：点击前用笔画颜色复核 CNN（推荐开启）',
                          self.var_color).grid(row=1, column=0, sticky='w', pady=3)
        _make_checkbutton(inner3, '概率复核：点击前用局部枚举确认不是雷（推荐开启）',
                          self.var_prob).grid(row=2, column=0, sticky='w', pady=3)

        # ---- 操作按钮
        card4, inner4 = self._card(body)
        card4.grid(row=3, column=0, sticky='ew')
        btns = ttk.Frame(inner4, style='Card.TFrame')
        btns.grid(row=0, column=0, sticky='w')
        ttk.Button(btns, text='保存设置', style='Primary.TButton',
                   command=self.save_settings).pack(side='left')
        ttk.Button(btns, text='重新标定…', style='Secondary.TButton',
                   command=self.run_calibrate).pack(side='left', padx=(8, 0))
        ttk.Button(btns, text='打开配置文件夹', style='Secondary.TButton',
                   command=lambda: self._open_path(app_dir())).pack(side='left', padx=(8, 0))
        ttk.Label(inner4, text='设置保存在程序目录的 config.json（源码运行时是仓库根目录），'
                               '优先级高于代码里的默认值；改完保存后，重新点「开始监听」生效。',
                  style='CardHint.TLabel', wraplength=820, justify='left').grid(
            row=1, column=0, sticky='w', pady=(10, 0))
        self.config_path_var = tk.StringVar()
        ttk.Label(inner4, textvariable=self.config_path_var,
                  style='CardHint.TLabel').grid(row=2, column=0, sticky='w', pady=(4, 0))

    def _build_help_tab(self):
        tab = self.help_tab
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(0, weight=1)
        canvas = tk.Canvas(tab, bg=BG, highlightthickness=0)
        vbar = ttk.Scrollbar(tab, orient='vertical', command=canvas.yview)
        body = ttk.Frame(canvas, style='Root.TFrame')
        body.columnconfigure(0, weight=1)
        body.bind('<Configure>', lambda e: canvas.configure(scrollregion=canvas.bbox('all')))
        win = canvas.create_window((0, 0), window=body, anchor='nw')
        canvas.configure(yscrollcommand=vbar.set)
        canvas.bind('<Configure>', lambda e: canvas.itemconfigure(win, width=e.width))
        canvas.grid(row=0, column=0, sticky='nsew')
        vbar.grid(row=0, column=1, sticky='ns')

        card, inner = self._card(body)
        card.grid(row=0, column=0, sticky='ew', pady=(0, 12))
        ttk.Label(inner, text='快速上手', style='CardTitle.TLabel').grid(row=0, column=0, sticky='w')
        steps = (
            '1. 在「设置」里确认棋盘区域与行列数，或点「重新标定…」按提示点两下屏幕。',
            '2. 点「开始监听」，等右上角状态变成「监听中」（首次加载模型需要几秒）。',
            '3. 点一下扫雷游戏窗口让它在前台，再点「单步」或「连续」。',
            '4. 需要自动标雷时：先勾选网页里的「自动标雷」，再勾选本页的「自动标雷」。',
        )
        ttk.Label(inner, text='\n'.join(steps), style='Card.TLabel',
                  wraplength=820, justify='left').grid(row=1, column=0, sticky='w', pady=(8, 0))

        card2, inner2 = self._card(body)
        card2.grid(row=1, column=0, sticky='ew', pady=(0, 12))
        ttk.Label(inner2, text='按钮 / 快捷键对照', style='CardTitle.TLabel').grid(
            row=0, column=0, columnspan=2, sticky='w', pady=(0, 8))
        rows = (
            ('单步（普通 / 自动标雷）', 'A / X —— 截图并推理一次；自动标雷模式只左键点安全格'),
            ('连续（普通 / 自动标雷）', 'B / Z —— 连续执行直到推理不出可点的格子或正常停手'),
            ('退出', 'Q —— 结束引擎监听并关闭引擎进程'),
            ('C / S / R', '显示切图结果 / 显示识别结果 / 保存截图到样本文件夹'),
        )
        for r, (key, desc) in enumerate(rows, start=1):
            tk.Label(inner2, text=key, bg=CARD, fg=ACCENT, font=(FONT, 10, 'bold')).grid(
                row=r, column=0, sticky='nw', padx=(0, 18), pady=4)
            ttk.Label(inner2, text=desc, style='Card.TLabel', wraplength=650,
                      justify='left').grid(row=r, column=1, sticky='w', pady=4)

        card3, inner3 = self._card(body)
        card3.grid(row=2, column=0, sticky='ew')
        ttk.Label(inner3, text='安全说明', style='CardTitle.TLabel').grid(row=0, column=0, sticky='w')
        notes = (
            '程序不会赌：推理 + 局部枚举都证不出安全格时会停下，并在 screenshots/ 里标出最安全的三格供参考。',
            '点击前有两道复核：颜色笔画复核与概率复核；任何一道不通过，本轮一格都不点。',
            '遇到复核矛盾时，本轮不点击，程序会按原命令和原自动标雷模式自动重试；'
            '连续 3 次都是矛盾才退出引擎（退出码 2，界面会提示），避免瞬时遮挡造成误中断。',
            '正常死局、抓屏门禁拦截、局面过大无法复核等情况仍会正常停手，不自动退出引擎。',
            '本局获胜（棋盘上没有未翻开的格子）时会打印 [win] 并以退出码 0 退出引擎，不再误报死局。',
            '引擎输出实时显示在「运行」页；每次的截图证据保存在 screenshots/ 目录。',
        )
        ttk.Label(inner3, text='\n'.join('• ' + n for n in notes), style='Card.TLabel',
                  wraplength=820, justify='left').grid(row=1, column=0, sticky='w', pady=(8, 0))

    # ------------------------------------------------------------ 设置
    def _current_values(self):
        """重新加载 config（含 config.json 覆盖），返回当前生效值。"""
        importlib.reload(config_module)
        return {
            'BG_REGION': tuple(config_module.BG_REGION),
            'ROWS': config_module.ROWS,
            'COLS': config_module.COLS,
            'TOTAL_MINES': config_module.TOTAL_MINES,
            'VERIFY_BY_COLOR': config_module.VERIFY_BY_COLOR,
            'VERIFY_BY_PROB': config_module.VERIFY_BY_PROB,
        }

    def _refresh_form(self):
        try:
            values = self._current_values()
        except Exception:
            return
        x, y, w, h = values['BG_REGION']
        self.var_region_x.set(str(x))
        self.var_region_y.set(str(y))
        self.var_region_w.set(str(w))
        self.var_region_h.set(str(h))
        self.var_rows.set(str(values['ROWS']))
        self.var_cols.set(str(values['COLS']))
        self.var_mines.set(str(values['TOTAL_MINES']))
        self.var_color.set(bool(values['VERIFY_BY_COLOR']))
        self.var_prob.set(bool(values['VERIFY_BY_PROB']))
        self.config_path_var.set('配置文件：%s' % settings_store.config_path())
        self.config_summary_var.set(
            '当前配置：%d × %d 格 · 区域 (%d, %d) %d × %d · 雷数 %s'
            % (values['ROWS'], values['COLS'], x, y, w, h,
               values['TOTAL_MINES'] if values['TOTAL_MINES'] else '自动读取'))

    def _form_values(self):
        try:
            region = (int(self.var_region_x.get()), int(self.var_region_y.get()),
                      int(self.var_region_w.get()), int(self.var_region_h.get()))
            rows = int(self.var_rows.get())
            cols = int(self.var_cols.get())
            mines = int(self.var_mines.get())
        except ValueError:
            raise ValueError('请填写整数：x / y / 宽 / 高 / 行 / 列 / 雷数')
        return {
            'BG_REGION': region, 'ROWS': rows, 'COLS': cols, 'TOTAL_MINES': mines,
            'VERIFY_BY_COLOR': bool(self.var_color.get()),
            'VERIFY_BY_PROB': bool(self.var_prob.get()),
        }

    def save_settings(self):
        try:
            values = self._form_values()
            path = settings_store.save(values)
        except ValueError as exc:
            messagebox.showerror('设置不合法', str(exc), parent=self.root)
            return False
        self._append('[gui] 设置已保存：%s（%s）\n' % (path, settings_store.describe(values)), 'info')
        self._refresh_form()
        if self.engine and self.engine.poll() is None:
            self._append('[gui] 引擎正在运行，点「停止」再「开始监听」后新设置才会生效。\n', 'notice')
        return True

    # ------------------------------------------------------------ 引擎
    def _set_operation_enabled(self, enabled):
        state = 'normal' if enabled else 'disabled'
        for btn in self._action_buttons:
            try:
                btn.configure(state=state)
            except Exception:
                pass

    def start_engine(self):
        if self.engine and self.engine.poll() is None:
            return
        if not self.save_settings():
            return
        try:
            self.engine = _popopen(engine_command())
        except Exception as exc:
            messagebox.showerror('启动失败', '无法启动引擎：%s' % exc, parent=self.root)
            return
        self._set_operation_enabled(False)
        self.set_status('引擎启动中（加载模型约需几秒）…', 'running')
        self.start_btn.configure(state='disabled')
        self.stop_btn.configure(state='normal')
        self._append('[gui] 已启动引擎进程 #%d\n' % self.engine.pid, 'info')
        self.reader = threading.Thread(target=self._read_engine, args=(self.engine,), daemon=True)
        self.reader.start()

    def _read_engine(self, proc):
        try:
            for line in proc.stdout:
                self.log_queue.put(('line', line))
        except Exception as exc:
            self.log_queue.put(('line', '[gui] 读取引擎输出失败：%s\n' % exc))
        code = proc.wait()
        self.log_queue.put(('exit', code))

    def stop_engine(self):
        if not self.engine or self.engine.poll() is not None:
            return
        self._append('[gui] 正在停止引擎…\n', 'muted')
        self.send_key('q')
        threading.Thread(target=self._wait_or_kill, daemon=True).start()

    def _wait_or_kill(self):
        proc = self.engine
        if proc is None:
            return
        for _ in range(30):
            if proc.poll() is not None:
                return
            time.sleep(0.1)
        try:
            proc.terminate()
        except Exception:
            pass
        for _ in range(20):
            if proc.poll() is not None:
                return
            time.sleep(0.1)
        try:
            proc.kill()
        except Exception:
            pass

    def send_key(self, key):
        if not self.engine or self.engine.poll() is not None:
            self._append('[gui] 引擎还没启动，先点「开始监听」。\n', 'notice')
            return
        if key != 'q':
            title, ok = activate_game_window()
            if title and not ok:
                self._append('[gui] 找到「%s」但没能切到前台，请自己点一下游戏窗口再按。\n' % title, 'notice')
            time.sleep(0.12)
        try:
            from pynput.keyboard import Controller
            kb = Controller()
            kb.press(key)
            kb.release(key)
        except Exception as exc:
            self._append('[gui] 发送按键 %s 失败：%s\n' % (key, exc), 'warn')

    # ---- 运行页操作按钮（与命令行按键完全同一套语义）
    def _do_step(self):
        self.send_key('x' if self.var_auto_flag.get() else 'a')

    def _do_continue(self):
        self.send_key('z' if self.var_auto_flag.get() else 'b')

    def _do_exit(self):
        self.stop_engine()

    def _on_auto_flag_change(self):
        if self.var_auto_flag.get():
            self.mode_hint_var.set('当前模式：自动标雷 · 单步发送 X / 连续发送 Z（只左键点安全格，旗帜交给游戏插）')
        else:
            self.mode_hint_var.set('当前模式：普通 · 单步发送 A / 连续发送 B（由程序右键插旗）')

    def clear_log(self):
        self.log.configure(state='normal')
        self.log.delete('1.0', 'end')
        self.log.configure(state='disabled')

    # ------------------------------------------------------------ 标定
    def run_calibrate(self):
        if self.engine and self.engine.poll() is None:
            if not messagebox.askyesno('先停止引擎', '标定需要独占屏幕截图，先停止正在运行的引擎？', parent=self.root):
                return
            self.stop_engine()
            time.sleep(0.4)
        try:
            proc = _popopen(calibrate_command())
        except Exception as exc:
            messagebox.showerror('启动标定失败', str(exc), parent=self.root)
            return
        self._append('[gui] 已打开标定工具，按弹出的窗口提示操作。\n', 'info')

        def wait():
            code = proc.wait()
            self.log_queue.put(('line', '[gui] 标定工具已退出（退出码 %d），正在刷新设置…\n' % code))
            self.root.after(0, self._refresh_form)
        threading.Thread(target=wait, daemon=True).start()

    # ------------------------------------------------------------ 日志/状态
    def _poll_log(self):
        try:
            while True:
                kind, payload = self.log_queue.get_nowait()
                if kind == 'line':
                    self._append(payload)
                elif kind == 'exit':
                    self._on_engine_exit(payload)
        except queue.Empty:
            pass
        if not self._closing:
            self.root.after(100, self._poll_log)

    def _on_engine_exit(self, code):
        self.engine = None
        self.start_btn.configure(state='normal')
        self.stop_btn.configure(state='disabled')
        self._set_operation_enabled(False)
        if code == 0:
            self.set_status('已停止', 'idle')
            self._append('[gui] 引擎已退出。\n', 'muted')
        elif code == 2:
            self.set_status('连续矛盾，引擎已退出', 'error')
            self._append('[gui] 连续 3 次复核矛盾，引擎已按保护逻辑退出；请检查棋盘、窗口遮挡和标定后重新开始监听。\n', 'warn')
        else:
            self.set_status('引擎异常退出（%s）' % code, 'error')
            self._append('[gui] 引擎异常退出，退出码 %s；请查看上面的日志。\n' % code, 'warn')

    def set_status(self, text, state='idle'):
        colors = {'running': SUCCESS, 'idle': '#475569', 'error': DANGER, 'starting': WARNING}
        color = colors.get(state, '#475569')
        self.status_var.set('● ' + text)
        try:
            self.status_label.configure(bg=color, fg='#F8FAFC')
        except Exception:
            pass

    def _append(self, text, tag=None):
        self.log.configure(state='normal')
        if tag is None:
            if any(k in text for k in ('[verify]', '[gate]', '[boom]', '[contra]', '[deadlock]', '[stuck]', 'Traceback')):
                tag = 'warn'
            elif any(k in text for k in ('[retry]', '[window]')):
                tag = 'notice'
            elif any(k in text for k in ('[counter]', '[solver]', '[model]', '[engine]')):
                tag = 'info'
            elif '[done]' in text:
                tag = 'muted'
        self.log.insert('end', text, tag or ())
        self.log.see('end')
        self.log.configure(state='disabled')
        # 引擎加载完模型、打印按键说明就意味着监听已生效，状态别一直停在「启动中」
        if '开始监听' in text and self.engine and self.engine.poll() is None:
            self.set_status('监听中', 'running')
            self._set_operation_enabled(True)

    def _open_path(self, path):
        try:
            os.startfile(path)  # Windows
        except Exception:
            try:
                import subprocess as sp
                sp.Popen(['explorer', path])
            except Exception:
                pass

    # ------------------------------------------------------------ 关闭
    def on_close(self):
        if self.engine and self.engine.poll() is None:
            if not messagebox.askyesno('退出', '引擎还在运行，确定停止并退出？', parent=self.root):
                return
            self.stop_engine()
            time.sleep(0.3)
        self._closing = True
        self.root.destroy()


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    root = tk.Tk()
    app = App(root)
    if '--selftest' in argv:
        def snap_and_quit():
            root.update_idletasks()
            root.update()
            try:
                import ctypes
                from PIL import Image
                from .counter import grab_window
                hwnd = root.winfo_id()
                parent = ctypes.windll.user32.GetParent(hwnd)
                if parent:
                    hwnd = parent
                folder = os.path.join(app_dir(), 'screenshots')
                os.makedirs(folder, exist_ok=True)
                for idx, name in enumerate(('run', 'settings', 'help')):
                    app.notebook.select(idx)
                    root.update_idletasks()
                    root.update()
                    time.sleep(0.15)
                    arr = grab_window(hwnd)
                    if arr is None:
                        print('[gui] 自检截图失败：PrintWindow 返回空')
                        continue
                    path = os.path.join(folder, 'gui_preview_%s.png' % name)
                    Image.fromarray(arr).save(path)
                    print('[gui] 自检截图：%s' % path)
            except Exception as exc:
                print('[gui] 自检截图失败：%s' % exc)
            root.destroy()
        root.after(800, snap_and_quit)
    root.mainloop()


if __name__ == '__main__':
    main()
