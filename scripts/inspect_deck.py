#!/usr/bin/env python3
"""Read-only inspector for .apkg or Anki collection.anki2, with optional workspace export for legacy deck upgrades."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path
from typing import Any

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from anki_io import read_apkg_package, read_sqlite_collection
from common import IMG_SRC_PATTERN, configure_utf8_stdio
from init_workspace import init_workspace

DOCTYPE_PATTERN = re.compile(r"<!DOCTYPE|<html\b|<body\b", re.IGNORECASE)
INTERACTIVE_CLOZE_PATTERN = re.compile(r'class=["\'][^"\']*interactive-cloze[^"\']*["\']', re.IGNORECASE)
NUMERIC_PREFIX_PATTERN = re.compile(r"^\d{1,3}\s+")


def inspect_source(
    *,
    apkg_path: Path | None = None,
    collection_path: Path | None = None,
    media_dir: Path | None = None,
    deck_prefix: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    if apkg_path is not None:
        pkg = read_apkg_package(apkg_path, deck_prefix=deck_prefix)
        available_media = set(pkg["media_files"])
    elif collection_path is not None:
        pkg = read_sqlite_collection(collection_path, deck_prefix=deck_prefix)
        if media_dir is None:
            candidate = collection_path.resolve().parent / "collection.media"
            if candidate.exists():
                media_dir = candidate
        available_media = {entry.name for entry in media_dir.iterdir() if entry.is_file()} if media_dir and media_dir.exists() else set()
    else:
        raise ValueError("Provide either apkg_path or collection_path")

    notes = pkg["notes"]
    cards = pkg["cards"]
    decks = pkg["decks"]
    models = pkg["models"]

    queue_counts = {"new": 0, "learning": 0, "review": 0, "suspended_or_buried": 0}
    deck_card_counts: dict[str, int] = {}
    note_deck_map: dict[int, str] = {}
    for card in cards:
        queue = card["queue"]
        if queue == 0:
            queue_counts["new"] += 1
        elif queue in (1, 3):
            queue_counts["learning"] += 1
        elif queue == 2:
            queue_counts["review"] += 1
        else:
            queue_counts["suspended_or_buried"] += 1
        dname = card["deck_name"]
        deck_card_counts[dname] = deck_card_counts.get(dname, 0) + 1
        note_deck_map.setdefault(card["nid"], dname)

    doctype_count = 0
    with_cloze = 0
    without_cloze = 0
    referenced_imgs: set[str] = set()
    missing_imgs: list[dict[str, Any]] = []
    page_numbers: list[int] = []

    for note in notes:
        joined = "\n".join(note["raw_fields"])
        if DOCTYPE_PATTERN.search(joined):
            doctype_count += 1
        if INTERACTIVE_CLOZE_PATTERN.search(joined) or "{{" in joined:
            with_cloze += 1
        else:
            without_cloze += 1
        page_str = note["fields"].get("PageNumber", "").strip()
        if page_str.isdigit():
            page_numbers.append(int(page_str))
        for img_match in IMG_SRC_PATTERN.finditer(joined):
            src_val = img_match.group(3).strip()
            if src_val.lower().startswith(("http://", "https://", "data:")):
                continue
            referenced_imgs.add(src_val)
            if available_media and src_val not in available_media:
                missing_imgs.append({"nid": note["nid"], "page": page_str, "src": src_val})

    summary = {
        "source": pkg["source"],
        "deck_prefix": deck_prefix,
        "deck_count": len(decks),
        "note_count": len(notes),
        "card_count": len(cards),
        "queue_counts": queue_counts,
        "models": [{"id": model_id, "name": info.get("name"), "fields": info.get("fields")} for model_id, info in models.items()],
        "doctype_wrapped_notes": doctype_count,
        "notes_with_cloze": with_cloze,
        "notes_without_cloze": without_cloze,
        "page_range": [min(page_numbers), max(page_numbers)] if page_numbers else [],
        "referenced_images_count": len(referenced_imgs),
        "missing_images_count": len(missing_imgs),
        "missing_images": missing_imgs[:25],
        "top_decks": sorted(deck_card_counts.items(), key=lambda pair: pair[0])[:25],
    }
    pkg["note_deck_map"] = note_deck_map
    pkg["media_dir"] = media_dir
    return summary, pkg


def infer_root_deck(pkg: dict[str, Any], fallback: str = "Imported Deck") -> str:
    counts: dict[str, int] = {}
    for card in pkg.get("cards", []):
        root_seg = str(card.get("deck_name", "")).split("::")[0].strip()
        if root_seg and root_seg.lower() != "default":
            counts[root_seg] = counts.get(root_seg, 0) + 1
    if counts:
        return max(counts.items(), key=lambda pair: pair[1])[0]
    for deck_name in sorted(pkg.get("decks", {}).values()):
        root_seg = str(deck_name).split("::")[0].strip()
        if root_seg and root_seg.lower() != "default":
            return root_seg
    return fallback


def export_workspace_from_package(
    pkg: dict[str, Any],
    *,
    export_dir: Path,
    apkg_path: Path | None = None,
    deck_prefix: str = "",
) -> dict[str, Any]:
    export_dir = export_dir.resolve()
    root_deck = deck_prefix or infer_root_deck(pkg, fallback="Imported Deck")

    init_workspace(export_dir, book_name=root_deck, deck_name=root_deck, preset="interactive-v6")
    html_dir = export_dir / "pages_html"
    media_out = export_dir / "media"
    mapping: dict[str, dict[str, Any]] = {}
    note_deck_map = pkg["note_deck_map"]

    for idx, note in enumerate(pkg["notes"], start=1):
        fields = note["fields"]
        content = fields.get("Content") or fields.get("QuestionHTML") or fields.get("Text") or (note["raw_fields"][0] if note["raw_fields"] else "")
        page_str = fields.get("PageNumber", "").strip()
        page_num = int(page_str) if page_str.isdigit() else idx
        (html_dir / f"page_{page_num:04d}.html").write_text(content, encoding="utf-8")

        deck_name = note_deck_map.get(note["nid"], root_deck)
        segments = deck_name.split("::")
        part_raw = segments[1] if len(segments) >= 2 else "第一部分"
        chap_raw = segments[2] if len(segments) >= 3 else (segments[1] if len(segments) >= 2 else "未分章")
        part_clean = NUMERIC_PREFIX_PATTERN.sub("", part_raw, count=1).strip()
        chap_clean = NUMERIC_PREFIX_PATTERN.sub("", chap_raw, count=1).strip()
        mapping[str(page_num)] = {"part": part_clean, "chapter": chap_clean, "book_page": page_num}

    mapping_path = export_dir / "manifests" / "page_chapter_mapping.json"
    mapping_path.write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")

    copied_media = 0
    if apkg_path is not None:
        with zipfile.ZipFile(apkg_path, "r") as zf:
            names = set(zf.namelist())
            for zip_key, filename in pkg.get("media_map", {}).items():
                if zip_key in names:
                    (media_out / filename).write_bytes(zf.read(zip_key))
                    copied_media += 1
    elif pkg.get("media_dir") is not None:
        src_media: Path = pkg["media_dir"]
        if src_media.exists():
            for note in pkg["notes"]:
                joined = "\n".join(note["raw_fields"])
                for img_match in IMG_SRC_PATTERN.finditer(joined):
                    src_val = img_match.group(3).strip()
                    flat_name = src_val.replace("\\", "/").split("/")[-1]
                    candidate = src_media / flat_name
                    if candidate.exists() and not (media_out / flat_name).exists():
                        shutil.copy2(candidate, media_out / flat_name)
                        copied_media += 1

    return {
        "exported_workspace": str(export_dir),
        "exported_html_pages": len(pkg["notes"]),
        "copied_media_files": copied_media,
        "mapping_file": str(mapping_path),
    }


def main() -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apkg", type=Path, default=None, help="Inspect an .apkg file")
    parser.add_argument("--collection", type=Path, default=None, help="Inspect an Anki collection.anki2 SQLite DB (read-only)")
    parser.add_argument("--media-dir", type=Path, default=None, help="Optional collection.media directory for --collection")
    parser.add_argument("--deck-prefix", default="", help="Filter decks by prefix (e.g., '核心考点攻略 上')")
    parser.add_argument("--export-workspace", type=Path, default=None, help="Export notes/media/mapping into a clean pipeline workspace")
    args = parser.parse_args()

    summary, pkg = inspect_source(
        apkg_path=args.apkg,
        collection_path=args.collection,
        media_dir=args.media_dir,
        deck_prefix=args.deck_prefix,
    )
    result: dict[str, Any] = {"inspection": summary}
    if args.export_workspace is not None:
        result["export"] = export_workspace_from_package(
            pkg,
            export_dir=args.export_workspace,
            apkg_path=args.apkg,
            deck_prefix=args.deck_prefix,
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
