# youtube data recipes

# Fetch YouTube video metadata and create/update database
[working-directory("individuals/chicks/youtube")]
[group('youtube')]
fetch-youtube-videos:
    #!/usr/bin/env bash
    set -euo pipefail

    # Check if yt-dlp is installed using helper
    INSTALL_CMD=$(just _get_install_cmd yt-dlp python3-yt-dlp)
    just _require_command yt-dlp "Install with:\n  $INSTALL_CMD"

    # Check if uv is installed using helper
    just _require_command uv "Install with:\n  curl -LsSf https://astral.sh/uv/install.sh | sh"

    echo "{{GREEN}}Fetching YouTube videos...{{NORMAL}}"
    uv run fetch-videos.py

    just link-youtube-blog-posts ""

# Download YouTube playlist metadata as a JSON file (flat playlist, no videos downloaded)
# Accepts a full playlist URL or a bare playlist ID:
#   just download-youtube-playlist 'https://youtube.com/playlist?list=PLj1L6ffGFWPsNl__2w5oIW8NBAPWGV6tV' cover_songs.json
#   just download-youtube-playlist PLj1L6ffGFWPsNl__2w5oIW8NBAPWGV6tV cover_songs.json
[working-directory("individuals/chicks/youtube")]
[group('youtube')]
download-youtube-playlist PLAYLIST OUTPUT:
    #!/usr/bin/env bash
    set -euo pipefail

    # Check if yt-dlp is installed using helper
    INSTALL_CMD=$(just _get_install_cmd yt-dlp python3-yt-dlp)
    just _require_command yt-dlp "Install with:\n  $INSTALL_CMD"

    # Check if jq is installed (pretty-prints the JSON so diffs are readable)
    INSTALL_CMD=$(just _get_install_cmd jq jq)
    just _require_command jq "Install with:\n  $INSTALL_CMD"

    URL="{{PLAYLIST}}"
    OUTPUT="{{OUTPUT}}"

    # Accept either a full playlist URL or a bare playlist ID
    if [[ "$URL" != http* ]]; then
        URL="https://youtube.com/playlist?list=$URL"
    fi

    echo "{{GREEN}}Downloading playlist metadata from $URL to $OUTPUT...{{NORMAL}}"

    # Download to a temp file first so a failed fetch doesn't clobber the
    # output. jq pretty-prints the single-line yt-dlp JSON (content is
    # unchanged) so future diffs are readable in review.
    TMP_FILE="$OUTPUT.tmp"
    trap 'rm -f "$TMP_FILE"' EXIT
    yt-dlp --flat-playlist --dump-single-json "$URL" | jq . > "$TMP_FILE"
    mv "$TMP_FILE" "$OUTPUT"

    echo "{{GREEN}}✓ Playlist metadata saved to $OUTPUT{{NORMAL}}"

# Recreate all the playlist metadata JSON files at once
[working-directory("individuals/chicks/youtube")]
[group('youtube')]
download-youtube-playlists:
    just download-youtube-playlist PLj1L6ffGFWPsNl__2w5oIW8NBAPWGV6tV cover_songs.json
    just download-youtube-playlist PL2B065C08C418EC58 fun_songs.json
    just download-youtube-playlist PLj1L6ffGFWPt054TO8HQsOrPo1Lbc6KFr learning_spanish_songs.json
    just download-youtube-playlist PLj1L6ffGFWPvX5qs5s_U8EnxdZPsp_9A5 music_videos_by_chicks.json
    just download-youtube-playlist PLGy4wkCuxqNg sawyer_tonies_1.json

