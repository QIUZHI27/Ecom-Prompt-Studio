"""Archive one explicitly selected revision of local project deliverables."""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

if __package__:
    from .storage import staged_path, write_text_atomic, writer_lock
else:
    if sys.flags.isolated:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    from storage import staged_path, write_text_atomic, writer_lock

LOCAL = timezone(timedelta(hours=8))
ARCHIVE = "旧版归档"
INDEX = "归档清单.json"
STATE = ".revision.json"
LOG = "换版未完成.log"
RESERVED = {name.casefold() for name in (INDEX, STATE, LOG)}
FINISHED = {"committed", "rolled_back"}
EXCLUDED = {ARCHIVE, "_旧版归档", "文案备份", "1：1旧版", "旧版1：1"}


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _path(root, name, *, staged=False):
    """Keep all write targets inside root, including temporarily missing originals."""
    if not isinstance(name, (str, Path)) or not name:
        raise ValueError("无效的文件路径")
    path = root / name
    if path == root or (not path.is_relative_to(root) and not staged) or ".." in path.parts:
        raise ValueError(f"文件超出归档范围 {path}")
    if (path.resolve() != path or path.is_symlink()
            or any(p in EXCLUDED or p.endswith("备份") for p in path.parts)
            or any(":" in p for p in path.parts[1:])):
        raise ValueError(f"不能处理链接、历史文件或非常规文件 {path}")
    return path


def regular(root, name, *, staged=False):
    path = _path(root, name, staged=staged)
    if not path.is_file():
        raise ValueError(f"需要常规文件 {path}")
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
        if old in originals or old.relative_to(root).parts[0].casefold() in RESERVED:
            raise ValueError(f"重复选择或清单名称冲突 {old}")
        originals.add(old)
        new = None if action == "snapshot" else regular(root, source, staged=action == "replace")
        if new is not None:
            if new.stat().st_size == 0 or old.samefile(new):
                raise ValueError(f"新版为空或和原件是同一文件 {new}")
            if action == "supersede" and new.relative_to(root).parts[0].casefold() in RESERVED:
                raise ValueError(f"新版名称与归档记录冲突 {new}")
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
    if path.resolve(strict=True) != path or not path.is_file() or digest(path) != expected:
        raise ValueError(f"内容发生变化或校验失败 {path}")


