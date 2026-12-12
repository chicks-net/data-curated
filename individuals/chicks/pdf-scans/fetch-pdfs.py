#!/usr/bin/env python3
"""
Fetch metadata for scanned PDFs in Google Drive and store it in a SQLite
database.

Drive access goes through gogcli (``gog drive ls``). Only file-level
metadata is collected — no PDF contents are downloaded, no OCR is performed.
Re-runs are idempotent via ``INSERT OR REPLACE``.

Filenames and folder names are stored as SHA-256 hashes (``name_hash``),
never in cleartext: scanned-PDF names are frequently personally identifying,
and the database is committed to this public repository. Last-modifying-user
names and emails are hashed for the same reason; the free-text ``description``
field is not collected at all.

Setup (one-time):

1. ``brew install openclaw/tap/gogcli``
2. ``gog auth setup`` (guided Google Cloud / OAuth client / account flow)

See ``README.md`` for full details.
"""

import argparse
import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

SCRIPT_DIR = Path(__file__).parent
DB_PATH = SCRIPT_DIR / "pdfs.db"
CONFIG_PATH = SCRIPT_DIR / "config.toml"

# The Drive API returns at most 1000 items per page; gog passes --max
# straight through as the API pageSize.
PAGE_SIZE = 1000

# Safety valve so a broken pagination loop cannot run forever.
MAX_PAGES = 500

FOLDER_MIMETYPE = "application/vnd.google-apps.folder"
PDF_MIMETYPE = "application/pdf"

# Fields requested for each file resource. Keeps payloads small.
FILE_FIELDS = ",".join(
    [
        "id",
        "name",
        "mimeType",
        "size",
        "createdTime",
        "modifiedTime",
        "trashed",
        "trashedTime",
        "parents",
        "lastModifyingUser(displayName,emailAddress)",
        "webViewLink",
        "webContentLink",
        "md5Checksum",
        "starred",
    ]
)

FOLDER_FIELDS = ",".join(["id", "name", "parents"])


class GogError(RuntimeError):
    """Raised when a gog command fails."""


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def load_config() -> dict[str, Any]:
    """Load config.toml from the script directory.

    Returns an empty dict if the file is missing.
    """
    if not CONFIG_PATH.exists():
        return {}
    with CONFIG_PATH.open("rb") as fh:
        return tomllib.load(fh)


# ---------------------------------------------------------------------------
# gogcli wrapper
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


def gog_drive_ls(
    *,
    parent: Optional[str] = None,
    query: str = "",
    fields: str,
    page_token: str = "",
) -> dict[str, Any]:
    """Run one ``gog drive ls --json`` call; return the parsed envelope.

    ``--parent`` and ``--query`` are ANDed together by gog (verified against
    the Drive API q syntax). ``--no-input`` keeps auth problems from turning
    into an interactive hang inside a subprocess.
    """
    cmd = [
        "gog",
        "--no-input",
        "drive",
        "ls",
        "--json",
        "--max",
        str(PAGE_SIZE),
        "--fields",
        fields,
    ]
    if parent:
        cmd += ["--parent", parent]
    if query:
        cmd += ["--query", query]
    if page_token:
        cmd += ["--page", page_token]

    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise GogError(
            f"gog drive ls failed (exit {proc.returncode}): {detail}\n"
            "  Hint: is gog authenticated? Try: gog auth doctor"
        )
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise GogError(f"could not parse gog JSON output: {exc}") from exc


def gog_list_all(**kwargs: Any) -> list[dict[str, Any]]:
    """List every matching file, following gog's pagination envelope.

    The envelope carries ``files``, ``has_more``, and ``nextPageToken``;
    page tokens are only valid for the same query, so the loop repeats the
    identical call with an added ``--page`` flag.
    """
    files: list[dict[str, Any]] = []
    page_token = ""
    pages = 0
    while True:
        envelope = gog_drive_ls(page_token=page_token, **kwargs)
        files.extend(envelope.get("files") or [])
        pages += 1
        if not envelope.get("has_more"):
            break
        page_token = envelope.get("nextPageToken") or ""
        if not page_token:
            break
        if pages >= MAX_PAGES:
            raise GogError(f"pagination exceeded {MAX_PAGES} pages; aborting")
    return files


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------


