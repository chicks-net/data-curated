-- schema.sql — schema-only dump of pdfs.db for documentation.
-- The live database (pdfs.db) is created by fetch-pdfs.py on first run;
-- the page_counts table is added by count-pages.py.
-- Filenames and folder names are stored as SHA-256 hashes (name_hash),
-- never in cleartext: scanned-PDF names are frequently personally
-- identifying, and the database is committed to this repository.

CREATE TABLE files (
    id TEXT PRIMARY KEY,                    -- Drive file ID
    name_hash TEXT,                         -- SHA-256 of the Drive filename
    mime_type TEXT,
    size_bytes INTEGER,
    created_time TEXT,                      -- ISO 8601
    modified_time TEXT,                     -- ISO 8601
    starred INTEGER,                        -- 0/1
    trashed INTEGER,                        -- 0/1
    trashed_time TEXT,                      -- ISO 8601, when trashed (nullable)
    web_view_link TEXT,
    web_content_link TEXT,
    md5_checksum TEXT,
    last_modifying_user_name_hash TEXT,     -- SHA-256 of the display name
    last_modifying_user_email_hash TEXT,    -- SHA-256 of the email
    parent_folder_id TEXT,
    fetched_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE page_counts (
    file_id TEXT PRIMARY KEY,                -- Drive file ID (files.id)
    page_count INTEGER,                      -- pages in the PDF (nullable)
    status TEXT,                             -- ok | encrypted | unparseable | error
    error TEXT,                              -- one-line failure detail
    md5_checksum TEXT,                       -- checksum counted; NULL = transient failure
    counted_at TEXT                          -- ISO 8601 timestamp of this count
);

CREATE TABLE folders (
    id TEXT PRIMARY KEY,                    -- Drive folder ID
    name_hash TEXT,                        -- SHA-256 of the folder name
    parent_folder_id TEXT,
    fetched_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE fetch_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fetched_at TEXT,
    files_count INTEGER,
    success INTEGER,
    folder_id TEXT,
    notes TEXT
);

CREATE INDEX idx_files_created ON files(created_time);
CREATE INDEX idx_files_trashed ON files(trashed);
CREATE INDEX idx_files_parent ON files(parent_folder_id);
CREATE INDEX idx_folders_parent ON folders(parent_folder_id);
