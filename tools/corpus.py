# -*- coding: utf-8 -*-
"""正样本语料库：把「已经出过好图」的提示词存下来，下次按相似度检索当范例。

为什么需要它：SOP 给的是方法，但方法教不会手感——真正让提示词变好的是「见过好的」。
把验证过的提示词连同平台、品类、场景、机检结果、人工评分一起存下来，下次同类任务先检索 top-k
作为 few-shot 范例，比让模型从零想更稳。

默认 SQLite 与 entries.jsonl 同步。--db 指定独立数据库，import-jsonl / export-jsonl 迁移。

用法：
  python tools/corpus.py add --title "保温杯 Amazon 白底首图" --prompt-file p.txt \\
      --platform amazon --category 百货杯壶 --scenario 首图 --score 8 --tags 白底,主图
  python tools/corpus.py search --query "保温杯 白底主图" -n 3
  python tools/corpus.py fewshot --query "保温杯 白底主图" -n 2
  python tools/corpus.py list
  python tools/corpus.py --selftest

退出码：0 正常；1 无结果或自检失败；2 输入错误。
"""
import argparse
import heapq
import json
import sqlite3
import sys
from contextlib import closing, contextmanager
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __package__:
    from .storage import write_text_atomic, writer_lock
else:
    if sys.flags.isolated:
        sys.path.insert(0, str(HERE))
    from storage import write_text_atomic, writer_lock

CORPUS_DIR = HERE.parent / "skills" / "ecom-prompt-sop" / "references" / "_corpus"
ENTRIES = CORPUS_DIR / "entries.jsonl"


def tokenize(text):
    """中文按 2-gram，英文数字按词。零依赖，够做相似度排序。"""
    text = str(text or "").lower()
    tokens = set()
    buf = ""
    for ch in text:
        if ch.isascii() and (ch.isalnum() or ch in "-_"):
            buf += ch
        else:
            if len(buf) >= 2:
                tokens.add(buf)
            buf = ""
            if "\u4e00" <= ch <= "\u9fff":
                tokens.add(ch)
    if len(buf) >= 2:
        tokens.add(buf)

    cn = "".join(ch if "\u4e00" <= ch <= "\u9fff" else " " for ch in text)
    for seg in cn.split():
        for i in range(len(seg) - 1):
            tokens.add(seg[i:i + 2])
    return tokens


def validate_entry(entry, ids):
    if not isinstance(entry, dict):
        raise ValueError("样本须为 JSON 对象")
    for key in ("id", "title", "prompt"):
        if not isinstance(entry.get(key), str) or not entry[key].strip():
            raise ValueError(f"{key} 必须是非空字符串")
    if entry["id"] in ids:
        raise ValueError(f"id 已存在：{entry['id']}")
    for key in ("platform", "category", "scenario"):
        if entry.get(key) is not None and not isinstance(entry[key], str):
            raise ValueError(f"{key} 必须是字符串")
    tags = entry.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise ValueError("tags 必须是字符串数组")
    score = entry.get("score")
    if score is not None and (type(score) not in (int, float) or not 1 <= score <= 10):
        raise ValueError("评分必须在 1 到 10 之间")


def iter_entries(path):
    if not path.exists():
        return
    ids = set()
    with path.open("rb") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line.decode("utf-8-sig" if number == 1 else "utf-8"))
                validate_entry(entry, ids)
            except ValueError as exc:
                raise ValueError(f"{path} 第 {number} 行：{exc}") from exc
            ids.add(entry["id"])
            yield entry


def load():
    return list(iter_entries(ENTRIES))


def save(entries):
    text = "".join(json.dumps(e, ensure_ascii=False, allow_nan=False) + "\n" for e in entries)
    write_text_atomic(ENTRIES, text)


def _stamp():
    try:
        stat = ENTRIES.stat()
    except FileNotFoundError:
        return "missing"
    return f"{stat.st_ino}:{stat.st_size}:{stat.st_mtime_ns}"


def _insert(db, entry):
    validate_entry(entry, set())
    try:
        row = db.execute("INSERT INTO samples(id, payload) VALUES (?, ?)",
                         (entry["id"], json.dumps(entry, ensure_ascii=False, allow_nan=False)))
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"id 已存在：{entry['id']}") from exc
    # 保留既有中文单字、双字和英文词元，保证全文召回与原打分函数一致。
    columns = [entry["title"], " ".join(entry.get("tags", [])), entry["prompt"]]
    db.execute("INSERT INTO sample_fts(rowid, title, tags, prompt) VALUES (?, ?, ?, ?)",
               (row.lastrowid, *(" ".join(sorted(tokenize(value))) for value in columns)))


