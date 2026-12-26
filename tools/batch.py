"""本机 SQLite 任务队列。清单为 JSON 数组或 JSONL，路径相对清单目录。

python tools/batch.py run tasks.json --batch-id cups --results
python tools/batch.py resume --batch-id cups --workers 4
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
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import closing, nullcontext, redirect_stderr, redirect_stdout
from functools import cache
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


@cache
def _dependency_parser(is_cli):
    """参数定义固定。只在调度线程解析，每次生成独立 Namespace。"""
    if is_cli:
        return cli.build_parser()
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("source")
    for flag in ("--platform", "--scenario", "--category"):
        parser.add_argument(flag)
    return parser


class Dependency(NamedTuple):
    path: Path
    shared: bool = False


def _rule_files(atoms):
    return tuple(sorted(atoms.glob("a[0-9][0-9].json")))


def _dependencies(spec, rule_files=_rule_files):
    """与 CLI 共用参数解析，覆盖 --file=、选项顺序和评分卡指向的原图。"""
    command, argv, base = spec["command"], spec["args"], Path(spec["cwd"])
    is_cli = command in CLI_COMMANDS
    if is_cli:
        yield Dependency(HERE / "cli.py", shared=True)
        argv = [command, *argv]
    else:
        yield Dependency(HERE / OTHER_COMMANDS[command], shared=True)
    parser = _dependency_parser(is_cli)
    # 无效参数由原命令报告，不能让解析失败退出整个队列。
    try:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            args, _ = parser.parse_known_args(argv)
    except SystemExit:
        return
    atoms = REF / "_atoms"
    if command == "query-atom":
        yield Dependency(atoms / "index.json", shared=True)
    elif command == "get-template":
        if len(args.atom) == 3 and args.atom[0] == "a" and args.atom[1:].isdigit():
            yield Dependency(atoms / f"{args.atom}.json", shared=True)
    elif command == "find-rule":
        yield Dependency(atoms / "rules.json", shared=True)
        for path in rule_files(atoms):
            yield Dependency(path, shared=True)
    elif command == "validate-prompt":
        if args.file:
            yield Dependency(base / args.file)
        if args.slots:
            yield Dependency(base / args.slots)
    elif command == "check-output":
        yield Dependency(base / args.image)
        if args.require_review:
            yield Dependency(base / args.require_review)
            yield Dependency(HERE / "fidelity_score.py", shared=True)
    else:
        source = base / args.source
        yield Dependency(source)
        if command == "score-card" and source.is_file():
            try:
                card = json.loads(source.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                return
            if isinstance(card, dict) and "image_sha256" in card:
                path = card.get("image_generated")
                if isinstance(path, str) and path.strip() and "\0" not in path:
                    yield Dependency(base / path.strip())
    if command in ("validate-prompt", "compose-prompt"):
        yield Dependency(HERE / "slop_check.py", shared=True)
    if command == "check-output":
        yield Dependency(HERE / "check_image.py", shared=True)
    if command in ("compose-prompt", "check-output") or (command == "validate-prompt" and args.slots):
        yield Dependency(HERE / "rules_engine.py", shared=True)
        for name in ("platform", "scenario", "category"):
            yield Dependency(REF / "_rules" / f"{name}.json", shared=True)


def dependencies(spec):
    """保留原有的路径迭代接口。共享标记只用于内部计算。"""
    for item in _dependencies(spec):
        yield item.path


def _digest(path):
    try:
        if not path.is_file():
            return "missing"
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError as exc:
        return f"unreadable:{exc.errno}"


def fingerprint(spec, online, *, shared_digest=_digest, rule_files=_rule_files):
    files = [(str(path), shared_digest(path) if shared else _digest(path))
             for path, shared in _dependencies(spec, rule_files)]
    # 只要能区分配置缺失与已配置即可，凭据本身不参与摘要也不入库。
    mode = None
    if online:
        mode = [os.getenv("DEEPSEEK_VISION_MODEL"), os.getenv("DEEPSEEK_ENDPOINT"),
                bool(os.getenv("DEEPSEEK_API_KEY", "").strip())]
    raw = json.dumps([spec, files, mode], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _manifest_items(stream):
    first = True
    for number, raw in enumerate(stream, 1):
        try:
            line = raw.decode("utf-8-sig" if number == 1 else "utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(f"清单第 {number} 行：需要 UTF-8 编码") from exc
        if not line.strip():
            continue
        if first and line.lstrip().startswith("["):
            stream.seek(0)
            for index, item in enumerate(json.loads(stream.read().decode("utf-8-sig")), 1):
                yield f"第 {index} 项", item
            return
        first = False
        try:
            yield f"第 {number} 行", json.loads(line)
        except ValueError as exc:
            raise ValueError(f"清单第 {number} 行：{exc}") from exc


def read_manifest(path):
    specs = {}
    with path.open("rb") as stream:
        for location, item in _manifest_items(stream):
            try:
                key, spec = normalize(item, path.parent)
                if key in specs:
                    raise ValueError(f"清单内 id 重复：{key}")
                specs[key] = spec
            except ValueError as exc:
                raise ValueError(f"清单{location}：{exc}") from exc
    if not specs:
        raise ValueError("任务清单为空")
    return specs


def select_jobs(db, batch_id, specs=None):
    """单独调用后可以直接领取任务。清单执行入口将选择和版本准备放进同一事务。"""
    with db:
        inserted = _select_rows(db, batch_id, specs)
    _index_ready(db)
    return inserted


def _select_rows(db, batch_id, specs):
    db.execute("CREATE TEMP TABLE selected(rid INTEGER PRIMARY KEY, ready REAL)")
    if specs is not None:
        cursor = db.executemany("""INSERT INTO jobs(batch_id,id,spec) VALUES (?,?,?)
                                  ON CONFLICT(batch_id,id) DO NOTHING""",
                                ((batch_id, key, spec) for key, spec in specs.items()))
        db.executemany("INSERT INTO selected(rid) SELECT rowid FROM jobs WHERE batch_id=? AND id=?",
                       ((batch_id, key) for key in specs))
        return cursor.rowcount
    if batch_id is None:
        db.execute("INSERT INTO selected(rid) SELECT rowid FROM jobs")
    else:
        db.execute("INSERT INTO selected(rid) SELECT rowid FROM jobs WHERE batch_id=?", (batch_id,))
        if not db.execute("SELECT 1 FROM selected").fetchone():
            raise ValueError(f"未找到批次 {batch_id}")


def ocr_error_kind(output):
    """队列中可能同时有普通结果、带评分卡的结果和旧版记录。"""
    body = output.get("report") if isinstance(output, dict) else None
    rows = body.get("results") if isinstance(body, dict) else body
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return None
    metrics = rows[0].get("metrics", {})
    ocr = metrics.get("ocr", {}) if isinstance(metrics, dict) else None
    return ocr.get("error_kind") if isinstance(ocr, dict) else "unknown"


def prepare(db, specs, allow_ocr, retry_failed):
    """独立准备之前已选定的任务。"""
    with db:
        return _prepare(db, specs, allow_ocr, retry_failed)


def _prepare(db, specs, allow_ocr, retry_failed):
    """调用方持有写锁并管理事务。只读取判定版本所需的列，不加载离线报告。"""
    changed = 0
    # 仅在本轮准备时复用规则清单和工具、规则的摘要。用户文件、执行前后均重新读取字节。
    shared_digest = cache(_digest)
    rule_files = cache(_rule_files)
    for job in db.execute("""SELECT s.rid,j.id,j.spec,j.state,j.online,j.fingerprint,j.verdict,
                                   CASE WHEN j.online THEN j.output END AS output
                            FROM selected s CROSS JOIN jobs j ON j.rowid=s.rid"""):
        rid = job["rid"]
        spec_text = specs[job["id"]] if specs else job["spec"]
        try:
            spec = json.loads(spec_text)
            if (not isinstance(spec, dict) or not isinstance(spec.get("cwd"), str)
                    or not spec["cwd"] or "\0" in spec["cwd"]):
                raise ValueError("任务配置必须包含有效的工作目录")
            # 两版入库时都已写入默认值。残缺记录必须在领取前拒绝，避免执行到一半才找不到配置。
            missing = {"max_attempts", "retry_delay", "timeout"} - spec.keys()
            if missing:
                raise ValueError("缺少 " + "、".join(sorted(missing)))
            # 旧版本任务同样须经当前命令和授权白名单。
            normalize({k: v for k, v in spec.items() if k != "cwd"} | {"id": job["id"]}, spec["cwd"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"任务 {job['id']} 配置无效：{exc}") from exc
        online = spec["command"] == "check-output" and allow_ocr
        if job["state"] == "retry" and job["online"] and job["fingerprint"] is None:
            # 旧执行器对全部错误重试，未记录是否已请求外部服务。
            db.execute("""UPDATE jobs SET state='failed',verdict='needs_review',
                          error='旧版图片重试任务结果未知，请人工核实后显式重试' WHERE rowid=?""", (rid,))
            continue
        if job["state"] == "running":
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
        current = fingerprint(spec, online, shared_digest=shared_digest, rule_files=rule_files)
        modified = current != job["fingerprint"]
        retry_ocr = online and previous_ocr == "unavailable" and job["verdict"] == "needs_review"
        manual = retry_failed and (job["state"] == "failed" or unknown or retry_ocr)
        if modified or manual:
            bump = modified and job["state"] != "pending"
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


def _invalid_report(online, reason):
    # 子进程可能在发出请求之后异常退出。不能把无法解析的回执当作可重发的失败。
    if online:
        return Result(-1, None, f"{reason}，在线请求结果未知，请人工核实", "needs_review")
    return Result(-1, None, reason, "system_error")


def image_result(report, code, reason, online):
    body = report.get("report")
    rows = body.get("results") if isinstance(body, dict) else body
    gate = body.get("review_gate") if isinstance(body, dict) else None
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        if not online and report.get("exit") in (1, 2) and not body and code:
            return Result(code, report, reason or "图片检查参数无效", "input_error")
        return _invalid_report(online, reason or "图片检查未返回有效报告")
    entry = rows[0]
    items, metrics = entry.get("checks", []), entry.get("metrics", {})
    if (not isinstance(items, list) or not isinstance(metrics, dict)
            or not isinstance(metrics.get("ocr", {}), dict)
            or (gate is not None and not isinstance(gate, dict))
            or any(not isinstance(c, dict) or c.get("status") not in ("pass", "warn", "fail", "skipped")
                   for c in items)):
        return _invalid_report(online, "图片检查报告字段无效")
    checks = {c["status"] for c in items}
    ocr = metrics.get("ocr", {})
    verdict = entry.get("verdict")
    if online and ("ocr" in metrics or verdict == "pass"):
        status, kind = ocr.get("status"), ocr.get("error_kind")
        done = status == "done" and kind is None and verdict in ("pass", "warn", "fail")
        skipped = (status == "skipped" and verdict in ("warn", "fail")
                   and kind in ("offline", "unavailable", "unknown", "transient"))
        if not (done or skipped):
            return _invalid_report(True, "OCR 回执缺失或状态冲突")
    if verdict == "error" or (gate and gate.get("reason")):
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
    if checks & {"skipped", "warn"} or ocr.get("status") == "skipped" or verdict == "warn":
        return Result(code, report, ocr.get("reason") or reason, "needs_review")
    if verdict == "fail":
        return Result(code or 1, report, reason, "needs_revision")
    if verdict != "pass" or code:
        return _invalid_report(online, reason or "图片检查缺少结论")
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
        reason = proc.stderr.strip() or "未返回有效的 JSON 报告"
        if online:
            return _invalid_report(True, reason)
        return Result(code or -1, None, reason, "input_error" if invalid else "system_error")
    if report.get("error"):
        error = str(report["error"])
        # cli.check_output 仅这两类错误能证明尚未启动检查。解析内层回执失败也会返回 error。
        if online and not error.startswith(("图片不存在：", "--require-hash 需要同时提供 --require-review")):
            return _invalid_report(True, error)
        return Result(code or 1, report, error, "input_error")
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


def _index_ready(db):
    """只为本次执行范围建索引。领取、完成和退避都随主表事务更新，连接关闭即丢弃。"""
    with db:
        db.execute("""UPDATE selected SET ready=(
            SELECT ready FROM jobs WHERE rowid=selected.rid AND state IN ('pending','retry'))""")
        db.execute("CREATE INDEX IF NOT EXISTS temp.selected_ready ON selected(ready) WHERE ready IS NOT NULL")
        db.execute("""CREATE TEMP TRIGGER IF NOT EXISTS track_ready AFTER UPDATE OF state,ready ON main.jobs
                      BEGIN
                          UPDATE selected SET ready=CASE WHEN NEW.state IN ('pending','retry') THEN NEW.ready END
                          WHERE rid=NEW.rowid;
                      END""")


def claim(db, scope="1"):
    with db:
        db.execute("BEGIN IMMEDIATE")
        if scope == SCOPE:
            job = db.execute("""SELECT rid,ready FROM selected WHERE ready IS NOT NULL
                                ORDER BY ready,rid LIMIT 1""").fetchone()
        else:
            job = db.execute(f"""SELECT rowid AS rid,ready FROM jobs
                                 WHERE {scope} AND state IN ('pending','retry')
                                 ORDER BY ready,rowid LIMIT 1""").fetchone()
        now = time.time()
        if job is None:
            return None, 0
        if job["ready"] > now:
            return None, job["ready"] - now
        updated = db.execute("""UPDATE jobs SET state='running',attempts=attempts+1,started=?,finished=NULL,
                              error=NULL,exit_code=NULL,output=NULL,verdict=NULL
                              WHERE rowid=? AND state IN ('pending','retry') AND ready=?""",
                             (now, job["rid"], job["ready"]))
        if updated.rowcount != 1:
            raise ValueError("领取期间队列已发生变化，请重新载入")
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
        updated = db.execute("""UPDATE jobs SET state=?,ready=?,finished=?,exit_code=?,output=?,error=?,verdict=?
                                WHERE rowid=? AND state='running' AND revision=? AND attempts=? AND started=?
                                  AND batch_id=? AND id=? AND fingerprint IS ?""",
                             (state, ready, now, result.code, payload, result.error, result.verdict,
                              job["rid"], job["revision"], job["attempts"], job["started"],
                              job["batch_id"], job["id"], job["fingerprint"]))
        if updated.rowcount != 1:
            raise ValueError(f"任务 {job['id']} 的领取记录已失效，未写入过期结果")
        db.execute("""INSERT INTO attempts SELECT batch_id,id,revision,spec,fingerprint,online,started,
                      finished,state,exit_code,output,error,verdict FROM jobs WHERE rowid=?""", (job["rid"],))


def _complete(db, job, spec, online, result):
    if fingerprint(spec, online) != job["fingerprint"]:
        reason = "执行期间输入有变化，已丢弃结果"
        if online and (ocr_error_kind(result.output) == "unknown"
                       or (result.verdict == "needs_review" and result.code < 0)):
            result = Result(-1, None, f"{result.error or '在线请求结果未知'}。{reason}", "needs_review")
        else:
            result = Result(1, None, f"{reason}，请重新提交", "input_error")
    finish(db, job, spec, result)


def _workers(args):
    workers = getattr(args, "workers", 1)
    if not 1 <= workers <= 8:
        raise ValueError("--workers 须为 1 至 8 的整数")
    if workers > 1 and args.allow_ocr:
        raise ValueError("在线 OCR 只支持串行执行，请使用 --workers 1")
    return workers


def drain(db, args):
    """调度线程独占 SQLite、参数解析和指纹检查。工作线程只运行隔离的离线子进程。"""
    workers = _workers(args)
    _index_ready(db)
    count, running = 0, {}
    with ThreadPoolExecutor(max_workers=workers) if workers > 1 else nullcontext() as pool:
        while True:
            delay = 0
            while len(running) < workers and (args.limit is None or count < args.limit):
                job, delay = claim(db, SCOPE)
                if job is None:
                    break
                count += 1
                spec = json.loads(job["spec"])
                online = spec["command"] == "check-output" and args.allow_ocr
                if fingerprint(spec, online) != job["fingerprint"]:
                    finish(db, job, spec, Result(1, None, "排队期间输入有变化，请重新提交", "input_error"))
                elif pool is None:
                    _complete(db, job, spec, online, execute(spec, online))
                else:
                    running[pool.submit(execute, spec, False)] = job, spec
            if running:
                done, _ = wait(running, timeout=min(delay, 1) if delay else None, return_when=FIRST_COMPLETED)
                for future in done:
                    job, spec = running.pop(future)
                    _complete(db, job, spec, False, future.result())
            elif delay:
                time.sleep(min(delay, 1))
            else:
                return count


def unpack(row):
    item = dict(row)
    item["spec"] = json.loads(item["spec"])
    item["output"] = json.loads(item["output"]) if item["output"] else None
    return item


def status(db, details=False, scope="1", *, batch_id=None):
    params = ()
    if batch_id is not None:
        scope, params = "batch_id=?", (batch_id,)
    with db:
        db.execute("BEGIN")
        counts, verdicts, batches = Counter(), Counter(), Counter()
        for name, state, verdict, n in db.execute(f"""SELECT batch_id,state,verdict,count(*) FROM jobs
                WHERE {scope} GROUP BY batch_id,state,verdict""", params):
            batches[name] += n
            counts[state] += n
            if verdict is not None:
                verdicts[verdict] += n
        if batch_id is not None and not batches:
            raise ValueError(f"未找到批次 {batch_id}")
        report = {"total": counts.total(), "counts": dict(sorted(counts.items())),
                  "verdicts": dict(sorted(verdicts.items())), "batches": dict(batches)}
        if details:
            jobs = {}
            for row in db.execute(f"SELECT * FROM jobs WHERE {scope} ORDER BY rowid", params):
                jobs[row["batch_id"], row["id"]] = dict(unpack(row), history=[])
            # 按任务查 attempts_job 索引，只需保证每个任务内部的历史顺序。
            for row in db.execute(f"""SELECT a.* FROM
                    (SELECT rowid AS rid,batch_id,id FROM jobs WHERE {scope}) j
                    CROSS JOIN attempts a ON a.batch_id=j.batch_id AND a.job_id=j.id
                    ORDER BY j.rid,a.rowid""", params):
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
    if not executing and specs is None:
        # 当前版本队列的 status 在同一只读快照中查询，无需先复制一份任务范围。
        report.update(status(db, args.results, batch_id=args.batch_id))
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    # 同一清单的新增、改稿和中断恢复要么同时生效，要么全部撤销。
    with db:
        inserted = _select_rows(db, args.batch_id, specs)
        if specs:
            report["enqueued"] = inserted
        report["refreshed"] = _prepare(db, specs, args.allow_ocr, args.retry_failed)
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
    run.add_argument("--workers", type=int, default=1, help="离线并发子进程数，1 至 8，默认 1")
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
        _workers(args)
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
            if read_only:
                db.execute("PRAGMA query_only=ON")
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
