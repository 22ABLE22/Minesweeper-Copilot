"""本地回放：只有调用方显式开启记录时才调用 save_record。
传入的 image 必须是裁好的棋盘，本模块不抓屏、不执行回放中的操作。
"""

import json
import os
import re
import tempfile
import time
from pathlib import Path
from uuid import uuid4

from PIL import Image

from .paths import app_dir

MAX_RECORDS = 100
_NAME = re.compile(r"round-[0-9]{20}-[0-9a-f]{12}[.]json")


def _directory() -> Path:
    return Path(app_dir()) / "screenshots" / "replays"


def _atomic_write(path, write):
    # Windows 需要在 replace 之前关闭临时文件。
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            write(stream)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _write_png(path, image):
    # 不保留原图 EXIF、文本等附加信息。
    rgb = image.convert("RGB")
    rgb.info.clear()
    _atomic_write(path, lambda f: rgb.save(f, format="PNG", compress_level=1))


def save_preview(image: Image.Image) -> Path:
    """仅保留最新一次标定的棋盘预览，独立于回放列表。"""
    path = _directory() / "calibration.png"
    _write_png(path, image)
    return path


def list_records() -> list[Path]:
    """按生成时间倒序返回已完整写入的 JSON，读取不会创建目录。"""
    return sorted((p for p in _directory().glob("round-*.json")
                   if _NAME.fullmatch(p.name) and not p.is_symlink() and p.is_file()),
                  reverse=True)


def _discard(path: Path):
    path.unlink(missing_ok=True)
    path.with_suffix(".png").unlink(missing_ok=True)


def clear_records() -> int:
    """仅删除本模块的回放及配图，不清除标定图、其他截图或配置。"""
    paths = list_records()
    for path in paths:
        _discard(path)
    return len(paths)


def save_record(frame: dict, image: Image.Image | None = None) -> Path:
    """写入一轮 JSON 数据。若提供配图，与 JSON 同名、后缀为 .png。"""
    if not isinstance(frame, dict):
        raise TypeError("回放必须为 JSON 对象")
    raw = json.dumps(frame, ensure_ascii=False, allow_nan=False,
                     separators=(",", ":")).encode("utf-8")
    path = _directory() / f"round-{time.time_ns():020d}-{uuid4().hex[:12]}.json"
    png = path.with_suffix(".png")
    if image is not None:
        _write_png(png, image)
    try:
        # 发布 JSON 作为本轮保存完成的标志。
        _atomic_write(path, lambda f: f.write(raw))
    except Exception:
        png.unlink(missing_ok=True)
        raise
    for old in list_records()[MAX_RECORDS:]:
        _discard(old)
    return path


def load_record(path: Path | str) -> dict:
    """读取本地回放。只返回 JSON 数据，不按照其中的路径或命令操作。"""
    path = Path(path)
    if (not _NAME.fullmatch(path.name) or path.is_symlink()
            or path.parent.resolve() != _directory().resolve()):
        raise ValueError("不是本地回放文件")
    frame = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(frame, dict):
        raise ValueError("回放必须为 JSON 对象")
    return frame
