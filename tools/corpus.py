# -*- coding: utf-8 -*-
"""正样本语料库：把「已经出过好图」的提示词存下来，下次按相似度检索当范例。

为什么需要它：SOP 给的是方法，但方法教不会手感——真正让提示词变好的是「见过好的」。
把验证过的提示词连同平台、品类、场景、机检结果、人工评分一起存下来，下次同类任务先检索 top-k
作为 few-shot 范例，比让模型从零想更稳。

默认写入用户私库，检索时合并只读公开样例。--db 指定独立数据库。

用法：
  python tools/corpus.py add --title "保温杯 Amazon 白底首图" --prompt-file p.txt \\
      --platform amazon --category 百货杯壶 --scenario 首图 --score 8 --tags 白底,主图
  python tools/corpus.py search --query "保温杯 白底主图" -n 3
  python tools/corpus.py fewshot --query "保温杯 白底主图" -n 2
  python tools/corpus.py migrate                  # 预览旧 JSONL，--apply 才导入
  python tools/corpus.py health
  python tools/corpus.py recover --previous       # 预览上一版，--apply 才恢复
  python tools/corpus.py list
  python tools/corpus.py --selftest

退出码：0 正常；1 无结果或自检失败；2 输入错误。
"""
import argparse
import hashlib
import heapq
import json
import os
import re
import shutil
import sqlite3
import sys
from contextlib import closing, contextmanager, nullcontext
from itertools import pairwise
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __package__:
    from .storage import staged_path, write_text_atomic, writer_lock
else:
    if sys.flags.isolated:
        sys.path.insert(0, str(HERE))
    from storage import staged_path, write_text_atomic, writer_lock


def data_home():
    override = os.environ.get("ECOM_PROMPT_HOME")
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local"
        return Path(base) / "Ecom-Prompt-Studio"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Ecom-Prompt-Studio"
    base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
    return Path(base) / "ecom-prompt-studio"


PUBLIC = HERE.parent / "skills/ecom-prompt-sop/references/_corpus/entries.jsonl"
CORPUS_DIR = data_home() / "corpus"
ENTRIES = CORPUS_DIR / "entries.jsonl"
_WORDS = re.compile(r"[a-z0-9_-]{2,}")
_CHINESE = re.compile(r"[\u4e00-\u9fff]+")


def tokenize(text):
    """中文按连续单字和双字，英文、数字、横线及下划线按完整词。"""
    text = str(text or "").lower()
    tokens = set(_WORDS.findall(text))
    for seg in _CHINESE.findall(text):
        tokens.update(seg)
        tokens.update(a + b for a, b in pairwise(seg))
    return tokens


def _overlap(terms, text):
    """等价于 len(terms & tokenize(text))。长查询切回集合求交，限制重复扫描。"""
    if len(terms) > 64:
        return len(terms & tokenize(text))
    words = None
    count = 0
    for term in terms:
        if term.isascii():
            if words is None:
                words = set(_WORDS.findall(text.lower()))
            count += term in words
        else:
            # 中文词元只含一两个连续汉字，子串匹配不会跨过标点或空格。
            count += term in text
    return count


def validate_entry(entry, ids):
    if not isinstance(entry, dict):
        raise ValueError("样本须为 JSON 对象")
    for key in ("id", "title", "prompt"):
        if not isinstance(entry.get(key), str) or not entry[key].strip():
            raise ValueError(f"{key} 必须是非空字符串")
    if entry["id"] in ids:
        raise ValueError(f"id 已存在：{entry['id']}")
    for key in ("platform", "category", "scenario", "subject"):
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


def _line(entry):
    return json.dumps(entry, ensure_ascii=False, allow_nan=False) + "\n"


def _serialize(entries):
    return "".join(map(_line, entries))


def save(entries):
    write_text_atomic(ENTRIES, _serialize(entries))


