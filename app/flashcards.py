"""Fenced :::flashcard parser and SM-2 spaced-repetition scheduler."""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import sqlite3
from dataclasses import dataclass
from typing import Any

_FENCE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")


@dataclass(frozen=True)
class ExtractedFlashcard:
    """A Q&A flashcard parsed from a :::flashcard block."""

    card_hash: str
    question: str
    answer: str


def _parse_qa_block(lines: list[str]) -> ExtractedFlashcard | None:
    """Parse Q: and A: sections from inside a :::flashcard block."""
    q_lines: list[str] = []
    a_lines: list[str] = []
    section: str | None = None

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("Q:") or stripped.startswith("Front:"):
            section = "q"
            rest = stripped.split(":", 1)[1].strip()
            if rest:
                q_lines.append(rest)
        elif stripped.startswith("A:") or stripped.startswith("Back:"):
            section = "a"
            rest = stripped.split(":", 1)[1].strip()
            if rest:
                a_lines.append(rest)
        elif section == "q":
            q_lines.append(line.rstrip())
        elif section == "a":
            a_lines.append(line.rstrip())

    question = "\n".join(q_lines).strip()
    answer = "\n".join(a_lines).strip()
    if not question or not answer:
        return None

    digest = hashlib.sha256(f"{question}\n---\n{answer}".encode("utf-8")).hexdigest()
    return ExtractedFlashcard(card_hash=digest, question=question, answer=answer)


def extract_flashcards(body: str) -> list[ExtractedFlashcard]:
    """Extract :::flashcard blocks from Markdown body outside fenced code blocks."""
    lines = body.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    cards: list[ExtractedFlashcard] = []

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
                continue
            if in_code_fence:
                if stripped and set(stripped) == {code_char} and len(stripped) >= code_len:
                    in_code_fence = False
                continue

            if stripped == ":::flashcard":
                in_card = True
                card_lines = []
        else:
            if stripped == ":::":
                parsed = _parse_qa_block(card_lines)
                if parsed is not None:
                    cards.append(parsed)
                in_card = False
                card_lines = []
            else:
                card_lines.append(line)

    return cards


def sync_note_flashcards(
    conn: sqlite3.Connection,
    note_id: int,
    cards: list[ExtractedFlashcard],
    today: dt.date | None = None,
) -> None:
    """Sync extracted flashcards for a note while preserving SM-2 state on unchanged cards."""
    review_day = (today or dt.date.today()).isoformat()
    existing = conn.execute(
        "SELECT id, card_hash FROM flashcards WHERE note_id = ?",
        (note_id,),
    ).fetchall()
    existing_hashes = {row["card_hash"]: row["id"] for row in existing}
    new_hashes = {card.card_hash for card in cards}

    for card_hash, card_id in existing_hashes.items():
        if card_hash not in new_hashes:
            conn.execute("DELETE FROM flashcards WHERE id = ?", (card_id,))

    for card in cards:
        if card.card_hash in existing_hashes:
            conn.execute(
                "UPDATE flashcards SET question = ?, answer = ? WHERE id = ?",
                (card.question, card.answer, existing_hashes[card.card_hash]),
            )
        else:
            conn.execute(
                """
                INSERT INTO flashcards(note_id, card_hash, question, answer, due_date)
                VALUES (?, ?, ?, ?, ?)
                """,
                (note_id, card.card_hash, card.question, card.answer, review_day),
            )


def apply_sm2(
    repetitions: int,
    interval_days: int,
    ease_factor: float,
    quality: int,
    today: dt.date | None = None,
) -> tuple[int, int, float, str]:
    """Compute next (repetitions, interval_days, ease_factor, due_date) via SM-2."""
    if quality < 0 or quality > 5:
        raise ValueError("SM-2 quality rating must be between 0 and 5.")

    if quality < 3:
        new_reps = 0
        new_interval = 1
    else:
        if repetitions == 0:
            new_interval = 1
        elif repetitions == 1:
            new_interval = 6
        else:
            new_interval = max(1, round(interval_days * ease_factor))
        new_reps = repetitions + 1

    new_ef = ease_factor + (0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02))
    new_ef = round(max(1.3, new_ef), 4)

    base_date = today or dt.date.today()
    next_due = (base_date + dt.timedelta(days=new_interval)).isoformat()
    return new_reps, new_interval, new_ef, next_due


def review_flashcard(
    conn: sqlite3.Connection,
    card_id: int,
    quality: int,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """Apply an SM-2 review rating to a flashcard and persist updated scheduling."""
    row = conn.execute("SELECT * FROM flashcards WHERE id = ?", (card_id,)).fetchone()
    if row is None:
        raise KeyError(f"Flashcard not found: {card_id}")

    new_reps, new_interval, new_ef, next_due = apply_sm2(
        row["repetitions"],
        row["interval_days"],
        row["ease_factor"],
        quality,
        today=today,
    )
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")

    with conn:
        conn.execute(
            """
            UPDATE flashcards
            SET repetitions = ?, interval_days = ?, ease_factor = ?, due_date = ?, last_reviewed_at = ?
            WHERE id = ?
            """,
            (new_reps, new_interval, new_ef, next_due, now_iso, card_id),
        )

    updated = conn.execute(
        """
        SELECT f.*, n.rel_path AS note_rel_path, n.title AS note_title
        FROM flashcards f
        JOIN notes n ON n.id = f.note_id
        WHERE f.id = ?
        """,
        (card_id,),
    ).fetchone()
    return dict(updated)


def get_due_flashcards(conn: sqlite3.Connection, today: dt.date | None = None) -> list[dict[str, Any]]:
    """Return flashcards due on or before today."""
    cutoff = (today or dt.date.today()).isoformat()
    rows = conn.execute(
        """
        SELECT f.*, n.rel_path AS note_rel_path, n.title AS note_title
        FROM flashcards f
        JOIN notes n ON n.id = f.note_id
        WHERE f.due_date <= ?
        ORDER BY f.due_date ASC, f.id ASC
        """,
        (cutoff,),
    ).fetchall()
    return [dict(r) for r in rows]


def list_all_flashcards(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all flashcards across the vault."""
    rows = conn.execute(
        """
        SELECT f.*, n.rel_path AS note_rel_path, n.title AS note_title
        FROM flashcards f
        JOIN notes n ON n.id = f.note_id
        ORDER BY f.due_date ASC, n.title ASC, f.id ASC
        """
    ).fetchall()
    return [dict(r) for r in rows]
