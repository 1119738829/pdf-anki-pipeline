#!/usr/bin/env python3
"""Rasterize PDF pages into PNG images using PyMuPDF (fitz) ONLY. Never extracts text or invokes local OCR."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import fitz

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from common import configure_utf8_stdio


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def render_pdf_pages(
    pdf_path: Path,
    out_dir: Path,
    *,
    dpi: int = 180,
    start_page: int = 1,
    end_page: int | None = None,
    zero_pad: int = 4,
    force: bool = False,
    manifest_out: Path | None = None,
    toc_out: Path | None = None,
) -> dict[str, Any]:
    pdf_path = pdf_path.resolve()
    out_dir = out_dir.resolve()
    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")
    out_dir.mkdir(parents=True, exist_ok=True)

    doc = fitz.open(pdf_path)
    if doc.needs_pass:
        doc.close()
        raise RuntimeError(f"Encrypted PDF is not supported: {pdf_path}")

    total_pages = len(doc)
    start_idx = max(1, start_page)
    end_idx = total_pages if end_page is None or end_page <= 0 else min(total_pages, end_page)
    scale = dpi / 72.0
    matrix = fitz.Matrix(scale, scale)

    if toc_out is not None:
        toc_entries = [
            {"level": int(level), "title": str(title).strip(), "pdf_page": int(page_num)}
            for level, title, page_num in doc.get_toc(simple=True)
        ]
        toc_out.parent.mkdir(parents=True, exist_ok=True)
        toc_out.write_text(json.dumps(toc_entries, ensure_ascii=False, indent=2), encoding="utf-8")

    rendered_records: list[dict[str, Any]] = []
    skipped_existing = 0
    rendered_now = 0

    for page_num in range(start_idx, end_idx + 1):
        filename = f"page_{page_num:0{zero_pad}d}.png"
        png_path = out_dir / filename
        page = doc[page_num - 1]
        if png_path.exists() and png_path.stat().st_size > 0 and not force:
            skipped_existing += 1
            pix_width = int(round(page.rect.width * scale))
            pix_height = int(round(page.rect.height * scale))
        else:
            pixmap = page.get_pixmap(matrix=matrix, alpha=False)
            pixmap.save(str(png_path))
            pix_width = pixmap.width
            pix_height = pixmap.height
            rendered_now += 1
        rendered_records.append(
            {
                "pdf_page": page_num,
                "filename": filename,
                "path": str(png_path),
                "width": pix_width,
                "height": pix_height,
                "bytes": png_path.stat().st_size,
            }
        )

    doc.close()

    summary = {
        "pdf_path": str(pdf_path),
        "pdf_sha256": sha256_file(pdf_path),
        "total_pdf_pages": total_pages,
        "rendered_range": [start_idx, end_idx],
        "dpi": dpi,
        "rendered_now": rendered_now,
        "skipped_existing": skipped_existing,
        "pages": rendered_records,
    }
    if manifest_out is not None:
        manifest_out.parent.mkdir(parents=True, exist_ok=True)
        manifest_out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def main() -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, required=True, help="Input PDF path")
    parser.add_argument("--out-dir", type=Path, required=True, help="Output directory for page PNGs")
    parser.add_argument("--dpi", type=int, default=180, help="Rasterization DPI (recommended 160-240)")
    parser.add_argument("--start", type=int, default=1, help="1-based start PDF page")
    parser.add_argument("--end", type=int, default=0, help="1-based end PDF page (0 = all)")
    parser.add_argument("--zero-pad", type=int, default=4, help="Zero-padding width for page filenames")
    parser.add_argument("--force", action="store_true", help="Re-render even if PNG already exists")
    parser.add_argument("--manifest-out", type=Path, default=None, help="Optional render_manifest.json path")
    parser.add_argument("--toc-out", type=Path, default=None, help="Optional pdf_toc.json path (bookmarks only)")
    args = parser.parse_args()
    summary = render_pdf_pages(
        args.pdf,
        args.out_dir,
        dpi=args.dpi,
        start_page=args.start,
        end_page=args.end if args.end > 0 else None,
        zero_pad=args.zero_pad,
        force=args.force,
        manifest_out=args.manifest_out,
        toc_out=args.toc_out,
    )
    brief = {k: v for k, v in summary.items() if k != "pages"}
    brief["page_count"] = len(summary["pages"])
    print(json.dumps(brief, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