def _copy_prefix(output, backup, stamp, digest):
    """一次读取原件，同步写入上一版和新版前缀。保留 BOM、换行及扩展字段原貌。"""
    buffer = memoryview(bytearray(256 * 1024))
    last = None
    with ENTRIES.open("rb") as source, backup.open("wb") as previous:
        while size := source.readinto(buffer):
            block = buffer[:size]
            digest.update(block)
            output.write(block)
            previous.write(block)
            last = block[-1]
        previous.flush()
        os.fsync(previous.fileno())
    if digest.hexdigest() != stamp:
        raise ValueError("复制期间语料文件发生变化，已取消录入")
    if last is not None and last != ord("\n"):
        output.write(b"\n")
        digest.update(b"\n")


def _publish(rows, stamp, *, keep_prefix=False):
    digest = hashlib.sha256()
    # 两个候选都完成并核对源文件后，才依次发布上一版与新版。
    snapshot = staged_path(_previous()) if keep_prefix else nullcontext()
    with staged_path(ENTRIES) as temp, snapshot as backup:
        with temp.open("wb") as f:
            if backup is not None:
                _copy_prefix(f, backup, stamp, digest)
            for row in rows:
                line = _line(row).encode("utf-8")
                f.write(line)
                digest.update(line)
            f.flush()
            os.fsync(f.fileno())
        if _stamp(temp) != digest.hexdigest() or (backup is not None and _stamp(backup) != stamp):
            raise ValueError("语料暂存文件或上一版校验失败，已取消写入")
        if stamp != _stamp():
            raise ValueError("写入期间语料文件发生变化，已取消录入")
    return digest.hexdigest()


def _stamp(path=None):
    # 外部恢复操作可能保留文件长度和修改时间。
    try:
        with (path or ENTRIES).open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()
    except FileNotFoundError:
        return "missing"


def _previous():
    return CORPUS_DIR / "previous.jsonl"


def _snapshot(rows):
    if rows:
        write_text_atomic(_previous(), _serialize(rows))


def _private_lock():
    if CORPUS_DIR.resolve().is_relative_to(PUBLIC.parent.resolve()):
        raise ValueError("公开样例目录只读，请为私库指定其他路径")
    CORPUS_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    return writer_lock(CORPUS_DIR / ".entries.lock")


def _required_entries(path):
    found = False
    for entry in iter_entries(path):
        found = True
        yield entry
    if not found:
        raise ValueError(f"{path} 缺失或没有有效样本，已保留原库")


def _nonempty(path):
    return list(_required_entries(path))


def _keywords(entry):
    return " ".join([entry.get("subject") or "", *entry.get("tags", [])])


def _indexed(entry):
    fields = (entry["title"], _keywords(entry), entry["prompt"])
    return tuple(" ".join(sorted(tokenize(value))) for value in fields)


def _insert(db, entry):
    validate_entry(entry, set())
    try:
        row = db.execute("INSERT INTO samples(id, payload) VALUES (?, ?)",
                         (entry["id"], json.dumps(entry, ensure_ascii=False, allow_nan=False)))
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"id 已存在：{entry['id']}") from exc
    # 保留既有中文单字、双字和英文词元，保证全文召回与原打分函数一致。
    db.execute("INSERT INTO sample_fts(rowid, title, tags, prompt) VALUES (?, ?, ?, ?)",
               (row.lastrowid, *_indexed(entry)))


def _replace_rows(db, rows, stamp):
    db.execute("DELETE FROM samples")
    db.execute("DELETE FROM sample_fts")
    for entry in rows:
        _insert(db, entry)
    db.execute("INSERT OR REPLACE INTO corpus_meta VALUES ('source', ?)", (stamp,))


def _sync(db, stamp, had_data):
    # 空白文件可以初始化新库，已有数据时则保护上次的有效记录。
    rows = _required_entries(ENTRIES) if had_data or _previous().exists() else iter_entries(ENTRIES)
    _replace_rows(db, rows, stamp)
    if stamp != _stamp():
        raise ValueError("同步期间语料文件发生变化，请重试")


