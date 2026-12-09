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


class App:
    def __init__(self, root):
        self.root = root
        self.engine = None
        self.reader = None
        self.log_queue = queue.Queue()
        self._closing = False

        root.title('%s %s' % (APP_TITLE, __version__))
        root.geometry('900x760')
        root.minsize(680, 600)
        try:
            root.iconname(APP_TITLE)
        except Exception:
            pass

        self._build_ui()
        self._refresh_form()
        self.root.after(100, self._poll_log)
        self.root.protocol('WM_DELETE_WINDOW', self.on_close)

    # ------------------------------------------------------------ 界面
    def _build_ui(self):
        outer = ttk.Frame(self.root, padding=12)
        outer.grid(row=0, column=0, sticky='nsew')
        self.root.rowconfigure(0, weight=1)
        self.root.columnconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=1)

        header = ttk.Frame(outer)
        header.grid(row=0, column=0, sticky='ew')
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text='Minesweeper Copilot',
                  font=('Microsoft YaHei UI', 16, 'bold')).grid(row=0, column=0, sticky='w')
        ttk.Label(header, text='扫雷助手 · 图形界面',
                  foreground='#666').grid(row=1, column=0, sticky='w', pady=(2, 0))
        self.status_var = tk.StringVar(value='● 未启动')
        self.status_label = ttk.Label(header, textvariable=self.status_var,
                                      font=('Microsoft YaHei UI', 10, 'bold'),
                                      foreground='#888')
        self.status_label.grid(row=0, column=1, rowspan=2, sticky='e')

        self.notebook = ttk.Notebook(outer)
        self.notebook.grid(row=2, column=0, sticky='nsew', pady=(10, 0))

        self.run_tab = ttk.Frame(self.notebook, padding=10)
        self.settings_tab = ttk.Frame(self.notebook, padding=10)
        self.help_tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(self.run_tab, text='运行')
        self.notebook.add(self.settings_tab, text='设置')
        self.notebook.add(self.help_tab, text='说明')

        self._build_run_tab()
        self._build_settings_tab()
        self._build_help_tab()

    def _build_run_tab(self):
        tab = self.run_tab
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(4, weight=1)

        bar = ttk.Frame(tab)
        bar.grid(row=0, column=0, sticky='ew')
        self.start_btn = ttk.Button(bar, text='▶ 开始监听', command=self.start_engine, width=14)
        self.start_btn.pack(side='left')
        self.stop_btn = ttk.Button(bar, text='■ 停止', command=self.stop_engine, width=10, state='disabled')
        self.stop_btn.pack(side='left', padx=(8, 0))
        ttk.Button(bar, text='重新标定…', command=self.run_calibrate, width=14).pack(side='right')

        ttk.Label(tab, text='启动后先点一下游戏窗口，再按下面任一按键（也可以直接在键盘上按，效果一样）：',
                  foreground='#555').grid(row=1, column=0, sticky='w', pady=(10, 4))

        keys = ttk.Frame(tab)
        keys.grid(row=2, column=0, sticky='ew')
        for text, key, tip in (
            ('A 单步', 'a', '截图推理一次'),
            ('B 连续', 'b', '一直走到推不动'),
            ('Z 自动标雷', 'z', '只点安全格，旗交给游戏'),
            ('Q 退出', 'q', '结束引擎进程'),
        ):
            b = ttk.Button(keys, text=text, width=14,
                           command=lambda k=key: self.send_key(k))
            b.pack(side='left', padx=(0, 8))
        ttk.Label(tab, text='快捷键与命令行版完全一致：A 单步 / B 连续 / Z 自动标雷 / Q 退出。',
                  foreground='#888').grid(row=3, column=0, sticky='w', pady=(8, 0))

        logbox = ttk.Frame(tab)
        logbox.grid(row=4, column=0, sticky='nsew', pady=(10, 0))
        logbox.columnconfigure(0, weight=1)
        logbox.rowconfigure(0, weight=1)
        self.log = ScrolledText(logbox, height=22, wrap='word', state='disabled',
                                font=('Consolas', 9), background='#fbfbfb',
                                relief='solid', borderwidth=1)
        self.log.grid(row=0, column=0, sticky='nsew')
        self.log.tag_configure('warn', foreground='#b42318')
        self.log.tag_configure('info', foreground='#175cd3')
        self.log.tag_configure('muted', foreground='#667085')

        self._append('[gui] 就绪。点「开始监听」启动引擎；引擎的输出会实时显示在这里。\n', 'muted')

    def _build_settings_tab(self):
        tab = self.settings_tab
        tab.columnconfigure(1, weight=1)

        def row(r, label, widget, hint=''):
            ttk.Label(tab, text=label).grid(row=r, column=0, sticky='w', pady=4)
            widget.grid(row=r, column=1, sticky='w', pady=4)
            if hint:
                ttk.Label(tab, text=hint, foreground='#888').grid(row=r, column=2, sticky='w', padx=(8, 0))

        box = ttk.LabelFrame(tab, text='棋盘区域 (BG_REGION)', padding=8)
        box.grid(row=0, column=0, columnspan=3, sticky='ew', pady=(0, 8))
        for i, (name, key) in enumerate((('x', 'x'), ('y', 'y'), ('宽', 'w'), ('高', 'h'))):
            ttk.Label(box, text=name).grid(row=0, column=i * 2, sticky='e', padx=(6, 2))
            var = tk.StringVar()
            setattr(self, 'var_region_' + key, var)
            ttk.Entry(box, textvariable=var, width=8).grid(row=0, column=i * 2 + 1, sticky='w')

        self.var_rows = tk.StringVar()
        self.var_cols = tk.StringVar()
        self.var_mines = tk.StringVar()
        row(1, '行数 ROWS', ttk.Spinbox(tab, from_=1, to=500, textvariable=self.var_rows, width=8))
        row(2, '列数 COLS', ttk.Spinbox(tab, from_=1, to=500, textvariable=self.var_cols, width=8))
        row(3, '整盘雷数 TOTAL_MINES',
            ttk.Spinbox(tab, from_=0, to=9999, textvariable=self.var_mines, width=8),
            '填 0 = 自动读网页左上角的剩余雷数')

        self.var_color = tk.BooleanVar(value=True)
        self.var_prob = tk.BooleanVar(value=True)
        row(4, '颜色复核', ttk.Checkbutton(tab, text='点击前用笔画颜色复核 CNN（推荐开）', variable=self.var_color))
        row(5, '概率复核', ttk.Checkbutton(tab, text='点击前用局部枚举确认不是雷（推荐开）', variable=self.var_prob))

        btns = ttk.Frame(tab)
        btns.grid(row=6, column=0, columnspan=3, sticky='w', pady=(14, 4))
        ttk.Button(btns, text='保存设置', command=self.save_settings).pack(side='left')
        ttk.Button(btns, text='重新标定…', command=self.run_calibrate).pack(side='left', padx=(8, 0))
        ttk.Button(btns, text='打开配置文件夹', command=lambda: self._open_path(app_dir())).pack(side='left', padx=(8, 0))

        ttk.Label(tab, text='设置保存在程序目录的 config.json（源码运行时就是仓库根目录），优先级高于代码里的默认值；'
                            '改完保存后，重新点「开始监听」生效。',
                  foreground='#888', wraplength=620, justify='left').grid(row=7, column=0, columnspan=3, sticky='w', pady=(8, 0))
        self.config_path_var = tk.StringVar()
        ttk.Label(tab, textvariable=self.config_path_var, foreground='#888').grid(
            row=8, column=0, columnspan=3, sticky='w', pady=(4, 0))

    def _build_help_tab(self):
        text = (
            '使用步骤\n'
            '1. 在「设置」里确认棋盘区域与行列数，或点「重新标定…」按提示点两下屏幕。\n'
            '2. 点「开始监听」，等状态变成「监听中」（首次加载模型需要几秒）。\n'
            '3. 点一下扫雷游戏窗口，让它在前台。\n'
            '4. 按 B 连续推理；卡住时按 A 单步，或看截图里的红/橙/蓝框自己猜一格。\n\n'
            '按键\n'
            'A：截图并推理一次\n'
            'B：连续推理直到推不动\n'
            'Z：自动标雷模式（需要游戏里已打开自动标雷）\n'
            'R：保存当前棋盘截图作为训练样本\n'
            'S：显示识别结果\n'
            'C：显示截图结果\n'
            'Q：退出引擎\n\n'
            '安全说明\n'
            '程序不会赌：四步推理 + 局部枚举都证不出安全格时会停下，并在 screenshots/ 里'
            '标出最安全的三格供你参考。点击前还有颜色复核与概率复核两道保险。\n\n'
            '日志\n'
            '引擎输出实时显示在「运行」页；每次的截图证据保存在 screenshots/ 目录。\n'
        )
        ttk.Label(self.help_tab, text=text, justify='left', wraplength=650).pack(anchor='w')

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
            self._append('[gui] 引擎正在运行，点「停止」再「开始监听」后新设置才会生效。\n', 'warn')
        return True

    # ------------------------------------------------------------ 引擎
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
            self._append('[gui] 引擎还没启动，先点「开始监听」。\n', 'warn')
            return
        if key != 'q':
            title, ok = activate_game_window()
            if title and not ok:
                self._append('[gui] 找到「%s」但没能切到前台，请自己点一下游戏窗口再按。\n' % title, 'warn')
            time.sleep(0.12)
        try:
            from pynput.keyboard import Controller
            kb = Controller()
            kb.press(key)
            kb.release(key)
        except Exception as exc:
            self._append('[gui] 发送按键 %s 失败：%s\n' % (key, exc), 'warn')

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
        if code == 0:
            self.set_status('已停止', 'idle')
            self._append('[gui] 引擎已退出。\n', 'muted')
        else:
            self.set_status('引擎异常退出（%s）' % code, 'error')
            self._append('[gui] 引擎异常退出，退出码 %s；请查看上面的日志。\n' % code, 'warn')

    def set_status(self, text, state='idle'):
        color = {'running': '#1a7f37', 'idle': '#667085', 'error': '#b42318'}.get(state, '#667085')
        self.status_var.set('● ' + text)
        try:
            self.status_label.configure(foreground=color)
        except Exception:
            pass

    def _append(self, text, tag=None):
        self.log.configure(state='normal')
        if tag is None:
            if any(k in text for k in ('[verify]', '[gate]', '[boom]', '[deadlock]', '[stuck]', 'Traceback')):
                tag = 'warn'
            elif any(k in text for k in ('[counter]', '[solver]', '[model]')):
                tag = 'info'
            elif '[done]' in text:
                tag = 'muted'
        self.log.insert('end', text, tag or ())
        self.log.see('end')
        self.log.configure(state='disabled')
        # 引擎加载完模型、打印按键说明就意味着监听已生效，状态别一直停在「启动中」
        if '开始监听' in text and self.engine and self.engine.poll() is None:
            self.set_status('监听中（按 A/B/Z 操作）', 'running')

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
