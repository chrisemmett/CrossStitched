# CrossStitched

Turn any photo into a cross stitch chart that uses only the DMC threads you already own.

> **Status:** early development. The design is done; the code is next.

## What it does

1. **Load your inventory.** Import a CSV of the DMC threads in your stash.
2. **Convert a photo.** Pick a grid size and how many colours you want. The app matches every stitch to the closest thread you own, judged by how colours look to the eye rather than raw RGB values.
3. **Edit by hand.** Paint, erase and fill individual stitches, swap one thread for another, and undo anything.
4. **Export.**
   - **PDF chart** to stitch from: cover, thread key with stitch counts and skeins needed, and chart pages with symbols, bold 10 × 10 gridlines and row and column numbers.
   - **`.stitch.json` file** that reopens the pattern exactly as you left it.

## Inventory format

A plain CSV with your DMC numbers and, optionally, how many skeins you have:

```csv
dmc,quantity
310,3
blanc,2
321,1
3865,0.5
```

## Running it locally

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/chrisemmett/CrossStitched.git
cd CrossStitched
uv sync
uv run uvicorn app.main:app --reload
```

Then open http://localhost:8000.

## Development

```bash
uv run pytest                              # run the tests
uv run ruff check . && uv run ruff format . # lint and format
```

See [docs/ROADMAP.md](docs/ROADMAP.md) for the plan, and [CLAUDE.md](CLAUDE.md) for the architecture, the colour-matching rules and the `.stitch.json` format.

## Built with

FastAPI, Jinja2 and HTMX for the web app; Pillow, NumPy and scikit-image for image processing and colour matching; ReportLab for PDFs; SQLite for storage.

## Credits

DMC thread colours come from the MIT-licensed [sharlagelfand/dmc](https://github.com/sharlagelfand/dmc) dataset. DMC does not publish official colour values, so on-screen colours are close approximations of the real threads.

DMC is a trademark of DMC. This project is not affiliated with DMC.
