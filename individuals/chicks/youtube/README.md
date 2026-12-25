# YouTube Video Database

Database of public videos and shorts from the
[ChristopherHicksFINI YouTube channel](https://www.youtube.com/@ChristopherHicksFINI).

## Quick Start

```bash
# Fetch video metadata and create/update database
just fetch-youtube-videos

# Download playlist metadata as JSON
just download-youtube-playlist PLj1L6ffGFWPsNl__2w5oIW8NBAPWGV6tV cover_songs.json
just download-youtube-playlists   # Recreate all playlist JSON files

# Extract audio from a playlist as mp3 files (e.g. for a Creative-Tonie)
just extract-youtube-audio PLj1L6ffGFWPsNl__2w5oIW8NBAPWGV6tV

# Calculate total playlist play time (checks the 90-minute Creative-Tonie fit)
just playlist-length PLj1L6ffGFWPsNl__2w5oIW8NBAPWGV6tV

# Create the "All Liked Music Videos" playlist from liked YouTube music videos
just create-tonies2-playlist        # Dry-run mode (shows what would be created)
just create-tonies2-playlist ""     # Actually create the playlist

# Link videos to blog posts on chicks.net
just link-youtube-blog-posts        # Dry-run mode (shows what would be updated)
just link-youtube-blog-posts ""     # Actually update the database

# Generate blog posts for videos without posts (6+ months old)
just generate-blog-posts            # Dry-run mode (shows what would be generated)
just generate-blog-posts ""         # Actually generate files

# View database in browser
just youtube-db

# Check database status
just youtube-status
```

## Requirements

- Python 3.x
- yt-dlp: `pip install yt-dlp` or `brew install yt-dlp`
- uv (runs tonies2-playlist.py and auto-installs ytmusicapi):
  `curl -LsSf https://astral.sh/uv/install.sh | sh`
- jq (pretty-prints playlist JSON, sums playlist durations): `brew install jq`
- ffmpeg (audio extraction): `brew install ffmpeg`
- SQLite3 (usually pre-installed)
- Go (for blog post linking): `brew install go` or see <https://go.dev/doc/install>
- Git (for blog post linking, usually pre-installed)

## Database Schema

### videos table

| Column | Type | Description |
| ------ | ---- | ----------- |
| video_id | TEXT | YouTube video ID (primary key) |
| title | TEXT | Video title |
| description | TEXT | Video description |
| upload_date | TEXT | Upload date (YYYYMMDD format) |
| duration | INTEGER | Duration in seconds |
| view_count | INTEGER | Number of views |
| like_count | INTEGER | Number of likes |
| comment_count | INTEGER | Number of comments |
| video_type | TEXT | 'video' or 'short' |
| url | TEXT | Full YouTube URL |
| thumbnail_url | TEXT | Thumbnail image URL |
| tags | TEXT | JSON array of tags |
| categories | TEXT | JSON array of categories |
| fetched_at | TEXT | ISO timestamp when data was fetched |
| width | INTEGER | Video width in pixels |
| height | INTEGER | Video height in pixels |
| fps | REAL | Frames per second |
| blog_url | TEXT | Corresponding blog post URL on chicks.net (if exists) |

### fetch_history table

Tracks each time the data was fetched:

| Column | Type | Description |
| ------ | ---- | ----------- |
| id | INTEGER | Auto-increment ID |
| fetched_at | TEXT | ISO timestamp |
| videos_count | INTEGER | Number of videos processed |
| success | INTEGER | 1 if successful, 0 if failed |

## Manual Usage

### Fetch videos

```bash
cd individuals/chicks/youtube
./fetch-videos.py
```

### View in Datasette

```bash
datasette videos.db -o
```

### Query with SQLite

```bash
sqlite3 videos.db
```

Example queries:

```sql
-- Count videos vs shorts
SELECT video_type, COUNT(*) FROM videos GROUP BY video_type;

-- Most viewed videos
SELECT title, view_count, url FROM videos ORDER BY view_count DESC LIMIT 10;

-- Videos by upload year
SELECT substr(upload_date, 1, 4) as year, COUNT(*) as count
FROM videos GROUP BY year ORDER BY year DESC;

-- Average duration by type
SELECT video_type, AVG(duration) as avg_duration
FROM videos GROUP BY video_type;
```

## Data Collection

The script uses yt-dlp to extract metadata without downloading videos:

1. Fetches the list of all videos from the channel
2. For each video, retrieves detailed metadata
3. Stores or updates records in SQLite database
4. Records fetch timestamp in history table

Video type classification:

- **short**: Videos ≤60 seconds or with `/shorts/` in URL
- **video**: All other videos

## Playlist Metadata

YouTube playlist metadata can be saved as JSON files (playlist info plus a
flat list of entries, without downloading any videos):

```bash
# Both a bare playlist ID and a full playlist URL work
just download-youtube-playlist PLj1L6ffGFWPsNl__2w5oIW8NBAPWGV6tV cover_songs.json
just download-youtube-playlist 'https://youtube.com/playlist?list=PLj1L6ffGFWPsNl__2w5oIW8NBAPWGV6tV' cover_songs.json
```

Downloads go to a temp file first, so a failed fetch never clobbers an
existing JSON file. The JSON is yt-dlp's raw `--dump-single-json` output,
pretty-printed through `jq` so diffs stay readable. Note the raw format
includes per-request signed thumbnail URLs and current view counts, so
re-downloading an unchanged playlist still produces a large diff.

To recreate all playlist files at once:

```bash
just download-youtube-playlists
```

Current playlist files:

| File | Title | Playlist ID |
| ---- | ----- | ----------- |
| `cover_songs.json` | Cover songs | PLj1L6ffGFWPsNl__2w5oIW8NBAPWGV6tV |
| `fun_songs.json` | Fun songs | PL2B065C08C418EC58 |
| `learning_spanish_songs.json` | Learning Spanish Songs | PLj1L6ffGFWPt054TO8HQsOrPo1Lbc6KFr |
| `music_videos_by_chicks.json` | Music Videos by Chicks | PLj1L6ffGFWPvX5qs5s_U8EnxdZPsp_9A5 |
| `sawyer_tonies_1.json` | Sawyer Tonies 1 | PLGy4wkCuxqNg |

To check how long a playlist runs (metadata only - nothing downloads),
use the `playlist-length` recipe. It accepts a playlist URL, a bare
playlist ID, or one of the saved JSON files listed above:

```bash
just playlist-length PLj1L6ffGFWPsNl__2w5oIW8NBAPWGV6tV
just playlist-length cover_songs.json
```

It reports the track count and total duration, flags videos that have no
duration data, and notes whether the total fits within a 90-minute
Creative-Tonie.

It also guesses how long the playlist will run as mp3s. `extract-youtube-audio`
trims silence from both ends of each track, and three playlists checked in
December 2026 came out 2.4-3.5% shorter than YouTube's numbers, so the
recipe knocks off 3%. Your mileage may vary: most tracks lose only a few
seconds, but a music video with a long quiet intro or outro can lose a
minute. A playlist a little over 90 minutes gets a "probably fits once
trimmed" note instead of a warning; check the real mp3 total after
extracting before you load up the Tonie.

## Audio Extraction

The `extract-youtube-audio` recipe turns a playlist into audio files - handy
for loading a [Creative-Tonie](https://us.tonies.com/pages/creative-tonies)
via my.tonies.com, or just for offline listening:

```bash
# Bare playlist IDs and full playlist URLs both work. This saves mp3s to
# individuals/chicks/youtube/audio/ (the default, excluded from git).
just extract-youtube-audio PLj1L6ffGFWPsNl__2w5oIW8NBAPWGV6tV

# Custom output directory (absolute paths work too)
just extract-youtube-audio PLj1L6ffGFWPsNl__2w5oIW8NBAPWGV6tV ~/Downloads/tonie-mix

# m4a instead of mp3
just extract-youtube-audio PLj1L6ffGFWPsNl__2w5oIW8NBAPWGV6tV audio m4a

# Leave the silence at the start and end of each track alone
just extract-youtube-audio PLj1L6ffGFWPsNl__2w5oIW8NBAPWGV6tV audio mp3 false
```

How it behaves:

- Reports the playlist's total duration first and warns when it exceeds
  90 minutes, the capacity of a Creative-Tonie. Informational only.
- Files are named `NN - Title.mp3`; the zero-padded number preserves
  playlist order, which becomes track order on the Tonie.
- Metadata (title, artist) is embedded so the mytonies app shows real
  track names instead of filenames.
- Silence (below -50dB) is trimmed from the start and end of each track;
  quiet passages mid-song are left alone. Trimming stops at the first
  sound, so a click before the music keeps whatever follows it. Files
  that are already extracted don't get trimmed on a re-run - delete them
  first.
- mp3, m4a, opus, flac, and wav all work. mp3 and m4a upload fine to a
  Creative-Tonie. Trimming always re-encodes; with trimming off, m4a and
  opus are copied without re-encoding when the source already matches.
- Trimmed m4a is made from YouTube's opus audio, and trimmed opus from
  its AAC audio. If a video has no opus audio, its m4a is kept untrimmed.
  If it has no AAC audio, opus skips it with an error, so check for
  missing tracks if you see the warning at the end; turning trimming off
  gets around that. mp3 isn't affected.
- Trimming holds each whole track in memory. That's fine for songs, but
  an hour-long mix will use a lot of RAM.
- One dead or private video doesn't stop the batch; the run finishes and
  reports any failures after the summary.
- Re-runs skip tracks that are already extracted. Filenames key off the
  playlist position, so if you reorder or trim the playlist, delete the
  output directory first to avoid stale files from the old order (the
  two-digit index also assumes fewer than 100 tracks).
- Output paths are relative to `individuals/chicks/youtube` unless you
  pass an absolute path.

Note: extracting audio from YouTube is fine for your own uploads and
CC-licensed content, but downloading other creators' music is a gray area
that's between you and YouTube's terms of service.

## Tonies Playlists

The `tonies2-playlist.py` script builds the **"All Liked Music Videos"**
YouTube playlist: every music video liked on YouTube that is not already
on ["Sawyer Tonies 1"](https://youtube.com/playlist?list=PLGy4wkCuxqNg)
(the current Creative-Tonie playlist, migrated from Spotify with
Soundiiz).

```bash
just create-tonies2-playlist        # Dry-run mode (shows what would be created)
just create-tonies2-playlist ""     # Actually create the playlist
```

How it decides what goes in:

- Source is the account's **Liked Videos** list (the special `LL`
  playlist), read with yt-dlp using Chrome's cookies. It is *not* the
  YouTube Music "Liked Music" list - those are separately-liked tracks
  (old Spotify-era likes here) and stay disjoint from videos liked on
  YouTube itself.
- A video makes the cut when YouTube categorizes it as **Music**.
  Roughly a tenth of liked music titles don't look musical at all, so
  nothing is pre-filtered by title: every liked video gets its category
  checked. If the filter drops something wrongly, `--include-ids ID`
  forces it in.
- Videos already on Sawyer Tonies 1 are excluded; everything else goes
  in newest-liked first, uncapped (the 90-minute Creative-Tonie limit
  only matters at extraction time - see `playlist-length`).

One-time setup:

1. Be logged into YouTube in Chrome. The first run makes macOS ask for
    Keychain access so yt-dlp can read Chrome's cookies - click
    **Always Allow**.
2. Create the ytmusicapi auth file for playlist creation:

    ```bash
    cd individuals/chicks/youtube
    uvx ytmusicapi browser
    ```

    (writes `browser.json`, gitignored; re-run if it ever expires)

How it behaves:

- The first run scans every liked video for its category - the `LL`
  playlist caps at 5000. YouTube rate-limits the account after 15-20
  minutes of scanning, so a big list takes several passes spread over
  a few hours. Results are cached in `tonies2-cache.json` (gitignored),
  so later runs only scan newly liked videos; responses that arrive
  without category data are not cached, so they are retried next run.
- YouTube rate-limits the account if the scan runs too hot (the block
  lasts about an hour). The script paces itself with a small delay
  between requests and stops early rather than fighting the block -
  progress stays cached, and re-running resumes where it left off.
- One-shot by design: if an "All Liked Music Videos" playlist already
  exists, the script refuses to touch it. `--force` switches to add-only
  mode - it adds missing tracks but never removes or reorders anything,
  so manual curation on YouTube survives.
- The playlist is created as **private** (`--privacy public` or
  `unlisted` to change).
- Useful flags: `--limit 200` for a quick subset test, `--workers 2` +
  `--sleep 1` if the scan keeps getting rate-limited, `--exclude-ids`
  to leave something out, `--refresh` to discard the cache.

After creation, the next Creative-Tonie is one recipe away:

```bash
just extract-youtube-audio <new playlist ID>
```

## Blog Post Linking

The `link-blog-posts.go` program automatically finds and links YouTube videos to their
corresponding blog posts on <https://www.chicks.net>:

```bash
# Run in dry-run mode to see what would be updated
just link-youtube-blog-posts

# Actually update the database
just link-youtube-blog-posts ""
```

How it works:

1. Clones/updates the <https://github.com/chicks-net/www-chicks-net> repository to `/tmp`
2. Searches all blog posts for YouTube video IDs in the content
3. Matches videos to blog posts by detecting YouTube URLs (watch, shorts, youtu.be)
4. Converts blog post filenames to proper URLs (e.g., `2024-07-22-first-youtube-short.md` → `https://www.chicks.net/2024/07/22/first-youtube-short/`)
5. Updates the `blog_url` field in the database
6. Lists all unmatched videos with their dates, titles, and YouTube URLs

The program is fast and efficient, processing hundreds of blog posts in seconds by working
with a local git clone rather than making individual API requests.

Example output:

```ShellOutput
✓ Found match for 'Baby shark at bakery'
  Video ID: Vyn-ayBwmrw
  Blog post: 2024-07-22-first-youtube-short.md
  URL: https://www.chicks.net/2024/07/22/first-youtube-short/

==================================================
Summary: Matched 7 out of 17 videos

==================================================
Videos without blog posts (10):

2025-12-30  Goat Cabinet Shop                     https://www.youtube.com/watch?v=MCl1Jf_WoyQ
2025-12-08  Gary with a Fez On!                   https://www.youtube.com/watch?v=2I_tEb-y5aQ
...
```

## Blog Post Generation

The `generate-blog-posts.go` program automatically creates draft blog posts for YouTube
videos that don't have blog posts yet (and are at least 6 months old):

```bash
# Run in dry-run mode to see what would be generated
just generate-blog-posts

# Actually generate the blog post files
just generate-blog-posts ""
```

How it works:

1. Queries the database for videos without `blog_url` that are at least 6 months old
2. Reads the `template.md` file for blog post structure
3. Fills in template variables with video metadata:
    - `${TITLE}` → Video title
    - `${POST_DATA_ISO}` → Upload date in ISO 8601 format
    - `${SOMETHING_FUNNY}` → Auto-generated description
    - `${YOUTUBE_URL}` → Full YouTube URL
    - `${FILENAME}` → Sanitized filename from title
    - `${YOUTUBE_DESCRIPTION}` → Video description
    - `${YOUTUBE_ID}` → YouTube video ID
4. Generates markdown files in `individuals/chicks/youtube/generated/` directory
5. Creates filenames from titles (lowercase, alphanumeric, hyphen-separated)

The generated files are excluded from git (see `.gitignore`) and can be manually reviewed
and copied to the blog repository as needed.

Example output:

```ShellOutput
Found 1 video(s) without blog posts from at least 6 months ago:

- Before the flower market (20250116)
  → generated/before-the-flower-market.md
  ✓ Created generated/before-the-flower-market.md

Generated 1 blog post(s) in generated/
```

## Updates

Re-run `just fetch-youtube-videos` to update the database with latest metrics
(view counts, like counts, etc.) and any new videos.

The script uses `INSERT OR REPLACE` so existing videos will be updated with
current data.

## Files

- `fetch-videos.py` - Main script to fetch and store video metadata
- `tonies2-playlist.py` - Creates the "All Liked Music Videos" playlist from liked music videos
- `link-blog-posts.go` - Go program to link videos to blog posts
- `generate-blog-posts.go` - Go program to generate blog posts from template
- `template.md` - Blog post template with variable placeholders
- `videos.db` - SQLite database (created after first run)
- `*.json` - Downloaded playlist metadata files (see Playlist Metadata)
- `browser.json` - ytmusicapi auth for tonies2-playlist.py (created by
  `uvx ytmusicapi browser`, excluded from git)
- `tonies2-cache.json` - Liked-video category cache for tonies2-playlist.py
  (excluded from git)
- `generated/` - Directory for generated blog posts (excluded from git)
- `audio/` - Extracted playlist audio files (created by extract-youtube-audio, excluded from git)
- `go.mod`, `go.sum` - Go module dependencies
- `README.md` - This file

## Notes

- No YouTube API key required (uses yt-dlp scraping)
- Respects YouTube's rate limits through yt-dlp
- Fetching all videos may take several minutes depending on channel size
- Timestamps are in UTC
- Tags and categories stored as JSON arrays for easier querying
