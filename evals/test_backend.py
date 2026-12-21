"""Offline regression tests. Only write to disposable copies of user data."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))
import atomize
import check_image
import corpus
import fidelity_score
import package_skill
import storage


def run(script, *args, stdin="保温杯白底"):
    return subprocess.run(
        [sys.executable, "-I", "-X", "utf8", str(TOOLS / script), *map(str, args)],
        input=stdin, capture_output=True, encoding="utf-8", timeout=20,
        env={**os.environ, "DEEPSEEK_API_KEY": ""},
    )


class Sandbox(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def write(self, name, data):
        path = self.root / name
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8-sig")
        return path


class Commands(Sandbox):
    def test_slots_are_checked_without_platform_flag(self):
        slots = self.write("槽位.json", {"subject": "杯", "platform": "amazon", "details": "主标题"})
        p = run("cli.py", "validate-prompt", "--slots", slots, "--scenario", "首图")
        self.assertEqual(p.returncode, 1, p.stdout)
        report = json.loads(p.stdout)
        self.assertEqual(report["slop"]["exit"], 0)
        self.assertEqual({i["id"] for i in report["rules"]["issues"]}, {"slot", "platform-text", "text"})

    def test_cli_failures_are_json(self):
        for args in (["validate-prompt", "--file", self.root / "missing"],
                     ["query-atom"], ["get-template"], ["find-rule", "--query", "杯", "--limit", "x"],
                     ["validate-prompt", "--slots", self.root / "missing"],
                     ["validate-prompt", "--category", "美妆日化"],
                     ["find-rule", "--query", "  "],
                     ["query-atom", "--category", "杯", "--limit", "-1"]):
            with self.subTest(args=args):
                p = run("cli.py", *args)
                self.assertNotEqual(p.returncode, 0)
                self.assertIn("error", json.loads(p.stdout))
                self.assertNotIn("Traceback", p.stderr)

    def test_rule_lookup_round_trip_and_limit(self):
        report = json.loads(run("cli.py", "find-rule", "--query", "白底", "--limit", "1").stdout)
        self.assertGreater(report["total_matched"], 1)
        self.assertEqual(len(report["hits"]), 1)
        hit = report["hits"][0]
        by_id = json.loads(run("cli.py", "find-rule", "--query", hit["id"]).stdout)
        self.assertEqual(by_id["hits"][0], hit)
        self.assertIn("白底", hit["text"])

    def test_stdin_and_file_agree(self):
        prompt = "全网最低价，国家级品质。"
        path = self.root / "提示词.txt"
        path.write_text(prompt, encoding="utf-8-sig")
        a = run("cli.py", "validate-prompt", "--file", path)
        b = run("cli.py", "validate-prompt", stdin=prompt)
        for p in (a, b):
            self.assertEqual(p.returncode, 1)
            slop = json.loads(p.stdout)["slop"]
            self.assertEqual(slop["issues"], json.loads(slop["stdout"])[0]["issues"])
            self.assertGreater(slop["counts"]["error"], 0)

    def test_slot_shape_and_blank_items(self):
        for value in ([], {"subject": 1}, {"subject": [" "]}, {"subject": [None]}):
            path = self.write("bad.json", value)
            for script, args in (("rules_engine.py", ["--check", path]), ("compose_prompt.py", [path])):
                with self.subTest(value=value, script=script):
                    p = run(script, *args)
                    self.assertNotEqual(p.returncode, 0)
                    self.assertNotIn("Traceback", p.stderr)

    def test_missing_image_text_report(self):
        p = run("check_image.py", self.root / "missing.png")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("文件不存在", p.stdout)
        self.assertNotIn("Traceback", p.stderr)


class BrandLock(Sandbox):
    added = {"light_quality", "fill_light", "white_balance", "contrast", "saturation", "material_rendering"}
    shared = added | {"light_direction", "light_temp", "shadow_type", "color_grading"}

    def setUp(self):
        super().setUp()
        schema = ROOT / "skills/ecom-prompt-sop/references/_brand-lock.schema.json"
        self.lock = json.loads(schema.read_text("utf8"))["examples"][0]
        self.main = self.write("主图.json", self.lock)

    def test_template_and_incomplete_legacy_lock(self):
        template = run("brand_lock.py", "--template")
        self.assertEqual(template.returncode, 0, template.stderr)
        self.assertTrue(self.added.issubset(json.loads(template.stdout)))
        legacy = {k: v for k, v in self.lock.items() if k not in self.added}
        p = run("brand_lock.py", self.write("旧版.json", legacy))
        self.assertEqual(p.returncode, 1)
        self.assertEqual(p.stdout, "")
        for key in self.added:
            self.assertIn(key, p.stderr)

    def test_detail_can_change_scene_but_preserves_shared_prefix(self):
        detail = dict(self.lock, bg_material="浅木桌面", bg_color="#E5DCC9", camera_height="略俯 20 度",
                      lens="100mm 微距", typography="细体小标题", negative=["不添加餐具"])
        a = run("brand_lock.py", self.main, "--json")
        b = run("brand_lock.py", self.write("特写.json", detail), "--reference", self.main, "--json")
        for p in (a, b):
            self.assertEqual(p.returncode, 0, p.stderr)
        first, second = json.loads(a.stdout), json.loads(b.stdout)
        self.assertEqual(first["shared_prefix"], second["shared_prefix"])
        for key in self.shared:
            self.assertIn(detail[key].rstrip("；;，,。"), second["shared_prefix"])
        for value in (detail["bg_material"], detail["lens"], *detail["negative"]):
            self.assertIn(value, second["prefix"])
            self.assertNotIn(value, second["shared_prefix"])

    def test_reject_drift_and_bad_reference(self):
        changed = self.write("偏色.json", dict(self.lock, saturation="大幅提高饱和度"))
        self.assertEqual(run("brand_lock.py", changed).returncode, 0)
        broken = self.write("无效基准.json", dict(self.lock, negative=[]))
        for candidate, reference, code in ((changed, self.main, 1), (self.main, broken, 1),
                                           (self.main, self.root / "missing.json", 2)):
            with self.subTest(candidate=candidate, reference=reference):
                p = run("brand_lock.py", candidate, "--reference", reference, "--json")
                self.assertEqual(p.returncode, code, p.stderr)
                self.assertEqual(p.stdout, "")
                self.assertTrue(p.stderr)
                self.assertNotIn("Traceback", p.stderr)


class Corpus(Sandbox):
    def setUp(self):
        super().setUp()
        self.entry = dict(id="c002", title="水杯", prompt="保温杯", score=9, platform="amazon")
        self.path = self.root / "entries.jsonl"
        self.path.write_text(json.dumps(self.entry) + "\n", encoding="utf8")
        self.patch = patch.multiple(corpus, ENTRIES=self.path, CORPUS_DIR=self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_metadata_alone_is_not_a_match(self):
        self.assertEqual(corpus.search([self.entry], "键盘", platform="amazon"), [])
        self.assertEqual(corpus.search([self.entry], "水杯")[0][1], self.entry)

    def test_invalid_records_stop_writes(self):
        for extra in ("{", "[]", json.dumps(self.entry), json.dumps(dict(self.entry, id="c003", score=11))):
            with self.subTest(extra=extra):
                self.path.write_text(json.dumps(self.entry) + "\n" + extra, encoding="utf8")
                before = self.path.read_bytes()
                with self.assertRaisesRegex(ValueError, "第 2 行"):
                    corpus.load()
                self.assertEqual(self.path.read_bytes(), before)

    def test_lock_timeout_and_auto_id_gap(self):
        lock = self.root / ".entries.lock"
        with storage.writer_lock(lock), self.assertRaises(TimeoutError):
            with storage.writer_lock(lock, timeout=0):
                self.fail("必须等锁释放后才能写入")
        self.assertEqual(corpus.add_entry(dict(self.entry, id=None)), ("c003", 2))

    def test_failed_replace_keeps_original(self):
        before = self.path.read_bytes()
        with patch("os.replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            corpus.save([])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_parallel_add_and_duplicate_id(self):
        scripts = self.root / "tools"
        scripts.mkdir()
        home = self.root / "user-data"
        env = patch.dict(os.environ, ECOM_PROMPT_HOME=str(home))
        env.start()
        self.addCleanup(env.stop)
        for name in ("corpus.py", "storage.py"):
            shutil.copy(TOOLS / name, scripts)
        prompt = self.root / "prompt.txt"
        prompt.write_text("杯子", encoding="utf8")

        def add(i, *args):
            return run(scripts / "corpus.py", "add", "--prompt-file", prompt, "--title", f"杯{i}", *args)

        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(add, range(8)))
        self.assertEqual([p.stderr for p in results if p.returncode], [])
        target = home / "corpus/entries.jsonl"
        self.assertFalse((self.root / "skills").exists())
        records = [json.loads(line) for line in target.read_text(encoding="utf8").splitlines()]
        self.assertEqual({r["title"] for r in records}, {f"杯{i}" for i in range(8)})
        self.assertEqual(len({r["id"] for r in records}), 8)
        before = target.read_bytes()
        self.assertEqual(add(9, "--id", "p001").returncode, 2)
        self.assertEqual(add(9, "--score", "nan").returncode, 2)
        self.assertEqual(target.read_bytes(), before)
        target.write_bytes(before + b"{")
        bad = add(10)
        self.assertEqual(bad.returncode, 2)
        self.assertIn("第 9 行", bad.stderr)
        self.assertEqual(target.read_bytes(), before + b"{")


class AtomBuild(Sandbox):
    def setUp(self):
        super().setUp()
        self.atoms = self.root / "_atoms"
        shutil.copytree(atomize.ATOM_DIR, self.atoms)
        ctx = patch.multiple(atomize, ATOM_DIR=self.atoms, SEMANTIC_JSON=self.atoms / "semantic.json",
                             MECH_DIR=self.root / "old-cache")
        ctx.start()
        self.addCleanup(ctx.stop)

    def test_stale_cache_cannot_overwrite_source(self):
        with redirect_stdout(io.StringIO()):
            atomize.rebuild_mech()
            path = self.atoms / "a21.json"
            data = json.loads(path.read_text(encoding="utf8"))
            data["source_text"] += "\n保留最新修改。"
            path.write_text(json.dumps(data), encoding="utf8")
            self.assertEqual(atomize.cmd_merge(None), 0)
            self.assertEqual(json.loads(path.read_text(encoding="utf8"))["source_text"], data["source_text"])
            self.assertEqual(atomize.cmd_check(None), 0)

    def test_detect_index_drift_and_rebuild(self):
        for name in ("index.json", "rules.json"):
            with self.subTest(name=name), redirect_stdout(io.StringIO()):
                p = self.atoms / name
                original = p.read_bytes()
                p.write_text('{"items":[]}', encoding="utf8")
                self.assertEqual(atomize.cmd_check(None), 1)
                self.assertEqual(atomize.cmd_merge(None), 0)
                self.assertEqual(p.read_bytes(), original)

    def test_late_failure_cannot_publish_early_changes(self):
        first = self.atoms / "a01.json"
        before = first.read_bytes() + b"\n"
        first.write_bytes(before)
        (self.atoms / "a34.json").write_bytes(b"{")
        with self.assertRaises(ValueError):
            atomize.cmd_merge(None)
        self.assertEqual(first.read_bytes(), before)


class Packaging(Sandbox):
    def test_bad_candidate_does_not_replace_release(self):
        out = self.root / "release.zip"
        out.write_bytes(b"old release")
        with patch.object(package_skill, "verify", return_value=["broken"]), \
                patch.object(sys, "argv", ["package_skill.py", "--verify", "--output", str(out)]), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(package_skill.main(), 1)
        self.assertEqual(out.read_bytes(), b"old release")
        self.assertEqual(list(self.root.iterdir()), [out])

    def test_manifest_excludes_local_files(self):
        for rel in package_skill.collect(ROOT):
            dest = self.root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / rel, dest)
        for name in ("tools/.env", "tools/private.json", "tools/helpers.local.py",
                     "skills/ecom-prompt-sop/references/_corpus/.entries.lock"):
            (self.root / name).touch()
        self.assertEqual(package_skill.collect(self.root), package_skill.collect(ROOT))
        self.assertIn("tools/storage.py", package_skill.collect(self.root))


class Review(Sandbox):
    @unittest.skipUnless(check_image.HAS_PIL, "Pillow required")
    def test_histogram_matches_sorted_coordinates(self):
        bg = (255, 255, 255)
        image = check_image.Image.new("RGB", (63, 41), bg)
        self.assertEqual(check_image.foreground_bounds(image, bg), (None, 0))
        image.putpixel((3, 4), (0, 0, 0))
        self.assertEqual(check_image.foreground_bounds(image, bg), ((3, 4, 3, 4), 1))
        points = {(x, y) for x in range(63) for y in range(41) if (x * 7 + y) % 3} | {(3, 4)}
        for point in points:
            image.putpixel(point, (0, 0, 0))
        xs, ys = (sorted(coords) for coords in zip(*points))
        cut = max(1, int(len(points) * check_image.BBOX_TRIM))
        self.assertEqual(check_image.foreground_bounds(image, bg),
                         ((xs[cut], ys[cut], xs[-cut], ys[-cut]), len(points)))

    def test_truncated_png_does_not_abort_batch(self):
        image = self.root / "short.png"
        image.write_bytes(b"\x89PNG\r\n\x1a\n")
        p = run("check_image.py", image, self.root / "missing.png", "--json")
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual([item["verdict"] for item in json.loads(p.stdout)], ["fail", "error"])

    def test_strict_rejects_skipped_text_check(self):
        path = self.root / "test.png"
        path.touch()
        with patch.object(check_image, "HAS_PIL", True), \
                patch.object(check_image, "analyze", return_value=([{"status": "skipped"}], {})), \
                patch.object(sys, "argv", ["check_image.py", str(path), "--strict", "--json"]), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(check_image.main(), 1)

    def test_bind_card_to_one_image(self):
        card = fidelity_score.template()
        card["answers"] = {k: "same" for k in card["answers"]}
        image = self.root / "test.png"
        for recorded, images, passed in [
            ("", [image], False), (str(image), [image], True),
            (str(image), [image, "b.png"], False),
            (str(self.root / "old/test.png"), [image], False),
        ]:
            with self.subTest(recorded=recorded, images=images):
                card["image_generated"] = recorded
                self.assertEqual(check_image.review_gate(images, self.write("card.json", card))["passed"], passed)

    def test_bad_defects_return_input_error(self):
        card = fidelity_score.template()
        card["answers"] = {k: "same" for k in card["answers"]}
        for bad in (["oops"], {}, [{"code": "ARTIFACT", "evidence": 1}]):
            p = run("fidelity_score.py", self.write("card.json", dict(card, defects=bad)))
            self.assertEqual(p.returncode, 2)
            self.assertNotIn("Traceback", p.stderr)

    def test_ocr_only_explicit_none_confirms_no_text(self):
        path = self.root / "stub"
        path.write_bytes(b"GIF89a")
        for content in ("", None, ["a"], "图中看不清", "NONE", "促销"):
            body = {"choices": [{"message": {"content": content}}]}
            with self.subTest(content=content), patch.dict(os.environ, DEEPSEEK_API_KEY="test"), \
                    patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(body).encode())):
                lines, err = check_image.vision_ocr(path, allow_ocr=True)
                self.assertEqual(bool(err), content not in ("NONE", "促销"))
                self.assertEqual(lines, ["促销"] if content == "促销" else [])


if __name__ == "__main__":
    unittest.main()