# Extract audio from a YouTube playlist into audio files (default: mp3)
# Accepts a full playlist URL or a bare playlist ID:
#   just extract-youtube-audio 'https://youtube.com/playlist?list=PLj1L6ffGFWPsNl__2w5oIW8NBAPWGV6tV'
#   just extract-youtube-audio PLj1L6ffGFWPsNl__2w5oIW8NBAPWGV6tV ~/Downloads/tonie-mix
# OUTPUT_DIR is relative to individuals/chicks/youtube (absolute paths and
# a leading ~ work too; defaults to audio/, which is gitignored). FORMAT:
# mp3 (default), m4a, opus, flac, or wav. mp3 and m4a upload fine to a
# Creative-Tonie at my.tonies.com. Silence at the start and end of each
# track is trimmed, which always re-encodes; pass TRIM=false to keep the
# audio as is (and let m4a/opus copy a matching source untouched):
#   just extract-youtube-audio PLj1L6ffGFWPsNl__2w5oIW8NBAPWGV6tV audio m4a false
[working-directory("individuals/chicks/youtube")]
[group('youtube')]
extract-youtube-audio PLAYLIST OUTPUT_DIR="audio" FORMAT="mp3" TRIM="true":
    #!/usr/bin/env bash
    set -euo pipefail

    # Check if yt-dlp is installed using helper
    INSTALL_CMD=$(just _get_install_cmd yt-dlp python3-yt-dlp)
    just _require_command yt-dlp "Install with:\n  $INSTALL_CMD"

    # Check if ffmpeg is installed (required for audio extraction/conversion)
    INSTALL_CMD=$(just _get_install_cmd ffmpeg ffmpeg)
    just _require_command ffmpeg "Install with:\n  $INSTALL_CMD"

    # Check if jq is installed (the info pass delegates to playlist-length,
    # which uses jq to sum playlist durations)
    INSTALL_CMD=$(just _get_install_cmd jq jq)
    just _require_command jq "Install with:\n  $INSTALL_CMD"

    # Interpolated arguments are single-quoted so values containing
    # quotes or $( ) can't be re-interpreted by bash
    URL='{{PLAYLIST}}'
    OUTPUT_DIR='{{OUTPUT_DIR}}'
    FORMAT='{{FORMAT}}'
    TRIM='{{TRIM}}'

    # Expand a leading ~ (the user's shell usually handles this, but a
    # quoted value like "~/My Tonies" arrives with the tilde intact)
    if [[ "$OUTPUT_DIR" == '~'* ]]; then
        OUTPUT_DIR="$HOME${OUTPUT_DIR#\~}"
    fi

    # Fail early on an unsupported format - yt-dlp's own error for a bad
    # --audio-format is buried in ffmpeg noise. Listed formats are the
    # ones whose file extension matches (aac writes .m4a and vorbis
    # writes .ogg, which the file count below wouldn't match).
    case "$FORMAT" in
        mp3|m4a|opus|flac|wav) ;;
        *)
            echo "{{RED}}Error: unsupported audio format '$FORMAT'{{NORMAL}}"
            echo "Supported formats: mp3, m4a, opus, flac, wav"
            exit 1
            ;;
    esac

    # Trim leading and trailing silence while yt-dlp converts the audio.
    # silenceremove only trims the front here, so reverse the audio, trim
    # again, and reverse it back - quiet passages mid-song are left alone.
    TRIM_ARGS=()
    case "$TRIM" in
        true)
            TRIM_FRONT="silenceremove=start_periods=1:start_threshold=-50dB"
            PP_ARGS="-af $TRIM_FRONT,areverse,$TRIM_FRONT,areverse"
            # yt-dlp copies the stream when the source codec already matches
            # FORMAT, and ffmpeg can't filter a copied stream. Trimming has
            # to re-encode anyway, so start from the other codec.
            case "$FORMAT" in
                m4a)
                    # With no opus source, yt-dlp keeps an m4a download as
                    # is: untrimmed, but better than a missing track
                    TRIM_ARGS+=(-f "bestaudio[acodec=opus]/bestaudio")
                    ;;
                opus)
                    TRIM_ARGS+=(-f "bestaudio[acodec^=mp4a]")
                    # yt-dlp sets no opus quality and ffmpeg's default is low
                    PP_ARGS+=" -b:a 160k"
                    ;;
            esac
            TRIM_ARGS+=(--postprocessor-args "ExtractAudio:$PP_ARGS")
            ;;
        false) ;;
        *)
            echo "{{RED}}Error: TRIM must be true or false, not '$TRIM'{{NORMAL}}"
            exit 1
            ;;
    esac

    # Accept either a full playlist URL or a bare playlist ID
    if [[ "$URL" != http* ]]; then
        URL="https://youtube.com/playlist?list=$URL"
    fi

    # Info pass: reuse playlist-length for the duration report - it sums
    # durations, flags entries with no duration data, and warns about the
    # 90-minute Creative-Tonie limit. If the metadata fetch fails (private
    # playlist, network hiccup), keep going with the download.
    just playlist-length "$URL" \
        || echo "{{YELLOW}}Could not fetch playlist metadata - continuing without duration info.{{NORMAL}}"

    mkdir -p "$OUTPUT_DIR"
    echo "{{GREEN}}Extracting audio to $OUTPUT_DIR (format: $FORMAT)...{{NORMAL}}"

    # The %(playlist_index)02d prefix keeps playlist order in Finder (and
    # therefore track order on a Creative-Tonie). --embed-metadata gives
    # clean titles in the mytonies app. --ignore-errors so one dead video
    # doesn't kill the batch, --no-overwrites so re-runs skip finished
    # tracks instead of re-downloading the whole playlist. --ignore-errors
    # still exits non-zero when some videos failed, so capture the code -
    # the summary below should print either way.
    EXTRACT_RC=0
    yt-dlp -x \
        --audio-format "$FORMAT" \
        --audio-quality 0 \
        --embed-metadata \
        --embed-thumbnail \
        --ignore-errors \
        --no-overwrites \
        ${TRIM_ARGS[@]+"${TRIM_ARGS[@]}"} \
        -o "$OUTPUT_DIR/%(playlist_index)02d - %(title)s.%(ext)s" \
        "$URL" || EXTRACT_RC=$?

    # Count only this format's files at the top level - the directory can
    # hold output from earlier runs and other formats
    FILE_COUNT=$(find "$OUTPUT_DIR" -maxdepth 1 -type f -name "*.$FORMAT" | wc -l | tr -d ' ')
    echo "{{GREEN}}✓ $FILE_COUNT $FORMAT files in $OUTPUT_DIR{{NORMAL}}"

    if (( EXTRACT_RC != 0 )); then
        echo "{{YELLOW}}Warning: some videos failed to download - see errors above.{{NORMAL}}"
    fi

