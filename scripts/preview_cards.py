#!/usr/bin/env python3
"""Headless Chromium Playwright visual & interaction verification for built Anki .apkg cards."""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from anki_io import read_apkg_package
from common import IMG_SRC_PATTERN, configure_utf8_stdio, load_asset_text

SECTION_PATTERN = re.compile(r"\{\{([#^])([A-Za-z0-9_]+)\}\}(.*?)\{\{/\2\}\}", re.DOTALL)
FIELD_PATTERN = re.compile(r"\{\{(?:cloze:)?([A-Za-z0-9_]+)\}\}")


def render_anki_template(template_html: str, fields: dict[str, str], front_html: str = "") -> str:
    rendered = template_html.replace("{{FrontSide}}", front_html)

    def _replace_section(match: re.Match[str]) -> str:
        sigil = match.group(1)
        field_name = match.group(2)
        inner = match.group(3)
        has_value = bool(fields.get(field_name, "").strip())
        if sigil == "#" and has_value:
            return render_anki_template(inner, fields, front_html)
        if sigil == "^" and not has_value:
            return render_anki_template(inner, fields, front_html)
        return ""

    previous = None
    while previous != rendered:
        previous = rendered
        rendered = SECTION_PATTERN.sub(_replace_section, rendered)

    def _replace_field(match: re.Match[str]) -> str:
        field_name = match.group(1)
        return fields.get(field_name, "")

    return FIELD_PATTERN.sub(_replace_field, rendered)


def rewrite_media_to_dir(html_text: str, media_dir: Path) -> str:
    def _rewrite(match: re.Match[str]) -> str:
        prefix = match.group(1)
        quote = match.group(2)
        src_val = match.group(3).strip()
        if src_val.lower().startswith(("http://", "https://", "data:", "file://")):
            return match.group(0)
        flat_name = src_val.replace("\\", "/").split("/")[-1]
        local_uri = (media_dir / flat_name).resolve().as_uri()
        return f"{prefix}{quote}{local_uri}{quote}"

    return IMG_SRC_PATTERN.sub(_rewrite, html_text)


def build_html_document(body_html: str, css_text: str, *, night_mode: bool = False) -> str:
    body_cls = "card nightMode" if night_mode else "card"
    return (
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1.0'>"
        f"<style>{css_text}</style></head>"
        f"<body class='{body_cls}'><div class='card'>{body_html}</div></body></html>"
    )


def select_sample_notes(notes: list[dict[str, Any]], *, limit: int = 3, pages_filter: list[str] | None = None) -> list[dict[str, Any]]:
    if pages_filter:
        wanted = {str(item).strip() for item in pages_filter}
        matched = [note for note in notes if note["fields"].get("PageNumber", "").strip() in wanted]
        if matched:
            return matched[:limit]

    scored: list[tuple[int, int, dict[str, Any]]] = []
    for idx, note in enumerate(notes):
        joined = "\n".join(note["raw_fields"])
        score = 0
        if "<img" in joined.lower():
            score += 4
        if "<table" in joined.lower():
            score += 3
        if "interactive-cloze" in joined:
            score += 2
        scored.append((score, -idx, note))
    scored.sort(reverse=True)

    chosen: list[dict[str, Any]] = []
    seen_nids: set[int] = set()
    for _, _, note in scored:
        if note["nid"] not in seen_nids:
            chosen.append(note)
            seen_nids.add(note["nid"])
        if len(chosen) >= limit:
            break
    return chosen


