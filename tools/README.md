# 命令行工具 · v3.5.0

在源码或完整工具包根目录使用 Python 3.12。图片像素检查需要 Pillow。只用 Codex 看图或读字时，无需运行这些命令。

## 私有语料与历史数据

```bash
python tools/corpus.py search --query "保温杯 白底" --subject 保温杯 --category 百货杯壶 --scenario 首图 --json
python tools/corpus.py add --prompt-file prompt.txt --title "米白杯主图" --subject 保温杯 --scenario 首图 --category 百货杯壶
python tools/corpus.py health
```

新增内容保存在个人数据目录。Windows 默认使用 `%LOCALAPPDATA%\Ecom-Prompt-Studio\corpus`，也可用环境变量 `ECOM_PROMPT_HOME` 指向单独的数据根目录。私库包含完整文案，队列历史也可能包含本地路径和检查内容，应与分发包分开保存。搜索和列出时会合并公共样例。传入 `--db` 则只操作独立语料库。

私库新增记录时，工具会分块复制现有 JSONL，只编码新增记录，核验两份暂存文件后再换版。已有记录的换行和编码标记会保留。仍需为上一版和新版预留磁盘空间。向独立库执行 `import-jsonl` 时会逐行校验，末行损坏或编号重复会撤销本次整批导入。

旧版语料已保留在原目录时，先运行 `python tools/corpus.py migrate` 查看待导入数量。也可传入旧 JSONL 路径，或用 `--legacy-db` 从原技能目录的隐藏 SQLite 索引读取。确认来源后在同一命令上加 `--apply`。同编号同内容跳过，冲突时先处理副本，避免修改原件。

`health` 只读核对。文件损坏、丢失时先停止写入，执行 `python tools/corpus.py recover` 预览最后一次提交的数据库内容，或用 `recover --previous` 预览上一份有效 JSONL。确认后追加 `--apply`，恢复前会备份现存文件。仅在确认 JSONL 正确后才运行 `reindex`。详见[语料库说明](../skills/ecom-prompt-sop/references/_corpus/README.md)。

## 组装与校验

```bash
python tools/cli.py find-rule --query "白底" --limit 2
python tools/compose_prompt.py slots.json --platform 亚马逊 --scenario 辅图 --rules --check --json
python tools/cli.py validate-prompt --file prompt.txt --slots slots.json --platform amazon --scenario 辅图
```

平台、场景和品类可写入槽位 JSON，显式参数优先。只传提示词文件时仅做文本检查。省略场景沿用平台默认图规则。指定辅图、详情页等场景后，不套用首图的白底、比例和占比限制。以 `policy` 中实际生效的条件与来源版本为准。出现明确冲突时先核对输入。规则是项目内的保守基线，不能代替实际平台审核。

## 核对主图与详情图的品牌锁

在完成拍法调研和材质分析后，按[品牌锁规范](../skills/ecom-prompt-sop/references/_brand-lock.md)填写每组配置。新版保留原字段，旧配置须按提示补齐光线软硬、补光、白平衡、明暗反差、饱和度和材质表现。程序不改写输入文件。

```bash
python tools/brand_lock.py --template
python tools/brand_lock.py main.json --json
python tools/brand_lock.py detail.json --reference main.json --json
```

`--reference` 指向同款定稿配置。十项共用设定逐字相同才通过，背景、机位、镜头、排版及输出边界可按组变化。`prefix` 为本组完整前缀，`shared_prefix` 为共用段。退出码 1 表示字段无效或与基准不一致，2 表示参数或文件读取错误。此命令只在本地核对 JSON。联网调研和成图对照由使用 Skill 的 Agent 执行。

## 分批运行与改稿

```bash
python tools/batch.py run tools/batch.example.jsonl --batch-id demo --results
python tools/batch.py status
python tools/batch.py status --batch-id demo --results
python tools/batch.py resume --batch-id demo
```

从 v3.5.0 起，互相独立的离线任务可以并发执行。以下示例用 4 个工作线程处理 `tasks.jsonl`，首轮最多尝试 40 次，再续跑该批次的剩余任务。

```bash
python tools/batch.py run tasks.jsonl --batch-id cups --workers 4 --limit 40
python tools/batch.py resume --batch-id cups --workers 4
python tools/batch.py status --batch-id cups --results
```

`run` 和 `resume` 默认串行。`--workers` 接受 1 至 8，每个工作线程同时最多运行一个任务命令。图片检查还会调用独立的检查脚本，批量处理大图时建议从 2 开始。在线 OCR 仅支持 `--workers 1`。同一库仍由一个执行器负责领取任务和记录结果，另一终端可以用 `status` 读取已提交进度。

