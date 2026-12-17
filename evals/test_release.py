"""用隔离工作区验证两种安装包，确保私有内容和旧稿不会进入交付物。"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import package_skill as pkg


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.project = self.work / "模拟 项目"
        for rel in pkg.collect(ROOT):
            path = self.project / rel
            path.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(ROOT / rel, path)
        self.public = self.project / pkg.PUBLIC_FILE
        self.output = self.work / "new.zip"

    def test_both_packages_exclude_private_content(self):
        original = self.public.read_bytes()
        home = self.work / "个人数据"
        prompt = self.project / "私人文案.txt"
        prompt.write_text("private_test_marker_07", encoding="utf8")
        proc = subprocess.run([sys.executable, "-B", "-I", "-X", "utf8", "tools/corpus.py", "add",
                               "--title", "合成示例", "--prompt-file", str(prompt), "--image", "local_test_path.jpg"],
                              cwd=self.project, env={**os.environ, "ECOM_PROMPT_HOME": str(home)},
                              capture_output=True, timeout=20, encoding="utf8")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.public.read_bytes(), original)
        self.assertIn("private_test_marker_07", (home / "corpus/entries.jsonl").read_text("utf8"))
        for extra in ("旧版归档/旧稿.txt", "out/tasks.sqlite3", "tools/local.py", ".env"):
            target = self.project / extra
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(prompt, target)
        for skill_only in (False, True):
            pkg.build(self.output, self.project, skill_only=skill_only)
            with zipfile.ZipFile(self.output) as z:
                members = z.namelist()
                self.assertEqual(len(members), len(set(members)))
                self.assertEqual(f"{pkg.TOP}/tools/archive_revision.py" in members, not skill_only)
                self.assertIn("ecom-prompt-sop/LICENSE" if skill_only else f"{pkg.TOP}/LICENSE", members)
                if skill_only:
                    self.assertTrue(all(name.startswith("ecom-prompt-sop/") for name in members))
                for name in members:
                    data = z.read(name)
                    self.assertNotIn(b"private_test_marker_07", data)
                    self.assertNotIn(b"local_test_path.jpg", data)

    def test_unapproved_corpus_preserves_existing_outputs(self):
        self.output.write_bytes(b"existing")
        self.public.write_bytes(self.public.read_bytes() + b'{"prompt":"private"}\n')
        for skill_only in (False, True):
            with self.assertRaisesRegex(ValueError, "公共样例"):
                pkg.build(self.output, self.project, skill_only=skill_only)
            self.assertEqual(self.output.read_bytes(), b"existing")

    def test_documented_commands_must_ship(self):
        with (self.project / "tools/README.md").open("a", encoding="utf8") as handle:
            handle.write("\npython tools/new_public_command.py --help\n")
        with self.assertRaisesRegex(ValueError, "new_public_command"):
            pkg.collect(self.project)

    def test_tracked_tool_inventory(self):
        if not (ROOT / ".git").exists():
            self.skipTest("无 Git 清单，仍核对公开命令")
        tracked = subprocess.check_output(["git", "ls-files", "--", "tools/*.py"], cwd=ROOT,
                                          encoding="utf8", timeout=10).splitlines()
        self.assertIn("tools/archive_revision.py", tracked)
        self.assertFalse(set(tracked) - set(pkg.collect(ROOT)))


if __name__ == "__main__":
    unittest.main()
