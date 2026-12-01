#!/usr/bin/env python3
"""Initialize a clean pdf-anki-pipeline project workspace with manifests and resume checkpoints."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from common import configure_utf8_stdio


def init_workspace(
    root: Path,
    *,
    book_name: str,
    deck_name: str,
    pdf_path: str = "",
    page_offset: int = 0,
    preset: str = "interactive-v6",
) -> dict[str, object]:
    root = root.resolve()
    subdirs = ["pages_png", "pages_html", "media", "manifests", "dist", "_qa_renders"]
    for sub in subdirs:
        (root / sub).mkdir(parents=True, exist_ok=True)

    now_iso = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    meta_path = root / "manifests" / "book_meta.json"
    meta = {
        "book_name": book_name,
        "deck_name": deck_name or book_name,
        "pdf_path": pdf_path,
        "page_offset": page_offset,
        "preset": preset,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    if meta_path.exists():
        existing = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["created_at"] = existing.get("created_at", now_iso)
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    progress_path = root / "manifests" / "progress.json"
    if not progress_path.exists():
        progress = {
            "book_name": book_name,
            "stages": {
                "render_pages": "pending",
                "vision_transcribe": "pending",
                "crop_figures": "pending",
                "normalize_html": "pending",
                "normalize_chapters": "pending",
                "build_apkg": "pending",
                "audit_apkg": "pending",
                "preview_cards": "pending",
            },
            "completed_pages": [],
            "failed_pages": [],
            "updated_at": now_iso,
        }
        progress_path.write_text(json.dumps(progress, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "workspace": str(root),
        "subdirs": subdirs,
        "book_meta": str(meta_path),
        "progress": str(progress_path),
    }


def main() -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Target project workspace directory")
    parser.add_argument("--book-name", required=True, help="Book or document title")
    parser.add_argument("--deck-name", default="", help="Root Anki deck name (defaults to --book-name)")
    parser.add_argument("--pdf", default="", help="Optional source PDF path")
    parser.add_argument("--page-offset", type=int, default=0, help="book_page = pdf_page_num + page_offset")
    parser.add_argument("--preset", default="interactive-v6", choices=["interactive-v6", "interactive-v5", "atomic-qa", "native-cloze", "ref-values-v7"])
    args = parser.parse_args()
    result = init_workspace(
        args.root,
        book_name=args.book_name,
        deck_name=args.deck_name,
        pdf_path=args.pdf,
        page_offset=args.page_offset,
        preset=args.preset,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
