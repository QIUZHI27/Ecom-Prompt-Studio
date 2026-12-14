"""本地持久化队列。清单使用 JSON 数组或 JSONL，文件参数以清单目录为基准。

python tools/batch.py enqueue tasks.json
python tools/batch.py run --limit 10
python tools/batch.py resume
python tools/batch.py status --results
python tools/batch.py resume --retry-failed
"""
import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __package__:
    from .storage import writer_lock
else:
    if sys.flags.isolated:
        sys.path.insert(0, str(HERE))
    from storage import writer_lock

CLI_COMMANDS = {"query-atom", "get-template", "find-rule", "validate-prompt", "check-output"}
OTHER_COMMANDS = {"compose-prompt": "compose_prompt.py", "score-card": "fidelity_score.py"}
DEFAULT_DB = HERE.parent / "out" / "batch.sqlite3"
SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT NOT NULL UNIQUE, spec TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','running','retry','succeeded','failed')),
    attempts INTEGER NOT NULL DEFAULT 0, ready REAL NOT NULL DEFAULT 0,
    started REAL, finished REAL, exit_code INTEGER, output TEXT, error TEXT
);
CREATE INDEX IF NOT EXISTS jobs_ready ON jobs(state, ready);
CREATE TABLE IF NOT EXISTS attempts (
    job_id TEXT NOT NULL, started REAL NOT NULL, finished REAL NOT NULL,
    state TEXT NOT NULL, exit_code INTEGER, error TEXT
);
CREATE INDEX IF NOT EXISTS attempts_job ON attempts(job_id);
"""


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
    blocked = ("--help", "--selftest", "--template", "--bind-image", "--image")
    if any(v == "-h" or (v.startswith("--") and any(opt.startswith(v.split("=")[0]) for opt in blocked))
           for v in args):
        raise ValueError(f"{key} 只允许执行实际检查或查询")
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


def enqueue(db, manifest):
    raw = manifest.read_text(encoding="utf-8-sig")
    items = json.loads(raw) if raw.lstrip().startswith("[") else [
        json.loads(line) for line in raw.splitlines() if line.strip()]
    if not items:
        raise ValueError("任务清单为空")
    seen, inserted = set(), 0
    with db:
        db.execute("BEGIN IMMEDIATE")
        for item in items:
            key, spec = normalize(item, manifest.resolve().parent)
            if key in seen:
                raise ValueError(f"清单内 id 重复：{key}")
            seen.add(key)
            old = db.execute("SELECT spec FROM jobs WHERE id=?", (key,)).fetchone()
            if old is None:
                db.execute("INSERT INTO jobs(id,spec) VALUES (?,?)", (key, spec))
                inserted += 1
            elif old["spec"] != spec:
                raise ValueError(f"{key} 已存在且参数不同，请换用新 id")
    return inserted


def execute(spec, allow_ocr):
    command = spec["command"]
    if command in CLI_COMMANDS:
        argv = [str(HERE / "cli.py"), command, *spec["args"]]
    else:
        argv = [str(HERE / OTHER_COMMANDS[command]), *spec["args"], "--json"]
    env = os.environ.copy()
    if command != "check-output" or not allow_ocr:
        env.pop("DEEPSEEK_API_KEY", None)
    try:
        proc = subprocess.run([sys.executable, "-I", "-X", "utf8", *argv], cwd=spec["cwd"],
                              stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
                              errors="replace", timeout=spec["timeout"], env=env)
    except subprocess.TimeoutExpired:
        return -1, None, f"执行超过 {spec['timeout']} 秒"
    except OSError as exc:
        return -1, None, str(exc)
    try:
        report = json.loads(proc.stdout)
    except ValueError:
        report = None
    if not isinstance(report, dict):
        return proc.returncode or -1, None, proc.stderr.strip() or "未返回有效的 JSON 报告"
    if command == "score-card" and not proc.returncode and report.get("verified") is not True:
        return -1, report, "未返回评分结论"
    if command == "compose-prompt" and not proc.returncode and not report.get("prompt"):
        return -1, report, "未生成提示词"
    if proc.returncode:
        reason = report.get("error") or report.get("stderr") or proc.stderr.strip() or "未通过检查，见任务报告"
        return proc.returncode, report, reason
    return 0, report, None


def recover(db, retry_failed):
    """持有执行器锁后，之前的 running 一定来自已退出的执行器。"""
    with db:
        db.execute("""INSERT INTO attempts(job_id,started,finished,state,error)
                      SELECT id,started,?,'interrupted','执行器中断' FROM jobs WHERE state='running'""",
                   (time.time(),))
        db.execute("""UPDATE jobs SET state='pending', started=NULL, ready=0, attempts=attempts-1
                      WHERE state='running'""")
        if retry_failed:
            db.execute("""UPDATE jobs SET state='pending',attempts=0,ready=0,started=NULL,
                          finished=NULL,error=NULL,output=NULL,exit_code=NULL WHERE state='failed'""")


def claim(db):
    with db:
        db.execute("BEGIN IMMEDIATE")
        job = db.execute("""SELECT * FROM jobs WHERE state IN ('pending','retry')
                            ORDER BY ready,rowid LIMIT 1""").fetchone()
        now = time.time()
        if job is None:
            return None, 0
        if job["ready"] > now:
            return None, job["ready"] - now
        db.execute("""UPDATE jobs SET state='running',attempts=attempts+1,started=?,finished=NULL,
                      error=NULL,exit_code=NULL,output=NULL WHERE id=?""", (now, job["id"]))
        return db.execute("SELECT * FROM jobs WHERE id=?", (job["id"],)).fetchone(), 0


def finish(db, job, spec, result):
    code, output, error = result
    now = time.time()
    state, ready = ("failed" if code else "succeeded"), 0
    if code and job["attempts"] < spec["max_attempts"]:
        state = "retry"
        ready = now + min(300, spec["retry_delay"] * 2 ** (job["attempts"] - 1))
    payload = json.dumps(output, ensure_ascii=False) if output is not None else None
    with db:
        db.execute("""UPDATE jobs SET state=?,ready=?,finished=?,exit_code=?,output=?,error=? WHERE id=?""",
                   (state, ready, now, code, payload, error, job["id"]))
        db.execute("INSERT INTO attempts VALUES (?,?,?,?,?,?)",
                   (job["id"], job["started"], now, state, code, error))


def drain(db, args):
    # 锁覆盖整个执行周期，SQLite 写事务只覆盖领取和结果落盘，不跨子进程等待。
    with writer_lock(Path(str(args.db.resolve()) + ".lock"), timeout=0):
        recover(db, args.retry_failed)
        count = 0
        while args.limit is None or count < args.limit:
            job, wait = claim(db)
            if wait:
                time.sleep(min(wait, 1))
                continue
            if job is None:
                break
            spec = json.loads(job["spec"])
            finish(db, job, spec, execute(spec, args.allow_ocr))
            count += 1
        return count


def status(db, details=False):
    with db:
        db.execute("BEGIN")
        counts = dict(db.execute("SELECT state,count(*) FROM jobs GROUP BY state"))
        report = {"total": sum(counts.values()), "counts": counts}
        if details:
            jobs = []
            for row in db.execute("SELECT * FROM jobs ORDER BY rowid"):
                entry = dict(row)
                entry["spec"] = json.loads(entry["spec"])
                entry["output"] = json.loads(entry["output"]) if entry["output"] else None
                entry["history"] = [dict(h) for h in db.execute(
                    "SELECT * FROM attempts WHERE job_id=? ORDER BY rowid", (entry["id"],))]
                jobs.append(entry)
            report["jobs"] = jobs
        return report


def main():
    parser = argparse.ArgumentParser(description="批量任务队列，命令及参数见 README")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("enqueue").add_argument("manifest", type=Path)
    run = sub.add_parser("run", aliases=["resume"])
    run.add_argument("manifest", nargs="?", type=Path, help="可选，先幂等入队")
    run.add_argument("--retry-failed", action="store_true", help="重新给已耗尽尝试次数的任务分配预算")
    run.add_argument("--limit", type=int, help="本次最多执行多少次尝试")
    run.add_argument("--allow-ocr", action="store_true", help="允许图片检查使用环境变量配置的在线 OCR")
    sub.add_parser("status")
    for p in (sub.choices["enqueue"], run, sub.choices["status"]):
        p.add_argument("--db", type=Path, default=argparse.SUPPRESS)
        p.add_argument("--results", action="store_true", help="同时输出明细和每次尝试记录")
    args = parser.parse_args()
    try:
        if getattr(args, "limit", None) is not None and args.limit < 1:
            raise ValueError("--limit 必须大于零")
        if not args.db.exists() and not getattr(args, "manifest", None):
            raise ValueError("队列不存在，请先 enqueue 或 run 清单")
        args.db.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(args.db, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if tables and not {"jobs", "attempts"} <= tables:
                raise ValueError("指定文件不是任务队列，请使用独立的队列数据库")
            if not tables:
                if not getattr(args, "manifest", None):
                    raise ValueError("队列还没有初始化")
                db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + "\nCOMMIT;")
            report = {}
            if getattr(args, "manifest", None):
                report["enqueued"] = enqueue(db, args.manifest)
            if args.action in ("run", "resume"):
                report["executed"] = drain(db, args)
            report.update(status(db, args.results))
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return int(args.action in ("run", "resume") and bool(report["counts"].get("failed")))
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 2
    except KeyboardInterrupt:
        print("已中断，使用 resume 恢复队列", file=sys.stderr)
        return 130


if __name__ == "__main__":
    if sys.stdout and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
