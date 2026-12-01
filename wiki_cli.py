"""Headless CLI utility for reindexing, link audits, refactoring renames, and static HTML export."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.config import get_settings
from app.db import db_session, init_db
from app.exporter import export_to_directory, export_to_zip_bytes
from app.health import get_vault_health
from app.indexer import sync_vault
from app.refactoring import rename_note


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wiki_cli.py",
        description="Engineering Wiki headless CLI for indexing, link checks, refactoring, and export.",
    )
    parser.add_argument("--vault", default=None, help="Path to Markdown vault (default: WIKI_VAULT_DIR)")
    parser.add_argument("--db", default=None, help="Path to SQLite index (default: WIKI_DB_PATH)")

    sub = parser.add_subparsers(dest="command", required=True)

    p_reindex = sub.add_parser("reindex", help="Scan vault and synchronize SQLite FTS5 index.")
    p_reindex.add_argument("--force", action="store_true", help="Force re-parse all notes.")

    sub.add_parser("check-links", help="Audit broken/ambiguous wikilinks and orphan notes.")

    p_rename = sub.add_parser("rename", help="Rename/move a note and rewrite incoming wikilinks.")
    p_rename.add_argument("old_path", help="Current relative path inside vault (e.g. Target.md)")
    p_rename.add_argument("new_path", help="Destination relative path (e.g. guides/NewTarget.md)")

    p_export = sub.add_parser("export-html", help="Export vault or tag subset as static HTML or ZIP.")
    p_export.add_argument("output", help="Output directory path (or .zip path when --zip is set)")
    p_export.add_argument("--tag", default=None, help="Only export notes matching this tag")
    p_export.add_argument("--zip", action="store_true", help="Write a self-contained .zip archive")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    settings = get_settings(vault_dir=args.vault, db_path=args.db)

    with db_session(settings.db_path) as conn:
        init_db(conn)

        if args.command == "reindex":
            stats = sync_vault(conn, settings.vault_dir, force=args.force)
            print(
                f"Reindex complete: scanned={stats.scanned} added={stats.added} "
                f"updated={stats.updated} unchanged={stats.unchanged} deleted={stats.deleted}"
            )
            return 0

        if args.command == "check-links":
            sync_vault(conn, settings.vault_dir)
            health = get_vault_health(conn, settings.vault_dir)
            summary = health["summary"]
            print(
                f"Vault Health: notes={summary['total_notes']} links={summary['total_links']} "
                f"resolved={summary['resolved_links']} broken={summary['broken_links']} "
                f"ambiguous={summary['ambiguous_links']} orphans={summary['orphan_notes']}"
            )
            for item in health["broken_links"]:
                print(
                    f"  BROKEN    {item['source_path']}:{item['line_number']} -> [[{item['target_raw']}]]",
                    file=sys.stderr,
                )
            for item in health["ambiguous_links"]:
                cands = ", ".join(item["candidates"])
                print(
                    f"  AMBIGUOUS {item['source_path']}:{item['line_number']} -> "
                    f"[[{item['target_raw']}]] (candidates: {cands})",
                    file=sys.stderr,
                )
            for item in health["orphan_notes"]:
                print(f"  ORPHAN    {item['rel_path']} ({item['title']})")

            if summary["broken_links"] > 0 or summary["ambiguous_links"] > 0:
                return 1
            return 0

        if args.command == "rename":
            try:
                sync_vault(conn, settings.vault_dir)
                result = rename_note(conn, settings.vault_dir, args.old_path, args.new_path)
            except Exception as exc:
                print(f"Rename failed: {exc}", file=sys.stderr)
                return 1
            print(
                f"Renamed {result.old_path} -> {result.new_path} "
                f"(files_updated={result.files_updated}, links_rewritten={result.links_rewritten})"
            )
            return 0

        if args.command == "export-html":
            sync_vault(conn, settings.vault_dir)
            out_path = Path(args.output).expanduser().resolve()
            if args.zip or str(out_path).lower().endswith(".zip"):
                zip_bytes, count = export_to_zip_bytes(conn, settings.vault_dir, tag=args.tag)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(zip_bytes)
                print(f"Exported {count} note(s) to ZIP archive: {out_path}")
            else:
                dest_dir, count = export_to_directory(conn, settings.vault_dir, out_path, tag=args.tag)
                print(f"Exported {count} note(s) to static HTML directory: {dest_dir}")
            return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
