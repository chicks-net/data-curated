#!/usr/bin/env python3
"""
Count pages in the scanned PDFs recorded in pdfs.db.

Drive metadata has no page-count field, so the only reliable way to learn
how many pages each PDF has is to read the PDF itself. This script
downloads each PDF to a throwaway temp file (via ``gog drive download``),
counts its pages with pypdf, stores the count, and deletes the download
immediately — no contents are ever persisted. fetch-pdfs.py stays
metadata-only; this is the one deliberately scoped step past that limit
(the README documents it).

The database is the cache:

- rows are keyed by file id; ``md5_checksum`` records the Drive checksum that was counted, so unchanged files are never re-downloaded
- transient failures (download errors) store ``NULL`` md5 and are retried automatically on the next run, so they self-heal
- unparseable or encrypted PDFs record their checksum and a ``status`` instead of a page count; ``--retry-errors`` re-attempts them on demand

Run with: uv run count-pages.py (uv auto-installs pypdf via the inline
script metadata), or `just count-pdf-pages`. Re-runs are incremental.

Setup (one-time): brew install openclaw/tap/gogcli && gog auth setup
"""

# /// script
# dependencies = ["pypdf"]
# ///

import argparse
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Sequence

SCRIPT_DIR = Path(__file__).parent
DB_PATH = SCRIPT_DIR / "pdfs.db"

# Keep the error column readable; pypdf messages are short but bounded.
MAX_ERROR_LEN = 200

STATUS_OK = "ok"
STATUS_ENCRYPTED = "encrypted"
STATUS_UNPARSEABLE = "unparseable"
# Transient failure (e.g. a download error): retried automatically on
# the next run via the NULL-md5 rule, so it gets its own status.
STATUS_ERROR = "error"


class GogError(RuntimeError):
    """Raised when a gog command fails."""


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------


def create_page_counts_table() -> None:
    """Create the page_counts table if it doesn't already exist."""
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS page_counts (
                file_id TEXT PRIMARY KEY,
                page_count INTEGER,
                status TEXT,
                error TEXT,
                md5_checksum TEXT,
                counted_at TEXT
            )
            """
        )
        conn.commit()


def ensure_database_ready() -> None:
    """Exit with guidance when pdfs.db or its files table is missing."""
    if not DB_PATH.exists():
        print(
            "Error: database not found: " + str(DB_PATH) + "\n"
            "Run 'just fetch-pdf-metadata' (or uv run fetch-pdfs.py) first.",
            file=sys.stderr,
        )
        sys.exit(2)
    with sqlite3.connect(DB_PATH) as conn:
        has_files = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='files'"
        ).fetchone()
    if has_files is None:
        print(
            "Error: 'files' table not found in " + str(DB_PATH) + "\n"
            "Run 'just fetch-pdf-metadata' first to populate file metadata.",
            file=sys.stderr,
        )
        sys.exit(2)


def files_needing_counts(retry_errors: bool) -> list[dict[str, Any]]:
    """List files that need a page count, oldest-created first.

    A file needs counting when it has no page_counts row yet, when its
    Drive checksum differs from the one counted (error rows store NULL,
    so failed attempts always re-qualify), or — with retry_errors — when
    its previous attempt did not succeed. Trashed files are skipped.
    """
    query = """
        SELECT f.id, f.md5_checksum, f.size_bytes
        FROM files f
        LEFT JOIN page_counts p ON p.file_id = f.id
        WHERE f.trashed = 0
            AND (
                p.file_id IS NULL
                OR p.md5_checksum IS NOT f.md5_checksum
                OR (? AND p.status != 'ok')
            )
        ORDER BY f.created_time
    """
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(query, (1 if retry_errors else 0,)).fetchall()
    return [dict(row) for row in rows]


def counted_files_summary() -> dict[str, int]:
    """Return totals over active files for reporting: how many have a
    usable page count, their summed pages, and the active file count.
    """
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(p.page_count) AS counted,
                SUM(COALESCE(p.page_count, 0)) AS pages,
                COUNT(*) AS active
            FROM files f
            LEFT JOIN page_counts p ON p.file_id = f.id
            WHERE f.trashed = 0
            """
        ).fetchone()
        counted = row[0] or 0
        pages = row[1] or 0
        active = row[2] or 0
    return {"counted": counted, "pages": pages, "active": active}


def store_page_count(
    file_id: str,
    page_count: Optional[int],
    status: str,
    error: Optional[str],
    md5_checksum: Optional[str],
    counted_at: str,
) -> None:
    """Upsert one page_counts row (INSERT OR REPLACE keeps runs idempotent)."""
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO page_counts (
                file_id, page_count, status, error, md5_checksum, counted_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (file_id, page_count, status, error, md5_checksum, counted_at),
        )
        conn.commit()