def create_database() -> None:
    """Create the SQLite database schema if it doesn't already exist."""
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS files (
                id TEXT PRIMARY KEY,
                name_hash TEXT,
                mime_type TEXT,
                size_bytes INTEGER,
                created_time TEXT,
                modified_time TEXT,
                starred INTEGER,
                trashed INTEGER,
                trashed_time TEXT,
                web_view_link TEXT,
                web_content_link TEXT,
                md5_checksum TEXT,
                last_modifying_user_name_hash TEXT,
                last_modifying_user_email_hash TEXT,
                parent_folder_id TEXT,
                fetched_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS folders (
                id TEXT PRIMARY KEY,
                name_hash TEXT,
                parent_folder_id TEXT,
                fetched_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS fetch_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fetched_at TEXT,
                files_count INTEGER,
                success INTEGER,
                folder_id TEXT,
                notes TEXT
            )
            """
        )
        # Indexes for common queries (mirror fetch-videos.py conventions).
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_files_created ON files(created_time)"
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_files_trashed ON files(trashed)"
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_files_parent ON files(parent_folder_id)"
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_folders_parent ON folders(parent_folder_id)"
        )
        conn.commit()


# ---------------------------------------------------------------------------
# Drive helpers (via gog)
# ---------------------------------------------------------------------------


def list_files_in_folder(folder_id: str, trashed: bool) -> list[dict[str, Any]]:
    """List all PDFs in a single folder (one pagination stream).

    Args:
        folder_id: Drive folder ID to list.
        trashed: If True, query trashed files; otherwise non-trashed.

    Returns:
        List of file resource dicts.
    """
    query = (
        f"mimeType = '{PDF_MIMETYPE}' and trashed = "
        f"{'true' if trashed else 'false'}"
    )
    return gog_list_all(
        parent=folder_id,
        query=query,
        fields=f"files({FILE_FIELDS}),nextPageToken",
    )


def list_child_folders(folder_id: str) -> list[dict[str, Any]]:
    """List a folder's child folders structurally.

    The children query is deliberately unfiltered (``trashed = false``
    only) with the folder mimeType applied locally: Drive's search index
    can silently omit folders from indexed queries — a Drive-wide
    ``mimeType = folder`` sweep missed subfolders that structural
    ``'id' in parents`` listings still returned — so folder discovery
    must not depend on it. Non-folder children are ignored here; files
    are listed per folder by ``list_files_in_folder``.
    """
    children = gog_list_all(
        parent=folder_id,
        query="trashed = false",
        fields=f"files({FOLDER_FIELDS},mimeType),nextPageToken",
    )
    return [c for c in children if c.get("mimeType") == FOLDER_MIMETYPE]


def collect_folders(root_folder_id: str, recurse: bool) -> list[dict[str, Any]]:
    """Collect the root folder and (optionally) all descendant folders.

    Each returned dict has keys: id, name, parent_folder_id.
    The root folder is included as the first entry.

    gog's drive command can only list — there is no files.get — so one
    Drive-wide folder sweep resolves the root folder's own name and
    parent, which per-folder listings cannot provide.

    Descendants are discovered structurally, one unfiltered children
    listing per folder (see ``list_child_folders``): the Drive-wide sweep
    resolves the root's name but cannot be trusted to enumerate the
    subtree, because Drive's search index can omit folders from indexed
    queries — observed with folders moved between Drive locations, whose
    subfolders stayed invisible to the sweep for months while structural
    ``'id' in parents`` listings always saw them.
    """
    all_folders = gog_list_all(
        query=f"mimeType = '{FOLDER_MIMETYPE}'",
        fields=f"files({FOLDER_FIELDS}),nextPageToken",
    )

    by_id: dict[str, dict[str, Any]] = {}
    for folder in all_folders:
        fid = folder.get("id")
        if fid and fid not in by_id:
            by_id[fid] = folder

    root = by_id.get(root_folder_id)
    if root is None:
        print(
            f"Warning: folder {root_folder_id} not found in the Drive "
            "folder listing; its name is unknown (it may be trashed or "
            "shared with restricted access).",
            file=sys.stderr,
        )

    root_parents = (root or {}).get("parents") or []
    collected: list[dict[str, Any]] = [
        {
            "id": root_folder_id,
            "name": (root or {}).get("name"),
            "parent_folder_id": root_parents[0] if root_parents else None,
        }
    ]

    if not recurse:
        return collected

    # BFS through the folder tree, discovering children structurally.
    queue: list[str] = [root_folder_id]
    seen: set[str] = {root_folder_id}
    while queue:
        current = queue.pop(0)
        for child in list_child_folders(current):
            cid = child.get("id")
            if not cid or cid in seen:
                continue
            seen.add(cid)
            collected.append(
                {
                    "id": cid,
                    "name": child.get("name"),
                    "parent_folder_id": current,
                }
            )
            queue.append(cid)

    return collected


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------


def hash_name(name: Optional[str]) -> Optional[str]:
    """SHA-256 of the raw Drive filename — raw names are never stored."""
    if name is None:
        return None
    return hashlib.sha256(name.encode("utf-8")).hexdigest()


def resolve_recurse(no_recurse: bool, config: dict[str, Any]) -> bool:
    """Resolve the recurse setting: flag > config.toml > default True."""
    return False if no_recurse else bool(config.get("recurse", True))


def store_folders(folders: Iterable[dict[str, Any]], fetched_at: str) -> int:
    """Upsert folder records. Returns the number of folders stored."""
    rows = list(folders)
    if not rows:
        return 0

    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.cursor()
        for folder in rows:
            cur.execute(
                """
                INSERT OR REPLACE INTO folders (
                    id, name_hash, parent_folder_id, fetched_at
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    folder["id"],
                    hash_name(folder.get("name")),
                    folder.get("parent_folder_id"),
                    fetched_at,
                ),
            )
        conn.commit()
    return len(rows)


