<h1 align="center">Ecom Prompt Studio</h1>

<p align="center">An e-commerce skill for Codex and Claude Code<br>Turn product photos or descriptions into prompts for each image or video shot.</p>

<p align="center">
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/download/v3.1.0/ecom-prompt-sop-v3.1.0.zip"><strong>Download skill</strong></a> ·
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/download/v3.1.0/Ecom-Prompt-Studio-v3.1.0.zip">Full toolkit</a> ·
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/latest">Release notes</a> ·
  <a href="README.md">简体中文</a>
</p>

## Start with a product photo

Upload a photo and describe the image you want. Prompts default to Chinese, so specify English if you prefer.

> Write one English prompt for a square listing photo of this ivory travel mug on white. Keep the small front logo. No added text.

**Example prompt**

> Match the ivory mug’s proportions, the thickness of its matching screw cap and the seam below it. Center the mug upright with its black logo facing the camera. Keep the entire lid and base in frame. Use a seamless white background. Soft light from the front left draws a narrow highlight down the mug, with a faint contact shadow at the base. Square 1:1 crop. No added text, watermarks or props.

Use the prompt in your preferred image or video generator. The skill produces text only.

## Install the skill

Extract the skill download, place the entire `ecom-prompt-sop` folder in the appropriate directory and start a new session.

| Codex | Claude Code |
| --- | --- |
| `~/.agents/skills/` | `~/.claude/skills/` |

Or install from the command line.

```bash
npx skills add QIUZHI27/Ecom-Prompt-Studio --all
```

## More requests to try

| Task | Example |
| --- | --- |
| Product detail page | Revise only the panel showing the lid seam. Keep it closed because there’s no photo of the interior. |
| SKU variants | Write a prompt for an ivory two-pack, one for a green three-pack and one overview showing one of each. |
| Fashion video | Plan a six-second vertical try-on video. Keep the jacket cut and zipper placement consistent. |
| Reference images | Use photo 1 for the product and photo 2 for lighting only. Switch to a pale wood tabletop and keep the original packaging. |

[More examples](skills/ecom-prompt-sop/references/writing-examples.md) · [Model guides](skills/ecom-prompt-sop/references/directors/tools/README.md) · [34 workflows](skills/ecom-prompt-sop/SKILL.md) · Guides in Chinese

## Local tools

Extract the **full toolkit** and run these Python commands from its root. The first example searches the included Chinese samples for a travel mug on white.

```bash
python tools/corpus.py search --query "保温杯 白底" -n 3
python tools/batch.py run tools/batch.example.jsonl --results
```

- **Corpus search** uses SQLite full-text indexing and supports existing JSONL data.
- **Image checks** cover dimensions, white backgrounds and product coverage. Bind a review card to the exact image with SHA-256.
- **Batch jobs** retry failures. Run `python tools/batch.py resume` after an interruption.

Image checks require Pillow. With `DEEPSEEK_API_KEY` set, individual checks send images to the vision service for OCR. Without a key, OCR is skipped. Batch jobs run offline by default.

[CLI guide](https://github.com/QIUZHI27/Ecom-Prompt-Studio/blob/v3.1.0/README.en.md#toolchain) · [Evaluations](evals/README.md) · [Changelog](CHANGELOG.md) · [MIT license](LICENSE)