# ---------------------------------------------------------------------------
# Page counting
# ---------------------------------------------------------------------------


def shorten_error(exc: BaseException) -> str:
    """Collapse an exception message to one bounded line for the error column."""
    text = " ".join(str(exc).split())
    if len(text) > MAX_ERROR_LEN:
        text = text[: MAX_ERROR_LEN - 3] + "..."
    return text


def ensure_pypdf_available() -> None:
    """Exit with a helpful message when pypdf is not importable.

    Checked once at startup so a missing dependency fails fast instead
    of recording a per-file error row after every download.
    """
    try:
        import pypdf  # noqa: F401  pylint: disable=unused-import
    except ImportError:
        print(
            "Error: pypdf is not installed.\n"
            "Run via: uv run count-pages.py (uv auto-installs it from\n"
            "the inline script metadata) or: pip install pypdf",
            file=sys.stderr,
        )
        sys.exit(1)


def count_pdf_pages(path: Path) -> tuple[Optional[int], str, Optional[str]]:
    """Count pages in one PDF on disk.

    Returns (page_count, status, error). pypdf is imported lazily so the
    module stays importable without it (tests that mock the counter and
    the incremental-skip logic do not need it installed).

    Encrypted files get one empty-user-password attempt, which covers the
    common permissions-only encryption; files that stay locked are
    reported as 'encrypted'. PDFs pypdf cannot parse are 'unparseable' —
    a condition of the file itself, so those rows record the checksum and
    are not retried without --retry-errors (unlike transient 'error'
    rows, which re-qualify automatically on the next run).
    """
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError(
            "pypdf is not installed. Run via 'uv run count-pages.py' "
            "(uv auto-installs it from the inline script metadata) or "
            "'pip install pypdf'."
        ) from exc

    try:
        reader = PdfReader(path)
    except Exception as exc:  # noqa: BLE001 - pypdf raises a wide range
        return None, STATUS_UNPARSEABLE, shorten_error(exc)

    if not reader.is_encrypted:
        try:
            return len(reader.pages), STATUS_OK, None
        except Exception as exc:  # noqa: BLE001
            return None, STATUS_UNPARSEABLE, shorten_error(exc)

    try:
        reader.decrypt("")
        return len(reader.pages), STATUS_OK, None
    except Exception:  # noqa: BLE001
        return None, STATUS_ENCRYPTED, None


# ---------------------------------------------------------------------------
# Download
# ---------------------------------------------------------------------------


def ensure_gog_available() -> None:
    """Exit with a helpful message when gogcli is not installed."""
    if shutil.which("gog") is None:
        print(
            "Error: gog is not installed.\n"
            "Install it with: brew install openclaw/tap/gogcli\n"
            "(other install options: https://github.com/openclaw/gogcli)\n"
            "Then authenticate once with: gog auth setup",
            file=sys.stderr,
        )
        sys.exit(1)


