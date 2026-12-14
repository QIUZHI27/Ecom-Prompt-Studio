"""Small local-file primitives for the CLI. No network filesystem guarantees."""
import errno
import os
import stat
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def staged_path(target):
    """Publish a complete sibling file only after the caller finishes successfully."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=f".{target.name}.",
                                     suffix=".tmp", delete=False) as handle:
        temp = Path(handle.name)
    try:
        yield temp
        if target.is_file():
            temp.chmod(stat.S_IMODE(target.stat().st_mode))
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def write_text_atomic(path, text):
    with staged_path(path) as temp:
        with temp.open("w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())


@contextmanager
def writer_lock(path, timeout=10):
    """Keep a stable sidecar inode across replacements. Closing releases the OS lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0)
        deadline = time.monotonic() + timeout
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"等待写锁超时（{timeout}s）：{path}") from exc
                time.sleep(0.05)
        yield
