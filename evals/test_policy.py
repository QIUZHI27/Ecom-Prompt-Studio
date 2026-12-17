"""跨入口核对平台和场景。在线请求仅用模拟传输。"""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import check_image
import cli
import compose_prompt
import rules_engine as rules


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.rules = rules.load_rules()
        self.slots = dict(subject="保温杯", usecase="居家展示", constraints="保持杯身标识",
                          details="展示杯盖接缝", scene="浅木桌面，窗边自然光")

    def test_all_platform_and_scene_pairs(self):
        platforms = self.rules["platform"]["platforms"]
        scenes = self.rules["scenario"]["scenarios"]
        self.assertEqual((len(platforms), len(scenes)), (12, 11))
        for name, platform in platforms.items():
            for scene, criteria in scenes.items():
                with self.subTest(platform=name, scenario=scene):
                    spec = check_image.image_policy(name, scene)
                    expected_white = platform["white_bg"] if scene == "首图" else scene == "白底图"
                    allow = criteria["text_allowed"] and (scene != "首图" or platform["text_allowed"])
                    self.assertEqual(spec["white_bg"], expected_white)
                    self.assertEqual(spec["text_allowed"], allow)
                    self.assertEqual(spec["ratio"], platform["ratio"] if scene == "首图" else None)
                    slots = dict(self.slots, scene="自然光", platform=name, scenario=scene)
                    prompt, _ = compose_prompt.compose(slots, rules=self.rules)
                    injected, _ = rules.inject(slots, self.rules, name, scene)
                    self.assertEqual("背景纯白" in prompt, expected_white)
                    self.assertEqual("纯白" in str(injected["constraints"]), expected_white)
                    self.assertEqual("不得新增文字" in prompt, not allow)
                    self.assertEqual("platform.json" in spec["sources"], True)
                    self.assertIn("scenario.json", spec["sources"])
        self.assertEqual(self.rules, rules.load_rules())

    def test_same_slots_in_all_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "商品 槽位.json"
            path.write_text(json.dumps(dict(self.slots, platform="亚马逊", scenario="辅图")), "utf8")
            def run(*args):
                proc = subprocess.run([sys.executable, "-I", "-X", "utf8", str(TOOLS / args[0]), *args[1:]],
                                      capture_output=True, encoding="utf8", timeout=10, cwd=tmp)
                self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
                return json.loads(proc.stdout)
            result = run("compose_prompt.py", path, "--rules", "--json")
            self.assertIn("浅木桌面", result["prompt"])
            self.assertNotIn("纯白", result["prompt"])
            self.assertNotIn("首图", result["prompt"])
            self.assertEqual(result["rules"], [])
            self.assertEqual(run("rules_engine.py", "--check", path, "--json"), [])
            for platform in ("Amazon", "亚马逊", "amazon-us"):
                report = run("cli.py", "validate-prompt", "--file", path, "--slots", path,
                             "--platform", platform)
                self.assertEqual(report["rules"]["policy"], result["policy"])
                self.assertEqual(report["rules"]["issues"], [])
                self.assertEqual(rules.policy_summary(check_image.image_policy(platform, "辅图")),
                                 result["policy"])

    def test_reject_conflicting_or_unknown_requirements(self):
        for name, scene, slots in (("unknown", "辅图", self.slots), ("amazon", "未知", self.slots),
                                   ("亚马逊", "首图", self.slots),
                                   ("amazon", "首图", dict(self.slots, scene="白底", usecase="竖图 3:4")),
                                   ("amazon", "首图", dict(self.slots, scene="白底", details="加主标题"))):
            with self.subTest(name=name, scene=scene), self.assertRaises(ValueError):
                compose_prompt.compose(slots, name, scene)
            with self.assertRaises(ValueError):
                rules.inject(slots, self.rules, name, scene)
        prompt, _ = compose_prompt.compose(dict(self.slots, scene="纯白", details="不加主标题"), "亚马逊", "首图")
        self.assertIn("85%", prompt)
        self.assertIn("1:1", prompt)

    def test_explicit_conflicts_match_across_validation_and_assembly(self):
        for changes, issue in [
            ({"scene": "白色杯子放在浅木桌面"}, "bg-conflict"),
            ({"scene": "黑色背景"}, "bg-conflict"),
            ({"constraints": "不要白底，保留原标识"}, "bg-conflict"),
            ({"usecase": "画面比例 3:4"}, "ratio-conflict"),
            ({"constraints": "左上角加主标题"}, "platform-text"),
        ]:
            slots = {**self.slots, "scene": "自然光", **changes}
            with self.subTest(slots=slots):
                issues = rules.validate(slots, self.rules, "amazon", "首图")
                self.assertIn(issue, {item["id"] for item in issues})
                with self.assertRaises(ValueError):
                    compose_prompt.compose(slots, "amazon", "首图")
                with self.assertRaises(ValueError):
                    rules.inject(slots, self.rules, "amazon", "首图")

    def test_material_time_and_negated_background_are_not_layout_constraints(self):
        slots = dict(self.slots, scene="木质杯架，避免黑色背景", details="表盘时间 10:30",
                     constraints=["保持原色", "不要 3:4", "不添加文案"])
        self.assertEqual(rules.validate(slots, self.rules, "amazon", "首图"), [])
        prompt, _ = compose_prompt.compose(slots, "amazon", "首图")
        self.assertIn("画面比例 1:1", prompt)
        self.assertIn("背景纯白", prompt)

    def test_network_consent_is_not_inferred_from_key(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, DEEPSEEK_API_KEY="fake"):
            path = Path(tmp) / "sample.gif"
            path.write_bytes(b"GIF89a")
            with patch("urllib.request.urlopen") as network:
                self.assertEqual(check_image._read_text(path, False)[2], "offline")
                self.assertIsNotNone(check_image.vision_ocr(path)[1])
                network.assert_not_called()
                network.return_value = io.BytesIO(b'{"choices":[{"message":{"content":"NONE"}}]}')
                self.assertEqual(check_image.vision_ocr(path, allow_ocr=True), ([], None))
                network.assert_called_once()
            for flags, offline in (([], True), (["--allow-ocr"], False)):
                args = cli.build_parser().parse_args(["check-output", str(path), "--platform", "amazon",
                                                      "--scenario", "辅图", *flags])
                with patch.object(cli, "_run_script", return_value={"stdout": "[]", "exit": 0}) as runner:
                    cli.check_output(args)
                    self.assertEqual(runner.call_args.kwargs["offline"], offline)
                    self.assertEqual("--allow-ocr" in runner.call_args.args[1], not offline)
                    self.assertIn("辅图", runner.call_args.args[1])
            for error, kind in [(urllib.error.HTTPError("mock", 429, "", {}, None), "transient"),
                                (urllib.error.HTTPError("mock", 401, "", {}, None), "unavailable"),
                                (TimeoutError(), "unknown")]:
                with patch("urllib.request.urlopen", side_effect=error):
                    self.assertEqual(check_image._read_text(path, True)[2], kind)

    @unittest.skipUnless(check_image.HAS_PIL, "Pillow required")
    def test_scene_image_uses_no_listing_geometry_or_real_ocr(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, DEEPSEEK_API_KEY="fake"):
            path = Path(tmp) / "sample.png"
            sample = check_image.Image.new("RGB", (900, 1600), "#ddd1bb")
            sample.paste("navy", (300, 300, 600, 1150))
            sample.save(path)
            with patch("urllib.request.urlopen") as network:
                checks, metrics = check_image.analyze(path, check_image.image_policy("亚马逊", "辅图"))
                network.assert_not_called()
                self.assertFalse({"background", "ratio", "occupancy"} & {c["id"] for c in checks})
                self.assertEqual(metrics["ocr"]["error_kind"], "offline")
                self.assertEqual([c["status"] for c in checks if c["id"] == "text"], ["skipped"])


if __name__ == "__main__":
    unittest.main()
