# pdf-anki-pipeline

Zero-OCR multimodal industrial pipeline for converting textbooks, exam-prep guides, slides, and handouts (`.pdf`) into interactive tap-to-reveal or atomic Q&A Anki decks (`.apkg`) with strict HTML/media QA gates and headless Chromium visual verification.

## Install as an Agent Skill

```bash
npx skills add 1119738829/pdf-anki-pipeline
```

Or clone locally and point your coding agent (`Codex`, `Claude Code`, `Cursor`, `Magpie`, etc.) to `SKILL.md`.

## Design Principles

- **Zero Local OCR**: `PyMuPDF` (`fitz`) is used strictly to rasterize PDF pages to PNG (`render_pages.py`) and read outline bookmarks (`get_toc()`). Content transcription uses multimodal LLM vision directly on rendered PNGs.
- **Dense-Page High-DPI Slicing**: `slice_pages.py` splits dense tables or small-font scans into overlapping horizontal bands at 240–300 DPI along whitespace gaps so multimodal vision reads every row cleanly.
- **Industrial HTML & Symbol Safety**: Strips `<!DOCTYPE>`/`<html>`/`<body>`/`<style>` wrappers, escapes bare medical/math comparisons (`pH<7.35` -> `pH&lt;7.35`), wraps wide tables in `.table-wrap`, compiles multiline `{{c1::...}}` clozes (`re.DOTALL`), and optionally removes scan watermarks (`--strip-watermarks`).
- **Flat Media Guarantee**: Crops visual figures via normalized `[y1, x1, y2, x2]` bounding boxes (`Pillow` + `numpy`, no `cv2` required), trims whitespace, flattens `<img src="...">` paths to basenames, and enforces `--strict-media` during `.apkg` packaging.
- **Order-Safe Anki Hierarchy**: Zero-pads multi-level subdecks (`Root::01 Part::01 Chapter`) and detects non-monotonic chapter numbers or missing page gaps.
- **Deterministic Rebuilds**: Generates stable SHA-256 `model_id`, `deck_id`, and `note.guid` values so re-importing updates notes in place without duplicates.
- **One-Command Legacy Deck Upgrade**: `upgrade_deck.py` repairs existing `.apkg` or `collection.anki2` decks automatically and prints a before/after QA diff.
- **Automated QA Gates**: `audit_apkg.py --strict` checks structural/media integrity across every note, and `preview_cards.py --strict` renders desktop, mobile (`390x844`), and Anki night-mode screenshots in headless Chromium while testing click interactions.

## Prerequisites

```bash
pip install -r requirements.txt
python -m playwright install chromium
```

Dependencies: `PyMuPDF`, `genanki`, `Pillow`, `beautifulsoup4`, `lxml`, `numpy`, `playwright`.

## Card Presets

| Preset | Fields | Description |
|---|---|---|
| `interactive-v6` | `Content`, `PageNumber`, `ChapterPath`, `SourceBook` | Default interactive page card with top toolbar, `revealed / total` counter, `Expand/Collapse All`, sequential tap-to-reveal, dark mode, responsive tables |
| `interactive-v5` | `Content`, `PageNumber` | Classic `PDF Custom Interactive v5` compatibility |
| `atomic-qa` | `TopicTitle`, `QuestionHTML`, `AnswerHTML`, `ChapterPath`, `PageNumber`, `SourceBook` | One concept per card for fine-grained spaced repetition |
| `native-cloze` | `Text`, `Extra`, `ChapterPath`, `PageNumber`, `SourceBook` | Standard Anki `{{cloze:Text}}` `[...]` cards |
| `ref-values-v7` | `Content`, `ChapterName`, `SourceBook` | Reference ranges & quantitative cutoff decks |

## 6-Stage Quickstart

```bash
# 1. Initialize workspace and rasterize PDF
python scripts/init_workspace.py --root ./work --book-name "Medical Review" --deck-name "Medical Review" --pdf ./book.pdf --page-offset 3
python scripts/render_pages.py --pdf ./book.pdf --out-dir ./work/pages_png --dpi 180 --manifest-out ./work/manifests/render_manifest.json --toc-out ./work/manifests/pdf_toc.json

# 2. Inspect ./work/pages_png/page_*.png with multimodal vision -> write ./work/pages_html/page_*.html,
#    ./work/manifests/figures_spec.json, and ./work/manifests/page_chapter_mapping.json

# 3. Crop figures, normalize HTML, and normalize chapter hierarchy
python scripts/crop_figures.py --spec ./work/manifests/figures_spec.json --pages-dir ./work/pages_png --media-dir ./work/media
python scripts/normalize_html.py --input-dir ./work/pages_html --in-place --media-dir ./work/media --page-offset 3
python scripts/normalize_chapters.py --mapping ./work/manifests/page_chapter_mapping.json --root-deck "Medical Review" --page-offset 3 --out ./work/manifests/page_chapter_mapping.json

# 4. Build deterministic .apkg
python scripts/build_apkg.py --html-dir ./work/pages_html --media-dir ./work/media --mapping ./work/manifests/page_chapter_mapping.json --root-deck "Medical Review" --out ./work/dist/MedicalReview.apkg

# 5. Run QA gates & visual preview
python scripts/audit_apkg.py --apkg ./work/dist/MedicalReview.apkg --strict
python scripts/preview_cards.py --apkg ./work/dist/MedicalReview.apkg --out-dir ./work/_qa_renders --limit 3 --strict
```

## Legacy Deck One-Command Upgrade & Inspection

```bash
python scripts/upgrade_deck.py --apkg ./legacy.apkg --out ./upgraded_v6.apkg --strip-watermarks --preview --strict
python scripts/inspect_deck.py --apkg ./legacy.apkg --export-workspace ./upgrade_work
```

## Repository Structure

```text
pdf-anki-pipeline/
|-- SKILL.md
|-- README.md
|-- requirements.txt
|-- agents/openai.yaml
|-- assets/
|   |-- interactive_v6.{css, _front.html, _back.html}
|   |-- interactive_v5.{css, _front.html, _back.html}
|   `-- atomic_qa.{css, _front.html, _back.html}
|-- references/
|   |-- vision-transcription-guide.md
|   |-- card-templates-and-css.md
|   `-- qa-gates-and-troubleshooting.md
|-- scripts/
|   |-- common.py
|   |-- anki_io.py
|   |-- init_workspace.py
|   |-- render_pages.py
|   |-- crop_figures.py
|   |-- normalize_html.py
|   |-- normalize_chapters.py
|   |-- build_apkg.py
|   |-- audit_apkg.py
|   |-- preview_cards.py
|   |-- slice_pages.py
|   |-- upgrade_deck.py
|   `-- inspect_deck.py
`-- tests/
    `-- test_pipeline.py
```