def store_files(files: Iterable[dict[str, Any]], fetched_at: str) -> int:
    """Upsert file records. Returns the number of files stored."""
    rows = list(files)
    if not rows:
        return 0

    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.cursor()
        for f in rows:
            last_user = f.get("lastModifyingUser") or {}
            parents = f.get("parents") or []
            cur.execute(
                """
                INSERT OR REPLACE INTO files (
                    id, name_hash, mime_type, size_bytes, created_time,
                    modified_time, starred, trashed, trashed_time,
                    web_view_link, web_content_link, md5_checksum,
                    last_modifying_user_name_hash,
                    last_modifying_user_email_hash, parent_folder_id,
                    fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f.get("id"),
                    hash_name(f.get("name")),
                    f.get("mimeType"),
                    int(f["size"]) if f.get("size") is not None else None,
                    f.get("createdTime"),
                    f.get("modifiedTime"),
                    1 if f.get("starred") else 0,
                    1 if f.get("trashed") else 0,
                    f.get("trashedTime"),
                    f.get("webViewLink"),
                    f.get("webContentLink"),
                    f.get("md5Checksum"),
                    hash_name(last_user.get("displayName")),
                    hash_name(last_user.get("emailAddress")),
                    parents[0] if parents else None,
                    fetched_at,
                ),
            )
        conn.commit()
    return len(rows)


def record_fetch_history(
    fetched_at: str,
    files_count: int,
    success: int,
    folder_id: str,
    notes: str = "",
) -> None:
    """Insert a fetch_history row for this run."""
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO fetch_history (
                fetched_at, files_count, success, folder_id, notes
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (fetched_at, files_count, success, folder_id, notes),
        )
        conn.commit()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Fetch metadata for scanned PDFs in a Google Drive folder and "
            "store it in a SQLite database. No file contents are downloaded."
        )
    )
    parser.add_argument(
        "folder_id",
        nargs="?",
        default="",
        help=(
            "Google Drive folder ID to scan. If omitted, falls back to "
            "folder_id in config.toml."
        ),
    )
    parser.add_argument(
        "--no-recurse",
        action="store_true",
        help="Do not recurse into subfolders (overrides config.toml).",
    )
    args = parser.parse_args()

    config = load_config()

    # Resolve folder ID: CLI arg > config.toml > error.
    folder_id: str = args.folder_id or config.get("folder_id", "")
    if not folder_id:
        print(
            "Error: no folder ID provided.\n"
            "Pass a folder ID as an argument, or set folder_id in "
            f"{CONFIG_PATH}.\n"
            "The folder ID is the last path segment of the folder's Drive URL.",
            file=sys.stderr,
        )
        sys.exit(2)

    # Resolve recurse: --no-recurse flag > config.toml > default True.
    recurse = resolve_recurse(args.no_recurse, config)

    print("Google Drive PDF Metadata Fetcher")
    print("=" * 50)
    print(f"Folder ID: {folder_id}")
    print(f"Recurse:   {recurse}")
    print()

    ensure_gog_available()
    create_database()

    # Collect the folder tree.
    print("Enumerating folders..." + (" (recursing)" if recurse else ""))
    try:
        folders = collect_folders(folder_id, recurse)
    except GogError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
    print(f"  Found {len(folders)} folder(s)")

    fetched_at = datetime.now(timezone.utc).isoformat()

    # Store folders first so parent references exist.
    folder_count = store_folders(folders, fetched_at)
    print(f"  Stored {folder_count} folder record(s)")

    # Fetch PDFs (active and trashed) for every collected folder.
    total_files = 0
    total_trashed = 0
    failed_folders: list[str] = []

    for i, folder in enumerate(folders, 1):
        fid = folder["id"]
        fname = folder.get("name") or fid
        print(f"[{i}/{len(folders)}] Scanning: {fname}")

        try:
            active = list_files_in_folder(fid, trashed=False)
            trashed = list_files_in_folder(fid, trashed=True)
        except GogError as exc:
            print(f"  Warning: failed to list {fid}: {exc}", file=sys.stderr)
            failed_folders.append(fid)
            continue

        stored_active = store_files(active, fetched_at)
        stored_trashed = store_files(trashed, fetched_at)
        total_files += stored_active
        total_trashed += stored_trashed
        print(
            f"  {stored_active} active, {stored_trashed} trashed "
            f"(total this folder: {stored_active + stored_trashed})"
        )

    success = 1 if not failed_folders else 0
    notes = ""
    if failed_folders:
        notes = f"Failed folders: {', '.join(failed_folders)}"

    record_fetch_history(
        fetched_at=fetched_at,
        files_count=total_files + total_trashed,
        success=success,
        folder_id=folder_id,
        notes=notes,
    )

    print()
    print("=" * 50)
    print(
        f"Stored {total_files} active + {total_trashed} trashed = "
        f"{total_files + total_trashed} total file records in {DB_PATH}"
    )
    if failed_folders:
        print(f"Warning: {len(failed_folders)} folder(s) failed: {failed_folders}")
    print()
    print("View the database with:")
    print("  just pdf-scans-db")
    print(f"  or: datasette {DB_PATH} -o")

    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
