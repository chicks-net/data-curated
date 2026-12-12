# PDF Scans Database

Metadata for scanned PDFs stored in a Google Drive folder, fetched via
[gogcli](https://github.com/openclaw/gogcli). File-level metadata is
collected without downloading file contents (`fetch-pdfs.py`); page counts
are added by a second script (`count-pages.py`) that downloads each PDF to
a throwaway temp file, counts its pages, and deletes the download
immediately — **no PDF contents are ever persisted, no OCR is performed**.
(The Brother scanner already embedded an OCR layer in the PDF.)

## The graphs

[![pages by month graphed](pdf-pages-analysis/pages-by-month.png)](pdf-pages-analysis/pages-by-month.png)

[![cumulative pages graphed](pdf-pages-analysis/pages-cumulative.png)](pdf-pages-analysis/pages-cumulative.png)

## Quick Start

```bash
# Fetch PDF metadata from the configured folder
just fetch-pdf-metadata

# Fetch from a specific folder (overrides config.toml)
just fetch-pdf-metadata 1CtwXpXMMv06srY3z94KtGPQz7zCELhGP

# Count pages in every PDF (downloads each file temporarily)
just count-pdf-pages

# Graph pages scanned over time (requires R)
just analyze-pdf-pages

# View database in browser
just pdf-scans-db

# Check database status
just pdf-scans-status
```

## Requirements

- [`gog`](https://github.com/openclaw/gogcli) — Google CLI used for Drive
  access: `brew install openclaw/tap/gogcli`; other install options (Go,
  Docker, source builds) are in the repo's
  [install guide](https://github.com/openclaw/gogcli/blob/main/docs/install.md)
- Python 3.11+ (uses `tomllib` from the standard library)
- [`uv`](https://docs.astral.sh/uv/) — runs the fetcher:
  `curl -LsSf https://astral.sh/uv/install.sh | sh`
- [pypdf](https://pypi.org/project/pypdf/) — counts pages; auto-installed
  by uv from the inline script metadata in count-pages.py
- R (for `just analyze-pdf-pages`) — see `just install-r-deps`
- SQLite3 (usually pre-installed)

## Setup (one-time)

1. `brew install openclaw/tap/gogcli`
2. `gog auth setup`

The guided flow walks through the Google Cloud project, the OAuth client,
and account authorization — Drive is the only service this project needs,
and the same `gog` installation already serves The Tower's playlog fetch.
The gogcli repo has the canonical instructions: the
[install guide](https://github.com/openclaw/gogcli/blob/main/docs/install.md)
for install options and the
[quickstart](https://github.com/openclaw/gogcli/blob/main/docs/quickstart.md)
for the OAuth client walkthrough.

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

### page_counts table

| Column | Type | Description |
| ------ | ---- | ----------- |
| file_id | TEXT | Drive file ID (primary key; matches `files.id`) |
| page_count | INTEGER | Pages in the PDF (NULL when counting failed) |
| status | TEXT | `ok`, `encrypted`, `unparseable`, or `error` (transient download failure) |
| error | TEXT | One-line failure detail (NULL on success) |
| md5_checksum | TEXT | Drive checksum that was counted; NULL for transient failures, so they retry automatically |
| counted_at | TEXT | ISO 8601 timestamp of this count |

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

### Count pages

```bash
cd individuals/chicks/pdf-scans
uv run count-pages.py                 # count what is missing
uv run count-pages.py --dry-run       # show what would be downloaded
uv run count-pages.py --limit 3       # smoke test on 3 files
uv run count-pages.py --retry-errors  # re-attempt encrypted/unparseable files
```

The database is the cache: `page_counts.md5_checksum` records the Drive
checksum that was counted, so unchanged files are never re-downloaded.
Transient failures (download errors) store NULL and are retried
automatically on the next run; unparseable or encrypted PDFs are
conditions of the file itself, so they record their checksum and are
only re-attempted with `--retry-errors` (or when the checksum changes).

### Analyze pages over time

```bash
just analyze-pdf-pages
# or
cd individuals/chicks/pdf-scans/pdf-pages-analysis
Rscript analyze-pdf-pages.R
```

Generates `pages-by-month.png` (pages scanned per month) and
`pages-cumulative.png` (running total), plus summary statistics.
Months bucket by Drive `created_time` — when each scan was created in
Drive — which approximates when it was scanned and uploaded, not the
date printed on the document itself.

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

-- Pages scanned per year (excluding trashed, uncounted files)
SELECT substr(created_time, 1, 4) AS year, SUM(p.page_count) AS pages
FROM files f
JOIN page_counts p ON p.file_id = f.id
WHERE f.trashed = 0
  AND p.page_count IS NOT NULL
GROUP BY year
ORDER BY year DESC;

-- Files that could not be counted, and why
SELECT p.file_id, p.status, p.error
FROM page_counts p
JOIN files f ON f.id = p.file_id
WHERE p.status != 'ok'
  AND f.trashed = 0;
```

## Data Collection

The script drives `gog drive ls` (Drive API v3 under the hood) to list PDFs
in the target folder (and optionally subfolders) without downloading file
contents:

1. Resolves the root folder's name and parent with one Drive-wide folder sweep — gog's drive command can only list (no per-file `get`), so the sweep is the only way to name the configured root.
2. Discovers descendant folders structurally: one unfiltered children listing per folder, filtered by mimeType locally. This is deliberate: Drive's search index can silently omit folders from indexed queries — the `ShuttGenealogy` subtree stayed invisible to a Drive-wide `mimeType = folder` sweep for months (the folders had been moved), while structural `'id' in parents` listings always saw them.
3. For each folder in the tree, lists active PDFs and trashed PDFs separately so trashed files are recorded with `trashed=1` and `trashed_time` rather than silently skipped.
4. Follows gog's pagination envelope (`has_more` / `nextPageToken`) so folders with more than 1000 files are handled.
5. Upserts each file via `INSERT OR REPLACE` — re-runs are idempotent.
6. Records a `fetch_history` row for the run (used by `just pdf-scans-status` and `just db-status`).

The Drive-wide folder sweep still lists every folder in the whole Drive,
not just the configured root's subtree, because that is the only way to
resolve the root folder's name with a list-only API. On a very large Drive
this sweep is the slowest part of the run; the per-folder children and PDF
listings only touch the subtree.

### Page counting

Drive metadata has no page-count field, so `count-pages.py` is the one
deliberate step past the metadata-only limit:

1. Finds active files whose count is missing or stale (checksum changed since the last count, or the last attempt was a transient download failure).
2. Downloads each PDF to a throwaway temp file via `gog drive download <id> --out <temp> --overwrite`.
3. Counts pages with [pypdf](https://pypi.org/project/pypdf/), then deletes the temp file immediately — nothing is persisted but the integer.
4. Upserts a `page_counts` row; encrypted and unparseable PDFs get a `status` instead of failing the run.

The first run downloads every file (~10 GB for this collection); after
that, runs are incremental — only new and changed files are fetched.

## Updates

Re-run `just fetch-pdf-metadata` any time to refresh metadata. Existing rows
are overwritten with current Drive values; deleted-from-Drive files are not
removed from the local DB (they remain as a historical record). Trashed files
stay visible with `trashed=1`.

Re-run `just count-pdf-pages` after metadata fetches to count new and
changed files; unchanged files are skipped without downloading.

## Files

- `fetch-pdfs.py` — metadata fetcher (stdlib only; no third-party deps)
- `count-pages.py` — page counter (downloads each PDF temporarily; pypdf
  via PEP 723 inline metadata)
- `test_fetch_pdfs.py` — fetcher unit tests (`just pdf-scans-test`)
- `test_count_pages.py` — page-counter unit tests
- `config.toml` — default folder ID and recurse setting (committed)
- `schema.sql` — schema-only dump for documentation (committed)
- `pdfs.db` — SQLite database (created on first run, committed)
- `pdf-pages-analysis/analyze-pdf-pages.R` — monthly and cumulative
  pages-scanned graphs (requires R)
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
- **Page counting downloads file contents temporarily but never persists
  them.** Each PDF is fetched to a temp file, counted, and deleted in the
  same step; the database only gains an integer page count and a status.
  No document text, images, or metadata inside the PDF are stored, and
  pypdf failure messages are truncated to one line.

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

- No OCR, no extracted text — another deliberate scope limit. Page counts
  read only the PDF's structure (the page tree); document content stays
  untouched. OCR/full-text can be a follow-on project.
- Only `application/pdf` files are collected; image scans or other formats
  in the same folder are skipped by design.
- Timestamps are ISO 8601 UTC.
- The Drive API `files.list` endpoint returns at most 1000 items per page;
  the script follows gog's pagination envelope automatically.
- Shared drives are included (gog defaults to `--all-drives`, matching the
  Drive API's `includeItemsFromAllDrives`).
