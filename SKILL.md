---
name: pdf-anki-pipeline
description: "Zero-OCR multimodal industrial pipeline that converts textbook, exam-prep, or handout PDFs into interactive cloze or atomic Q&A Anki decks (.apkg) with figure cropping, HTML sanitization, chapter zero-padding, deterministic IDs, strict QA auditing, and headless Chromium visual verification. Use when converting PDFs into Anki cards, upgrading or auditing existing .apkg decks, or extracting visual PDF pages/tables/diagrams into study flashcards. Do not use for generic PDF-to-Markdown/Word conversion without Anki output or Google NotebookLM workflows."
---

# PDF Anki Pipeline

Industrial, resumable pipeline for converting visual PDFs (textbooks, medical/exam guides, slides, handouts) into high-density interactive Anki `.apkg` packages without losing tables, diagrams, or chapter hierarchy.

## Non-Negotiable Rules

1. **Zero Local OCR**: Never invoke, install, or fall back to any local OCR library or PDF text-extraction shortcut. PyMuPDF (`fitz`) is permitted **only** to rasterize PDF pages to PNG (`render_pages.py`) and optionally read outline bookmarks (`doc.get_toc()`). Every page must be transcribed by the multimodal LLM inspecting page PNGs via `view_image`.
2. **Fragment-Only Card HTML**: Card fields must contain clean HTML fragments, never full `<!DOCTYPE html>` / `<html>` / `<head>` / `<body>` / `<style>` wrappers.
3. **Safe Medical & Math Comparisons**: Escape bare `<` and `>` outside valid HTML tags (for example `pH<7.35` -> `pH&lt;7.35`) so Anki's webview does not swallow trailing text.
4. **Flat Media Basenames**: Store cropped figures in `media/` with unique basenames (`fig_p0012_01.png`) and reference them as `<img src="fig_p0012_01.png">` with zero subdirectory prefixes.
5. **Zero-Padded Subdeck Hierarchy**: Prefix Anki multi-level subdecks (`Root::01 Part::01 Chapter`) with zero-padded indices so Anki preserves book order instead of sorting by pinyin or alphabet.
6. **Mandatory QA Gates Before Delivery**: Run `audit_apkg.py --strict` and `preview_cards.py --strict`, then visually inspect rendered screenshots in `_qa_renders/` using `view_image`.

## Card Modes (Choose Before Transcribing)

- **`interactive-v6` (Default)**: Page-fidelity study card with top chapter/source toolbar, live `revealed / total` cloze counter, `Expand All / Collapse All` button, click-to-toggle single cloze, sequential background-click reveal, double-click reveal, responsive `.table-wrap`, and Anki dark-mode CSS.
- **`interactive-v5`**: Exact compatibility with classic `PDF Custom Interactive v5` (`Content`, `PageNumber` fields only).
- **`atomic-qa`**: Splits dense pages into one concept per card (`TopicTitle`, `QuestionHTML`, `AnswerHTML`, `ChapterPath`, `PageNumber`, `SourceBook`) for shorter daily Anki review sessions.
- **`native-cloze`**: Emits Anki's built-in `{{c1::...}}` Cloze note type for users who prefer native `[...]` cards over tap-to-reveal HTML spans.
- **`ref-values-v7`**: Dedicated reference-range / quantitative cutoff deck (`Content`, `ChapterName`, `SourceBook`).

See [references/card-templates-and-css.md](references/card-templates-and-css.md) for template details.

## Operating Modes

Run commands relative to this skill directory (the folder containing this `SKILL.md`).

