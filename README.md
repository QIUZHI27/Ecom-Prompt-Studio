<h1 align="center">Ecom Prompt Studio</h1>

<p align="center">给 Codex 和 Claude Code 的电商视觉技能<br>根据商品实拍或描述，生成主图、详情页、SKU 图和视频分镜提示词。</p>

<p align="center">
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/download/v3.1.1/ecom-prompt-sop-v3.1.1.zip"><strong>下载技能包</strong></a> ·
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/download/v3.1.1/Ecom-Prompt-Studio-v3.1.1.zip">完整工具包</a> ·
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/latest">版本说明</a> ·
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/blob/main/README.en.md">English</a>
</p>

## 从一张商品照开始

上传一张保温杯实拍，告诉助手你要什么。

> 给这只米白保温杯写一张方形白底主图提示词。保留正面小标，不加文案。

**示例成稿**

> 以实拍为准，保持米白直筒杯的高宽比、同色旋盖的厚度和接缝。杯身直立居中，黑色小标正对镜头，杯盖与杯底完整入画。纯白无缝背景，左前方柔光沿杯身拉出一道窄亮带，杯底只留自然接触影。输出 1:1 商品首图，不添加文字、水印或道具。

把成稿交给你常用的生图工具。出图后，把图片发回 Codex，就能直接检查画面、识别文字，无需额外配置。使用其他助手时，可自行配置看图或文字识别工具。

## 安装技能

解压技能包，把整个 `ecom-prompt-sop` 文件夹放进下列目录之一，开启新会话即可。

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
| 详情页 | 只改杯盖接缝这一屏。没有开盖照，别画内部结构。 |
| 多款 SKU | 米白两只装、松绿三只装各写一张，再写一张双色各一只的总览。 |
| 模特与视频 | 保持外套版型和拉链位置，写一段 6 秒竖屏试穿分镜。 |
| 参考图与局部修改 | 图 1 定商品，图 2 只借光线。换成浅木桌面，保留原包装。 |

[更多成稿示例](skills/ecom-prompt-sop/references/writing-examples.md) · [不同模型的写法](skills/ecom-prompt-sop/references/directors/tools/README.md) · [34 篇操作指南](skills/ecom-prompt-sop/SKILL.md)

## 本地工具

需要检索语料、保存评分卡或批量处理时，解压**完整工具包**，在根目录用 Python 运行。

```bash
python tools/corpus.py search --query "保温杯 白底" -n 3
python tools/batch.py run tools/batch.example.jsonl --results
```

- **语料检索**　SQLite 全文检索，兼容原有 JSONL。
- **保真评分卡**　用 SHA-256 将复核记录绑定到具体图片。
- **批量任务**　默认离线运行，失败自动重试，中断后用 `python tools/batch.py resume` 继续。

[命令手册](tools/README.md) · [评测方法](evals/README.md) · [更新记录](CHANGELOG.md) · [MIT 许可](LICENSE)
