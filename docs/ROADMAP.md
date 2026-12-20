# Roadmap

The work is split into epics, each a GitHub issue labelled [`epic`](https://github.com/chrisemmett/CrossStitched/labels/epic). They are grouped into phases so that each phase ends with something the stitcher can use.

## Phase 1: Foundations

The pure Python core, fully tested, with no UI beyond inventory import.

| Epic | Delivers |
| --- | --- |
| #3 Project foundations and tooling | uv, FastAPI skeleton, Ruff, pytest, CI, DMC reference CSV, SQLite |
| #4 DMC reference data and thread inventory | Inventory CSV import, unknown-number reporting, hex overrides |
| #5 Colour matching and conversion pipeline | Lab + CIEDE2000 matching, box resize, reduce to N, tidy, dithering |
| #6 Pattern model and .stitch.json v1 | `Pattern`, JSON Schema, validation with paths, lossless round trip, symbols |

## Phase 2: Photo to pattern

| Epic | Delivers |
| --- | --- |
| #7 Image to pattern (conversion UI) | Upload, crop, settings with live preview, `POST /api/convert` |

**Milestone:** a photo becomes a pattern of threads she owns.

## Phase 3: Edit and keep

| Epic | Delivers |
| --- | --- |
| #8 Editor core | Canvas, paint, erase, fill, picker, zoom, pan, undo |
| #9 Palette panel and thread management | Swap, highlight, add thread, counts |
| #10 Saving, autosave and .stitch.json import/export | Autosave, pattern list, JSON download and import |

**Milestone:** she can touch up a pattern and nothing is ever lost.

## Phase 4: Stitch from it

| Epic | Delivers |
| --- | --- |
| #11 PDF chart export | Cover, key with skeins, page map, tiled chart pages |

**Milestone:** first complete v1 loop: photo, edit, print.

## Phase 5: Richer editing

| Epic | Delivers |
| --- | --- |
| #12 Selection, copy and paste | Select, cut, copy, paste, move, flip, cross-pattern clipboard |
| #13 Partial stitches, backstitch and French knots | Every stitch type in the editor and PDF |

## Phase 6: Ready for daily use

| Epic | Delivers |
| --- | --- |
| #14 Hardening, deployment and quality bar | Docker, performance, browsers and iPad, edge cases, accessibility |

## Open questions for the owner

These come from the spec and affect the epics noted.

- Enforce inventory quantities, or only warn? (#4)
- Add a brand column now in case Anchor is added later? (#4)
- Is iPad the main device, making the editor touch-first? (#8)
- Show a "confetti score" of isolated stitches? (#5)
- Put her name or a copyright line on exported PDFs? (#11)

## Working on an epic

Break an epic into small issues or PRs as work starts; tick its checklist as they merge. Every bug fix in `core/` or `export/` gets a test (see CLAUDE.md).
