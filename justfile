# project justfile

import? '.just/template-sync.just'
import? '.just/repo-toml.just'
import? '.just/pr-hook.just'
import? '.just/cue-verify.just'
import? '.just/copilot.just'
import? '.just/claude.just'
import? '.just/shellcheck.just'
import? '.just/compliance.just'
import? '.just/gh-process.just'
import? '.just/hooks.just'
import? '.just/data-lottery.just'
import? '.just/data-github.just'
import? '.just/data-youtube.just'
import? '.just/data-music.just'
import? '.just/data-pdf-scans.just'
import? '.just/data-switchbot.just'

# this needs to be first in the file so that it acts as the default
# list recipes (default works without naming it)
[group('example')]
list:
    just --list

# ============================================================================
# Helper Functions (hidden recipes for internal use)
# ============================================================================

# Get file modification time in "YYYY-MM-DD HH:MM:SS" format (cross-platform)
[no-cd]
_file_mod_time FILE:
    #!/usr/bin/env bash
    if [[ "$OSTYPE" == "darwin"* ]]; then
        stat -f "%Sm" -t "%Y-%m-%d %H:%M:%S" '{{FILE}}'
    else
        stat -c "%y" '{{FILE}}' | cut -d'.' -f1
    fi

# Get file modification timestamp in seconds since epoch (cross-platform)
_file_mod_timestamp FILE:
    #!/usr/bin/env bash
    if [[ "$OSTYPE" == "darwin"* ]]; then
        stat -f "%m" '{{FILE}}'
    else
        stat -c "%Y" '{{FILE}}'
    fi

# Format seconds as human-readable age (e.g., "5d 3h 42m" or "2h 15m")
_format_age SECONDS:
    #!/usr/bin/env bash
    SECS='{{SECONDS}}'
    DAYS=$((SECS / 86400))
    HOURS=$(((SECS % 86400) / 3600))
    MINUTES=$(((SECS % 3600) / 60))
    if [ $DAYS -gt 0 ]; then
        echo "${DAYS}d ${HOURS}h ${MINUTES}m"
    elif [ $HOURS -gt 0 ]; then
        echo "${HOURS}h ${MINUTES}m"
    else
        echo "${MINUTES}m"
    fi

# Check if command exists, exit with error message if not
_require_command CMD INSTALL_MSG:
    #!/usr/bin/env bash
    CMD_NAME='{{CMD}}'
    if ! command -v "$CMD_NAME" &> /dev/null; then
        echo "{{RED}}Error: $CMD_NAME is not installed{{NORMAL}}"
        echo ""
        echo "{{INSTALL_MSG}}"
        exit 1
    fi

# Get platform-specific install command for a package
_get_install_cmd PKG_BREW PKG_APT="":
    #!/usr/bin/env bash
    BREW_PKG='{{PKG_BREW}}'
    PKG_APT="${2:-$BREW_PKG}"
    if [[ "$OSTYPE" == "darwin"* ]]; then
        echo "brew install $BREW_PKG"
    elif command -v apt-get &> /dev/null; then
        echo "sudo apt-get install $PKG_APT"
    elif command -v yum &> /dev/null; then
        echo "sudo yum install $PKG_APT"
    elif command -v dnf &> /dev/null; then
        echo "sudo dnf install $PKG_APT"
    else
        echo "Install $BREW_PKG for your platform"
    fi

# Find most recent file matching a glob pattern
_find_most_recent PATTERN ERROR_MSG:
    #!/usr/bin/env bash
    RESULT=""
    # shellcheck disable=SC1083,SC2043
    # Note: {{PATTERN}} is a just template variable that will be substituted
    # before the script runs. It must remain unquoted for glob expansion.
    for f in {{PATTERN}}; do
        [ -e "$f" ] || continue
        if [ -z "$RESULT" ] || [ "$f" -nt "$RESULT" ]; then
            RESULT="$f"
        fi
    done
    if [ -z "$RESULT" ]; then
        echo "{{ERROR_MSG}}" >&2
        exit 1
    fi
    echo "$RESULT"