- **Mode A — New PDF to Interactive Anki**: Full 6-stage pipeline below.
- **Mode B — Dense / Small-Font Page High-DPI Slicing**: When tables or small fonts are hard to read on full-page PNGs, run `scripts/slice_pages.py` at `240-300` DPI to split target pages into overlapping horizontal bands along whitespace gaps before `view_image` inspection.
- **Mode C — One-Command Legacy Deck Upgrade & Auto-Repair**: Run `scripts/upgrade_deck.py` on any legacy `.apkg` or Anki `collection.anki2` to strip `<!DOCTYPE>` wrappers, recompile multiline `{{cN::...}}` (`re.DOTALL`), escape `<` / `>`, flatten `production_batch/` or `media/` paths, recover orphan media, zero-pad subdecks, upgrade to `interactive-v6`, and run strict QA gates.

## Default Page-Fidelity Contract

The default contract for a textbook conversion is **one HTML card per printed PDF page** and one deterministic Anki note per page. Preserve the original reading order, page boundaries, section breaks, highlighted phrases, tables, and figures. Use `atomic-qa` only when the user explicitly asks to split pages into smaller cards. Record and verify the `--page-offset` so `PageNumber` shows the printed book page, not the PDF page.

Every delivered page must satisfy these minimum checks:

1. The user's cloze policy is applied exactly: key terms, red/highlighted phrases, boxed facts, and critical table cells become atomic `{{cN::...}}` fields; ordinary narrative remains visible.
2. The rendered page reads like the electronic textbook, with stable typography, table scrolling, chapter navigation, and the printed page number.
3. Figures are cropped at their actual content boundary and embedded adjacent to their original location, with captions intact and no surrounding body text, page header, or neighboring illustration bleeding into the crop.

## 6-Stage Industrial Workflow

All scripts reside under `scripts/`. Keep workspace artifacts organized inside the project directory created by `init_workspace.py` (`pages_png/`, `pages_html/`, `media/`, `manifests/`, `dist/`, `_qa_renders/`).

### Stage 1: Initialize Workspace & Rasterize PDF

```bash
python scripts/init_workspace.py --root "<workspace>" --book-name "<Book>" --deck-name "<RootDeck>" --pdf "<input.pdf>" --page-offset 0 --preset interactive-v6
python scripts/render_pages.py --pdf "<input.pdf>" --out-dir "<workspace>/pages_png" --dpi 180 --manifest-out "<workspace>/manifests/render_manifest.json" --toc-out "<workspace>/manifests/pdf_toc.json"
```

- `render_pages.py` skips existing non-empty PNGs automatically unless `--force` is passed.
- If `pdf_toc.json` contains outline bookmarks, bootstrap chapter mapping right away:

```bash
python scripts/normalize_chapters.py --from-toc "<workspace>/manifests/pdf_toc.json" --total-pages <N> --root-deck "<RootDeck>" --page-offset <offset> --out "<workspace>/manifests/page_chapter_mapping.json"
```

### Stage 2: Multimodal Vision Transcription & Figure Bounding Boxes

Inspect `pages_png/page_XXXX.png` in batches of `3-5` pages via `view_image` (use subagent batch workers for large books and record completed pages in `manifests/progress.json`). For dense tables or tiny print, slice pages first:

```bash
python scripts/slice_pages.py --pdf "<input.pdf>" --pages "12,15-18" --dpi 260 --bands 3 --overlap-px 90 --out-dir "<workspace>/pages_slices"
```

For each page:
1. Write an HTML fragment to `pages_html/page_XXXX.html` preserving headings, lists, and HTML `<table>` structure.
2. Mark key terms, red/highlighted textbook phrases (`.highlight-red`, `.hl-yellow`, `.hl-green`), and answer cells using `{{c1::...}}` (or `{{c1::answer::hint}}`).
3. For complex clinical/reference tables, emit selectable `<table>` HTML and optionally crop a 1:1 HD original table image right below it (dynamic full-height bounding box down to the next section heading, never truncated by a fixed pixel height).
4. Record any figures/diagrams in `manifests/figures_spec.json` using normalized `[y1, x1, y2, x2]` (`0..1000`) coordinates and flat filenames (`fig_p0012_01.png`).
5. Record or refine chapter mapping (`{"1": {"part": "...", "chapter": "..."}}`) in `manifests/page_chapter_mapping.json`.

