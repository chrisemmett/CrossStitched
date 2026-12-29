# CrossStitched

Turn any photo into a cross stitch chart that uses only the DMC threads you already own.

![The pattern editor](docs/screenshots/editor.png)

## What it does

1. **Load your inventory.** Import a CSV of the DMC threads in your stash, or add and change threads one at a time. Until you do, every DMC colour counts as available.
2. **Convert a photo**, or **start from a blank canvas** and draw your own design. Pick a grid size and how many colours you want; a live preview updates as you go. Every stitch is matched to the closest thread you own, judged by how colours look to the eye (CIEDE2000) rather than raw RGB values. The background can be left unstitched, and the preview suggests the few threads most worth buying.
3. **Edit by hand.** Paint, erase and fill; lines, rectangles and ellipses; half, quarter and three-quarter stitches, backstitch and French knots; mirror as you draw; select by area or by colour, then copy, paste, move, flip and rotate; swap, merge or remove a thread everywhere at once; tidy stray stitches; resize the canvas; mark what you've stitched. Everything can be undone, and work saves itself as you go.
4. **Stitch from the screen.** Stitch mode shows the chart on its own: tap each stitch as you finish it, light up one thread at a time and bookmark where you stopped. The pattern's page shows how far along you are, your pace and a likely finish date.
5. **Print and save.**
   - **PDF chart** to stitch from: a cover, a thread key with stitch counts and skeins needed, a page map, and chart pages with symbols, bold 10 × 10 gridlines, row and column numbers, arrows marking the centre and a two-square overlap between pages. In colour or black and white, on A4 or US Letter.
   - **A stitched picture**: the pattern drawn as thread on fabric, to see how it will look or to share.
   - **`.stitch.json` file** that reopens the pattern exactly as you left it, on this computer or another.