# Calculate the total play time of a YouTube playlist (metadata only -
# nothing is downloaded). Accepts a full playlist URL, a bare playlist ID,
# or a saved playlist metadata JSON file (paths relative to
# individuals/chicks/youtube):
#   just playlist-length 'https://youtube.com/playlist?list=PLj1L6ffGFWPsNl__2w5oIW8NBAPWGV6tV'
#   just playlist-length PLj1L6ffGFWPsNl__2w5oIW8NBAPWGV6tV
#   just playlist-length cover_songs.json
# Also estimates the length after extract-youtube-audio's silence trimming
# (a rough ~3% guess) and notes whether it fits a 90-minute Creative-Tonie.
[working-directory("individuals/chicks/youtube")]
[group('youtube')]
playlist-length PLAYLIST:
    #!/usr/bin/env bash
    set -euo pipefail

    # Check if yt-dlp is installed using helper
    INSTALL_CMD=$(just _get_install_cmd yt-dlp python3-yt-dlp)
    just _require_command yt-dlp "Install with:\n  $INSTALL_CMD"

    # Check if jq is installed using helper
    INSTALL_CMD=$(just _get_install_cmd jq jq)
    just _require_command jq "Install with:\n  $INSTALL_CMD"

    # Single-quoted so a value containing quotes or $( ) can't be
    # re-interpreted by bash
    SOURCE='{{PLAYLIST}}'

    # Expand a leading ~ so "~/Downloads/playlist.json" works
    if [[ "$SOURCE" == '~'* ]]; then
        SOURCE="$HOME${SOURCE#\~}"
    fi

    # Read metadata into a temp file, either from a saved JSON file or
    # live from YouTube (accepting a full URL or a bare playlist ID)
    TMP_JSON=$(mktemp)
    trap 'rm -f "$TMP_JSON"' EXIT
    if [[ -f "$SOURCE" ]]; then
        echo "{{GREEN}}Reading saved playlist metadata from $SOURCE...{{NORMAL}}"
        cp "$SOURCE" "$TMP_JSON"
    else
        URL="$SOURCE"
        if [[ "$URL" != http* ]]; then
            URL="https://youtube.com/playlist?list=$URL"
        fi
        echo "{{GREEN}}Fetching playlist metadata from $URL...{{NORMAL}}"
        yt-dlp --flat-playlist --dump-single-json "$URL" > "$TMP_JSON"
    fi

    TITLE=$(jq -r '.title // "Unknown"' "$TMP_JSON")
    COUNT=$(jq '(.entries // []) | length' "$TMP_JSON")
    MISSING=$(jq '[.entries[]? | select(.duration == null)] | length' "$TMP_JSON")
    SECS=$(jq '[.entries[]?.duration // 0] | add // 0' "$TMP_JSON" | cut -d. -f1)

    fmt_duration() {
        local s=$1
        if (( s >= 3600 )); then
            echo "$(( s / 3600 ))h $(( (s % 3600) / 60 ))m"
        elif (( s >= 60 )); then
            echo "$(( s / 60 ))m $(( s % 60 ))s"
        else
            echo "${s}s"
        fi
    }
    DURATION=$(fmt_duration "$SECS")

    # extract-youtube-audio trims leading/trailing silence by default, so
    # the mp3s come out shorter than YouTube's durations. Comparing three
    # extracted playlists against their metadata (Dec 2026), the mp3s ran
    # 2.4-3.5% shorter: a few seconds per typical track, up to a minute for
    # music videos with long quiet intros or outros. 3% splits the
    # difference; it's a rule of thumb, not a promise.
    TRIM_PCT=3
    TRIMMED=$(( SECS * (100 - TRIM_PCT) / 100 ))
    TRIMMED_DURATION=$(fmt_duration "$TRIMMED")

    echo ""
    echo "{{BLUE}}Playlist:{{NORMAL}} $TITLE"
    echo "{{BLUE}}Videos:{{NORMAL}}   $COUNT"
    echo "{{BLUE}}Duration:{{NORMAL}} $DURATION ($SECS seconds)"
    echo "{{BLUE}}As mp3s:{{NORMAL}}  ~$TRIMMED_DURATION (~$TRIMMED seconds) after silence trimming"
    echo "          (a guess: ~${TRIM_PCT}% shorter, your mileage may vary - videos with"
    echo "          long quiet intros or outros trim more, ones without trim less)"

    if (( MISSING > 0 )); then
        echo "{{YELLOW}}Note:{{NORMAL}} $MISSING video(s) have no duration data and count as 0"
    fi

    # A Creative-Tonie holds 90 minutes - the point of the exercise
    if (( SECS <= 5400 )); then
        echo "{{GREEN}}Fits on a Creative-Tonie (90-minute capacity).{{NORMAL}}"
    elif (( TRIMMED <= 5400 )); then
        echo "{{YELLOW}}Over 90 minutes on YouTube, but probably fits on a Creative-Tonie{{NORMAL}}"
        echo "{{YELLOW}}once trimmed - YMMV, so check the mp3 total after extracting.{{NORMAL}}"
    else
        echo "{{YELLOW}}Warning: over 90 minutes even after trimming - a Creative-Tonie only holds 90.{{NORMAL}}"
    fi

