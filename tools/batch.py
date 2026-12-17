"""本机 SQLite 任务队列。清单为 JSON 数组或 JSONL，路径相对清单目录。

python tools/batch.py run tasks.json --batch-id cups --results
python tools/batch.py resume --batch-id cups
python tools/batch.py status --results
python tools/batch.py resume --all --retry-failed
"""
import argparse
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import time
from contextlib import closing, nullcontext, redirect_stderr, redirect_stdout
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
if __package__:
    from . import cli
    from .storage import writer_lock
else:
    if sys.flags.isolated:
        sys.path.insert(0, str(HERE))
    import cli
    from storage import writer_lock

CLI_COMMANDS = {"query-atom", "get-template", "find-rule", "validate-prompt", "check-output"}
OTHER_COMMANDS = {"compose-prompt": "compose_prompt.py", "score-card": "fidelity_score.py"}
DEFAULT_DB = HERE.parent / "out" / "batch.sqlite3"
REF = HERE.parent / "skills" / "ecom-prompt-sop" / "references"
SCHEMA = """
CREATE TABLE jobs (
    batch_id TEXT NOT NULL, id TEXT NOT NULL, spec TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','running','retry','succeeded','failed')),
    attempts INTEGER NOT NULL DEFAULT 0, ready REAL NOT NULL DEFAULT 0,
    started REAL, finished REAL, exit_code INTEGER, output TEXT, error TEXT,
    revision INTEGER NOT NULL DEFAULT 1, fingerprint TEXT, verdict TEXT, online INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(batch_id, id)
);
CREATE INDEX jobs_ready ON jobs(state, ready);
CREATE TABLE attempts (
    batch_id TEXT NOT NULL, job_id TEXT NOT NULL, revision INTEGER NOT NULL, spec TEXT NOT NULL,
    fingerprint TEXT, online INTEGER NOT NULL, started REAL NOT NULL, finished REAL NOT NULL,
    state TEXT NOT NULL, exit_code INTEGER, output TEXT, error TEXT, verdict TEXT
);
CREATE INDEX attempts_job ON attempts(batch_id, job_id);
"""
LEGACY = {
    "jobs": "id spec state attempts ready started finished exit_code output error",
    "attempts": "job_id started finished state exit_code error",
}
# 任务范围只保存在此次连接的临时表内，领取、恢复、汇总、退出码使用同一范围。
SCOPE = "rowid IN (SELECT rid FROM selected)"
RESET = """state='pending',attempts=0,ready=0,started=NULL,finished=NULL,
           exit_code=NULL,output=NULL,error=NULL,verdict=NULL"""