Read [references/vision-transcription-guide.md](references/vision-transcription-guide.md) before batch transcription.

### Stage 3: Crop Figures & Normalize HTML + Chapters

```bash
python scripts/crop_figures.py --spec "<workspace>/manifests/figures_spec.json" --pages-dir "<workspace>/pages_png" --media-dir "<workspace>/media" --manifest-out "<workspace>/manifests/crop_manifest.json"
python scripts/normalize_html.py --input-dir "<workspace>/pages_html" --in-place --media-dir "<workspace>/media" --page-offset <offset> --strip-watermarks --manifest-out "<workspace>/manifests/html_manifest.json"
python scripts/normalize_chapters.py --mapping "<workspace>/manifests/page_chapter_mapping.json" --root-deck "<RootDeck>" --page-offset <offset> --out "<workspace>/manifests/page_chapter_mapping.json" --report-out "<workspace>/manifests/chapter_report.json"
```

For `atomic-qa` mode, normalize structured JSON with `--cards-json` and `--out-json`. Inspect `manifests/chapter_report.json` and `manifests/html_manifest.json` for missing media or chapter-order anomalies before packaging.

After cropping, visually inspect representative `media/fig_*.png` files with `view_image`, especially multi-row figures, captions, small color legends, and diagrams near page edges. Adjust the vision bbox and rerun `crop_figures.py` when a caption, axis, label, or neighboring paragraph is clipped.

### Stage 4: Build Deterministic `.apkg`

```bash
python scripts/build_apkg.py --html-dir "<workspace>/pages_html" --media-dir "<workspace>/media" --mapping "<workspace>/manifests/page_chapter_mapping.json" --root-deck "<RootDeck>" --source-book "<Book>" --preset interactive-v6 --out "<workspace>/dist/<Book>.apkg" --report-out "<workspace>/manifests/build_report.json"
```

- `build_apkg.py` enforces `--strict-media` by default and assigns deterministic IDs/GUIDs so re-imports update existing cards cleanly without duplicates.
- For `atomic-qa`, pass `--cards-json "<workspace>/manifests/cards.json"`.

### Stage 5: Audit & Headless Visual QA

```bash
python scripts/audit_apkg.py --apkg "<workspace>/dist/<Book>.apkg" --strict --report-out "<workspace>/manifests/audit_report.json"
python scripts/preview_cards.py --apkg "<workspace>/dist/<Book>.apkg" --out-dir "<workspace>/_qa_renders" --limit 3 --strict --report-out "<workspace>/manifests/preview_report.json"
```

Open the generated screenshots in `_qa_renders/` (`desktop_front`, `desktop_back`, `mobile_front`, `night_front`) with `view_image` to confirm typography, table wrapping, image loading, and dark-mode contrast.

### Stage 6: Inspect or One-Command Upgrade Existing Decks

To diagnose and automatically upgrade any existing `.apkg` or local Anki `collection.anki2` in one command:

```bash
python scripts/upgrade_deck.py --apkg "<legacy.apkg>" --out "<workspace>/dist/<Upgraded>.apkg" --work-dir "<workspace>" --strip-watermarks --preview --strict --report-out "<workspace>/manifests/upgrade_report.json"
```

Or inspect / export read-only first:

```bash
python scripts/inspect_deck.py --apkg "<legacy.apkg>" --export-workspace "<workspace>"
```

`upgrade_deck.py` automatically strips `<!DOCTYPE>` wrappers, recompiles multiline `{{cN::...}}`, escapes bare `<` comparisons, flattens `media/` or `production_batch/` paths, recovers orphan media, zero-pads subdecks, and upgrades to `interactive-v6`.

See [references/qa-gates-and-troubleshooting.md](references/qa-gates-and-troubleshooting.md) for failure codes and fixes.
