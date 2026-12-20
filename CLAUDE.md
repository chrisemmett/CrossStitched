# CLAUDE.md

Guidance for Claude when working in this repository.

## What this is

CrossStitched is a Python web app that turns a photo into a cross stitch chart using only DMC threads from the user's own inventory. The user converts an image to a stitch grid, edits it by hand (paint, erase, fill), and exports it as a printable PDF chart or a `.stitch.json` file that reopens in the editor.

The primary user is one stitcher who knows DMC numbers well but is not technical. Every setting needs a sensible default and a live preview.

Design references (private to the owner):

- Spec: https://claude.ai/artifact/RRNuqmXV8g7eNjhR5nCueD
- UI mockups: https://claude.ai/artifact/QWuicPLck8umdEzxrVwQSy

## Stack

| Concern | Choice |
| --- | --- |
| Language | Python 3.12 |
| Web framework | FastAPI, served by Uvicorn |
| Pages | Jinja2 templates, HTMX |
| Image and colour | Pillow, NumPy, scikit-image |
| PDF | ReportLab |
| Storage | SQLite |
| Editor | HTML canvas plus a small plain JavaScript file |
| Packaging | uv, `pyproject.toml` |
| Lint and format | Ruff |
| Tests | pytest |

Python is the default for everything. The editor canvas is the one exception: painting must run in the browser to feel instant. Keep that JavaScript small, framework-free and in `app/static/editor.js`. Do not add a JS build step or a frontend framework.

## Planned layout

```
app/
  main.py            FastAPI app, page routes
  api/               JSON endpoints: inventory, convert, patterns
  core/
    colour.py        RGB to Lab, CIEDE2000 matching
    convert.py       crop, resize, match: the conversion pipeline
    reduce.py        reduce to N colours, stray-stitch cleanup
    symbols.py       chart symbol assignment
  export/
    pdf.py           ReportLab chart, key and page map
    stitch_json.py   .stitch.json read and write, versioning
  db.py              SQLite access
  templates/         Jinja2 pages
  static/            editor.js, styles.css
data/
  dmc_reference.csv  dmc,name,hex for ~454 DMC shades
tests/
```

Create folders as features need them; this is the target shape, not a requirement to scaffold everything at once.

## Commands

```bash
uv sync                                   # install dependencies
uv run uvicorn app.main:app --reload      # run locally on :8000
uv run pytest                             # tests
uv run ruff check . && uv run ruff format .
```

## Domain rules

These are easy to get wrong. Follow them unless the owner says otherwise.

- **Colour matching happens in CIELAB with CIEDE2000**, never RGB distance. Use `skimage.color.rgb2lab` and `deltaE_ciede2000`.
- **Resizing uses area averaging** (`Image.BOX`), so one pixel becomes one stitch. Height = width × image aspect ratio, rounded.
- **Reducing to N colours**: match every pixel to the full inventory, then repeatedly remove the thread with the fewest stitches and re-match its pixels, until N remain. Every colour in a pattern must be a thread the user owns.
- **The pattern is a grid of palette indices**, not an image. `-1` means no stitch. Edits can never introduce a colour outside the palette.
- **DMC numbers are strings** (`"310"`, `"blanc"`, `"B5200"`). Never cast them to int.
- **DMC reference colours are approximations.** DMC publishes no official RGB values. User overrides of a shade's hex win over `data/dmc_reference.csv`.
- **Maximum 60 colours per pattern**, so chart symbols stay distinct in black-and-white print.

## The `.stitch.json` format

This is the save format and must round-trip without loss. Version 1:

```json
{
  "format": "cross-stitch-pattern",
  "version": 1,
  "name": "Garden sunset",
  "created": "2026-12-20T20:57:00Z",
  "modified": "2026-12-20T21:30:00Z",
  "grid": { "width": 60, "height": 44 },
  "fabric": { "count": 14, "colour": "#F5F1E6" },
  "settings": { "colours": 8, "tidy": 1, "dither": false },
  "palette": [
    { "dmc": "310", "name": "Black", "hex": "#000000", "symbol": "■" }
  ],
  "cells": [0, 0, 1, -1],
  "source": { "thumbnail": "data:image/jpeg;base64,..." }
}
```

- `cells` is row-major and exactly `width × height` long.
- `palette` stores name and hex as at export, so files still render if the reference table changes.
- `source.thumbnail` is optional and at most 400 px on its long edge.
- Any breaking change bumps `version` and adds a migration in `export/stitch_json.py`. Unknown fields are ignored on import.

## Inventory CSV

```csv
dmc,quantity
310,3
blanc,2
```

`quantity` is skeins, decimals allowed, optional. Unknown DMC numbers are reported back to the user and skipped, never fatal.

## Conventions

- UK English in all user-facing text: colour, organise, grey.
- Type hints everywhere; Pydantic models for API request and response bodies.
- Keep the conversion pipeline pure (NumPy arrays in, arrays out) so it is easy to test without the web layer.
- Every bug fix in `core/` or `export/` gets a test.
- Never commit user photos, real inventory files or `.db` files.

## Workflow

- Commit to a new branch and push it; let GitHub handle the rest. No need to ask before pushing a branch.
- Never commit directly to `main`.
- Keep commits small, with messages that say what changed and why.

## Third-party data

`data/dmc_reference.csv` comes from the MIT-licensed [sharlagelfand/dmc](https://github.com/sharlagelfand/dmc) dataset (originally compiled in [adrianj/CrossStitchCreator](https://github.com/adrianj/CrossStitchCreator)). Keep its licence notice alongside the file.
