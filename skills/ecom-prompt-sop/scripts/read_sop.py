"""Print the authoritative SOP once, with only the requested delivery contracts."""
import argparse
import json
import re
import sys
from pathlib import Path

REF = Path(__file__).resolve().parents[1] / "references"
DIRECTORS = {"director-main": "main-image.md", "director-detail": "detail-page.md"}
SECTIONS = {"main": "①", "detail": "②", "sku": "③",
            "model": "④", "video": "④", "reverse": "⑤"}
STATIONS = {"main": "主图台", "detail": "详情页台", "sku": "SKU台",
            "model": "模特与视频台", "video": "模特与视频台", "reverse": "反推台"}


def read(name):
    return (REF / name).read_text(encoding="utf-8")


def source(key, modes):
    if key in DIRECTORS:
        if key.split("-")[1] not in modes:
            raise ValueError("导演流程和工位不一致")
        return read("directors/" + DIRECTORS[key])
    if not re.fullmatch(r"a[0-9]{2}", key):
        raise ValueError("请输入 aNN、director-main 或 director-detail")
    atom = json.loads(read(f"_atoms/{key}.json"))
    if atom["id"] != key or not atom["source_text"].strip():
        raise ValueError(f"{key} 编号不符或缺原文")
    if not any(STATIONS[m] in atom["stations"] for m in modes):
        raise ValueError(f"{key} 请至少选择一个所属工位 {atom['stations']}")
    return atom["source_text"]


def packet(key, modes, series=False, also=()):
    parts = []
    for item in dict.fromkeys([key, *also]):
        parts.extend(["# 任务规范 " + item, source(item, modes)])
    sections = re.split(r"(?m)(?=^## )", read("_output-contracts.md"))
    parts.append("# 交付核对")
    for prefix in dict.fromkeys(["通用要求", *(SECTIONS[m] for m in modes), "自检清单"]):
        matches = [s for s in sections if s.startswith("## " + prefix)]
        if len(matches) != 1:
            raise ValueError(f"无法唯一定位交付段 {prefix}")
        parts.append(matches[0])
    if series:
        parts.append(read("_brand-lock.md"))
    return "\n\n".join(parts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("key", help="aNN / director-main / director-detail")
    parser.add_argument("modes", nargs="+", choices=list(SECTIONS))
    parser.add_argument("--series", action="store_true")
    parser.add_argument("--also", action="append", default=[], help="追加规范编号，可重复")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        print(packet(args.key, args.modes, args.series, args.also))
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))
