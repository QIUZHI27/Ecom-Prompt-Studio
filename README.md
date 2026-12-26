<h1 align="center">Ecom Prompt Studio</h1>

<p align="center">给 Codex 和 Claude Code 的电商视觉技能<br>根据商品实拍或描述，生成主图、详情页、SKU 图和视频分镜提示词。</p>

<p align="center">
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/download/v3.5.0/ecom-prompt-sop-v3.5.0.zip"><strong>下载技能包</strong></a> ·
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/download/v3.5.0/Ecom-Prompt-Studio-v3.5.0.zip">完整工具包</a> ·
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/tag/v3.5.0">v3.5.0 更新说明</a> ·
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/download/v3.5.0/SHA256SUMS.txt">SHA-256</a> ·
  <a href="README.en.md">English</a>
</p>

在对话里写提示词、检查套图或抄录标签，下载**技能包**即可。要在电脑上检索私有语料、并发复核改稿或恢复旧稿，请下载**完整工具包**，其中已包含技能。

**v3.5.0** 支持从主图到详情页沿用同一套用光、色彩和材质设定。制作前，助手会联网查看同类品牌的商品页，参考拍摄手法。调研时不上传你的商品图，商品结构和材质以你提供的资料为准。

## 从一张商品照开始

上传一张保温杯实拍，告诉助手你要什么。

> 给这只米白保温杯写一张方形白底主图提示词。保留正面小标，不加文案。

**示例成稿**

> 以实拍为准，保持米白直筒杯的高宽比、同色旋盖的厚度和接缝。杯身直立居中，黑色小标正对镜头，杯盖与杯底完整入画。纯白无缝背景，左前方柔光沿杯身拉出一道窄亮带，杯底只留自然接触影。输出 1:1 商品首图，不添加文字、水印或道具。

把成稿交给你常用的生图工具。出图后，把图片发回 Codex，就能直接检查画面、识别文字，无需额外配置。使用其他助手时，可自行配置看图或文字识别工具。

## 安装技能

解压后把整个 `ecom-prompt-sop` 文件夹放进下列目录之一，开启新会话即可。使用完整工具包时，可在 `skills/` 下找到这个文件夹。升级前先备份旧目录中自行添加的语料和其他文件。

| Codex | Claude Code |
| --- | --- |
| `~/.agents/skills/` | `~/.claude/skills/` |

也可以用命令安装。

```bash
npx skills add QIUZHI27/Ecom-Prompt-Studio --all
```

## 换个任务，直接说

| 任务 | 可以这样问 |
| --- | --- |
| 单图检查 | 检查这张主图有没有裁掉杯底。逐行抄出标签文字，看不清的地方标待核。 |
| 套图验收 | 以第 1 张为准，逐张核对杯身的高光、阴影方向和米白色。只列出有偏差的图号和部位。 |
| 详情页 | 只改杯盖接缝这一屏。没有开盖照，别画内部结构。 |
| 多款 SKU | 米白两只装、松绿三只装各写一张，再写一张双色各一只的总览。 |
| 模特与视频 | 保持外套版型和拉链位置，写一段 6 秒竖屏试穿分镜。 |
| 参考图与局部修改 | 图 1 定商品，图 2 只借光线。换成浅木桌面，保留原包装。 |

[更多成稿示例](skills/ecom-prompt-sop/references/writing-examples.md) · [不同模型的写法](skills/ecom-prompt-sop/references/directors/tools/README.md) · [34 篇操作指南](skills/ecom-prompt-sop/SKILL.md)

## 本地工具

在完整工具包或仓库根目录使用 Python 3.12 运行。先搜索保温杯白底图范例，再并发执行示例清单中的两条离线查询，最后续跑同一批次。

```bash
python tools/corpus.py search --query "保温杯 白底" -n 3
python tools/batch.py run tools/batch.example.jsonl --batch-id demo --workers 2 --results
python tools/batch.py resume --batch-id demo --workers 2
```

新建批次首次运行时，`executed` 为 2。输入和规则未变时，续跑应为 0。离线任务默认串行，`--workers` 可设为 1 至 8。在线 OCR 只支持串行。

- **语料检索**　新增范例保存在个人数据目录。默认查询同时检索公共样例，旧 JSONL 可先用 `python tools/corpus.py migrate` 预览。
- **保真评分卡**　用 SHA-256 将复核记录绑定到具体图片。
- **批量任务**　改稿后只复核受影响的任务。用 `python tools/batch.py status --batch-id demo --results` 查看 `verdicts` 和每次尝试的记录。
- **场景规则**　组装、校验和图片检查共用场景规则。例如，亚马逊辅图可以保留浅木桌面，首图仍按白底要求检查。
- **图片检查**　命令行默认离线。只有本次明确指定 `--allow-ocr` 并配置密钥后，才会向在线服务发送图片。跳过的文字检查仍需人工核对。
- **文件归档**　多份文件换版中断后，用 `python tools/archive_revision.py "款目录" --pending` 查找未完成版本，再预览继续或回退的影响。

从 v3.4.0 升级时，队列和私有语料可沿用。使用旧品牌锁 JSON 的用户，请按[命令手册](tools/README.md#核对主图与详情图的品牌锁)补齐 6 个新字段。

[命令手册](tools/README.md) · [性能实测](https://github.com/QIUZHI27/Ecom-Prompt-Studio/blob/v3.5.0/evals/backend-optimization-2026-12-26.md) · [评测方法](evals/README.md) · [更新记录](CHANGELOG.md) · [MIT 许可](LICENSE)
