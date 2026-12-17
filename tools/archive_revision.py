"""Archive one explicitly selected revision of local project deliverables."""
import argparse
import hashlib
import json
import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

if __package__:
    from .storage import staged_path, writer_lock
else:
    from storage import staged_path, writer_lock

LOCAL = timezone(timedelta(hours=8))
ARCHIVE = "旧版归档"
INDEX = "归档清单.json"
EXCLUDED = {ARCHIVE, "_旧版归档", "文案备份", "1：1旧版", "旧版1：1"}


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def regular(root, name, *, staged=False):
    path = root / name
    if (not path.is_relative_to(root) and not staged) or ".." in path.parts:
        raise ValueError(f"文件超出归档范围 {path}")
    if (path.resolve(strict=True) != path or not path.is_file()
            or any(p in EXCLUDED or p.endswith("备份") for p in path.parts)
            or any(":" in p for p in path.parts[1:])):
        raise ValueError(f"不能处理链接、历史文件或非常规文件 {path}")
    return path


@dataclass
class Change:
    action: str
    old: Path
    new: Path | None
    old_hash: str
    new_hash: str | None


def plan(root, requests):
    changes, originals, inputs = [], set(), set()
    for action, name, source in requests:
        if action not in ("snapshot", "replace", "supersede"):
            raise ValueError(f"未知归档操作 {action}")
        old = regular(root, name)
        if old in originals or old.relative_to(root).parts[0].casefold() == INDEX.casefold():
            raise ValueError(f"重复选择或清单名称冲突 {old}")
        originals.add(old)
        new = None if action == "snapshot" else regular(root, source, staged=action == "replace")
        if new is not None:
            if new.stat().st_size == 0 or old.samefile(new):
                raise ValueError(f"新版为空或和原件是同一文件 {new}")
            inputs.add(new)
        change = Change(action, old, new, digest(old), digest(new) if new else None)
        if action != "replace" or change.new_hash != change.old_hash:
            changes.append(change)
    if originals & inputs:
        raise ValueError("同一批不能将待替换原件作为新版来源")
    return changes


def reserve(store, stamp):
    day = store / stamp.date().isoformat()
    if day.resolve() != day:
        raise ValueError(f"归档目录经过链接 {day}")
    day.mkdir(parents=True, exist_ok=True)
    number = max((int(p.name[1:]) for p in day.iterdir()
                  if re.fullmatch(r"[vV][0-9]+", p.name)), default=0)
    while True:
        number += 1
        version = day / f"v{number:03d}"
        try:
            version.mkdir()
            return version
        except FileExistsError:
            continue


def check(path, expected):
    if path.resolve(strict=True) != path or digest(path) != expected:
        raise ValueError(f"内容发生变化或校验失败 {path}")


def publish(change, saved):
    check(saved, change.old_hash)
    check(change.new, change.new_hash)
    if change.action == "replace":
        with staged_path(change.old) as temp:
            shutil.copyfile(change.new, temp)
            check(temp, change.new_hash)
            check(change.old, change.old_hash)
    else:
        # Keep the independent archive copy even when the old path had hard links.
        check(change.old, change.old_hash)
        change.old.unlink()


def restore(change, saved):
    check(saved, change.old_hash)
    if change.action == "supersede":
        with saved.open("rb") as src, change.old.open("xb") as dest:
            shutil.copyfileobj(src, dest)
        shutil.copystat(saved, change.old)
    else:
        with staged_path(change.old) as temp:
            shutil.copy2(saved, temp)
            check(temp, change.old_hash)
            check(change.old, change.new_hash)
    check(change.old, change.old_hash)


def archive(root, requests, *, now=None):
    root = Path(root).absolute()
    if not root.is_dir() or root.resolve() != root or any(p in EXCLUDED for p in root.parts):
        raise ValueError(f"无效的归档根目录 {root}")
    changes = plan(root, requests)
    if not changes:
        return None
    shared = root / "1-PSD与面料数据"
    store = (shared if shared.is_dir() else root) / ARCHIVE
    lock = store / ".archive.lock"
    if lock.resolve() != lock or (lock.exists() and not lock.is_file()):
        raise ValueError(f"归档锁路径无效 {lock}")
    with writer_lock(lock, timeout=120):
        # Another revision might have completed while we waited.
        for change in changes:
            check(change.old, change.old_hash)
            if change.new:
                check(change.new, change.new_hash)
        stamp = (now or datetime.now(LOCAL)).astimezone(LOCAL)
        return commit(root, reserve(store, stamp), stamp, changes)


def commit(root, version, stamp, changes):
    records, done = [], []
    try:
        for change in changes:
            relative = change.old.relative_to(root)
            saved = version / relative
            saved.parent.mkdir(parents=True, exist_ok=True)
            with change.old.open("rb") as src, saved.open("xb") as dest:
                shutil.copyfileobj(src, dest, length=1024 * 1024)
            shutil.copystat(change.old, saved)
            check(saved, change.old_hash)
            check(change.old, change.old_hash)
            successor = change.new if change.action == "supersede" else change.old
            records.append({"path": relative.as_posix(), "bytes": saved.stat().st_size,
                            "sha256": change.old_hash, "action": change.action,
                            "successor": successor.relative_to(root).as_posix() if change.new else None,
                            "new_sha256": change.new_hash})
        with (version / INDEX).open("x", encoding="utf-8") as output:
            json.dump({"time": stamp.isoformat(timespec="seconds"), "version": version.name,
                       "root": str(root), "files": records}, output, ensure_ascii=False, indent=2)
        for change in changes:
            if change.action == "snapshot":
                continue
            saved = version / change.old.relative_to(root)
            publish(change, saved)
            done.append((change, saved))
            check(saved, change.old_hash)
            check(change.new if change.action == "supersede" else change.old, change.new_hash)
    except BaseException as error:
        conflicts = []
        for change, saved in reversed(done):
            try:
                restore(change, saved)
            except (OSError, ValueError):
                conflicts.append(str(change.old))
        detail = f"换版失败，保留备份 {version}。{error}"
        if conflicts:
            detail += "。须核对未能回退的文件 " + ", ".join(conflicts)
        with (version / "换版未完成.log").open("x", encoding="utf-8") as log:
            log.write(detail)
        raise RuntimeError(detail) from error
    return version


def main():
    parser = argparse.ArgumentParser(description="每次为一款或一批公共文件创建一个可恢复的旧版。")
    parser.add_argument("root", help="款目录或批次根目录")
    parser.add_argument("--snapshot", action="append", default=[], metavar="OLD", help="只备份原件")
    parser.add_argument("--replace", action="append", nargs=2, default=[], metavar=("OLD", "STAGED"),
                        help="已核验的暂存文件替换同名旧稿")
    parser.add_argument("--supersede", action="append", nargs=2, default=[], metavar=("OLD", "NEW"),
                        help="改名新版已在正式位置，将旧稿移入归档")
    args = parser.parse_args()
    requests = [("snapshot", path, None) for path in args.snapshot]
    requests += [("replace", old, new) for old, new in args.replace]
    requests += [("supersede", old, new) for old, new in args.supersede]
    if not requests:
        parser.error("请明确指定要归档的原件")
    try:
        print(archive(args.root, requests) or "内容相同，无需换版")
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
