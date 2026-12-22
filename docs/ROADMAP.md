# Roadmap

**Status, 22 December 2026:** all six phases are complete and every epic is closed. No further phase is planned yet. Work outside the epics is listed under [Beyond the epics](#beyond-the-epics), and what is still missing under [Known gaps](#known-gaps).

The first version was split into epics, each a GitHub issue labelled [`epic`](https://github.com/chrisemmett/CrossStitched/issues?q=label%3Aepic). They were grouped into phases so that each phase ended with something the stitcher could use.

## Phase 1: Foundations (done)

The pure Python core, fully tested, with no UI beyond inventory import.

| Epic | Delivers |
| --- | --- |
| [#3](https://github.com/chrisemmett/CrossStitched/issues/3) Project foundations and tooling | uv, FastAPI skeleton, Ruff, pytest, CI, DMC reference CSV, SQLite |
| [#4](https://github.com/chrisemmett/CrossStitched/issues/4) DMC reference data and thread inventory | Inventory CSV import, unknown-number reporting, hex overrides |
| [#5](https://github.com/chrisemmett/CrossStitched/issues/5) Colour matching and conversion pipeline | Lab + CIEDE2000 matching, box resize, reduce to N, tidy, dithering |
| [#6](https://github.com/chrisemmett/CrossStitched/issues/6) Pattern model and .stitch.json v1 | `Pattern`, JSON Schema, validation with paths, lossless round trip, symbols |

## Phase 2: Photo to pattern (done)

| Epic | Delivers |
| --- | --- |
| [#7](https://github.com/chrisemmett/CrossStitched/issues/7) Image to pattern (conversion UI) | Upload, crop, settings with live preview, re-convert, `POST /api/convert` |

**Milestone:** a photo becomes a pattern of threads the stitcher owns.

## Phase 3: Edit and keep (done)

| Epic | Delivers |
| --- | --- |
| [#8](https://github.com/chrisemmett/CrossStitched/issues/8) Editor core | Canvas, paint, erase, fill, picker, zoom, pan, undo |
| [#9](https://github.com/chrisemmett/CrossStitched/issues/9) Palette panel and thread management | Swap, highlight, add thread, counts |
| [#10](https://github.com/chrisemmett/CrossStitched/issues/10) Saving, autosave and .stitch.json import/export | Autosave, pattern list, JSON download and import |

**Milestone:** the stitcher can touch up a pattern and nothing is ever lost.

## Phase 4: Stitch from it (done)

| Epic | Delivers |
| --- | --- |
| [#11](https://github.com/chrisemmett/CrossStitched/issues/11) PDF chart export | Cover, key with skeins, page map, tiled chart pages |

**Milestone:** first complete v1 loop: photo, edit, print.

## Phase 5: Richer editing (done)

| Epic | Delivers |
| --- | --- |
| [#12](https://github.com/chrisemmett/CrossStitched/issues/12) Selection, copy and paste | Select, cut, copy, paste, move, flip, cross-pattern clipboard |
| [#13](https://github.com/chrisemmett/CrossStitched/issues/13) Partial stitches, backstitch and French knots | Every stitch type in the editor and PDF |

## Phase 6: Ready for daily use (done)

| Epic | Delivers |
| --- | --- |
| [#14](https://github.com/chrisemmett/CrossStitched/issues/14) Hardening, deployment and quality bar | Docker, performance, browsers and iPad, edge cases, accessibility |

## Beyond the epics

Added alongside or after the epics, all merged:

| Pull request | Delivers |
| --- | --- |
| [#16](https://github.com/chrisemmett/CrossStitched/pull/16) | Blank canvas: start a pattern without a photo |
| [#18](https://github.com/chrisemmett/CrossStitched/pull/18), [#19](https://github.com/chrisemmett/CrossStitched/pull/19) | Restyled pages, one picture view with a crop marquee, iPad layout |
| [#21](https://github.com/chrisemmett/CrossStitched/pull/21) | Docker image published to GitHub Container Registry from `main` |
| [#25](https://github.com/chrisemmett/CrossStitched/pull/25) | Stitching progress, shapes, wand, mirror, rotate, tidy, canvas size, thread sorting and merging, centre marks |
| [#27](https://github.com/chrisemmett/CrossStitched/pull/27) | Editor redesigned around the pattern for laptops, tablets and phones |
| [#28](https://github.com/chrisemmett/CrossStitched/pull/28) | Hand, Stamp, Text, Lasso, Outline, Gradient and Paint over |
| [#29](https://github.com/chrisemmett/CrossStitched/pull/29), [#30](https://github.com/chrisemmett/CrossStitched/pull/30) | Related tools share a button; tool options sit beside the pattern |
| [#31](https://github.com/chrisemmett/CrossStitched/pull/31) | Edit and delete backstitches, smoother trackpad zoom |

Since then: stitch mode with progress for every stitch type, progress statistics, inventory editing in the app, background removal, "worth buying" thread suggestions, the stitched picture, and browser tests for the editor's JavaScript.

## Known gaps

- In the editor, the *Stitched* tool still marks full stitches only. Stitch mode marks every stitch type.
- Background removal follows colour alone: a backdrop the same colour as the subject, and touching it, goes too.
- The stitched picture draws every full stitch the same way; it doesn't show strand counts or fabric count.
- The editor's smallest canvas is 5 × 5, so a smaller imported pattern opens but can't be saved from the editor.
- On the re-convert page, the original photo doesn't line up with the pattern once the canvas has been resized. The converted result is placed correctly.
- The browser tests cover the editor's helpers, painting, undo and autosave, and stitch mode. Most editor tools (selection, shapes, backstitch editing, text, gradient) are still untested.
- The editor changes in [#28](https://github.com/chrisemmett/CrossStitched/pull/28) to [#31](https://github.com/chrisemmett/CrossStitched/pull/31) were checked in Chromium only, not in other browsers or on a real tablet or phone.

## Decisions

The spec's open questions, answered by the owner on 20 December 2026:

- Inventory quantities are warned about, never enforced. ([#4](https://github.com/chrisemmett/CrossStitched/issues/4))
- DMC only; no brand column. ([#4](https://github.com/chrisemmett/CrossStitched/issues/4))
- The editor is laptop first; touch and pencil still work. ([#8](https://github.com/chrisemmett/CrossStitched/issues/8)) It has since been given layouts for tablets and phones too. ([#27](https://github.com/chrisemmett/CrossStitched/pull/27))
- Show a confetti score of isolated stitches. ([#5](https://github.com/chrisemmett/CrossStitched/issues/5))
- Keep the rarest-first reduction rule, even though it can drop small details such as eye colour. ([#5](https://github.com/chrisemmett/CrossStitched/issues/5))
- PDFs carry the author's name and a copyright line when set. ([#11](https://github.com/chrisemmett/CrossStitched/issues/11))
- With no inventory imported, conversion uses all 454 DMC shades, and says so. ([#7](https://github.com/chrisemmett/CrossStitched/issues/7))

## Adding to the roadmap

Open an issue labelled `epic` for a large piece of work and add it here. Break it into small issues or PRs as work starts; tick its checklist as they merge. Every bug fix in `core/` or `export/` gets a test.
