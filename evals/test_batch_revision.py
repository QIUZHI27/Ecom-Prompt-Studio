"""临时库中验证各批次、版本和验收结论。所有在线响应均模拟。"""
import argparse
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import batch


class QueueRevisions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        # 队列会解析清单绝对路径，测试也须展开 Windows 临时目录的 8.3 短名。
        self.root = Path(temp.name).resolve(strict=True)
        self.db = self.root / "queue.db"
        self.source = self.root / "p.txt"
        self.source.write_text("杯身通体白色", encoding="utf8")
        self.text = dict(id="cup", command="validate-prompt", args=["--file=p.txt"], retry_delay=0)
        self.image = dict(id="cup", command="check-output", args=["--platform", "amazon", "cup.png"])

    def call(self, *args, expected=0):
        proc = subprocess.run([sys.executable, "-I", "-X", "utf8", str(TOOLS / "batch.py"),
                               "--db", self.db, *args], cwd=self.root, timeout=15,
                              capture_output=True, encoding="utf8", env={**os.environ, "DEEPSEEK_API_KEY": ""})
        self.assertEqual(proc.returncode, expected, proc.stdout + proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        return json.loads(proc.stdout)

    def manifest(self, *tasks):
        path = self.root / "tasks.json"
        path.write_text(json.dumps(tasks), encoding="utf8")
        return path

    def test_scope_respects_both_batch_and_manifest(self):
        extra = dict(self.text, id="other", args=["--file", "missing.txt"])
        self.call("enqueue", self.manifest(self.text, extra), "--batch-id", "A")
        b = self.call("run", self.manifest(self.text), "--batch-id", "B")
        self.assertEqual((b["executed"], b["batches"]), (1, {"B": 1}))
        self.assertIn("--batch-id", self.call("resume", expected=2)["error"])
        a = self.call("run", self.manifest(self.text), "--batch-id", "A")
        self.assertEqual((a["executed"], a["total"]), (1, 1))
        self.assertEqual(self.call("status")["counts"], {"pending": 1, "succeeded": 2})
        self.assertEqual(self.call("resume", "--all", expected=1)["executed"], 1)
        b = self.call("resume", "--batch-id", "B", "--results", "--retry-failed")
        self.assertEqual((b["executed"], len(b["jobs"][0]["history"])), (0, 1))
        self.assertEqual(self.call("run", self.manifest(self.text), "--batch-id", "A")["total"], 1)
        self.call("resume", "--batch-id", "unknown", expected=2)

    def test_bulk_prepare_single_commit_and_rollback_after_late_failure(self):
        path = self.manifest(*(dict(self.text, id=str(i)) for i in range(12)))
        args = argparse.Namespace(manifest=path, batch_id="bulk", allow_ocr=False,
                                  retry_failed=False, results=False)
        with closing(sqlite3.connect(self.db)) as db, redirect_stdout(io.StringIO()):
            db.row_factory = sqlite3.Row
            batch.initialize(db, create=True)
            trace = []
            db.set_trace_callback(trace.append)
            self.assertEqual(batch.run_queue(db, args, False), 0)
            # 末尾的 status 另开一个只读事务。
            self.assertEqual(trace.count("COMMIT"), 2)
            original = db.execute("SELECT id,spec,fingerprint FROM jobs ORDER BY id").fetchall()
            self.assertEqual(len(original), 12)
            self.assertTrue(all(r["fingerprint"] for r in original))
        self.source.write_text("新版保温杯", encoding="utf8")
        self.manifest(self.text, dict(self.text, id="0"), dict(self.text, id="1"))
        with closing(sqlite3.connect(self.db)) as db, \
                patch.object(batch, "fingerprint", side_effect=["changed", OSError("read failed")]):
            db.row_factory = sqlite3.Row
            with self.assertRaisesRegex(OSError, "read failed"):
                batch.run_queue(db, args, False)
        with closing(sqlite3.connect(self.db)) as db:
            db.row_factory = sqlite3.Row
            self.assertEqual(db.execute("SELECT id,spec,fingerprint FROM jobs ORDER BY id").fetchall(), original)

    def test_status_is_read_only_single_snapshot_and_counts_all_batches(self):
        items = (self.text, dict(self.text, id="other"))
        path = self.manifest(*items)
        self.call("run", path, "--batch-id", "A", "--limit", "1")
        self.call("enqueue", path, "--batch-id", "B")
        before = self.db.read_bytes()
        with closing(sqlite3.connect(self.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            for name, expected in [(None, {"A": 2, "B": 2}), ("A", {"A": 2}), ("B", {"B": 2})]:
                output, sql = io.StringIO(), []
                db.set_trace_callback(sql.append)
                with redirect_stdout(output):
                    args = argparse.Namespace(batch_id=name, results=True)
                    self.assertEqual(batch.run_queue(db, args, False), 0)
                report = json.loads(output.getvalue())
                self.assertEqual(report["batches"], expected)
                self.assertEqual(report["total"], sum(expected.values()))
                self.assertEqual(report["verdicts"], {"passed": 1} if "A" in expected else {})
                self.assertEqual(report["counts"]["pending"], report["total"] - int("A" in expected))
                self.assertEqual(sum(len(row["history"]) for row in report["jobs"]), int("A" in expected))
                self.assertEqual(sum("GROUP BY" in stmt for stmt in sql), 1)
                self.assertEqual(sql.count("BEGIN"), 1)
                self.assertEqual(sql.count("COMMIT"), 1)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertIn("未找到批次", self.call("status", "--batch-id", "missing", expected=2)["error"])

    def test_jsonl_physical_lines_bom_and_line_numbers(self):
        path = self.root / "清单.jsonl"
        for bad in ("{", "null", json.dumps(self.text)):
            path.write_text("\n" + json.dumps(self.text) + "\n\n" + bad + "\n", encoding="utf-8-sig")
            self.assertIn("第 4 行", self.call("enqueue", path, expected=2)["error"])
            self.assertEqual(self.call("status")["total"], 0)
        odd = dict(self.text, id="分\u2028隔")
        path.write_text("\n" + json.dumps(odd, ensure_ascii=False) + "\n", encoding="utf-8-sig")
        self.assertEqual(self.call("enqueue", path, "--results")["jobs"][0]["id"], odd["id"])
        path.write_text("\n [\n" + json.dumps(self.text) + "\n]\n", encoding="utf-8-sig")
        self.assertEqual(self.call("enqueue", path)["enqueued"], 1)
        path.write_text("\n \t\n", encoding="utf8")
        self.assertIn("为空", self.call("enqueue", path, expected=2)["error"])
        path.write_bytes(json.dumps(self.text).encode() + b"\n\n\x83")
        self.assertIn("第 3 行", self.call("enqueue", path, expected=2)["error"])

    def test_module_helpers_keep_path_and_direct_claim_contract(self):
        spec = json.loads(batch.normalize(self.text, self.root)[1])
        self.assertEqual(list(batch.dependencies(spec)), [TOOLS / "cli.py", self.source, TOOLS / "slop_check.py"])
        self.call("enqueue", self.manifest(self.text), "--batch-id", "one")
        with closing(sqlite3.connect(self.db)) as db:
            db.row_factory = sqlite3.Row
            batch.select_jobs(db, "one")
            job, delay = batch.claim(db, batch.SCOPE)
            self.assertEqual((delay, job["id"], job["attempts"]), (0, "cup", 1))
            batch.finish(db, job, spec, batch.Result(0, {}, None, "passed"))
            self.assertEqual(batch.claim(db, batch.SCOPE), (None, 0))

    def test_invalid_stored_spec_returns_queue_error_without_partial_refresh(self):
        self.call("enqueue", self.manifest(self.text, dict(self.text, id="bad")))
        self.source.write_text("改稿", encoding="utf8")
        with closing(sqlite3.connect(self.db)) as db, db:
            previous = db.execute("SELECT fingerprint FROM jobs WHERE id='cup'").fetchone()
            spec = json.loads(db.execute("SELECT spec FROM jobs WHERE id='bad'").fetchone()[0])
        for invalid in [[], dict(spec, cwd="bad\0path"),
                        *({k: v for k, v in spec.items() if k != key}
                          for key in ("timeout", "retry_delay", "max_attempts"))]:
            with self.subTest(spec=invalid), closing(sqlite3.connect(self.db)) as db:
                with db:
                    db.execute("UPDATE jobs SET spec=? WHERE id='bad'", (json.dumps(invalid),))
                self.assertIn("bad", self.call("resume", "--workers", "2", expected=2)["error"])
                self.assertEqual(db.execute("SELECT fingerprint FROM jobs WHERE id='cup'").fetchone(), previous)
                self.assertEqual(db.execute("SELECT DISTINCT state,attempts FROM jobs").fetchall(), [("pending", 0)])
                self.assertEqual(db.execute("SELECT count(*) FROM attempts").fetchone()[0], 0)

    def test_old_completion_cannot_overwrite_a_new_claim(self):
        self.call("enqueue", self.manifest(self.text))
        with closing(sqlite3.connect(self.db)) as db:
            db.row_factory = sqlite3.Row
            first, _ = batch.claim(db)
            spec = json.loads(first["spec"])
            batch.finish(db, first, spec, batch.Result(1, None, "busy", "system_error", True))
            second, _ = batch.claim(db)
            self.assertEqual(second["attempts"], 2)
            with self.assertRaisesRegex(ValueError, "领取"):
                batch.finish(db, first, spec, batch.Result(0, {"stale": True}, None, "passed"))
            batch.finish(db, second, spec, batch.Result(0, {"ok": True}, None, "passed"))
            with self.assertRaisesRegex(ValueError, "领取"):
                batch.finish(db, second, spec, batch.Result(0, {"duplicate": True}, None, "passed"))
            job = batch.status(db, True)["jobs"][0]
            self.assertEqual(job["output"], {"ok": True})
            self.assertEqual([r["state"] for r in job["history"]], ["retry", "succeeded"])

    def test_scoped_dispatch_retries_in_order_without_rescanning_other_batches(self):
        self.call("enqueue", self.manifest(self.text), "--batch-id", "other")
        path = self.manifest(*(dict(self.text, id=k, retry_delay=2, args=["--file", k])
                               for k in ("z", "a", "b")))
        self.call("enqueue", path, "--batch-id", "this")
        seen = []

        def run(spec, online):
            seen.append(spec["args"][-1])
            if len(seen) == 1:
                return batch.Result(1, None, "busy", "system_error", True)
            return batch.Result(0, {"ok": True}, None, "passed")

        args = argparse.Namespace(limit=None, allow_ocr=False)
        with closing(sqlite3.connect(self.db)) as db, patch.object(batch, "execute", side_effect=run), \
                patch("batch.time.time", return_value=100) as clock, \
                patch("batch.time.sleep", side_effect=lambda n: setattr(clock, "return_value", clock.return_value + n)):
            db.row_factory = sqlite3.Row
            with db:
                batch.select_jobs(db, "this")
            sql = []
            db.set_trace_callback(sql.append)
            self.assertEqual(batch.drain(db, args), 4)
            self.assertEqual(seen, ["z", "a", "b", "z"])
            self.assertEqual(clock.return_value, 102)
            self.assertEqual(batch.status(db)["counts"], {"pending": 1, "succeeded": 3})
            claims = [s for s in sql if "ORDER BY ready" in s]
            self.assertTrue(claims)
            plan = [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + claims[0])]
            self.assertTrue(any("selected_ready" in step for step in plan), plan)
            self.assertFalse(any("TEMP B-TREE" in step for step in plan), plan)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)

    def test_workers_overlap_but_only_scheduler_touches_queue_and_hashes(self):
        files = [self.root / f"{i}.txt" for i in range(4)]
        for path in files:
            path.write_text("白色", encoding="utf8")
        tasks = [dict(self.text, id=p.stem, args=["--file", p.name]) for p in files]
        self.call("enqueue", self.manifest(*tasks))
        started = threading.Barrier(2, timeout=4)
        coordinator = threading.get_ident()
        seen = []
        original = batch.fingerprint

        def track(*args, **kwargs):
            self.assertEqual(threading.get_ident(), coordinator)
            return original(*args, **kwargs)

        def run(spec, online):
            self.assertFalse(online)
            self.assertNotEqual(threading.get_ident(), coordinator)
            key = spec["args"][-1]
            seen.append(key)
            started.wait()
            if key == "0.txt":
                files[0].write_text("改稿", encoding="utf8")
            return batch.Result(0, {"file": key}, None, "passed")

        with closing(sqlite3.connect(self.db)) as db, patch.object(batch, "execute", side_effect=run), \
                patch.object(batch, "fingerprint", side_effect=track):
            db.row_factory = sqlite3.Row
            batch.select_jobs(db, None)
            self.assertEqual(batch.drain(db, argparse.Namespace(limit=2, workers=2, allow_ocr=False)), 2)
            self.assertCountEqual(seen, ["0.txt", "1.txt"])
            jobs = batch.status(db, True)["jobs"]
            self.assertEqual([j["state"] for j in jobs], ["failed", "succeeded", "pending", "pending"])
            self.assertEqual([len(j["history"]) for j in jobs], [1, 1, 0, 0])
            self.assertIsNone(jobs[0]["output"])
            self.assertEqual(jobs[1]["output"], {"file": "1.txt"})
        report = self.call("resume", "--workers", "2", "--results")
        self.assertEqual((report["executed"], report["verdicts"]), (3, {"passed": 4}))
        self.assertEqual(self.call("resume", "--workers", "2")["executed"], 0)

    def test_workers_real_cli_limit_scope_errors_and_ocr_exclusion(self):
        path = self.manifest(self.text, dict(self.text, id="bad", args=["--file", "absent.txt"]),
                             dict(self.text, id="later"))
        for options in (["0"], ["9"], ["2", "--allow-ocr"]):
            self.assertIn("--workers", self.call("run", path, "--workers", *options, expected=2)["error"])
        self.assertFalse(self.db.exists())
        self.call("enqueue", path, "--batch-id", "keep")
        report = self.call("run", path, "--batch-id", "run", "--workers", "3",
                           "--limit", "2", "--results", expected=1)
        self.assertEqual((report["enqueued"], report["executed"]), (3, 2))
        self.assertEqual(report["counts"], {"failed": 1, "pending": 1, "succeeded": 1})
        self.assertEqual([j["id"] for j in report["jobs"]], ["cup", "bad", "later"])
        self.assertEqual(self.call("status", "--batch-id", "keep")["counts"], {"pending": 3})
        self.assertEqual(self.call("resume", "--batch-id", "run", "--workers", "2",
                                   expected=1)["executed"], 1)

    def test_parallel_crash_recovers_each_claim_and_releases_writer_lock(self):
        self.call("enqueue", self.manifest(*(dict(self.text, id=str(i)) for i in range(3))))
        # 两个子任务都已领取时直接结束测试执行器，跳过 finally 和正常关库。
        crash = """
import os, sys, threading
sys.path.insert(0, sys.argv.pop(1))
import batch
barrier = threading.Barrier(2, timeout=5)
def interrupt(*args):
    barrier.wait()
    os._exit(91)
batch.execute = interrupt
sys.exit(batch.main())
"""
        result = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", crash, TOOLS,
                                 "--db", self.db, "resume", "--workers", "2"], cwd=self.root,
                                env={**os.environ, "DEEPSEEK_API_KEY": ""},
                                capture_output=True, timeout=15, encoding="utf8", check=False)
        self.assertEqual(result.returncode, 91, result.stderr)
        self.assertEqual(self.call("status")["counts"], {"running": 2, "pending": 1})
        resumed = self.call("resume", "--workers", "2", "--results")
        self.assertEqual((resumed["executed"], resumed["verdicts"]), (3, {"passed": 3}))
        for i, job in enumerate(resumed["jobs"]):
            self.assertEqual(job["attempts"], 1)
            history = ["interrupted", "succeeded"] if i < 2 else ["succeeded"]
            self.assertEqual([h["state"] for h in job["history"]], history)
        self.assertEqual(self.call("resume", "--workers", "2")["executed"], 0)

    def test_same_path_same_length_edit_rechecks_only_affected_task(self):
        self.source.write_text("白色保温杯", encoding="utf8")
        query = dict(id="lookup", command="query-atom", args=["--category", "杯壶"])
        path = self.manifest(self.text, query)
        before = self.call("run", path, "--results")
        stamp = self.source.stat()
        self.source.write_text("全网最低价", encoding="utf8")
        os.utime(self.source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.assertEqual(stamp.st_size, self.source.stat().st_size)
        changed = self.call("run", path, "--results", expected=1)
        self.assertEqual((changed["executed"], changed["refreshed"]), (1, 1))
        self.assertEqual(changed["counts"], {"succeeded": 2})
        self.assertEqual(changed["verdicts"], {"needs_revision": 1, "completed": 1})
        history = changed["jobs"][0]["history"]
        self.assertEqual([h["revision"] for h in history], [1, 2])
        self.assertEqual(history[0]["output"], before["jobs"][0]["output"])
        self.assertNotEqual(history[0]["fingerprint"], history[1]["fingerprint"])
        self.assertEqual(self.call("resume", expected=1)["executed"], 0)
        (self.root / "new.txt").write_text("新版", encoding="utf8")
        new = self.call("run", self.manifest(dict(self.text, args=["--file", "new.txt"])), "--results")
        self.assertEqual(new["jobs"][0]["revision"], 3)
        self.assertEqual(new["verdicts"], {"passed": 1})

    def test_fingerprint_inputs_rules_mode_and_bound_image(self):
        slots = self.root / "slots.json"
        slots.write_text("{}", encoding="utf8")
        spec = dict(self.text, args=["--file=p.txt", "--slots", "slots.json"], cwd=str(self.root))
        with patch.object(batch, "REF", self.root):
            rules = self.root / "_rules"
            rules.mkdir()
            before = batch.fingerprint(spec, False)
            (rules / "platform.json").write_text("{}", encoding="utf8")
            after = batch.fingerprint(spec, False)
            self.assertNotEqual(before, after)
            slots.write_text('{"subject":"new"}', encoding="utf8")
            self.assertNotEqual(after, batch.fingerprint(spec, False))
        card = self.root / "card.json"
        card.write_text('{"image_sha256":"old","image_generated":"cup.png"}', encoding="utf8")
        spec = dict(command="score-card", args=["card.json"], cwd=str(self.root))
        prior = batch.fingerprint(spec, False)
        (self.root / "cup.png").write_bytes(b"sample")
        self.assertNotEqual(prior, batch.fingerprint(spec, False))
        image = dict(self.image, cwd=str(self.root))
        self.assertNotEqual(batch.fingerprint(image, False), batch.fingerprint(image, True))

    def test_shared_hashes_only_live_during_prepare_and_never_cover_user_files(self):
        atoms = self.root / "_atoms"
        atoms.mkdir()
        rule = atoms / "a01.json"
        rule.write_bytes(b"first")
        find = {"command": "find-rule", "args": ["--query", "白底"]}
        tasks = [dict(find, id="f1"), dict(find, id="f2", args=["--query", "材质"]),
                 self.text, dict(self.text, id="text2")]
        args = argparse.Namespace(manifest=self.manifest(*tasks), batch_id="x", results=False,
                                  allow_ocr=False, retry_failed=False)

        def enqueue():
            with closing(sqlite3.connect(self.db)) as db, redirect_stdout(io.StringIO()), \
                    patch.object(Path, "glob", autospec=True, side_effect=Path.glob) as glob, \
                    patch.object(batch.hashlib, "file_digest", wraps=batch.hashlib.file_digest) as hashed:
                db.row_factory = sqlite3.Row
                self.assertEqual(batch.run_queue(db, args, False), 0)
                glob.assert_called_once_with(atoms, "a[0-9][0-9].json")
                paths = [Path(call.args[0].name) for call in hashed.call_args_list]
                self.assertEqual(paths.count(rule), 1)
                self.assertEqual(paths.count(self.source), 2)
                return dict(db.execute("SELECT id, fingerprint FROM jobs"))

        with patch.object(batch, "REF", self.root):
            before = enqueue()
            stamp = rule.stat()
            rule.write_bytes(b"other")
            os.utime(rule, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            after = enqueue()
            extra = atoms / "a02.json"
            extra.write_bytes(b"next")
            added = enqueue()
            extra.unlink()
            self.assertEqual(enqueue(), after)
        for left, right in ((before, after), (after, added)):
            self.assertEqual({key for key in left if left[key] != right[key]}, {"f1", "f2"})

    def test_inflight_edit_never_publishes_old_success(self):
        self.call("enqueue", self.manifest(self.text))
        def edit(*args):
            self.source.write_text("另一版", encoding="utf8")
            return batch.Result(0, {"stale": True}, None, "passed")
        with closing(sqlite3.connect(self.db)) as db, patch.object(batch, "execute", side_effect=edit):
            db.row_factory = sqlite3.Row
            batch.select_jobs(db, None)
            self.assertEqual(batch.drain(db, argparse.Namespace(limit=None, allow_ocr=False)), 1)
        job = self.call("status", "--results")["jobs"][0]
        self.assertEqual((job["verdict"], job["output"]), ("input_error", None))
        self.assertIn("变化", job["error"])
        self.assertEqual(self.call("resume")["verdicts"], {"passed": 1})

    def test_ocr_authorization_is_per_call_and_never_from_manifest(self):
        for value in ("--allow-ocr", "--allow", "--allow-ocr=true"):
            entry = dict(self.image, args=[*self.image["args"], value])
            self.call("enqueue", self.manifest(entry), expected=2)
        self.call("enqueue", self.manifest(self.image), "--batch-id", "photo")
        self.call("resume", "--all", "--allow-ocr", expected=2)
        self.call("resume", "--allow-ocr", expected=2)
        self.call("run", self.manifest(self.image), "--all", expected=2)
        spec = dict(self.image, cwd=str(self.root), timeout=1)
        with patch.dict(os.environ, DEEPSEEK_API_KEY="fake"), \
                patch("subprocess.run", side_effect=subprocess.TimeoutExpired("mock", 1)) as runner:
            unknown = batch.execute(spec, True)
            self.assertEqual(unknown.verdict, "needs_review")
            self.assertFalse(unknown.transient)
            self.assertIn("--allow-ocr", runner.call_args.args[0])
            self.assertEqual(runner.call_args.kwargs["env"]["DEEPSEEK_API_KEY"], "fake")
            batch.execute(spec, False)
            self.assertNotIn("--allow-ocr", runner.call_args.args[0])
            self.assertNotIn("DEEPSEEK_API_KEY", runner.call_args.kwargs["env"])

    def test_transient_ocr_only_and_failures_take_precedence(self):
        for kind in ("offline", "unavailable", "unknown", "transient"):
            entry = {"verdict": "warn", "checks": [{"status": "skipped"}],
                     "metrics": {"ocr": {"error_kind": kind, "status": "skipped"}}}
            report = {"report": [entry]}
            actual = batch.image_result(report, 0, None, True)
            self.assertEqual(actual.transient, kind == "transient")
            self.assertEqual(actual.verdict, "system_error" if actual.transient else "needs_review")
            entry["checks"].append({"status": "fail"})
            failed = batch.image_result(report, 1, "bad", True)
            self.assertEqual((failed.verdict, failed.transient), ("needs_revision", False))
        self.assertEqual(batch.image_result({"report": [{"verdict": "pass"}]}, 0, None, False).verdict, "passed")

    def simulate_ocr(self, kind, key="", retry=False, expected=0, failed_check=False):
        args = argparse.Namespace(manifest=self.manifest(self.image), batch_id="image", limit=None,
                                  allow_ocr=True, retry_failed=retry, results=True)
        entry = {"verdict": "warn", "checks": [{"status": "skipped"}],
                 "metrics": {"ocr": {"status": "skipped", "error_kind": kind}}}
        if failed_check:
            entry["checks"].append({"status": "fail"})
        result = subprocess.CompletedProcess([], int(failed_check), json.dumps({"report": [entry]}), "")
        stdout = io.StringIO()
        with closing(sqlite3.connect(self.db)) as db, patch.dict(os.environ, DEEPSEEK_API_KEY=key), \
                patch("subprocess.run", return_value=result) as runner, redirect_stdout(stdout):
            db.row_factory = sqlite3.Row
            self.assertEqual(batch.run_queue(db, args, True), expected)
        report = json.loads(stdout.getvalue())
        self.assertEqual(report["executed"], runner.call_count)
        if key:
            self.assertNotIn(key, stdout.getvalue())
        return report

    def test_authorized_ocr_stays_in_selected_batch(self):
        other = dict(self.image, args=["other.png", "--platform", "amazon"])
        self.call("enqueue", self.manifest(other), "--batch-id", "other")
        selected = self.simulate_ocr("unavailable", "synthetic-key")
        self.assertEqual((selected["executed"], selected["batches"]), (1, {"image": 1}))
        self.assertEqual(self.call("status", "--batch-id", "other")["counts"], {"pending": 1})

    def test_unknown_ocr_and_visible_failure_need_manual_retry_even_after_edit(self):
        first = self.simulate_ocr("unknown", "synthetic-key", expected=1, failed_check=True)
        self.assertEqual(first["verdicts"], {"needs_revision": 1})
        (self.root / "cup.png").write_bytes(b"new")
        self.assertEqual(self.simulate_ocr("unknown", "synthetic-key", expected=1)["executed"], 0)
        self.assertEqual(self.simulate_ocr("unavailable", "synthetic-key", retry=True)["executed"], 1)

    def test_key_presence_rechecks_without_storing_secret(self):
        initial = self.simulate_ocr("unavailable")
        self.assertEqual(initial["verdicts"], {"needs_review": 1})
        self.assertEqual(initial["executed"], 1)
        self.assertEqual(self.simulate_ocr("unavailable")["executed"], 0)
        self.assertEqual(self.simulate_ocr("unavailable", "synthetic-first")["executed"], 1)
        self.assertEqual(self.simulate_ocr("unavailable", "synthetic-second")["executed"], 0)
        self.assertEqual(self.simulate_ocr("unavailable", "synthetic-second", retry=True)["executed"], 1)
        self.assertNotIn(b"synthetic-", self.db.read_bytes())

    def test_unknown_ocr_needs_explicit_reauthorization_and_retry(self):
        unknown = self.simulate_ocr("unknown", "synthetic-key", expected=1)
        self.assertEqual((unknown["executed"], unknown["counts"]), (1, {"failed": 1}))
        self.assertEqual(unknown["verdicts"], {"needs_review": 1})
        self.assertEqual(self.call("resume", "--retry-failed", expected=1)["executed"], 0)
        self.assertEqual(self.simulate_ocr("unknown", expected=1)["executed"], 0)
        self.assertEqual(self.simulate_ocr("unavailable", "synthetic-key", retry=True)["executed"], 1)

    def test_broken_online_reports_are_held_even_when_inputs_change(self):
        spec = dict(self.image, cwd=str(self.root), timeout=1)
        for output in ("", "partial", "{}", '{"report":[{"checks":[{}]}]}',
                       '{"report":[{"verdict":"pass","metrics":{"ocr":"invalid"}}]}'):
            proc = subprocess.CompletedProcess([], 0, output, "")
            with self.subTest(output=output), patch("subprocess.run", return_value=proc):
                online = batch.execute(spec, True)
                self.assertEqual((online.code, online.verdict, online.transient), (-1, "needs_review", False))
                self.assertEqual(batch.execute(spec, False).verdict, "system_error")
        interrupted = subprocess.CompletedProcess([], -9, "partial", "interrupted")
        args = argparse.Namespace(manifest=self.manifest(self.image), batch_id="image", limit=None,
                                  allow_ocr=True, retry_failed=False, results=True)
        with closing(sqlite3.connect(self.db)) as db, redirect_stdout(io.StringIO()), \
                patch("subprocess.run", return_value=interrupted) as runner:
            db.row_factory = sqlite3.Row
            self.assertEqual(batch.run_queue(db, args, True), 1)
            self.assertEqual(runner.call_count, 1)
        (self.root / "cup.png").write_bytes(b"changed")
        self.assertEqual(self.simulate_ocr("unavailable", expected=1)["executed"], 0)
        self.assertEqual(self.simulate_ocr("unavailable", retry=True)["executed"], 1)

    def test_nested_online_checker_errors_require_review_but_preflight_errors_do_not(self):
        image = self.root / "cup.png"
        image.write_bytes(b"mock")

        def check(response, extra=None):
            argv = [str(image), "--platform", "amazon", *(extra or [])]
            out = io.StringIO()
            with patch.object(batch.cli, "_run_script", return_value=response) as checker, redirect_stdout(out):
                code = batch.cli.main(["check-output", *argv, "--allow-ocr"])
            proc = subprocess.CompletedProcess([], code, out.getvalue(), "")
            spec = dict(self.image, args=argv, cwd=str(self.root), timeout=1)
            with patch("subprocess.run", return_value=proc):
                result = batch.execute(spec, True)
            return checker.call_count, result

        for code, output in [(0, "partial"), (0, ""), (1, ""), (1, "[]"), (2, "{}"), (-1, "")]:
            with self.subTest(exit=code, stdout=output):
                calls, result = check({"exit": code, "stdout": output, "stderr": "simulated"})
                self.assertEqual((calls, result.code, result.verdict, result.transient),
                                 (1, -1, "needs_review", False))
        calls, result = check(None, ["--require-hash"])
        self.assertEqual((calls, result.verdict), (0, "input_error"))
        image.unlink()
        calls, result = check(None)
        self.assertEqual((calls, result.verdict), (0, "input_error"))

    def test_online_pass_requires_confirmed_ocr_and_known_status(self):
        for metrics in [{}, {"ocr": {}}, {"ocr": {"status": "done", "error_kind": "transient"}},
                        {"ocr": {"status": "other"}}, {"ocr": {"status": "skipped", "error_kind": "other"}}]:
            entry = {"verdict": "pass", "metrics": metrics}
            with self.subTest(metrics=metrics):
                result = batch.image_result({"report": [entry]}, 0, None, True)
                self.assertEqual((result.code, result.verdict, result.transient), (-1, "needs_review", False))
        entry = {"verdict": "pass", "metrics": {"ocr": {"status": "done"}}}
        self.assertEqual(batch.image_result({"report": [entry]}, 0, None, True).verdict, "passed")
        for verdict in (None, "pass", "unexpected"):
            entry = {"verdict": verdict, "metrics": {"ocr": {"status": "skipped", "error_kind": "transient"}}}
            result = batch.image_result({"report": [entry]}, 0, None, True)
            self.assertEqual((result.verdict, result.transient), ("needs_review", False))
        entry = {"verdict": "fail", "checks": [{"id": "format", "status": "fail"}]}
        self.assertEqual(batch.image_result({"report": [entry]}, 1, None, True).verdict, "needs_revision")

    def legacy_db(self, state, malformed=False):
        spec = batch.normalize(self.image if state in ("running", "retry", "failed") else self.text, self.root)[1]
        with closing(sqlite3.connect(self.db)) as db, db:
            db.executescript("""
                CREATE TABLE jobs(id TEXT UNIQUE,spec,state,attempts,ready,started,finished,exit_code,output,error);
                CREATE TABLE attempts(job_id,started,finished,state,exit_code,error);
                CREATE INDEX attempts_job ON attempts(job_id);
                CREATE INDEX jobs_ready ON jobs(state,ready);
            """)
            db.execute("INSERT INTO jobs VALUES('cup',?,?,1,0,1,2,0,?,NULL)",
                       (spec, state, '{"old":true}' if state == "succeeded" else None))
            if state == "succeeded":
                db.execute("INSERT INTO attempts VALUES(?,1,2,'succeeded',0,NULL)", ("orphan" if malformed else "cup",))

    def test_legacy_migration_retains_known_results(self):
        self.legacy_db("succeeded")
        report = self.call("status", "--results")
        self.assertEqual(report["batches"], {"legacy": 1})
        self.assertEqual(report["jobs"][0]["history"][0]["output"], {"old": True})
        done = self.call("resume", "--results")
        self.assertEqual(done["executed"], 1)
        self.assertEqual([a["revision"] for a in done["jobs"][0]["history"]], [1, 2])
        self.assertEqual(done["jobs"][0]["history"][0]["output"], {"old": True})
        self.assertEqual(self.call("resume")["executed"], 0)

    def test_migration_error_rolls_back_all_schema_changes(self):
        self.legacy_db("succeeded", malformed=True)
        self.call("status", expected=2)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (0,))
            self.assertEqual(db.execute("SELECT id,output FROM jobs").fetchall(), [("cup", '{"old":true}')])
            self.assertEqual(db.execute("SELECT job_id FROM attempts").fetchall(), [("orphan",)])

    def test_interrupted_legacy_image_is_not_replayed(self):
        self.legacy_db("running")
        job = self.call("resume", "--results", expected=1)["jobs"][0]
        self.assertEqual((job["verdict"], job["history"][0]["state"]), ("needs_review", "interrupted"))
        self.assertEqual(self.call("resume", "--retry-failed", expected=1)["executed"], 0)
        self.assertEqual(self.call("resume", "--batch-id", "legacy", "--allow-ocr", expected=1)["executed"], 0)

    def test_online_timeout_with_inflight_edit_remains_unknown(self):
        self.call("enqueue", self.manifest(self.image), "--batch-id", "photo")
        def edit(*args):
            (self.root / "cup.png").write_bytes(b"new")
            return batch.Result(-1, {"stale": True}, "timeout", "needs_review")
        with closing(sqlite3.connect(self.db)) as db, patch.object(batch, "execute", side_effect=edit):
            db.row_factory = sqlite3.Row
            batch.select_jobs(db, "photo")
            batch.prepare(db, None, True, False)
            batch.drain(db, argparse.Namespace(limit=None, allow_ocr=True))
        report = self.call("resume", "--batch-id", "photo", "--allow-ocr", "--results", expected=1)
        self.assertEqual(report["executed"], 0)
        item = report["jobs"][0]
        self.assertEqual((item["exit_code"], item["verdict"], item["output"]), (-1, "needs_review", None))
        self.assertIn("timeout", item["error"])
        self.assertIn("变化", item["error"])

    def test_legacy_image_timeout_needs_explicit_retry(self):
        self.legacy_db("failed")
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE jobs SET exit_code=-1, error='timeout'")
        args = ["resume", "--batch-id", "legacy"]
        first = self.call(*args, "--allow-ocr", expected=1)
        self.assertEqual((first["executed"], first["verdicts"]), (0, {"needs_review": 1}))
        self.assertEqual(self.call(*args, "--retry-failed", expected=1)["executed"], 0)
        # 虚构文件不存在，不会走到网络请求。
        manual = self.call(*args, "--retry-failed", "--allow-ocr", expected=1)
        self.assertEqual((manual["executed"], manual["verdicts"]), (1, {"input_error": 1}))

    def test_legacy_retry_without_ocr_details_requires_review(self):
        self.legacy_db("retry")
        report = self.call("resume", "--batch-id", "legacy", "--allow-ocr", expected=1)
        self.assertEqual((report["executed"], report["verdicts"]), (0, {"needs_review": 1}))
        self.assertEqual(self.call("resume", expected=1)["executed"], 0)


if __name__ == "__main__":
    unittest.main()