# Show database file status (age and last modified time)
_show_db_age DB_PATH:
    #!/usr/bin/env bash
    if [ ! -f '{{DB_PATH}}' ]; then
        echo "{{RED}}Error: Database file not found: '{{DB_PATH}}'{{NORMAL}}"
        exit 1
    fi

    # Show file modification time
    if [[ "$OSTYPE" == "darwin"* ]]; then
        FILE_AGE=$(stat -f "%Sm" -t "%Y-%m-%d %H:%M:%S" '{{DB_PATH}}')
    else
        FILE_AGE=$(stat -c "%y" '{{DB_PATH}}' | cut -d'.' -f1)
    fi
    echo "{{YELLOW}}Database file modified:{{NORMAL}} $FILE_AGE"

# ============================================================================
# User-visible recipes
# ============================================================================

# Install all R packages used in this repository
[group('Utility')]
install-r-deps:
    #!/usr/bin/env bash
    set -euo pipefail

    echo "{{GREEN}}Installing R packages used in this repository{{NORMAL}}"
    echo ""

    # List of all R packages used across analysis scripts
    PACKAGES=(
        "tidyverse"  # Used by lottery analysis scripts (includes ggplot2, dplyr, tidyr, readr)
        "DBI"        # Database interface for jackpots and contributions analysis
        "RSQLite"    # SQLite database driver
        "zoo"        # Rolling averages in contributions analysis
        "lubridate"  # Date handling in jackpots and contributions analysis
        "scales"     # Number formatting in plots
        "censusapi"  # Census Bureau API access for restaurant analysis
        "png"        # PNG image reading for logos in contributions analysis
        "jpeg"       # JPEG image reading for logos in contributions analysis
        "jsonlite"   # JSON parsing for star-history GraphQL API responses
    )

    echo "{{BLUE}}Packages to check/install:{{NORMAL}}"
    for pkg in "${PACKAGES[@]}"; do
        echo "  - $pkg"
    done
    echo ""

    # Install each package
    for pkg in "${PACKAGES[@]}"; do
        just install-r-package "$pkg"
        echo ""
    done

    echo "{{GREEN}}✓ All R dependencies installed!{{NORMAL}}"

