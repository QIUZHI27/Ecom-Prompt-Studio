"""Build the two verified ZIPs and their checksum manifest without editing the checkout."""
import argparse
import hashlib
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import package_skill as pkg

VERSION = re.compile(r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}")


def prepare_source(source: Path, stage: Path, tag: str):
    for rel in pkg.collect(source):
        dest = stage / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / rel, dest)

    # The skill interface has its own version, independent of the toolkit release.
    interface = stage / pkg.SKILL / "interface.json"
    metadata = json.loads(interface.read_text("utf8"))
    metadata["toolkit_version"] = tag[1:]
    interface.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", "utf8", newline="\n")

    # Only update download links and the manual heading. Historical examples stay intact.
    for doc in ("README.md", "README.en.md", "tools/README.md"):
        path = stage / doc
        lines = path.read_text("utf8").splitlines(keepends=True)
        for i, line in enumerate(lines):
            if (doc == "tools/README.md" and i == 0) or "/releases/download/" in line or "/releases/tag/" in line:
                lines[i] = VERSION.sub(tag, line)
        path.write_text("".join(lines), "utf8", newline="\n")


def build_release(tag: str, output: Path, source: Path = ROOT):
    if not VERSION.fullmatch(tag):
        raise ValueError("Expected a stable version tag such as v1.2.3")
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp).resolve() / "source"
        prepare_source(source, stage, tag)
        assets = stage.parent / "assets"
        assets.mkdir()
        sums = []
        for name, skill_only in ((pkg.TOP, False), (Path(pkg.SKILL).name, True)):
            path = assets / f"{name}-{tag}.zip"
            info = pkg.build(path, stage, verify_first=True, skill_only=skill_only)
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            sums.append(f"{digest}  {path.name}\n")
            print(f"Verified {path.name} ({info['files']} files, {info['bytes']} bytes)")
        (assets / "SHA256SUMS.txt").write_bytes("".join(sums).encode("ascii"))
        assets.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build_release(args.tag, args.output)
