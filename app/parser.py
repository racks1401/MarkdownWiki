"""Frontmatter parsing, fallback title extraction, TOC generation, and sanitized Markdown rendering."""

from __future__ import annotations

import datetime as dt
import html
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote
import xml.etree.ElementTree as etree

import markdown
from markdown.extensions import Extension
from markdown.treeprocessors import Treeprocessor
import nh3
import yaml

from app.wikilinks import (
    HeadingSlugAllocator,
    WikilinkMatch,
    extract_wikilinks,
    resolve_wikilink,
    slugify_heading,
)

ALLOWED_TAGS = {
    "a",
    "abbr",
    "blockquote",
    "br",
    "code",
    "dd",
    "del",
    "details",
    "div",
    "dl",
    "dt",
    "em",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "hr",
    "img",
    "ins",
    "kbd",
    "li",
    "mark",
    "ol",
    "p",
    "pre",
    "s",
    "section",
    "span",
    "strong",
    "sub",
    "summary",
    "sup",
    "table",
    "tbody",
    "td",
    "th",
    "thead",
    "tr",
    "ul",
}

ALLOWED_ATTRIBUTES: dict[str, set[str]] = {
    "a": {"href", "title", "class"},
    "code": {"class"},
    "div": {"class", "id"},
    "h1": {"id"},
    "h2": {"id"},
    "h3": {"id"},
    "h4": {"id"},
    "h5": {"id"},
    "h6": {"id"},
    "img": {"src", "alt", "title"},
    "pre": {"class"},
    "section": {"class", "id"},
    "span": {"class", "title"},
    "td": {"align"},
    "th": {"align"},
}

ALLOWED_URL_SCHEMES = {"http", "https", "mailto"}

_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_H1_RE = re.compile(r"^#\s+(.+?)\s*#*\s*$")
_HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}


@dataclass(frozen=True)
class TocItem:
    """A single heading entry in a note's table of contents."""

    level: int
    text: str
    slug: str


@dataclass
class ParsedNote:
    """Structured representation of a parsed Markdown note."""

    title: str
    tags: list[str]
    created_at: str | None
    updated_at: str | None
    metadata: dict[str, Any]
    body: str
    word_count: int
    frontmatter_valid: bool = True
    frontmatter_error: str | None = None


class _HeadingAnchorTreeprocessor(Treeprocessor):
    """Assign deterministic unique IDs to Markdown headings and record TOC entries."""

    def __init__(self, md: markdown.Markdown, toc_out: list[TocItem]) -> None:
        super().__init__(md)
        self.toc_out = toc_out

    def run(self, root: etree.Element) -> None:
        allocator = HeadingSlugAllocator()
        for elem in root.iter():
            if elem.tag in _HEADING_TAGS:
                text = "".join(elem.itertext()).strip()
                slug = allocator.allocate(text)
                elem.set("id", slug)
                level = int(elem.tag[1])
                self.toc_out.append(TocItem(level=level, text=text, slug=slug))


class _HeadingAnchorExtension(Extension):
    """Markdown extension attaching deterministic heading anchors and collecting TOC."""

    def __init__(self, toc_out: list[TocItem]) -> None:
        super().__init__()
        self.toc_out = toc_out

    def extendMarkdown(self, md: markdown.Markdown) -> None:
        md.treeprocessors.register(
            _HeadingAnchorTreeprocessor(md, self.toc_out),
            "deterministic_heading_anchors",
            5,
        )


def _normalize_scalar_date(value: Any) -> str | None:
    """Convert YAML date/datetime/scalar values into clean ISO strings."""
    if value is None:
        return None
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    text = str(value).strip()
    return text or None


def normalize_tags(raw_tags: Any) -> list[str]:
    """Normalize tags to deduplicated lowercase strings preserving order."""
    if raw_tags is None:
        return []
    if isinstance(raw_tags, str):
        items = [part.strip() for part in raw_tags.split(",")]
    elif isinstance(raw_tags, (list, tuple, set)):
        items = [str(item).strip() for item in raw_tags if item is not None]
    else:
        items = [str(raw_tags).strip()]

    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        norm = item.lower()
        if norm and norm not in seen:
            seen.add(norm)
            result.append(norm)
    return result


