"""Offline detector tests. No display, screenshots or pyautogui required."""

from pathlib import Path
import unittest

from PIL import Image, ImageDraw

from minesweeper_copilot.detector import detect


def render(rows, cols, pitch, revealed=False):
    x, y = 41, 63
    w, h = round(cols * pitch), round(rows * pitch)
    image = Image.new("RGB", (w + 94, h + 107), "#cccccc")
    pen = ImageDraw.Draw(image)
    pen.rectangle((x - 3, y - 3, x + w + 2, y + h + 2), fill="#808080")
    pen.rectangle((x + w, y, x + w + 2, y + h + 2), fill="white")
    pen.rectangle((x, y + h, x + w, y + h + 2), fill="white")
    for r in range(rows):
        for c in range(cols):
            x1, y1 = x + round(c * pitch), y + round(r * pitch)
            x2, y2 = x + round((c + 1) * pitch) - 1, y + round((r + 1) * pitch) - 1
            if revealed and (r + c) % 3:
                pen.rectangle((x1, y1, x2, y2), fill="#c0c0c0", outline="#808080")
                continue
            t = max(1, round(pitch / 8))
            pen.rectangle((x1, y1, x2, y2), fill="#808080")
            pen.rectangle((x1, y1, x2 - t, y2 - t), fill="white")
            pen.rectangle((x1 + t, y1 + t, x2 - t, y2 - t), fill="#c0c0c0")
    return image, {"BG_REGION": [x, y, w, h], "ROWS": rows, "COLS": cols}


class DetectorTests(unittest.TestCase):
    def test_multiple_scales_and_states(self):
        for r, c, pitch in [(9, 9, 12), (16, 30, 23.5), (30, 64, 39.0625), (8, 16, 64)]:
            for mixed in (False, True):
                with self.subTest(size=(r, c, pitch), mixed=mixed):
                    image, patch = render(r, c, pitch, mixed)
                    self.assertEqual(detect(image), patch)

    def test_missing_frame_or_obstruction(self):
        image, _ = render(16, 30, 24)
        covered = image.copy()
        ImageDraw.Draw(covered).rectangle((200, 200, 350, 280), fill="white")
        flat = image.copy()
        ImageDraw.Draw(flat).rectangle((41, 63, 760, 446), fill="#c0c0c0")
        for invalid in (None, Image.new("L", (500, 400)), covered, flat,
                        image.crop((0, 0, 600, 400)), image.crop((42, 63, 770, 460))):
            with self.assertRaises(ValueError):
                detect(invalid)

    def test_ambiguous(self):
        image, _ = render(9, 9, 20)
        pair = Image.new("RGB", (image.width * 2, image.height))
        pair.paste(image)
        pair.paste(image, (image.width, 0))
        with self.assertRaisesRegex(ValueError, "多个"):
            detect(pair)

    def test_local_history_when_available(self):
        folder = Path(__file__).resolve().parents[1] / "screenshots"
        if not (folder / "_counter_window.png").exists():
            self.skipTest("local calibration fixtures not tracked")
        for name, origin in [("_counter_window", [29, 196]), ("_now_full", [20, 187]),
                             ("_fresh_edge", None), ("_fresh_full", None)]:
            path = folder / (name + ".png")
            if not path.exists():
                continue
            with self.subTest(name=name), Image.open(path) as image:
                if origin is None:
                    with self.assertRaises(ValueError):
                        detect(image)
                else:
                    self.assertEqual(detect(image), {"BG_REGION": origin + [2500, 1172],
                                                     "ROWS": 30, "COLS": 64})
