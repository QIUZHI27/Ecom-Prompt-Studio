"""临时库中验证各批次、版本和验收结论。所有在线响应均模拟。"""
import argparse
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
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
        self.root = Path(temp.name)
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
