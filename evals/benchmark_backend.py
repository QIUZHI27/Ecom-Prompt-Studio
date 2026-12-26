"""离线 CLI 基准。仅运行受信任的源码副本，每轮在新临时目录验证输出。"""
import argparse
import hashlib
import json
import os
import platform
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def trial(root, work, workers):
    env = dict(os.environ, ECOM_PROMPT_HOME=str(work / "data"), DEEPSEEK_API_KEY="")
    times = {}

    def run(name, tool, *args):
        command = [sys.executable, "-I", "-B", "-X", "utf8", root / "tools" / tool, *args]
        start = time.perf_counter_ns()
        proc = subprocess.run(command, cwd=work, env=env, check=False, capture_output=True, encoding="utf8",
                              stdin=subprocess.DEVNULL, timeout=120)
        if name:
            times[name] = round((time.perf_counter_ns() - start) / 1e6, 3)
        require(proc.returncode == 0 and not proc.stderr, f"{name or tool} 失败 {proc.stdout[:300]} {proc.stderr[:300]}")
        return proc.stdout

    query = {"command": "query-atom", "args": ["--category", "杯壶", "--limit", "1"]}
    rule = {"command": "find-rule", "args": ["--query", "白底", "--limit", "2"]}
    manifest = work / "tasks.jsonl"
    manifest.write_text("".join(json.dumps(dict(rule if i % 5 == 4 else query, id=str(i))) + "\n"
                                for i in range(300)), encoding="utf8")
    for name, inserted in (("enqueue_300", 300), ("recheck_300", 0)):
        data = json.loads(run(name, "batch.py", "--db", "jobs.db", "enqueue", manifest))
        require(data["counts"] == {"pending": 300} and data["enqueued"] == inserted
                and data["refreshed"] == 0, f"{name} 入队或去重错误")

    tasks = work / "queries.json"
    tasks.write_text(json.dumps([dict(query, id=str(i)) for i in range(40)]), encoding="utf8")
    for n in sorted({1, workers}):
        options = ["--workers", str(n)] if n > 1 else []
        data = json.loads(run(f"execute_40_w{n}", "batch.py", "--db", f"q{n}.db", "run",
                              tasks, "--results", *options))
        require(data["counts"] == {"succeeded": 40} and data["executed"] == 40, "执行次数错误")
        require([job["id"] for job in data["jobs"]] == list(map(str, range(40))), "结果顺序错误")
        require(all(job["output"]["hits"][0]["atom"] == "a21" and len(job["history"]) == 1
                    for job in data["jobs"]), "查询结果或历史记录错误")

    path = work / "data/corpus/entries.jsonl"
    path.parent.mkdir(parents=True)
    prompt = "哑光不锈钢保温杯，正面朝前，主体位于中央，保持清晰，白底，SKU-12 圆角。" * 5
    with path.open("w", encoding="utf8", newline="\n") as stream:
        for i in range(3000):
            row = {"id": str(i), "title": f"白底主图 保温杯试样 {i}", "subject": "保温杯", "category": "合成样例",
                   "prompt": prompt + str(i), "score": 1 + i % 10, "tags": ["商品", "白底"]}
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    original = path.read_bytes()
    run("reindex_3000", "corpus.py", "reindex")
    # search 自身也能建库，必须在检索之前确认 reindex 确实完成了索引。
    uri = path.with_name(".entries.sqlite3").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        require(db.execute("SELECT count(*) FROM samples").fetchone() == (3000,), "重建后主表条数错误")
        matches = db.execute("SELECT count(*) FROM sample_fts WHERE sample_fts MATCH '白底'").fetchone()
        require(matches == (3000,), "全文索引召回错误")
    hits = json.loads(run("search_3000", "corpus.py", "search", "--query", "白底主图", "-n", "5",
                          "--category", "合成样例", "--json"))
    require([(h["entry"]["id"], h["score"]) for h in hits] ==
            [(str(i), 39.0) for i in range(9, 50, 10)], "语料排名或分数错误")
    source = work / "sample.txt"
    source.write_text("合成保温杯", encoding="utf8")
    run("append_3000", "corpus.py", "add", "--title", "追加样例", "--prompt-file", source,
        "--id", "benchmark-append")
    require(path.with_name("previous.jsonl").read_bytes() == original, "上一版内容不一致")
    require(json.loads(path.read_bytes().splitlines()[-1])["id"] == "benchmark-append", "追加记录错误")
    health = json.loads(run(None, "corpus.py", "health"))
    require(health["ok"] and health["count"] == 3001 and health["indexed"], "语料或索引不一致")
    return times


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, help="可选的受信任旧版源码目录，必须包含 tools 和 skills")
    parser.add_argument("--rounds", type=int, default=5, help="每版预热一次后的测量次数")
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 9), help="当前版额外测量的离线并发数")
    args = parser.parse_args()
    if args.rounds <= 0:
        parser.error("--rounds 必须为正数")
    sources = [("current", ROOT, args.workers)]
    if args.baseline:
        base = args.baseline.resolve()
        if base == ROOT or not (base / "skills").is_dir():
            parser.error("--baseline 须指向另一份完整源码")
        sources.insert(0, ("baseline", base, 1))
    report = {"python": platform.python_version(), "os": platform.system(), "sqlite": sqlite3.sqlite_version,
              "rounds": args.rounds, "warmups": 1, "unit": "ms"}
    for label, root, _ in sources:
        tools = [root / "tools" / name for name in ("batch.py", "corpus.py")]
        if not all(path.is_file() for path in tools):
            parser.error(f"{root} 缺少后端脚本")
        report[label] = {"sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in tools},
                         "samples": {}}
    for i in range(args.rounds + 1):
        for label, root, workers in (sources if i % 2 == 0 else reversed(sources)):
            with tempfile.TemporaryDirectory() as td:
                times = trial(root, Path(td).resolve(), workers)
            if i:
                for name, elapsed in times.items():
                    report[label]["samples"].setdefault(name, []).append(elapsed)
    for label, _, _ in sources:
        report[label]["median"] = {key: round(statistics.median(values), 3)
                                   for key, values in report[label]["samples"].items()}
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