# Create the "All Liked Music Videos" YouTube playlist: music videos
# liked on YouTube that are not on "Sawyer Tonies 1" (PLGy4wkCuxqNg). Reads your
# liked videos via yt-dlp + Chrome cookies (macOS asks for Keychain
# access once - click "Always Allow") and creates the playlist via
# ytmusicapi (one-time setup: `uvx ytmusicapi browser`, see README).
# Dry-run by default - pass "" to actually create it:
#   just create-tonies2-playlist          # report what would be created
#   just create-tonies2-playlist ""        # create the playlist
# The first run scans every liked video for its category (cached in
# tonies2-cache.json, gitignored); later runs only scan new likes.
# Extra script flags pass through, e.g. just create-tonies2-playlist "" --limit 200
[working-directory("individuals/chicks/youtube")]
[group('youtube')]
create-tonies2-playlist DRY_RUN="--dry-run" *args:
    #!/usr/bin/env bash
    set -euo pipefail

    # Check if yt-dlp is installed using helper
    INSTALL_CMD=$(just _get_install_cmd yt-dlp python3-yt-dlp)
    just _require_command yt-dlp "Install with:\n  $INSTALL_CMD"

    # Check if uv is installed using helper
    just _require_command uv "Install with:\n  curl -LsSf https://astral.sh/uv/install.sh | sh"

    echo "{{GREEN}}Building \"All Liked Music Videos\" from liked music videos...{{NORMAL}}"
    # {{DRY_RUN}} and {{ args }} are just's interpolation, which the
    # linter misreads as shell brace expansion (hence SC1083)
    # shellcheck disable=SC1083
    uv run tonies2-playlist.py {{DRY_RUN}} {{ args }}

# View YouTube video database in Datasette
[group('youtube')]
youtube-db:
    just datasette individuals/chicks/youtube/videos.db

