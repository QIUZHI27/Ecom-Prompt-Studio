"""离线测试同款多文件归档、路径边界及异常回退。"""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import archive_revision as ar


class Revisions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="archive-test-")
        self.base = Path(self.temp.name).resolve()
        self.addCleanup(self.clean)
        self.root = self.base / "面料 A"
        self.root.mkdir()
        self.now = datetime(2026, 12, 17, 15, 59, tzinfo=timezone.utc)

    def clean(self):
        self.temp.cleanup()
        self.assertFalse(self.base.exists())

    def put(self, name, data=b"old"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_cli_groups_old_image_video_and_text(self):
        self.put("旧图.jpg")
        new = self.put("新图.jpg", b"new-photo")
        text = self.put("提示词汇总/文案.txt")
        self.put("候选.txt", b"new-text")
        movie = self.put("视频/样片.mp4", b"v" * 1100000)
        sibling = self.put("另一色/旧图.jpg", b"keep")
        run = subprocess.run([sys.executable, "-B", "-X", "utf8", str(TOOLS / "archive_revision.py"),
                              str(self.root), "--replace", "提示词汇总/文案.txt", "候选.txt",
                              "--supersede", "旧图.jpg", "新图.jpg", "--snapshot", "视频/样片.mp4"],
                             capture_output=True, timeout=15, encoding="utf8", check=True)
        version = Path(run.stdout.strip())
        self.assertEqual(version.parent.parent, self.root / "旧版归档")
        self.assertFalse((self.root / "旧图.jpg").exists())
        self.assertEqual(new.read_bytes(), b"new-photo")
        self.assertEqual(sibling.read_bytes(), b"keep")
        self.assertEqual(text.read_bytes(), b"new-text")
        self.assertEqual((version / "旧图.jpg").read_bytes(), b"old")
        self.assertEqual((version / "提示词汇总/文案.txt").read_bytes(), b"old")
        self.assertEqual((version / "视频/样片.mp4").read_bytes(), movie.read_bytes())
        manifest = json.loads((version / ar.INDEX).read_text("utf8"))
        self.assertEqual(len(manifest["files"]), 3)
        for entry in manifest["files"]:
            raw = (version / entry["path"]).read_bytes()
            self.assertEqual(entry["sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(entry["bytes"], len(raw))

    def test_dates_and_gaps_in_version_numbers(self):
        self.put("图册.html")
        legacy = self.put("1-PSD与面料数据/旧版归档/往期.zip", b"keep")
        requests = [("snapshot", "图册.html", None)]
        first = ar.archive(self.root, requests, now=self.now)
        self.assertEqual(first, legacy.parent / "2026-12-17" / "v001")
        self.assertEqual(ar.archive(self.root, requests, now=self.now).name, "v002")
        (first.parent / "v009").mkdir()
        self.assertEqual(ar.archive(self.root, requests, now=self.now).name, "v010")
        tomorrow = ar.archive(self.root, requests, now=self.now + timedelta(minutes=1))
        self.assertEqual(tomorrow, legacy.parent / "2026-12-18" / "v001")
        self.assertEqual(legacy.read_bytes(), b"keep")
        self.assertEqual((first / "图册.html").read_bytes(), b"old")

    def test_rejected_inputs_leave_original_alone(self):
        old = self.put("稿.psd")
        self.put("same.psd")
        self.put("empty.psd", b"")
        self.put("旧版归档/稿.psd")
        other = self.put("../外部文件")
        self.assertIsNone(ar.archive(self.root, [("replace", old, "same.psd")]))
        for req in [[("supersede", old, "missing")], [("replace", old, "empty.psd")],
                    [("snapshot", old, None)] * 2, [("snapshot", "旧版归档/稿.psd", None)],
                    [("snapshot", other.resolve(), None)], [("supersede", old, old)],
                    [("snapshot", "../外部文件", None)], [("supersede", old, other.resolve())]]:
            with self.subTest(req=req), self.assertRaises((OSError, ValueError)):
                ar.archive(self.root, req)
        self.assertEqual(old.read_bytes(), b"old")
        self.assertEqual(len(list((self.root / "旧版归档").iterdir())), 1)

    def test_bad_backup_prevents_replacement(self):
        old = self.put("图.png")
        self.put("新.png", b"new")
        with patch.object(ar.shutil, "copyfileobj", return_value=None):
            with self.assertRaises(RuntimeError):
                ar.archive(self.root, [("replace", old, "新.png")])
        self.assertEqual(old.read_bytes(), b"old")

    def test_archived_file_survives_changes_via_another_hard_link(self):
        old = self.put("旧视频.mp4")
        active = self.put("新版.mp4", b"new")
        alias = self.root / "其他用途.mp4"
        alias.hardlink_to(old)
        version = ar.archive(self.root, [("supersede", old, active)])
        alias.write_bytes(b"later edit")
        self.assertFalse(old.exists())
        self.assertEqual((version / old.name).read_bytes(), b"old")
        self.assertEqual(active.read_bytes(), b"new")

    def test_recheck_after_waiting_for_another_revision(self):
        old = self.put("旧稿.txt")
        new = self.put("新稿.txt", b"new")

        @contextmanager
        def other_revision(*args, **kwargs):
            old.write_bytes(b"concurrent")
            yield

        with patch.object(ar, "writer_lock", other_revision):
            with self.assertRaises(ValueError):
                ar.archive(self.root, [("replace", old, new)])
        self.assertEqual(old.read_bytes(), b"concurrent")
        self.assertFalse((self.root / ar.ARCHIVE).exists())

    def test_late_conflict_rolls_back_only_our_changes(self):
        a = self.put("图.jpg")
        b = self.put("稿.txt")
        c = self.put("片.mp4")
        ready = self.put("新", b"new")
        publish = ar.publish

        def race(change, saved):
            if change.old == c:
                c.write_bytes(b"concurrent")
            publish(change, saved)

        with patch.object(ar, "publish", side_effect=race):
            with self.assertRaises(RuntimeError):
                ar.archive(self.root, [("supersede", a, ready), ("replace", b, ready),
                                       ("replace", c, ready)])
        self.assertEqual(a.read_bytes(), b"old")
        self.assertEqual(b.read_bytes(), b"old")
        self.assertEqual(c.read_bytes(), b"concurrent")
        self.assertEqual(ready.read_bytes(), b"new")
        self.assertFalse(list(self.root.rglob("*.tmp")))


if __name__ == "__main__":
    unittest.main()