def split_frontmatter(raw_text: str) -> tuple[dict[str, Any], str, bool, str | None]:
    """Split optional YAML frontmatter from Markdown body without crashing on errors."""
    text = raw_text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if not text.startswith("---\n") and text != "---":
        return {}, text, True, None

    lines = text.split("\n")
    closing_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            closing_idx = idx
            break

    if closing_idx is None:
        return {}, text, True, None

    yaml_block = "\n".join(lines[1:closing_idx])
    body = "\n".join(lines[closing_idx + 1 :]).lstrip("\n")

    if not yaml_block.strip():
        return {}, body, True, None

    try:
        loaded = yaml.safe_load(yaml_block)
    except yaml.YAMLError as exc:
        return {}, body, False, f"Malformed YAML frontmatter: {exc}"

    if loaded is None:
        return {}, body, True, None
    if not isinstance(loaded, dict):
        return {}, body, False, "Frontmatter must be a YAML mapping"

    return dict(loaded), body, True, None


def extract_fallback_title(body: str, rel_path: str | None = None) -> str:
    """Extract the first H1 heading outside fenced code blocks, or fallback to filename."""
    in_fence = False
    fence_char = ""
    fence_len = 0

    for line in body.splitlines():
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                continue
            elif marker[0] == fence_char and len(marker) >= fence_len and line.strip() == marker:
                in_fence = False
                continue

        if not in_fence:
            h1_match = _H1_RE.match(line)
            if h1_match:
                candidate = h1_match.group(1).strip()
                if candidate:
                    return candidate

    if rel_path:
        return Path(rel_path).stem
    return "Untitled"


def count_words(text: str) -> int:
    """Count whitespace-delimited words in note body."""
    return len(re.findall(r"\S+", text))


def parse_note(raw_text: str, rel_path: str | None = None) -> ParsedNote:
    """Parse raw Markdown note text into structured metadata, body, and stats."""
    metadata, body, fm_valid, fm_error = split_frontmatter(raw_text)

    raw_title = metadata.get("title")
    title = str(raw_title).strip() if raw_title is not None else ""
    if not title:
        title = extract_fallback_title(body, rel_path=rel_path)

    tags = normalize_tags(metadata.get("tags"))
    created_at = _normalize_scalar_date(metadata.get("created"))
    updated_at = _normalize_scalar_date(metadata.get("updated"))

    return ParsedNote(
        title=title,
        tags=tags,
        created_at=created_at,
        updated_at=updated_at,
        metadata=metadata,
        body=body,
        word_count=count_words(body),
        frontmatter_valid=fm_valid,
        frontmatter_error=fm_error,
    )


def dump_note(metadata: dict[str, Any], body: str) -> str:
    """Serialize metadata dict and Markdown body back into a UTF-8 note string."""
    clean_body = body.replace("\r\n", "\n").replace("\r", "\n")
    if not metadata:
        return clean_body
    yaml_text = yaml.safe_dump(metadata, sort_keys=False, allow_unicode=True).strip()
    if clean_body:
        return f"---\n{yaml_text}\n---\n\n{clean_body.lstrip()}"
    return f"---\n{yaml_text}\n---\n"


def sanitize_html(raw_html: str) -> str:
    """Sanitize rendered HTML with nh3 to prevent XSS."""
    return nh3.clean(
        raw_html,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        url_schemes=ALLOWED_URL_SCHEMES,
        link_rel="noopener noreferrer",
    )


def _default_link_url(target_path: str, heading: str | None) -> str:
    """Build default web URL for a resolved wikilink."""
    url = "/note/" + quote(target_path, safe="/")
    if heading:
        url += "#" + slugify_heading(heading)
    return url


def _render_wikilinks_in_prose(
    body: str,
    all_rel_paths: list[str] | None,
    source_rel_path: str | None,
    url_builder: Callable[[str, str | None], str] | None = None,
) -> str:
    """Replace prose [[wikilinks]] with safe HTML links/badges without touching code blocks."""
    if all_rel_paths is None:
        return body

    matches = extract_wikilinks(body, skip_frontmatter=False)
    if not matches:
        return body

    build_url = url_builder or _default_link_url
    chunks: list[str] = []
    cursor = 0

    for match in matches:
        chunks.append(body[cursor:match.start])
        chunks.append(_wikilink_to_html(match, all_rel_paths, source_rel_path, build_url))
        cursor = match.end

    chunks.append(body[cursor:])
    return "".join(chunks)


