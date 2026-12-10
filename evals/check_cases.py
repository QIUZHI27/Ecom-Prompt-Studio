# -*- coding: utf-8 -*-
"""触发用例一致性检查（零依赖，Python 标准库）。

用途：evals/cases.json 是机器可读源，tools/trigger-cases.md 是人类可读视图。
本脚本保证两边不漂移，并确认每条预期路径在仓库里真实存在。

检查项：
1. cases.json 与 trigger-cases.md 的用例编号集合一致
2. 两边同一编号的输入文本一致
3. 两边对技能归属的判定一致（ecom-prompt-sop / 两个导演 / 不触发）
4. 两边对原子编号的断言一致；expect.atom 指向真实存在的原子文件
5. 负例必须是 skill=none，且不带 atom

用法: python evals/check_cases.py [仓库根]，退出码 0 通过，1 失败。
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
CASES_JSON = ROOT / "evals" / "cases.json"
CASES_MD = ROOT / "tools" / "trigger-cases.md"
SOP_ROOT = ROOT / "skills" / "ecom-prompt-sop"

ROW_RE = re.compile(r"^\|\s*(\d+)\s*\|\s*(.+?)\s*\|\s*(.+?)\s*\|\s*$")
SKILLS = ["ecom-prompt-sop"]


def expected_skill_from_cell(cell: str) -> str:
    if "不触发" in cell:
        return "none"
    for name in SKILLS:
        if name in cell:
            return name
    return ""


def expected_path_from_cell(cell: str) -> str:
    """从人类视图里取执行路径：导演流程标注为 director，其余命中为 atom。"""
    if "导演流程" in cell or "directors/" in cell:
        return "director"
    if "不触发" in cell:
        return "none"
    return "atom" if "ecom-prompt-sop" in cell else ""


def atom_from_cell(cell: str) -> str:
    """从人类视图的预期列里取原子编号，如 `_atoms/a21.json` → a21。"""
    m = re.search(r"_atoms/(a\d{2})\.json", cell)
    return m.group(1) if m else ""


def load_markdown_cases() -> dict:
    rows = {}
    for line in CASES_MD.read_text(encoding="utf-8").splitlines():
        m = ROW_RE.match(line.strip())
        if not m:
            continue
        num, text, expected = m.groups()
        if not num.isdigit():
            continue
        rows[int(num)] = {
            "input": text.strip(),
            "skill": expected_skill_from_cell(expected),
            "path": expected_path_from_cell(expected),
            "atom": atom_from_cell(expected),
        }
    return rows


def main() -> int:
    problems = []
    data = json.loads(CASES_JSON.read_text(encoding="utf-8"))
    cases = {int(c["id"]): c for c in data["cases"]}
    md_cases = load_markdown_cases()

    if set(cases) != set(md_cases):
        only_json = sorted(set(cases) - set(md_cases))
        only_md = sorted(set(md_cases) - set(cases))
        problems.append(f"用例编号不一致：仅 cases.json {only_json}，仅 trigger-cases.md {only_md}")

    for cid in sorted(set(cases) & set(md_cases)):
        c, md = cases[cid], md_cases[cid]
        if c["input"].strip() != md["input"]:
            problems.append(f"#{cid} 输入不一致：cases.json「{c['input']}」 vs trigger-cases.md「{md['input']}」")
        if c["expect"]["skill"] != md["skill"]:
            problems.append(f"#{cid} 技能判定不一致：cases.json {c['expect']['skill']} vs trigger-cases.md {md['skill'] or '(未识别)'}")
        if (c["expect"].get("path") or "") != md.get("path", ""):
            problems.append(f"#{cid} 路径不一致：cases.json {c['expect'].get('path') or '(空)'} vs trigger-cases.md {md.get('path') or '(空)'}")
        if c["expect"].get("atom", "") != md.get("atom", ""):
            problems.append(f"#{cid} 原子不一致：cases.json {c['expect'].get('atom') or '(空)'} vs trigger-cases.md {md.get('atom') or '(空)'}")

    atoms_dir = SOP_ROOT / "references" / "_atoms"
    for cid, c in sorted(cases.items()):
        expect = c["expect"]
        atom = expect.get("atom", "")
        path = expect.get("path")
        if expect["skill"] == "none":
            if atom:
                problems.append(f"#{cid} 负例不应带 atom")
            if path not in (None, "", "none"):
                problems.append(f"#{cid} 负例 path 应为 none，实际 {path}")
            continue
        if expect["skill"] != "ecom-prompt-sop":
            problems.append(f"#{cid} 技能名应为 ecom-prompt-sop，实际 {expect['skill']}")
            continue
        if path == "director":
            if atom:
                problems.append(f"#{cid} 导演流程不应断言原子")
            continue
        if path != "atom":
            problems.append(f"#{cid} 命中技能但 path 非法：{path!r}")
            continue
        if not atom:
            problems.append(f"#{cid} 命中原子路由但缺少 atom")
            continue
        if not (atoms_dir / f"{atom}.json").exists():
            problems.append(f"#{cid} atom {atom} 不存在（{atoms_dir / (atom + '.json')}）")

    for p in problems:
        print(f"错误: {p}")
    if problems:
        print(f"结果: 错误 {len(problems)}（不通过）")
        return 1
    print(f"结果: 用例 {len(cases)} 条，cases.json 与 trigger-cases.md 一致，路径全部有效（通过）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
