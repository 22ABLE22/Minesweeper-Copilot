"""Qt 控制台：只发送结构化命令，永不直接操作鼠标或键盘。"""
from PySide6.QtCore import QRect, QSettings, Qt, Signal, Slot
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QGridLayout, QHBoxLayout, QLabel, QMainWindow, QMenu, QPlainTextEdit,
    QPushButton, QSpinBox, QSystemTrayIcon, QVBoxLayout, QWidget,
)

from . import config, settings
from .board_view import BoardView


def _button(text, callback, role=""):
    b = QPushButton(text)
    b.setObjectName(role)
    b.clicked.connect(callback)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def _label(text, role=""):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setObjectName(role)
    return label


def _icon():
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#186556"))
    p.drawRoundedRect(0, 0, 64, 64, 16, 16)
    for i in range(4):
        p.setBrush(QColor("#f5c458" if i == 1 else "#f2f9f7"))
        p.drawRoundedRect(12 + 22 * (i % 2), 12 + 22 * (i // 2), 18, 18, 4, 4)
    p.end()
    return QIcon(pix)


def _style(dark):
    if dark:
        bg, panel, ink, dim, edge = "#161d24", "#202932", "#edf5fc", "#b2c2cc", "#40505d"
        accent, on, hint, warn = "#88e1c4", "#11342d", "#27423e", "#ffac95"
    else:
        bg, panel, ink, dim, edge = "#f2f5f6", "#ffffff", "#17242d", "#506371", "#d6dfe3"
        accent, on, hint, warn = "#146553", "#ffffff", "#e2f3ed", "#af331c"
    return f"""
        QWidget {{font: 14px "Microsoft YaHei UI"; color: {ink};}}
        QMainWindow, QDialog, QWidget#surface {{background: {bg};}}
        QWidget#panel, QMenu {{background: {panel}; border: 1px solid {edge}; border-radius: 10px;}}
        QLabel#heading {{font-size: 19px; font-weight: 700;}}
        QLabel#metric {{font-size: 22px; font-weight: 600;}}
        QLabel#section {{font-weight: 600;}}
        QLabel#muted, QWidget:disabled {{color: {dim}; font-size: 13px;}}
        QLabel#warning, QPushButton#stop {{color: {warn};}}
        QPushButton, QComboBox, QSpinBox, QPlainTextEdit {{background: {panel};
            border: 1px solid {edge}; border-radius: 6px; padding: 7px 11px;}}
        QPushButton:hover, QPushButton:checked, QMenu::item:selected {{background: {hint}; color: {accent};}}
        QPushButton#primary {{background: {accent}; color: {on}; font-weight: 600; padding: 11px;}}
        QPushButton:focus, QSpinBox:focus, QComboBox:focus {{border: 1px solid {accent};}}
        QPushButton#plain {{background: transparent; border: 0; color: {accent};}}
        QMenu::item {{padding: 8px 15px;}}
        QCheckBox {{spacing: 7px;}}
        QPlainTextEdit {{font: 13px Consolas, "Microsoft YaHei UI";}}
    """


def _panel(parent_layout):
    w = QWidget()
    w.setObjectName("panel")
    parent_layout.addWidget(w)
    box = QVBoxLayout(w)
    box.setContentsMargins(16, 16, 16, 16)
    box.setSpacing(11)
    return box


class SettingsDialog(QDialog):
    """自动标定的候选区域，仅在用户确认后写入磁盘。"""

    def __init__(self, parent, values, image=None):
        super().__init__(parent)
        if image:
            # 全屏浏览器可能阻止后台进程激活；只让确认框临时置顶。
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setWindowTitle("核对标定" if image else "棋盘设置")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 22, 22, 22)
        outer.setSpacing(14)
        outer.addWidget(_label("核对网格与棋盘边缘" if image else "棋盘与安全设置", "heading"))
        if image:
            preview = _label("")
            pix = QPixmap(str(image))
            if pix.isNull():
                raise ValueError("标定预览无法读取，请重试或手动标定。")
            preview.setPixmap(pix.scaled(680, 340, Qt.AspectRatioMode.KeepAspectRatio,
                                         Qt.TransformationMode.SmoothTransformation))
            outer.addWidget(preview)
        outer.addWidget(_label("位置和尺寸使用屏幕物理像素，不包含网页边框。", "muted"))
        form = QGridLayout()
        outer.addLayout(form)
        self.inputs = {}
        fields = [("左边距 X", -100000, 100000), ("上边距 Y", -100000, 100000),
                  ("宽度", 1, 100000), ("高度", 1, 100000), ("行数", 1, 500),
                  ("列数", 1, 500), ("地雷总数", 0, 250000)]
        data = [*values["BG_REGION"], values["ROWS"], values["COLS"], values["TOTAL_MINES"]]
        for i, ((label, low, high), number) in enumerate(zip(fields, data)):
            box = QSpinBox()
            box.setRange(low, high)
            box.setValue(number)
            if i == 6:
                box.setSpecialValueText("自动读取")
            self.inputs[i] = box
            form.addWidget(_label(label), i // 2, i % 2 * 2)
            form.addWidget(box, i // 2, i % 2 * 2 + 1)
        self.checks = {}
        for key, label in (("VERIFY_BY_COLOR", "颜色复核"), ("VERIFY_BY_PROB", "局部约束复核")):
            check = QCheckBox(label)
            check.setChecked(values[key])
            self.checks[key] = check
            outer.addWidget(check)
        outer.addWidget(_label("建议保留两项复核。关闭时控制台仅允许分析。", "muted"))
        self.warning = _label("", "warning")
        outer.addWidget(self.warning)
        buttons = QDialogButtonBox()
        buttons.addButton("取消", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.addButton("确认保存", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.save)
        outer.addWidget(buttons)

    def save(self):
        x, y, w, h, rows, cols, total = [box.value() for box in self.inputs.values()]
        if total >= rows * cols or rows * cols > 10000 or min(w/cols, h/rows) < 8 or abs(w/cols - h/rows) > 0.5:
            self.warning.setText("请检查雷数和格数（最多 10000 格），每格应为至少 8px 的正方形。")
            return
        if min(w / cols, h / rows) < 8 or abs(w / cols - h / rows) > 0.5 or rows * cols > 10000:
            self.warning.setText("请使用正方形格子（最小 8 像素），最多 10000 格。")
            return
        self.values = dict(BG_REGION=[x, y, w, h], ROWS=rows, COLS=cols, TOTAL_MINES=total)
        self.values.update({k: v.isChecked() for k, v in self.checks.items()})
        try:
            settings.save(self.values)
        except (OSError, ValueError) as exc:
            self.warning.setText(str(exc))
            return
        self.accept()


def _free_corner(available, size, board):
    """使用同一逻辑坐标系，保留边框及阴影的安全间距。"""
    for x in (available.right() - size.width() - 12, available.left() + 12):
        for y in (available.top() + 12, available.bottom() - size.height() - 12):
            rect = QRect(x, y, size.width(), size.height())
            if available.contains(rect) and not rect.adjusted(-12, -12, 12, 12).intersects(board):
                return rect.topLeft()
    return None


class Dashboard(QMainWindow):
    command = Signal(dict)

    def __init__(self, parent=None, preferences=None):
        super().__init__(parent)
        self.prefs = preferences if preferences is not None else QSettings("22ABLE22", "MinesweeperCopilot")
        self.setWindowTitle("Minesweeper Copilot   /   扫雷助手")
        self.setWindowIcon(_icon())
        self.resize(1060, 704)
        self.values = {k: getattr(config, k) for k in settings.MUTABLE_KEYS}
        self.values.update(settings.load())
        self.mini = QWidget(self, Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint)
        self.mini.setWindowTitle("扫雷助手")
        self.mini.setObjectName("surface")
        self.mini.setFixedWidth(310)
        self.tray = None
        self._build()
        self._build_mini()
        self._build_tray()
        self._theme(self.dark.isChecked())
        self._show_config()

    def _build(self):
        surface = QWidget()
        self.setCentralWidget(surface)
        layout = QVBoxLayout(surface)
        layout.setContentsMargins(22, 15, 22, 17)
        layout.setSpacing(14)
        header = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(self.windowIcon().pixmap(30, 30))
        header.addWidget(logo)
        header.addWidget(_label("  Minesweeper Copilot", "heading"))
        header.addStretch()
        header.addWidget(_button("回放", self._replay))
        header.addWidget(_button("设置", self._settings))
        self.dark = QCheckBox("深色")
        self.dark.setChecked(self.prefs.value("dark", False, type=bool))
        self.dark.toggled.connect(self._theme)
        header.addWidget(self.dark)
        header.addSpacing(8)
        header.addWidget(_button("迷你模式", self._compact))
        layout.addLayout(header)
        content = QHBoxLayout()
        content.setSpacing(14)
        layout.addLayout(content, 1)
        left = _panel(content)
        content.setStretch(0, 1)
        bar = QHBoxLayout()
        self.dimensions = _label("", "section")
        bar.addWidget(self.dimensions)
        bar.addStretch()
        self.heat = QCheckBox("概率热图")
        self.heat.setChecked(True)
        bar.addWidget(self.heat)
        self.board = BoardView()
        self.board.set_heatmap(True)
        self.heat.toggled.connect(self.board.set_heatmap)
        bar.addWidget(_button("适应窗口", self.board.reset_view, "plain"))
        left.addLayout(bar)
        left.addWidget(self.board, 1)
        self.timing = _label("先打开扫雷网页，再选择「自动定位」核对棋盘。", "muted")
        left.addWidget(self.timing)
        metrics = QGridLayout()
        self.stats = []
        for i, name in enumerate(("已翻开", "已插旗", "安全格", "确定雷", "冲突")):
            stat = _label("—", "metric")
            self.stats.append(stat)
            metrics.addWidget(stat, 0, i)
            metrics.addWidget(_label(name, "muted"), 1, i)
            metrics.setColumnStretch(i, 1)
        left.addLayout(metrics)
        right = _panel(content)
        right.parentWidget().setFixedWidth(266)
        right.addWidget(_label("操作", "section"))
        self.buttons = {}
        def action(code, text, role=""):
            b = _button(text, lambda: self._request(code), role)
            self.buttons[code] = b
            return b
        right.addWidget(action("run", "开始自动扫雷", "primary"))
        for pair in [(("analyze", "仅分析"), ("step", "执行一轮")),
                     (("pause", "暂停"), ("stop", "停止", "stop"))]:
            row = QHBoxLayout()
            for args in pair:
                row.addWidget(action(*args))
            right.addLayout(row)
        self.auto_flag = QCheckBox("由网页自动标雷")
        self.auto_flag.setToolTip("需同时开启网页的自动标雷；助手将不再右键插旗。")
        right.addWidget(self.auto_flag)
        self.record = QCheckBox("保存本局回放")
        self.record.setToolTip("开启后逐轮保存棋盘区域截图和分析结果到本机，重启后默认关闭。")
        right.addWidget(self.record)
        self.checks = _label("", "muted")
        right.addWidget(self.checks)
        right.addSpacing(6)
        right.addWidget(_label("标定", "section"))
        row = QHBoxLayout()
        row.addWidget(action("detect", "自动定位"))
        row.addWidget(action("calibrate", "手动标定"))
        right.addLayout(row)
        right.addSpacing(6)
        right.addWidget(_label("风险提示", "section"))
        self.advice = _label("需要猜测时只提示，不自动点击。", "muted")
        self.advice.setWordWrap(True)
        right.addWidget(self.advice)
        self.picks = []
        for _ in range(3):
            b = QPushButton()
            b.clicked.connect(lambda checked=False, btn=b: self.board.focus_cell(*btn.cell))
            b.hide()
            right.addWidget(b)
            self.picks.append(b)
        right.addStretch()
        footer = QHBoxLayout()
        self.status = _label("准备就绪  ·  仅分析不会移动鼠标。")
        self.status.setWordWrap(True)
        footer.addWidget(self.status, 1)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(600)
        self.log.setFixedHeight(108)
        self.log.hide()
        toggle = QPushButton("运行日志")
        toggle.setCheckable(True)
        toggle.toggled.connect(self.log.setVisible)
        footer.addWidget(toggle)
        layout.addLayout(footer)
        layout.addWidget(self.log)

    def _theme(self, dark):
        self.setStyleSheet(_style(dark))
        if self.sender() is self.dark:
            self.prefs.setValue("dark", dark)

    def _build_mini(self):
        box = QVBoxLayout(self.mini)
        box.setContentsMargins(15, 15, 15, 15)
        self.mini_status = _label("等待操作")
        self.mini_status.setWordWrap(True)
        self.mini_status.setMaximumHeight(65)
        box.addWidget(self.mini_status)
        self.mini_info = _label("暂无棋盘", "muted")
        box.addWidget(self.mini_info)
        row = QHBoxLayout()
        for name, code in (("运行", "run"), ("暂停", "pause"), ("停止", "stop")):
            row.addWidget(_button(name, lambda checked=False, action=code: self._request(action), code))
        box.addLayout(row)
        box.addWidget(_button("展开控制台", self._expand, "plain"))
        self.mini.installEventFilter(self)

    def eventFilter(self, obj, event):
        if obj is self.mini and event.type() == event.Type.Close:
            event.ignore()
            self._expand()
            return True
        return super().eventFilter(obj, event)

    def _build_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray.setToolTip("Minesweeper Copilot")
        menu = QMenu(self)
        menu.addAction("展开控制台", self._expand)
        menu.addAction("暂停", lambda: self._request("pause"))
        menu.addAction("停止", lambda: self._request("stop"))
        menu.addSeparator()
        menu.addAction("退出", self.close)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_clicked)
        self.tray.show()

    def _tray_clicked(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self._expand()

    def _compact(self):
        self.mini.adjustSize()
        # Windows 的屏幕原点以物理像素给出，宽高由 Qt 按所在屏幕的 DPI 缩放。
        x, y, w, h = self.values["BG_REGION"]
        for screen in QApplication.screens():
            left, top = screen.geometry().x(), screen.geometry().y()
            scale = screen.devicePixelRatio()
            rect = QRect(left + round((x - left) / scale), top + round((y - top) / scale),
                         round(w / scale), round(h / scale))
            pos = _free_corner(screen.availableGeometry(), self.mini.frameSize(), rect)
            if pos is not None:
                self.mini.move(pos)
                self.mini.show()
                self.hide()
                return
        self.mini.hide()
        if self.tray:
            self.hide()
            self.tray.setToolTip("扫雷助手 · 点击托盘图标展开控制台")
        else:
            self.showMinimized()

    def _expand(self):
        self.showNormal()
        self.mini.hide()
        self.raise_()
        self.activateWindow()

    def _show_config(self):
        self.dimensions.setText("棋盘   {ROWS} × {COLS}".format(**self.values))
        self.verified = self.values["VERIFY_BY_COLOR"] and self.values["VERIFY_BY_PROB"]
        self.checks.setText("已开启颜色与约束复核" if self.verified else "复核未全部开启，仅允许分析")
        for code in ("step", "run"):
            self.buttons[code].setEnabled(self.verified)

    def _settings(self, candidate=None, image=None):
        values = dict(self.values)
        if candidate:
            values.update(settings.normalize(candidate))
        dlg = SettingsDialog(self, values, image)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.values.update(dlg.values)
            self._show_config()
            self._notice("已保存设置。建议先仅分析一轮，核对棋盘。")
        dlg.deleteLater()

    def _request(self, action):
        if action in ("run", "step") and not self.verified:
            self._notice("请先在设置中开启两项复核。")
            return
        if action in ("run", "step", "analyze", "detect", "calibrate"):
            self.values.update(settings.load())
            self._show_config()
            if action in ("run", "step") and not self.verified:
                return
            if action != "run" and self.mini.isVisible():
                self.mini.hide()
                self.showMinimized()
        self.command.emit(dict(action=action, auto_flag=self.auto_flag.isChecked(),
                               record=self.record.isChecked(), config=dict(self.values)))


    def _notice(self, message, error=False):
        self.log.appendPlainText(message)
        self.status.setText(message[:140])
        self.status.setObjectName("warning" if error else "")
        self.status.style().polish(self.status)
        self.mini_status.setText(message[:48])
        if self.tray:
            self.tray.setToolTip(message[:110])

    @Slot(dict)
    def on_event(self, event):
        kind = event.get("type")
        message = event.get("message", "")
        if kind == "log":
            self.log.appendPlainText(message)
            return
        if message:
            self._notice(message, kind == "error")
        if kind == "detection":
            self._expand()
            try:
                if not event.get("image"):
                    raise ValueError("没有预览图，未应用自动标定。")
                self._settings(event["config"], event["image"])
            except (KeyError, TypeError, ValueError) as exc:
                self._notice(str(exc), True)
        elif kind == "frame":
            self._update_frame(event)

    def _update_frame(self, frame):
        cells = frame.get("board")
        if not cells or not cells[0]:
            return
        self.board.set_frame(frame)
        self.dimensions.setText(f"棋盘   {len(cells)} × {len(cells[0])}")
        opened = sum(0 <= v <= 8 for row in cells for v in row)
        flags = sum(row.count(-1) for row in cells)
        counts = [opened, flags] + [len(frame.get(key) or []) for key in ("safe", "mines", "conflicts")]
        for label, count in zip(self.stats, counts):
            label.setText(f"{count:,}")
        self.mini_info.setText(f"已翻开 {opened}   ·   插旗 {flags}   ·   安全 {counts[2]}")
        timing = (f"识别 {frame.get('recognition_ms', 0):.0f} ms    /    "
                  f"推理 {frame.get('inference_ms', 0):.0f} ms")
        confidence = frame.get("confidence")
        if confidence:
            timing += f"    /    最低置信度 {min(map(min, confidence)):.1%}"
        if frame.get("min_margin") is not None:
            timing += f"    /    最小差距 {frame['min_margin']:.1%}"
        self.timing.setWordWrap(True)
        self.timing.setText(timing)
        picks = frame.get("recommended") or []
        if frame.get("state") == "blocked":
            self.advice.setText("已停止，检查当前棋盘和设置后重新分析。")
            picks = []
        elif counts[4]:
            self.advice.setText("识别存在冲突，请检查标定。点击下方坐标定位冲突。")
            picks = frame["conflicts"]
        elif picks:
            self.advice.setText("下列为估计中雷概率。点击坐标仅定位，不会操作网页。")
        elif counts[2]:
            self.advice.setText("发现确定安全格，详见左侧棋盘。")
        else:
            self.advice.setText("暂时没有推荐位置。")
        probabilities = frame.get("probabilities")
        for i, b in enumerate(self.picks):
            b.setVisible(i < len(picks))
            if i < len(picks):
                r, c = b.cell = picks[i][:2]
                text = f"第 {r+1} 行   第 {c+1} 列"
                if not counts[4] and probabilities is not None and probabilities[r][c] is not None:
                    text += f"     {probabilities[r][c]:.1%}"
                b.setText(text)

    def _replay(self):
        from .replay import list_records, load_record
        try:
            records = list_records()
        except OSError as exc:
            self._notice(str(exc), True)
            return
        if not records:
            self._notice("还没有记录。请勾选「保存本局回放」后再运行分析。")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("棋盘回放 · 只读")
        dlg.resize(900, 560)
        box = QVBoxLayout(dlg)
        bar = QHBoxLayout()
        select = QComboBox()
        select.addItems([p.stem for p in records])
        bar.addWidget(select, 1)
        prev = _button("上一帧", lambda: select.setCurrentIndex(max(0, select.currentIndex() - 1)))
        nxt = _button("下一帧", lambda: select.setCurrentIndex(min(len(records)-1, select.currentIndex() + 1)))
        bar.addWidget(prev)
        bar.addWidget(nxt)
        box.addLayout(bar)
        view = BoardView()
        view.set_heatmap(True)
        box.addWidget(view, 1)
        note = _label("")
        note.setWordWrap(True)
        box.addWidget(note)

        def display(index):
            prev.setEnabled(index > 0)
            nxt.setEnabled(index < len(records) - 1)
            try:
                frame = load_record(records[index])
                view.set_frame(frame)
                view.reset_view()
                view.show()
                actions = frame.get("actions") or []
                trace = " · ".join(f"{'插旗' if kind == 'flag' else '翻开'} R{r+1} C{c+1}"
                                   for kind, r, c in actions[:8])
                note.setText(f"{frame.get('message', '只读回放')}  /  共 {len(actions)} 次操作\n{trace}")
            except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
                view.hide()
                note.setText(f"无法读取这条记录：{exc}")

        select.currentIndexChanged.connect(display)
        display(0)
        dlg.exec()
        dlg.deleteLater()

    def closeEvent(self, event):
        self._request("shutdown")
        if self.tray:
            self.tray.hide()
        self.mini.hide()
        super().closeEvent(event)
