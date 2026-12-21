# -*- coding: utf-8 -*-
"""校验品牌锁并生成可复用的提示词前缀。只检查配置，不检验成图。

python tools/brand_lock.py --template
python tools/brand_lock.py main.json --json
python tools/brand_lock.py detail.json --reference main.json
python tools/brand_lock.py --selftest

退出码 0 成功，1 缺项、格式错误或与基准不一致，2 输入错误。
"""
import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCHEMA_PATH = HERE.parent / "skills/ecom-prompt-sop/references/_brand-lock.schema.json"
try:
    SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
except (OSError, ValueError) as exc:
    if __name__ != "__main__":
        raise
    print(f"无法读取品牌锁规范 {SCHEMA_PATH}，{exc}", file=sys.stderr)
    sys.exit(2)

PROPERTIES = SCHEMA["properties"]
SHARED = SCHEMA["x-shared"]
FIELDS = [(key, PROPERTIES[key]["title"]) for key in SCHEMA["required"] if key != "negative"]
TEMPLATE = {key: [] if spec["type"] == "array" else "" for key, spec in PROPERTIES.items()}


def valid_text(value, spec):
    if not isinstance(value, str):
        return False
    if "minLength" in spec:
        text = value.strip().rstrip("；;，,。").strip()
        if len(text) < spec["minLength"] or text.casefold() in {"待填", "待核", "同上", "todo"}:
            return False
    return "pattern" not in spec or re.search(spec["pattern"], value) is not None


def validate(lock):
    """只处理本项目规范使用的字符串和字符串数组，字段清单、长度、格式取自同一份规范。"""
    if not isinstance(lock, dict):
        return ["品牌锁必须是 JSON 对象"]
    problems = []
    unknown = lock.keys() - PROPERTIES.keys()
    if unknown:
        problems.append(f"未知字段 {sorted(unknown)}")
    for key, spec in PROPERTIES.items():
        label = f"{spec['title']}（{key}）"
        if key not in lock:
            if key in SCHEMA["required"]:
                problems.append(f"请补充{label}")
            continue
        value = lock[key]
        if key == "negative":
            if not isinstance(value, list) or len(value) < spec["minItems"]:
                problems.append(f"{label}至少需要一条限制")
            elif any(not valid_text(item, spec["items"]) for item in value):
                problems.append(f"{label}每一项都要写完整的限制")
        elif not valid_text(value, spec):
            hint = {"light_temp": "请用数值和 K，如 5500K",
                    "bg_color": "请用六位十六进制色值，如 #FFFFFF"}.get(key, "请填写具体文本")
            problems.append(f"{label}无效，{hint}")
    return problems


def compare(lock, reference):
    """两个输入都通过单份校验后才比较。允许各组独立指定背景、机位、镜头和版式。"""
    return [f"{PROPERTIES[key]['title']}（{key}）与基准不一致，"
            f"基准为 {reference[key]!r}，当前为 {lock[key]!r}"
            for key in SHARED if lock[key] != reference[key]]


def render(lock):
    """共用段始终放在最前面，组内设定和输出边界单独拼接。"""
    def phrase(key):
        value = lock[key].strip().rstrip("；;，,。")
        return f"{PROPERTIES[key]['title']} {value}"

    shared = "【品牌锁】" + "，".join(phrase(key) for key in SHARED) + "。"
    scene = "，".join(phrase(key) for key, _ in FIELDS if key not in SHARED)
    limits = "、".join(x.strip().rstrip("；;，,。") for x in lock["negative"])
    return {"prefix": f"{shared}{scene}。{limits}。", "shared_prefix": shared,
            "fields": {k: lock[k] for k, _ in FIELDS},
            "negative": lock["negative"], "name": lock.get("name", "")}


def selftest():
    lock = SCHEMA["examples"][0]
    fails = validate(lock)
    if not validate(TEMPLATE):
        fails.append("空模板不能作为成稿")
    if not fails:
        result = render(lock)
        if (not result["shared_prefix"].startswith("【品牌锁】")
                or not result["prefix"].startswith(result["shared_prefix"])
                or result != render(lock.copy())):
            fails.append("共用段位置或渲染稳定性异常")
        for key, _ in FIELDS:
            if lock[key] not in result["prefix"]:
                fails.append(f"渲染遗漏 {key}")
        for key in SCHEMA["required"]:
            for value in (None, "", "  ", []):
                if not validate({**lock, key: value}):
                    fails.append(f"未拦截空字段 {key}")
            incomplete = lock.copy()
            del incomplete[key]
            if not validate(incomplete):
                fails.append(f"未拦截缺项 {key}")
        for key, invalid in (("light_temp", "暖白"), ("light_temp", "5500Kfoo"),
                             ("bg_color", "纯白"), ("bg_colour", "#FFFFFF"),
                             ("negative", [" "]), ("negative", ["?"]), ("notes", 123),
                             ("light_quality", "同上"), ("fill_light", "待填")):
            if not validate({**lock, key: invalid}):
                fails.append(f"未拦截错误值 {key}={invalid!r}")
        for key in SHARED:
            if not compare({**lock, key: "其他设定"}, lock):
                fails.append(f"未识别共用字段差异 {key}")
        detail = dict(lock, lens="100mm 微距", bg_material="木纹桌面")
        if compare(detail, lock) or render(detail)["shared_prefix"] != result["shared_prefix"]:
            fails.append("场景变化影响了共用段")
    if fails:
        for failure in fails:
            print(f"FAIL {failure}", file=sys.stderr)
        return 1
    print("selftest: 模板、校验、共用段对比和稳定渲染全部通过")
    return 0


def main():
    ap = argparse.ArgumentParser(description="校验品牌锁并渲染成固定提示词前缀")
    ap.add_argument("lock", nargs="?", type=Path, help="本组品牌锁 JSON")
    ap.add_argument("--reference", type=Path, help="同款定稿品牌锁 JSON，逐项对比共用设定")
    ap.add_argument("--template", action="store_true", help="输出空白锁模板")
    ap.add_argument("--json", action="store_true", help="输出完整前缀和跨组共用段")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.reference and (not args.lock or args.template or args.selftest):
        ap.error("--reference 需要指定待校验的品牌锁")
    if args.selftest:
        return selftest()
    if args.template or not args.lock:
        print(json.dumps(TEMPLATE, ensure_ascii=False, indent=2))
        return 0

    def read(path):
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            ap.error(f"无法读取品牌锁 {path}，{exc}")

    lock = read(args.lock)
    problems = validate(lock)
    if args.reference:
        reference = read(args.reference)
        problems.extend(f"基准文件 {msg}" for msg in validate(reference))
        if not problems:
            problems = compare(lock, reference)
    if problems:
        for problem in problems:
            print(f"FAIL {problem}", file=sys.stderr)
        return 1
    result = render(lock)
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else result["prefix"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
