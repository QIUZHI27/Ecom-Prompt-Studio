<h1 align="center">Ecom Prompt Studio</h1>

<p align="center">An e-commerce skill for Codex and Claude Code<br>Turn product photos or descriptions into prompts for each image or video shot.</p>

<p align="center">
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/download/v3.5.0/ecom-prompt-sop-v3.5.0.zip"><strong>Download skill</strong></a> ·
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/download/v3.5.0/Ecom-Prompt-Studio-v3.5.0.zip">Full toolkit</a> ·
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/tag/v3.5.0">v3.5.0 release notes</a> ·
  <a href="https://github.com/QIUZHI27/Ecom-Prompt-Studio/releases/download/v3.5.0/SHA256SUMS.txt">SHA-256</a> ·
  <a href="README.md">简体中文</a>
</p>

Choose the **skill** to write prompts, review image sets or transcribe labels in chat. The **full toolkit** includes the skill and local tools for searching private examples, running batch reviews in parallel and recovering files.

**v3.5.0** helps you keep lighting, color and surface finishes consistent across listing images and detail pages. Before planning these shots, the assistant checks comparable product pages online for photography ideas. It uses your own references for product details and keeps your photos out of those searches.

## Start with a product photo

Upload a photo and describe the image you want. Prompts default to Chinese, so specify English if you prefer.

> Write one English prompt for a square listing photo of this ivory travel mug on white. Keep the small front logo. No added text.

**Example prompt**

> Match the ivory mug’s proportions, the thickness of its matching screw cap and the seam below it. Center the mug upright with its black logo facing the camera. Keep the entire lid and base in frame. Use a seamless white background. Soft light from the front left draws a narrow highlight down the mug, with a faint contact shadow at the base. Square 1:1 crop. No added text, watermarks or props.

Use the prompt in your preferred image generator. Send the result back to Codex for a visual check or text transcription. No extra setup is needed. With another assistant, you can configure your own vision or OCR tool.

## Install the skill

Extract the download, place the entire `ecom-prompt-sop` folder in the appropriate directory and start a new session. In the full toolkit, you’ll find it under `skills/`. Before upgrading, back up any examples or other files you added to your old installation.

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
| Image set review | Compare each shot with image 1. Flag changes in highlights, shadow direction or the ivory color. List only the image numbers and affected areas. |
| Product detail page | Revise only the panel showing the lid seam. Keep it closed because there’s no photo of the interior. |
| SKU variants | Write a prompt for an ivory two-pack, one for a green three-pack and one overview showing one of each. |
| Fashion video | Plan a six-second vertical try-on video. Keep the jacket cut and zipper placement consistent. |
| Reference images | Use photo 1 for the product and photo 2 for lighting only. Switch to a pale wood tabletop and keep the original packaging. |

[More examples](skills/ecom-prompt-sop/references/writing-examples.md) · [Model guides](skills/ecom-prompt-sop/references/directors/tools/README.md) · [34 workflows](skills/ecom-prompt-sop/SKILL.md) · Guides in Chinese

## Local tools

Use Python 3.12 from the root of the repository or the extracted full toolkit. Search for a travel mug on white, run the two offline queries in the example batch in parallel, then resume the same batch.

```bash
python tools/corpus.py search --query "保温杯 白底" -n 3
python tools/batch.py run tools/batch.example.jsonl --batch-id demo --workers 2 --results
python tools/batch.py resume --batch-id demo --workers 2
```

A new batch reports `executed` as 2. Resuming it with unchanged inputs and rules should report 0. Offline jobs run one at a time by default. Set `--workers` to a value from 1 to 8. Online OCR requires a single worker.

- **Corpus search** combines read-only examples and a private local collection. Preview a JSONL import with `python tools/corpus.py migrate`.
- **Review cards** use SHA-256 to bind each review to the exact image.
- **Batch jobs** recheck only the tasks affected by a revision. Run `python tools/batch.py status --batch-id demo --results` to see `verdicts` and the history of each attempt.
- **Scene rules** apply to prompt assembly, validation and image checks. For example, a secondary Amazon image can keep a wood tabletop while the main image is checked for a white background.
- **Image checks** run offline by default. Sending images to an OCR service requires both an API key and `--allow-ocr` on the current command. Review skipped text checks manually.
- **File recovery** starts with `python tools/archive_revision.py "product folder" --pending`. Preview the changes before resuming or rolling back an interrupted revision.

Upgrading from v3.4.0? You can keep your queue and private examples. If you use a brand lock JSON file, run `python tools/brand_lock.py --template` and fill in the six new fields for light quality, fill light, white balance, contrast, saturation and material rendering.

[CLI guide (Chinese)](tools/README.md) · [Benchmarks](https://github.com/QIUZHI27/Ecom-Prompt-Studio/blob/v3.5.0/evals/backend-optimization-2026-12-26.md) · [Evaluations](evals/README.md) · [Changelog](CHANGELOG.md) · [MIT license](LICENSE)