def _sync(db, stamp):
    if stamp == "missing" and db.execute("SELECT 1 FROM samples LIMIT 1").fetchone():
        raise ValueError("entries.jsonl 已丢失，已保留数据库。请先用 export-jsonl 导出恢复")
    db.execute("DELETE FROM samples")
    db.execute("DELETE FROM sample_fts")
    for entry in iter_entries(ENTRIES):
        _insert(db, entry)
    if stamp != _stamp():
        raise ValueError("同步期间语料文件发生变化，请重试")
    db.execute("INSERT OR REPLACE INTO corpus_meta VALUES ('source', ?)", (stamp,))


@contextmanager
def database(path=None, *, rebuild=False, write=False, recover=False):
    """默认库跟随 JSONL 变更。独立库从空表开始，只在显式导入时读取 JSONL。"""
    mirror = ENTRIES.with_name(".entries.sqlite3")
    target = Path(path) if path else mirror
    if path and target.resolve() == mirror.resolve():
        raise ValueError("默认同步库不可作为独立 --db 打开")
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(target, timeout=10)) as db:
        # 只读命中走快路径。首次初始化或发现外部编辑时，在写事务内重新确认。
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        initialized = "corpus_meta" in tables
        if tables and not initialized:
            raise ValueError("该数据库已用于其他用途，请指定独立的语料库文件")
        if recover and not initialized:
            raise ValueError("没有已提交的语料快照可供恢复")
        if initialized and not write and not rebuild:
            db.execute("BEGIN")
            row = db.execute("SELECT value FROM corpus_meta WHERE key='source'").fetchone()
            if path or recover or row == (_stamp(),):
                yield db
                return
            db.rollback()
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS corpus_meta(key TEXT PRIMARY KEY, value TEXT)")
            db.execute("""CREATE TABLE IF NOT EXISTS samples(
                           seq INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, payload TEXT NOT NULL)""")
            db.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS sample_fts
                          USING fts5(title, tags, prompt, tokenize="unicode61 tokenchars '-_'")""")
            if not path:
                row = db.execute("SELECT value FROM corpus_meta WHERE key='source'").fetchone()
                stamp = _stamp()
                if rebuild or row != (stamp,):
                    _sync(db, stamp)
            yield db
            if write and not path:
                # 在提交前发布兼容副本。替换失败回滚事务，替换后意外退出则下次按新文件重建。
                if _stamp() != stamp:
                    raise ValueError("写入期间语料文件发生变化，已取消录入")
                save(_rows(db))
                db.execute("INSERT OR REPLACE INTO corpus_meta VALUES ('source', ?)", (_stamp(),))


def _rows(db, query=None):
    if query is None:
        cursor = db.execute("SELECT payload FROM samples ORDER BY rowid")
    else:
        terms = sorted(tokenize(query))
        if not terms:
            return
        # 词元来自 tokenize，不把用户的运算符或引号当成 FTS 语法。
        match = " OR ".join(f'"{word}"' for word in terms)
        cursor = db.execute("""SELECT s.payload FROM sample_fts f JOIN samples s ON s.rowid=f.rowid
                               WHERE sample_fts MATCH ? ORDER BY s.rowid""", (match,))
    for (payload,) in cursor:
        yield json.loads(payload)


def _add(db, entry):
    count = db.execute("SELECT count(*) FROM samples").fetchone()[0]
    if entry["id"] is None:
        number = count + 1
        while db.execute("SELECT 1 FROM samples WHERE id=?", (f"c{number:03d}",)).fetchone():
            number += 1
        entry = dict(entry, id=f"c{number:03d}")
    _insert(db, entry)
    return entry["id"], count + 1


def add_entry(entry, path=None):
    if path:
        with database(path, write=True) as db:
            return _add(db, entry)
    with writer_lock(CORPUS_DIR / ".entries.lock"):
        try:
            with database(write=True) as db:
                return _add(db, entry)
        except sqlite3.OperationalError as exc:
            if "no such module: fts5" not in str(exc).lower():
                raise
            print("当前 SQLite 缺 FTS5，按 JSONL 方式录入", file=sys.stderr)
            entries = load()
            ids = {row["id"] for row in entries}
            if entry["id"] is None:
                number = len(entries) + 1
                while f"c{number:03d}" in ids:
                    number += 1
                entry = dict(entry, id=f"c{number:03d}")
            validate_entry(entry, ids)
            save([*entries, entry])
            return entry["id"], len(entries) + 1


def read_corpus(path=None, query=None):
    try:
        with database(path) as db:
            yield from _rows(db, query)
    except sqlite3.OperationalError as exc:
        # 只读技能目录或 Python 缺 FTS5 时，仍可按原来的方式检索 JSONL。
        if path or not any(msg in str(exc).lower() for msg in ("readonly", "unable to open", "no such module: fts5")):
            raise
        print(f"SQLite 不可用，使用 JSONL 检索：{exc}", file=sys.stderr)
        yield from iter_entries(ENTRIES)


def score_entry(entry, q_tokens, query, platform=None, category=None):
    """标题权重高于正文；平台与品类精确命中加分。"""
    s = 0.0
    s += 3.0 * len(q_tokens & tokenize(entry.get("title", "")))
    s += 2.0 * len(q_tokens & tokenize(" ".join(entry.get("tags", []))))
    s += 1.0 * len(q_tokens & tokenize(entry.get("prompt", "")))
    if not s:
        return 0.0
    if platform and entry.get("platform") == platform:
        s += 4.0
    if category and entry.get("category") == category:
        s += 4.0
    if query and query in str(entry.get("title", "")):
        s += 6.0
    if entry.get("score"):
        s += float(entry["score"]) * 0.2   # 同分时评分高的靠前
    return s


def search(entries, query, n=3, platform=None, category=None):
    q_tokens = tokenize(query)
    if not q_tokens:
        return []
    ranked = ((score_entry(e, q_tokens, query, platform, category), e) for e in entries)
    return heapq.nlargest(n, (pair for pair in ranked if pair[0] > 0), key=lambda pair: pair[0])


def to_fewshot(hits):
    """把命中样本编译成可直接嵌入提示词的范例段。"""
    lines = ["下面是同类任务的已验证范例，只学结构与颗粒度，不要照抄产品与卖点："]
    for idx, (sc, e) in enumerate(hits, 1):
        lines.append(f"\n【范例 {idx}】{e.get('title', '')}")
        meta = []
        if e.get("platform"):
            meta.append(f"平台 {e['platform']}")
        if e.get("category"):
            meta.append(f"品类 {e['category']}")
        if e.get("scenario"):
            meta.append(f"场景 {e['scenario']}")
        if e.get("score"):
            meta.append(f"人工评分 {e['score']}/10")
        if meta:
            lines.append("（" + " · ".join(meta) + "）")
        lines.append(e.get("prompt", "").strip())
    return "\n".join(lines)


def selftest():
    fails = []
    entries = [
        {"id": "t1", "title": "保温杯 Amazon 白底首图", "platform": "amazon", "category": "百货杯壶",
         "scenario": "首图", "prompt": "纯白背景，哑光不锈钢保温杯正面，占画面 85%。", "score": 8, "tags": ["白底", "主图"]},
        {"id": "t2", "title": "口红详情页单屏", "platform": "taobao", "category": "美妆日化",
         "scenario": "详情页单屏", "prompt": "暖调背景，口红膏体特写，右侧参数卡。", "score": 7, "tags": ["详情页"]},
        {"id": "t3", "title": "背包场景图", "platform": "shopify", "category": "包包",
         "scenario": "场景图", "prompt": "街头场景，双肩包斜挎，自然光。", "score": 6, "tags": ["场景"]},
    ]

    hits = search(entries, "保温杯 白底", 2)
    if not hits or hits[0][1]["id"] != "t1":
        fails.append(f"检索排序错误：{[h[1]['id'] for h in hits]}")

    hits2 = search(entries, "口红", 2)
    if not hits2 or hits2[0][1]["id"] != "t2":
        fails.append(f"口红检索错误：{[h[1]['id'] for h in hits2]}")

    fs = to_fewshot(hits)
    if "范例 1" not in fs or "保温杯" not in fs:
        fails.append("few-shot 编译失败")

    # 平台加权
    hits3 = search(entries, "主图", 3, platform="amazon")
    if not hits3 or hits3[0][1]["id"] != "t1":
        fails.append("平台加权未生效")

    # tokenize 基本行为
    if not ({"保温", "温杯"} <= tokenize("保温杯")):
        fails.append(f"分词异常：{tokenize('保温杯')}")

    if fails:
        for f in fails:
            print("FAIL", f)
        return 1
    print("selftest: 5 组用例全部通过")
    return 0


def main():
    ap = argparse.ArgumentParser(description="正样本语料库")
    sub = ap.add_subparsers(dest="cmd")

    a = sub.add_parser("add", help="录入一条样本")
    a.add_argument("--title", required=True)
    a.add_argument("--prompt-file", required=True)
    a.add_argument("--platform")
    a.add_argument("--category")
    a.add_argument("--scenario")
    a.add_argument("--score", type=float)
    a.add_argument("--tags", default="")
    a.add_argument("--image")
    a.add_argument("--id")

    s = sub.add_parser("search", help="按相似度检索")
    s.add_argument("--query", required=True)
    s.add_argument("-n", type=int, default=3)
    s.add_argument("--platform")
    s.add_argument("--category")
    s.add_argument("--json", action="store_true")

    f = sub.add_parser("fewshot", help="编译成 few-shot 范例段")
    f.add_argument("--query", required=True)
    f.add_argument("-n", type=int, default=2)
    f.add_argument("--platform")
    f.add_argument("--category")

    sub.add_parser("list", help="列出全部条目")
    sub.add_parser("reindex", help="从当前 JSONL 重建默认数据库和全文索引")
    imp = sub.add_parser("import-jsonl", help="向独立数据库事务导入，重复 ID 整批回滚")
    imp.add_argument("source", nargs="?", type=Path, default=ENTRIES)
    exp = sub.add_parser("export-jsonl", help="按录入顺序输出 JSONL 到 stdout")
    exp.add_argument("--last-good", action="store_true", help="跳过损坏的 JSONL，导出上次提交的数据库快照")
    ap.add_argument("--db", type=Path, help="独立 SQLite 文件，默认同步 entries.jsonl")
    for parser in sub.choices.values():
        parser.add_argument("--db", type=Path, default=argparse.SUPPRESS, help="独立 SQLite 文件")

    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()

    if args.selftest:
        return selftest()

    try:
        return execute(args, ap)
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f"语料操作失败：{exc}", file=sys.stderr)
        return 2


def execute(args, ap):
    if args.cmd == "reindex":
        if args.db:
            raise ValueError("reindex 只用于默认同步库")
        with database(rebuild=True) as db:
            count = db.execute("SELECT count(*) FROM samples").fetchone()[0]
        print(f"SQLite FTS5 索引已重建，共 {count} 条")
        return 0
    if args.cmd == "import-jsonl":
        if not args.db or not args.source.is_file():
            raise ValueError("请指定独立 --db 和有效的 JSONL 来源")
        count = 0
        with database(args.db, write=True) as db:
            for entry in iter_entries(args.source):
                _insert(db, entry)
                count += 1
        print(f"已导入 {count} 条")
        return 0
    if args.cmd == "export-jsonl":
        with database(args.db, recover=args.last_good or (not args.db and not ENTRIES.exists())) as db:
            for entry in _rows(db):
                print(json.dumps(entry, ensure_ascii=False))
        return 0
    if args.cmd == "add":
        try:
            prompt = Path(args.prompt_file).read_text(encoding="utf-8-sig").strip()
        except OSError as e:
            print(f"提示词文件读取失败：{e}", file=sys.stderr)
            return 2
        if not prompt:
            print("提示词为空", file=sys.stderr)
            return 2
        eid, count = add_entry({
            "id": args.id,
            "title": args.title,
            "platform": args.platform,
            "category": args.category,
            "scenario": args.scenario,
            "score": args.score,
            "tags": [t.strip() for t in args.tags.split(",") if t.strip()],
            "image": args.image,
            "prompt": prompt,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }, args.db)
        print(f"已录入 {eid}，共 {count} 条")
        return 0

    if args.cmd == "list":
        entries = list(read_corpus(args.db))
        if not entries:
            print("语料库为空")
            return 0
        for e in entries:
            print(f"{e.get('id'):8} {e.get('title', '')[:40]:42} {e.get('platform') or '-':12} {e.get('score') or '-'}")
        return 0

    if args.cmd in ("search", "fewshot"):
        if args.n < 1 or not args.query.strip():
            raise ValueError("查询不能为空且 -n 必须是正整数")
        hits = search(read_corpus(args.db, args.query), args.query.strip(), args.n, args.platform, args.category)
        if not hits:
            print("没有匹配样本；先 add 几条已验证的提示词", file=sys.stderr)
            return 1
        if args.cmd == "fewshot":
            print(to_fewshot(hits))
            return 0
        if args.json:
            print(json.dumps([{"score": round(s, 2), "entry": e} for s, e in hits], ensure_ascii=False, indent=2))
        else:
            for s, e in hits:
                print(f"[{s:.1f}] {e.get('id')} {e.get('title')}")
                print(f"      {e.get('platform') or '-'} · {e.get('category') or '-'} · 评分 {e.get('score') or '-'}")
        return 0

    ap.print_help()
    return 0


if __name__ == "__main__":
    if sys.stdout and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
