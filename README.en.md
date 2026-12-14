<h1 align="center">Ecom Prompt Studio</h1>

<p align="center">An e-commerce skill for Codex and Claude Code<br>Turn product photos or descriptions into prompts for each image or video shot.</p>

<p align="center">
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/download/v3.1.1/ecom-prompt-sop-v3.1.1.zip"><strong>Download skill</strong></a> ·
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/download/v3.1.1/Ecom-Prompt-Studio-v3.1.1.zip">Full toolkit</a> ·
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/latest">Release notes</a> ·
  <a href="README.md">简体中文</a>
</p>

## Start with a product photo

Upload a photo and describe the image you want. Prompts default to Chinese, so specify English if you prefer.

> Write one English prompt for a square listing photo of this ivory travel mug on white. Keep the small front logo. No added text.

**Example prompt**

> Match the ivory mug’s proportions, the thickness of its matching screw cap and the seam below it. Center the mug upright with its black logo facing the camera. Keep the entire lid and base in frame. Use a seamless white background. Soft light from the front left draws a narrow highlight down the mug, with a faint contact shadow at the base. Square 1:1 crop. No added text, watermarks or props.

Use the prompt in your preferred image generator. Send the result back to Codex for a visual check or text transcription. No extra setup is needed. With another assistant, you can configure your own vision or OCR tool.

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
| Image review | Is the base of the mug cropped? Copy the label line by line and mark any unclear text. |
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
- **Review cards** use SHA-256 to bind each review to the exact image.
- **Batch jobs** run offline by default and retry failures. Run `python tools/batch.py resume` after an interruption.

[CLI guide (Chinese)](tools/README.md) · [Evaluations](evals/README.md) · [Changelog](CHANGELOG.md) · [MIT license](LICENSE)
