# 命令行工具

在完整工具包根目录运行以下命令。使用 Codex 看图、检查单图或读取文字时，无需运行这些脚本。

## 查找提示词与规则

```bash
python tools/corpus.py search --query "保温杯 白底" -n 3
python tools/cli.py find-rule --query "白底" --limit 2
python tools/cli.py validate-prompt --file prompt.txt
```

语料默认与原有 JSONL 同步。独立数据库的导入与导出选项见 `python tools/corpus.py --help`。

## 批量运行

```bash
python tools/batch.py run tools/batch.example.jsonl --results
python tools/batch.py status --results
python tools/batch.py resume
```

按[示例清单](batch.example.jsonl)逐行填写任务，文件路径相对清单所在目录。默认离线执行，失败按 `max_attempts` 限制重试。中断后用 `resume` 续跑，已成功的任务会跳过。重试已耗尽次数的失败任务用 `resume --retry-failed`。

## 绑定评分卡

```bash
python tools/fidelity_score.py --template --image main.png > card.json
```

对照实拍填写 `card.json` 中的 `answers` 和 `defects`，保留图片路径与 SHA-256。运行 `python tools/fidelity_score.py card.json --require-hash` 可核对文件内容并计算评分。

## 可选的图片检测脚本

**运行前检查环境变量。** 独立脚本使用 Pillow 读取像素。配置 `DEEPSEEK_API_KEY` 后，以下命令会把图片发给外部视觉服务识别文字。仅需本地检查时，请确保当前进程未设置该密钥。跳过的检查项不计为通过。

```bash
python tools/cli.py check-output main.png --platform amazon
```

可加 `--require-review card.json --require-hash` 同时核对评分卡。需要拦截跳过的检查项时加 `--strict`。
