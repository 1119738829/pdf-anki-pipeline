#!/usr/bin/env python3
"""Crop embedded figures/diagrams from rendered page PNGs using multimodal-vision bounding boxes."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from common import configure_utf8_stdio


def resolve_pixel_box(
    bbox: list[float],
    width: int,
    height: int,
    *,
    coord_mode: str = "auto",
    order: str = "yx",
) -> tuple[int, int, int, int]:
    if len(bbox) != 4:
        raise ValueError(f"Expected 4 coordinates, got {bbox}")
    if order == "yx":
        y1_raw, x1_raw, y2_raw, x2_raw = [float(val) for val in bbox]
    elif order == "xy":
        x1_raw, y1_raw, x2_raw, y2_raw = [float(val) for val in bbox]
    else:
        raise ValueError(f"Unsupported coordinate order: {order}")

    max_val = max(x1_raw, y1_raw, x2_raw, y2_raw)
    mode = coord_mode
    if mode == "auto":
        if max_val <= 1.0:
            mode = "norm1"
        elif max_val <= 100.0:
            mode = "pct"
        elif max_val <= 1000.0 and (width > 1000 or height > 1000):
            mode = "norm1000"
        else:
            mode = "px"

    if mode == "norm1":
        x1, y1, x2, y2 = x1_raw * width, y1_raw * height, x2_raw * width, y2_raw * height
    elif mode == "pct":
        x1, y1, x2, y2 = (x1_raw / 100.0) * width, (y1_raw / 100.0) * height, (x2_raw / 100.0) * width, (y2_raw / 100.0) * height
    elif mode == "norm1000":
        x1, y1, x2, y2 = (x1_raw / 1000.0) * width, (y1_raw / 1000.0) * height, (x2_raw / 1000.0) * width, (y2_raw / 1000.0) * height
    elif mode == "px":
        x1, y1, x2, y2 = x1_raw, y1_raw, x2_raw, y2_raw
    else:
        raise ValueError(f"Unsupported coord_mode: {coord_mode}")

    left = max(0, min(width - 1, int(round(min(x1, x2)))))
    right = max(left + 1, min(width, int(round(max(x1, x2)))))
    top = max(0, min(height - 1, int(round(min(y1, y2)))))
    bottom = max(top + 1, min(height, int(round(max(y1, y2)))))
    return left, top, right, bottom


def trim_white_margins(
    image: Image.Image,
    *,
    white_threshold: int = 246,
    saturation_threshold: int = 28,
    pad: int = 8,
) -> Image.Image:
    rgb = image.convert("RGB")
    arr = np.asarray(rgb)
    mask = np.any(arr < white_threshold, axis=2)
    if saturation_threshold > 0:
        chroma = arr.max(axis=2).astype(np.int16) - arr.min(axis=2).astype(np.int16)
        mask |= chroma > saturation_threshold
    ys, xs = np.where(mask)
    if ys.size == 0 or xs.size == 0:
        return image
    left = max(0, int(xs.min()) - pad)
    right = min(image.width, int(xs.max()) + 1 + pad)
    top = max(0, int(ys.min()) - pad)
    bottom = min(image.height, int(ys.max()) + 1 + pad)
    return image.crop((left, top, right, bottom))


def crop_single_figure(
    page_img: Path,
    bbox: list[float],
    out_path: Path,
    *,
    coord_mode: str = "auto",
    order: str = "yx",
    pad: int = 6,
    trim_white: bool = True,
    saturation_threshold: int = 28,
) -> dict[str, Any]:
    if not page_img.exists():
        raise FileNotFoundError(f"Page image not found: {page_img}")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(page_img) as img:
        left, top, right, bottom = resolve_pixel_box(bbox, img.width, img.height, coord_mode=coord_mode, order=order)
        left = max(0, left - pad)
        top = max(0, top - pad)
        right = min(img.width, right + pad)
        bottom = min(img.height, bottom + pad)
        cropped = img.crop((left, top, right, bottom))
        if trim_white:
            cropped = trim_white_margins(
                cropped,
                pad=max(4, pad),
                saturation_threshold=saturation_threshold,
            )
        cropped.save(out_path, format="PNG")
        return {
            "source_image": str(page_img),
            "output_image": str(out_path),
            "filename": out_path.name,
            "crop_box_px": [left, top, right, bottom],
            "output_size": [cropped.width, cropped.height],
            "saturation_threshold": saturation_threshold,
        }


def crop_from_spec(
    spec_path: Path,
    pages_dir: Path,
    media_dir: Path,
    *,
    manifest_out: Path | None = None,
) -> dict[str, Any]:
    items = json.loads(spec_path.read_text(encoding="utf-8"))
    if isinstance(items, dict):
        items = items.get("figures", [])
    results: list[dict[str, Any]] = []
    for item in items:
        page_file = item.get("page_image")
        if not page_file and "pdf_page" in item:
            zero_pad = int(item.get("zero_pad", 4))
            page_file = f"page_{int(item['pdf_page']):0{zero_pad}d}.png"
        page_img = (pages_dir / page_file).resolve()
        out_name = item["output_filename"]
        if "/" in out_name or "\\" in out_name:
            out_name = Path(out_name).name
        out_path = (media_dir / out_name).resolve()
        bbox = item["bbox"]
        coord_mode = item.get("coord_mode", "auto")
        order = item.get("order", "yx")
        pad = int(item.get("pad", 6))
        trim_white = bool(item.get("trim_white", True))
        saturation_threshold = int(item.get("saturation_threshold", 28))
        rec = crop_single_figure(
            page_img,
            bbox,
            out_path,
            coord_mode=coord_mode,
            order=order,
            pad=pad,
            trim_white=trim_white,
            saturation_threshold=saturation_threshold,
        )
        if "caption" in item:
            rec["caption"] = item["caption"]
        results.append(rec)
    summary = {"cropped_count": len(results), "figures": results}
    if manifest_out is not None:
        manifest_out.parent.mkdir(parents=True, exist_ok=True)
        manifest_out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def main() -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--page-img", type=Path, default=None, help="Single page PNG path")
    parser.add_argument("--bbox", default="", help="4 numbers: y1,x1,y2,x2 (or x1,y1,x2,y2 with --order xy)")
    parser.add_argument("--out", type=Path, default=None, help="Single cropped figure PNG path")
    parser.add_argument("--coord-mode", default="auto", choices=["auto", "norm1000", "pct", "norm1", "px"])
    parser.add_argument("--order", default="yx", choices=["yx", "xy"])
    parser.add_argument("--pad", type=int, default=6)
    parser.add_argument("--no-trim", action="store_true")
    parser.add_argument("--saturation-threshold", type=int, default=28)
    parser.add_argument("--spec", type=Path, default=None, help="Batch figures_spec.json path")
    parser.add_argument("--pages-dir", type=Path, default=Path("pages_png"))
    parser.add_argument("--media-dir", type=Path, default=Path("media"))
    parser.add_argument("--manifest-out", type=Path, default=None)
    args = parser.parse_args()

    if args.spec is not None:
        res = crop_from_spec(args.spec, args.pages_dir, args.media_dir, manifest_out=args.manifest_out)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.page_img is None or not args.bbox or args.out is None:
        parser.error("Provide either --spec or (--page-img, --bbox, --out)")
    bbox_vals = [float(part.strip()) for part in args.bbox.split(",")]
    res = crop_single_figure(
        args.page_img,
        bbox_vals,
        args.out,
        coord_mode=args.coord_mode,
        order=args.order,
        pad=args.pad,
        trim_white=not args.no_trim,
        saturation_threshold=args.saturation_threshold,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