`--limit` 限制所有工作线程合计领取的次数，包含重试。并发时任务可能先后完成，`--results` 仍按入队顺序列出任务，每个任务的 `history` 按尝试顺序排列。中断后用原批次名续跑，未完成的离线尝试会留下 `interrupted` 记录。执行中输入变化时会丢弃该次结果，重新提交前请确认文件已保存。

按[示例清单](batch.example.jsonl)填写 JSONL 或 JSON 数组。文件路径相对清单所在目录。默认库在 `out/batch.sqlite3`，可用 `--db` 改为项目专用队列，不能与语料库共用。旧任务库首次打开时在事务中升级到第 2 版，原任务归入 `legacy` 批次，首次执行重新核对输入。升级前建议关闭旧执行器并保留原库副本。

- `run 清单` 只执行清单列出的任务。省略批次名时按清单绝对路径派生。相同批次内的同一 ID 可更新参数，输入文件、规则或检查模式发生变化时生成新版本。历史结果见 `--results` 下的 `history`。
- 单批可直接 `resume`，多批须选 `--batch-id` 或显式 `--all`。全库执行仅支持离线。限制执行次数用 `--limit`。已知暂时故障按 `max_attempts` 和 `retry_delay` 退避重试，固定输入问题应先改稿。
- `counts` 统计执行状态，`verdicts` 汇总验收结果。命令执行完毕仍可能需要改稿或人工核对。执行命令返回 1 表示本范围有失败、需改稿或阻断项，2 表示参数或队列错误。用 `--limit` 时还应核对有无未完成任务。

| 验收值 | 处理方式 |
| --- | --- |
| `completed` | 已完成查询或组装，未作验收 |
| `passed` | 已执行的检查通过 |
| `needs_review` | 存在警告、跳过项或结果未知，需人工核对 |
| `needs_revision` | 修改输入或成稿后按原 ID 重新提交 |
| `input_error` | 核对参数、文件和评分卡 |
| `system_error` | 排查故障，必要时使用 `--retry-failed` |

## 单图验收与联网授权

```bash
python tools/fidelity_score.py --template --image main.png > card.json
python tools/fidelity_score.py card.json --require-hash
python tools/cli.py check-output main.png --platform amazon --scenario 首图 --require-review card.json --require-hash
```

生成空卡后先对照实拍填写 `answers` 和 `defects`，保留图片路径与摘要，再执行后两条命令。需要阻断警告或跳过项时使用 `--strict`。

独立脚本、CLI 和批处理默认均离线。在线 OCR 会将图片发送到已配置的视觉服务，可能计费。仅在明确授权后，在本次命令中添加 `--allow-ocr` 并配置 `DEEPSEEK_API_KEY`。批处理须指定清单或批次，禁止在清单参数内授权。在线请求中断或结果未知时，先核对计费和服务记录，确认可重试后对选定批次同时指定 `--allow-ocr --retry-failed`。普通续跑不继承联网授权。

## 交付文件归档

新版先暂存并核验。将同一款同一次换版的原件列在一条命令中，路径相对款目录。只需备份用 `--snapshot`，同名更新用 `--replace`，更名重出且新文件已就位时用 `--supersede`。

```bash
python tools/archive_revision.py "款目录" --replace "提示词.txt" "暂存/新版.txt" --snapshot "图册.html"
python tools/archive_revision.py "款目录" --pending
python tools/archive_revision.py "款目录" --verify 2026-12-17/v001
python tools/archive_revision.py "款目录" --recover 2026-12-17/v001
```

将示例版本号替换成实际返回的版本。清单位于 `旧版归档/YYYY-MM-DD/vNNN`，按北京时间递增。带有 `1-PSD与面料数据` 的批次在该目录下归档。核验检查历史副本，恢复预览还会核对正式文件与暂存源。预览不会换版。确认后在恢复命令末尾指定 `--continue` 或 `--rollback`。回退前另存当前文件，遇到人工改动时停止。旧清单缺少进度信息，只支持核验与预览。

## 在本地构建

```bash
python tools/package_skill.py --verify --output dist/Ecom-Prompt-Studio-local.zip
python tools/package_skill.py --skill-only --verify --output dist/ecom-prompt-sop-local.zip
```

两个包都只允许经核对的公共样例。若提示样例已被改动，先迁移并核对旧语料，保留可恢复副本，再从已知版本恢复公共样例。只有维护者审核新的公开内容后才应更新打包器中的摘要。
