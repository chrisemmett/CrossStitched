# CLAUDE.md

Guidance for Claude when working in this repository.

## What this is

CrossStitched is a Python web app that turns a photo into a cross stitch chart using only DMC threads from the user's own inventory. The user converts an image to a stitch grid, edits it by hand (paint, erase, fill, part stitches, backstitch, French knots, select and paste), and exports it as a printable PDF chart or a `.stitch.json` file that reopens in the editor.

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
    dither.py        Floyd-Steinberg dithering in Lab
    dmc.py           the bundled DMC reference table
    inventory.py     inventory CSV parsing, colour overrides, skein maths
    pattern.py       the Pattern model every part of the app shares
    symbols.py       chart symbol assignment
  export/
    pdf.py           ReportLab chart, key and page map
    stitch_json.py   .stitch.json read and write, versioning
  db.py              SQLite access
  templates/         Jinja2 pages
  static/            editor.js, stage.js (picture view and crop), styles.css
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
- **Reducing to N colours**: match every pixel to the full inventory, then repeatedly remove the thread with the fewest stitches and re-match its pixels, until N remain. Every colour in a pattern must be a thread the user owns. With no inventory imported, every DMC shade counts as owned (the owner's decision), and the app says so.
- **The pattern is a grid of palette indices**, not an image. `-1` means no stitch. Partial stitches, backstitch and French knots are separate lists on top of that grid. Edits can never introduce a colour outside the palette.
- **DMC numbers are strings** (`"310"`, `"blanc"`, `"B5200"`). Never cast them to int.
- **DMC reference colours are approximations.** DMC publishes no official RGB values. User overrides of a shade's hex win over `data/dmc_reference.csv`.
- **Maximum 60 colours per pattern**, so chart symbols stay distinct in black-and-white print.

## The `.stitch.json` format

This is the save format. It holds the whole design, every stitch type included, and must round-trip without loss: opening and re-saving a file changes nothing but `modified`. Users may edit it by hand. Version 1:

```json
{
  "format": "cross-stitch-pattern",
  "version": 1,
  "name": "Garden sunset",
  "created": "2026-12-20T20:57:00Z",
  "modified": "2026-12-20T21:30:00Z",
  "meta": { "author": "", "notes": "", "copyright": "" },
  "grid": { "width": 60, "height": 44 },
  "fabric": { "count": 14, "colour": "#F5F1E6" },
  "settings": { "colours": 8, "tidy": 1, "dither": false },
  "strands": { "full": 2, "partial": 2, "back": 1, "knot": 2 },
  "palette": [
    { "dmc": "987", "name": "Forest Green DK", "hex": "#587843", "symbol": "×" },
    { "dmc": "3371", "name": "Black Brown", "hex": "#3A2A24", "symbol": "■" }
  ],
  "stitches": {
    "full": [0, 0, 1, -1],
    "half": [{ "x": 12, "y": 20, "t": 0, "dir": "/" }],
    "quarter": [{ "x": 13, "y": 20, "t": 1, "corner": "tl" }],
    "threeQuarter": [{ "x": 14, "y": 20, "t": 0, "dir": "/", "corner": "br" }],
    "back": [{ "t": 1, "points": [[13, 24], [13, 33], [14.5, 33]], "strands": 2 }],
    "knot": [{ "x": 40.5, "y": 30.5, "t": 1, "wraps": 2 }]
  },
  "view": { "zoom": 1.5, "symbols": true, "scroll": [0, 0] },
  "source": {
    "thumbnail": "data:image/jpeg;base64,...",
    "image": "data:image/jpeg;base64,..."
  }
}
```

Stitch types:

| Key | Stitch | Fields |
| --- | --- | --- |
| `full` | Full cross | Row-major array, exactly `width × height` long; palette index or `-1` |
| `half` | Half | `x`, `y`, `t`, `dir` (`/` or `\`) |
| `quarter` | Quarter | `x`, `y`, `t`, `corner` (`tl`, `tr`, `bl`, `br`) |
| `threeQuarter` | Three-quarter | `x`, `y`, `t`, `dir` (long leg), `corner` (short leg) |
| `back` | Backstitch | `t`, `points` (two or more) |
| `knot` | French knot | `x`, `y`, `t`, `wraps` (1 to 3) |

Rules:

- Cells run from (0, 0) top left to (width − 1, height − 1). Backstitch points and knots sit on grid intersections (0 to width, 0 to height), in steps of 0.5.
- `t` is an index into the one shared `palette`.
- A cell holding any partial stitch has `-1` in `full`. A cell can hold up to four quarters.
- `strands` gives defaults per type; any stitch may override with its own `strands`.
- Draw order: full, partial, backstitch, knots.
- `palette` stores name and hex as at export, so files still render if the reference table changes.
- `source.thumbnail` (at most 400 px) is always written; `source.image` (the original photo, at most 2,000 px) is optional. Re-converting replaces `full` only and keeps partials, backstitch and knots.
- `meta` and `view` are optional. Undo history, selection and clipboard are never stored.
- Validate on import against `docs/stitch.schema.json` (JSON Schema). Files may name it in a `"$schema"` field so editors check them as they type. Report every error with its path, such as `stitches.back[3].points[1]`, and never open a half-valid file.
- **Unknown fields are preserved** and written back unchanged on save; keep them in `Pattern.extra`.
- Any breaking change bumps `version` and adds a migration in `export/stitch_json.py`.

## Part stitches, backstitch and French knots (epic #13)

The spec's Editor and PDF sections are the source of truth; the rules that are easy to get wrong:

Editor (`app/static/editor.js`):

| Tool | Key | Behaviour |
| --- | --- | --- |
| Part stitch | Q | Options: half, quarter, three-quarter. The clicked corner zone of the cell sets direction: quarter goes in that corner; half is `\` for tl/br zones and `/` for tr/bl; three-quarter puts the short leg in the clicked corner and the long leg on the other diagonal. Placing one on a full stitch sets that cell's `full` to `-1`. |
| Backstitch | B | One click per point, snapped to intersections (Alt adds cell centres and edge midpoints). Double-click or Enter finishes; Esc cancels; Shift locks to 0°, 45° or 90°. |
| French knot | K | One click on a grid point (Alt for cell centres). Option: wraps 1 to 3, default 2. |

- Every tool's options bar shows strands, defaulting to `strands` for that type.
- Erase and Picker act on the top layer under the cursor: knot, then backstitch, then part stitch, then full.
- Fill works on full stitches only. Select, copy, paste, move and flip carry every layer; backstitch and knots go with a selection only when wholly inside it. Replace all swaps a thread across all types.
- Backstitch and knot layers can be shown, faded or hidden; hidden layers can't be edited.

PDF (`app/export/pdf.py`):

- Full: symbol on a light tint. Half: diagonal plus half-size symbol. Quarter: quarter-size symbol in its corner. Three-quarter: ~60% symbol in the larger triangle plus a fine long-leg diagonal.
- Backstitch: solid line in the thread colour, width by strands. In black and white each backstitch thread gets its own dash pattern; beyond eight, label lines with key numbers.
- French knot: ~1.2 mm filled circle; in black and white each knot thread gets its own marker (solid, ring, ring with dot, ...).
- The key has three parts: cross stitches (count per type), backstitch (length in cm), French knots (count, wraps); every row shows DMC, name and strands.
- Optional overlay pages repeat backstitch and knots over faded cross stitches.
- Skein estimates count half as 0.5 of a full stitch, quarter 0.25, three-quarter 0.75, knot about 1, backstitch about 1 per 3 cells of length. These are estimates and must be editable in Settings.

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