def preview_apkg(
    apkg_path: Path,
    out_dir: Path,
    *,
    limit: int = 3,
    pages_filter: list[str] | None = None,
    include_night: bool = True,
    report_out: Path | None = None,
) -> dict[str, Any]:
    apkg_path = apkg_path.resolve()
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    pkg = read_apkg_package(apkg_path)
    notes = pkg["notes"]
    models = pkg["models"]
    sample_notes = select_sample_notes(notes, limit=limit, pages_filter=pages_filter)
    if not sample_notes:
        raise RuntimeError(f"No notes found in {apkg_path}")

    rendered_cards: list[dict[str, Any]] = []
    total_console_errors = 0
    total_page_errors = 0
    total_broken_images = 0
    interactive_failures: list[str] = []

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        media_dir = tmp_path / "media"
        media_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(apkg_path, "r") as zf:
            names = set(zf.namelist())
            for zip_key, filename in pkg["media_map"].items():
                if zip_key in names:
                    (media_dir / filename).write_bytes(zf.read(zip_key))

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                for sample_idx, note in enumerate(sample_notes, start=1):
                    model_info = models.get(note["mid"], {})
                    templates = model_info.get("templates", [])
                    qfmt = templates[0].get("qfmt", "") if templates else ""
                    afmt = templates[0].get("afmt", "") if templates else ""
                    css_text = model_info.get("css", "")
                    if not qfmt:
                        qfmt = load_asset_text("interactive_v6_front.html")
                        afmt = load_asset_text("interactive_v6_back.html")
                        css_text = load_asset_text("interactive_v6.css")

                    front_body = render_anki_template(qfmt, note["fields"])
                    back_body = render_anki_template(afmt, note["fields"], front_html=front_body)
                    front_html = rewrite_media_to_dir(build_html_document(front_body, css_text, night_mode=False), media_dir)
                    back_html = rewrite_media_to_dir(build_html_document(back_body, css_text, night_mode=False), media_dir)
                    night_html = rewrite_media_to_dir(build_html_document(front_body, css_text, night_mode=True), media_dir)

                    front_file = tmp_path / f"card_{sample_idx}_front.html"
                    back_file = tmp_path / f"card_{sample_idx}_back.html"
                    night_file = tmp_path / f"card_{sample_idx}_night.html"
                    front_file.write_text(front_html, encoding="utf-8")
                    back_file.write_text(back_html, encoding="utf-8")
                    night_file.write_text(night_html, encoding="utf-8")

                    page_label = note["fields"].get("PageNumber", "") or str(sample_idx)
                    desktop_front_png = out_dir / f"sample_{sample_idx:02d}_p{page_label}_desktop_front.png"
                    desktop_back_png = out_dir / f"sample_{sample_idx:02d}_p{page_label}_desktop_back.png"
                    mobile_front_png = out_dir / f"sample_{sample_idx:02d}_p{page_label}_mobile_front.png"
                    night_front_png = out_dir / f"sample_{sample_idx:02d}_p{page_label}_night_front.png"

                    card_console_errors: list[str] = []
                    card_page_errors: list[str] = []
                    context = browser.new_context(viewport={"width": 1100, "height": 900}, device_scale_factor=1.5)
                    page = context.new_page()
                    page.on("console", lambda msg: card_console_errors.append(msg.text) if msg.type == "error" else None)
                    page.on("pageerror", lambda err: card_page_errors.append(str(err)))

                    page.goto(front_file.as_uri(), wait_until="load")
                    page.wait_for_timeout(120)
                    broken_front = page.evaluate(
                        "() => Array.from(document.images).filter(img => !img.complete || img.naturalWidth === 0).map(img => img.src)"
                    )
                    total_clozes = page.locator(".interactive-cloze").count()
                    revealed_initial = page.locator(".interactive-cloze.revealed").count()
                    page.screenshot(path=str(desktop_front_png), full_page=True)

                    click_reveal_ok = True
                    toggle_all_ok = True
                    if total_clozes > 0:
                        page.locator(".interactive-cloze").first.click()
                        page.wait_for_timeout(60)
                        after_first_click = page.locator(".interactive-cloze.revealed").count()
                        if after_first_click != 1:
                            click_reveal_ok = False
                            interactive_failures.append(f"sample {sample_idx} p{page_label}: expected 1 revealed after click, got {after_first_click}")
                        if page.locator("#anki-toggle-all").count() > 0:
                            before_toggle = page.locator(".interactive-cloze.revealed").count()
                            expected_first = total_clozes if before_toggle < total_clozes else 0
                            expected_second = 0 if expected_first == total_clozes else total_clozes
                            page.locator("#anki-toggle-all").click()
                            page.wait_for_timeout(60)
                            after_expand = page.locator(".interactive-cloze.revealed").count()
                            page.locator("#anki-toggle-all").click()
                            page.wait_for_timeout(60)
                            after_collapse = page.locator(".interactive-cloze.revealed").count()
                            if after_expand != expected_first or after_collapse != expected_second:
                                toggle_all_ok = False
                                interactive_failures.append(
                                    f"sample {sample_idx} p{page_label}: toggle-all first={after_expand}/{expected_first}, second={after_collapse}/{expected_second}"
                                )

                    page.goto(back_file.as_uri(), wait_until="load")
                    page.wait_for_timeout(120)
                    broken_back = page.evaluate(
                        "() => Array.from(document.images).filter(img => !img.complete || img.naturalWidth === 0).map(img => img.src)"
                    )
                    revealed_back = page.locator(".interactive-cloze.revealed").count()
                    page.screenshot(path=str(desktop_back_png), full_page=True)

                    page.set_viewport_size({"width": 390, "height": 844})
                    page.goto(front_file.as_uri(), wait_until="load")
                    page.wait_for_timeout(120)
                    mobile_overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
                    page.screenshot(path=str(mobile_front_png), full_page=True)

                    night_shot = ""
                    if include_night:
                        page.set_viewport_size({"width": 1100, "height": 900})
                        page.goto(night_file.as_uri(), wait_until="load")
                        page.wait_for_timeout(120)
                        page.screenshot(path=str(night_front_png), full_page=True)
                        night_shot = str(night_front_png)

                    context.close()

                    broken_imgs = list(dict.fromkeys([*broken_front, *broken_back]))
                    total_console_errors += len(card_console_errors)
                    total_page_errors += len(card_page_errors)
                    total_broken_images += len(broken_imgs)

                    rendered_cards.append(
                        {
                            "nid": note["nid"],
                            "page": page_label,
                            "total_clozes": total_clozes,
                            "revealed_initial": revealed_initial,
                            "revealed_back": revealed_back,
                            "click_reveal_ok": click_reveal_ok,
                            "toggle_all_ok": toggle_all_ok,
                            "mobile_overflow_px": mobile_overflow,
                            "broken_images": broken_imgs,
                            "console_errors": card_console_errors,
                            "page_errors": card_page_errors,
                            "screenshots": {
                                "desktop_front": str(desktop_front_png),
                                "desktop_back": str(desktop_back_png),
                                "mobile_front": str(mobile_front_png),
                                "night_front": night_shot,
                            },
                        }
                    )
            finally:
                browser.close()

    passed = (
        total_console_errors == 0
        and total_page_errors == 0
        and total_broken_images == 0
        and len(interactive_failures) == 0
    )
    report = {
        "apkg": str(apkg_path),
        "out_dir": str(out_dir),
        "sampled_count": len(rendered_cards),
        "console_errors": total_console_errors,
        "page_errors": total_page_errors,
        "broken_images": total_broken_images,
        "interactive_failures": interactive_failures,
        "passed": passed,
        "cards": rendered_cards,
    }
    if report_out is not None:
        report_out.parent.mkdir(parents=True, exist_ok=True)
        report_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apkg", type=Path, required=True, help="Input .apkg file")
    parser.add_argument("--out-dir", type=Path, required=True, help="Output folder for rendered PNG screenshots")
    parser.add_argument("--limit", type=int, default=3, help="Number of representative cards to render")
    parser.add_argument("--pages", default="", help="Comma-separated PageNumber values to target")
    parser.add_argument("--no-night", action="store_true")
    parser.add_argument("--report-out", type=Path, default=None)
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if any visual/JS/image check fails")
    args = parser.parse_args()

    pages_filter = [item.strip() for item in args.pages.split(",") if item.strip()] if args.pages else None
    report = preview_apkg(
        args.apkg,
        args.out_dir,
        limit=args.limit,
        pages_filter=pages_filter,
        include_night=not args.no_night,
    )
    if args.report_out is not None:
        args.report_out.parent.mkdir(parents=True, exist_ok=True)
        args.report_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.strict and not report["passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
