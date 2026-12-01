"""Frontmatter parsing, fallback title extraction, and sanitized Markdown rendering."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import markdown
import nh3
import yaml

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


def render_markdown(body: str) -> str:
    """Render Markdown to sanitized HTML using fenced code, tables, and codehilite."""
    normalized = body.replace("\r\n", "\n").replace("\r", "\n")
    md = markdown.Markdown(
        extensions=["fenced_code", "tables", "codehilite"],
        extension_configs={
            "codehilite": {
                "guess_lang": False,
                "css_class": "highlight",
            }
        },
    )
    raw_html = md.convert(normalized)
    return sanitize_html(raw_html)