# Install a single R package (e.g., zoo, ggplot2, dplyr)
[group('Utility')]
install-r-package PACKAGE:
    #!/usr/bin/env bash
    set -euo pipefail

    # Check if R is installed using helper
    INSTALL_CMD=$(just _get_install_cmd r r-base)
    just _require_command R "Install R:\n  $INSTALL_CMD"

    echo "{{GREEN}}Checking R package: {{PACKAGE}}{{NORMAL}}"
    echo ""

    # Check if package is already installed and get version.
    # Use Rscript (not 'R') to avoid R's interactive '> ' prompt appearing
    # as the last line of output, which tail -1 would capture instead of version.
    INSTALLED_VERSION=$(Rscript -e "
    tryCatch({
        library('{{PACKAGE}}', character.only = TRUE, warn.conflicts = FALSE)
        cat(as.character(packageVersion('{{PACKAGE}}')))
    }, error = function(e) {
        cat('NOT_INSTALLED')
    })" 2>/dev/null | tail -1)

    # Validate we got a real version number (not an R prompt artifact like '>')
    if [[ ! "$INSTALLED_VERSION" =~ ^[0-9]+\.[0-9]+ ]]; then
        INSTALLED_VERSION="NOT_INSTALLED"
    fi

    if [ "$INSTALLED_VERSION" != "NOT_INSTALLED" ]; then
        echo "{{YELLOW}}Package {{PACKAGE}} is already installed (version $INSTALLED_VERSION){{NORMAL}}"
        echo ""

        # Check for updates
        echo "{{BLUE}}Checking for updates...{{NORMAL}}"
        UPDATE_INFO=$(Rscript -e "
        old <- old.packages(repos='https://cloud.r-project.org')
        if ('{{PACKAGE}}' %in% rownames(old)) {
            cat('UPDATE_AVAILABLE:', old['{{PACKAGE}}', 'ReposVer'])
        } else {
            cat('CURRENT')
        }" 2>/dev/null | tail -1)

        if [[ "$UPDATE_INFO" == UPDATE_AVAILABLE:* ]]; then
            NEW_VERSION="${UPDATE_INFO#UPDATE_AVAILABLE: }"
            echo "{{GREEN}}Update available: $INSTALLED_VERSION → $NEW_VERSION{{NORMAL}}"
            echo ""
            echo "{{BLUE}}Updating package...{{NORMAL}}"
            R --quiet --no-save -e "install.packages('{{PACKAGE}}', repos='https://cloud.r-project.org')"
            echo ""
            echo "{{GREEN}}✓ Package {{PACKAGE}} updated to $NEW_VERSION{{NORMAL}}"
        else
            echo "{{GREEN}}✓ Package {{PACKAGE}} is up to date{{NORMAL}}"
        fi
    else
        echo "{{BLUE}}Installing R package: {{PACKAGE}}{{NORMAL}}"
        echo ""

        # Install the package
        R --quiet --no-save -e "install.packages('{{PACKAGE}}', repos='https://cloud.r-project.org')"

        # Get the installed version
        NEW_VERSION=$(Rscript -e "cat(as.character(packageVersion('{{PACKAGE}}')))" 2>/dev/null | tail -1)
        echo ""
        echo "{{GREEN}}✓ Package {{PACKAGE}} installed successfully (version $NEW_VERSION){{NORMAL}}"
    fi

# Count blog posts per month from chicks.net
[working-directory("individuals/chicks/blog")]
[group('blog')]
count-posts:
    #!/usr/bin/env bash
    set -euo pipefail # strict mode
    echo "{{GREEN}}Counting blog posts from https://www.chicks.net/posts/{{NORMAL}} ..."
    echo ""
    go run post-counter.go
    echo ""
    CSV_FILE=$(just _find_most_recent "blog-monthly-*.csv" "No CSV files found")
    echo "📊 CSV output: {{BLUE}}$CSV_FILE{{NORMAL}}"
    echo "Total rows: {{BLUE}}$(tail -n +2 "$CSV_FILE" | wc -l | tr -d ' '){{NORMAL}}"

# Generate graph from blog post CSV data
[working-directory("individuals/chicks/blog")]
[group('blog')]
graph-posts CSV="":
    #!/usr/bin/env bash
    set -euo pipefail # strict mode
    CSV_FILE="{{CSV}}"
    # If no CSV specified, find the most recent one
    if [ -z "$CSV_FILE" ]; then
        CSV_FILE=$(just _find_most_recent "blog-monthly-*.csv" "Error: No CSV file found. Run 'just count-posts' first.")
        echo "{{GREEN}}Generating graph from $CSV_FILE{{NORMAL}}"
    else
        if [ ! -f "$CSV_FILE" ]; then
            echo "Error: File not found: $CSV_FILE"
            exit 1
        fi
        echo "{{GREEN}}Generating graph from $CSV_FILE{{NORMAL}}"
    fi
    echo ""
    Rscript graph-generator.R "$CSV_FILE"

# Generate graph for the last 36 months of blog posts
[working-directory("individuals/chicks/blog")]
[group('blog')]
graph-posts-36:
    #!/usr/bin/env bash
    set -euo pipefail # strict mode
    CSV_FILE=$(just _find_most_recent "blog-monthly-*.csv" "Error: No CSV file found. Run 'just count-posts' first.")
    echo "{{GREEN}}Generating graph for last 36 months from $CSV_FILE{{NORMAL}}"
    echo ""
    Rscript graph-generator.R "$CSV_FILE" 36

# Open a SQLite database in Datasette browser (checks if datasette is already running)
[group('Utility')]
datasette DB:
    #!/usr/bin/env bash
    set -euo pipefail # strict mode

    # Check if datasette is already running on port 8001
    if lsof -i :8001 > /dev/null 2>&1; then
        echo "{{RED}}Error: Datasette is already running on port 8001!{{NORMAL}}"
        echo ""
        # Get PID and command line from lsof output
        lsof -i :8001 | tail -n +2 | while read -r line; do
            pid=$(echo "$line" | awk '{print $2}')
            echo "{{YELLOW}}PID:{{NORMAL}} $pid"
            echo "{{YELLOW}}Command:{{NORMAL}} $(ps -p "$pid" -o command= 2>/dev/null || echo 'Unable to retrieve command')"
            echo ""
        done
        exit 1
    fi

    # Check if database file exists
    if [ ! -f "{{DB}}" ]; then
        echo "{{RED}}Error: Database file not found: {{DB}}{{NORMAL}}"
        exit 1
    fi

    # Check if datasette is installed using helper
    just _require_command datasette "Install with: pip install datasette"

    echo "{{GREEN}}Opening {{DB}} in Datasette...{{NORMAL}}"
    datasette "{{DB}}" -o

# Download US Census Bureau data for a state
[working-directory("us-cities")]
[group('us-cities')]
download-census-data STATE:
    #!/usr/bin/env bash
    set -euo pipefail # strict mode
    ./scripts/download-census-data.sh "{{STATE}}"

# Import downloaded Census data into SQLite database
[working-directory("us-cities")]
[group('us-cities')]
import-census-data *STATES:
    #!/usr/bin/env bash
    set -euo pipefail # strict mode
    if [ $# -eq 0 ]; then
        echo "Error: No states specified"
        echo "Usage: just import-census-data STATE [STATE ...]"
        echo "Example: just import-census-data CA VA"
        exit 1
    fi
    python3 scripts/import-to-sqlite.py "$@"

# Download and import Census data for one or more states
[working-directory("us-cities")]
[group('us-cities')]
setup-state *STATES:
    #!/usr/bin/env bash
    set -euo pipefail # strict mode
    if [ $# -eq 0 ]; then
        echo "Error: No states specified"
        echo "Usage: just setup-state STATE [STATE ...]"
        echo "Example: just setup-state CA VA NY"
        exit 1
    fi

    echo "{{GREEN}}Setting up Census data for states: $*{{NORMAL}}"
    echo ""

    # Download data for each state
    for state in "$@"; do
        echo "{{BLUE}}Downloading data for $state...{{NORMAL}}"
        ./scripts/download-census-data.sh "$state"
        echo ""
    done

    # Import all states at once
    echo "{{BLUE}}Importing data into SQLite...{{NORMAL}}"
    python3 scripts/import-to-sqlite.py "$@"

# Open the US cities database in Datasette
[group('us-cities')]
cities-db:
    just datasette us-cities/cities.db

# add sound to movie
[group('Utility')]
add_sound_to_movie input_video input_audio:
    ffmpeg -i "{{ input_video }}" -i "{{ input_audio }}" -c:v copy -c:a aac -map 0:v:0 -map 1:a:0 "{{ input_video }}-withsound.mp4"

# Build, vet, and test all Go code; run by CI (.github/workflows/go.yml)
# and locally - keep this the single source of truth so the two cannot drift.
# Also collects a Go coverage profile per testable module (with -race-safe
# atomic mode), remaps module-path-prefixed paths to repo-relative ones,
# and merges everything into coverage/all.profile for the Codecov upload
# (see codecov.yml and the upload step in .github/workflows/go.yml).
[group('Utility')]
go-test:
    #!/usr/bin/env bash
    set -euo pipefail # strict mode
    shopt -s nullglob

    just _require_command go "Install with: brew install go"

    echo "{{GREEN}}Building, vetting, and testing all Go modules{{NORMAL}}"
    echo ""

    root=$PWD
    merged=$root/coverage/all.profile
    mkdir -p coverage
    echo "mode: atomic" > "$merged"

    modules=$(find . -name go.mod -not -path './.git/*' |
        sed -e 's|^\./||' -e 's|/go.mod$||' -e 's|^go.mod$|.|' | sort)

    if [ -z "$modules" ]; then
        echo "{{RED}}Error: no Go modules found{{NORMAL}}"
        exit 1
    fi

    for module in $modules; do
        echo "{{BLUE}}=== Module: {{NORMAL}}$module"

        # Modules that hold several standalone programs in one directory
        # (multiple 'func main' declarations) cannot be built with './...';
        # compile and vet those programs individually instead.
        mains=0
        for f in "$module"/*.go; do
            case "$f" in
                *_test.go) continue ;;  # match the skip in the loop below
            esac
            if grep -q '^func main(' "$f"; then
                mains=$((mains + 1))
            fi
        done

        if [ "$mains" -gt 1 ]; then
            # Tests cannot run in this layout (see issue #577); make the
            # gap visible in CI logs and GitHub run annotations.
            echo "::warning::$module: several standalone programs share one directory; go test cannot run here (issue #577)"
            # Skip *_test.go: a test file cannot be vetted or built
            # standalone (it only compiles as part of its package).
            (cd "$module" && for f in *.go; do
                case "$f" in
                    *_test.go) continue ;;
                esac
                echo "--- vet + build: $module/$f"
                go vet "$f"
                go build -o /dev/null "$f"
            done)
        else
            # -o /dev/null: 'go build' drops binaries in the module dir
            # otherwise, dirtying the working tree.
            # Coverage paths in the profile are prefixed with the module
            # path (e.g. 'lottery-checker/' or 'github.com/chicks/...'),
            # not the module's repo directory, so rewrite them to
            # repo-relative paths for Codecov.  Modules with no test
            # files produce an empty profile and contribute nothing.
            # -covermode=atomic is required alongside -race.
            # Escape the dots so the module prefix matches literally
            # rather than as a regex (dots are the only sed metacharacter
            # a valid Go module path may contain).  The profile name is
            # per-module so a stale file cannot leak into the merge, and
            # the existence guard keeps the recipe robust if go test
            # cannot write a profile at all.
            modpath=$(sed -ne 's/^module  *//p' "$module/go.mod")
            esc=${modpath//./\\.}
            profile="coverage/${module//\//_}.out"
            (cd "$module" &&
                go build -o /dev/null ./... &&
                go vet ./... &&
                go test -race -covermode=atomic \
                    -coverprofile="$root/$profile" ./...)
            if [ -f "$root/$profile" ]; then
                tail -n +2 "$root/$profile" |
                    sed -e "s|^$esc/|$module/|" >> "$merged"
                rm "$root/$profile"
            fi
        fi
    done

    echo ""
    echo "{{BLUE}}=== Standalone programs: {{NORMAL}}individuals/chicks/blog"
    # These live outside any go.mod, so module discovery misses them; glob
    # the directory so a new standalone program is covered automatically.
    # (nullglob makes the guard below catch an accidentally emptied dir.)
    standalone=(individuals/chicks/blog/*.go)
    if [ "${#standalone[@]}" -eq 0 ]; then
        echo "{{RED}}Error: no standalone Go programs found in individuals/chicks/blog{{NORMAL}}"
        exit 1
    fi
    for f in "${standalone[@]}"; do
        name=$(basename "$f")
        echo "--- vet + build: $f"
        (cd individuals/chicks/blog &&
            go vet "$name" &&
            go build -o /dev/null "$name")
    done

    echo ""
    echo "{{BLUE}}Checking gofmt formatting...{{NORMAL}}"
    unformatted=$(git ls-files '*.go' | xargs gofmt -l)
    if [ -n "$unformatted" ]; then
        echo "{{RED}}Files not gofmt-formatted:{{NORMAL}}"
        echo "$unformatted"
        exit 1
    fi

    echo "{{GREEN}}✓ All Go builds, vets, tests, and formatting checks passed{{NORMAL}}"
    if [ "$(wc -l < "$merged")" -gt 1 ]; then
        echo "{{GREEN}}Coverage profile written to coverage/all.profile{{NORMAL}}"
    fi

# Update dependencies in all Go modules, or one module (e.g. MODULE=lottery);
# complements Renovate, which only bumps direct deps and skips indirect-only
# modules (e.g. youtube).  Verifies the result by running go-test.  Note that
# 'go get -u' also raises the 'go' directive when a newer dependency requires
# a newer Go version (e.g. x/sys v0.49.0 forced 1.26.0 here).
[group('Utility')]
go-update-modules MODULE="":
    #!/usr/bin/env bash
    set -euo pipefail # strict mode

    just _require_command go "Install with: brew install go"

    # same module discovery as go-test
    modules=$(find . -name go.mod -not -path './.git/*' |
        sed -e 's|^\./||' -e 's|/go.mod$||' -e 's|^go.mod$|.|' | sort)

    # optional single-module filter, with a helpful error if unknown
    # (assign the template arg to a shell var first: shellcheck lints the
    # raw '{{MODULE}}' literal and would otherwise flag SC2157)
    module_arg='{{MODULE}}'
    if [ -n "$module_arg" ]; then
        if ! grep -qx -- "$module_arg" <<< "$modules"; then
            echo "{{RED}}Error: '$module_arg' is not a Go module in this repo{{NORMAL}}"
            echo "Known modules:"
            while IFS= read -r m; do echo "  $m"; done <<< "$modules"
            exit 1
        fi
        modules="$module_arg"
    fi

    for module in $modules; do
        echo "{{BLUE}}=== Module: {{NORMAL}}$module"
        # -t: update test deps too since go-test runs 'go test -race';
        # tidy then cleans go.sum and drops unused pins
        (cd "$module" && go get -u -t ./... && go mod tidy)
    done

    echo ""
    echo "{{BLUE}}Changed files:{{NORMAL}}"
    # :(glob) makes ** match zero directories too, so a root-level go.mod
    # is not missed (plain '**/go.mod' needs at least one directory)
    git diff --stat -- ':(glob)**/go.mod' ':(glob)**/go.sum'
    echo ""

    just go-test

# Analyze US restaurant density by county
[working-directory("us-restaurants")]
[group('restaurants')]
analyze-restaurants:
    Rscript analyze-restaurants.R

# Generate restaurant density map by county
[working-directory("us-restaurants")]
[group('restaurants')]
map-restaurants *args:
    Rscript map-restaurants.R {{ args }}

# Analyze The Tower playlog data
[working-directory("individuals/chicks/games/the-tower/analysis")]
[group('games')]
analyze-the-tower:
    Rscript analyze-playlog.R

# The Tower playlog source: Google Sheet ID, range, and expected column count
tower_sheet_id := "1lC0QVth4pCG5ribVqgaI-f9M1DfT9YY-VyIny_4cD8E"
tower_sheet_range := "PlayLog!A:P"
tower_columns := "16"

# Fetch The Tower playlog from Google Sheets with gog (FORCE=force skips the shrink guard)
[group('games')]
fetch-the-tower FORCE="":
    #!/usr/bin/env bash
    set -euo pipefail

    sheet_id="{{ tower_sheet_id }}"
    sheet_range="{{ tower_sheet_range }}"
    columns="{{ tower_columns }}"
    tower_playlog="individuals/chicks/games/the-tower/the_tower_playlog.tsv"

    force_arg="{{ FORCE }}"
    case "$force_arg" in
        "") force=false ;;
        force|--force) force=true ;;
        *) echo "{{RED}}Unknown option: $force_arg (use force){{NORMAL}}" >&2; exit 1 ;;
    esac

    if ! command -v gog >/dev/null 2>&1; then
        echo "{{RED}}gog is not installed (brew install openclaw/tap/gogcli){{NORMAL}}" >&2
        exit 1
    fi

    tmp=$(mktemp)
    trap 'rm -f "$tmp" "$tmp.padded"' EXIT

    echo "{{GREEN}}Fetching $sheet_range with gog{{NORMAL}}"
    if ! gog sheets get "$sheet_id" "$sheet_range" --plain > "$tmp"; then
        echo "{{RED}}gog fetch failed; is gog authenticated? (gog auth doctor){{NORMAL}}" >&2
        exit 1
    fi

    # gog trims trailing empty cells; pad every row back to the full width
    # so the TSV keeps the same shape as the old manual export. Strip any
    # stray CR (what dos2unix used to do), and fail on rows wider than
    # expected, which would mean extra columns or a tab/newline in a cell.
    if ! awk -v n="$columns" '
        BEGIN { FS = OFS = "\t" }
        { sub(/\r$/, "") }
        NF > n { printf "line %d has %d fields (expected %d)\n", NR, NF, n > "/dev/stderr"; bad = 1 }
        { $n = $n; print }
        END { exit bad }
    ' "$tmp" > "$tmp.padded"; then
        echo "{{RED}}Unexpected row width from gog; refusing to overwrite $tower_playlog{{NORMAL}}" >&2
        exit 1
    fi

    # Sanity checks before clobbering the existing TSV
    if [[ -f "$tower_playlog" ]] && [[ "$(head -n 1 "$tmp.padded")" != "$(head -n 1 "$tower_playlog")" ]]; then
        echo "{{RED}}Header row changed; refusing to overwrite $tower_playlog{{NORMAL}}" >&2
        head -n 1 "$tmp.padded" >&2
        exit 1
    fi
    new_lines=$(wc -l < "$tmp.padded" | tr -d ' ')
    old_lines=0
    if [[ -f "$tower_playlog" ]]; then
        old_lines=$(wc -l < "$tower_playlog" | tr -d ' ')
    fi
    if (( new_lines < old_lines )); then
        if [[ "$force" == true ]]; then
            echo "{{YELLOW}}Fetched $new_lines lines, existing file has $old_lines; overwriting anyway (force){{NORMAL}}"
        else
            echo "{{RED}}Fetched $new_lines lines, but $tower_playlog has $old_lines; refusing to overwrite{{NORMAL}}" >&2
            echo "If the sheet really shrank (e.g. placeholder rows deleted), rerun: just fetch-the-tower force" >&2
            exit 1
        fi
    fi

    mv "$tmp.padded" "$tower_playlog"
    echo "{{GREEN}}Wrote $new_lines lines to $tower_playlog{{NORMAL}}"

# Update The Tower playlog data and analysis
[group('games')]
update-the-tower:
    #!/usr/bin/env bash
    set -euo pipefail

    # Fetch before branching so a failed fetch (gog missing, not
    # authenticated, sanity check tripped) doesn't leave a stray branch.
    # Check we're on main first, since the fetch rewrites a tracked file
    # and `just branch` carries that change onto the new branch.
    just _main_branch
    just fetch-the-tower

    just branch the-tower-update

    just analyze-the-tower

    git add individuals/chicks/games/the-tower

    echo "For copy and paste:   [games] The Tower: update data and graphs"
    just games-emojis

# Suggest 3 unused emojis for games commit titles (-v lists the used ones)
[group('games')]
games-emojis VERBOSE="":
    #!/usr/bin/env bash
    set -euo pipefail
    export LC_ALL=C

    verbose_arg="{{ VERBOSE }}"
    case "$verbose_arg" in
        "") verbose=false ;;
        -v|--verbose) verbose=true ;;
        *) echo "{{RED}}Unknown option: $verbose_arg (use -v or --verbose){{NORMAL}}" >&2; exit 1 ;;
    esac

    # Sports and games emojis to pick suggestions from
    pool=(⚽ ⚾ 🥎 🏀 🏐 🏈 🏉 🎾 🥏 🎳 🏏 🏑 🏒 🥍 🏓 🏸 🥊 🥋 🥅 ⛳ ⛸ 🎣 🤿 🎽 🎿 🛷 🥌 🎯 🪀 🪁 🎱 🔮 🪄 🎮 🕹 🎰 🎲 🧩 🧸 🪅 🪩 🪆 ♠ ♥ ♦ ♣ ♟ 🃏 🀄 🎴 🏆 🏅 🥇 🥈 🥉 🎖 🏁 🚩 🛹 🛼 🚲 🏍 🏎 🏃 🚴 🚵 ⛹ 🏋 🤸 🤺 🤾 🏌 🏇 🧗 🏄 🏊 🤽 🚣 🛶 🏂 ⛷ 🤼 🪂 🎪 🎭 🎨 🧶 🪃 🏹 🛝 🎠 🎡 🎢 🥁 🎻)

    # First word of each commit title, with variation selectors stripped
    # so "⛸️" and "⛸" count as the same emoji
    used=$(git log --format='%s' -- individuals/chicks/games \
        | cut -d' ' -f1 \
        | sed $'s/\xef\xb8\x8f//g')

    if [ "$verbose" = true ]; then
        echo "{{GREEN}}Emojis used for individuals/chicks/games updates:{{NORMAL}}"
        echo "$used" | sort | uniq -c | sort -rn | awk '{ printf "  %s %s\n", $2, $1 }'
        echo ""
    fi

    unused=$(printf '%s\n' "${pool[@]}" | grep -vxF -f <(echo "$used") || true)
    if [ -z "$unused" ]; then
        echo "{{YELLOW}}Every emoji in the pool has been used, time to grow the pool{{NORMAL}}"
        exit 0
    fi

    echo "{{GREEN}}$(echo "$unused" | wc -l | tr -d ' ') unused emojis in the pool, here are 3 random ones:{{NORMAL}}"
    echo "$unused" | awk -v seed="$RANDOM" 'BEGIN { srand(seed) } { print rand() "\t" $0 }' \
        | sort -n | cut -f2 | head -3 | sed 's/^/  /'

