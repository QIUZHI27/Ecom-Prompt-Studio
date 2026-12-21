# -*- coding: utf-8 -*-
"""按白名单打包完整工具包，保留 tools/ 和 skills/ 的相对位置。

技能可单独安装。完整包另含可选命令行工具、双语首页与命令手册。
图片检测脚本从相邻的技能目录读取平台规则。

不打进包的内容：.cache/（可从原子 source_text 重建）、memory/、docs/、AGENTS.md、
tests、__pycache__、以及所有本机专属文件。白名单制，不在列表里的一律不进。

用法：
  python tools/package_skill.py                      # 输出 dist/Ecom-Prompt-Studio.zip
  python tools/package_skill.py --output out.zip
  python tools/package_skill.py --verify             # 出包后立即解压校验工具链可跑
  python tools/package_skill.py --selftest           # 离线自检，不出包

退出码：0 成功；1 失败。
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __package__:
    from .storage import staged_path
else:
    if sys.flags.isolated:
        sys.path.insert(0, str(HERE))
    from storage import staged_path

ROOT = HERE.parent
TOP = "Ecom-Prompt-Studio"

# 文件级白名单。开发目录内的临时语料、环境配置和试验脚本不随包分发。
SKILL = "skills/ecom-prompt-sop"
REF = f"{SKILL}/references"
PUBLIC_FILE = f"{REF}/_corpus/entries.jsonl"
# 仅发布审核过的公共样例。更新样例时人工复核后同步修改摘要，禁止自动从工作区生成。
PUBLIC_SHA256 = "ec3a5f21cf7c6f173de72b7ac08cefc89d01ae35d2c3af0afaf63adc4e66fd77"
REQUIRED_IN_ZIP = [
    "README.md", "README.en.md", "tools/README.md", "LICENSE", "CHANGELOG.md",
    "evals/cases.json", "evals/check_cases.py", "evals/README.md",
    "tools/fixtures.json", "tools/trigger-cases.md", "tools/batch.example.jsonl",
    *(f"tools/{name}.py" for name in (
        "archive_revision", "atomize", "batch", "brand_lock", "check_image", "cli", "compose_prompt", "corpus",
        "fidelity_score", "fix_stats", "gen_fixtures", "lint_skills", "package_skill",
        "rules_engine", "slop_check", "storage", "visual_audit", "vlm_review",
    )),
    *(f"{SKILL}/{name}" for name in (
        "SKILL.md", "EVAL.md", "interface.json", "agents/openai.yaml", "scripts/read_sop.py",
    )),
    *(f"{REF}/{name}" for name in (
        "_brand-lock.md", "_brand-lock.schema.json", "_index.json", "_output-contracts.md",
        "_prompt-slots.md", "writing-examples.md", "_corpus/README.md", "_corpus/entries.jsonl",
        "_atoms/index.json", "_atoms/rules.json", "_atoms/semantic.json",
        "_rules/aigc-disclosure.json", "_rules/category.json", "_rules/platform.json", "_rules/scenario.json",
        "directors/detail-page.md", "directors/main-image.md", "directors/platform-rules.md",
        "directors/tool-adaptation-detail-page.md", "directors/tool-adaptation-main-image.md",
        "directors/tools/README.md", "directors/tools/gemini-nano-banana.md", "directors/tools/gpt-image.md",
        "directors/tools/qwen-image.md", "directors/tools/seedream.md",
    )),
    *(f"{REF}/_atoms/a{i:02d}.json" for i in range(1, 35)),
]


def collect(root: Path, *, skill_only=False) -> list:
    root = root.resolve()
    files = [p for p in REQUIRED_IN_ZIP if not skill_only or p.startswith(SKILL + "/") or p == "LICENSE"]
    for rel in files:
        path = root / rel
        if not path.is_file() or path.resolve() != path:
            raise ValueError(f"白名单文件缺失或路径被重定向：{rel}")
    if not skill_only:
        for doc in ("README.md", "README.en.md", "tools/README.md", f"{SKILL}/interface.json"):
            declared = set(re.findall(r"\btools/[\w-]+\.py\b", (root / doc).read_text("utf8")))
            if declared - set(files):
                raise ValueError(f"{doc} 中的命令未入包：{sorted(declared - set(files))}")
    return sorted(files)


def member(rel, skill_only):
    if skill_only:
        return f"ecom-prompt-sop/{rel.removeprefix(SKILL + '/')}"
    return f"{TOP}/{rel}"


def public_samples(data):
    data = data.replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest() != PUBLIC_SHA256:
        raise ValueError("公共样例内容已变更，已阻止打包。请先用 corpus.py migrate 迁移旧语料并核对公共版本")
    return data


def build(output: Path, root: Path = ROOT, *, verify_first=False, skill_only=False) -> dict:
    if output.suffix.lower() != ".zip":
        raise ValueError("输出文件须使用 .zip 后缀")
    files = collect(root, skill_only=skill_only)
    with staged_path(output) as candidate:
        with zipfile.ZipFile(candidate, "w", zipfile.ZIP_DEFLATED) as archive:
            for rel in files:
                name = member(rel, skill_only)
                if rel == PUBLIC_FILE:
                    archive.writestr(name, public_samples((root / rel).read_bytes()))
                else:
                    archive.write(root / rel, name)
        if verify_first:
            problems = verify(candidate, skill_only=skill_only)
            if problems:
                raise ValueError(" / ".join(problems))
    return {"output": str(output), "files": len(files), "bytes": output.stat().st_size}


def _run(script: Path, argv: list, timeout: int = 180) -> subprocess.CompletedProcess:
    """跑子脚本，强制子进程也走 UTF-8。

    Windows 下子进程默认用 GBK 输出，父进程按 UTF-8 解会抛 UnicodeDecodeError，
    而这异常发生在读线程里，主流程拿不到、只会在 stderr 打栈——于是「检查失败」
    变成「静默跳过」，最后还打印通过。用 -X utf8 从源头统一编码。
    """
    return subprocess.run(
        [sys.executable, "-I", "-X", "utf8", str(script)] + argv,
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
        env={**os.environ, "DEEPSEEK_API_KEY": "", "ECOM_PROMPT_HOME": str(script.parents[2] / "isolated-data")},
    )


def verify(output: Path, *, skill_only=False) -> list:
    """解压到临时目录，实跑工具链。这是「装完能跑」的唯一硬证据。"""
    problems = []
    with tempfile.TemporaryDirectory() as td:
        # Windows 临时目录可能使用 RUNNER~1 等短名。给归档工具传入规范路径。
        dest = Path(td).resolve(strict=True)
        with zipfile.ZipFile(output) as archive:
            expected = [member(rel, skill_only) for rel in collect(ROOT, skill_only=skill_only)]
            if sorted(archive.namelist()) != sorted(expected):
                return ["包内文件与白名单不一致"]
            public_samples(archive.read(member(PUBLIC_FILE, skill_only)))
            archive.extractall(dest)
        if skill_only:
            script = dest / "ecom-prompt-sop" / "scripts" / "read_sop.py"
            result = _run(script, ["a26", "sku", "--also", "a25", "--series"])
            if result.returncode or result.stderr or not all(
                    f"# 任务规范 {atom}" in result.stdout for atom in ("a26", "a25")):
                problems.append("独立技能包未能读取组合 SKU 规范")
            return problems
        base = dest / TOP

        for rel in REQUIRED_IN_ZIP:
            if not (base / rel).exists():
                problems.append(f"包内缺必需文件：{rel}")
        if problems:
            return problems

        # 使用含中文和空格的目录验证真实换版，不在源码目录下运行。
        sample = dest / "归档 测试"
        sample.mkdir()
        (sample / "文案.txt").write_bytes(b"before")
        (sample / "新版.txt").write_bytes(b"after")
        (sample / "说明.txt").write_bytes(b"keep")
        checks = [
            ("lint_skills.py", [str(base)]),
            ("atomize.py", ["check"]),
            ("cli.py", ["--selftest"]),
            ("check_image.py", ["--selftest"]),
            ("slop_check.py", ["--selftest"]),
            ("rules_engine.py", ["--selftest"]),
            ("corpus.py", ["--selftest"]),
            ("corpus.py", ["reindex"]),
            ("archive_revision.py", [str(sample), "--replace", "文案.txt", "新版.txt",
                                      "--snapshot", "说明.txt"]),
            ("batch.py", ["run", str(base / "tools" / "batch.example.jsonl"),
                          "--db", str(dest / "queue.sqlite3")]),
            ("fidelity_score.py", ["--selftest"]),
            ("brand_lock.py", ["--selftest"]),
            (f"../{SKILL}/scripts/read_sop.py", ["a26", "sku", "--also", "a25", "--series"]),
        ]
        for script, argv in checks:
            proc = _run(base / "tools" / script, argv)
            if proc.returncode != 0:
                tail = ((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()[-3:]
                problems.append(f"包内 {script} {' '.join(argv)} 退出码 {proc.returncode}：{' / '.join(tail)}")
            elif (proc.stderr or "").strip():
                # 退出码 0 但 stderr 有内容，说明检查链路有没跑通的环节
                problems.append(f"包内 {script} 退出码 0 但 stderr 非空（疑静默跳过）："
                                f"{(proc.stderr or '').strip()[:200]}")

        versions = list((sample / "旧版归档").glob("*/v*/归档清单.json"))
        if len(versions) != 1 or (sample / "文案.txt").read_bytes() != b"after":
            problems.append("包内归档未完成换版")
        else:
            version = versions[0].parent
            check = _run(base / "tools/archive_revision.py", [str(sample), "--verify", str(version)])
            status = json.loads(check.stdout) if check.stdout else None
            if (check.returncode or check.stderr or not isinstance(status, dict) or status.get("status") != "committed"
                    or (version / "文案.txt").read_bytes() != b"before"
                    or (version / "说明.txt").read_bytes() != b"keep"):
                problems.append("包内归档清单或原件校验失败")

        # 2) 关键路径解析：check_image 必须能从包内读到 platform.json，而不是退回内置表
        probe = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", "-c",
             "import sys;sys.path.insert(0,sys.argv[1]);import check_image as c;"
             "print(len(c.PLATFORMS));print(c.PLATFORM_SOURCE)", str(base / "tools")],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        if probe.returncode != 0:
            problems.append(f"包内无法导入 check_image：{(probe.stderr or '').strip()[:200]}")
        else:
            lines = (probe.stdout or "").strip().splitlines()
            if len(lines) < 2:
                problems.append("包内 check_image 探测输出异常")
            elif lines[1].strip() == "builtin":
                problems.append("包内 check_image 退回了内置兜底表，未读到 platform.json（路径解析断了）")
            elif lines[0].strip() != "12":
                problems.append(f"包内平台数应为 12，实际 {lines[0].strip()}")

        # 3) 可再生缓存不得进包（靠 atomic 的 source_text 重建）
        if list(base.rglob("_mech")):
            problems.append("包内不应包含 _atoms/_mech（可再生缓存）")
    return problems


def selftest() -> int:
    """不落正式包，用临时 zip 验一遍打包 + 解压校验链路。"""
    fails = []
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "probe.zip"
        try:
            info = build(out)
        except (OSError, ValueError) as exc:
            print(f"FAIL 打包失败：{exc}")
            return 1
        if info["files"] != len(set(REQUIRED_IN_ZIP)):
            fails.append("打包清单中有重复路径")
        problems = verify(out)
        fails.extend(problems)
        build(Path(td) / "skill.zip", skill_only=True, verify_first=True)

        # 检查本地缓存和私有目录不会进入归档。
        with zipfile.ZipFile(out) as archive:
            names = archive.namelist()
        if any("memory/" in n or "docs/" in n or ".cache" in n for n in names):
            fails.append("包内混入了本机专属或可再生内容")

    if fails:
        for f in fails:
            print(f"FAIL {f}")
        return 1
    print("selftest: 打包、解压、包内工具链、路径解析、排他 全部通过")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="把仓库打成自包含技能包")
    ap.add_argument("--output")
    ap.add_argument("--skill-only", action="store_true", help="仅打包独立技能和许可证")
    ap.add_argument("--verify", action="store_true", help="出包后解压实跑工具链校验")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()

    if args.selftest:
        return selftest()

    default_name = "ecom-prompt-sop.zip" if args.skill_only else f"{TOP}.zip"
    out = Path(args.output) if args.output else ROOT / "dist" / default_name
    try:
        info = build(out, verify_first=args.verify, skill_only=args.skill_only)
    except (OSError, ValueError, zipfile.BadZipFile, subprocess.TimeoutExpired) as exc:
        print(f"FAIL 打包失败：{exc}")
        return 1
    print(f"PASS 打包 {info['files']} 个文件（{info['bytes']:,} 字节）→ {info['output']}")

    if args.verify and args.skill_only:
        print("PASS 独立技能包解压后可读取组合 SKU 规范")
    elif args.verify:
        print("PASS 解压校验：包内工具链全部可跑，platform.json 路径解析正常")
    return 0


if __name__ == "__main__":
    sys.exit(main())
