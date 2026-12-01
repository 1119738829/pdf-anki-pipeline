#!/usr/bin/env python3
"""Split dense PDF pages or tall PNGs into overlapping horizontal bands at high DPI for multimodal vision reading."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import fitz
import numpy as np
from PIL import Image

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from common import configure_utf8_stdio


def parse_page_list(spec: str) -> list[int]:
    pages: list[int] = []
    for token in spec.split(","):
        part = token.strip()
        if not part:
            continue
        if "-" in part:
            start_str, end_str = part.split("-", 1)
            start_num, end_num = int(start_str.strip()), int(end_str.strip())
            pages.extend(range(min(start_num, end_num), max(start_num, end_num) + 1))
        else:
            pages.append(int(part))
    return sorted(set(pages))


def find_whitespace_split_y(gray_rows: np.ndarray, target_y: int, search_window: int = 70) -> int:
    height = gray_rows.shape[0]
    low = max(1, target_y - search_window)
    high = min(height - 1, target_y + search_window)
    if low >= high:
        return target_y
    row_means = gray_rows[low:high].mean(axis=1)
    best_offset = int(np.argmax(row_means))
    if float(row_means[best_offset]) >= 248.0:
        return low + best_offset
    return target_y


def slice_single_image(
    page_img: Path,
    out_dir: Path,
    *,
    bands: int = 3,
    overlap_px: int = 90,
    prefix: str = "",
    smart_whitespace: bool = True,
) -> list[dict[str, Any]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    with Image.open(page_img) as img:
        width, height = img.size
        if bands <= 1:
            target = out_dir / f"{prefix or page_img.stem}_slice_01.png"
            img.save(target, format="PNG")
            return [{"slice_index": 1, "path": str(target), "box_px": [0, 0, width, height]}]

        gray = np.asarray(img.convert("L"))
        step = height / float(bands)
        cut_points = [0]
        for band_idx in range(1, bands):
            raw_y = int(round(step * band_idx))
            split_y = find_whitespace_split_y(gray, raw_y) if smart_whitespace else raw_y
            if split_y > cut_points[-1] + 40:
                cut_points.append(split_y)
            else:
                cut_points.append(raw_y)
        cut_points.append(height)

        records: list[dict[str, Any]] = []
        stem = prefix or page_img.stem
        for band_idx in range(len(cut_points) - 1):
            top = max(0, cut_points[band_idx] - (overlap_px if band_idx > 0 else 0))
            bottom = min(height, cut_points[band_idx + 1] + (overlap_px if band_idx < len(cut_points) - 2 else 0))
            cropped = img.crop((0, top, width, bottom))
            slice_name = f"{stem}_slice_{band_idx + 1:02d}.png"
            slice_path = out_dir / slice_name
            cropped.save(slice_path, format="PNG")
            records.append(
                {
                    "slice_index": band_idx + 1,
                    "filename": slice_name,
                    "path": str(slice_path),
                    "box_px": [0, top, width, bottom],
                    "size": [cropped.width, cropped.height],
                }
            )
        return records


def slice_pages(
    *,
    out_dir: Path,
    pages_dir: Path | None = None,
    pdf_path: Path | None = None,
    page_numbers: list[int] | None = None,
    dpi: int = 260,
    bands: int = 3,
    overlap_px: int = 90,
    zero_pad: int = 4,
    smart_whitespace: bool = True,
    manifest_out: Path | None = None,
) -> dict[str, Any]:
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []

    if pdf_path is not None:
        pdf_path = pdf_path.resolve()
        doc = fitz.open(pdf_path)
        if doc.needs_pass:
            doc.close()
            raise RuntimeError(f"Encrypted PDF is not supported: {pdf_path}")
        targets = page_numbers if page_numbers else list(range(1, len(doc) + 1))
        matrix = fitz.Matrix(dpi / 72.0, dpi / 72.0)
        hd_dir = out_dir / "_hd_pages"
        hd_dir.mkdir(parents=True, exist_ok=True)
        for page_num in targets:
            if page_num < 1 or page_num > len(doc):
                continue
            hd_png = hd_dir / f"page_{page_num:0{zero_pad}d}.png"
            doc[page_num - 1].get_pixmap(matrix=matrix, alpha=False).save(str(hd_png))
            slices = slice_single_image(
                hd_png,
                out_dir,
                bands=bands,
                overlap_px=overlap_px,
                prefix=f"page_{page_num:0{zero_pad}d}",
                smart_whitespace=smart_whitespace,
            )
            results.append({"pdf_page": page_num, "dpi": dpi, "slices": slices})
        doc.close()
    elif pages_dir is not None:
        pages_dir = pages_dir.resolve()
        if page_numbers:
            targets = [pages_dir / f"page_{num:0{zero_pad}d}.png" for num in page_numbers]
        else:
            targets = sorted(pages_dir.glob("*.png"))
        for img_path in targets:
            if not img_path.exists():
                continue
            slices = slice_single_image(
                img_path,
                out_dir,
                bands=bands,
                overlap_px=overlap_px,
                prefix=img_path.stem,
                smart_whitespace=smart_whitespace,
            )
            results.append({"source_image": str(img_path), "slices": slices})
    else:
        raise ValueError("Provide either --pdf or --pages-dir")

    summary = {
        "out_dir": str(out_dir),
        "page_count": len(results),
        "total_slices": sum(len(item["slices"]) for item in results),
        "bands": bands,
        "overlap_px": overlap_px,
        "pages": results,
    }
    if manifest_out is not None:
        manifest_out.parent.mkdir(parents=True, exist_ok=True)
        manifest_out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def main() -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, default=None, help="Source PDF path for high-DPI re-render + slicing")
    parser.add_argument("--pages-dir", type=Path, default=None, help="Existing page_*.png directory")
    parser.add_argument("--pages", default="", help="Comma/range page list (e.g. 12,15-18)")
    parser.add_argument("--out-dir", type=Path, required=True, help="Output directory for slice PNGs")
    parser.add_argument("--dpi", type=int, default=260, help="DPI when slicing directly from --pdf")
    parser.add_argument("--bands", type=int, default=3, help="Number of horizontal slices per page")
    parser.add_argument("--overlap-px", type=int, default=90, help="Vertical overlap pixels between adjacent slices")
    parser.add_argument("--zero-pad", type=int, default=4)
    parser.add_argument("--no-smart-split", action="store_true")
    parser.add_argument("--manifest-out", type=Path, default=None)
    args = parser.parse_args()

    page_nums = parse_page_list(args.pages) if args.pages else None
    summary = slice_pages(
        out_dir=args.out_dir,
        pages_dir=args.pages_dir,
        pdf_path=args.pdf,
        page_numbers=page_nums,
        dpi=args.dpi,
        bands=args.bands,
        overlap_px=args.overlap_px,
        zero_pad=args.zero_pad,
        smart_whitespace=not args.no_smart_split,
        manifest_out=args.manifest_out,
    )
    brief = {key: val for key, val in summary.items() if key != "pages"}
    print(json.dumps(brief, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
