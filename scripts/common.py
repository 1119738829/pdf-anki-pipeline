#!/usr/bin/env python3
"""Shared helpers for HTML normalization, medical symbol escaping, cloze compilation, and deterministic Anki IDs."""

from __future__ import annotations

import hashlib
import html
import re
import sys
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

ALLOWED_HTML_TAGS = {
    "a", "abbr", "article", "aside", "b", "blockquote", "br", "caption", "code",
    "col", "colgroup", "dd", "del", "details", "div", "dl", "dt", "em",
    "figcaption", "figure", "footer", "h1", "h2", "h3", "h4", "h5", "h6",
    "header", "hr", "i", "img", "ins", "li", "mark", "ol", "p", "pre", "q",
    "s", "section", "small", "span", "strong", "sub", "summary", "sup",
    "table", "tbody", "td", "tfoot", "th", "thead", "tr", "u", "ul",
}

BARE_ONLY_TAGS = {
    "b", "i", "u", "s", "em", "strong", "mark", "small",
    "sub", "sup", "q", "ins", "del", "abbr", "br", "hr",
}

HTML_TAG_PATTERN = re.compile(
    r"<(/?)([a-zA-Z][a-zA-Z0-9:-]*)(\s+(?:[^<>\"']*?|(?:[^<>\"']*(?:\"[^\"]*\"|'[^']*'))+[^<>\"']*?))?\s*/?>"
)

CLOZE_PATTERN = re.compile(r"\{\{c(\d+)::(.*?)(?:::(.*?))?\}\}", re.DOTALL)
IMG_SRC_PATTERN = re.compile(r'(<img\b[^>]*?\bsrc\s*=\s*)(["\'])([^"\']+)\2', re.IGNORECASE)
DEFAULT_WATERMARK_PATTERNS = [
    r"^\s*(?:https?://)?www\.[a-z0-9.-]+\.(?:cn|com|net|org)(?:/\S*)?\s*$",
    r"^\s*扫码关注.*$",
]


def configure_utf8_stdio() -> None:
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def stable_int_id(seed: str, bits: int = 31) -> int:
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()
    mask = (1 << bits) - 1
    value = int(digest[:12], 16) & mask
    return value if value > 1000 else value + 100000


def stable_guid(seed: str) -> str:
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz!#$%&()*+,-./:;<=>?@[]^_`{|}~"
    num = int.from_bytes(digest[:8], "big")
    chars: list[str] = []
    while num > 0:
        num, rem = divmod(num, len(alphabet))
        chars.append(alphabet[rem])
    return "".join(reversed(chars)) or "pap0000001"


def extract_html_fragment(raw_html: str) -> str:
    text = raw_html.strip()
    if not text:
        return ""
    lower_head = text[:400].lower()
    if "<!doctype" in lower_head or "<html" in lower_head or "<body" in lower_head:
        soup = BeautifulSoup(text, "html.parser")
        body = soup.find("body")
        if body is not None:
            text = body.decode_contents().strip()
        else:
            text = re.sub(r"<!DOCTYPE[^>]*>", "", text, flags=re.IGNORECASE)
            text = re.sub(r"</?(?:html|head|body)[^>]*>", "", text, flags=re.IGNORECASE)
            text = re.sub(r"<style[^>]*>.*?</style>", "", text, flags=re.IGNORECASE | re.DOTALL)
            text = text.strip()
    return text


def escape_stray_angle_brackets(html_text: str) -> str:
    """Escape bare '<' and '>' in medical comparisons (e.g., pH<7.35) without touching valid HTML tags."""
    out: list[str] = []
    cursor = 0
    length = len(html_text)
    while cursor < length:
        ch = html_text[cursor]
        if ch == "<":
            if html_text.startswith("<!--", cursor):
                end_comment = html_text.find("-->", cursor + 4)
                if end_comment != -1:
                    out.append(html_text[cursor : end_comment + 3])
                    cursor = end_comment + 3
                    continue
            tag_match = HTML_TAG_PATTERN.match(html_text, cursor)
            if tag_match:
                tag_name = tag_match.group(2).lower()
                attrs_text = tag_match.group(3) or ""
                is_fake_bare_tag = tag_name in BARE_ONLY_TAGS and bool(attrs_text) and not tag_match.group(1)
                if tag_name in ALLOWED_HTML_TAGS and not is_fake_bare_tag:
                    out.append(tag_match.group(0))
                    cursor = tag_match.end()
                    continue
            out.append("&lt;")
            cursor += 1
        elif ch == ">":
            out.append("&gt;")
            cursor += 1
        else:
            out.append(ch)
            cursor += 1
    return "".join(out)


