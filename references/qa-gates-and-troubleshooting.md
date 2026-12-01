# QA Gates & Troubleshooting

## `audit_apkg.py` Checks

### Hard Errors (Fail `--strict`)

- `empty_deck`: Package has 0 notes.
- `missing_zip_media` / `missing_referenced_media`: An `<img src="...">` reference in a card does not resolve to an entry inside the `.apkg` `media` manifest or zip archive.
- `non_flattened_media_path`: An `<img src="subdir/fig.png">` includes directory separators (`media/`, `production_batch/`, etc.). Anki Desktop/Mobile require flat filenames in `collection.media`.
- `full_document_wrapper_in_field`: Card field contains `<!DOCTYPE>`, `<html>`, `<head>`, `<body>`, or `<style>`, which overrides Anki's own `.card` theme and breaks night mode.
- `uncompiled_cloze_syntax`: Non-native-cloze note still contains raw `{{c1::...}}` markup that was never compiled into `<span class="interactive-cloze">`.
- `unescaped_angle_bracket`: Raw `<` outside valid HTML tags (for instance `pH<7.35`), which causes browsers/Anki to treat following text as a broken HTML tag and hide it.

### Warnings (Inspect Before Delivery)

- `duplicate_page_numbers`: Same numeric `PageNumber` appears on multiple cards (expected only in `atomic-qa`, suspicious in page-level decks).
- `zero_cloze_notes`: Cards with zero clozes (verify whether they are intentionally reference-only or missed during transcription).
- `orphan_media_files`: Images bundled into the `.apkg` that no card references.
- `unpadded_subdeck_names`: Multi-level subdeck segments lacking zero-padded prefixes (`01 `, `02 `), causing scrambled pinyin/alphabetical sorting in Anki.
- `chapter_order_anomalies`: Chapter numbers decrease inside the same part (for example `34 第二章 ...` appearing after `11 第十一章 ...`) or a chapter spans non-contiguous pages.

## `preview_cards.py` Headless Browser Checks

- Renders representative cards containing images, tables, and clozes in headless Chromium.
- Verifies `console_errors == 0`, `page_errors == 0`, `broken_images == 0`, interactive cloze click toggling, `#anki-toggle-all` expand/collapse (`interactive-v6`), and mobile `390x844` layout overflow.
- Saves PNG screenshots to `_qa_renders/` for visual inspection with `view_image`.

## Common Fixes

- **Playwright fails with missing browser**: Run `python -m playwright install chromium`.
- **Chinese path or stdout encoding error on Windows**: Every script calls `configure_utf8_stdio()`; if invoking via PowerShell scripts, set `$OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new()`.
- **Upgrading a legacy deck in one command**: Run `python scripts/upgrade_deck.py --apkg "<old.apkg>" --out "<upgraded.apkg>" --strip-watermarks --preview --strict` (or pass `--collection "<path>/collection.anki2" --deck-prefix "<Deck>"`). Use `--chapter-fixes fixes.json` (`part_renames`, `chapter_renames`, `page_overrides`) if the legacy deck contains misspelled or misplaced chapter names.