def _readonly(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10))


def _private_rows():
    """预览或 FTS5 不可用时，直接读 JSONL 也要保护曾有数据的私库。"""
    rows = load()
    if not rows:
        mirror = ENTRIES.with_name(".entries.sqlite3")
        if _previous().exists():
            raise ValueError("私库文件缺失或为空，请先运行 recover")
        if mirror.exists():
            with _readonly(mirror) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='samples'").fetchone() and \
                        db.execute("SELECT 1 FROM samples LIMIT 1").fetchone():
                    raise ValueError("私库文件缺失或为空，请先运行 recover")
    return rows


@contextmanager
def database(path=None, *, rebuild=False, write=False, recover=False, restoring=False, append_only=False):
    """默认库跟随 JSONL。仅用 _insert 新增时可按 seq 追加，普通写入保留全量发布。"""
    write = write or append_only
    mirror = ENTRIES.with_name(".entries.sqlite3")
    target = Path(path) if path else mirror
    if path and target.resolve() == mirror.resolve():
        raise ValueError("默认同步库不可作为独立 --db 打开")
    if target.resolve().is_relative_to(PUBLIC.parent.resolve()):
        raise ValueError("公开样例目录只读，请指定其他数据库路径")
    if recover:
        if not target.is_file():
            raise ValueError("没有已提交的语料快照可供恢复")
        with _readonly(target) as db:
            db.execute("BEGIN")
            db.execute("SELECT 1 FROM corpus_meta LIMIT 1")
            yield db
        return
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with closing(sqlite3.connect(target, timeout=10)) as db:
        # 只读命中走快路径。首次初始化或发现外部编辑时，在写事务内重新确认。
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        initialized = "corpus_meta" in tables
        if tables and not initialized:
            raise ValueError("该数据库已用于其他用途，请指定独立的语料库文件")
        if initialized and not write and not rebuild and not restoring:
            db.execute("BEGIN")
            row = db.execute("SELECT value FROM corpus_meta WHERE key='source'").fetchone()
            if path or row == (_stamp(),):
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
            if path and db.execute("SELECT 1 FROM corpus_meta WHERE key='source'").fetchone():
                raise ValueError("不能通过独立 --db 写入其他私库的同步库")
            if restoring:
                # 恢复由调用者提供已校验的候选内容，禁止自动同步损坏的文件。
                yield db
                return
            if not path:
                row = db.execute("SELECT value FROM corpus_meta WHERE key='source'").fetchone()
                stamp = _stamp()
                changed = row != (stamp,)
                old = list(_rows(db)) if changed and not write else []
                if rebuild or changed:
                    had_data = db.execute("SELECT 1 FROM samples LIMIT 1").fetchone() is not None
                    _sync(db, stamp, had_data)
                if append_only:
                    last = db.execute("SELECT max(seq) FROM samples").fetchone()[0]
                    if last is None and next(iter_entries(ENTRIES), None) is not None:
                        raise ValueError("索引为空但语料文件有数据，请先核对并重建索引")
                elif write:
                    old = list(_rows(db))
                before = db.total_changes
            yield db
            if not path:
                if write and db.total_changes != before:
                    if append_only:
                        rows = db.execute("SELECT payload FROM samples WHERE seq>? ORDER BY seq", (last or 0,))
                        digest = _publish((json.loads(p) for (p,) in rows), stamp, keep_prefix=last is not None)
                    else:
                        _snapshot(old)
                        digest = _publish(_rows(db), stamp)
                    db.execute("INSERT OR REPLACE INTO corpus_meta VALUES ('source', ?)", (digest,))
                elif changed and not write and old and old != list(_rows(db)):
                    _snapshot(old)


