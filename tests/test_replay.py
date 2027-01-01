"""回放测试仅使用临时目录和合成图，不抓取实际桌面。"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from minesweeper_copilot import replay


class ReplayTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(os.environ, MINESWEEPER_HOME=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.image = Image.new("RGB", (36, 12), "red")
        self.frame = dict(board=[[-1, 1, -2]], safe=[[0, 2]], mines=[],
                          conflicts=[], recommended=[[0, 2]], probabilities=None,
                          confidence=[[1, 1, 0.95]], actions=[[0, 2, "左键"]])

    def test_idle_and_roundtrip(self):
        self.assertEqual(replay.list_records(), [])
        self.assertEqual(list(self.home.iterdir()), [])
        self.image.info["comment"] = "not part of replay"
        first = replay.save_record(self.frame, self.image)
        self.assertEqual(replay.load_record(first), self.frame)
        with Image.open(first.with_suffix(".png")) as img:
            self.assertEqual(img.size, self.image.size)
            self.assertNotIn("comment", img.info)
        other = replay.save_record(self.frame)
        self.assertFalse(other.with_suffix(".png").exists())

    @patch.object(replay, "MAX_RECORDS", 2)
    def test_prune_and_clear_only_owned_files(self):
        preview = replay.save_preview(self.image)
        self.assertEqual(replay.save_preview(Image.new("RGB", (20, 20))), preview)
        with Image.open(preview) as img:
            self.assertEqual(img.size, (20, 20))
        unrelated = preview.parent / "round-manual.json"
        unrelated.write_text("{}", encoding="utf-8")
        with patch.object(replay.time, "time_ns", side_effect=[1, 2, 3]):
            first, second, third = [replay.save_record(self.frame, self.image)
                                    for _ in range(3)]
        self.assertEqual(replay.list_records(), [third, second])
        self.assertFalse(first.exists())
        self.assertFalse(first.with_suffix(".png").exists())
        self.assertEqual(replay.clear_records(), 2)
        self.assertEqual(set(preview.parent.iterdir()), {preview, unrelated})

    def test_reject_invalid_or_external_data(self):
        with self.assertRaises(ValueError):
            replay.save_record({"bad": float("nan")}, self.image)
        path = replay.save_record(self.frame)
        path.write_text("[]", encoding="utf-8")
        with self.assertRaises(ValueError):
            replay.load_record(path)
        external = self.home / path.name
        external.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            replay.load_record(external)

    def test_failed_publish_does_not_leave_partial_pair(self):
        preview = replay.save_preview(self.image)
        replace = os.replace

        def fail_json(tmp, dest):
            if dest.suffix == ".json":
                raise OSError("disk full")
            replace(tmp, dest)

        with patch.object(replay.os, "replace", side_effect=fail_json):
            with self.assertRaises(OSError):
                replay.save_record(self.frame, self.image)
        self.assertEqual(list(preview.parent.iterdir()), [preview])
