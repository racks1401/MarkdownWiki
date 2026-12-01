"""Code-aware [[wikilink]] extraction, resolution, rewriting, and heading slugging."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

_FENCE_OPEN_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
_WIKILINK_RE = re.compile(r"(?<!\\)\[\[([^\]\n]+?)\]\]")


@dataclass(frozen=True)
class WikilinkMatch:
    """A parsed [[wikilink]] occurrence located in prose outside code blocks."""

    start: int
    end: int
    line_number: int
    raw_text: str
    target_raw: str
    heading: str | None
    alias: str | None


@dataclass(frozen=True)
class ResolvedWikilink:
    """Resolution result for a wikilink target."""

    status: str  # 'resolved' | 'broken' | 'ambiguous'
    target_path: str | None
    candidates: tuple[str, ...]


def slugify_heading(text: str) -> str:
    """Generate a deterministic URL-safe slug from heading text."""
    lowered = text.strip().lower()
    cleaned = re.sub(r"[^\w\s-]", "", lowered)
    collapsed = re.sub(r"[\s_]+", "-", cleaned)
    collapsed = re.sub(r"-+", "-", collapsed).strip("-")
    return collapsed or "section"


class HeadingSlugAllocator:
    """Allocate unique heading slugs within a single document (-2, -3 for duplicates)."""

    def __init__(self) -> None:
        self._counts: dict[str, int] = {}

    def allocate(self, heading_text: str) -> str:
        base = slugify_heading(heading_text)
        count = self._counts.get(base, 0) + 1
        self._counts[base] = count
        if count == 1:
            return base
        return f"{base}-{count}"


def _parse_wikilink_inner(inner: str) -> tuple[str, str | None, str | None] | None:
    """Parse inner text of [[...]] into (target_raw, heading, alias)."""
    if not inner or not inner.strip():
        return None
    if "|" in inner:
        ref_part, alias_part = inner.split("|", 1)
        alias = alias_part.strip() or None
    else:
        ref_part = inner
        alias = None

    if "#" in ref_part:
        target_part, heading_part = ref_part.split("#", 1)
        target_raw = target_part.strip()
        heading = heading_part.strip() or None
    else:
        target_raw = ref_part.strip()
        heading = None

    if not target_raw and not heading:
        return None
    return target_raw, heading, alias


def _find_prose_ranges_in_line(line: str, line_offset: int) -> list[tuple[int, int]]:
    """Return character offset ranges within a single line that are outside inline code spans."""
    ranges: list[tuple[int, int]] = []
    n = len(line)
    idx = 0
    prose_start = 0

    while idx < n:
        if line[idx] == "`":
            tick_end = idx
            while tick_end < n and line[tick_end] == "`":
                tick_end += 1
            tick_len = tick_end - idx

            # Look for a matching run of exactly tick_len backticks on this line
            search_pos = tick_end
            close_idx = -1
            while search_pos < n:
                if line[search_pos] == "`":
                    run_end = search_pos
                    while run_end < n and line[run_end] == "`":
                        run_end += 1
                    if run_end - search_pos == tick_len:
                        close_idx = run_end
                        break
                    search_pos = run_end
                else:
                    search_pos += 1

            if close_idx != -1:
                if idx > prose_start:
                    ranges.append((line_offset + prose_start, line_offset + idx))
                idx = close_idx
                prose_start = idx
                continue
            else:
                idx = tick_end
                continue
        idx += 1

    if prose_start < n:
        ranges.append((line_offset + prose_start, line_offset + n))
    return ranges


def extract_wikilinks(raw_text: str, skip_frontmatter: bool = True) -> list[WikilinkMatch]:
    """Extract all [[wikilinks]] in prose, skipping frontmatter, fenced blocks, and inline code."""
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.splitlines(keepends=True)

    matches: list[WikilinkMatch] = []
    offset = 0
    start_line_idx = 0

    if skip_frontmatter and lines and lines[0].rstrip("\n") == "---":
        for i in range(1, len(lines)):
            if lines[i].rstrip("\n").strip() == "---":
                offset = sum(len(l) for l in lines[: i + 1])
                start_line_idx = i + 1
                break

    in_fence = False
    fence_char = ""
    fence_len = 0

    for line_idx in range(start_line_idx, len(lines)):
        line = lines[line_idx]
        line_no_nl = line.rstrip("\n")
        line_num = line_idx + 1

        fence_match = _FENCE_OPEN_RE.match(line_no_nl)
        if not in_fence:
            if fence_match:
                marker = fence_match.group(1)
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                offset += len(line)
                continue
        else:
            stripped = line_no_nl.strip()
            if (
                stripped
                and set(stripped) == {fence_char}
                and len(stripped) >= fence_len
            ):
                in_fence = False
            offset += len(line)
            continue

        for seg_start, seg_end in _find_prose_ranges_in_line(line_no_nl, offset):
            segment = text[seg_start:seg_end]
            for m in _WIKILINK_RE.finditer(segment):
                parsed = _parse_wikilink_inner(m.group(1))
                if parsed is None:
                    continue
                target_raw, heading, alias = parsed
                matches.append(
                    WikilinkMatch(
                        start=seg_start + m.start(),
                        end=seg_start + m.end(),
                        line_number=line_num,
                        raw_text=m.group(0),
                        target_raw=target_raw,
                        heading=heading,
                        alias=alias,
                    )
                )

        offset += len(line)

    return matches


def resolve_wikilink(
    target_raw: str,
    all_rel_paths: list[str],
    source_rel_path: str | None = None,
    heading: str | None = None,
) -> ResolvedWikilink:
    """Resolve a wikilink target by priority: exact path -> unique basename -> ambiguous/broken."""
    if not target_raw and heading and source_rel_path:
        return ResolvedWikilink(
            status="resolved",
            target_path=source_rel_path,
            candidates=(source_rel_path,),
        )

    cleaned = target_raw.strip().replace("\\", "/").lstrip("/")
    if cleaned.startswith("./"):
        cleaned = cleaned[2:]

    if not cleaned:
        return ResolvedWikilink(status="broken", target_path=None, candidates=())

    # 1. Exact relative path match
    candidate_rel = cleaned if cleaned.lower().endswith(".md") else f"{cleaned}.md"
    exact_set = set(all_rel_paths)
    if candidate_rel in exact_set:
        return ResolvedWikilink(status="resolved", target_path=candidate_rel, candidates=(candidate_rel,))

    lower_map = {p.lower(): p for p in all_rel_paths}
    if candidate_rel.lower() in lower_map:
        matched = lower_map[candidate_rel.lower()]
        return ResolvedWikilink(status="resolved", target_path=matched, candidates=(matched,))

    # 2. Basename match (only when target has no folder separator)
    if "/" not in cleaned:
        stem_target = Path(candidate_rel).stem.lower()
        basename_matches = sorted(
            p for p in all_rel_paths if Path(p).stem.lower() == stem_target
        )
        if len(basename_matches) == 1:
            return ResolvedWikilink(
                status="resolved",
                target_path=basename_matches[0],
                candidates=(basename_matches[0],),
            )
        if len(basename_matches) > 1:
            return ResolvedWikilink(
                status="ambiguous",
                target_path=None,
                candidates=tuple(basename_matches),
            )

    return ResolvedWikilink(status="broken", target_path=None, candidates=())


def rewrite_prose_wikilinks(
    raw_text: str,
    replacer: Callable[[WikilinkMatch], str | None],
    skip_frontmatter: bool = True,
) -> tuple[str, int]:
    """Rewrite matching prose [[wikilinks]] without touching code blocks or inline code."""
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    matches = extract_wikilinks(text, skip_frontmatter=skip_frontmatter)
    if not matches:
        return text, 0

    chunks: list[str] = []
    cursor = 0
    changes = 0

    for match in matches:
        replacement = replacer(match)
        if replacement is not None and replacement != match.raw_text:
            chunks.append(text[cursor:match.start])
            chunks.append(replacement)
            cursor = match.end
            changes += 1

    if changes == 0:
        return text, 0

    chunks.append(text[cursor:])
    return "".join(chunks), changes