| Convert a photo | The pattern | A printed chart page |
| --- | --- | --- |
| ![Converting a photo, with a live preview](docs/screenshots/convert.png) | ![A pattern's page, with the chart options](docs/screenshots/pattern.png) | ![A chart page from the PDF](docs/screenshots/chart.png) |

## A short guide

**Your threads.** Go to *Inventory* and import a CSV like the one below. Numbers the app doesn't know are listed and skipped. After that, add a thread by its DMC number, change how many skeins you have, or remove one, right on the page; *Download as CSV* gives the list back. If a colour on screen doesn't match your real thread, open *Settings* and change that shade's colour; every pattern then uses yours. DMC publishes no official colour values, so the built-in ones are close approximations.

**A new pattern from a photo.** Choose *New pattern* and pick a photo. The picture shows the pattern as it will be stitched; switch to *Original* to see the photo, and drag over it to crop (drag the handles to adjust, or *Reset crop*). The page fills the window: settings on the left, the picture in the middle, and the threads the pattern will use on the right. Set:

- *Grid width*: stitches across. The height follows the shape of the photo, or of your crop. The finished size is shown for your fabric count.
- *Colours*: how many threads to use, at most 60 so the chart symbols stay distinct in black and white.
- *Tidy stray stitches*: removes lone stitches that are slow to stitch and hard to see.
- *Blend colours*: dithering, for smoother shading at the cost of more single stitches.
- *Background*: choose *Remove the background*, then click the backdrop in the preview. The area of that colour that touches the spot is left unstitched; click more spots to take more away, and use *How much to remove* if it takes too little or too much.

Under the preview, *Worth buying* lists up to three threads you don't own that would bring the pattern closest to the photo, with how much each would help.

Then *Create pattern*. The pattern's page has the same *Original* and *Pattern* switch, to compare the two, and a third view, *Stitched*, which draws the pattern as thread on fabric: the whole piece in a frame, with the light and the small unevenness of real stitching. Click it (or pinch, or use the + and − buttons) to look closer, down to single crosses, and drag to move about. *Download as a picture* saves that view; *Fabric colour* changes the cloth behind it; *Duplicate* makes a copy to experiment on.

**A blank canvas.** Choose *Start from a blank canvas*, give the size in stitches and a few starting threads (DMC numbers, such as `310, blanc, 321`). Add more threads in the editor whenever you like.

**The editor.** Pick a tool on the left (each has a one-letter shortcut, shown when you hover) and a thread on the right. A small corner mark means more tools share that button: press and hold it (or right-click) to choose between *Select* and *Lasso*, *Fill* and *Gradient*, or *Half*, *Quarter* and *¾ stitch*. The one you choose stays on the button until you close the tab. A tool's options open beside the pattern, above the threads (on a tablet or phone, floating over its edge), and fold away with a click on their heading.

- *Half*, *Quarter* and *¾ stitch*: click in the corner of the square where the short leg goes. Choose the half stitch direction in the tool's options.
- *Backstitch*: click from hole to hole; right-click, double-click, press Enter or click the last point again to finish the line. Backspace takes back the last point, and Esc cancels the line. Switch to *Edit* in the tool's options (or press B again) to change lines already there: click one to select it, then drag a point to move it, a small dot to bend the line there, or the line itself to move it all. *Delete line*, *Delete point*, *Use current thread* and *Strands* change the selected line; the Delete key removes the picked point, or the line if none is picked.
- *Knot*: click a hole to add a French knot, or click it again to remove it.
- *Select* (S): drag to select, then copy, cut, delete, flip, rotate (R, or Shift+R the other way), drag to move, or nudge with the arrow keys (Enter places it, Esc puts it back). Shift and drag adds to the selection, Alt and drag takes away, and a click elsewhere deselects. While something is selected, *Paint*, *Erase*, *Fill*, *Shapes* and *Stamp* only change what's inside it. Pasting into another pattern brings its threads along, or swaps in the nearest thread you own.
- *Lasso* (L): draw round the squares to select, whatever the shape. *Invert*, *Grow* and *Shrink* change any selection, and *Outline* backstitches round its edge in the current thread (wand a colour first to outline just that colour).
- *Wand* (W): click a colour to select the squares of it that touch, or tick *Same colour everywhere* for all of them. Shift and click adds to the selection; Alt and click takes away.
- *Fill* (F): with a selection, the fill stays inside it.
- *Gradient* (J): pick two threads one after the other, then drag across a selection, or an area of one colour, to blend from the first to the second in a tidy, stitchable pattern. *Swap* turns it round.
- *Stamp* (O): Alt and click where to copy from (or use *Set source*), then paint somewhere else to copy the full and part stitches there. Every stroke keeps the same distance from the source until you set a new one.
- *Text* (A): type a line, choose one of three sizes and click the pattern to place it in the current thread. It can be nudged, flipped and rotated like a paste before it goes down.
- *Hand* (N): drag to move around the pattern, handy on a touch screen.
- *Paint over* (under the tools): keeps Paint, Erase, Shapes and Stamp to empty squares, or to the colour a stroke starts on, so shading can be reworked without going over the lines.
- *Shapes* (U): line, rectangle or ellipse, outlined at the brush size or filled. Drag from end to end; Shift keeps it straight or square.
- *Mirror* (M): paints, erases and draws shapes and other stitches in two or four places at once, across the middle of the design.
- *Stitched* (D): click or drag over full stitches to mark them done. They turn pale, each thread shows how many are left, and the progress is saved with the pattern. Changing a stitch clears its mark.
- Shift and click with *Paint* or *Erase* draws a straight line from the last square.
- Alt and click picks up a colour without leaving the tool you're using. The dashed lines and arrows mark the centre of the design (untick *Centre* to hide them).
- *Pattern* menu: *Tidy stray stitches* merges lone stitches (or pairs) into their surroundings, across the pattern or inside a selection. *Canvas size* adds squares to any side, or trims them; the photo stays lined up with the stitches.
- *Sort* orders the thread list by DMC number, stitch count or colour; the printed key follows it. *Merge similar threads* lists shades that look almost the same and moves one onto the other.
- *Strands* (on the right): how many strands each kind of stitch uses. The skein estimates follow it.
- Ctrl+Z undoes and Ctrl+Y redoes. Space and drag (or two fingers) moves around; Ctrl and scroll (or pinch) zooms.
- Without a mouse: Tab to the pattern, move with the arrow keys (Shift moves 10) and press Enter to use the tool.
- Press ? for the help, with a table of every shortcut.

**Stitching.** *Start stitching* on a pattern's page (or *Stitch* in the list) opens stitch mode: the chart, and nothing that can change the design.

- Tap a stitch when it is done: it turns pale and its symbol becomes a tick. Tap again to take it back. Part stitches, backstitch lines and French knots are marked the same way.
- Tap a thread to light up only its stitches. While one is lit, only that thread can be marked, so a slip of the finger can't mark its neighbours.
- *Drag to mark* marks a run of stitches in one stroke; otherwise dragging moves the chart. Pinch, or Ctrl and scroll, to zoom.
- *Set bookmark*, then tap a square, to remember where you stopped. *Go to bookmark* brings it back to the middle.
- Progress saves itself. The pattern's page shows stitches done, your pace over the last fortnight, a likely finish date, the days you stitched and your best day.
- Without a mouse: Tab to the chart, move with the arrow keys (Shift moves 10) and press Enter to mark.

**Printing.** On a pattern's page, choose the paper, colour or black and white, and the square size, then *Download PDF chart*. The key says how many skeins of each thread to buy, and warns if you hold fewer than a pattern needs. Your name and a copyright line can go on every page: set defaults in *Settings*, or per pattern.

**Keeping a copy.** *Download .stitch.json* saves the whole design. Open it again from the home page. The format is defined by [docs/stitch.schema.json](docs/stitch.schema.json).

## Inventory format

A plain CSV with your DMC numbers and, optionally, how many skeins you have:

```csv
dmc,quantity
310,3
blanc,2
321,1
3865,0.5
```

## Running it

### On your own computer

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/chrisemmett/CrossStitched.git
cd CrossStitched
uv sync
uv run uvicorn app.main:app --reload
```

Then open http://localhost:8000. Your patterns are kept in `instance/crossstitched.db`.

### With Docker

A ready-made image is published to GitHub Container Registry on every change to `main`, for both Intel/AMD and ARM machines (Raspberry Pi, Apple Silicon, most NAS boxes):

```bash
docker run -d --name crossstitched --restart unless-stopped \
  -p 8000:8000 -v crossstitched-data:/data ghcr.io/chrisemmett/crossstitched:latest
```

Or, with the `compose.yaml` in this repository, `docker compose up -d`. Then open http://localhost:8000. Your patterns live in the `crossstitched-data` volume and survive updates. To update, `docker compose pull && docker compose up -d`.

To build the image yourself instead: `docker build -t crossstitched .`

To run it on a server behind HTTPS, see [docs/deploy.md](docs/deploy.md). It has no login, so keep it private or put a password in front of it.

## Development

```bash
uv run pytest                              # run the tests
uv run ruff check . && uv run ruff format . # lint and format
```

The tests in `tests/test_browser.py` drive the editor and stitch mode in Chromium. They are skipped if there is no browser to start; to run them, install one once:

```bash
uv run playwright install chromium
```

See [docs/ROADMAP.md](docs/ROADMAP.md) for the plan.

## Built with

FastAPI, Jinja2 and HTMX for the web app; Pillow, NumPy and scikit-image for image processing and colour matching; ReportLab for PDFs; SQLite for storage.

## Credits

DMC thread colours come from the MIT-licensed [sharlagelfand/dmc](https://github.com/sharlagelfand/dmc) dataset. DMC does not publish official colour values, so on-screen colours are close approximations of the real threads.

The display typeface is [Fraunces](https://github.com/undercasetype/Fraunces), under the SIL Open Font License (see `app/static/fonts/OFL-Fraunces.txt`).

DMC is a trademark of DMC. This project is not affiliated with DMC.

## Licence

MIT, see [LICENSE](LICENSE). The bundled fonts, DMC colour table and htmx keep their own licences, which sit alongside them.
