<h1 align="center">Ecom Prompt Studio</h1>

<p align="center">给 Codex 和 Claude Code 的电商视觉技能<br>根据商品实拍或描述，生成主图、详情页、SKU 图和视频分镜提示词。</p>

<p align="center">
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/download/v3.1.0/ecom-prompt-sop-v3.1.0.zip"><strong>下载技能包</strong></a> ·
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/download/v3.1.0/Ecom-Prompt-Studio-v3.1.0.zip">完整工具包</a> ·
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/latest">版本说明</a> ·
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/blob/main/README.en.md">English</a>
</p>

## 从一张商品照开始

上传一张保温杯实拍，告诉助手你要什么。

> 给这只米白保温杯写一张方形白底主图提示词。保留正面小标，不加文案。

**示例成稿**

> 以实拍为准，保持米白直筒杯的高宽比、同色旋盖的厚度和接缝。杯身直立居中，黑色小标正对镜头，杯盖与杯底完整入画。纯白无缝背景，左前方柔光沿杯身拉出一道窄亮带，杯底只留自然接触影。输出 1:1 商品首图，不添加文字、水印或道具。

把成稿交给你使用的生图或视频工具。技能本身只写提示词。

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
| 详情页 | 只改杯盖接缝这一屏。没有开盖照，别画内部结构。 |
| 多款 SKU | 米白两只装、松绿三只装各写一张，再写一张双色各一只的总览。 |
| 模特与视频 | 保持外套版型和拉链位置，写一段 6 秒竖屏试穿分镜。 |
| 参考图与局部修改 | 图 1 定商品，图 2 只借光线。换成浅木桌面，保留原包装。 |

[更多成稿示例](skills/ecom-prompt-sop/references/writing-examples.md) · [不同模型的写法](skills/ecom-prompt-sop/references/directors/tools/README.md) · [34 篇操作指南](skills/ecom-prompt-sop/SKILL.md)

## 本地工具

需要检索语料、验收成图或批量处理时，解压**完整工具包**，在根目录用 Python 运行。

```bash
python tools/corpus.py search --query "保温杯 白底" -n 3
python tools/batch.py run tools/batch.example.jsonl --results
```

- **语料检索**　SQLite 全文检索，兼容原有 JSONL。
- **图片验收**　检查尺寸、白底和主体占比，用 SHA-256 将评分卡绑定到具体图片。
- **批量任务**　失败自动重试，中断后用 `python tools/batch.py resume` 继续。

图片检查需要 Pillow。配置 `DEEPSEEK_API_KEY` 后，单图检查会将图片发送给视觉服务识别文字。未配置时跳过文字识别。批量任务默认离线。

[命令手册](https://github.com/QIUZHI27/Ecom-Prompt-Studio/blob/v3.1.0/README.md#工具链) · [评测方法](evals/README.md) · [更新记录](CHANGELOG.md) · [MIT 许可](LICENSE)