def _copy_new(source, dest, expected):
    """Create a complete copy, never replacing an existing file or hard link."""
    if dest.resolve() != dest or dest.is_symlink():
        raise ValueError(f"拒绝写入重定向路径 {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, suffix=".tmp", delete=False) as output:
        temp = Path(output.name)
    try:
        with source.open("rb") as src, temp.open("wb") as target:
            shutil.copyfileobj(src, target, length=1024 * 1024)
            target.flush()
            os.fsync(target.fileno())
        check(temp, expected)
        shutil.copystat(source, temp)
        if os.name == "nt":
            temp.rename(dest)  # On Windows rename refuses to overwrite.
        else:
            os.link(temp, dest)
    finally:
        temp.unlink(missing_ok=True)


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
        _copy_new(saved, change.old, change.old_hash)
    else:
        with staged_path(change.old) as temp:
            shutil.copy2(saved, temp)
            check(temp, change.old_hash)
            check(change.old, change.new_hash)
    check(change.old, change.old_hash)


def _layout(root):
    root = Path(root).absolute()
    if not root.is_dir() or root.resolve() != root or any(p in EXCLUDED for p in root.parts):
        raise ValueError(f"无效的归档根目录 {root}")
    shared = root / "1-PSD与面料数据"
    store = (shared if shared.is_dir() else root) / ARCHIVE
    lock = store / ".archive.lock"
    if lock.resolve() != lock or lock.is_symlink() or (lock.exists() and not lock.is_file()):
        raise ValueError(f"归档锁路径无效 {lock}")
    return root, store, lock


def _version(store, name):
    if not isinstance(name, (str, Path)):
        raise ValueError("无效的归档版本路径")
    version = store / name
    if (version.parent.parent != store or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", version.parent.name)
            or not re.fullmatch(r"v\d{3,}", version.name) or version.resolve() != version
            or not version.is_dir()):
        raise ValueError(f"版本须为本目录下的 YYYY-MM-DD/v001 或其绝对路径 {version}")
    return version


def _saved(root, version, change):
    saved = version / change.old.relative_to(root)
    if saved.resolve() != saved or saved.is_symlink():
        raise ValueError(f"归档副本路径无效 {saved}")
    return saved


def _json(path):
    if path.resolve() != path or not path.is_file():
        raise ValueError(f"归档记录缺失或经过链接 {path}")
    data = json.loads(path.read_text("utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"归档记录格式无效 {path}")
    return data


def _checkpoint(version, state, status, **fields):
    state.update(status=status, **fields)
    write_text_atomic(version / STATE, json.dumps(state, ensure_ascii=False, indent=2))


def _intent(root, version, stamp, changes):
    """Keep the manifest immutable and record its checksum in the progress file."""
    files = []
    for c in changes:
        successor = c.new if c.action == "supersede" else c.old
        files.append({"path": c.old.relative_to(root).as_posix(), "bytes": c.old.stat().st_size,
                      "action": c.action, "sha256": c.old_hash, "new_sha256": c.new_hash,
                      "successor": successor.relative_to(root).as_posix() if c.new else None,
                      "staged": str(c.new) if c.action == "replace" else None})
    data = {"schema": 2, "time": stamp.isoformat(timespec="seconds"), "version": version.name,
            "root": str(root), "files": files}
    write_text_atomic(version / INDEX, json.dumps(data, ensure_ascii=False, indent=2))
    state = {"manifest_sha256": digest(version / INDEX), "backed_up": 0, "published": 0}
    _checkpoint(version, state, "preparing")
    return state


def _load(root, version):
    data = _json(version / INDEX)
    if (data.get("version") != version.name or data.get("root") != str(root)
            or not isinstance(data.get("files"), list) or not data["files"]):
        raise ValueError(f"归档清单与当前目录不匹配 {version}")
    if data.get("schema") == 2:
        state = _json(version / STATE)
        check(version / INDEX, state.get("manifest_sha256"))
        if (not isinstance(state.get("status"), str)
                or state["status"] not in FINISHED | {"preparing", "publishing", "rolling_back"}
                or any(type(state.get(key)) is not int or not 0 <= state[key] <= len(data["files"])
                       for key in ("published", "backed_up"))):
            raise ValueError("归档进度无效")
    elif "schema" not in data and not (version / STATE).exists():
        state = {"status": "legacy"}
    else:
        raise ValueError("不支持的清单版本")
    changes, targets, inputs = [], set(), set()
    for f in data["files"]:
        if not isinstance(f, dict) or f.get("action") not in ("replace", "supersede", "snapshot"):
            raise ValueError("无效的归档动作")
        old = _path(root, f.get("path"))
        if (f["path"] != old.relative_to(root).as_posix() or old in targets
                or old.relative_to(root).parts[0].casefold() in RESERVED):
            raise ValueError(f"重复或保留路径 {old}")
        targets.add(old)
        new = None
        if f["action"] == "supersede":
            new = _path(root, f.get("successor"))
        elif f["action"] == "replace" and state["status"] != "legacy":
            # An explicitly supplied external staged file is read-only.
            new = _path(root, f.get("staged"), staged=True)
        if new:
            inputs.add(new)
        hashes = [f.get("sha256")] + ([f.get("new_sha256")] if new else [])
        if not all(isinstance(h, str) and re.fullmatch("[0-9a-f]{64}", h) for h in hashes):
            raise ValueError("无效的归档摘要")
        c = Change(f["action"], old, new, f["sha256"], f.get("new_sha256"))
        saved = _saved(root, version, c)
        if saved.exists() and saved.stat().st_size != f.get("bytes"):
            raise ValueError(f"归档副本长度不匹配 {saved}")
        changes.append(c)
    if targets & inputs:
        raise ValueError("归档目标与新版来源重叠")
    return changes, state


def verify(root, version):
    """Verify archived bytes independently of later edits to the working files."""
    root, store, _ = _layout(root)
    version = _version(store, version)
    changes, state = _load(root, version)
    for c in changes:
        check(_saved(root, version, c), c.old_hash)
    return {"version": str(version), "status": state["status"], "verified": len(changes)}


def pending(root):
    root, store, _ = _layout(root)
    results = []
    if not store.exists():
        return results
    for day in sorted(store.iterdir()):
        if not (re.fullmatch(r"\d{4}-\d{2}-\d{2}", day.name) and day.resolve() == day and day.is_dir()):
            continue
        for version in sorted(day.glob("v[0-9]*")):
            if not re.fullmatch(r"v\d{3,}", version.name):
                continue
            try:
                _version(store, version)
                if not (version / STATE).exists():
                    # Old manifests lack progress. An explicit failure log is actionable.
                    data = _json(version / INDEX)
                    if "schema" not in data and not (version / LOG).exists():
                        continue
                    status = "unknown"
                else:
                    status = _json(version / STATE).get("status")
                if status in FINISHED:
                    continue
            except (ValueError, OSError, TypeError):
                status = "unreadable"
            results.append({"version": str(version), "status": status})
    return results


def archive(root, requests, *, now=None):
    root, store, lock = _layout(root)
    changes = plan(root, requests)
    if not changes:
        return None
    with writer_lock(lock, timeout=120):
        # Rerunning an interrupted command must not split one batch across versions.
        targets = {c.old for c in changes if c.action != "snapshot"}
        if targets:
            for item in pending(root):
                if item["status"] in ("preparing", "publishing", "rolling_back"):
                    version = Path(item["version"])
                    previous = _json(version / INDEX)
                    if previous.get("root") == str(root) and any(
                            isinstance(f, dict) and isinstance(f.get("path"), str)
                            and root / f["path"] in targets for f in previous.get("files", [])):
                        raise ValueError(f"同一文件有未完成版本，请先用 --recover 检查 {version}")
        # Another revision might have completed while we waited.
        for change in changes:
            check(change.old, change.old_hash)
            if change.new:
                check(change.new, change.new_hash)
        stamp = (now or datetime.now(LOCAL)).astimezone(LOCAL)
        return commit(root, reserve(store, stamp), stamp, changes)


def _prepare(root, version, state, changes):
    """Finish every backup before publishing the first replacement."""
    for i, c in enumerate(changes, 1):
        saved = _saved(root, version, c)
        if not saved.exists():
            check(c.old, c.old_hash)
            _copy_new(c.old, saved, c.old_hash)
        check(c.old, c.old_hash)
        check(saved, c.old_hash)
        _checkpoint(version, state, "preparing", backed_up=i)


def _forward(root, version, state, changes, done):
    if state["status"] == "preparing":
        _prepare(root, version, state, changes)
        _checkpoint(version, state, "publishing")
    skip = {c.old for c in done}
    for i, c in enumerate(changes, 1):
        if c.action == "snapshot" or c.old in skip:
            continue
        saved = _saved(root, version, c)
        # Recovery can detect an extra published item from bytes after a hard exit.
        _checkpoint(version, state, "publishing", current=i, published=len(done))
        publish(c, saved)
        done.append(c)
        check(saved, c.old_hash)
        check(c.new if c.action == "supersede" else c.old, c.new_hash)
        _checkpoint(version, state, "publishing", current=None, published=len(done))
    _checkpoint(version, state, "committed", current=None, published=len(done))


def _rollback(root, version, state, changes):
    """Preserve the current generation before restoring any selected originals."""
    if changes and not state.get("before_rollback"):
        snapshots = {}
        for c in changes:
            current = c.new if c.action == "supersede" else c.old
            check(current, c.new_hash)
            snapshots[current] = Change("snapshot", current, None, c.new_hash, None)
        stamp = datetime.now(LOCAL)
        backup = reserve(version.parent.parent, stamp)
        _intent(root, backup, stamp, snapshots.values())
        _checkpoint(version, state, "rolling_back", before_rollback=str(backup),
                    current=None, published=len(changes), restored=0)
    if changes:
        backup = _version(version.parent.parent, state["before_rollback"])
        snapshots, progress = _load(root, backup)
        if not all(c.action == "snapshot" for c in snapshots):
            raise ValueError("回退前备份必须是快照")
        if progress["status"] in {"preparing", "publishing"}:
            _forward(root, backup, progress, snapshots, [])
        if verify(root, backup)["status"] != "committed":
            raise ValueError("回退前快照尚未完成")
        for c in changes:
            current = c.new if c.action == "supersede" else c.old
            check(backup / current.relative_to(root), c.new_hash)
    for count, c in enumerate(reversed(changes), state["published"] - len(changes) + 1):
        restore(c, _saved(root, version, c))
        _checkpoint(version, state, "rolling_back", restored=count)
    _checkpoint(version, state, "rolled_back", current=None, restored=state["published"])


def commit(root, version, stamp, changes):
    state = _intent(root, version, stamp, changes)
    done = []
    try:
        _forward(root, version, state, changes, done)
    except BaseException as error:
        detail = f"换版失败，保留备份 {version}。{error}"
        if done:
            try:
                _rollback(root, version, state, done)
            except (OSError, ValueError, RuntimeError) as exc:
                detail += f"。回退未完成 {exc}"
        with (version / LOG).open("x", encoding="utf-8") as log:
            log.write(detail)
        raise RuntimeError(detail) from error
    return version


def _inspect(root, version, state, changes):
    """A process may die after changing a file but before checkpointing it."""
    done, files = [], []
    forward = state["status"] in {"preparing", "publishing"}
    backward = state["status"] != "committed" or any(c.action != "snapshot" for c in changes)
    ordinal = 0
    for i, c in enumerate(changes, 1):
        item = {"path": c.old.relative_to(root).as_posix()}
        files.append(item)
        try:
            saved = _saved(root, version, c)
            if not saved.exists() and state["status"] == "preparing":
                check(c.old, c.old_hash)
                item["backup"] = "pending"
            else:
                check(saved, c.old_hash)
                item["backup"] = "verified"
            if c.action == "snapshot":
                item["live"] = "snapshot"
                continue
            ordinal += 1
            if c.action == "supersede":
                check(c.new, c.new_hash)
                published = not c.old.exists()
            else:
                published = c.old.is_file() and digest(c.old) == c.new_hash
            # Only the in-flight operation can differ from persisted publish progress.
            if (state["status"] != "rolling_back" and state.get("current") != i
                    and published != (ordinal <= state["published"])):
                raise ValueError("现场内容与已记录的发布进度冲突")
            if published:
                done.append(c)
                item["live"] = "new"
            else:
                check(c.old, c.old_hash)
                item["live"] = "old"
                if forward and c.action == "replace":
                    try:
                        check(c.new, c.new_hash)
                    except (OSError, ValueError) as exc:
                        forward = False
                        item["staged_error"] = str(exc)
        except (OSError, ValueError) as exc:
            item.update(live="conflict", error=str(exc))
            forward = backward = False
    return done, {"version": str(version), "status": state["status"], "files": files,
                  "can_continue": forward, "can_rollback": backward}


def recover(root, version, action="preview"):
    root, store, lock = _layout(root)
    version = _version(store, version)
    if action not in {"preview", "continue", "rollback"}:
        raise ValueError("未知恢复方式")
    with writer_lock(lock, timeout=120):
        changes, state = _load(root, version)
        if state["status"] in {"legacy", "rolled_back"}:
            if state["status"] == "legacy" and action != "preview":
                raise ValueError("旧清单缺少进度，不能自动恢复")
            if action == "continue":
                raise ValueError("版本已回退，请按需创建新版本")
            return dict(verify(root, version), can_continue=False, can_rollback=False)
        if state["status"] == "committed" and action == "continue":
            return verify(root, version)
        done, preview = _inspect(root, version, state, changes)
        if action == "preview":
            return preview
        if not preview["can_" + action]:
            raise ValueError("存在冲突或缺失文件，请先用 --recover 预览各项状态")
        if action == "continue":
            _forward(root, version, state, changes, done)
        else:
            if state["status"] == "preparing":
                _prepare(root, version, state, changes)
            _rollback(root, version, state, done)
        return {"version": str(version), "status": state["status"],
                "before_rollback": state.get("before_rollback")}


def main():
    parser = argparse.ArgumentParser(description="每次为一款或一批公共文件创建一个可恢复的旧版。")
    parser.add_argument("root", help="款目录或批次根目录")
    parser.add_argument("--snapshot", action="append", default=[], metavar="OLD", help="只备份原件")
    parser.add_argument("--replace", action="append", nargs=2, default=[], metavar=("OLD", "STAGED"),
                        help="已核验的暂存文件替换同名旧稿")
    parser.add_argument("--supersede", action="append", nargs=2, default=[], metavar=("OLD", "NEW"),
                        help="改名新版已在正式位置，将旧稿移入归档")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--pending", action="store_true", help="列出未完成的版本")
    mode.add_argument("--verify", metavar="VERSION", help="校验归档清单与副本")
    mode.add_argument("--recover", metavar="VERSION", help="预览恢复，版本格式 YYYY-MM-DD/v001 或绝对路径")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--continue", dest="action", action="store_const", const="continue", help="继续发布")
    action.add_argument("--rollback", dest="action", action="store_const", const="rollback", help="先备份现版再回退")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    args = parser.parse_args()
    requests = [("snapshot", path, None) for path in args.snapshot]
    requests += [("replace", old, new) for old, new in args.replace]
    requests += [("supersede", old, new) for old, new in args.supersede]
    if args.action and not args.recover:
        parser.error("--continue 和 --rollback 仅可配合 --recover")
    if bool(requests) == bool(args.pending or args.verify or args.recover):
        parser.error("请单独指定归档原件、查询或恢复操作")
    try:
        if args.pending:
            result = pending(args.root)
        elif args.verify:
            result = verify(args.root, args.verify)
        elif args.recover:
            result = recover(args.root, args.recover, args.action or "preview")
        else:
            version = archive(args.root, requests)
            if not args.json:
                print(version or "内容相同，无需换版")
                return
            result = {"version": str(version) if version else None, "status": "committed" if version else "unchanged"}
        print(json.dumps(result, ensure_ascii=False, indent=None if args.json else 2))
    except (OSError, RuntimeError, ValueError) as exc:
        message = json.dumps({"error": str(exc)}, ensure_ascii=False) if args.json else str(exc)
        parser.exit(1, f"{message}\n")


if __name__ == "__main__":
    main()
