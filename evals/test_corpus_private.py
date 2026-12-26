"""Private corpus regressions. The CLI and both data directories live in a sandbox."""
import json
import os
import shutil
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
import corpus


class PrivateCorpus(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "本机数据"
        self.private = self.home / "corpus/entries.jsonl"
        self.db = self.private.with_name(".entries.sqlite3")
        self.script = self.root / "project/tools/corpus.py"
        self.script.parent.mkdir(parents=True)
        for name in ("corpus.py", "storage.py"):
            shutil.copyfile(TOOLS / name, self.script.parent / name)
        self.public = self.root / "project/skills/ecom-prompt-sop/references/_corpus/entries.jsonl"
        self.public.parent.mkdir(parents=True)
        self.cup = dict(id="c001", title="正面", prompt="保温杯", score=8)
        self.lipstick = dict(id="c002", title="白底主图", prompt="口红", score=8)
        self.public.write_text(corpus._serialize([self.cup, self.lipstick]), encoding="utf8")
        self.prompt = self.root / "提示词.txt"
        self.prompt.write_text("内部文案 白底主图", encoding="utf8")
        self.add = ["add", "--title", "本机样本", "--prompt-file", self.prompt, "--image", "本机路径"]

    def cli(self, *args, code=0):
        p = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(self.script), *map(str, args)],
                           cwd=self.root, capture_output=True, encoding="utf8", timeout=15,
                           env={**os.environ, "ECOM_PROMPT_HOME": str(self.home)})
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        return p.stdout

    def test_public_read_only_and_db_isolation(self):
        before = self.public.read_bytes()
        self.assertIn("c001", self.cli("list"))
        self.assertFalse(self.home.exists())
        self.assertIn("p001", self.cli(*self.add))
        self.cli(*self.add, "--id", "c001", code=2)
        self.assertEqual(self.public.read_bytes(), before)
        self.assertEqual(list(self.public.parent.iterdir()), [self.public])
        self.assertEqual(json.loads(self.private.read_text("utf8"))["image"], "本机路径")
        self.assertEqual([line.split()[0] for line in self.cli("list").splitlines()], ["p001", "c001", "c002"])
        self.assertEqual(json.loads(self.cli("export-jsonl"))["id"], "p001")
        independent = self.root / "separate.db"
        self.assertIn("c001", self.cli(*self.add, "--db", independent))
        self.assertEqual(len(self.cli("list", "--db", independent).splitlines()), 1)
        self.cli(*self.add, "--db", self.public.with_name(".entries.sqlite3"), code=2)
        self.assertEqual(list(self.public.parent.iterdir()), [self.public])

    def test_migration_preview_repeat_and_conflict(self):
        source = self.root / "legacy.jsonl"
        row = dict(self.cup, id="c023", image="原图路径", extension=["保留扩展字段"])
        source.write_text(corpus._serialize([self.cup, row]), encoding="utf-8-sig")
        before = source.read_bytes()
        self.assertEqual(json.loads(self.cli("migrate", source))["added"], 2)
        self.assertFalse(self.home.exists())
        self.assertEqual(json.loads(self.cli("migrate", source, "--apply"))["added"], 2)
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(self.cli("list").count("c001"), 1)
        self.assertEqual(json.loads(self.cli("migrate", source, "--apply"))["skipped"], 2)
        self.assertEqual(list(corpus.iter_entries(self.private)), [self.cup, row])
        current = self.private.read_bytes()
        last = self.cli("export-jsonl", "--last-good")
        for bad in ("", "  \n", "{", corpus._serialize([self.lipstick, dict(row, title="冲突")])):
            source.write_text(bad, encoding="utf8")
            self.cli("migrate", source, "--apply", code=2)
            self.assertEqual(self.private.read_bytes(), current)
            self.assertEqual(self.cli("export-jsonl", "--last-good"), last)

    def test_small_migration_only_decodes_matching_and_added_rows(self):
        from argparse import Namespace

        self.private.parent.mkdir(parents=True)
        existing = [dict(self.cup, id=str(i)) for i in range(200)]
        self.private.write_text(corpus._serialize(existing), encoding="utf8")
        source = self.root / "delta.jsonl"
        args = Namespace(source=source, db=None, legacy_db=False, apply=True)
        source.write_text(corpus._serialize([existing[90], self.lipstick]), encoding="utf8")
        with patch.multiple(corpus, ENTRIES=self.private, CORPUS_DIR=self.private.parent):
            with corpus.database():
                pass
            with patch.object(corpus.json, "loads", wraps=corpus.json.loads) as decode:
                report = corpus.migrate(args)
                self.assertEqual((report["added"], report["skipped"]), (1, 1))
                self.assertLessEqual(decode.call_count, 4)
            snapshot = self.private.read_bytes()
            source.write_text(corpus._serialize([self.cup, dict(existing[60], title="冲突")]), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "同编号"):
                corpus.migrate(args)
            self.assertEqual(self.private.read_bytes(), snapshot)
            self.assertEqual(list(corpus.read_corpus()), existing + [self.lipstick])
            self.assertTrue(corpus.health()["ok"])

    def test_old_index_read_only_when_legacy_file_is_broken(self):
        old = self.root / "old.db"
        self.cli("import-jsonl", self.public, "--db", old)
        mirror = self.public.with_name(".entries.sqlite3")
        shutil.copyfile(old, mirror)
        before = mirror.read_bytes()
        self.public.write_text("bad", encoding="utf8")
        self.assertEqual(json.loads(self.cli("migrate", "--legacy-db"))["added"], 2)
        self.assertFalse(self.home.exists())
        self.cli("migrate", "--legacy-db", "--apply")
        self.assertEqual(list(corpus.iter_entries(self.private)), [self.cup, self.lipstick])
        self.assertEqual(mirror.read_bytes(), before)
        self.assertEqual(self.public.read_text("utf8"), "bad")

    def test_bad_input_does_not_replace_snapshot_and_recover_is_opt_in(self):
        self.cli(*self.add)
        saved = self.private.read_bytes()
        for bad in (b"", b" \n\t", b"{"):
            self.private.write_bytes(bad)
            self.cli("list", code=2)
            self.cli(*self.add, code=2)
            self.cli("reindex", code=2)
            self.assertFalse(json.loads(self.cli("health", code=1))["ok"])
            self.assertEqual(json.loads(self.cli("export-jsonl", "--last-good")), json.loads(saved))
            self.assertFalse(json.loads(self.cli("recover"))["applied"])
            self.assertEqual(self.private.read_bytes(), bad)
        report = json.loads(self.cli("recover", "--apply"))
        self.assertEqual(Path(report["backup"]).read_bytes(), b"{")
        self.assertEqual(self.private.read_bytes(), saved)
        self.private.unlink()
        self.cli("list", code=2)
        self.cli("recover", "--apply")
        self.assertEqual(self.private.read_bytes(), saved)
        self.assertTrue(json.loads(self.cli("health"))["ok"])

    def test_first_run_empty_file_allows_initialization(self):
        self.private.parent.mkdir(parents=True)
        self.private.touch()
        self.assertTrue(json.loads(self.cli("health"))["ok"])
        self.assertIn("c001", self.cli("list"))
        self.private.write_bytes(b" \n\t")
        self.assertIn("p001", self.cli(*self.add))
        self.assertEqual(json.loads(self.cli("health"))["count"], 1)
        self.private.write_bytes(b" \n\t")
        self.cli(*self.add, code=2)
        self.assertEqual(json.loads(self.cli("export-jsonl", "--last-good"))["id"], "p001")

    def test_external_edit_same_length_same_mtime_and_previous(self):
        self.cli("migrate", "--apply")
        st = self.private.stat()
        edited = self.private.read_bytes().replace("保温杯".encode(), "不锈锅".encode())
        self.private.write_bytes(edited)
        os.utime(self.private, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertEqual((self.private.stat().st_size, self.private.stat().st_mtime_ns),
                         (st.st_size, st.st_mtime_ns))
        self.cli("health", code=1)
        self.cli(*self.add)
        self.assertEqual(next(corpus.iter_entries(self.private))["prompt"], "不锈锅")
        self.cli("search", "--query", "保温杯", code=1)
        self.assertIn("c001", self.cli("search", "--query", "不锈锅"))
        self.assertEqual(self.private.with_name("previous.jsonl").read_bytes(), edited)
        now = self.private.read_bytes()
        self.assertEqual(json.loads(self.cli("recover", "--previous"))["count"], 2)
        self.assertEqual(self.private.read_bytes(), now)
        report = json.loads(self.cli("recover", "--previous", "--apply"))
        self.assertEqual(self.private.read_bytes(), edited)
        self.assertEqual(Path(report["backup"]).read_bytes(), now)
        self.assertTrue(json.loads(self.cli("health"))["ok"])

    def test_append_reuses_exact_source_bytes_and_only_decodes_new_rows(self):
        self.private.parent.mkdir(parents=True)
        entries = [dict(self.cup, id=f"old{i}", extension={"index": i}) for i in range(120)]
        content = "\r\n\r\n".join(json.dumps(row, ensure_ascii=False, separators=(",", ":"))
                                 for row in entries).encode("utf-8-sig")
        self.private.write_bytes(content)
        new = dict(self.lipstick, id="new")
        with patch.multiple(corpus, ENTRIES=self.private, CORPUS_DIR=self.private.parent):
            with corpus.database():
                pass
            with patch.object(corpus.json, "loads", wraps=corpus.json.loads) as decode:
                self.assertEqual(corpus.add_entry(new), ("new", 121))
                self.assertLessEqual(decode.call_count, 1)
            self.assertEqual(self.private.with_name("previous.jsonl").read_bytes(), content)
            self.assertEqual(self.private.read_bytes(), content + b"\n" + corpus._serialize([new]).encode())
            self.assertEqual(list(corpus.read_corpus()), entries + [new])
            self.assertTrue(corpus.health()["ok"])
            with closing(sqlite3.connect(self.db)) as db:
                source = db.execute("SELECT value FROM corpus_meta WHERE key='source'").fetchone()[0]
                self.assertEqual(source, corpus._stamp())

    def test_concurrent_external_edit_cancels_append_without_publishing_or_losing_mirror(self):
        self.cli(*self.add)
        old = self.private.read_bytes()
        changed = old.replace("内部".encode(), "外部".encode())
        self.assertNotEqual(old, changed)
        insert = corpus._insert

        def edit(db, row):
            insert(db, row)
            self.private.write_bytes(changed)

        with (patch.multiple(corpus, ENTRIES=self.private, CORPUS_DIR=self.private.parent),
              patch.object(corpus, "_insert", side_effect=edit),
              self.assertRaisesRegex(ValueError, "变化")):
            corpus.add_entry(dict(self.cup, id="new"))
        self.assertEqual(self.private.read_bytes(), changed)
        self.assertFalse(self.private.with_name("previous.jsonl").exists())
        self.assertEqual(json.loads(self.cli("export-jsonl", "--last-good")), json.loads(old))
        self.assertEqual(list(self.private.parent.glob(".*.tmp")), [])

    def test_append_verifies_staged_files_before_replacing_either_copy(self):
        self.cli(*self.add)
        self.cli(*self.add)
        previous = self.private.with_name("previous.jsonl")
        before = self.private.read_bytes(), previous.read_bytes()
        copy = corpus._copy_prefix

        def corrupt(output, backup, stamp, digest):
            copy(output, backup, stamp, digest)
            if damage == "backup":
                backup.write_bytes(b"broken")
            else:
                output.write(b"broken")

        with patch.multiple(corpus, ENTRIES=self.private, CORPUS_DIR=self.private.parent), \
                patch.object(corpus, "_copy_prefix", side_effect=corrupt):
            for damage in ("backup", "output"):
                with self.subTest(damage=damage), self.assertRaisesRegex(ValueError, "校验"):
                    corpus.add_entry(dict(self.cup, id="new"))
                self.assertEqual((self.private.read_bytes(), previous.read_bytes()), before)
                self.assertTrue(corpus.health()["ok"])
                self.assertEqual(list(self.private.parent.glob(".*.tmp")), [])

    def test_late_invalid_import_rolls_back_rows_and_full_text_index(self):
        independent = self.root / "independent.db"
        self.cli("import-jsonl", self.public, "--db", independent)
        path = self.root / "bulk.jsonl"
        rows = [dict(self.cup, id=f"item-{i}", prompt=f"独立样本 {i}") for i in range(300)]
        for bad in ["{", json.dumps(self.cup), json.dumps(rows[0])]:
            path.write_text(corpus._serialize(rows) + bad, encoding="utf8")
            self.cli("import-jsonl", path, "--db", independent, code=2)
            self.assertEqual(list(corpus.read_corpus(independent)), [self.cup, self.lipstick])
            self.assertEqual(list(corpus.read_corpus(independent, "独立")), [])
            self.assertTrue(corpus.health(independent)["ok"])

    def test_foreign_mirror_cannot_be_used_as_standalone_db(self):
        self.cli(*self.add)
        other = self.root / "another-client"
        with patch.multiple(corpus, ENTRIES=other / "entries.jsonl", CORPUS_DIR=other):
            with self.assertRaisesRegex(ValueError, "同步库"):
                corpus.add_entry(dict(self.cup, id="other"), self.db)
        self.assertEqual(json.loads(self.cli("health"))["count"], 1)

    def test_restore_database_failure_never_overwrites_user_data(self):
        from argparse import Namespace
        self.cli(*self.add)
        self.cli(*self.add)
        before = self.private.read_bytes()
        with patch.multiple(corpus, ENTRIES=self.private, CORPUS_DIR=self.private.parent), \
                patch.object(corpus, "_insert", side_effect=sqlite3.OperationalError("full")):
            with self.assertRaisesRegex(sqlite3.OperationalError, "full"):
                corpus.recover(Namespace(apply=True, previous=True, db=None))
        self.assertEqual(self.private.read_bytes(), before)
        self.assertEqual(json.loads(self.cli("health"))["count"], 2)

    def test_recover_repairs_index_when_jsonl_is_unchanged(self):
        self.cli(*self.add)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("DELETE FROM sample_fts")
        self.cli("recover", "--apply")
        self.assertTrue(json.loads(self.cli("health"))["ok"])

    def test_health_is_read_only(self):
        self.assertTrue(json.loads(self.cli("health"))["ok"])
        self.assertFalse(self.home.exists())
        self.cli(*self.add)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("DELETE FROM sample_fts")
        before = self.db.read_bytes()
        self.assertIn("索引", json.loads(self.cli("health", code=1))["error"])
        self.assertEqual(self.db.read_bytes(), before)
        self.cli("reindex")
        self.assertTrue(json.loads(self.cli("health"))["ok"])
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE sample_fts SET title='wrong'")
        self.assertIn("内容", json.loads(self.cli("health", code=1))["error"])

    def test_independent_import_default_source_and_atomic_validation(self):
        independent = self.root / "independent.db"
        self.cli(*self.add)
        self.cli("import-jsonl", "--db", independent)
        exported = self.cli("export-jsonl", "--db", independent)
        self.assertEqual(list(map(json.loads, exported.splitlines())), [self.cup, self.lipstick])
        bad = self.root / "bad.jsonl"
        for text in ("", "\n\t", corpus._serialize([dict(self.cup, id="x")]) + "{"):
            bad.write_text(text, encoding="utf8")
            self.cli("import-jsonl", bad, "--db", independent, code=2)
            self.assertEqual(self.cli("export-jsonl", "--db", independent), exported)

    def test_subject_category_scenario_and_hard_negatives(self):
        self.cli(*self.add, "--subject", "背包", "--category", "箱包", "--scenario", "首图")
        for query in ("保温杯 白底主图", "保温杯白底主图", "白底主图 保温杯"):
            rows = json.loads(self.cli("search", "--query", query, "--json"))
            self.assertEqual([r["entry"]["id"] for r in rows], ["c001"])
        args = ["--query", "白底主图", "--category", "箱包", "--scenario", "首图"]
        self.assertIn("内部文案", self.cli("fewshot", *args, "--subject", "背包"))
        self.cli("search", *args, "--subject", "口红", code=1)
        self.cli("search", "--query", "白底主图", "--category", "美妆", code=1)
        self.cli("search", "--query", "白底主图", "--scenario", "详情页", code=1)
        self.cli("fewshot", "--query", "手机壳 白底主图", code=1)
        self.assertIn("p001", self.cli("search", "--query", "背包"))
        for query in ("白底 主图", "商品主图", "白底 纯白背景", "白底 无水印"):
            self.assertIn("c002", self.cli("search", "--query", query))

    def test_jsonl_fallback_identical_retrieval(self):
        self.cli("migrate", "--apply")
        with patch.multiple(corpus, PUBLIC=self.public, ENTRIES=self.private, CORPUS_DIR=self.private.parent):
            query = "保温杯 白底主图"
            normal = corpus.search(corpus.read_corpus(query=query, include_public=True), query)
            with patch.object(corpus, "database", side_effect=sqlite3.OperationalError("no such module: fts5")), \
                    patch("sys.stderr"):
                fallback = corpus.search(corpus.read_corpus(query=query, include_public=True), query)
            self.assertEqual(normal, fallback)
            self.assertEqual([row["id"] for _, row in normal], ["c001"])


if __name__ == "__main__":
    unittest.main()
