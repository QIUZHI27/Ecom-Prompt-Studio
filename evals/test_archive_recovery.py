"""归档恢复仅用独立临时文本，强制终止子进程以覆盖无法捕获的中断。"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import archive_revision as ar

PYTHON = [sys.executable, "-B", "-I", "-X", "utf8"]
CRASH = """
import os, sys
sys.path.insert(0, sys.argv[1])
import archive_revision as ar
root, hook, version = sys.argv[2:]
real = getattr(ar, hook)
def interrupt(*args):
    real(*args)
    os._exit(91)
setattr(ar, hook, interrupt)
if version:
    ar.recover(root, version, "rollback" if hook == "restore" else "continue")
else:
    ar.archive(root, [("replace", "a", "a.new"), ("supersede", "b", "b.new")])
"""


class Recovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="archive-recovery-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "面料 A"
        self.root.mkdir()
        for name in ["a", "b"]:
            (self.root / name).write_bytes(b"old")
            (self.root / (name + ".new")).write_bytes(b"new")

    def cli(self, *args, code=0):
        proc = subprocess.run([*PYTHON, str(TOOLS / "archive_revision.py"), str(self.root),
                               "--json", *map(str, args)], capture_output=True, encoding="utf8", timeout=15)
        self.assertEqual(proc.returncode, code, proc.stderr)
        return json.loads(proc.stdout if not code else proc.stderr)

    def crash(self, hook="publish", version=""):
        proc = subprocess.run([*PYTHON, "-c", CRASH, str(TOOLS), str(self.root), hook, str(version)],
                              capture_output=True, encoding="utf8", timeout=15)
        self.assertEqual(proc.returncode, 91, proc.stderr)
        pending = ar.pending(self.root)
        self.assertEqual(len(pending), 1)
        return Path(pending[0]["version"])

    def test_actual_exit_between_publish_and_checkpoint(self):
        version = self.crash()
        relative = version.relative_to(self.root / ar.ARCHIVE)
        original = (version / ar.INDEX).read_bytes()
        self.assertEqual(self.cli("--pending")[0]["status"], "publishing")
        self.assertEqual(self.cli("--verify", relative)["verified"], 2)
        preview = self.cli("--recover", relative)
        self.assertEqual([item["live"] for item in preview["files"]], ["new", "old"])
        self.assertTrue(preview["can_continue"] and preview["can_rollback"])
        self.assertEqual((self.root / "b").read_bytes(), b"old")
        (self.root / "a.new").unlink()  # 已经发布，不再依赖暂存源
        self.assertEqual(self.crash("publish", version), version)  # 续跑也可能被中断
        for _ in range(2):
            result = self.cli("--recover", relative, "--continue")
            self.assertEqual(result["status"], "committed")
        self.assertEqual((version / ar.INDEX).read_bytes(), original)
        self.assertEqual((self.root / "a").read_bytes(), b"new")
        self.assertFalse((self.root / "b").exists())
        self.assertEqual(ar.pending(self.root), [])

    def test_crash_before_all_backups(self):
        version = self.crash("_copy_new")
        self.assertEqual(ar.pending(self.root)[0]["status"], "preparing")
        self.assertEqual((self.root / "a").read_bytes(), b"old")
        self.assertEqual(ar.recover(self.root, version, "continue")["status"], "committed")
        self.assertEqual(ar.verify(self.root, version)["verified"], 2)

    def test_rollback_during_preparation_completes_only_the_backups(self):
        version = self.crash("_copy_new")
        self.assertFalse((version / "b").exists())
        with self.assertRaises(FileNotFoundError):
            ar.verify(self.root, version)
        for _ in range(2):
            self.assertEqual(ar.recover(self.root, version, "rollback")["status"], "rolled_back")
        self.assertEqual(ar.verify(self.root, version)["verified"], 2)
        for name in ["a", "b"]:
            self.assertEqual((self.root / name).read_bytes(), b"old")
            self.assertEqual((version / name).read_bytes(), b"old")
        self.assertEqual(ar.pending(self.root), [])

    def test_external_staged_file_can_be_removed_after_commit(self):
        with tempfile.TemporaryDirectory() as stage:
            path = Path(stage).resolve() / "外部暂存"
            path.write_bytes(b"ready")
            version = ar.archive(self.root, [("replace", "a", path)])
        self.assertFalse(path.exists())
        self.assertEqual(ar.verify(self.root, version)["verified"], 1)
        self.assertTrue(ar.recover(self.root, version)["can_rollback"])
        result = ar.recover(self.root, version, "rollback")
        self.assertEqual((Path(result["before_rollback"]) / "a").read_bytes(), b"ready")
        self.assertEqual((self.root / "a").read_bytes(), b"old")

    def test_overlapping_retry_cannot_split_versions(self):
        version = self.crash()
        with self.assertRaisesRegex(ValueError, "未完成版本"):
            ar.archive(self.root, [("replace", "a", "a.new"), ("supersede", "b", "b.new")])
        self.assertEqual((self.root / "b").read_bytes(), b"old")
        self.assertEqual(list((self.root / ar.ARCHIVE).glob("*/v*")), [version])

    def test_rollback_is_resumable_and_snapshots_current_files(self):
        version = self.crash()
        ar.recover(self.root, version, "continue")
        self.assertEqual(self.crash("restore", version), version)
        state = json.loads((version / ar.STATE).read_text("utf8"))
        self.assertEqual(state["status"], "rolling_back")
        backup = Path(state["before_rollback"])
        self.assertEqual(ar.verify(self.root, backup)["verified"], 2)
        self.assertEqual((backup / "a").read_bytes(), b"new")
        self.assertEqual((backup / "b.new").read_bytes(), b"new")
        self.assertFalse(ar.recover(self.root, version)["can_continue"])
        for _ in range(2):
            self.assertEqual(self.cli("--recover", version, "--rollback")["status"], "rolled_back")
        self.assertEqual(json.loads((version / ar.STATE).read_text("utf8"))["restored"], 2)
        self.assertEqual((self.root / "a").read_bytes(), b"old")
        self.assertEqual((self.root / "b").read_bytes(), b"old")
        self.assertEqual((self.root / "b.new").read_bytes(), b"new")
        self.assertEqual(len(list((self.root / ar.ARCHIVE).glob("*/v*"))), 2)
        self.assertEqual(ar.pending(self.root), [])

    def test_manual_edit_blocks_both_directions_before_any_write(self):
        version = self.crash()
        (self.root / "b").write_bytes(b"manual")
        preview = ar.recover(self.root, version)
        self.assertFalse(preview["can_continue"] or preview["can_rollback"])
        for action in ["continue", "rollback"]:
            with self.assertRaises(ValueError):
                ar.recover(self.root, version, action)
        self.assertEqual((self.root / "b").read_bytes(), b"manual")
        self.assertEqual((self.root / "a").read_bytes(), b"new")
        self.assertEqual((version / "b").read_bytes(), b"old")

    def test_corrupt_backup_never_rewritten(self):
        version = self.crash()
        (version / "a").write_bytes(b"broken")
        self.assertIn("error", self.cli("--verify", version, code=1))
        for action in ["continue", "rollback"]:
            with self.assertRaises(ValueError):
                ar.recover(self.root, version, action)
        self.assertEqual((version / "a").read_bytes(), b"broken")
        self.assertEqual((self.root / "a").read_bytes(), b"new")

    def test_legacy_manifest_read_only(self):
        version = ar.archive(self.root, [("snapshot", "a", None)])
        meta = version / ar.INDEX
        data = json.loads(meta.read_text("utf8"))
        del data["schema"]
        del data["files"][0]["staged"]
        meta.write_text(json.dumps(data), "utf8")
        (version / ar.STATE).unlink()
        self.assertEqual(ar.verify(self.root, version)["status"], "legacy")
        self.assertFalse(ar.recover(self.root, version)["can_rollback"])
        with self.assertRaises(ValueError):
            ar.recover(self.root, version, "rollback")
        self.assertEqual(ar.pending(self.root), [])

    def test_root_and_manifest_paths_constrained(self):
        version = self.crash()
        with self.assertRaises(ValueError):
            ar.recover(self.root, "../other/2026-12-17/v001", "continue")
        meta = version / ar.INDEX
        data = json.loads(meta.read_text("utf8"))
        data["files"][0]["path"] = "../outside"
        meta.write_text(json.dumps(data), "utf8")
        with self.assertRaisesRegex(ValueError, "校验失败"):
            ar.verify(self.root, version)
        state = json.loads((version / ar.STATE).read_text("utf8"))
        state["manifest_sha256"] = ar.digest(meta)
        (version / ar.STATE).write_text(json.dumps(state), "utf8")
        with self.assertRaisesRegex(ValueError, "超出归档范围"):
            ar.recover(self.root, version, "rollback")
        self.assertFalse((self.root.parent / "outside").exists())

    def test_missing_staged_file_blocks_only_continue(self):
        with patch.object(ar, "publish", side_effect=OSError("busy")):
            with self.assertRaises(RuntimeError):
                ar.archive(self.root, [("replace", "a", "a.new")])
        version = ar.pending(self.root)[0]["version"]
        (self.root / "a.new").unlink()
        preview = ar.recover(self.root, version)
        self.assertFalse(preview["can_continue"])
        self.assertTrue(preview["can_rollback"])
        self.assertEqual(ar.recover(self.root, version, "rollback")["status"], "rolled_back")
        self.assertEqual((self.root / "a").read_bytes(), b"old")


if __name__ == "__main__":
    unittest.main()
