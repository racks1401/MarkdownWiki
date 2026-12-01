"""Note templates loader from _templates/ and frontmatter schema validator."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from app.parser import ParsedNote


def list_note_templates(vault_dir: Path) -> list[dict[str, str]]:
    """Discover reusable Markdown templates inside <vault_dir>/_templates/."""
    templates_dir = vault_dir / "_templates"
    if not templates_dir.is_dir():
        return []

    templates: list[dict[str, str]] = []
    for path in sorted(templates_dir.glob("*.md")):
        if not path.is_file() or path.name.startswith("."):
            continue
        label = path.stem.replace("-", " ").replace("_", " ").title()
        templates.append({"name": path.stem, "filename": path.name, "label": label})
    return templates


def load_note_template(vault_dir: Path, template_name: str, title: str | None = None) -> str:
    """Load a template by stem or filename and expand {{date}} and {{title}} placeholders."""
    clean = template_name.strip().replace("\\", "/")
    if not clean or "/" in clean or ".." in clean or clean.startswith("."):
        raise ValueError("Invalid template name.")

    filename = clean if clean.lower().endswith(".md") else f"{clean}.md"
    templates_dir = (vault_dir / "_templates").resolve()
    target = (templates_dir / filename).resolve()
    if not target.is_relative_to(templates_dir) or not target.is_file():
        raise FileNotFoundError(f"Template not found: {template_name}")

    raw = target.read_text(encoding="utf-8")
    today = dt.date.today().isoformat()
    resolved_title = (title or "New Engineering Note").strip()
    return raw.replace("{{date}}", today).replace("{{title}}", resolved_title)


def validate_frontmatter_schema(parsed: ParsedNote) -> list[str]:
    """Validate frontmatter against standard engineering wiki schema rules."""
    issues: list[str] = []
    if not parsed.frontmatter_valid:
        issues.append(parsed.frontmatter_error or "Invalid YAML frontmatter.")
        return issues

    meta: dict[str, Any] = parsed.metadata
    if not meta:
        issues.append("Missing YAML frontmatter block.")
        return issues

    if not str(meta.get("title", "")).strip():
        issues.append("Missing required frontmatter field: 'title'.")

    raw_tags = meta.get("tags")
    if raw_tags is None or not isinstance(raw_tags, list) or len(raw_tags) == 0:
        issues.append("Frontmatter 'tags' must be a non-empty YAML list.")

    raw_created = meta.get("created")
    if raw_created is None or not str(raw_created).strip():
        issues.append("Missing required frontmatter field: 'created' (YYYY-MM-DD).")
    else:
        try:
            dt.date.fromisoformat(str(parsed.created_at or raw_created).strip())
        except ValueError:
            issues.append(f"Invalid 'created' date format: {raw_created!r} (expected YYYY-MM-DD).")

    return issues
