"""离线验证 SQLite 迁移、评分卡内容绑定和任务恢复。"""
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import check_image
import corpus
import fidelity_score
import batch
import storage


class LocalCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / "tasks.sqlite3"

    def call(self, script, *args, expected=0):
        p = subprocess.run([sys.executable, "-I", "-X", "utf8", str(TOOLS / script), *map(str, args)],
                           cwd=self.root, capture_output=True, encoding="utf8", timeout=20,
                           env={**os.environ, "DEEPSEEK_API_KEY": ""})
        self.assertEqual(p.returncode, expected, p.stdout + p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        return p.stdout

    def write(self, name, obj):
        path = self.root / name
        path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf8")
        return path


class CorpusDatabase(LocalCase):
    def setUp(self):
        super().setUp()
        self.path = self.root / "entries.jsonl"
        ctx = patch.multiple(corpus, CORPUS_DIR=self.root, ENTRIES=self.path)
        ctx.start()
        self.addCleanup(ctx.stop)
        self.data = [
            dict(id="a", title="保温杯", prompt="纯白背景 SKU-12", tags=["白底"], extra="扩展字段"),
            dict(id="b", title="水杯", prompt="木桌", tags=["C_1"], score=8),
        ]
        corpus.save(self.data)

    def test_default_fts_preserves_ranking_and_edits(self):
        original = self.path.read_bytes()
        with corpus.database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM sample_fts WHERE sample_fts MATCH '保温'").fetchone(), (1,))
        for query in ("保温杯", "杯", "白底", "sku-12", "C_1", '"OR" *', "不存在"):
            self.assertEqual(corpus.search(corpus.read_corpus(query=query), query), corpus.search(self.data, query))
        self.assertEqual(original, self.path.read_bytes())
        corpus.save(self.data[:1])
        self.assertEqual(list(corpus.read_corpus()), self.data[:1])
        self.path.write_text("bad", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "第 1 行"):
            list(corpus.read_corpus())
        with corpus.database(recover=True) as db:
            self.assertEqual(list(corpus._rows(db)), self.data[:1])

    def test_query_term_scoring_matches_full_token_intersection(self):
        self.assertEqual(corpus.tokenize(" 水杯-型号 SKU-12 A c_1 _x 冰，水！"),
                         {"水", "杯", "水杯", "型", "号", "型号", "sku-12", "c_1", "_x", "冰"})
        fields = ["水杯 水杯 保温", "SKU-12 / SKU-123 xsku-12 A_a x-y_ C_1", "水，杯", "杯垫",
                  "Kx Kx İB", "水_杯。A", "水杯abc杯垫", "杯水"*200, "混合 _- -_"]
        queries = ["水杯", "水", "杯垫", "sku-12", "x-y", "a_a C_1", "kx", "_- -_", "保温杯 SKU-12",
                   "".join(chr(0x4e00 + i) for i in range(100)) + "水杯"]
        for query in queries:
            terms = corpus.tokenize(query)
            for i, text in enumerate(fields):
                title, tags = fields[i-1], fields[i-2]
                item = {"title": title, "prompt": text, "tags": [tags]}
                expected = sum(weight * len(terms & corpus.tokenize(field)) for weight, field in
                               ((3, title), (2, tags), (1, text)))
                if expected and query in title:
                    expected += 6
                self.assertEqual(corpus.score_entry(item, terms, query), expected, (query, item))

    def test_common_queries_do_not_retokenize_candidates_and_keep_tie_order(self):
        items = [dict(self.data[0], id=str(i), title="水杯", prompt="SKU-12 水杯"*10) for i in range(30)]
        corpus.save(items)
        for q in ("水杯", "水杯 SKU-12", "白底"):
            fetched = list(corpus.read_corpus(query=q))
            self.assertEqual(fetched, items)
            with patch.object(corpus, "tokenize", wraps=corpus.tokenize) as tokenize:
                hits = corpus.search(fetched, q, 5)
                self.assertEqual([row for _, row in hits], items[:5])
                self.assertEqual(tokenize.call_count, 1)

    def test_mirror_failure_rolls_back_fts_and_data(self):
        before = self.path.read_bytes()
        self.assertEqual(list(corpus.read_corpus()), self.data)
        with patch("os.replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            corpus.add_entry(dict(id="new", title="测试", prompt="桌面"))
        self.assertEqual(self.path.read_bytes(), before)
        with corpus.database() as db:
            self.assertEqual(list(corpus._rows(db)), self.data)
            self.assertEqual(list(corpus._rows(db, "测试")), [])

    def test_import_export_duplicate_transaction(self):
        self.call("corpus.py", "import-jsonl", self.path, "--db", self.db)
        corpus.save([dict(self.data[0], id="new"), self.data[1]])
        self.call("corpus.py", "--db", self.db, "import-jsonl", self.path, expected=2)
        exported = self.call("corpus.py", "export-jsonl", "--db", self.db)
        self.assertEqual(list(map(json.loads, exported.splitlines())), self.data)
        hits = self.call("corpus.py", "--db", self.db, "search", "--query", "SKU-12", "--json")
        self.assertEqual(json.loads(hits)[0]["entry"], self.data[0])
        self.assertIn("木桌", self.call("corpus.py", "fewshot", "--db", self.db, "--query", "木桌"))
        self.call("batch.py", "status", "--db", self.db, expected=2)

    def test_independent_db_writes_and_search(self):
        prompt = self.root / "p.txt"
        prompt.write_text("杯身保持哑光", encoding="utf8")
        self.call("corpus.py", "add", "--db", self.db, "--title", "水杯", "--prompt-file", prompt)
        self.assertEqual(list(corpus.read_corpus(self.db, "哑光"))[0]["id"], "c001")
        self.assertEqual(corpus.load(), self.data)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            db.execute("INSERT INTO sample_fts(sample_fts) VALUES('integrity-check')")

    def test_missing_fts5_preserves_legacy_path(self):
        original = self.path.read_bytes().replace(b"\n", b"\r\n").rstrip(b"\r\n")
        self.path.write_bytes(original)
        with patch("corpus.database", side_effect=sqlite3.OperationalError("no such module: fts5")), \
                patch("sys.stderr"):
            self.assertEqual(list(corpus.read_corpus()), self.data)
            self.assertEqual(corpus.add_entry(dict(id=None, title="保温杯", prompt="第三条")), ("c003", 3))
        self.assertEqual(len(list(corpus.read_corpus())), 3)
        self.assertEqual((self.root / "previous.jsonl").read_bytes(), original)
        self.assertTrue(self.path.read_bytes().startswith(original + b"\n"))


class Binding(LocalCase):
    def setUp(self):
        super().setUp()
        self.image = self.root / "杯.png"
        self.image.write_bytes(b"content A")
        self.card = fidelity_score.template()
        self.card.update(image_generated=str(self.image), answers={q: "same" for q in self.card["answers"]})

    def test_legacy_migration_and_same_path_change(self):
        path = self.write("old.json", self.card)
        original = path.read_bytes()
        self.assertTrue(check_image.review_gate([self.image], path)["passed"])
        self.assertFalse(check_image.review_gate([self.image], path, require_hash=True)["passed"])
        card = json.loads(self.call("fidelity_score.py", path, "--bind-image", self.image))
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(card["image_sha256"], hashlib.sha256(b"content A").hexdigest())
        bound = self.write("new.json", card)
        self.assertTrue(check_image.review_gate([self.image], bound, require_hash=True)["passed"])
        self.image.write_bytes(b"content B")
        self.assertFalse(check_image.review_gate([self.image], bound)["passed"])
        self.assertFalse(json.loads(self.call("fidelity_score.py", bound, "--json", expected=1))["verified"])
        self.call("fidelity_score.py", bound, "--bind-image", self.image, expected=2)

    def test_template_and_malformed_hash(self):
        template = json.loads(self.call("fidelity_score.py", "--template", "--image", self.image))
        self.assertEqual(template["image_sha256"], hashlib.sha256(self.image.read_bytes()).hexdigest())
        for value in ("", None, "g" * 64, 0, "f" * 63):
            path = self.write("malformed.json", dict(self.card, image_sha256=value))
            self.assertFalse(check_image.review_gate([self.image], path)["passed"])

    @unittest.skipUnless(check_image.HAS_PIL, "Pillow required")
    def test_cli_checks_image_hash(self):
        image = check_image.Image.new("RGB", (1600, 1600), "white")
        image.paste((25, 60, 70), (80, 80, 1520, 1520))
        image.save(self.image)
        card = self.write("review.json", fidelity_score.bind_image(self.card, self.image))
        args = ("check-output", self.image, "--platform", "amazon", "--require-review", card, "--require-hash")
        first = json.loads(self.call("cli.py", *args))
        self.assertTrue(first["report"]["review_gate"]["binding"]["verified"])
        image.putpixel((300, 300), (42, 85, 73))
        image.save(self.image)
        again = json.loads(self.call("cli.py", *args, expected=1))
        self.assertFalse(again["report"]["review_gate"]["passed"])
        self.assertIn("SHA-256", again["report"]["review_gate"]["reason"])


class Queue(LocalCase):
    def setUp(self):
        super().setUp()
        self.query = dict(id="cup", command="query-atom", args=["--category", "杯壶", "--limit", "1"])
        self.check = dict(id="prompt", command="validate-prompt", args=["--file", "p.txt"],
                          max_attempts=2, retry_delay=0)

    def command(self, *args, expected=0):
        return json.loads(self.call("batch.py", "--db", self.db, *args, expected=expected))

    def test_resume_skips_success_and_retries_failed(self):
        path = self.write("清单.json", [self.query, self.check])
        first = self.command("run", path, "--limit", 1)
        self.assertEqual(first["counts"], {"succeeded": 1, "pending": 1})
        second = self.command("resume", path, "--results", expected=1)
        self.assertEqual((second["enqueued"], second["executed"]), (0, 1))
        self.assertEqual(second["jobs"][0]["output"]["hits"][0]["atom"], "a21")
        self.assertEqual([h["verdict"] for h in second["jobs"][1]["history"]], ["input_error"])
        self.assertEqual(self.command("resume", expected=1)["executed"], 0)
        self.assertEqual(self.command("resume", "--retry-failed", expected=1)["executed"], 1)
        (self.root / "p.txt").write_text("纯白背景，瓶身直立", encoding="utf8")
        done = self.command("resume", "--results")
        self.assertEqual(done["counts"], {"succeeded": 2})
        self.assertEqual(done["executed"], 1)
        self.assertEqual(len(done["jobs"][0]["history"]), 1)
        self.assertEqual(len(done["jobs"][1]["history"]), 3)
        self.assertEqual(self.command("run", path)["executed"], 0)

    def test_invalid_manifest_atomic_and_batches_by_path(self):
        for bad in (self.query, dict(self.check, command="shell"), dict(self.check, max_attempts=0),
                    dict(self.check, args="--file a"), dict(self.check, args=["--file", "p", "--selftest"])):
            self.command("enqueue", self.write("bad.json", [self.query, bad]), expected=2)
            self.assertEqual(self.command("status")["total"], 0)
        first = self.command("enqueue", self.write("ok.json", self.query))
        other = self.command("enqueue", self.write("other.json", [self.check, dict(self.query, timeout=1)]))
        self.assertNotEqual(first["batch_id"], other["batch_id"])
        self.assertEqual(self.command("status")["total"], 3)

    def test_abrupt_exit_and_single_runner(self):
        self.command("enqueue", self.write("q.json", [self.query]))
        # 模拟领取事务已提交，但还未来得及写入结果的进程退出。
        with closing(sqlite3.connect(self.db)) as db:
            db.row_factory = sqlite3.Row
            self.assertEqual(batch.claim(db)[0]["state"], "running")
        with storage.writer_lock(Path(str(self.db) + ".lock")):
            self.command("resume", expected=2)
            self.assertEqual(self.command("status")["counts"], {"running": 1})
        job = self.command("resume", "--results")["jobs"][0]
        self.assertEqual([a["state"] for a in job["history"]], ["interrupted", "succeeded"])
        self.assertEqual(job["attempts"], 1)

    def test_jsonl_compose_and_score(self):
        self.write("slots.json", {"subject": "保温杯", "constraints": ["保留杯盖"]})
        card = fidelity_score.template()
        card["answers"] = {k: "same" for k in card["answers"]}
        self.write("card.json", card)
        path = self.root / "tasks.jsonl"
        items = [dict(id="a", command="compose-prompt", args=["slots.json", "--check", "--rules"]),
                 dict(id="b", command="score-card", args=["card.json"])]
        path.write_text("\n".join(map(json.dumps, items)), encoding="utf-8-sig")
        done = self.command("run", path, "--results")
        self.assertIn("保温杯", done["jobs"][0]["output"]["prompt"])
        self.assertTrue(done["jobs"][1]["output"]["verified"])

    def test_timeout_scheduling_and_ocr_default(self):
        spec = dict(command="check-output", args=["a.png", "--platform", "amazon"], cwd=str(self.root),
                    timeout=1, max_attempts=3, retry_delay=3)
        with patch.dict(os.environ, DEEPSEEK_API_KEY="not-a-key"), \
                patch("subprocess.run", side_effect=subprocess.TimeoutExpired("check", 1)) as runner:
            result = batch.execute(spec, False)
            self.assertNotIn("DEEPSEEK_API_KEY", runner.call_args.kwargs["env"])
            self.assertEqual(result[0], -1)
            self.assertFalse(result.transient)
        result = batch.Result(1, None, "服务限流", "system_error", transient=True)
        self.command("enqueue", self.write("q.json", [dict(self.query, retry_delay=3)]))
        with closing(sqlite3.connect(self.db)) as db, patch("batch.time.time", return_value=100) as now:
            db.row_factory = sqlite3.Row
            for attempt, wait in enumerate((3, 6), 1):
                job, _ = batch.claim(db)
                self.assertEqual(job["attempts"], attempt)
                batch.finish(db, job, spec, result)
                self.assertEqual(batch.claim(db), (None, wait))
                now.return_value += wait
            batch.finish(db, batch.claim(db)[0], spec, result)
            self.assertEqual(batch.status(db)["counts"], {"failed": 1})


if __name__ == "__main__":
    unittest.main()
