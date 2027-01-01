# Minesweeper Copilot · 3.1.0

<img src="minesweeper_copilot/mine.svg" width="96" alt="爆炸地雷图标">

新版图标覆盖主界面、窗口、系统托盘与 Windows 可执行文件，提供 16–256 px 共 11 种尺寸。

**自动标雷**：修复旗帜增多后正常棋盘被误拦截的问题。模型判断为旗帜且红旗、深色旗杆、凸边与覆盖率均符合时，不计入画面异常。异常比例上限仍为 3%，回放中记录异常格数。

**批量操作**：同帧相同图样只识别一次。点击前核对整盘，随后局部复核目标格；连锁展开的安全格自动跳过。目标变化无法确认时，不点击该格，也不再执行本轮剩余指令。自动模式会重新截图、识别并求解后继续；「执行一轮」到此结束。若盘面未更新，仍会阻止重复点击。网页自动标雷模式只发左键。

**单显示器**：保持扫雷网页为浏览器当前标签。开始时助手自动让出屏幕，托盘静默运行，不弹 Windows 通知；按 Esc 可停止。

面向 [扫雷游戏网页版](https://www.minesweeper.cn/) 经典灰色棋盘的 Windows 助手。可只分析，也可逐轮或连续执行。**默认不猜。开启「无确定安全格时自动猜一格」可能踩雷。** 识别可能出错，局部证明也以现有旗帜正确为前提，请先核对标定和旗帜。

## 快速开始

Windows 10/11，推荐 Python 3.12。将游戏放在主显示器，保持完整可见，打开目标标签页，不要最小化。

```powershell
conda create -n minesweeper-copilot python=3.12 -y
conda activate minesweeper-copilot
python -m pip install -r requirements.txt
python -m minesweeper_copilot
```

1. 打开「自动定位」，核对网格和每个格子的内缘，再保存。它只寻找有完整边框、唯一、格距规则的经典棋盘。若自动定位失败，点「手动标定」，在静态截图上拖选棋盘，松开后核对行列。首次使用、移动窗口或改变缩放后都应重新标定。
2. 手动打开第一格。点「仅分析」核对数字、旗帜、未翻开区域及冲突。它会尝试激活网页但不发送鼠标动作。棋盘支持滚轮缩放、拖动、双击复位；悬停可查看坐标、依据、模型置信度及估计中雷率。
3. 确认识别正确后，先点「执行一轮」。「自动标雷」默认勾选，助手只发左键。若网页未开启自动标雷，请取消勾选，让助手右键插旗。
4. 「开始自动扫雷」尝试将控制台收至不遮挡棋盘的迷你窗，没有合适位置时使用托盘或最小化。全局 **Esc** 取消当前任务；暂停后重新开始会重新截图与推理。切换窗口、遮挡、约束矛盾或无可用动作会阻止继续点击。
5. 需要猜测时在预览中查看推荐位置；点坐标只是放大定位。默认暂停，手动选格后重新开始。也可在「风险提示」勾选「无确定安全格时自动猜一格」（重启后关闭）。没有可执行的确定动作时只点推荐第 1 位；「执行一轮」随即结束，连续模式重新识别并优先执行确定动作，直至通关、踩雷或触发保护。无推荐时停下，不随机点。正在连续操作时，为减少延迟，有安全动作的轮次不计算全局热图；要看完整概率请选择「仅分析」。

设置存入程序目录的 `config.json`，可通过 `MINESWEEPER_CONFIG` 指定路径。`BG_REGION` 为主屏物理像素 `[x,y,w,h]`；`ROWS`、`COLS` 为行列；`TOTAL_MINES=0` 时优先读网页剩余雷数加已插旗数，读不到才估算。估算可能有偏差，**全局概率为零不等于局部证明**。关闭任意一项复核会禁用执行。

「保存本局回放」默认关闭，勾选后每轮在 `screenshots/replays/` 保存裁剪区域 PNG 和 JSON（识别矩阵、冲突、结论、概率及发送过的动作），仅保留最近 100 轮。「回放」只读，不重放鼠标操作。标定会另外保存最近一张网格预览。错误标定可能包含非棋盘内容，不要直接分享未检查的记录。

## 使用边界

- 仅接受已知浏览器进程及匹配的前台游戏标题；标题检查不等于验证网址。每次动作前检查窗口、主屏客户区与遮挡；首个动作前比对整盘，后续检查目标格。系统检查和点击不是原子操作，运行时不要干预棋盘。
- 11 类模型不含数字 7、8。皮肤、显示缩放、遮挡、错误标旗都可能导致误识别。未翻开格的置信度阈值为 0.70，其余为 0.90；前两类差值至少 0.25。分数不是经校准的实战准确率。
- 颜色校验覆盖纯插旗轮次。四步推理结果必须与所有局部可行解的必安全、必雷结论相容；局部求解超时或矛盾时不执行。冲突最多尝试三帧，棋盘未更新时禁止重复点击。
- `python -m minesweeper_copilot --engine` 为源码快捷键模式：游戏在前台时 A/B 单步或连续，X/Z 对应网页标雷模式，S 打印矩阵，C 查看棋盘，R 采样，Esc 中断，Q 退出。仅在需要时使用，全局字母键可能与其他操作冲突。GUI 不依赖模拟键盘。

## 代码结构

- `gui.py`、`dashboard.py`、`board_view.py`、`manual.py`：Qt 控制器、主面板/迷你窗、棋盘与标定。
- `worker.py`、`engine.py`：隔离进程、管道命令与取消事件、分析和执行。`autoplay.py` 是命令行适配器。
- `detector.py`、`vision.py`、`runtime.py`、`counter.py`：定位、识别与像素复核、模型后端、七段计数器。
- `inference.py`、`solver.py`：四步规则（一基坐标）与局部可行解、全局组合数加权概率（零基）。
- `windowing.py`、`replay.py`、`settings.py`：窗口保护、本地回放、设置校验与原子写入。

## 验证与打包

```powershell
python -m pip install pytest
python -m pytest -q tests
python -m minesweeper_copilot --selftest
```

自检只加载模型并渲染控制台，不启动快捷键和鼠标。无桌面环境可设置 `$env:QT_QPA_PLATFORM="offscreen"`，正常启动前移除此变量。测试包括固定两雷的 7,525 个 3×3 可见局面和多种异常输入；本机历史截图未纳入版本控制，缺失时跳过对应测试。

```powershell
python -m pip install -r packaging/requirements-release.txt
# 轻量版排除 TensorFlow/Keras；构建完整版时不要设置下一行。
$env:MINESWEEPER_LITE_BUILD="1"
python -m PyInstaller --distpath build/preview/dist --workpath build/preview/work packaging/MinesweeperCopilot.spec
```

复制整个 `MinesweeperCopilot` 文件夹，不要只复制 EXE。LiteRT 导出模型、清单、原始模型及类别表一并打包。`MINESWEEPER_RUNTIME=auto` 优先轻量后端；完整版和源码可回退 Keras，或指定 `lite` / `keras`。轻量包没有 Keras 运行库，模型失效时需重新导出并打包。

## 模型和训练

源码运行会校验类别映射；模型不匹配时拒绝加载。训练后运行 `python -m minesweeper_copilot.tools.export_runtime --write`，转换前后比较所有已解包样本的类别与概率。单独运行不加 `--write` 只测试转换。请同时更新 `.keras`、`.classes.json`、`.tflite` 和 `.tflite.json`。

## 训练样本为什么是压缩包

3000 多张 PNG 有 2 MB，但它们几乎全是同一种 39×39 的格子图，逐个入库既让克隆变慢，也让每次 `git status` 多出三千行。仓库里只存 `data/imgs.tar.gz`（1.7 MB，一个 git 对象）：

- **只跑识别、不重新训练**：什么都不用做，运行时使用 `models/` 中的文件，不需要样本包。
- **要重新训练**：`tools/train` 发现没有 `data/imgs/` 会自动解包，不用手动操作；也可以显式跑 `python -m minesweeper_copilot.tools.pack_samples --extract`。

自己往 `data/imgs/` 里补了新样本后，用 `python -m minesweeper_copilot.tools.pack_samples` 重新打包并提交 `data/imgs.tar.gz`，否则改动的样本不会进仓库（`data/imgs/` 已在 `.gitignore` 里）。

用 tar.gz 而不是 zip，是因为 PNG 本身已经压过，再 zip 反而变大（实测 deflate zip 2407311 字节 > 原始 2054094 字节）；tar.gz 把三千多个文件之间重复的头部一起压掉，得到 1783781 字节。脚本把时间戳和所有者统一置零，同一批图重复打包得到的文件逐字节相同，不会产生假改动。

## 训练自己的模型

```powershell
python -m minesweeper_copilot.tools.train                              # 用 data/imgs 训练（默认）
python -m minesweeper_copilot.tools.train --epochs 20 --per-class 300 # 每类增强到 300 张
python -m minesweeper_copilot.tools.train --no-augment                 # 不用增强，只训原始样本
```

默认会把每类用增强补到 500 张（随机平移 ±3px、缩放 0.88–1.12、亮度/对比度扰动、轻微高斯模糊），
验证集只取**未增强**的原始图片（每类 15%），所以打印出来的准确率仅供参考，不代表独立实战精度。
训练结束会输出混淆矩阵和逐类准确率，低于 95% 的类别会单独列出来——**先看这张表，再拿去实战**。

数据要求：`data/imgs/<类别>/*.png`，目录名必须是 `config.net_encoder` 的键。`data/imgs/` 不存在时训练脚本会自动从 `data/imgs.tar.gz` 解包：

| 目录名 | 含义 |
| --- | --- |
| `-2` | 未翻开的格子 |
| `-1` | 旗子 |
| `0`–`6` | 已翻开、周围八格里有 0–6 颗雷 |
| `9` | 翻开的地雷（灰底黑雷） |
| `10` | 踩中的那颗雷（红底黑雷，出现即表示本局结束） |

不含 `7` 和 `8`：它们要求周围八格里有七颗或八颗雷，出现概率约 1e-5 与 1e-10，实战几乎不可能遇到；`7` 还和普通地雷同为纯黑，按颜色无法区分。真遇到时会被识别成相邻的数字。

### 采集真实样本（推荐先做这一步）

数字格的颜色就是数字本身（3 红、4 靛蓝、5 暗红、6 青），所以采集脚本直接按颜色给格子打标签，**不经过模型预测**——不会出现「6 被认成 4，于是样本写进 4 的目录」这种把错误标签固化下来的情况。

采集是**独立脚本**，主程序不会自动调用它——想攒样本时自己在棋盘展开的情况下跑一次。

默认采全部能按颜色区分的类别。范围就是 `tools/collect.py` 顶部的这一行：

```python
COLLECT_CLASSES = tuple(PALETTE) + (BOOM_LABEL,)   # 1、2、3、4、5、6 加爆炸的红雷 10
```

仓库自带的样本已经够 1–4 用，但换一台机器、或者想从零重建整套数据集时，全量采集才够用。只想补某几类（比如稀有的 5、6）就把这一行改成子集：

```python
COLLECT_CLASSES = (5, 6, 10)
```

`7` 与普通地雷同为纯黑、排色分不开，不在调色板里，永远采不到；空块、未翻开、旗子、普通地雷这些形状类也不按颜色判断，继续用 `data/imgs/` 里的现成样本。

在棋盘展开的情况下运行：

```powershell
python -m minesweeper_copilot.tools.collect              # 抓当前屏幕
python -m minesweeper_copilot.tools.collect --sheet      # 顺带输出缩略图拼板，肉眼抽查十秒
python -m minesweeper_copilot.tools.collect --dry-run    # 只统计不存图
```

颜色判不准、太淡、被遮挡的格子会被直接丢弃（宁可少收，也不收错标签）。多打几局、每类攒到 100 张以上就值得重训。

样本文件名格式是 `<类别>_<四位序号>.png`（如 `6_0003.png`），新采集的图会接着目录里已有的最大编号往后排，不会覆盖旧文件。

采集会认错一部分（尤其 3 与 1、5 与 6、以及残格），这是正常的——名字里没有正确答案，颜色只是启发式。做法是：

1. 打开 `samples/auto/`，用资源管理器的**大图标视图**逐类过一遍，把放错的拖到正确目录；
2. 把筛好的图并入 `data/imgs/<类别>/`（同名类别直接拖进去即可）；
3. 跑 `python -m minesweeper_copilot.tools.renumber data/imgs/<类别>` 重新编号，让编号从 `_0001` 连续排下去（编号只求不重名，不代表任何含义）；
4. `python -m minesweeper_copilot.tools.train`。

重新编号是两阶段改名（先全部改成临时名再改成最终名），不会出现「A 改成 B 时把 B 覆盖掉」。加 `--dry-run` 只打印不改动。

`R` 键走的是另一条路：按**模型预测**存进 `dir/<类别>/`，属于伪标签，适合补 `-2`（未翻开）、`-1`（旗子）、`0`（空块）、`9`（地雷）这些形状类；数字类请用采集脚本，否则错标的样本会让模型越训越差。

## 来源与致谢

棋盘推理的核心函数 `deal_board()`（基础规则、消旗、子集推理、交叉集推理四步）来自 [hyper-zlc/mine-sweeping](https://github.com/hyper-zlc/mine-sweeping)，原项目的这份实现是本仓库的起点。

除此之外的代码均为本仓库重写或新增：识别链路的模型结构与训练流程、点击前的颜色复核与概率复核、概率求解器、标定与样本采集工具、红雷识别与自动标雷模式等。`deal_board()` 本身一行未改，位置见 `minesweeper_copilot/inference.py` 中的 `def deal_board`。

## License

MIT，见 [LICENSE](LICENSE)。

本仓库的版权声明保留原作者 hyper-zlc（2020），并追加当前维护者（2026），两者共同构成 MIT 要求的版权行。