def _rows(db, query=None):
    if query is None:
        cursor = db.execute("SELECT payload FROM samples ORDER BY rowid")
    else:
        terms = sorted(tokenize(query))
        if not terms:
            return
        # 词元来自 tokenize，不把用户的运算符或引号当成 FTS 语法。
        match = " OR ".join(f'"{word}"' for word in terms)
        # 相同的 rowid 直接由 FTS5 按序返回，避免对所有命中的完整文案再排序。
        cursor = db.execute("""SELECT s.payload FROM sample_fts f JOIN samples s ON s.rowid=f.rowid
                               WHERE sample_fts MATCH ? ORDER BY f.rowid""", (match,))
    for (payload,) in cursor:
        yield json.loads(payload)


def _add(db, entry, prefix):
    count = db.execute("SELECT count(*) FROM samples").fetchone()[0]
    if entry["id"] is None:
        number = count + 1
        while db.execute("SELECT 1 FROM samples WHERE id=?", (f"{prefix}{number:03d}",)).fetchone():
            number += 1
        entry = dict(entry, id=f"{prefix}{number:03d}")
    _insert(db, entry)
    return entry["id"], count + 1


def add_entry(entry, path=None, *, prefix="c"):
    if path:
        with database(path, write=True) as db:
            return _add(db, entry, prefix)
    with _private_lock():
        try:
            with database(append_only=True) as db:
                return _add(db, entry, prefix)
        except sqlite3.OperationalError as exc:
            if "no such module: fts5" not in str(exc).lower():
                raise
            print("当前 SQLite 缺 FTS5，按 JSONL 方式录入", file=sys.stderr)
            stamp = _stamp()
            entries = _private_rows()
            ids = {row["id"] for row in entries}
            if entry["id"] is None:
                number = len(entries) + 1
                while f"{prefix}{number:03d}" in ids:
                    number += 1
                entry = dict(entry, id=f"{prefix}{number:03d}")
            validate_entry(entry, ids)
            _publish([entry], stamp, keep_prefix=bool(entries))
            return entry["id"], len(entries) + 1


def read_corpus(path=None, query=None, *, include_public=False):
    public = {e["id"]: e for e in iter_entries(PUBLIC)} if include_public and not path else {}
    if not path and not (ENTRIES.exists() or ENTRIES.with_name(".entries.sqlite3").exists() or _previous().exists()):
        yield from public.values()
        return
    try:
        with database(path) as db:
            # 在全文召回之前按编号排除旧样例，防止新版不匹配时召回同编号的旧内容。
            for key in list(public):
                if db.execute("SELECT 1 FROM samples WHERE id=?", (key,)).fetchone():
                    del public[key]
            yield from _rows(db, query)
    except sqlite3.OperationalError as exc:
        # 只读技能目录或 Python 缺 FTS5 时，仍可按原来的方式检索 JSONL。
        if path or not any(msg in str(exc).lower() for msg in ("readonly", "unable to open", "no such module: fts5")):
            raise
        print(f"SQLite 不可用，使用 JSONL 检索：{exc}", file=sys.stderr)
        for row in _private_rows():
            public.pop(row["id"], None)
            yield row
    yield from public.values()


_SCENE = re.compile(r"(?:商品|产品)?(?:纯?白底图?|纯?白色?背景|主图|首图|详情页|单屏|场景图|特写图|sku图)", re.I)
_STYLE = re.compile(r"无水印|无文字|无文案|不加字|无字|高清|正面|侧面|俯拍|纯白|无阴影")


def _query_subject(query):
    # 只处理「一个商品名称 + 常见画面要求」的简单写法。纯场景词仍可泛搜。
    remainder, count = _SCENE.subn(" ", query)
    words = re.findall(r"[\w-]+", _STYLE.sub(" ", remainder))
    if count and len(words) == 1 and len(words[0]) >= 2 and not words[0].isdigit():
        return words[0]
    return None


