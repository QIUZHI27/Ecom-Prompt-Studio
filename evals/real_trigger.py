# -*- coding: utf-8 -*-
"""手动验证真实引擎是否加载已安装的技能，并选择正确的执行路径。

CI 只执行内置判定逻辑的 --selftest。提供 --engine 后才会向外部引擎发送用例，可能计费。

用法：
  # 先看会跑哪些用例、大概花多少（不发请求）
  python evals/real_trigger.py --dry-run

  # 真跑（需要引擎可执行文件与凭据，按你的环境自备）
  python evals/real_trigger.py --engine "claude -p" --limit 5

  # 只跑某几条用例
  python evals/real_trigger.py --engine "claude -p" --ids 1,17,20,23

引擎约定：命令从 stdin 读提示词，把回答写到 stdout。任何满足这条约定的引擎都能接
（claude -p、zcode -p、codex exec 等）。脚本不假设具体引擎的旗标。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
CASES = HERE / "cases.json"


def load_cases():
    data = json.loads(CASES.read_text(encoding="utf-8"))
    return data.get("cases") or data.get("items") or []


def build_prompt(case):
    """真实引擎里技能由引擎自己加载，这里只发用户原话。"""
    return case.get("input") or ""


def parse_reply(text):
    """从回答里找技能名、执行路径与原子编号。真实引擎输出是自由文本，只做宽松提取。"""
    skills = set()
    for name in ("ecom-prompt-sop",):
        if name in text:
            skills.add(name)
    atoms = set(re.findall(r"\ba(\d{2})\b", text, re.I))
    # 合并后裸需求与细分场景都命中同一技能，靠导演流程文件名区分路径。
    directors = set()
    if "main-image.md" in text or "directors/main-image" in text:
        directors.add("main-image")
    if "detail-page.md" in text or "directors/detail-page" in text:
        directors.add("detail-page")
    return {
        "skills": sorted(skills),
        "atoms": ["a" + a.zfill(2) for a in sorted(atoms)],
        "directors": sorted(directors),
    }


def judge(case, reply):
    """对照用例预期判命中。只用包含匹配，避免把格式差异当成错。"""
    expect = case.get("expect") or {}
    got = parse_reply(reply)
    problems = []

    want_skill = expect.get("skill")
    if want_skill and want_skill not in got["skills"]:
        problems.append(f"未出现预期技能 {want_skill}（实际 {got['skills'] or '无'}）")

    want_atom = expect.get("atom")
    if want_atom and want_atom not in got["atoms"]:
        problems.append(f"未出现预期原子 {want_atom}（实际 {got['atoms'] or '无'}）")

    # 导演路径：期望 director 时必须出现任一导演流程文件；
    # 期望 atom 时不得只给导演流程而不给原子（原子由上面的断言单独把关）。
    if expect.get("path") == "director" and not got["directors"]:
        problems.append(f"未出现导演流程文件（实际 {got['directors'] or '无'}）")

    return (not problems), problems, got


def run_engine(engine, prompt, timeout):
    try:
        p = subprocess.run(
            engine, input=prompt, shell=True, capture_output=True,
            text=True, encoding="utf-8", timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return None, f"超时（{timeout}s）"
    except OSError as e:
        return None, f"无法启动引擎：{e}"
    if p.returncode != 0:
        return None, f"引擎退出码 {p.returncode}：{(p.stderr or '')[:200]}"
    return p.stdout or "", None


def main():
    ap = argparse.ArgumentParser(description="手动验证真实引擎的技能触发情况")
    ap.add_argument("--engine", help="引擎命令，从 stdin 读提示词、stdout 输出回答")
    ap.add_argument("--limit", type=int, help="只跑前 N 条")
    ap.add_argument("--ids", help="逗号分隔的用例 id，如 1,17,20,23")
    ap.add_argument("--timeout", type=int, default=180, help="单条超时秒数，默认 180")
    ap.add_argument("--json", action="store_true", help="输出 JSON 汇总")
    ap.add_argument("--dry-run", action="store_true", help="只列出将跑的用例，不发请求")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()

    if args.selftest:
        return selftest()

    cases = load_cases()
    if not cases:
        print(f"没有读到用例：{CASES}", file=sys.stderr)
        return 2

    if args.ids:
        want = {x.strip() for x in args.ids.split(",") if x.strip()}
        cases = [c for c in cases if str(c.get("id")) in want]
    if args.limit:
        cases = cases[: args.limit]

    if args.dry_run or not args.engine:
        print(f"将跑 {len(cases)} 条用例（真实引擎评测，可能计费）：")
        for c in cases:
            exp = c.get("expect") or {}
            print(f"  #{c.get('id')}  {c.get('input')}  →  {exp.get('skill', '-')} / {exp.get('atom', '-')}")
        if not args.engine:
            print("\n未提供 --engine，仅列出。加 --engine \"<命令>\" 才会真跑。")
        return 0

    if shutil.which(args.engine.split()[0]) is None:
        print(f"找不到引擎命令：{args.engine.split()[0]}", file=sys.stderr)
        return 2

    results = []
    for c in cases:
        reply, err = run_engine(args.engine, build_prompt(c), args.timeout)
        if err:
            results.append({"id": c.get("id"), "ok": False, "problems": [err], "got": None})
            continue
        ok, problems, got = judge(c, reply)
        results.append({"id": c.get("id"), "ok": ok, "problems": problems, "got": got})

    passed = sum(1 for r in results if r["ok"])
    if args.json:
        print(json.dumps({"total": len(results), "passed": passed, "results": results},
                         ensure_ascii=False, indent=2))
    else:
        for r in results:
            mark = "PASS" if r["ok"] else "FAIL"
            print(f"{mark}  #{r['id']}")
            for p in r["problems"]:
                print(f"      {p}")
        print(f"\n{passed}/{len(results)} 通过")

    if passed < len(results):
        print("\n有失败项。真实触发失败通常意味着 description 或路由表在实际引擎里不够强，"
              "而不是用例写错了——先看命中的是哪个技能，再决定改描述还是改判据。", file=sys.stderr)
        return 1
    return 0


def selftest():
    fails = []

    ok, problems, got = judge({"expect": {"skill": "ecom-prompt-sop", "atom": "a21"}},
                              "我用 ecom-prompt-sop 的 a21 来做")
    if not ok:
        fails.append(f"应命中却判失败：{problems}")

    ok, problems, _ = judge({"expect": {"skill": "ecom-prompt-sop", "atom": "a21"}},
                            "走 ecom-prompt-sop 的 a03")
    if ok:
        fails.append("原子不匹配应判失败")

    # 导演路径判据：合并后裸需求与细分场景技能名相同，只能靠流程文件区分
    ok, problems, _ = judge({"expect": {"skill": "ecom-prompt-sop", "path": "director"}},
                            "用 ecom-prompt-sop 的 references/directors/main-image.md")
    if not ok:
        fails.append(f"导演路径应命中却判失败：{problems}")

    ok, _, _ = judge({"expect": {"skill": "ecom-prompt-sop", "path": "director"}},
                     "走 ecom-prompt-sop 的 a21")
    if ok:
        fails.append("只给原子、没给导演流程时，path=director 应判失败")

    ok, _, _ = judge({"expect": {"atom": "a21"}}, "用 a3 做")
    if ok:
        fails.append("原子编号不完整时不应误判为 a21")

    got = parse_reply("选 a03 和 a21")
    if sorted(got["atoms"]) != ["a03", "a21"]:
        fails.append(f"原子提取错误：{got['atoms']}")

    cases = load_cases()
    if not cases:
        fails.append("用例读取失败")

    if fails:
        for f in fails:
            print("FAIL", f)
        return 1
    print("selftest: 命中判定、不匹配判定、编号提取、用例读取 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