def _wikilink_to_html(
    match: WikilinkMatch,
    all_rel_paths: list[str],
    source_rel_path: str | None,
    build_url: Callable[[str, str | None], str],
) -> str:
    """Convert a single WikilinkMatch to an HTML anchor or status span."""
    resolved = resolve_wikilink(
        match.target_raw,
        all_rel_paths,
        source_rel_path=source_rel_path,
        heading=match.heading,
    )
    if match.alias:
        label = match.alias
    elif match.target_raw and match.heading:
        label = f"{match.target_raw}#{match.heading}"
    elif match.heading:
        label = f"#{match.heading}"
    else:
        label = match.target_raw

    safe_label = html.escape(label)
    if resolved.status == "resolved" and resolved.target_path:
        href = build_url(resolved.target_path, match.heading)
        if href:
            return f'<a href="{html.escape(href, quote=True)}" class="wikilink">{safe_label}</a>'
        return f'<span class="wikilink wikilink-unexported" title="Not included in export">{safe_label}</span>'

    if resolved.status == "ambiguous":
        cands = html.escape(", ".join(resolved.candidates), quote=True)
        return (
            f'<span class="wikilink wikilink-ambiguous" title="Ambiguous link: {cands}">'
            f"{safe_label}</span>"
        )

    return f'<span class="wikilink wikilink-broken" title="Broken link: target not found">{safe_label}</span>'


def _transform_flashcard_blocks(body: str) -> str:
    """Convert fenced :::flashcard blocks outside code fences into clean HTML callouts."""
    lines = body.splitlines()
    out_lines: list[str] = []
    in_code_fence = False
    code_char = ""
    code_len = 0
    in_card = False
    card_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        fence_match = _FENCE_RE.match(line)
        if not in_card:
            if not in_code_fence and fence_match:
                marker = fence_match.group(1)
                in_code_fence = True
                code_char = marker[0]
                code_len = len(marker)
                out_lines.append(line)
                continue
            if in_code_fence:
                if stripped and set(stripped) == {code_char} and len(stripped) >= code_len:
                    in_code_fence = False
                out_lines.append(line)
                continue

            if stripped == ":::flashcard":
                in_card = True
                card_lines = []
            else:
                out_lines.append(line)
        else:
            if stripped == ":::":
                out_lines.append(_render_flashcard_html(card_lines))
                in_card = False
                card_lines = []
            else:
                card_lines.append(line)

    if in_card:
        out_lines.extend([":::flashcard", *card_lines])

    return "\n".join(out_lines)


def _render_flashcard_html(card_lines: list[str]) -> str:
    """Format a single flashcard block into a self-contained HTML widget."""
    q_parts: list[str] = []
    a_parts: list[str] = []
    section: str | None = None

    for line in card_lines:
        stripped = line.strip()
        if stripped.startswith("Q:") or stripped.startswith("Front:"):
            section = "q"
            rest = stripped.split(":", 1)[1].strip()
            if rest:
                q_parts.append(rest)
        elif stripped.startswith("A:") or stripped.startswith("Back:"):
            section = "a"
            rest = stripped.split(":", 1)[1].strip()
            if rest:
                a_parts.append(rest)
        elif section == "q":
            q_parts.append(stripped)
        elif section == "a":
            a_parts.append(stripped)

    q_text = html.escape(" ".join(q_parts).strip())
    a_text = html.escape(" ".join(a_parts).strip())
    return (
        '<div class="flashcard-callout">'
        '<div class="flashcard-badge">Flashcard</div>'
        f'<div class="flashcard-q"><strong>Q:</strong> {q_text}</div>'
        f'<details class="flashcard-a"><summary>Show Answer</summary><p>{a_text}</p></details>'
        "</div>"
    )


def render_markdown_with_toc(
    body: str,
    all_rel_paths: list[str] | None = None,
    source_rel_path: str | None = None,
    url_builder: Callable[[str, str | None], str] | None = None,
) -> tuple[str, list[TocItem]]:
    """Render Markdown to sanitized HTML along with deterministic TOC headings."""
    normalized = body.replace("\r\n", "\n").replace("\r", "\n")
    with_cards = _transform_flashcard_blocks(normalized)
    with_links = _render_wikilinks_in_prose(
        with_cards,
        all_rel_paths=all_rel_paths,
        source_rel_path=source_rel_path,
        url_builder=url_builder,
    )

    toc_items: list[TocItem] = []
    md = markdown.Markdown(
        extensions=[
            "fenced_code",
            "tables",
            "codehilite",
            _HeadingAnchorExtension(toc_items),
        ],
        extension_configs={
            "codehilite": {
                "guess_lang": False,
                "css_class": "highlight",
            }
        },
    )
    raw_html = md.convert(with_links)
    return sanitize_html(raw_html), toc_items


def render_markdown(
    body: str,
    all_rel_paths: list[str] | None = None,
    source_rel_path: str | None = None,
) -> str:
    """Render Markdown to sanitized HTML using fenced code, tables, and codehilite."""
    rendered_html, _toc = render_markdown_with_toc(
        body,
        all_rel_paths=all_rel_paths,
        source_rel_path=source_rel_path,
    )
    return rendered_html
