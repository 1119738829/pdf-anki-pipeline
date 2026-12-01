#!/usr/bin/env python3
"""Run strict quality-gate checks on an Anki .apkg package."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from anki_io import read_apkg_package
from common import ALLOWED_HTML_TAGS, CLOZE_PATTERN, HTML_TAG_PATTERN, IMG_SRC_PATTERN, configure_utf8_stdio
from normalize_chapters import CHAPTER_NUMBER_PATTERN, parse_chinese_or_arabic

AUDIT_KNOWN_HTML_TAGS = ALLOWED_HTML_TAGS | {
    "font", "center", "nobr", "strike", "tt", "big",
    "html", "head", "body", "style", "meta", "title", "link", "script",
}
DOCTYPE_DECL_PATTERN = re.compile(r"<!DOCTYPE\b[^>]*>", re.IGNORECASE)
DOCTYPE_OR_WRAPPER_PATTERN = re.compile(r"<!DOCTYPE|<html\b|<head\b|<body\b|<style\b", re.IGNORECASE)
INTERACTIVE_CLOZE_PATTERN = re.compile(r'class=["\'][^"\']*interactive-cloze[^"\']*["\']', re.IGNORECASE)
ZERO_PAD_PREFIX_PATTERN = re.compile(r"^\d{2,}\s+")


def find_unescaped_angle_brackets(raw_html: str) -> list[str]:
    snippets: list[str] = []
    cursor = 0
    length = len(raw_html)
    while cursor < length:
        if raw_html[cursor] == "<":
            if raw_html.startswith("<!--", cursor):
                end_comment = raw_html.find("-->", cursor + 4)
                if end_comment == -1:
                    snippets.append(raw_html[cursor : cursor + 30])
                    break
                cursor = end_comment + 3
                continue
            doctype_match = DOCTYPE_DECL_PATTERN.match(raw_html, cursor)
            if doctype_match:
                cursor = doctype_match.end()
                continue
            tag_match = HTML_TAG_PATTERN.match(raw_html, cursor)
            if tag_match:
                if tag_match.group(2).lower() in AUDIT_KNOWN_HTML_TAGS:
                    cursor = tag_match.end()
                    continue
            snippets.append(raw_html[max(0, cursor - 10) : min(length, cursor + 24)])
        cursor += 1
    return snippets


def audit_apkg(apkg_path: Path, *, deck_prefix: str = "") -> dict[str, Any]:
    pkg = read_apkg_package(apkg_path, deck_prefix=deck_prefix)
    notes = pkg["notes"]
    cards = pkg["cards"]
    decks = pkg["decks"]
    models = pkg["models"]
    media_files: set[str] = pkg["media_files"]

    note_deck_map: dict[int, str] = {}
    for card in cards:
        note_deck_map.setdefault(card["nid"], card["deck_name"])

    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    if len(notes) == 0:
        errors.append({"code": "empty_deck", "message": "Package contains 0 notes."})

    if pkg["missing_zip_media"]:
        errors.append(
            {
                "code": "missing_zip_media",
                "count": len(pkg["missing_zip_media"]),
                "samples": pkg["missing_zip_media"][:20],
            }
        )

    missing_media_refs: list[dict[str, Any]] = []
    non_flat_media_refs: list[dict[str, Any]] = []
    doctype_notes: list[dict[str, Any]] = []
    uncompiled_cloze_notes: list[dict[str, Any]] = []
    unescaped_angle_notes: list[dict[str, Any]] = []
    zero_cloze_notes: list[dict[str, Any]] = []
    seen_page_numbers: dict[str, list[int]] = {}
    referenced_media: set[str] = set()
    total_interactive_clozes = 0
    total_native_clozes = 0

    for note in notes:
        nid = note["nid"]
        model_info = models.get(note["mid"], {})
        is_native_cloze = int(model_info.get("type", 0)) == 1
        fields = note["fields"]
        page_num = fields.get("PageNumber", "").strip()
        if page_num:
            seen_page_numbers.setdefault(page_num, []).append(nid)

        joined_html = "\n".join(str(val) for val in note["raw_fields"])
        if DOCTYPE_OR_WRAPPER_PATTERN.search(joined_html):
            doctype_notes.append({"nid": nid, "page": page_num, "deck": note_deck_map.get(nid, "")})

        native_matches = CLOZE_PATTERN.findall(joined_html)
        interactive_matches = INTERACTIVE_CLOZE_PATTERN.findall(joined_html)
        total_native_clozes += len(native_matches)
        total_interactive_clozes += len(interactive_matches)

        if not is_native_cloze and native_matches:
            uncompiled_cloze_notes.append({"nid": nid, "page": page_num, "count": len(native_matches)})
        if (is_native_cloze and len(native_matches) == 0) or (not is_native_cloze and len(interactive_matches) == 0):
            zero_cloze_notes.append({"nid": nid, "page": page_num, "deck": note_deck_map.get(nid, "")})

        for field_name, field_val in fields.items():
            if field_name in ("PageNumber", "ChapterPath", "ChapterName", "SourceBook", "TopicTitle"):
                continue
            bad_angles = find_unescaped_angle_brackets(field_val)
            if bad_angles:
                unescaped_angle_notes.append(
                    {"nid": nid, "page": page_num, "field": field_name, "samples": bad_angles[:3]}
                )

        for img_match in IMG_SRC_PATTERN.finditer(joined_html):
            src_val = img_match.group(3).strip()
            if src_val.lower().startswith(("http://", "https://", "data:")):
                continue
            referenced_media.add(src_val)
            if "/" in src_val or "\\" in src_val:
                non_flat_media_refs.append({"nid": nid, "page": page_num, "src": src_val})
            if src_val not in media_files:
                missing_media_refs.append({"nid": nid, "page": page_num, "src": src_val})

    if missing_media_refs:
        errors.append(
            {
                "code": "missing_referenced_media",
                "count": len(missing_media_refs),
                "samples": missing_media_refs[:20],
            }
        )
    if non_flat_media_refs:
        errors.append(
            {
                "code": "non_flattened_media_path",
                "count": len(non_flat_media_refs),
                "samples": non_flat_media_refs[:20],
            }
        )
    if doctype_notes:
        errors.append(
            {
                "code": "full_document_wrapper_in_field",
                "count": len(doctype_notes),
                "samples": doctype_notes[:20],
            }
        )
    if uncompiled_cloze_notes:
        errors.append(
            {
                "code": "uncompiled_cloze_syntax",
                "count": len(uncompiled_cloze_notes),
                "samples": uncompiled_cloze_notes[:20],
            }
        )
    if unescaped_angle_notes:
        errors.append(
            {
                "code": "unescaped_angle_bracket",
                "count": len(unescaped_angle_notes),
                "samples": unescaped_angle_notes[:20],
            }
        )

    duplicate_pages = {page: nids for page, nids in seen_page_numbers.items() if len(nids) > 1}
    if duplicate_pages and len(duplicate_pages) < max(2, len(notes) // 3):
        warnings.append(
            {
                "code": "duplicate_page_numbers",
                "count": len(duplicate_pages),
                "samples": dict(list(duplicate_pages.items())[:20]),
            }
        )

    if zero_cloze_notes:
        warnings.append(
            {
                "code": "zero_cloze_notes",
                "count": len(zero_cloze_notes),
                "samples": zero_cloze_notes[:20],
            }
        )

    orphan_media = sorted(media_files - referenced_media)
    if orphan_media:
        warnings.append(
            {
                "code": "orphan_media_files",
                "count": len(orphan_media),
                "samples": orphan_media[:20],
            }
        )

    unpadded_decks: list[str] = []
    chapters_by_part: dict[str, list[str]] = {}
    for deck_name in sorted(decks.values()):
        segments = deck_name.split("::")
        if len(segments) >= 2:
            for seg in segments[1:]:
                if not ZERO_PAD_PREFIX_PATTERN.match(seg):
                    unpadded_decks.append(deck_name)
                    break
        if len(segments) >= 3:
            part_seg = segments[1]
            chap_seg = segments[2]
            chapters_by_part.setdefault(part_seg, []).append(chap_seg)

    if unpadded_decks:
        warnings.append(
            {
                "code": "unpadded_subdeck_names",
                "count": len(unpadded_decks),
                "samples": unpadded_decks[:20],
            }
        )

    chapter_anomalies: list[dict[str, Any]] = []
    for part_seg, chap_list in sorted(chapters_by_part.items()):
        prev_num = 0
        for chap_seg in sorted(chap_list):
            match = CHAPTER_NUMBER_PATTERN.search(chap_seg)
            if match:
                parsed_num = parse_chinese_or_arabic(match.group(1))
                if parsed_num is not None:
                    if parsed_num < prev_num:
                        chapter_anomalies.append(
                            {
                                "part": part_seg,
                                "chapter": chap_seg,
                                "declared_number": parsed_num,
                                "previous_number": prev_num,
                            }
                        )
                    prev_num = parsed_num
    if chapter_anomalies:
        warnings.append(
            {
                "code": "chapter_order_anomalies",
                "count": len(chapter_anomalies),
                "samples": chapter_anomalies[:20],
            }
        )

    return {
        "apkg": str(apkg_path.resolve()),
        "db_entry": pkg["db_entry"],
        "deck_count": len(decks),
        "model_names": [info.get("name", "") for info in models.values()],
        "note_count": len(notes),
        "card_count": len(cards),
        "media_count": len(media_files),
        "referenced_media_count": len(referenced_media),
        "total_interactive_clozes": total_interactive_clozes,
        "total_native_clozes": total_native_clozes,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "passed": len(errors) == 0,
    }


def main() -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apkg", type=Path, required=True, help="Path to .apkg file to audit")
    parser.add_argument("--deck-prefix", default="", help="Optional deck prefix filter")
    parser.add_argument("--report-out", type=Path, default=None, help="Optional JSON report path")
    parser.add_argument("--strict", action="store_true", help="Exit 1 if any error is found")
    parser.add_argument("--fail-on-warnings", action="store_true", help="Also exit 1 if warnings exist")
    args = parser.parse_args()

    report = audit_apkg(args.apkg, deck_prefix=args.deck_prefix)
    if args.report_out is not None:
        args.report_out.parent.mkdir(parents=True, exist_ok=True)
        args.report_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.strict and report["error_count"] > 0:
        return 1
    if args.fail_on_warnings and report["warning_count"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
