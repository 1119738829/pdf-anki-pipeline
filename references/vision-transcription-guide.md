# Multimodal Vision Transcription Guide

This pipeline requires direct visual reading of `pages_png/page_XXXX.png` via `view_image`. Never use local OCR tools or PDF text-dump shortcuts.

## Batching & Page Offset

- Inspect 3 to 5 consecutive page PNGs per batch so headings, continuing tables, and chapter transitions stay coherent.
- Compute `page_offset = printed_book_page - pdf_page_number` when front matter shifts page numbering (for example, PDF page 1 shows textbook page 4 -> `--page-offset 3`).
- Skip blank/copyright pages deliberately in `page_chapter_mapping.json` or mark them with zero clozes only if intentionally preserved as section dividers.

## Semantic HTML Rules (`pages_html/page_XXXX.html`)

- Emit clean HTML fragments only (`h1`–`h4`, `p`, `ul`/`ol`/`li`, `table`/`thead`/`tbody`/`tr`/`th`/`td`, `figure`/`img`, `mark`, `strong`, `sub`/`sup`).
- Never emit `<!DOCTYPE>`, `<html>`, `<head>`, `<body>`, `<style>`, or inline `<script>` inside card HTML.
- Preserve original wording, numbers, units, and superscripts/subscripts (`Ca<sup>2+</sup>`, `HCO<sub>3</sub><sup>-</sup>`, `PaCO<sub>2</sub>`).
- Keep comparison operators safe: write `pH&lt;7.35` (or let `normalize_html.py` escape bare `<` / `>` automatically).
- Preserve complex tables as true HTML `<table>` structures with `<thead>` and `colspan`/`rowspan` when needed. Never replace dense tables with plain paragraphs.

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
