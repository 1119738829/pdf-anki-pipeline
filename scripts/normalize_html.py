#!/usr/bin/env python3
"""Normalize transcribed page HTML fragments and atomic Q&A cards into Anki-safe HTML."""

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

from common import configure_utf8_stdio, normalize_page_html

PAGE_NUM_PATTERN = re.compile(r"(\d+)")


def infer_page_num(filename: str) -> int | None:
    stem = Path(filename).stem
    matches = PAGE_NUM_PATTERN.findall(stem)
    if not matches:
        return None
    return int(matches[-1])


def normalize_directory(
    input_dir: Path,
    out_dir: Path,
    *,
    cloze_mode: str = "interactive",
    page_offset: int = 0,
    media_dir: Path | None = None,
    wrap_card_div: bool = True,
    wrap_tables: bool = True,
    strip_watermarks: bool = False,
    manifest_out: Path | None = None,
) -> dict[str, Any]:
    input_dir = input_dir.resolve()
    out_dir = out_dir.resolve()
    if not input_dir.exists():
        raise FileNotFoundError(f"Input HTML directory not found: {input_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)

    media_lookup = set()
    if media_dir is not None and media_dir.exists():
        media_lookup = {entry.name for entry in media_dir.iterdir() if entry.is_file()}

    html_files = sorted(
        [path for path in input_dir.iterdir() if path.is_file() and path.suffix.lower() in (".html", ".htm")],
        key=lambda path: (infer_page_num(path.name) or 0, path.name),
    )

    records: list[dict[str, Any]] = []
    total_clozes = 0
    stripped_watermarks = 0
    zero_cloze_pages: list[int] = []
    missing_media_refs: list[dict[str, Any]] = []

    for html_file in html_files:
        raw_html = html_file.read_text(encoding="utf-8")
        pdf_page = infer_page_num(html_file.name)
        book_page = (pdf_page + page_offset) if pdf_page is not None else None
        result = normalize_page_html(
            raw_html,
            pdf_page=pdf_page,
            book_page=book_page,
            cloze_mode=cloze_mode,
            wrap_card_div=wrap_card_div,
            wrap_tables=wrap_tables,
            strip_watermarks=strip_watermarks,
        )
        target_file = out_dir / html_file.name
        target_file.write_text(result["html"], encoding="utf-8")

        missing_for_page: list[str] = []
        if media_dir is not None:
            for media_name in result["media_refs"]:
                if media_name not in media_lookup:
                    missing_for_page.append(media_name)
                    missing_media_refs.append({"file": html_file.name, "pdf_page": pdf_page, "media": media_name})

        cloze_count = int(result["cloze_count"])
        total_clozes += cloze_count
        stripped_watermarks += int(result.get("stripped_watermarks", 0))
        if cloze_count == 0 and pdf_page is not None:
            zero_cloze_pages.append(pdf_page)

        records.append(
            {
                "file": html_file.name,
                "pdf_page": pdf_page,
                "book_page": book_page,
                "cloze_count": cloze_count,
                "media_refs": result["media_refs"],
                "missing_media": missing_for_page,
            }
        )

    summary = {
        "input_dir": str(input_dir),
        "out_dir": str(out_dir),
        "cloze_mode": cloze_mode,
        "page_count": len(records),
        "total_clozes": total_clozes,
        "stripped_watermarks": stripped_watermarks,
        "zero_cloze_pages": zero_cloze_pages,
        "missing_media_count": len(missing_media_refs),
        "missing_media_refs": missing_media_refs,
        "pages": records,
    }
    if manifest_out is not None:
        manifest_out.parent.mkdir(parents=True, exist_ok=True)
        manifest_out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def normalize_cards_json(
    cards_json: Path,
    out_json: Path,
    *,
    cloze_mode: str = "interactive",
    media_dir: Path | None = None,
) -> dict[str, Any]:
    cards_json = cards_json.resolve()
    out_json = out_json.resolve()
    if not cards_json.exists():
        raise FileNotFoundError(f"Cards JSON not found: {cards_json}")

    media_lookup = set()
    if media_dir is not None and media_dir.exists():
        media_lookup = {entry.name for entry in media_dir.iterdir() if entry.is_file()}

    payload = json.loads(cards_json.read_text(encoding="utf-8"))
    cards_list = payload.get("cards", payload) if isinstance(payload, dict) else payload
    normalized_cards: list[dict[str, Any]] = []
    missing_media_refs: list[dict[str, Any]] = []
    total_clozes = 0

    for idx, card in enumerate(cards_list):
        item = dict(card)
        pdf_page = item.get("pdf_page")
        book_page = item.get("book_page") or item.get("page_number")
        q_raw = item.get("question_html") or item.get("QuestionHTML") or item.get("content_html") or ""
        a_raw = item.get("answer_html") or item.get("AnswerHTML") or ""
        q_res = normalize_page_html(
            q_raw,
            pdf_page=pdf_page,
            book_page=book_page,
            cloze_mode=cloze_mode,
            wrap_card_div=False,
            wrap_tables=True,
        )
        a_res = normalize_page_html(
            a_raw,
            pdf_page=pdf_page,
            book_page=book_page,
            cloze_mode=cloze_mode,
            wrap_card_div=False,
            wrap_tables=True,
        )
        item["question_html"] = q_res["html"]
        item["answer_html"] = a_res["html"]
        item["cloze_count"] = q_res["cloze_count"] + a_res["cloze_count"]
        refs = list(dict.fromkeys([*q_res["media_refs"], *a_res["media_refs"]]))
        item["media_refs"] = refs
        total_clozes += item["cloze_count"]
        if media_dir is not None:
            for media_name in refs:
                if media_name not in media_lookup:
                    missing_media_refs.append({"card_index": idx, "pdf_page": pdf_page, "media": media_name})
        normalized_cards.append(item)

    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(normalized_cards, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "input_json": str(cards_json),
        "out_json": str(out_json),
        "card_count": len(normalized_cards),
        "total_clozes": total_clozes,
        "missing_media_count": len(missing_media_refs),
        "missing_media_refs": missing_media_refs,
    }


def main() -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=None, help="Directory with page_*.html files")
    parser.add_argument("--out-dir", type=Path, default=None, help="Output directory (defaults to --input-dir when --in-place)")
    parser.add_argument("--in-place", action="store_true", help="Overwrite files in --input-dir")
    parser.add_argument("--cards-json", type=Path, default=None, help="Atomic cards JSON input")
    parser.add_argument("--out-json", type=Path, default=None, help="Atomic cards JSON output")
    parser.add_argument("--cloze-mode", default="interactive", choices=["interactive", "native", "plain"])
    parser.add_argument("--page-offset", type=int, default=0)
    parser.add_argument("--media-dir", type=Path, default=None)
    parser.add_argument("--no-wrap-card", action="store_true")
    parser.add_argument("--no-wrap-tables", action="store_true")
    parser.add_argument("--strip-watermarks", action="store_true")
    parser.add_argument("--manifest-out", type=Path, default=None)
    args = parser.parse_args()

    if args.cards_json is not None:
        target_json = args.out_json or args.cards_json
        res = normalize_cards_json(
            args.cards_json,
            target_json,
            cloze_mode=args.cloze_mode,
            media_dir=args.media_dir,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.input_dir is None:
        parser.error("Provide --input-dir or --cards-json")
    target_dir = args.input_dir if args.in_place and args.out_dir is None else (args.out_dir or args.input_dir)
    res = normalize_directory(
        args.input_dir,
        target_dir,
        cloze_mode=args.cloze_mode,
        page_offset=args.page_offset,
        media_dir=args.media_dir,
        wrap_card_div=not args.no_wrap_card,
        wrap_tables=not args.no_wrap_tables,
        strip_watermarks=args.strip_watermarks,
        manifest_out=args.manifest_out,
    )
    brief = {key: val for key, val in res.items() if key != "pages"}
    print(json.dumps(brief, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
