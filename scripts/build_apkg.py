#!/usr/bin/env python3
"""Build deterministic, media-verified Anki .apkg packages from normalized page HTML or atomic Q&A JSON."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import genanki

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from common import configure_utf8_stdio, load_asset_text, normalize_page_html, stable_guid, stable_int_id
from normalize_chapters import normalize_chapter_mapping

PAGE_NUM_PATTERN = re.compile(r"(\d+)")


def infer_page_num(filename: str) -> int | None:
    stem = Path(filename).stem
    matches = PAGE_NUM_PATTERN.findall(stem)
    if not matches:
        return None
    return int(matches[-1])


def build_model(preset: str, source_book: str) -> genanki.Model:
    seed = f"pdf-anki-pipeline::{preset}::{source_book}"
    model_id = stable_int_id(seed)
    if preset == "interactive-v6":
        return genanki.Model(
            model_id,
            "PDF Custom Interactive v6",
            fields=[
                {"name": "Content"},
                {"name": "PageNumber"},
                {"name": "ChapterPath"},
                {"name": "SourceBook"},
            ],
            templates=[
                {
                    "name": "Card 1",
                    "qfmt": load_asset_text("interactive_v6_front.html"),
                    "afmt": load_asset_text("interactive_v6_back.html"),
                }
            ],
            css=load_asset_text("interactive_v6.css"),
        )
    if preset == "interactive-v5":
        return genanki.Model(
            model_id,
            "PDF Custom Interactive v5",
            fields=[{"name": "Content"}, {"name": "PageNumber"}],
            templates=[
                {
                    "name": "Card 1",
                    "qfmt": load_asset_text("interactive_v5_front.html"),
                    "afmt": load_asset_text("interactive_v5_back.html"),
                }
            ],
            css=load_asset_text("interactive_v5.css"),
        )
    if preset == "atomic-qa":
        return genanki.Model(
            model_id,
            "PDF Atomic QA v1",
            fields=[
                {"name": "TopicTitle"},
                {"name": "QuestionHTML"},
                {"name": "AnswerHTML"},
                {"name": "ChapterPath"},
                {"name": "PageNumber"},
                {"name": "SourceBook"},
            ],
            templates=[
                {
                    "name": "Card 1",
                    "qfmt": load_asset_text("atomic_qa_front.html"),
                    "afmt": load_asset_text("atomic_qa_back.html"),
                }
            ],
            css=load_asset_text("atomic_qa.css"),
        )
    if preset == "native-cloze":
        return genanki.Model(
            model_id,
            "PDF Native Cloze v1",
            model_type=genanki.Model.CLOZE,
            fields=[
                {"name": "Text"},
                {"name": "Extra"},
                {"name": "ChapterPath"},
                {"name": "PageNumber"},
                {"name": "SourceBook"},
            ],
            templates=[
                {
                    "name": "Cloze",
                    "qfmt": (
                        '<div class="anki-toolbar"><div class="anki-toolbar-meta">{{#ChapterPath}}{{ChapterPath}}{{/ChapterPath}}{{^ChapterPath}}{{SourceBook}}{{/ChapterPath}}</div></div>'
                        '<div class="anki-page-card">{{cloze:Text}}</div>'
                        '<div class="anki-page-footer"><span>{{SourceBook}}</span><span>Page: {{PageNumber}}</span></div>'
                    ),
                    "afmt": (
                        '<div class="anki-toolbar"><div class="anki-toolbar-meta">{{#ChapterPath}}{{ChapterPath}}{{/ChapterPath}}{{^ChapterPath}}{{SourceBook}}{{/ChapterPath}}</div></div>'
                        '<div class="anki-page-card">{{cloze:Text}}</div>'
                        '{{#Extra}}<hr id="answer"><div class="remark">{{Extra}}</div>{{/Extra}}'
                        '<div class="anki-page-footer"><span>{{SourceBook}}</span><span>Page: {{PageNumber}}</span></div>'
                    ),
                }
            ],
            css=load_asset_text("interactive_v6.css") + "\n.cloze { font-weight: 700; color: #0070c0; }\n",
        )
    if preset == "ref-values-v7":
        qfmt = load_asset_text("interactive_v6_front.html").replace("{{PageNumber}}", "{{ChapterName}}").replace("Page: {{ChapterName}}", "Chapter: {{ChapterName}}")
        afmt = load_asset_text("interactive_v6_back.html").replace("{{PageNumber}}", "{{ChapterName}}").replace("Page: {{ChapterName}}", "Chapter: {{ChapterName}}")
        return genanki.Model(
            model_id,
            "PDF Custom Interactive v7 - Ref Values",
            fields=[
                {"name": "Content"},
                {"name": "ChapterName"},
                {"name": "SourceBook"},
            ],
            templates=[{"name": "Card 1", "qfmt": qfmt, "afmt": afmt}],
            css=load_asset_text("interactive_v6.css"),
        )
    raise ValueError(f"Unsupported preset: {preset}")


def build_apkg_from_pages(
    *,
    html_dir: Path,
    media_dir: Path | None,
    mapping_path: Path | None,
    root_deck: str,
    source_book: str,
    out_apkg: Path,
    preset: str = "interactive-v6",
    page_offset: int = 0,
    strip_watermarks: bool = False,
    strict_media: bool = True,
    report_out: Path | None = None,
) -> dict[str, Any]:
    html_dir = html_dir.resolve()
    if not html_dir.exists():
        raise FileNotFoundError(f"HTML directory not found: {html_dir}")

    normalized_mapping: dict[str, dict[str, Any]] = {}
    if mapping_path is not None:
        raw_map = json.loads(mapping_path.resolve().read_text(encoding="utf-8"))
        first_val = next(iter(raw_map.values()), {})
        if isinstance(first_val, dict) and "deck_path" in first_val:
            normalized_mapping = raw_map
        else:
            normalized_mapping, _ = normalize_chapter_mapping(raw_map, root_deck=root_deck, page_offset=page_offset)

    cloze_mode = "native" if preset == "native-cloze" else "interactive"
    model = build_model(preset, source_book)

    html_files = sorted(
        [path for path in html_dir.iterdir() if path.is_file() and path.suffix.lower() in (".html", ".htm")],
        key=lambda path: (infer_page_num(path.name) or 0, path.name),
    )
    if not html_files:
        raise RuntimeError(f"No HTML files found in {html_dir}")

    decks_by_name: dict[str, genanki.Deck] = {}
    media_paths: dict[str, Path] = {}
    missing_media: list[dict[str, Any]] = []
    total_clozes = 0
    note_count = 0

    for html_file in html_files:
        pdf_page = infer_page_num(html_file.name)
        map_info = normalized_mapping.get(str(pdf_page), {}) if pdf_page is not None else {}
        book_page = map_info.get("book_page")
        if book_page is None and pdf_page is not None:
            book_page = pdf_page + page_offset
        page_label = str(book_page) if book_page is not None else html_file.stem

        deck_name = map_info.get("deck_path") or root_deck
        chapter_path = ""
        if map_info.get("part_label") or map_info.get("chapter_label"):
            chapter_path = " / ".join(part for part in (map_info.get("part_label", ""), map_info.get("chapter_label", "")) if part)
        elif map_info.get("part") or map_info.get("chapter"):
            chapter_path = " / ".join(part for part in (map_info.get("part", ""), map_info.get("chapter", "")) if part)

        raw_html = html_file.read_text(encoding="utf-8")
        norm = normalize_page_html(
            raw_html,
            pdf_page=pdf_page,
            book_page=book_page,
            cloze_mode=cloze_mode,
            wrap_card_div=(preset != "atomic-qa"),
            wrap_tables=True,
            strip_watermarks=strip_watermarks,
        )
        total_clozes += int(norm["cloze_count"])

        for media_name in norm["media_refs"]:
            candidate = (media_dir / media_name) if media_dir is not None else None
            fallback = html_dir / media_name
            resolved = None
            if candidate is not None and candidate.exists():
                resolved = candidate.resolve()
            elif fallback.exists():
                resolved = fallback.resolve()
            if resolved is not None:
                media_paths[media_name] = resolved
            else:
                missing_media.append({"file": html_file.name, "pdf_page": pdf_page, "media": media_name})

        if deck_name not in decks_by_name:
            decks_by_name[deck_name] = genanki.Deck(stable_int_id(f"deck::{deck_name}"), deck_name)

        guid = stable_guid(f"{source_book}::{preset}::{pdf_page or html_file.stem}")
        if preset == "interactive-v6":
            fields = [norm["html"], page_label, chapter_path or deck_name, source_book]
        elif preset == "interactive-v5":
            fields = [norm["html"], page_label]
        elif preset == "ref-values-v7":
            fields = [norm["html"], chapter_path or deck_name, source_book]
        elif preset == "native-cloze":
            fields = [norm["html"], "", chapter_path or deck_name, page_label, source_book]
        else:
            fields = [chapter_path or f"Page {page_label}", norm["html"], "", chapter_path or deck_name, page_label, source_book]

        note = genanki.Note(model=model, fields=fields, guid=guid)
        decks_by_name[deck_name].add_note(note)
        note_count += 1

    if strict_media and missing_media:
        raise FileNotFoundError(f"Missing {len(missing_media)} referenced media file(s): {missing_media[:10]}")

    out_apkg = out_apkg.resolve()
    out_apkg.parent.mkdir(parents=True, exist_ok=True)
    package = genanki.Package(list(decks_by_name.values()))
    package.media_files = [str(path) for path in sorted(media_paths.values())]
    package.write_to_file(str(out_apkg))

    summary = {
        "mode": "pages",
        "preset": preset,
        "source_book": source_book,
        "root_deck": root_deck,
        "out_apkg": str(out_apkg),
        "apkg_bytes": out_apkg.stat().st_size,
        "deck_count": len(decks_by_name),
        "note_count": note_count,
        "total_clozes": total_clozes,
        "media_count": len(media_paths),
        "missing_media_count": len(missing_media),
        "missing_media": missing_media,
    }
    if report_out is not None:
        report_out.parent.mkdir(parents=True, exist_ok=True)
        report_out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def build_apkg_from_cards_json(
    *,
    cards_json: Path,
    media_dir: Path | None,
    root_deck: str,
    source_book: str,
    out_apkg: Path,
    preset: str = "atomic-qa",
    strip_watermarks: bool = False,
    strict_media: bool = True,
    report_out: Path | None = None,
) -> dict[str, Any]:
    cards_json = cards_json.resolve()
    payload = json.loads(cards_json.read_text(encoding="utf-8"))
    cards = payload.get("cards", payload) if isinstance(payload, dict) else payload
    if not cards:
        raise RuntimeError(f"No cards found in {cards_json}")

    cloze_mode = "native" if preset == "native-cloze" else "interactive"
    model = build_model(preset, source_book)
    decks_by_name: dict[str, genanki.Deck] = {}
    media_paths: dict[str, Path] = {}
    missing_media: list[dict[str, Any]] = []
    total_clozes = 0

    for idx, card in enumerate(cards):
        deck_name = str(card.get("deck_path") or root_deck)
        chapter_path = str(card.get("chapter_path") or deck_name)
        topic_title = str(card.get("topic_title") or card.get("TopicTitle") or f"知识点 {idx + 1}")
        page_label = str(card.get("book_page") or card.get("page_number") or card.get("pdf_page") or "")
        q_raw = str(card.get("question_html") or card.get("QuestionHTML") or card.get("content_html") or "")
        a_raw = str(card.get("answer_html") or card.get("AnswerHTML") or "")

        q_norm = normalize_page_html(q_raw, cloze_mode=cloze_mode, wrap_card_div=(preset != "atomic-qa"), wrap_tables=True, strip_watermarks=strip_watermarks)
        a_norm = normalize_page_html(a_raw, cloze_mode=cloze_mode, wrap_card_div=False, wrap_tables=True, strip_watermarks=strip_watermarks)
        total_clozes += int(q_norm["cloze_count"]) + int(a_norm["cloze_count"])

        for media_name in [*q_norm["media_refs"], *a_norm["media_refs"]]:
            candidate = (media_dir / media_name) if media_dir is not None else None
            if candidate is not None and candidate.exists():
                media_paths[media_name] = candidate.resolve()
            else:
                missing_media.append({"card_index": idx, "topic": topic_title, "media": media_name})

        if deck_name not in decks_by_name:
            decks_by_name[deck_name] = genanki.Deck(stable_int_id(f"deck::{deck_name}"), deck_name)

        guid = stable_guid(f"{source_book}::{preset}::{card.get('card_id') or idx}::{topic_title}")
        if preset == "atomic-qa":
            fields = [topic_title, q_norm["html"], a_norm["html"], chapter_path, page_label, source_book]
        elif preset == "interactive-v6":
            combined = f"<h2>{topic_title}</h2>\n{q_norm['html']}" + (f"\n<hr>\n{a_norm['html']}" if a_norm["html"] else "")
            fields = [combined, page_label, chapter_path, source_book]
        elif preset == "ref-values-v7":
            combined = f"<h2>{topic_title}</h2>\n{q_norm['html']}" + (f"\n<hr>\n{a_norm['html']}" if a_norm["html"] else "")
            fields = [combined, chapter_path or topic_title, source_book]
        elif preset == "interactive-v5":
            combined = f"<h2>{topic_title}</h2>\n{q_norm['html']}" + (f"\n<hr>\n{a_norm['html']}" if a_norm["html"] else "")
            fields = [combined, page_label]
        else:
            fields = [q_norm["html"], a_norm["html"], chapter_path, page_label, source_book]

        decks_by_name[deck_name].add_note(genanki.Note(model=model, fields=fields, guid=guid))

    if strict_media and missing_media:
        raise FileNotFoundError(f"Missing {len(missing_media)} referenced media file(s): {missing_media[:10]}")

    out_apkg = out_apkg.resolve()
    out_apkg.parent.mkdir(parents=True, exist_ok=True)
    package = genanki.Package(list(decks_by_name.values()))
    package.media_files = [str(path) for path in sorted(media_paths.values())]
    package.write_to_file(str(out_apkg))

    summary = {
        "mode": "atomic-cards",
        "preset": preset,
        "source_book": source_book,
        "root_deck": root_deck,
        "out_apkg": str(out_apkg),
        "apkg_bytes": out_apkg.stat().st_size,
        "deck_count": len(decks_by_name),
        "note_count": len(cards),
        "total_clozes": total_clozes,
        "media_count": len(media_paths),
        "missing_media_count": len(missing_media),
        "missing_media": missing_media,
    }
    if report_out is not None:
        report_out.parent.mkdir(parents=True, exist_ok=True)
        report_out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def main() -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html-dir", type=Path, default=None, help="Directory with normalized page_*.html files")
    parser.add_argument("--cards-json", type=Path, default=None, help="JSON file with atomic Q&A cards")
    parser.add_argument("--media-dir", type=Path, default=None, help="Media directory containing cropped PNG figures")
    parser.add_argument("--mapping", type=Path, default=None, help="Optional normalized chapter mapping JSON")
    parser.add_argument("--root-deck", required=True, help="Root Anki deck name")
    parser.add_argument("--source-book", default="", help="Display book title (defaults to --root-deck)")
    parser.add_argument("--out", type=Path, required=True, help="Output .apkg path")
    parser.add_argument("--preset", default="interactive-v6", choices=["interactive-v6", "interactive-v5", "atomic-qa", "native-cloze", "ref-values-v7"])
    parser.add_argument("--page-offset", type=int, default=0)
    parser.add_argument("--strip-watermarks", action="store_true")
    parser.add_argument("--allow-missing-media", action="store_true")
    parser.add_argument("--report-out", type=Path, default=None)
    args = parser.parse_args()

    source_book = args.source_book or args.root_deck
    if args.cards_json is not None:
        res = build_apkg_from_cards_json(
            cards_json=args.cards_json,
            media_dir=args.media_dir,
            root_deck=args.root_deck,
            source_book=source_book,
            out_apkg=args.out,
            preset=args.preset,
            strip_watermarks=args.strip_watermarks,
            strict_media=not args.allow_missing_media,
            report_out=args.report_out,
        )
    elif args.html_dir is not None:
        res = build_apkg_from_pages(
            html_dir=args.html_dir,
            media_dir=args.media_dir,
            mapping_path=args.mapping,
            root_deck=args.root_deck,
            source_book=source_book,
            out_apkg=args.out,
            preset=args.preset,
            page_offset=args.page_offset,
            strip_watermarks=args.strip_watermarks,
            strict_media=not args.allow_missing_media,
            report_out=args.report_out,
        )
    else:
        parser.error("Provide either --html-dir or --cards-json")

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