def compile_cloze_spans(html_text: str, mode: str = "interactive") -> tuple[str, int]:
    if mode == "native":
        count = len(CLOZE_PATTERN.findall(html_text))
        return html_text, count

    def _replace(match: re.Match[str]) -> str:
        cloze_num = match.group(1)
        inner = match.group(2)
        hint = match.group(3)
        if mode == "plain":
            return inner
        if hint:
            escaped_hint = html.escape(html.unescape(hint.strip()), quote=True)
            return f'<span class="interactive-cloze" data-cloze-id="{cloze_num}" data-hint="{escaped_hint}">{inner}</span>'
        return f'<span class="interactive-cloze" data-cloze-id="{cloze_num}">{inner}</span>'

    compiled = CLOZE_PATTERN.sub(_replace, html_text)
    soup = BeautifulSoup(compiled, "html.parser")
    unwrapped = False
    if mode == "interactive":
        for outer in soup.select("span.interactive-cloze"):
            if outer.get("data-cloze-id") is not None:
                continue
            inner = outer.find("span", class_="interactive-cloze", attrs={"data-cloze-id": True})
            if inner is not None and len(outer.find_all("span", recursive=False)) == 1:
                outer.unwrap()
                unwrapped = True
    if unwrapped:
        compiled = str(soup)
    cloze_count = len(soup.select(".interactive-cloze")) if mode == "interactive" else 0
    return compiled, cloze_count


def normalize_media_refs(html_text: str) -> tuple[str, list[str]]:
    referenced: list[str] = []
    seen: set[str] = set()

    def _rewrite(match: re.Match[str]) -> str:
        prefix = match.group(1)
        quote = match.group(2)
        src_val = match.group(3).strip()
        lower_src = src_val.lower()
        if lower_src.startswith(("http://", "https://", "data:")):
            return match.group(0)
        normalized_path = src_val.replace("\\", "/")
        flat_name = normalized_path.split("/")[-1].strip()
        if flat_name and flat_name not in seen:
            seen.add(flat_name)
            referenced.append(flat_name)
        return f"{prefix}{quote}{flat_name}{quote}"

    updated = IMG_SRC_PATTERN.sub(_rewrite, html_text)
    return updated, referenced


def wrap_tables_responsive(html_text: str) -> str:
    soup = BeautifulSoup(html_text, "html.parser")
    changed = False
    for table in soup.find_all("table"):
        parent = table.parent
        if parent is not None and parent.name == "div" and "table-wrap" in (parent.get("class") or []):
            continue
        if table.find_parent("table") is not None:
            continue
        wrapper = soup.new_tag("div", attrs={"class": "table-wrap"})
        table.wrap(wrapper)
        changed = True
    if not changed:
        return html_text
    return str(soup)


def strip_watermark_noise(
    html_text: str,
    *,
    extra_patterns: list[str] | None = None,
) -> tuple[str, int]:
    patterns = [re.compile(pat, re.IGNORECASE) for pat in [*DEFAULT_WATERMARK_PATTERNS, *(extra_patterns or [])]]
    soup = BeautifulSoup(html_text, "html.parser")
    removed = 0
    for elem in list(soup.find_all(["p", "div", "span", "header", "footer"])):
        if elem.find(["img", "table", "ul", "ol", "h1", "h2", "h3", "h4"]):
            continue
        text = " ".join(elem.get_text(" ", strip=True).split())
        if not text:
            continue
        if any(pat.match(text) for pat in patterns):
            elem.decompose()
            removed += 1
    if removed == 0:
        return html_text, 0
    return str(soup), removed


def normalize_page_html(
    raw_html: str,
    *,
    pdf_page: int | None = None,
    book_page: int | str | None = None,
    cloze_mode: str = "interactive",
    wrap_card_div: bool = True,
    wrap_tables: bool = True,
    strip_watermarks: bool = False,
    watermark_patterns: list[str] | None = None,
) -> dict[str, Any]:
    fragment = extract_html_fragment(raw_html)
    stripped_watermarks = 0
    if strip_watermarks:
        fragment, stripped_watermarks = strip_watermark_noise(fragment, extra_patterns=watermark_patterns)
    fragment = escape_stray_angle_brackets(fragment)
    fragment, cloze_count = compile_cloze_spans(fragment, mode=cloze_mode)
    fragment, media_refs = normalize_media_refs(fragment)
    if wrap_tables:
        fragment = wrap_tables_responsive(fragment)

    if wrap_card_div:
        soup = BeautifulSoup(fragment, "html.parser")
        top_divs = [node for node in soup.contents if getattr(node, "name", None)]
        already_wrapped = (
            len(top_divs) == 1
            and top_divs[0].name == "div"
            and any(cls in (top_divs[0].get("class") or []) for cls in ("anki-page-card", "page-content", "page"))
        )
        if not already_wrapped:
            attrs: dict[str, str] = {"class": "anki-page-card"}
            if pdf_page is not None:
                attrs["data-pdf-page"] = str(pdf_page)
            if book_page is not None:
                attrs["data-book-page"] = str(book_page)
            wrapper = soup.new_tag("div", attrs=attrs)
            for child in list(soup.contents):
                wrapper.append(child.extract())
            fragment = str(wrapper)

    return {
        "html": fragment.strip(),
        "cloze_count": cloze_count,
        "media_refs": media_refs,
        "stripped_watermarks": stripped_watermarks,
    }


def load_asset_text(filename: str) -> str:
    assets_dir = Path(__file__).resolve().parent.parent / "assets"
    target = assets_dir / filename
    if not target.exists():
        raise FileNotFoundError(f"Missing skill asset: {target}")
    return target.read_text(encoding="utf-8")