def gog_download(file_id: str, dest: Path) -> None:
    """Download one Drive file to dest via ``gog drive download``."""
    cmd = [
        "gog",
        "--no-input",
        "drive",
        "download",
        file_id,
        "--out",
        str(dest),
        "--overwrite",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise GogError(f"gog drive download failed (exit {proc.returncode}): {detail}")
    if not dest.exists():
        raise GogError("gog reported success but the download file is missing")


def process_file(
    row: dict[str, Any],
    tmp_dir: Path,
    counted_at: str,
) -> tuple[int, str, int]:
    """Download, count, store, and clean up one file.

    Returns (page_count, status, downloaded_bytes) where page_count is 0
    when unavailable. Failures are recorded as status rows — a broken
    download or unparseable PDF never aborts the run.
    """
    file_id: str = row["id"]
    size_bytes: int = row["size_bytes"] or 0
    dest = tmp_dir / f"{file_id}.pdf"
    try:
        gog_download(file_id, dest)
        page_count, status, error = count_pdf_pages(dest)
    except GogError as exc:
        page_count, status, error = None, STATUS_ERROR, shorten_error(exc)
    finally:
        if dest.exists():
            dest.unlink()

    # Transient failures (STATUS_ERROR, e.g. download problems) store NULL
    # md5 so the next run automatically re-attempts them; parse failures
    # are a condition of the file's checksum, so unparseable rows record
    # it and only come back with --retry-errors (like encrypted files).
    md5 = row["md5_checksum"] if status != STATUS_ERROR else None
    store_page_count(file_id, page_count, status, error, md5, counted_at)
    return page_count or 0, status, size_bytes


def human_bytes(n: float) -> str:
    """Format a byte count for progress output."""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} GB"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def run(rows: Sequence[dict[str, Any]], counted_at: str) -> dict[str, int]:
    """Count every file in rows; return a summary dict."""
    stats = {
        "counted": 0,
        "encrypted": 0,
        "unparseable": 0,
        "errors": 0,
        "pages": 0,
        "bytes": 0,
    }
    with tempfile.TemporaryDirectory(prefix="pdf-pages-") as tmp:
        tmp_dir = Path(tmp)
        for i, row in enumerate(rows, 1):
            file_id: str = row["id"]
            short_id = file_id[:8] + "..." if len(file_id) > 11 else file_id
            try:
                page_count, status, size_bytes = process_file(row, tmp_dir, counted_at)
            except Exception as exc:  # noqa: BLE001 - never abort the batch
                store_page_count(
                    file_id,
                    None,
                    STATUS_ERROR,
                    shorten_error(exc),
                    None,
                    counted_at,
                )
                status = STATUS_ERROR
                page_count, size_bytes = 0, 0

            stats["bytes"] += size_bytes
            if status == STATUS_OK:
                stats["counted"] += 1
                stats["pages"] += page_count
                print(
                    f"[{i}/{len(rows)}] {short_id}: {page_count} pages "
                    f"({human_bytes(size_bytes)} downloaded)"
                )
            elif status == STATUS_ENCRYPTED:
                stats["encrypted"] += 1
                print(f"[{i}/{len(rows)}] {short_id}: encrypted, skipped")
            elif status == STATUS_UNPARSEABLE:
                stats["unparseable"] += 1
                print(f"[{i}/{len(rows)}] {short_id}: unparseable, skipped")
            else:
                stats["errors"] += 1
                print(f"[{i}/{len(rows)}] {short_id}: failed", file=sys.stderr)
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Count pages in the scanned PDFs recorded in pdfs.db by "
            "downloading each file to a temp file (never persisted) and "
            "reading its page count. Incremental: unchanged files are "
            "never re-downloaded."
        )
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="N",
        help="Only count the first N files needing counts (smoke testing).",
    )
    parser.add_argument(
        "--retry-errors",
        action="store_true",
        help=(
            "Re-attempt encrypted and unparseable PDFs even when the "
            "file's checksum has not changed."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List what would be counted, without downloading anything.",
    )
    args = parser.parse_args()

    ensure_database_ready()
    ensure_gog_available()
    ensure_pypdf_available()
    create_page_counts_table()

    rows = files_needing_counts(retry_errors=args.retry_errors)
    total = len(rows)
    planned_bytes = sum(r["size_bytes"] or 0 for r in rows)

    if args.limit is not None:
        rows = rows[: max(0, args.limit)]

    before = counted_files_summary()

    print("PDF Page Counter")
    print("=" * 50)
    if args.retry_errors:
        print("Retry mode: re-attempting encrypted and failed counts")
    print(
        f"Files needing counts: {total} "
        f"({human_bytes(planned_bytes)} to download)"
    )
    if args.limit is not None and rows:
        print(f"Limiting this run to {len(rows)} file(s)")
    print(
        f"Already counted: {before['counted']} file(s), "
        f"{before['pages']} page(s) across {before['active']} active file(s)"
    )
    print()

    if args.dry_run:
        for row in rows:
            print(f"  {row['id']}  {human_bytes(row['size_bytes'] or 0)}")
        print()
        print("Dry run: nothing downloaded.")
        sys.exit(0)

    if not rows:
        print("Nothing to do — every active file already has a page count.")
        print("Re-run with --retry-errors to re-attempt encrypted or")
        print("unparseable files, or with 'just fetch-pdf-metadata' first")
        print("to pick up new files.")
        sys.exit(0)

    started = datetime.now(timezone.utc)
    counted_at = started.isoformat()
    stats = run(rows, counted_at)
    elapsed = (datetime.now(timezone.utc) - started).total_seconds()

    print()
    print("=" * 50)
    print(
        f"Counted {stats['counted']} file(s) totaling {stats['pages']} pages "
        f"in {elapsed:.0f}s ({human_bytes(stats['bytes'])} downloaded)"
    )
    if stats["encrypted"]:
        print(f"{stats['encrypted']} encrypted file(s) recorded (skipped)")
    if stats["unparseable"]:
        print(f"{stats['unparseable']} unparseable PDF(s) recorded (skipped)")
    if stats["errors"]:
        print(
            f"{stats['errors']} file(s) failed; they will be retried on "
            "the next run",
            file=sys.stderr,
        )
    after = counted_files_summary()
    print(
        f"Database now holds page counts for {after['counted']} of "
        f"{after['active']} active file(s) — {after['pages']} page(s) total"
    )
    print()
    print("Graph pages scanned over time with:")
    print("  just analyze-pdf-pages")

    sys.exit(1 if stats["errors"] else 0)


if __name__ == "__main__":
    main()