def _matches_subject(entry, subject):
    term = subject.casefold()
    if entry.get("subject"):
        return term == entry["subject"].strip().casefold()
    # 旧库没有结构化主体。匹配连续商品名，避免仅凭一个相同的汉字命中。
    return any(term in field.casefold() for field in (entry["title"], *entry.get("tags", []), entry["prompt"]))


def score_entry(entry, q_tokens, query, platform=None, category=None, subject=None, scenario=None):
    """先满足商品和场景约束，再按标题、标签、正文和平台匹配度评分。"""
    if (category and entry.get("category") != category) or (scenario and entry.get("scenario") != scenario):
        return 0.0
    if subject and not _matches_subject(entry, subject):
        return 0.0
    s = 0.0
    s += 3.0 * _overlap(q_tokens, entry.get("title") or "")
    s += 2.0 * _overlap(q_tokens, _keywords(entry))
    s += _overlap(q_tokens, entry.get("prompt") or "")
    if not s:
        return 0.0
    if platform and entry.get("platform") == platform:
        s += 4.0
    if query and query in str(entry.get("title", "")):
        s += 6.0
    if entry.get("score"):
        s += float(entry["score"]) * 0.2   # 同分时评分高的靠前
    return s


def search(entries, query, n=3, platform=None, category=None, subject=None, scenario=None):
    q_tokens = tokenize(query)
    if not q_tokens:
        return []
    subject = subject or _query_subject(query)
    ranked = ((score_entry(e, q_tokens, query, platform, category, subject, scenario), e) for e in entries)
    return heapq.nlargest(n, (pair for pair in ranked if pair[0] > 0), key=lambda pair: pair[0])


def to_fewshot(hits):
    """把命中样本编译成可直接嵌入提示词的范例段。"""
    lines = ["下面是同类任务的已验证范例，只学结构与颗粒度，不要照抄产品与卖点："]
    for idx, (_, e) in enumerate(hits, 1):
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


def _checked_rows(db):
    if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
        raise ValueError("SQLite 完整性检查失败")
    rows, ids = [], set()
    for key, payload in db.execute("SELECT id, payload FROM samples ORDER BY rowid"):
        row = json.loads(payload)
        validate_entry(row, ids)
        if key != row["id"]:
            raise ValueError("语料库编号与记录内容不一致")
        rows.append(row)
        ids.add(key)
    return rows


def _merge(incoming, lookup, insert=None):
    """预览与执行共用去重规则。执行时逐条写入同一事务，末行冲突也会整体撤销。"""
    added = skipped = 0
    for row in incoming:
        key = row["id"]
        existing = lookup(key)
        if existing is None:
            if insert is not None:
                insert(row)
            added += 1
        elif existing != row:
            raise ValueError(f"私库已有同编号的不同内容：{key}，请在来源副本调整编号")
        else:
            skipped += 1
    return added, skipped


def migrate(args):
    if args.db or (args.source and args.legacy_db):
        raise ValueError("migrate 只向私库导入，请选择一个来源")
    if args.legacy_db:
        source = PUBLIC.with_name(".entries.sqlite3")
        with _readonly(source) as db:
            db.execute("SELECT 1 FROM corpus_meta LIMIT 1")
            rows = _checked_rows(db)
        if not rows:
            raise ValueError("旧版索引没有可迁移样本")
    else:
        source = args.source or PUBLIC
        rows = _required_entries(source)
    if args.apply:
        with _private_lock(), database(append_only=True) as db:
            def lookup(key):
                hit = db.execute("SELECT payload FROM samples WHERE id=?", (key,)).fetchone()
                return json.loads(hit[0]) if hit else None

            added, skipped = _merge(rows, lookup, lambda row: _insert(db, row))
    else:
        by_id = {e["id"]: e for e in _private_rows()}
        added, skipped = _merge(rows, by_id.get)
    return dict(source=str(source), target=str(ENTRIES), applied=args.apply,
                added=added, skipped=skipped)


