# -*- coding: utf-8 -*-
"""电商提示词工作台统一 CLI：原子检索、取模板、提示词校验、出图机检。

为什么有它：不接任何 agent 平台时，拿一条模板要走四步——读 SKILL.md、判工位、读
_atoms/aNN.json、从 templates 挑一个，全靠模型自觉，任一步错就取错。这里把四步压成
一条命令，输出 JSON，供人或任意 agent 直接消费。

五个子命令都是现有脚本与索引的薄包装，不引入新判据：
  query-atom       按品类/产物/动作定位原子（读 index.json，不做语义猜测）
  get-template     取原子里的模板 + 该原子的规则、清单、占位符
  find-rule        按 id 或正文检索规则
  validate-prompt  跑 slop_check，可选按平台/场景/品类跑 rules_engine
  check-output     跑 check_image 做平台机检

用法：
  python tools/cli.py query-atom --category 杯壶 --output 主图
  python tools/cli.py get-template --atom a21 --index 0
  python tools/cli.py validate-prompt --file prompt.txt --slots slots.json --platform amazon
  python tools/cli.py check-output out/main-01.png --platform amazon --strict
  python tools/cli.py --selftest
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __package__:
    from . import rules_engine, slop_check
else:
    if sys.flags.isolated:
        sys.path.insert(0, str(HERE))
    import rules_engine
    import slop_check

REPO_ROOT = HERE.parent
SOP_DIR = REPO_ROOT / "skills" / "ecom-prompt-sop"
ATOM_DIR = SOP_DIR / "references" / "_atoms"
INDEX_JSON = ATOM_DIR / "index.json"


def _load_index():
    if not INDEX_JSON.exists():
        return []
    return json.loads(INDEX_JSON.read_text(encoding="utf-8")).get("items") or []


def _haystack(atom):
    """索引里 categories 常为空，真实可用的匹配面是标题、任务、标签三者合并。"""
    parts = [atom.get("title") or "", atom.get("task") or ""]
    parts.extend(atom.get("tags") or [])
    parts.extend(atom.get("categories") or [])
    return " ".join(parts)


def _score(atom, category, output, action, text):
    """按索引里的结构化字段打分。命中即有依据，不猜。"""
    score = 0
    hay = _haystack(atom)
    if category and category in hay:
        score += 40
    if output:
        outs = atom.get("outputs") or []
        if any(output in o for o in outs):
            score += 25
        elif output and output in hay:
            score += 15
    if action and action in hay:
        score += 25
    if text:
        for ch in text:
            if ch.strip() and ch in hay:
                score += 1
                if score >= 90:
                    break
    return min(score, 90)


def query_atom(args):
    atoms = _load_index()
    if not atoms:
        return {"error": "原子索引缺失，先跑 python tools/atomize.py merge"}

    terms = tuple((value or "").strip() for value in (args.category, args.output, args.action, args.text))
    if not any(terms):
        return {"error": "请提供品类、产物、动作或查询文本"}
    scored = []
    for a in atoms:
        s = _score(a, *terms)
        if s > 0:
            scored.append((s, a))
    scored.sort(key=lambda x: -x[0])

    if not scored:
        return {
            "hits": [], "total_matched": 0,
            "note": "没有原子命中。检查品类是否在 34 篇覆盖范围内，或改用通用篇（a01/a02/a03）。",
        }

    hits = [{
        "atom": a.get("id"),
        "title": a.get("title"),
        "stations": a.get("stations"),
        "outputs": a.get("outputs"),
        "task": a.get("task"),
        "score": s,
    } for s, a in scored[: args.limit]]
    return {"hits": hits, "total_matched": len(scored)}


def get_template(args):
    if not args.atom:
        return {"error": "缺少 --atom，例如 a21"}

    if not re.fullmatch(r"a[0-9]{2}", args.atom):
        return {"error": "原子编号应为 aNN"}
    path = ATOM_DIR / f"{args.atom}.json"
    if not path.exists():
        return {"error": f"原子不存在：{args.atom}"}

    atom = json.loads(path.read_text(encoding="utf-8"))
    templates = atom.get("templates") or []
    picked = templates
    if args.index is not None:
        if args.index < 0 or args.index >= len(templates):
            return {"error": f"index 越界：{args.index}，该原子有 {len(templates)} 个模板"}
        picked = [templates[args.index]]

    return {
        "atom": args.atom,
        "title": atom.get("title"),
        "stations": atom.get("stations"),
        "template_count": len(templates),
        "templates": picked,
        "source_path": path.relative_to(SOP_DIR).as_posix(),
        "usage": "按 source_text 的任务阶段选模板，不要默认取第一条。",
        **({"source_text": atom["source_text"]} if not templates else {}),
        "rules": atom.get("rules") or [],
        "checklists": atom.get("checklists") or [],
        "placeholders": atom.get("placeholders") or [],
    }


def _run_script(script, argv, timeout=60, *, offline=False):
    try:
        p = subprocess.run(
            [sys.executable, "-X", "utf8", str(HERE / script)] + argv,
            env={**os.environ, "DEEPSEEK_API_KEY": ""} if offline else None,
            capture_output=True, text=True, encoding="utf-8", timeout=timeout,
        )
        return {"exit": p.returncode, "stdout": (p.stdout or "").strip(), "stderr": (p.stderr or "").strip()}
    except subprocess.TimeoutExpired:
        return {"exit": -1, "stdout": "", "stderr": f"{script} 超时（{timeout}s）"}
    except OSError as e:
        return {"exit": -1, "stdout": "", "stderr": f"{script} 无法执行：{e}"}


def validate_prompt(args):
    if args.slots is not None and not args.slots.strip():
        return {"error": "--slots 路径不能为空"}
    if not args.slots and (args.scenario or args.category):
        return {"error": "--scenario 和 --category 需要提供 --slots 才能校验"}
    if args.file:
        prompt = Path(args.file).read_text(encoding="utf-8-sig")
    else:
        prompt = "" if not sys.stdin or sys.stdin.isatty() else sys.stdin.read().removeprefix("\ufeff")
    if not prompt.strip():
        return {"error": "缺少提示词：用 --file 指定文件，或从 stdin 管道传入"}

    report = slop_check.report(args.file or "<stdin>", prompt)
    # 保留原 exit/stdout/stderr 供已有调用方使用，新增结构化结果供 agent 直接读取。
    out = {"slop": {
        "exit": int(bool(report["counts"]["error"])), "stderr": "",
        "stdout": json.dumps([report], ensure_ascii=False, indent=2),
        "issues": report["issues"], "counts": report["counts"],
    }}
    if args.slots:
        slots = json.loads(Path(args.slots).read_text(encoding="utf-8-sig"))
        rules_engine.check_shape(slots)
        rules = rules_engine.load_rules()
        platform = rules_engine.platform_key(args.platform or slots.get("platform") or "generic")
        scenario = args.scenario or slots.get("scenario")
        issues = rules_engine.validate(slots, rules, platform, scenario, args.category)
        out["rules"] = {
            "exit": int(any(i["level"] == "error" for i in issues)), "stderr": "",
            "stdout": rules_engine.format_issues(issues).strip(), "issues": issues, "platform": platform,
        }
        if not any(i["id"] in ("platform", "scenario") for i in issues):
            out["rules"]["policy"] = rules_engine.policy_summary(
                rules_engine.resolve_policy(rules, platform, scenario, args.category or slots.get("category")))
    else:
        out["rules"] = {"skipped": "未提供 --slots，只检查自由文本"}
    return out


def check_output(args):
    if not Path(args.image).is_file():
        return {"error": f"图片不存在：{args.image}"}
    argv = [args.image, "--platform", args.platform, "--json"]
    if args.strict:
        argv.append("--strict")
    if getattr(args, "require_hash", False):
        if not args.require_review:
            return {"error": "--require-hash 需要同时提供 --require-review"}
        argv.append("--require-hash")
    if getattr(args, "require_review", None):
        argv.extend(["--require-review", args.require_review])
    if args.scenario:
        argv.extend(["--scenario", args.scenario])
    if args.allow_ocr:
        argv.append("--allow-ocr")
    result = _run_script("check_image.py", argv, timeout=120, offline=not args.allow_ocr)
    if result["stdout"]:
        result["report"] = json.loads(result["stdout"])
    elif result["exit"] == 0:
        return {"error": "图片检查没有返回结果"}
    return result


def find_rule(args):
    """按关键词或 id 查规则，返回规则全文与所属原子。

    规则全文只在原子里存一份，rules.json 只做定位——这里按 id 回原子取正文。
    """
    if not args.query.strip():
        return {"error": "缺少 --query（关键词或规则 id）"}

    path = ATOM_DIR / "rules.json"
    if not path.exists():
        return {"error": "规则索引缺失，先跑 python tools/atomize.py merge"}

    items = json.loads(path.read_text(encoding="utf-8")).get("items") or []
    q = args.query.strip()
    by_id = bool(re.fullmatch(r"a[0-9]{2}\.r[0-9a-f]*(?:-[0-9]+)?", q))
    cache, out, total = {}, [], 0
    for r in items:
        if by_id and not r["id"].startswith(q):
            continue
        if by_id and len(out) >= args.limit:
            total += 1
            continue
        aid = r["atom"]
        if not re.fullmatch(r"a[0-9]{2}", aid):
            raise ValueError(f"规则索引原子编号不合法：{aid}")
        if aid not in cache:
            atom = json.loads((ATOM_DIR / f"{aid}.json").read_text(encoding="utf-8"))
            cache[aid] = {rule["id"]: rule["text"] for rule in atom["rules"]}
        text = cache[aid].get(r["id"])
        if not text:
            raise ValueError(f"规则索引与原子不一致：{r['id']}，请运行 atomize.py check")
        if not by_id and q not in text:
            continue
        total += 1
        if len(out) >= args.limit:
            continue
        out.append({
            "id": r["id"], "atom": aid, "atom_title": r.get("title"),
            "line": r.get("line"), "stations": r.get("stations"),
            "categories": r.get("categories"), "text": text,
        })
    return {"query": q, "hits": out, "total_matched": total}


class JsonParser(argparse.ArgumentParser):
    def error(self, message):
        print(json.dumps({"error": message}, ensure_ascii=False))
        self.exit(2)


def build_parser():
    ap = JsonParser(
        prog="cli.py",
        description="电商提示词工作台 CLI：原子检索 / 取模板 / 提示词校验 / 出图机检",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("query-atom", help="按品类/产物/动作定位原子")
    p.add_argument("--category", help="品类，如 百货杯壶、美妆日化、服饰")
    p.add_argument("--output", help="产物，如 主图、详情页、SKU图、模特图、视频")
    p.add_argument("--action", help="动作，如 生成、反推、翻新、批量、翻译")
    p.add_argument("--text", help="用户原话，用于关键词兜底打分")
    p.add_argument("--limit", type=int, default=3, help="最多返回几条，默认 3")
    p.set_defaults(func=query_atom)

    p = sub.add_parser("get-template", help="取原子的模板、规则、清单与占位符")
    p.add_argument("--atom", required=True, help="原子编号，如 a21")
    p.add_argument("--index", type=int, help="只取第几个模板（从 0 开始）")
    p.set_defaults(func=get_template)

    p = sub.add_parser("validate-prompt", help="反 AI 感自查 + 可选规则引擎校验")
    p.add_argument("--file", help="提示词文件路径；省略则从 stdin 读")
    p.add_argument("--platform", help="平台 id，如 amazon")
    p.add_argument("--scenario", help="场景，如 首图")
    p.add_argument("--category", help="品类")
    p.add_argument("--slots", help="五槽位 JSON 文件路径；提供后才跑规则引擎")
    p.set_defaults(func=validate_prompt)

    p = sub.add_parser("check-output", help="出图后平台机检", allow_abbrev=False)
    p.add_argument("--scenario", help="按指定场景检查，省略时沿用平台默认阈值")
    p.add_argument("--allow-ocr", action="store_true", help="仅本次允许把图片发给配置的在线 OCR 服务")
    p.add_argument("image", help="图片路径")
    p.add_argument("--platform", required=True, help="平台 id，如 amazon、taobao、tmall")
    p.add_argument("--strict", action="store_true", help="严格模式：警告或跳过检查也算失败")
    p.add_argument("--require-hash", action="store_true", help="要求评分卡绑定图片 SHA-256")
    p.add_argument("--require-review", metavar="评分卡", help="要求单张图片通过保真评分")
    p.set_defaults(func=check_output)

    p = sub.add_parser("find-rule", help="按关键词或规则 id 查规则全文与所属原子")
    p.add_argument("--query", required=True, help="关键词，或规则 id（如 a21.re5d4b02d34f3）")
    p.add_argument("--limit", type=int, default=5, help="最多返回几条，默认 5")
    p.set_defaults(func=find_rule)

    return ap


def selftest():
    """离线自检：不打网络、不碰真实密钥，只验索引与原子可读。"""
    fails = []
    atoms = _load_index()
    if len(atoms) != 34:
        fails.append(f"原子索引应为 34 条，实际 {len(atoms)}")

    ns = argparse.Namespace(category="杯壶", output="主图", action=None, text=None, limit=3)
    hits = query_atom(ns).get("hits") or []
    if not hits:
        fails.append("query-atom 对「杯壶+主图」无命中")
    elif hits[0]["atom"] != "a21":
        fails.append(f"杯壶主图应首选 a21，实际 {hits[0]['atom']}")

    tpl = get_template(argparse.Namespace(atom="a21", index=0))
    if not tpl.get("templates"):
        fails.append("get-template 取 a21 模板失败")
    if tpl.get("error"):
        fails.append(f"get-template 报错：{tpl['error']}")

    miss = get_template(argparse.Namespace(atom="a99", index=None))
    if not miss.get("error"):
        fails.append("不存在的原子应返回 error")

    # 文件输入与退出码，stdin 另由 evals/test_backend.py 覆盖。
    with tempfile.TemporaryDirectory() as td:
        probe = Path(td) / "p.txt"
        probe.write_text("8k masterpiece 极致完美的保温杯主图", encoding="utf-8")
        v = validate_prompt(argparse.Namespace(file=str(probe), platform=None, scenario=None,
                                              category=None, slots=None))
        if not any(i["category"] == "空洞堆词" for i in v["slop"]["issues"]):
            fails.append("堆词提示词应被 slop_check 报出空洞堆词")

        # 退出码必须传递子脚本结论：绝对化用语是 error，CLI 整体必须非零
        bad = Path(td) / "bad.txt"
        bad.write_text("全网最低价，国家级品质。", encoding="utf-8")
        rc = main(["validate-prompt", "--file", str(bad), "--platform", "amazon"])
        if rc == 0:
            fails.append("含绝对化用语的提示词应让 CLI 返回非零退出码（假绿）")

    # check-output 的返回形态与 validate-prompt 不同：exit 在顶层而非子键。
    # 这处曾漏判（子脚本 exit=1 但 CLI 返回 0），所以单独验一次灰度图。
    try:
        from PIL import Image
        with tempfile.TemporaryDirectory() as td:
            grey = Path(td) / "grey.png"
            Image.new("RGB", (1200, 1200), (208, 208, 208)).save(grey)
            result = _run_script("cli.py", ["check-output", str(grey), "--platform", "amazon"],
                                 offline=True)
            if result["exit"] != 1 or json.loads(result["stdout"]).get("exit") != 1:
                fails.append("灰底图机检应让 CLI 返回非零退出码（假绿，顶层 exit 未传递）")
    except ImportError:
        pass  # 无 Pillow 时跳过这项；check_image 自己会标 skipped 并返回 2

    # 规则索引：571 条必须全在，且能按关键词回查正文
    rules_json = ATOM_DIR / "rules.json"
    if not rules_json.exists():
        fails.append("规则索引 rules.json 缺失，跑 atomize.py merge")
    else:
        idx = json.loads(rules_json.read_text(encoding="utf-8"))
        if idx.get("count") != 571:
            fails.append(f"规则索引应 571 条，实际 {idx.get('count')}")
        got = find_rule(argparse.Namespace(query="白底", limit=3))
        if not got.get("hits"):
            fails.append("find-rule 对「白底」无命中")
        elif not any("白底" in (h.get("text") or "") for h in got["hits"]):
            fails.append("find-rule 返回的规则正文不含关键词")

    if fails:
        for f in fails:
            print("FAIL", f)
        return 1
    print("selftest: 索引、定位、取模板、堆词拦截 全部通过")
    return 0


def main(argv=None):
    if (argv if argv is not None else sys.argv[1:]) == ["--selftest"]:
        return selftest()

    args = build_parser().parse_args(argv)
    try:
        if getattr(args, "limit", 1) < 1:
            raise ValueError("--limit 必须是正整数")
        result = args.func(args)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        result = {"error": f"{args.cmd} 失败：{exc}"}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    # 退出码必须反映真实结论，否则调用方（CI / agent）会把「检查发现问题」当成通过。
    # 两种返回形态都要覆盖：
    #   validate-prompt 把子脚本结果嵌在 slop / rules 键里
    #   check-output 直接就是子脚本结果，exit 在顶层
    if result.get("error"):
        return 1
    if result.get("exit") not in (None, 0):
        return 1
    for key in ("slop", "rules"):
        part = result.get(key)
        if isinstance(part, dict) and part.get("exit") not in (None, 0):
            return 1
    return 0


if __name__ == "__main__":
    if sys.stdout and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    if sys.stdin and not sys.stdin.isatty():
        sys.stdin.reconfigure(encoding="utf-8")
    sys.exit(main())
