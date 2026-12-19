# SwitchBot temperature/humidity recipes

# Examples: just fetch-switchbot --dry-run
#           just fetch-switchbot --no-history
#           just fetch-switchbot --cloud
#           just fetch-switchbot --device EF:80:18:B5:27:C4 --max-requests 10
# Fetch SwitchBot readings over Bluetooth (adverts + on-device history), and
# with --cloud also the history SwitchBot's cloud holds
[working-directory("individuals/chicks/switchbot")]
[group('switchbot')]
fetch-switchbot *args:
    #!/usr/bin/env bash
    set -euo pipefail
    just _require_command uv "Install with: curl -LsSf https://astral.sh/uv/install.sh | sh"
    echo "{{GREEN}}Fetching SwitchBot readings...{{NORMAL}}"
    # shellcheck disable=SC1083
    uv run fetch-switchbot.py {{ args }}

# Run SwitchBot unit tests (no Bluetooth needed)
[working-directory("individuals/chicks/switchbot")]
[group('switchbot')]
switchbot-test:
    #!/usr/bin/env bash
    set -euo pipefail
    just _require_command uv "Install with: curl -LsSf https://astral.sh/uv/install.sh | sh"
    echo "{{GREEN}}Running switchbot unit tests...{{NORMAL}}"
    # The script needs Python 3.11+ (datetime.UTC); let uv pick one
    uv run --no-project --python '>=3.11' python -m unittest test_fetch_switchbot

# Graph temperature and humidity per sensor over time (requires R)
[working-directory("individuals/chicks/switchbot/switchbot-analysis")]
[group('switchbot')]
analyze-switchbot:
    #!/usr/bin/env bash
    set -euo pipefail
    just _require_command Rscript "Install R:\n  https://cloud.r-project.org/"
    echo "{{GREEN}}Analyzing SwitchBot temperature and humidity...{{NORMAL}}"
    Rscript analyze-switchbot.R

# View SwitchBot database in Datasette
[group('switchbot')]
switchbot-db:
    just datasette individuals/chicks/switchbot/switchbot.db

# Show SwitchBot database status
[working-directory("individuals/chicks/switchbot")]
[group('switchbot')]
switchbot-status:
    #!/usr/bin/env bash
    set -euo pipefail
    DB_FILE="switchbot.db"
    if [ ! -f "$DB_FILE" ]; then
        echo "{{RED}}Error: Database file not found: $DB_FILE{{NORMAL}}"
        echo "Run 'just fetch-switchbot' to create it."
        exit 1
    fi
    echo "{{GREEN}}SwitchBot Database Status{{NORMAL}}"
    just _show_db_age "individuals/chicks/switchbot/$DB_FILE"
    echo ""
    echo "{{BLUE}}Devices:{{NORMAL}}"
    sqlite3 -column -header "$DB_FILE" "SELECT mac, model_name, last_seen FROM devices ORDER BY mac;"
    echo ""
    echo "{{BLUE}}On-device history:{{NORMAL}}"
    sqlite3 -column -header "$DB_FILE" "SELECT mac, COUNT(*) AS readings, MIN(recorded_at) AS oldest, MAX(recorded_at) AS newest, ROUND(MIN(temperature_c),1) AS min_c, ROUND(MAX(temperature_c),1) AS max_c FROM history GROUP BY mac;"
    echo ""
    echo "{{BLUE}}Cloud history:{{NORMAL}}"
    HAS_CLOUD=$(sqlite3 "$DB_FILE" "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = 'cloud_history';")
    if [ "$HAS_CLOUD" = "0" ]; then
        echo "none yet; run 'just fetch-switchbot --cloud'"
    else
        sqlite3 -column -header "$DB_FILE" "SELECT mac, COUNT(*) AS readings, datetime(MIN(ts_ms) / 1000, 'unixepoch') AS oldest, datetime(MAX(ts_ms) / 1000, 'unixepoch') AS newest, ROUND(MIN(temperature_c),1) AS min_c, ROUND(MAX(temperature_c),1) AS max_c FROM cloud_history GROUP BY mac;"
    fi
    echo ""
    echo "{{BLUE}}Latest advertisement observation per device:{{NORMAL}}"
    sqlite3 -column -header "$DB_FILE" "SELECT o.mac, o.observed_at, o.temperature_c, o.temperature_f, o.humidity, o.battery FROM observations o JOIN (SELECT mac, MAX(ts) AS ts FROM observations GROUP BY mac) l USING (mac, ts) ORDER BY o.mac;"
    LAST=$(sqlite3 "$DB_FILE" "SELECT success || '|' || COALESCE(notes, '') FROM fetch_history ORDER BY id DESC LIMIT 1;")
    if [ "${LAST%%|*}" = "0" ]; then
        echo ""
        echo "{{RED}}Warning: last history download failed:{{NORMAL}} ${LAST#*|}"
    fi