def recover(args):
    if args.db:
        raise ValueError("recover 仅用于默认私库")
    with _private_lock() if args.apply else nullcontext():
        if args.previous:
            rows = _nonempty(_previous())
            if args.apply and ENTRIES.with_name(".entries.sqlite3").exists():
                # 不在已知 SQLite 损坏时先替换 JSONL，再报告重建失败。
                with database(recover=True) as db:
                    _checked_rows(db)
        else:
            with database(recover=True) as db:
                rows = _checked_rows(db)
        if not rows:
            raise ValueError("没有可恢复的样本")
        stamp = _stamp()
        report = dict(source="previous" if args.previous else "last-good", target=str(ENTRIES),
                      count=len(rows), applied=args.apply, current_sha256=stamp,
                      target_sha256=hashlib.sha256(_serialize(rows).encode()).hexdigest())
        if not args.apply:
            return report
        # 先取得写事务并完成索引，再发布 JSONL。即使内容相同也要修复过期索引。
        with database(restoring=True) as db:
            _replace_rows(db, rows, report["target_sha256"])
            if stamp != _stamp():
                raise ValueError("恢复期间语料文件发生变化，已取消恢复")
            if stamp != report["target_sha256"]:
                if stamp != "missing":
                    backup = CORPUS_DIR / f"before-recovery-{time.time_ns()}.jsonl"
                    with ENTRIES.open("rb") as src, backup.open("xb") as dest:
                        shutil.copyfileobj(src, dest)
                        dest.flush()
                        os.fsync(dest.fileno())
                    if _stamp(backup) != stamp:
                        raise ValueError("恢复前的备份校验失败")
                    report["backup"] = str(backup)
                _publish(rows, stamp)
        return report


