#!/usr/bin/env python3
"""Normalize page-to-chapter mappings, zero-pad Anki subdeck names, and detect chapter-order anomalies."""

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

from common import configure_utf8_stdio

LEADING_ORDER_PREFIX = re.compile(r"^\d{1,3}[\s._-]+")
CHAPTER_NUMBER_PATTERN = re.compile(r"第\s*([一二三四五六七八九十百零\d]+)\s*章")
CHINESE_NUMERALS = {"零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def parse_chinese_or_arabic(token: str) -> int | None:
    token = token.strip()
    if token.isdigit():
        return int(token)
    if token == "十":
        return 10
    if "十" in token:
        parts = token.split("十", 1)
        tens = CHINESE_NUMERALS.get(parts[0], 1) if parts[0] else 1
        ones = CHINESE_NUMERALS.get(parts[1], 0) if parts[1] else 0
        return tens * 10 + ones
    if len(token) == 1 and token in CHINESE_NUMERALS:
        return CHINESE_NUMERALS[token]
    return None


def strip_numeric_prefix(name: str) -> str:
    cleaned = " ".join(name.strip().split())
    while True:
        updated = LEADING_ORDER_PREFIX.sub("", cleaned, count=1).strip()
        if updated == cleaned or not updated:
            break
        if updated.startswith(("第", "Chapter", "Part", "Unit", "Section")) or not updated[0].isdigit():
            cleaned = updated
        else:
            break
    return cleaned


def mapping_from_toc(
    toc_path: Path,
    *,
    total_pages: int,
    start_page: int = 1,
    end_page: int | None = None,
) -> dict[str, dict[str, str]]:
    entries = json.loads(toc_path.read_text(encoding="utf-8"))
    last_page = end_page if end_page and end_page > 0 else total_pages
    sorted_entries = sorted(
        [item for item in entries if int(item.get("pdf_page", 0)) >= 1],
        key=lambda item: (int(item["pdf_page"]), int(item.get("level", 1))),
    )
    mapping: dict[str, dict[str, str]] = {}
    current_part = "第一部分"
    current_chapter = "未分章"
    entry_idx = 0
    for page_num in range(start_page, last_page + 1):
        while entry_idx < len(sorted_entries) and int(sorted_entries[entry_idx]["pdf_page"]) <= page_num:
            item = sorted_entries[entry_idx]
            level = int(item.get("level", 1))
            title = str(item.get("title", "")).strip() or "未命名"
            if level <= 1:
                current_part = title
                current_chapter = title
            else:
                current_chapter = title
            entry_idx += 1
        mapping[str(page_num)] = {"part": current_part, "chapter": current_chapter}
    return mapping


def normalize_chapter_mapping(
    raw_mapping: dict[str, Any],
    *,
    root_deck: str,
    page_offset: int = 0,
    strip_existing_prefixes: bool = True,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    ordered_keys = sorted(raw_mapping.keys(), key=lambda key: int(key))
    if not ordered_keys:
        raise ValueError("Chapter mapping is empty")

    cleaned_records: list[tuple[int, str, str, dict[str, Any]]] = []
    parts_order: list[str] = []
    chapters_order: dict[str, list[str]] = {}

    for key in ordered_keys:
        page_num = int(key)
        info = raw_mapping[key]
        raw_part = str(info.get("part") or "总览").strip()
        raw_chapter = str(info.get("chapter") or "未分章").strip()
        part_name = strip_numeric_prefix(raw_part) if strip_existing_prefixes else raw_part
        chapter_name = strip_numeric_prefix(raw_chapter) if strip_existing_prefixes else raw_chapter
        if part_name not in parts_order:
            parts_order.append(part_name)
            chapters_order[part_name] = []
        if chapter_name not in chapters_order[part_name]:
            chapters_order[part_name].append(chapter_name)
        cleaned_records.append((page_num, part_name, chapter_name, dict(info)))

    part_pad = max(2, len(str(len(parts_order))))
    max_chapters_in_part = max((len(ch_list) for ch_list in chapters_order.values()), default=1)
    chapter_pad = max(2, len(str(max_chapters_in_part)))

    normalized: dict[str, dict[str, Any]] = {}
    anomalies: list[dict[str, Any]] = []

    page_numbers = [rec[0] for rec in cleaned_records]
    missing_gaps: list[int] = []
    for idx in range(len(page_numbers) - 1):
        if page_numbers[idx + 1] - page_numbers[idx] > 1:
            missing_gaps.extend(range(page_numbers[idx] + 1, page_numbers[idx + 1]))
    if missing_gaps:
        anomalies.append(
            {
                "type": "page_gaps",
                "severity": "warning",
                "message": f"Detected {len(missing_gaps)} gap page(s) in chapter mapping",
                "pages": missing_gaps[:30],
            }
        )

    chapter_seen_runs: dict[tuple[str, str], list[int]] = {}
    for page_num, part_name, chapter_name, raw_info in cleaned_records:
        part_idx = parts_order.index(part_name) + 1
        chapter_idx = chapters_order[part_name].index(chapter_name) + 1
        part_label = f"{part_idx:0{part_pad}d} {part_name}"
        chapter_label = f"{chapter_idx:0{chapter_pad}d} {chapter_name}"
        deck_path = f"{root_deck}::{part_label}::{chapter_label}" if root_deck else f"{part_label}::{chapter_label}"
        book_page = raw_info.get("book_page")
        if book_page is None:
            book_page = page_num + page_offset
        normalized[str(page_num)] = {
            "pdf_page": page_num,
            "book_page": int(book_page),
            "part": part_name,
            "chapter": chapter_name,
            "part_idx": part_idx,
            "chapter_idx": chapter_idx,
            "part_label": part_label,
            "chapter_label": chapter_label,
            "deck_path": deck_path,
        }
        chapter_seen_runs.setdefault((part_name, chapter_name), []).append(page_num)

    for part_name in parts_order:
        prev_declared_num = 0
        for chapter_name in chapters_order[part_name]:
            match = CHAPTER_NUMBER_PATTERN.search(chapter_name)
            if match:
                parsed_num = parse_chinese_or_arabic(match.group(1))
                if parsed_num is not None:
                    if parsed_num < prev_declared_num:
                        anomalies.append(
                            {
                                "type": "non_monotonic_chapter_number",
                                "severity": "warning",
                                "part": part_name,
                                "chapter": chapter_name,
                                "declared_number": parsed_num,
                                "previous_number": prev_declared_num,
                                "pages": chapter_seen_runs[(part_name, chapter_name)],
                            }
                        )
                    prev_declared_num = parsed_num

    for (part_name, chapter_name), pages in chapter_seen_runs.items():
        for idx in range(len(pages) - 1):
            if pages[idx + 1] - pages[idx] > 1:
                anomalies.append(
                    {
                        "type": "split_chapter_pages",
                        "severity": "warning",
                        "part": part_name,
                        "chapter": chapter_name,
                        "pages": pages,
                    }
                )
                break

    report = {
        "root_deck": root_deck,
        "mapped_pages": len(normalized),
        "page_range": [page_numbers[0], page_numbers[-1]],
        "part_count": len(parts_order),
        "subdeck_count": sum(len(ch_list) for ch_list in chapters_order.values()),
        "anomaly_count": len(anomalies),
        "anomalies": anomalies,
    }
    return normalized, report


def main() -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mapping", type=Path, default=None, help="Input page_chapter_mapping.json")
    parser.add_argument("--from-toc", type=Path, default=None, help="Bootstrap mapping from manifests/pdf_toc.json")
    parser.add_argument("--total-pages", type=int, default=0, help="Total pages when using --from-toc")
    parser.add_argument("--start-page", type=int, default=1)
    parser.add_argument("--end-page", type=int, default=0)
    parser.add_argument("--root-deck", required=True, help="Root Anki deck name")
    parser.add_argument("--page-offset", type=int, default=0)
    parser.add_argument("--keep-prefixes", action="store_true")
    parser.add_argument("--out", type=Path, required=True, help="Output normalized mapping JSON")
    parser.add_argument("--report-out", type=Path, default=None, help="Optional chapter audit report JSON")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if any chapter anomaly is detected")
    args = parser.parse_args()

    if args.from_toc is not None:
        if args.total_pages <= 0 and args.end_page <= 0:
            parser.error("--from-toc requires --total-pages or --end-page")
        raw_mapping = mapping_from_toc(
            args.from_toc,
            total_pages=args.total_pages or args.end_page,
            start_page=args.start_page,
            end_page=args.end_page if args.end_page > 0 else None,
        )
    elif args.mapping is not None:
        raw_mapping = json.loads(args.mapping.read_text(encoding="utf-8"))
    else:
        parser.error("Provide --mapping or --from-toc")

    normalized, report = normalize_chapter_mapping(
        raw_mapping,
        root_deck=args.root_deck,
        page_offset=args.page_offset,
        strip_existing_prefixes=not args.keep_prefixes,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.report_out is not None:
        args.report_out.parent.mkdir(parents=True, exist_ok=True)
        args.report_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.strict and report["anomaly_count"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