# Check age of all database files in the repository
[group('Utility')]
db-status:
    #!/usr/bin/env bash
    set -euo pipefail

    echo "{{GREEN}}Database File Status{{NORMAL}}"
    echo ""

    # Find all .db files and count them
    DB_COUNT=$(find . -name "*.db" -type f | wc -l | tr -d ' ')

    if [ "$DB_COUNT" -eq 0 ]; then
        echo "{{YELLOW}}No database files found{{NORMAL}}"
        exit 0
    fi

    NOW=$(date +%s)

    # Print header
    printf "%-50s %-20s %-15s\n" "DATABASE FILE" "MODIFIED" "AGE"
    printf "%-50s %-20s %-15s\n" "$(printf '%.0s-' {1..50})" "$(printf '%.0s-' {1..20})" "$(printf '%.0s-' {1..15})"

    # Process each database file
    find . -name "*.db" -type f | sort | while IFS= read -r db; do
        # Get file modification time using helper
        MOD_TIME=$(just _file_mod_timestamp "$db")
        MOD_DATE=$(just _file_mod_time "$db" | cut -d' ' -f1,2 | sed 's/:..$//')

        # Calculate age in seconds and format using helper
        AGE_SECONDS=$((NOW - MOD_TIME))
        AGE_STR=$(just _format_age $AGE_SECONDS)

        # Determine color based on path and age
        # Blue: us-* databases and individuals/github-contrib/ (static/manual datasets)
        # Red: older than 24 hours (86400 seconds)
        # Yellow: older than 8 hours (28800 seconds)
        # Green: newer than 8 hours
        if [[ "$db" == ./us-* || "$db" == ./individuals/github-contrib/* ]]; then
            COLOR="{{BLUE}}"
        elif [ $AGE_SECONDS -gt 86400 ]; then
            COLOR="{{RED}}"
        elif [ $AGE_SECONDS -gt 28800 ]; then
            COLOR="{{YELLOW}}"
        else
            COLOR="{{GREEN}}"
        fi

        # Print the line with color for the age column
        printf "%-50s %-20s ${COLOR}%-15s{{NORMAL}}\n" "$db" "$MOD_DATE" "$AGE_STR"
    done