def initialize(db, create=False):
    """旧库没有批次和输入指纹。保留可还原的历史，下一次执行时重新核验。"""
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not tables:
        if not create:
            raise ValueError("队列还没有初始化")
        db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + "\nPRAGMA user_version=2; COMMIT;")
        return
    if tables != LEGACY.keys():
        raise ValueError("指定文件不是任务队列，请使用独立的队列数据库")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version == 2:
        return
    for table, names in LEGACY.items():
        columns = [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
        if version != 0 or columns != names.split():
            raise ValueError("未知队列格式，未执行迁移")
    # DDL 与两张表的复制处于同一事务。旧版未记在线开关，已中断的图片任务按结果未知处理。
    with db:
        db.executescript("""
            BEGIN IMMEDIATE;
            ALTER TABLE jobs RENAME TO old_jobs;
            ALTER TABLE attempts RENAME TO old_attempts;
            DROP INDEX IF EXISTS jobs_ready;
            DROP INDEX IF EXISTS attempts_job;
        """ + SCHEMA)
        for row in db.execute("SELECT * FROM old_jobs ORDER BY rowid"):
            command = json.loads(row["spec"])["command"]
            possible_ocr = command == "check-output" and row["state"] in ("running", "retry", "failed")
            verdict = "needs_review" if row["state"] in ("succeeded", "failed") else None
            db.execute(f"""INSERT INTO jobs(batch_id,{','.join(LEGACY['jobs'].split())},online,verdict)
                           VALUES ('legacy',?,?,?,?,?,?,?,?,?,?,?,?)""", (*row, possible_ocr, verdict))
        db.execute("""CREATE INDEX old_history ON old_attempts(job_id)""")
        db.execute("""INSERT INTO attempts
            SELECT 'legacy', a.job_id, 1, j.spec, NULL, 0, a.started, a.finished, a.state, a.exit_code,
                   CASE WHEN a.rowid=(SELECT MAX(rowid) FROM old_attempts WHERE job_id=a.job_id)
                        THEN j.output END, a.error, NULL
            FROM old_attempts a LEFT JOIN jobs j ON j.id=a.job_id ORDER BY a.rowid""")
        db.execute("""INSERT INTO attempts
            SELECT batch_id,id,revision,spec,NULL,0,COALESCE(started,0),COALESCE(finished,0),
                   state,exit_code,output,error,verdict FROM jobs
            WHERE output IS NOT NULL AND NOT EXISTS(SELECT 1 FROM old_attempts WHERE job_id=jobs.id)""")
        db.execute("DROP TABLE old_attempts")
        db.execute("DROP TABLE old_jobs")
        db.execute("PRAGMA user_version=2")


def normalize(item, base):
    if not isinstance(item, dict) or set(item) - {"id", "command", "args", "max_attempts", "retry_delay", "timeout"}:
        raise ValueError("任务必须是对象，只接受 id、command、args、max_attempts、retry_delay、timeout")
    key, command, args = item.get("id"), item.get("command"), item.get("args")
    if not isinstance(key, str) or not key.strip() or key != key.strip():
        raise ValueError("id 必须是无首尾空白的非空字符串")
    if not isinstance(command, str) or command not in CLI_COMMANDS | OTHER_COMMANDS.keys():
        raise ValueError(f"{key} 不支持的命令 {command}")
    if not isinstance(args, list) or not args or not all(isinstance(v, str) and "\0" not in v for v in args):
        raise ValueError(f"{key} args 必须是非空字符串数组")
    blocked = ("--help", "--selftest", "--template", "--bind-image", "--image", "--allow-ocr")
    if any(v == "-h" or (v.startswith("--") and any(opt.startswith(v.split("=")[0]) for opt in blocked))
           for v in args):
        raise ValueError(f"{key} 清单只允许查询和检查，在线 OCR 必须由执行命令单独授权")
    if command == "validate-prompt" and not any(v == "--file" or v.startswith("--file=") for v in args):
        raise ValueError(f"{key} 批量校验须指定 --file")
    if command in OTHER_COMMANDS and not any(not v.startswith("-") for v in args):
        raise ValueError(f"{key} 必须指定输入文件")
    spec = {"command": command, "args": args, "cwd": str(base)}
    for name, default, low, high in (("max_attempts", 3, 1, 20), ("retry_delay", 1, 0, 300),
                                      ("timeout", 180, 1, 3600)):
        value = item.get(name, default)
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{key} {name} 须为 {low} 至 {high} 的整数")
        spec[name] = value
    return key, json.dumps(spec, ensure_ascii=False, sort_keys=True)


def dependencies(spec):
    """与 CLI 共用参数解析，覆盖 --file=、选项顺序和评分卡指向的原图。"""
    command, argv, base = spec["command"], spec["args"], Path(spec["cwd"])
    if command in CLI_COMMANDS:
        yield HERE / "cli.py"
        parser = cli.build_parser()
        argv = [command, *argv]
    else:
        yield HERE / OTHER_COMMANDS[command]
        parser = argparse.ArgumentParser(add_help=False)
        parser.add_argument("source")
        for flag in ("--platform", "--scenario", "--category"):
            parser.add_argument(flag)
    # 无效参数由原命令报告，不能让解析失败退出整个队列。
    try:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            args, _ = parser.parse_known_args(argv)
    except SystemExit:
        return
    atoms = REF / "_atoms"
    if command == "query-atom":
        yield atoms / "index.json"
    elif command == "get-template":
        if len(args.atom) == 3 and args.atom[0] == "a" and args.atom[1:].isdigit():
            yield atoms / f"{args.atom}.json"
    elif command == "find-rule":
        yield atoms / "rules.json"
        yield from sorted(atoms.glob("a[0-9][0-9].json"))
    elif command == "validate-prompt":
        if args.file:
            yield base / args.file
        if args.slots:
            yield base / args.slots
    elif command == "check-output":
        yield base / args.image
        if args.require_review:
            yield base / args.require_review
            yield HERE / "fidelity_score.py"
    else:
        source = base / args.source
        yield source
        if command == "score-card" and source.is_file():
            try:
                card = json.loads(source.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                return
            if isinstance(card, dict) and "image_sha256" in card:
                path = card.get("image_generated")
                if isinstance(path, str) and path.strip() and "\0" not in path:
                    yield base / path.strip()
    if command in ("validate-prompt", "compose-prompt"):
        yield HERE / "slop_check.py"
    if command == "check-output":
        yield HERE / "check_image.py"
    if command in ("compose-prompt", "check-output") or (command == "validate-prompt" and args.slots):
        yield HERE / "rules_engine.py"
        for name in ("platform", "scenario", "category"):
            yield REF / "_rules" / f"{name}.json"


def fingerprint(spec, online):
    files = []
    for path in dependencies(spec):
        try:
            if not path.is_file():
                digest = "missing"
            else:
                with path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
        except OSError as exc:
            digest = f"unreadable:{exc.errno}"
        files.append((str(path), digest))
    # 只要能区分配置缺失与已配置即可，凭据本身不参与摘要也不入库。
    mode = None
    if online:
        mode = [os.getenv("DEEPSEEK_VISION_MODEL"), os.getenv("DEEPSEEK_ENDPOINT"),
                bool(os.getenv("DEEPSEEK_API_KEY", "").strip())]
    raw = json.dumps([spec, files, mode], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def read_manifest(path):
    raw = path.read_text(encoding="utf-8-sig")
    items = json.loads(raw) if raw.lstrip().startswith("[") else [
        json.loads(line) for line in raw.splitlines() if line.strip()]
    if not items:
        raise ValueError("任务清单为空")
    specs = {}
    for item in items:
        key, spec = normalize(item, path.parent)
        if key in specs:
            raise ValueError(f"清单内 id 重复：{key}")
        specs[key] = spec
    return specs

def select_jobs(db, batch_id, specs=None):
    """同一批中再次指定清单，只选择本次列出的任务。"""
    db.execute("CREATE TEMP TABLE selected(rid INTEGER PRIMARY KEY)")
    with db:
        if specs is not None:
            cursor = db.executemany("INSERT OR IGNORE INTO jobs(batch_id,id,spec) VALUES (?,?,?)",
                                    ((batch_id, key, spec) for key, spec in specs.items()))
            db.executemany("INSERT INTO selected SELECT rowid FROM jobs WHERE batch_id=? AND id=?",
                           ((batch_id, key) for key in specs))
            return cursor.rowcount
        db.execute("INSERT INTO selected SELECT rowid FROM jobs WHERE ? IS NULL OR batch_id=?",
                   (batch_id, batch_id))
        if batch_id is not None and not db.execute("SELECT 1 FROM selected").fetchone():
            raise ValueError(f"未找到批次 {batch_id}")


def ocr_error_kind(output):
    """队列中可能同时有普通结果、带评分卡的结果和旧版记录。"""
    body = output.get("report") if isinstance(output, dict) else None
    rows = body.get("results") if isinstance(body, dict) else body
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return None
    return ((rows[0].get("metrics") or {}).get("ocr") or {}).get("error_kind")


def prepare(db, specs, allow_ocr, retry_failed):
    """执行器持锁时旧 running 已失去主人。仅离线任务可直接恢复。"""
    changed = 0
    for job in db.execute(f"SELECT rowid AS rid,* FROM jobs WHERE {SCOPE}").fetchall():
        rid = job["rid"]
        spec_text = specs[job["id"]] if specs else job["spec"]
        spec = json.loads(spec_text)
        # 旧版本任务同样须经当前命令和授权白名单。
        normalize({k: v for k, v in spec.items() if k != "cwd"} | {"id": job["id"]}, spec["cwd"])
        online = spec["command"] == "check-output" and allow_ocr
        if job["state"] == "retry" and job["online"] and job["fingerprint"] is None:
            # 旧执行器对全部错误重试，未记录是否已请求外部服务。
            with db:
                db.execute("""UPDATE jobs SET state='failed',verdict='needs_review',
                              error='旧版图片重试任务结果未知，请人工核实后显式重试' WHERE rowid=?""", (rid,))
            continue
        if job["state"] == "running":
            with db:
                reason = "在线请求结果未知，请人工核实后显式重试" if job["online"] else "执行器中断"
                db.execute("""INSERT INTO attempts
                    SELECT batch_id,id,revision,spec,fingerprint,online,started,?,'interrupted',NULL,
                           NULL,?,NULL FROM jobs WHERE rowid=?""", (time.time(), reason, rid))
                if job["online"]:
                    db.execute("""UPDATE jobs SET state='failed',verdict='needs_review',finished=?,
                                  error=? WHERE rowid=?""", (time.time(), reason, rid))
                    continue
                db.execute("""UPDATE jobs SET state='pending',started=NULL,ready=0,attempts=attempts-1
                              WHERE rowid=?""", (rid,))
        previous_ocr = ocr_error_kind(json.loads(job["output"])) if job["online"] and job["output"] else None
        # 图片可能同时有硬伤和未知的在线请求。改稿不能视为用户确认重发。
        unknown = previous_ocr == "unknown" or (
            job["state"] == "failed" and job["online"] and job["verdict"] == "needs_review")
        if unknown and not (retry_failed and online):
            continue
        current = fingerprint(spec, online)
        modified = current != job["fingerprint"]
        retry_ocr = online and previous_ocr == "unavailable" and job["verdict"] == "needs_review"
        manual = retry_failed and (job["state"] == "failed" or unknown or retry_ocr)
        if modified or manual:
            bump = modified and job["state"] != "pending"
            with db:
                db.execute(f"""UPDATE jobs SET {RESET},spec=?,fingerprint=?,online=?,
                              revision=revision+? WHERE rowid=?""", (spec_text, current, online, bump, rid))
            changed += int(bump)
    return changed


class Result(NamedTuple):
    code: int
    output: dict | None
    error: str | None
    verdict: str
    transient: bool = False


def image_result(report, code, reason, online):
    body = report.get("report")
    rows = body.get("results") if isinstance(body, dict) else body
    gate = body.get("review_gate") if isinstance(body, dict) else None
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        if report.get("exit") == -1:
            return Result(-1, report, reason, "needs_review" if online else "system_error")
        return Result(code or -1, report, reason or "图片检查未返回有效报告", "input_error" if code else "system_error")
    entry = rows[0]
    checks = {c["status"] for c in entry.get("checks", [])}
    ocr = entry.get("metrics", {}).get("ocr") or {}
    if entry.get("verdict") == "error" or (gate and gate.get("reason")):
        return Result(code or 1, report, entry.get("detail") or (gate or {}).get("reason"), "input_error")
    if "fail" in checks or (gate and gate.get("veto_codes")):
        return Result(code or 1, report, reason, "needs_revision")
    if gate and not gate.get("passed"):
        verdict = "needs_review" if gate.get("blind_items") else "needs_revision"
        return Result(code or 1, report, reason, verdict)
    if online and ocr.get("error_kind") == "unknown":
        return Result(-1, report, ocr.get("reason") or "OCR 请求结果未知，请人工核实", "needs_review")
    if online and ocr.get("error_kind") == "transient":
        return Result(code or 1, report, ocr.get("reason") or "OCR 暂时不可用", "system_error", True)
    if checks & {"skipped", "warn"} or ocr.get("status") == "skipped" or entry.get("verdict") == "warn":
        return Result(code, report, ocr.get("reason") or reason, "needs_review")
    if entry.get("verdict") == "fail":
        return Result(code or 1, report, reason, "needs_revision")
    if entry.get("verdict") != "pass" or code:
        return Result(code or -1, report, reason or "图片检查缺少结论", "system_error")
    return Result(0, report, None, "passed")


def execute(spec, allow_ocr):
    command = spec["command"]
    online = command == "check-output" and allow_ocr
    if command in CLI_COMMANDS:
        argv = [str(HERE / "cli.py"), command, *spec["args"]]
    else:
        argv = [str(HERE / OTHER_COMMANDS[command]), *spec["args"], "--json"]
    env = os.environ.copy()
    if online:
        argv.append("--allow-ocr")
    else:
        env.pop("DEEPSEEK_API_KEY", None)
    try:
        proc = subprocess.run([sys.executable, "-I", "-X", "utf8", *argv], cwd=spec["cwd"],
                              stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
                              errors="replace", timeout=spec["timeout"], env=env)
    except subprocess.TimeoutExpired:
        return Result(-1, None, f"执行超过 {spec['timeout']} 秒，结果未知", "needs_review" if online else "system_error")
    except OSError as exc:
        return Result(-1, None, str(exc), "system_error")
    try:
        report = json.loads(proc.stdout)
    except ValueError:
        report = None
    code = proc.returncode
    if not isinstance(report, dict):
        invalid = code == 2 or (command in OTHER_COMMANDS and code == 1 and not proc.stdout)
        verdict = "input_error" if invalid else "system_error"
        return Result(code or -1, None, proc.stderr.strip() or "未返回有效的 JSON 报告", verdict)
    if report.get("error"):
        return Result(code or 1, report, report["error"], "input_error")
    reason = (report.get("stderr") or proc.stderr.strip() or "未通过检查，见任务报告") if code else None
    if command == "check-output":
        return image_result(report, code, reason, online)
    if command == "score-card":
        binding = report.get("binding", {}).get("status")
        if binding == "failed":
            return Result(code or 1, report, reason, "input_error")
        if not isinstance(report.get("verified"), bool):
            return Result(-1, report, "未返回评分结论", "system_error")
        if not report["verified"]:
            unclear = report.get("blind_items") and not report.get("veto_codes")
            return Result(code or 1, report, reason, "needs_review" if unclear else "needs_revision")
        verdict = "needs_review" if binding == "legacy" else "passed"
    elif command == "validate-prompt":
        if not report.get("slop"):
            return Result(-1, report, "未返回提示词检查结论", "system_error")
        if any(i["id"] in {"platform", "category", "scenario"} for i in report.get("rules", {}).get("issues", [])):
            return Result(code or 1, report, reason, "input_error")
        warn = any(i["level"] == "warn" for k in ("slop", "rules") for i in report.get(k, {}).get("issues", []))
        verdict = "needs_review" if warn else "passed"
    elif command == "compose-prompt":
        if not report.get("prompt"):
            return Result(-1, report, "未生成提示词", "system_error")
        verdict = "needs_review" if report.get("warnings") else "completed"
    else:
        verdict = "completed"
    return Result(code, report, reason, "needs_revision" if code else verdict)


def claim(db, scope="1"):
    with db:
        db.execute("BEGIN IMMEDIATE")
        job = db.execute(f"""SELECT rowid AS rid,* FROM jobs WHERE {scope} AND state IN ('pending','retry')
                             ORDER BY ready,rowid LIMIT 1""").fetchone()
        now = time.time()
        if job is None:
            return None, 0
        if job["ready"] > now:
            return None, job["ready"] - now
        db.execute("""UPDATE jobs SET state='running',attempts=attempts+1,started=?,finished=NULL,
                      error=NULL,exit_code=NULL,output=NULL,verdict=NULL WHERE rowid=?""", (now, job["rid"]))
        return db.execute("SELECT rowid AS rid,* FROM jobs WHERE rowid=?", (job["rid"],)).fetchone(), 0


def finish(db, job, spec, result):
    now = time.time()
    failed = result.verdict in ("input_error", "system_error") or (result.verdict == "needs_review" and result.code < 0)
    state, ready = ("failed" if failed else "succeeded"), 0
    if result.transient and job["attempts"] < spec["max_attempts"]:
        state = "retry"
        ready = now + min(300, spec["retry_delay"] * 2 ** (job["attempts"] - 1))
    payload = json.dumps(result.output, ensure_ascii=False) if result.output is not None else None
    with db:
        db.execute("""UPDATE jobs SET state=?,ready=?,finished=?,exit_code=?,output=?,error=?,verdict=?
                      WHERE rowid=?""", (state, ready, now, result.code, payload, result.error, result.verdict, job["rid"]))
        db.execute("""INSERT INTO attempts SELECT batch_id,id,revision,spec,fingerprint,online,started,
                      finished,state,exit_code,output,error,verdict FROM jobs WHERE rowid=?""", (job["rid"],))


def drain(db, args):
    count = 0
    while args.limit is None or count < args.limit:
        job, wait = claim(db, SCOPE)
        if wait:
            time.sleep(min(wait, 1))
            continue
        if job is None:
            break
        spec = json.loads(job["spec"])
        online = spec["command"] == "check-output" and args.allow_ocr
        if fingerprint(spec, online) != job["fingerprint"]:
            result = Result(1, None, "排队期间输入有变化，请重新提交", "input_error")
        else:
            result = execute(spec, online)
            if fingerprint(spec, online) != job["fingerprint"]:
                reason = "执行期间输入有变化，已丢弃结果"
                if online and (ocr_error_kind(result.output) == "unknown"
                               or (result.verdict == "needs_review" and result.code < 0)):
                    result = Result(-1, None, f"{result.error or '在线请求结果未知'}。{reason}", "needs_review")
                else:
                    result = Result(1, None, f"{reason}，请重新提交", "input_error")
        finish(db, job, spec, result)
        count += 1
    return count


def unpack(row):
    item = dict(row)
    item["spec"] = json.loads(item["spec"])
    item["output"] = json.loads(item["output"]) if item["output"] else None
    return item


def status(db, details=False, scope="1"):
    with db:
        db.execute("BEGIN")
        counts = dict(db.execute(f"SELECT state,count(*) FROM jobs WHERE {scope} GROUP BY state"))
        verdicts = dict(db.execute(f"SELECT verdict,count(*) FROM jobs WHERE {scope} AND verdict IS NOT NULL GROUP BY verdict"))
        batches = dict(db.execute(f"SELECT batch_id,count(*) FROM jobs WHERE {scope} GROUP BY batch_id"))
        report = {"total": sum(counts.values()), "counts": counts, "verdicts": verdicts, "batches": batches}
        if details:
            jobs = {}
            for row in db.execute(f"SELECT * FROM jobs WHERE {scope} ORDER BY rowid"):
                jobs[row["batch_id"], row["id"]] = dict(unpack(row), history=[])
            for row in db.execute(f"""SELECT * FROM attempts WHERE (batch_id,job_id) IN
                                      (SELECT batch_id,id FROM jobs WHERE {scope}) ORDER BY rowid"""):
                jobs[row["batch_id"], row["job_id"]]["history"].append(unpack(row))
            report["jobs"] = list(jobs.values())
        return report


def run_queue(db, args, executing):
    manifest = getattr(args, "manifest", None)
    initialize(db, create=bool(manifest))
    report = {}
    if manifest:
        manifest = manifest.resolve()
        if args.batch_id is None:
            key = hashlib.sha256(os.path.normcase(str(manifest)).encode("utf-8")).hexdigest()[:16]
            args.batch_id = f"manifest-{key}"
    elif executing and not args.all and not args.batch_id:
        ids = [r[0] for r in db.execute("SELECT DISTINCT batch_id FROM jobs LIMIT 2")]
        if len(ids) > 1:
            raise ValueError("存在多个批次，请用 status 查看，指定 --batch-id 或 --all")
        if ids:
            args.batch_id = ids[0]
    specs = read_manifest(manifest) if manifest else None
    if args.batch_id:
        report["batch_id"] = args.batch_id
    inserted = select_jobs(db, args.batch_id, specs)
    if specs:
        report["enqueued"] = inserted
    if executing or specs:
        report["refreshed"] = prepare(db, specs, args.allow_ocr, args.retry_failed)
    if executing:
        report["executed"] = drain(db, args)
    report.update(status(db, args.results, SCOPE))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if executing:
        return int(bool(db.execute(f"""SELECT 1 FROM jobs WHERE {SCOPE} AND (state='failed' OR
                          verdict='needs_revision' OR (verdict='needs_review' AND exit_code<>0)) LIMIT 1""").fetchone()))
    return 0


def main():
    parser = argparse.ArgumentParser(description="批量任务队列，命令及参数见 README", allow_abbrev=False)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--batch-id")
    parser.set_defaults(allow_ocr=False, retry_failed=False, all=False)
    sub = parser.add_subparsers(dest="action", required=True)
    enqueue = sub.add_parser("enqueue", allow_abbrev=False)
    enqueue.add_argument("manifest", type=Path)
    run = sub.add_parser("run", aliases=["resume"], allow_abbrev=False)
    run.add_argument("manifest", nargs="?", type=Path, help="指定清单时只执行列出的任务")
    run.add_argument("--retry-failed", action="store_true", help="显式重试已失败的任务")
    run.add_argument("--limit", type=int, help="本次最多执行多少次尝试")
    run.add_argument("--allow-ocr", action="store_true", help="仅本次授权所选单批的图片检查使用在线 OCR")
    summary = sub.add_parser("status", allow_abbrev=False)
    for p in (enqueue, run, summary):
        p.add_argument("--db", type=Path, default=argparse.SUPPRESS)
        p.add_argument("--batch-id", default=argparse.SUPPRESS, help="批次名称，默认按清单绝对路径区分")
        if p is not enqueue:
            p.add_argument("--all", action="store_true", help="选择全部批次，仅支持离线")
        p.add_argument("--results", action="store_true", help="同时输出明细和每次尝试记录")
    args = parser.parse_args()
    try:
        manifest = getattr(args, "manifest", None)
        if getattr(args, "limit", None) is not None and args.limit < 1:
            raise ValueError("--limit 必须大于零")
        if args.batch_id is not None and (not args.batch_id.strip() or args.batch_id != args.batch_id.strip()):
            raise ValueError("批次名称不能为空或有首尾空白")
        if args.all and (args.batch_id or manifest):
            raise ValueError("--all 不能与清单或 --batch-id 同用")
        if args.allow_ocr and (args.all or not (manifest or args.batch_id)):
            raise ValueError("--allow-ocr 必须指定清单或 --batch-id，不能授权整个队列")
        if not args.db.exists() and not manifest:
            raise ValueError("队列不存在，请先 enqueue 或 run 清单")
        args.db.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(args.db, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            # 变更队列和执行任务共用锁，状态查询无需等待执行器。迁移前同样须取得锁。
            read_only = args.action == "status" and db.execute("PRAGMA user_version").fetchone()[0] == 2
            lock = nullcontext() if read_only else writer_lock(Path(str(args.db.resolve()) + ".lock"), timeout=0)
            with lock:
                return run_queue(db, args, args.action in ("run", "resume"))
    except (OSError, ValueError, sqlite3.Error, KeyError, TypeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 2
    except KeyboardInterrupt:
        print("已中断，使用 resume 恢复队列", file=sys.stderr)
        return 130


if __name__ == "__main__":
    if sys.stdout and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