def health(path=None):
    mirror = path or ENTRIES.with_name(".entries.sqlite3")
    info = dict(ok=True, database=str(mirror))
    try:
        if not path:
            info["public"] = len(list(iter_entries(PUBLIC)))
            info["private"] = str(ENTRIES)
            info["previous"] = len(_nonempty(_previous())) if _previous().exists() else 0
            rows = _private_rows()
            info["count"] = len(rows)
        if path or mirror.exists():
            with database(path, recover=True) as db:
                data = _checked_rows(db)
                if not path and rows != data:
                    raise ValueError("私库文件与 SQLite 内容不一致，请核对后 reindex 或 recover")
                if db.execute("SELECT count(*) FROM sample_fts").fetchone()[0] != len(data):
                    raise ValueError("全文索引条数与主表不一致")
                indexed = db.execute("""SELECT f.title, f.tags, f.prompt FROM samples AS s
                                        LEFT JOIN sample_fts AS f ON s.rowid=f.rowid ORDER BY s.rowid""")
                if any(_indexed(entry) != terms for entry, terms in zip(data, indexed, strict=True)):
                    raise ValueError("全文索引内容与主表不一致，请核对后重建索引")
                info["count"] = len(data)
        info["indexed"] = mirror.exists()
    except (OSError, sqlite3.Error, ValueError) as exc:
        info.update(ok=False, error=str(exc))
    return info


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

    a = sub.add_parser("add", help="向私库录入一条样本，公开样例只读")
    a.add_argument("--title", required=True)
    a.add_argument("--prompt-file", required=True)
    a.add_argument("--platform")
    a.add_argument("--category")
    a.add_argument("--scenario")
    a.add_argument("--subject")
    a.add_argument("--score", type=float)
    a.add_argument("--tags", default="")
    a.add_argument("--image")
    a.add_argument("--id")

    s = sub.add_parser("search", help="按相似度检索")
    s.add_argument("--json", action="store_true")
    f = sub.add_parser("fewshot", help="编译成 few-shot 范例段")
    for parser, limit in ((s, 3), (f, 2)):
        parser.add_argument("--query", required=True)
        parser.add_argument("-n", type=int, default=limit)
        parser.add_argument("--platform", help="同平台加分")
        parser.add_argument("--subject", help="指定商品名，未标注的旧样本按连续名称核对")
        parser.add_argument("--category", help="只选该品类")
        parser.add_argument("--scenario", help="只选该场景")

    sub.add_parser("list", help="列出私库和公开样例")
    sub.add_parser("reindex", help="从私库 JSONL 重建 SQLite 全文索引")
    sub.add_parser("health", help="只读核对语料文件、索引和可用快照")
    mig = sub.add_parser("migrate", help="预览导入旧版语料，默认来源为技能目录的 entries.jsonl")
    mig.add_argument("source", nargs="?", type=Path)
    mig.add_argument("--legacy-db", action="store_true", help="只读打开旧版技能目录的 .entries.sqlite3")
    mig.add_argument("--apply", action="store_true", help="将预览的新增记录写入私库")
    rec = sub.add_parser("recover", help="预览从已提交的 SQLite 快照恢复私库")
    rec.add_argument("--previous", action="store_true", help="改用独立保存的上一版 JSONL")
    rec.add_argument("--apply", action="store_true", help="备份当前文件并恢复")
    imp = sub.add_parser("import-jsonl", help="向独立数据库事务导入，重复 ID 整批回滚")
    imp.add_argument("source", nargs="?", type=Path, default=PUBLIC, help="默认导入技能目录的公开 JSONL")
    exp = sub.add_parser("export-jsonl", help="按录入顺序输出私库或指定库的 JSONL 到 stdout")
    exp.add_argument("--last-good", action="store_true", help="跳过损坏的 JSONL，导出上次提交的数据库快照")
    ap.add_argument("--db", type=Path, help="独立 SQLite 文件，使用时不合并公开样例")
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
    if args.cmd in ("migrate", "recover", "health"):
        if args.cmd == "health":
            result = health(args.db)
        else:
            result = migrate(args) if args.cmd == "migrate" else recover(args)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok", True) else 1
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
            for entry in _required_entries(args.source):
                _insert(db, entry)
                count += 1
        print(f"已导入 {count} 条")
        return 0
    if args.cmd == "export-jsonl":
        missing = not args.db and not ENTRIES.exists()
        if missing and not args.last_good and not ENTRIES.with_name(".entries.sqlite3").exists():
            return 0
        with database(args.db, recover=args.last_good or missing) as db:
            for entry in (_checked_rows(db) if args.last_good else _rows(db)):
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
        if not args.db and args.id and any(row["id"] == args.id for row in iter_entries(PUBLIC)):
            raise ValueError(f"编号与公开样例冲突：{args.id}")
        eid, count = add_entry({
            "id": args.id,
            "title": args.title,
            "platform": args.platform,
            "category": args.category,
            "scenario": args.scenario,
            "subject": args.subject,
            "score": args.score,
            "tags": [t.strip() for t in args.tags.split(",") if t.strip()],
            "image": args.image,
            "prompt": prompt,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }, args.db, prefix="c" if args.db else "p")
        print(f"已录入 {eid}，共 {count} 条")
        return 0

    if args.cmd == "list":
        found = False
        for e in read_corpus(args.db, include_public=True):
            found = True
            print(f"{e.get('id'):8} {e.get('title', '')[:40]:42} {e.get('platform') or '-':12} {e.get('score') or '-'}")
        if not found:
            print("语料库为空")
        return 0

    if args.cmd in ("search", "fewshot"):
        if args.n < 1 or not args.query.strip():
            raise ValueError("查询不能为空且 -n 必须是正整数")
        if any(value is not None and not value.strip() for value in (args.category, args.subject, args.scenario)):
            raise ValueError("品类、主体和场景不能只含空白")
        hits = search(read_corpus(args.db, args.query, include_public=True), args.query.strip(), args.n,
                      args.platform, args.category, args.subject, args.scenario)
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
