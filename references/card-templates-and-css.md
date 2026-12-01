# Card Templates & Styling Reference

## Preset Comparison

| Preset | Note Type Name | Fields | Best Use Case |
|---|---|---|---|
| `interactive-v6` | `PDF Custom Interactive v6` | `Content`, `PageNumber`, `ChapterPath`, `SourceBook` | Default page-level study cards with toolbar, counter, night mode, mobile table scroll |
| `interactive-v5` | `PDF Custom Interactive v5` | `Content`, `PageNumber` | Backward compatibility with existing `PDF Custom Interactive v5` collections |
| `atomic-qa` | `PDF Atomic QA v1` | `TopicTitle`, `QuestionHTML`, `AnswerHTML`, `ChapterPath`, `PageNumber`, `SourceBook` | Fine-grained spaced repetition (one concept per card) |
| `native-cloze` | `PDF Native Cloze v1` | `Text`, `Extra`, `ChapterPath`, `PageNumber`, `SourceBook` | Anki native `{{cloze:Text}}` `[...]` behavior |
| `ref-values-v7` | `PDF Custom Interactive v7 - Ref Values` | `Content`, `ChapterName`, `SourceBook` | Clinical reference ranges & quantitative cutoff decks |

## Interaction Behavior (`interactive-v6` & `interactive-v5`)

1. **Tap a cloze span**: Toggles `.revealed` on that cloze and updates `lastRevealedIndex`.
2. **Tap blank background**: Reveals the next unrevealed cloze sequentially (`(lastRevealedIndex + step) % total`). When all clozes are revealed, tapping background resets all clozes back to hidden.
3. **Double-click**: Double-clicking a cloze ensures it is revealed; double-clicking card background reveals all clozes on the page.
4. **`interactive-v6` toolbar**: Displays `ChapterPath` (fallback `SourceBook`), live `revealed / total` counter, and an `全部展开 / 全部收起` toggle button.
5. **Back side**: Automatically adds `.revealed` to every `.interactive-cloze` element (red bold `#d9534f` on light tint).

## Responsive & Dark Mode Guarantees

- `normalize_page_html()` wraps every top-level `<table>` in `<div class="table-wrap">` so wide medical/comparison tables scroll horizontally on mobile (`390px` viewport) instead of overflowing the entire card body.
- `interactive_v6.css` and `atomic_qa.css` include `.nightMode`, `body.nightMode`, and `body.night_mode` rules compatible with Anki Desktop, AnkiDroid, and AnkiMobile.
- `build_apkg.py` computes deterministic `model_id`, `deck_id`, and `note.guid` via SHA-256 (`common.py`), preventing duplicate card creation on deck rebuilds.
