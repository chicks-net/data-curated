# PDF Scans Database

Metadata for scanned PDFs stored in a Google Drive folder, fetched via
[gogcli](https://github.com/steipete/gogcli). Only file-level metadata is
collected — **no PDF contents are downloaded, no OCR is performed**.

## Quick Start

```bash
# Fetch PDF metadata from the configured folder
just fetch-pdf-metadata

# Fetch from a specific folder (overrides config.toml)
just fetch-pdf-metadata 1CtwXpXMMv06srY3z94KtGPQz7zCELhGP

# View database in browser
just pdf-scans-db

# Check database status
just pdf-scans-status
```

## Requirements

- [`gog`](https://github.com/steipete/gogcli) — Google CLI used for Drive
  access: `brew install gogcli`
- Python 3.11+ (uses `tomllib` from the standard library)
- [`uv`](https://docs.astral.sh/uv/) — runs the fetcher:
  `curl -LsSf https://astral.sh/uv/install.sh | sh`
- SQLite3 (usually pre-installed)

## Setup (one-time)

1. `brew install gogcli`
2. `gog auth`

That's it. gogcli ships its own OAuth client, so there is no Google Cloud
project to create, no Drive API to enable, no OAuth consent screen, and no
`credentials.json` to download — the same setup The Tower's playlog fetch
already uses.

## Configuration

`config.toml` (committed — folder IDs aren't sensitive) holds defaults so you
don't have to pass them every run:

```toml
# The folder ID is the last path segment of the folder's Drive URL, e.g.:
#   https://drive.google.com/drive/folders/1CtwXpXMMv06srY3z94KtGPQz7zCELhGP
folder_id = "1CtwXpXMMv06srY3z94KtGPQz7zCELhGP"

recurse = true
```

Resolution order for the folder ID:

1. CLI argument: `just fetch-pdf-metadata <FOLDER_ID>`
2. `folder_id` in `config.toml`
3. Error (refusing to recurse all of My Drive by accident)

To disable recursion for a single run:

```bash
just fetch-pdf-metadata --no-recurse
```

## Database Schema

### files table

| Column | Type | Description |
| ------ | ---- | ----------- |
| id | TEXT | Drive file ID (primary key) |
| name_hash | TEXT | SHA-256 of the raw filename (raw names are never stored) |
| mime_type | TEXT | MIME type (always `application/pdf` here) |
| size_bytes | INTEGER | File size in bytes |
| created_time | TEXT | ISO 8601 creation timestamp |
| modified_time | TEXT | ISO 8601 modification timestamp |
| starred | INTEGER | 1 if starred, 0 otherwise |
| trashed | INTEGER | 1 if trashed, 0 otherwise |
| trashed_time | TEXT | ISO 8601 time the file was trashed (nullable) |
| web_view_link | TEXT | Drive viewer URL |
| web_content_link | TEXT | Direct download URL |
| md5_checksum | TEXT | MD5 checksum when Drive provides one |
| last_modifying_user_name_hash | TEXT | SHA-256 of the last modifier's display name |
| last_modifying_user_email_hash | TEXT | SHA-256 of the last modifier's email |
| parent_folder_id | TEXT | ID of the immediate parent folder |
| fetched_at | TEXT | ISO 8601 timestamp of this fetch |

### folders table

| Column | Type | Description |
| ------ | ---- | ----------- |
| id | TEXT | Drive folder ID (primary key) |
| name_hash | TEXT | SHA-256 of the folder name (raw names are never stored) |
| parent_folder_id | TEXT | ID of the parent folder (nullable for root) |
| fetched_at | TEXT | ISO 8601 timestamp of this fetch |

### fetch_history table

| Column | Type | Description |
| ------ | ---- | ----------- |
| id | INTEGER | Auto-increment ID |
| fetched_at | TEXT | ISO 8601 timestamp |
| files_count | INTEGER | Total files processed (active + trashed) |
| success | INTEGER | 1 if successful, 0 if any folder failed |
| folder_id | TEXT | Root folder ID scanned |
| notes | TEXT | Failure details or other notes |

## Manual Usage

### Fetch metadata

```bash
cd individuals/chicks/pdf-scans
uv run fetch-pdfs.py                  # uses config.toml
uv run fetch-pdfs.py <FOLDER_ID>      # explicit folder
uv run fetch-pdfs.py --no-recurse     # top-level only
```

### View in Datasette

```bash
just pdf-scans-db
# or
datasette individuals/chicks/pdf-scans/pdfs.db -o
```

### Query with SQLite

```bash
sqlite3 individuals/chicks/pdf-scans/pdfs.db
```

Example queries:

```sql
-- Files scanned per year (excluding trashed)
SELECT substr(created_time, 1, 4) AS year, COUNT(*) AS count
FROM files
WHERE trashed = 0
GROUP BY year
ORDER BY year DESC;

-- Largest 10 files (filenames are hashed, so identify by Drive ID)
SELECT id, size_bytes
FROM files
WHERE trashed = 0
ORDER BY size_bytes DESC
LIMIT 10;

-- Trashed files with when-trashed timestamps
SELECT id, trashed_time
FROM files
WHERE trashed = 1
ORDER BY trashed_time DESC;
```

## Data Collection

The script drives `gog drive ls` (Drive API v3 under the hood) to list PDFs
in the target folder (and optionally subfolders) without downloading file
contents:

1. Fetches the folder tree in one sweep — gog's drive command can only list, so every folder in the Drive is fetched at once and the subtree under the configured root is assembled locally (this also resolves the root folder's own name, since there is no per-file `get`).
2. For each folder in the tree, lists active PDFs and trashed PDFs separately so trashed files are recorded with `trashed=1` and `trashed_time` rather than silently skipped.
3. Follows gog's pagination envelope (`has_more` / `nextPageToken`) so folders with more than 1000 files are handled.
4. Upserts each file via `INSERT OR REPLACE` — re-runs are idempotent.
5. Records a `fetch_history` row for the run (used by `just pdf-scans-status` and `just db-status`).

Folder-tree discovery lists every folder in the whole Drive, not just the
configured root's subtree, because that is the only way to resolve the root
folder's name with a list-only API. On a very large Drive this sweep is the
slowest part of the run; the per-folder PDF listings only touch the subtree.

## Updates

Re-run `just fetch-pdf-metadata` any time to refresh metadata. Existing rows
are overwritten with current Drive values; deleted-from-Drive files are not
removed from the local DB (they remain as a historical record). Trashed files
stay visible with `trashed=1`.

## Files

- `fetch-pdfs.py` — main fetcher script (stdlib only; no third-party deps)
- `test_fetch_pdfs.py` — unit tests (`just pdf-scans-test` or `uv run python -m unittest test_fetch_pdfs`)
- `config.toml` — default folder ID and recurse setting (committed)
- `schema.sql` — schema-only dump for documentation (committed)
- `pdfs.db` — SQLite database (created on first run, committed)
- `README.md` — this file

## Privacy

`pdfs.db` is committed to this (public) repository, so nothing personally
identifying is stored in cleartext:

- **File and folder names are stored as SHA-256 hashes** (`name_hash`).
  Scanned-PDF names are frequently personally identifying (e.g.
  `2023-09-14 Tax Return - Acme Corp.pdf`), and folder names can be just as
  revealing (`Taxes 2023`, `Medical - ...`). Hashing keeps the database safe
  to inspect while still allowing join/dedup logic on names downstream.
- **Last-modifying-user name and email are hashed too** — a Drive
  collaborator on a scanned document did not consent to having their email
  published. The hashes still support "how many distinct modifiers" queries.
- **The free-text Drive `description` field is not collected.** It is
  user-authored free text that could contain anything, and hashing it would
  destroy its meaning — so it is simply dropped.
- **`web_view_link` / `web_content_link` embed the file ID**, which is
  already stored as the `id` primary key — a random opaque token, so the
  links add no new identifier.

One honest caveat: unsalted SHA-256 is pseudonymization, not strong
anonymization. Scanned-PDF filenames follow predictable patterns, so a
determined attacker with good guesses (or a dictionary of candidate names)
could confirm a guess by hashing it. That is a deliberate trade-off from
[#448](https://github.com/chicks-net/data-curated/issues/448#issuecomment-5270066091):
plain SHA-256 needs no secret management and stays stable across machines,
which is enough for "don't publish document titles in a public repo". A
keyed HMAC with a local, gitignored secret would be stronger if this ever
needs to resist a targeted attack.

## Notes

- No OCR, no extracted text, no PDF internals — that's a deliberate scope
  limit. File-level metadata only. OCR/full-text can be a follow-on project.
- Only `application/pdf` files are collected; image scans or other formats
  in the same folder are skipped by design.
- Timestamps are ISO 8601 UTC.
- The Drive API `files.list` endpoint returns at most 1000 items per page;
  the script follows gog's pagination envelope automatically.
- Shared drives are included (gog defaults to `--all-drives`, matching the
  Drive API's `includeItemsFromAllDrives`).
