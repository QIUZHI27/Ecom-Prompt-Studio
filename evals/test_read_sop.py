"""Exercise the installed skill without repository tools or network access."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "skills" / "ecom-prompt-sop"
sys.path.insert(0, str(ROOT / "scripts"))
from read_sop import REF, SECTIONS, STATIONS, packet


class ReaderTests(unittest.TestCase):
    def test_sources_and_contracts(self):
        files = sorted((REF / "_atoms").glob("a*.json"))
        self.assertGreaterEqual(len(files), 34)
        for path in files:
            atom = json.loads(path.read_text(encoding="utf-8"))
            for station in atom["stations"]:
                mode = next(m for m, name in STATIONS.items() if name == station)
                with self.subTest(atom=path.stem, mode=mode):
                    result = packet(path.stem, [mode])
                    self.assertEqual(result.count(atom["source_text"]), 1)
                    for number in set(SECTIONS.values()):
                        self.assertEqual("## " + number in result.split("# 交付核对")[-1],
                                         number == SECTIONS[mode])

    def test_directors(self):
        for mode, name in [("main", "main-image"), ("detail", "detail-page")]:
            result = packet("director-" + mode, [mode], True)
            self.assertIn((REF / f"directors/{name}.md").read_text(encoding="utf-8"), result)
            self.assertIn((REF / "_brand-lock.md").read_text(encoding="utf-8"), result)

    def test_scenario_contexts(self):
        cases = [
            ("a29", "sku", (), False),
            ("a13", "reverse", (), False),
            ("a32", "reverse", (), False),
            ("a26", "sku", ("a25",), True),
            ("a12", "reverse", (), False),
            ("director-detail", "detail", (), False),
        ]
        brand = (REF / "_brand-lock.md").read_text(encoding="utf-8")
        for key, mode, also, series in cases:
            with self.subTest(key=key):
                args = [sys.executable, str(ROOT / "scripts/read_sop.py"), key, mode]
                for extra in also:
                    args.extend(["--also", extra])
                if series:
                    args.append("--series")
                output = subprocess.check_output(args, encoding="utf-8")
                self.assertEqual(output.strip(), packet(key, [mode], series, also).strip())
                headings = [s for s in output.splitlines() if s.startswith("# 任务规范 ")]
                self.assertEqual(headings, ["# 任务规范 " + k for k in (key, *also)])
                self.assertEqual(output.count(brand), int(series))
                self.assertEqual(output.count("## 通用要求"), 1)

    def test_native_image_review(self):
        for key, mode in [("director-main", "main"), ("director-detail", "detail"), ("a26", "sku")]:
            with self.subTest(key=key):
                result = packet(key, [mode], True)
                common = result.split("## 通用要求")[-1]
                self.assertTrue("Codex" in common and "待核" in common)
                self.assertTrue("文字" in common and "第三方" in common)
        instructions = [ROOT / "SKILL.md", ROOT / "interface.json", REF / "_brand-lock.md",
                        REF / "_output-contracts.md", *(REF / "directors").glob("*.md")]
        for path in instructions:
            with self.subTest(path=path.name):
                content = path.read_text(encoding="utf-8")
                for token in ("DEEPSEEK_API_KEY", "Pillow", "check_image.py", "check-output", "visual_audit.py"):
                    self.assertFalse(token in content, f"{path.name} still references {token}")

    def test_combined_cli(self):
        args = [sys.executable, str(ROOT / "scripts/read_sop.py"), "a26", "sku", "detail",
                "--also", "a25", "--also", "a26", "--series"]
        output = subprocess.check_output(args, encoding="utf-8")
        def original(key):
            return json.loads((REF / f"_atoms/{key}.json").read_text(encoding="utf-8"))["source_text"]
        self.assertLess(output.index(original("a26")), output.index(original("a25")))
        for block in [original("a26"), original("a25"), "## ②", "## ③", "## 通用要求",
                      "## 自检清单", (REF / "_brand-lock.md").read_text(encoding="utf-8")]:
            self.assertEqual(output.count(block), 1)
        bad = subprocess.run(args + ["--also", "a30"], capture_output=True)
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(bad.stdout, b"")

    def test_invalid_inputs(self):
        for key, mode in [("../a01", "main"), ("director-main", "detail"), ("a21", "video")]:
            with self.assertRaises(ValueError):
                packet(key, [mode])

    def test_cli_outside_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = subprocess.check_output(
                [sys.executable, str(ROOT / "scripts/read_sop.py"), "a34", "reverse", "video"],
                cwd=tmp, encoding="utf-8")
        self.assertEqual(output.strip(), packet("a34", ["reverse", "video"]).strip())


if __name__ == "__main__":
    unittest.main()
