#!/usr/bin/env python3
"""One-command non-destructive upgrade & auto-repair for legacy .apkg or Anki collection.anki2 decks."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from audit_apkg import audit_apkg
from build_apkg import build_apkg_from_pages
from common import configure_utf8_stdio
from inspect_deck import export_workspace_from_package, infer_root_deck, inspect_source
from normalize_chapters import normalize_chapter_mapping
from normalize_html import normalize_directory
from preview_cards import preview_apkg


def apply_chapter_fixes(mapping: dict[str, Any], fixes_path: Path) -> dict[str, Any]:
    fixes = json.loads(fixes_path.read_text(encoding="utf-8"))
    part_renames: dict[str, str] = fixes.get("part_renames", {})
    chapter_renames: dict[str, str] = fixes.get("chapter_renames", {})
    page_overrides: dict[str, dict[str, Any]] = fixes.get("page_overrides", {})

    updated: dict[str, Any] = {}
    for page_key, info in mapping.items():
        entry = dict(info)
        if entry.get("part") in part_renames:
            entry["part"] = part_renames[entry["part"]]
        if entry.get("chapter") in chapter_renames:
            entry["chapter"] = chapter_renames[entry["chapter"]]
        if page_key in page_overrides:
            entry.update(page_overrides[page_key])
        updated[page_key] = entry
    return updated


def _summarize_audit_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    summarized: list[dict[str, Any]] = []
    for entry in entries:
        item = {key: entry[key] for key in ("code", "count") if key in entry}
        if "samples" in entry:
            item["samples"] = entry["samples"]
        summarized.append(item)
    return summarized


def upgrade_legacy_deck(
    *,
    apkg_path: Path | None = None,
    collection_path: Path | None = None,
    media_dir: Path | None = None,
    deck_prefix: str = "",
    out_apkg: Path,
    work_dir: Path | None = None,
    root_deck: str = "",
    source_book: str = "",
    preset: str = "interactive-v6",
    strip_watermarks: bool = False,
    chapter_fixes_path: Path | None = None,
    strict_media: bool = True,
    run_preview: bool = False,
    report_out: Path | None = None,
) -> dict[str, Any]:
    before_audit: dict[str, Any] | None = None
    if apkg_path is not None:
        before_audit = audit_apkg(apkg_path, deck_prefix=deck_prefix)

    summary, pkg = inspect_source(
        apkg_path=apkg_path,
        collection_path=collection_path,
        media_dir=media_dir,
        deck_prefix=deck_prefix,
    )

    inferred_root = root_deck or deck_prefix or infer_root_deck(pkg, fallback="Upgraded Deck")
    display_book = source_book or inferred_root

    temp_holder: tempfile.TemporaryDirectory[str] | None = None
    if work_dir is None:
        temp_holder = tempfile.TemporaryDirectory(prefix="pap_upgrade_")
        active_work = Path(temp_holder.name)
    else:
        active_work = work_dir.resolve()

    try:
        export_res = export_workspace_from_package(
            pkg,
            export_dir=active_work,
            apkg_path=apkg_path,
            deck_prefix=deck_prefix,
        )
        html_dir = active_work / "pages_html"
        exported_media = active_work / "media"
        mapping_path = active_work / "manifests" / "page_chapter_mapping.json"

        html_res = normalize_directory(
            html_dir,
            html_dir,
            cloze_mode="native" if preset == "native-cloze" else "interactive",
            page_offset=0,
            media_dir=exported_media,
            strip_watermarks=strip_watermarks,
            manifest_out=active_work / "manifests" / "html_manifest.json",
        )

        raw_mapping = json.loads(mapping_path.read_text(encoding="utf-8"))
        if chapter_fixes_path is not None:
            raw_mapping = apply_chapter_fixes(raw_mapping, chapter_fixes_path)
        norm_mapping, chapter_report = normalize_chapter_mapping(
            raw_mapping,
            root_deck=inferred_root,
            page_offset=0,
        )
        mapping_path.write_text(json.dumps(norm_mapping, ensure_ascii=False, indent=2), encoding="utf-8")

        build_res = build_apkg_from_pages(
            html_dir=html_dir,
            media_dir=exported_media,
            mapping_path=mapping_path,
            root_deck=inferred_root,
            source_book=display_book,
            out_apkg=out_apkg,
            preset=preset,
            page_offset=0,
            strict_media=strict_media,
            report_out=active_work / "manifests" / "build_report.json",
        )

        after_audit = audit_apkg(out_apkg)
        preview_res: dict[str, Any] | None = None
        if run_preview:
            preview_res = preview_apkg(
                out_apkg,
                active_work / "_qa_renders",
                limit=3,
                report_out=active_work / "manifests" / "preview_report.json",
            )

        result = {
            "source": summary["source"],
            "out_apkg": str(out_apkg.resolve()),
            "preset": preset,
            "workspace": str(active_work) if work_dir is not None else "(temporary)",
            "export": export_res,
            "html_normalization": {
                "page_count": html_res["page_count"],
                "total_clozes": html_res["total_clozes"],
                "missing_media_count": html_res["missing_media_count"],
                "stripped_watermarks": html_res["stripped_watermarks"],
            },
            "chapter_report": chapter_report,
            "build": build_res,
            "before_audit": (
                {
                    "error_count": before_audit["error_count"],
                    "warning_count": before_audit["warning_count"],
                    "errors": _summarize_audit_entries(before_audit["errors"]),
                }
                if before_audit is not None
                else None
            ),
            "after_audit": {
                "passed": after_audit["passed"],
                "error_count": after_audit["error_count"],
                "warning_count": after_audit["warning_count"],
                "errors": after_audit["errors"],
                "warnings": _summarize_audit_entries(after_audit["warnings"]),
            },
            "preview": (
                {
                    "passed": preview_res["passed"],
                    "sampled_count": preview_res["sampled_count"],
                    "console_errors": preview_res["console_errors"],
                    "broken_images": preview_res["broken_images"],
                    "interactive_failures": preview_res["interactive_failures"],
                }
                if preview_res is not None
                else None
            ),
        }
        if report_out is not None:
            report_out.parent.mkdir(parents=True, exist_ok=True)
            report_out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return result
    finally:
        if temp_holder is not None:
            temp_holder.cleanup()


def main() -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apkg", type=Path, default=None, help="Legacy .apkg input path")
    parser.add_argument("--collection", type=Path, default=None, help="Local Anki collection.anki2 path")
    parser.add_argument("--media-dir", type=Path, default=None, help="Optional collection.media directory")
    parser.add_argument("--deck-prefix", default="", help="Deck prefix filter for --collection")
    parser.add_argument("--out", type=Path, required=True, help="Output upgraded .apkg path")
    parser.add_argument("--work-dir", type=Path, default=None, help="Optional persistent workspace directory")
    parser.add_argument("--root-deck", default="", help="Override root Anki deck name")
    parser.add_argument("--source-book", default="", help="Override display source book title")
    parser.add_argument(
        "--preset",
        default="interactive-v6",
        choices=["interactive-v6", "interactive-v5", "atomic-qa", "native-cloze", "ref-values-v7"],
    )
    parser.add_argument("--strip-watermarks", action="store_true", help="Remove scan watermark lines/headers")
    parser.add_argument("--chapter-fixes", type=Path, default=None, help="Optional JSON with part_renames/chapter_renames/page_overrides")
    parser.add_argument("--allow-missing-media", action="store_true")
    parser.add_argument("--preview", action="store_true", help="Also run headless Chromium visual QA")
    parser.add_argument("--report-out", type=Path, default=None)
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if post-upgrade audit fails")
    args = parser.parse_args()

    if args.apkg is None and args.collection is None:
        parser.error("Provide either --apkg or --collection")

    res = upgrade_legacy_deck(
        apkg_path=args.apkg,
        collection_path=args.collection,
        media_dir=args.media_dir,
        deck_prefix=args.deck_prefix,
        out_apkg=args.out,
        work_dir=args.work_dir,
        root_deck=args.root_deck,
        source_book=args.source_book,
        preset=args.preset,
        strip_watermarks=args.strip_watermarks,
        chapter_fixes_path=args.chapter_fixes,
        strict_media=not args.allow_missing_media,
        run_preview=args.preview,
        report_out=args.report_out,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if args.strict and not res["after_audit"]["passed"]:
        return 1
    if args.strict and res["preview"] is not None and not res["preview"]["passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