# Show YouTube database status
[working-directory("individuals/chicks/youtube")]
[group('youtube')]
youtube-status:
    #!/usr/bin/env bash
    set -euo pipefail

    DB_FILE="videos.db"

    if [ ! -f "$DB_FILE" ]; then
        echo "{{RED}}Error: Database file not found: $DB_FILE{{NORMAL}}"
        echo "Run 'just fetch-youtube-videos' to create it."
        exit 1
    fi

    echo "{{GREEN}}YouTube Video Database Status{{NORMAL}}"
    echo ""

    # Show database file age using helper (the helper runs from the repo
    # root, so it needs a root-relative path)
    just _show_db_age "individuals/chicks/youtube/videos.db"

    # Show last fetch time
    LAST_FETCH=$(sqlite3 "$DB_FILE" "SELECT fetched_at FROM fetch_history ORDER BY id DESC LIMIT 1;" 2>/dev/null || echo "")

    if [ -n "$LAST_FETCH" ]; then
        echo "{{YELLOW}}Last fetch:{{NORMAL}} $LAST_FETCH"
        echo ""

        # Show video counts
        TOTAL_VIDEOS=$(sqlite3 "$DB_FILE" "SELECT COUNT(*) FROM videos;")
        echo "{{BLUE}}Total videos:{{NORMAL}} $TOTAL_VIDEOS"

        # Show video type breakdown
        echo ""
        echo "{{BLUE}}Video type breakdown:{{NORMAL}}"
        sqlite3 -column "$DB_FILE" "SELECT video_type, COUNT(*) as count FROM videos GROUP BY video_type;"

        # Show most recent videos
        echo ""
        echo "{{BLUE}}Most recent uploads (last 5):{{NORMAL}}"
        sqlite3 -column "$DB_FILE" "SELECT substr(title, 1, 50) as title, upload_date FROM videos ORDER BY upload_date DESC LIMIT 5;"
    else
        echo "{{RED}}No fetch history found{{NORMAL}}"
    fi

# Link YouTube videos to blog posts by searching GitHub repo
[working-directory("individuals/chicks/youtube")]
[group('youtube')]
link-youtube-blog-posts DRY_RUN="--dry-run":
    #!/usr/bin/env bash
    set -euo pipefail

    # Check if go is installed using helper
    INSTALL_CMD=$(just _get_install_cmd go golang-go)
    just _require_command go "Install with:\n  $INSTALL_CMD\n  Or see: https://go.dev/doc/install"

    # Check if gh CLI is installed (preferred for API access)
    if ! command -v gh &> /dev/null; then
        INSTALL_CMD=$(just _get_install_cmd gh gh)
        echo "{{YELLOW}}Warning: gh CLI is not installed{{NORMAL}}"
        echo "Using direct API calls (subject to rate limits)"
        echo ""
        echo "For better performance, install gh CLI:"
        echo "  $INSTALL_CMD"
        echo ""
    fi

    # Check if database exists
    if [ ! -f "videos.db" ]; then
        echo "{{RED}}Error: videos.db not found{{NORMAL}}"
        echo "Run 'just fetch-youtube-videos' first."
        exit 1
    fi

    echo "{{GREEN}}Linking YouTube videos to blog posts...{{NORMAL}}"
    # shellcheck disable=SC1083
    go run link-blog-posts.go {{DRY_RUN}}

# Generate blog posts for YouTube videos missing blog posts (6+ months old)
[working-directory("individuals/chicks/youtube")]
[group('youtube')]
generate-blog-posts DRY_RUN="--dry-run":
    #!/usr/bin/env bash
    set -euo pipefail

    # Check if go is installed using helper
    INSTALL_CMD=$(just _get_install_cmd go golang-go)
    just _require_command go "Install with:\n  $INSTALL_CMD\n  Or see: https://go.dev/doc/install"

    # Check if database exists
    if [ ! -f "videos.db" ]; then
        echo "{{RED}}Error: videos.db not found{{NORMAL}}"
        echo "Run 'just fetch-youtube-videos' first."
        exit 1
    fi

    # Check if template exists
    if [ ! -f "template.md" ]; then
        echo "{{RED}}Error: template.md not found{{NORMAL}}"
        exit 1
    fi

    echo "{{GREEN}}Generating blog posts for YouTube videos...{{NORMAL}}"
    # shellcheck disable=SC1083
    go run generate-blog-posts.go {{DRY_RUN}}
