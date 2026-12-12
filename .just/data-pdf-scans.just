# pdf-scans data recipes

# Fetch PDF metadata from Google Drive (via gog)
# Examples: just fetch-pdf-metadata
#           just fetch-pdf-metadata --no-recurse
#           just fetch-pdf-metadata 1CtwXpXMMv06srY3z94KtGPQz7zCELhGP --no-recurse
[working-directory("individuals/chicks/pdf-scans")]
[group('pdf-scans')]
fetch-pdf-metadata *args:
    #!/usr/bin/env bash
    set -euo pipefail
    just _require_command gog "Install with: brew install openclaw/tap/gogcli"
    just _require_command uv "Install with: curl -LsSf https://astral.sh/uv/install.sh | sh"
    echo "{{GREEN}}Fetching PDF metadata from Google Drive...{{NORMAL}}"
    # With no args, fetch-pdfs.py reads config.toml
    # shellcheck disable=SC1083
    uv run fetch-pdfs.py {{ args }}

# Count pages in scanned PDFs (downloads each file to a temp file via gog)
# Examples: just count-pdf-pages
#           just count-pdf-pages --limit 3
#           just count-pdf-pages --dry-run
[working-directory("individuals/chicks/pdf-scans")]
[group('pdf-scans')]
count-pdf-pages *args:
    #!/usr/bin/env bash
    set -euo pipefail
    just _require_command gog "Install with: brew install openclaw/tap/gogcli"
    just _require_command uv "Install with: curl -LsSf https://astral.sh/uv/install.sh | sh"
    echo "{{GREEN}}Counting PDF pages...{{NORMAL}}"
    # With no args, count-pages.py reads pdfs.db
    # shellcheck disable=SC1083
    uv run count-pages.py {{ args }}

# Graph pages scanned over time (requires R)
[working-directory("individuals/chicks/pdf-scans/pdf-pages-analysis")]
[group('pdf-scans')]
analyze-pdf-pages:
    #!/usr/bin/env bash
    set -euo pipefail
    just _require_command Rscript "Install R:\n  https://cloud.r-project.org/"
    echo "{{GREEN}}Analyzing pages scanned over time...{{NORMAL}}"
    Rscript analyze-pdf-pages.R

# Run pdf-scans unit tests
[working-directory("individuals/chicks/pdf-scans")]
[group('pdf-scans')]
pdf-scans-test:
    #!/usr/bin/env bash
    set -euo pipefail
    just _require_command uv "Install with: curl -LsSf https://astral.sh/uv/install.sh | sh"
    echo "{{GREEN}}Running pdf-scans unit tests...{{NORMAL}}"
    uv run --with pypdf python -m unittest test_fetch_pdfs test_count_pages

# View PDF metadata database in Datasette
[group('pdf-scans')]
pdf-scans-db:
    just datasette individuals/chicks/pdf-scans/pdfs.db

# Show PDF metadata database status
[working-directory("individuals/chicks/pdf-scans")]
[group('pdf-scans')]
pdf-scans-status:
    #!/usr/bin/env bash
    set -euo pipefail
    DB_FILE="pdfs.db"
    if [ ! -f "$DB_FILE" ]; then
        echo "{{RED}}Error: Database file not found: $DB_FILE{{NORMAL}}"
        echo "Run 'just fetch-pdf-metadata' to create it."
        exit 1
    fi
    echo "{{GREEN}}PDF Scans Database Status{{NORMAL}}"
    just _show_db_age "individuals/chicks/pdf-scans/$DB_FILE"
    LAST_FETCH=$(sqlite3 "$DB_FILE" "SELECT fetched_at FROM fetch_history ORDER BY id DESC LIMIT 1;" 2>/dev/null || echo "")
    if [ -n "$LAST_FETCH" ]; then
        echo "{{YELLOW}}Last fetch:{{NORMAL}} $LAST_FETCH"
        LAST_SUCCESS=$(sqlite3 "$DB_FILE" "SELECT success FROM fetch_history ORDER BY id DESC LIMIT 1;" 2>/dev/null || echo "")
        if [ "$LAST_SUCCESS" = "0" ]; then
            LAST_NOTES=$(sqlite3 "$DB_FILE" "SELECT COALESCE(notes, '') FROM fetch_history ORDER BY id DESC LIMIT 1;" 2>/dev/null || echo "")
            echo "{{RED}}Warning: last fetch recorded failures:{{NORMAL}} $LAST_NOTES"
        fi
        echo ""
        TOTAL=$(sqlite3 "$DB_FILE" "SELECT COUNT(*) FROM files;")
        TRASHED=$(sqlite3 "$DB_FILE" "SELECT COUNT(*) FROM files WHERE trashed=1;")
        ACTIVE=$((TOTAL - TRASHED))
        echo "{{BLUE}}Total files:{{NORMAL}} $TOTAL  (active: $ACTIVE, trashed: $TRASHED)"
        # page_counts exists only after the first 'just count-pdf-pages';
        # check for the table explicitly rather than swallowing sqlite errors
        if sqlite3 "$DB_FILE" "SELECT 1 FROM page_counts LIMIT 1;" >/dev/null 2>&1; then
            PAGES_ROW=$(sqlite3 "$DB_FILE" "SELECT COUNT(*), COALESCE(SUM(p.page_count), 0) FROM page_counts p JOIN files f ON f.id = p.file_id WHERE f.trashed = 0 AND p.page_count IS NOT NULL;")
            COUNTED=$(echo "$PAGES_ROW" | cut -d'|' -f1)
            PAGES=$(echo "$PAGES_ROW" | cut -d'|' -f2)
            if [ "$COUNTED" != "0" ]; then
                echo "{{BLUE}}Pages counted:{{NORMAL}} $PAGES across $COUNTED of $ACTIVE file(s) (run 'just count-pdf-pages' to fill the rest)"
            fi
        fi
        echo ""
        echo "{{BLUE}}Files by year (created, excluding trashed):{{NORMAL}}"
        sqlite3 -column "$DB_FILE" "SELECT substr(created_time,1,4) as year, COUNT(*) as count FROM files WHERE trashed=0 GROUP BY year ORDER BY year DESC;"
        echo ""
        echo "{{BLUE}}Largest 5 files (excluding trashed):{{NORMAL}}"
        sqlite3 -column -header "$DB_FILE" "SELECT id, size_bytes FROM files WHERE trashed=0 ORDER BY size_bytes DESC LIMIT 5;"
    else
        echo "{{RED}}No fetch history found{{NORMAL}}"
    fi
