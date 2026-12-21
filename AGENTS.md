# AGENTS.md

Notes for coding agents (and people) changing CrossStitched. The README covers what the app does and how to run it.

## Commands

```bash
uv sync                                   # install
uv run uvicorn app.main:app --reload      # run on :8000
uv run pytest                             # tests
uv run ruff check . && uv run ruff format --check .   # lint; CI fails on either
```

## Layout

- `app/core/`: pure logic, NumPy arrays in and out, no web code. Colour matching, conversion, reduction, dithering, the `Pattern` model, symbols, thread usage.
- `app/export/`: PDF charts (ReportLab) and `.stitch.json` read and write.
- `app/api/`, `app/pages/`: FastAPI JSON endpoints and Jinja2/HTMX pages. `app/db.py` and `app/store.py`: SQLite.
- `app/static/editor.js`, `stage.js`: the browser editor and picture view.
- `data/dmc_reference.csv`: DMC shades, with its licence alongside. `docs/stitch.schema.json`: the save format.

## Rules that tests may not catch

- **Colour matching uses CIELAB and CIEDE2000**, never RGB distance. Resizing uses area averaging (`Image.BOX`): one pixel becomes one stitch.
- **Every colour in a pattern is a thread the user owns.** With no inventory imported, every DMC shade counts as owned. At most 60 colours per pattern.
- **DMC numbers are strings** (`"310"`, `"blanc"`, `"B5200"`). Never cast them to int.
- **A pattern is a grid of palette indices**, `-1` for no stitch, with part stitches, backstitch and knots as separate lists. Edits can't add a colour outside the palette.
- **`.stitch.json` must round-trip losslessly**: unknown fields are kept (`Pattern.extra`) and written back. A breaking change bumps `version` and adds a migration in `app/export/stitch_json.py`. Import validates against the schema and refuses a half-valid file.
- **The editor is plain JavaScript**: no framework, no build step, no npm. Python for everything else.
- **Skein estimates** scale each stitch to a full cross at two strands; the ratios are in `app/core/usage.py`.
- **UK English** in everything the user sees: colour, organise, grey.
- Type hints everywhere; Pydantic models for API bodies. Every bug fix in `core/` or `export/` gets a test.
- Never commit photos, real inventory files or `.db` files.

## Workflow

`main` is protected: work on a branch and open a pull request; CI (`check`) and the Docker build (`image`) must pass. Merging to `main` publishes the image to `ghcr.io/chrisemmett/crossstitched`.
