# Multimodal Vision Transcription Guide

This pipeline requires direct visual reading of `pages_png/page_XXXX.png` via `view_image`. Never use local OCR tools or PDF text-dump shortcuts.

## Batching & Page Offset

- Inspect 3 to 5 consecutive page PNGs per batch so headings, continuing tables, and chapter transitions stay coherent.
- For multi-hundred-page PDFs, split pages into non-overlapping `5-10` page chunks across batch workers and update `manifests/progress.json` (`completed_pages`, `failed_pages`) after every chunk so long runs stay resumable.
- When small fonts or dense clinical tables cannot be read reliably at default DPI, re-render and slice into overlapping horizontal bands via `scripts/slice_pages.py --dpi 260 --bands 3 --overlap-px 90`.
- Compute `page_offset = printed_book_page - pdf_page_number` when front matter shifts page numbering (for example, PDF page 1 shows textbook page 4 -> `--page-offset 3`).
- Skip blank/copyright pages deliberately in `page_chapter_mapping.json` or mark them with zero clozes only if intentionally preserved as section dividers.

## Page-Fidelity & Cloze Policy

- Default to one HTML fragment and one Anki note per PDF page. Preserve the page's original paragraph sequence, section boundary, table layout, and figure placement. Do not merge, split, reorder, or summarize pages unless the user explicitly requests a different card model.
- Establish `page_offset` from the first content page and verify it again at chapter boundaries. The final `PageNumber` must equal the printed textbook page so the deck can be studied alongside the electronic book.
- Treat the user's cloze instructions as binding. Convert red/highlighted phrases, defined terms, diagnostic cutoffs, drug/pathogen associations, and critical comparison cells into atomic clozes while leaving supporting context visible. If a policy is ambiguous, prefer precise phrases over whole sentences and record the choice in the workspace notes.

## Semantic HTML Rules (`pages_html/page_XXXX.html`)

- Emit clean HTML fragments only (`h1`–`h4`, `p`, `ul`/`ol`/`li`, `table`/`thead`/`tbody`/`tr`/`th`/`td`, `figure`/`img`, `mark`, `strong`, `sub`/`sup`).
- Never emit `<!DOCTYPE>`, `<html>`, `<head>`, `<body>`, `<style>`, or inline `<script>` inside card HTML.
- Preserve original wording, numbers, units, and superscripts/subscripts (`Ca<sup>2+</sup>`, `HCO<sub>3</sub><sup>-</sup>`, `PaCO<sub>2</sub>`).
- Preserve highlight semantics cleanly using `.highlight-red` (red emphasis), `.hl-yellow` (yellow marker), and `.hl-green` (green section headings).
- Omit scanning watermarks (site URLs, QR captions) and running page headers/footers before joining cross-paragraph lines; enable `--strip-watermarks` in `normalize_html.py` / `upgrade_deck.py` for automated cleanup.
- Keep comparison operators safe: write `pH&lt;7.35` (or let `normalize_html.py` escape bare `<` / `>` automatically).
- Preserve complex tables as true HTML `<table>` structures with `<thead>` and `colspan`/`rowspan` when needed. Never replace dense tables with plain paragraphs.
- **Dual Text + 1:1 Table Figure Presentation**: For ultra-dense clinical tables, keep both the searchable HTML `<table>` and a cropped 1:1 HD original table image right below it (`<figure class="figure"><img src="fig_p0012_table1.png">...</figure>`). Compute dynamic full-height bounding boxes down to the next section heading rather than fixed height offsets so zero rows are clipped.

## Cloze Marking Strategy

- Write clozes using standard Anki syntax `{{c1::target text}}` or hinted `{{c1::target text::hint}}`.
- Prioritize:
  - Red, bold, underlined, or boxed key words from textbook/handout slides
  - Diagnostic cutoffs, reference ranges, and drug/pathogen associations
  - Key differentiating cells inside comparison tables
- Keep each cloze atomic (1 phrase or value, not an entire multi-sentence paragraph).
- Avoid nesting cloze markers inside HTML tag attributes (`<img src="...">` or `colspan="..."`).

## Figure Cropping Spec (`manifests/figures_spec.json`)

When a page contains illustrations, flowcharts, microscopy photos, or ECG/waveform strips that cannot be represented cleanly as HTML tables:

```json
{
  "figures": [
    {
      "pdf_page": 12,
      "bbox": [310, 115, 680, 890],
      "coord_mode": "norm1000",
      "order": "yx",
      "output_filename": "fig_p0012_01.png",
      "caption": "图1-3 细胞周期示意图"
    }
  ]
}
```

- Use `[y1, x1, y2, x2]` normalized `0..1000` (`coord_mode: "norm1000"`, `order: "yx"`).
- Include the figure plus its caption in the initial bbox. `crop_figures.py` then trims surrounding whitespace and detects colored content to tighten the crop; set `trim_white: false` or raise `saturation_threshold` only when a pale illustration requires the original boundary.
- Visually inspect the crop with `view_image` before packaging. Confirm that axis labels, legends, captions, and all rows/columns remain intact and that no surrounding body text or adjacent figure is included.
- Embed the cropped image cleanly inside the page HTML using only its basename:

```html
<figure class="figure">
  <img src="fig_p0012_01.png" alt="图1-3 细胞周期示意图">
  <figcaption class="figure-title">图1-3 细胞周期示意图</figcaption>
</figure>
```

## Atomic Q&A JSON Schema (`manifests/cards.json`)

When `--preset atomic-qa` is chosen instead of page-level cards, emit an array of card objects:

```json
[
  {
    "card_id": "p0012_01",
    "pdf_page": 12,
    "book_page": 15,
    "deck_path": "临床医学::01 第一篇 总论::01 第一章 绪论",
    "chapter_path": "01 第一篇 总论 / 01 第一章 绪论",
    "topic_title": "代谢性酸中毒血气阈值",
    "question_html": "<p>失代偿期代谢性酸中毒的动脉血 pH 常为 {{c1::pH&lt;7.35}}，原发改变为 {{c1::HCO<sub>3</sub><sup>-</sup> 降低}}。</p>",
    "answer_html": "<p>常见代偿表现为 PaCO<sub>2</sub> 继发性降低。</p>"
  }
]
```
