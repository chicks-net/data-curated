# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working
with code in this repository.

## Repository Overview

This is a data-curated collection repository containing various datasets
organized by topic. The repository is primarily focused on data collection,
curation, and conversion into different formats for analysis tools like
Datasette and SQLite.

## Repository Structure

- `duolingo/` - Spanish learning character data in TOML format with build scripts
- `lottery/` - NY lottery winning numbers (CSV) + CA lottery jackpot tracker (Go/SQLite)
- `us-states/` - US state data with CSV, TSV, and SQLite versions
- `us-cities/` - US city data from Census Bureau (coordinates, population 2010-2020)
- `good-sites/` - Curated list of useful websites
- `individuals/` - Personal data collections and projects (including SwitchBot sensor readings in `individuals/chicks/switchbot/`)
- `us-presidents/` - US president data
- `us-restaurants/` - US restaurant density analysis by county (Census API)
- `.just/` - Shared justfile modules for workflow automation (from template-repo)

## Development Workflow

The repository uses `just` for development workflow automation. The justfile
imports modules from `.just/` directory:

- `gh-process.just` - Git/GitHub PR workflow automation
- `compliance.just` - Repository health checks for community standards
- `shellcheck.just` - Bash script linting for just recipes
- `repo-toml.just` - `.repo.toml` configuration management
- `template-sync.just` - Template repository sync utilities
- `copilot.just` - GitHub Copilot review integration
- `pr-hook.just` - PR workflow hook automation

### Branch workflow

1. `just branch <name>` - Create new branch with timestamp: `$USER/YYYY-MM-DD-name`
2. Make changes and commit
3. `just pr` - Create PR using last commit message as title, watches checks
4. `just merge` - Squash-merge PR, delete branch, return to main with pull
5. `just sync` - Escape from branch back to main without merging

### Lottery commands

- `just install-lottery-deps` - Install prerequisites (Go, wget, sqlite3)
- `just fetch-jackpots` - Fetch California lottery jackpots, show recent results
- `just jackpot-status` - Show database age and when data was last updated
- `just lottery-fuzz [FUZZTIME] [FUZZTARGET]` - Fuzz the jackpot-checker Go code (default 30s per target; seeds run in go-test)
- `just download-lottery-numbers` - Download NY lottery winning numbers (CSV)
- `just analyze-megamillions` - Analyze Mega Millions number frequency (requires R)
- `just analyze-megamillions-pl` - Additional Mega Millions analysis variant (requires R)
- `just analyze-powerball` - Analyze Powerball number frequency (requires R)
- `just analyze-jackpots` - Analyze California lottery jackpot trends (requires R)
- `just lottery-update-all` - Complete lottery update cycle: check status, download data, run all analyses, stage changes (requires being on a branch)

### Blog analysis commands

- `just count-posts` - Count blog posts per month from chicks.net
- `just graph-posts` - Generate graph from blog post CSV data (all months)
- `just graph-posts-36` - Generate graph for the last 36 months of blog posts

### US cities commands

- `just setup-state <STATE> [STATE...]` - Download and import Census data for state(s)
- `just download-census-data <STATE>` - Download Census data for a single state
- `just import-census-data <STATE> [STATE...]` - Import downloaded Census data to SQLite
- `just cities-db` - Open cities.db in Datasette browser

### GitHub commands

- `just fetch-commits` - Fetch recent GitHub commit history (incremental: 30 days behind the newest stored commit)
- `just fetch-commits-full` - Re-sweep all GitHub commit history since 2020 (slow; many Search API calls)
- `just fetch-historical-commits` - Fetch commit history from 2008-2019 (hybrid GraphQL+REST approach)
- `just fetch-contributions` - Fetch complete contribution history (2011-present)
- `just fetch-comments` - Fetch comments on external projects (issues, commits, discussions, gists)
- `just commit-stats` - Show commit database statistics
- `just contribution-stats` - Show contribution database statistics
- `just comment-stats` - Show comment statistics (external projects only)
- `just contribution-monthly [MONTHS]` - Show monthly contribution totals (default: 24 months)
- `just contribution-streaks [LIMIT]` - Show longest contribution streaks (default: 10)
- `just analyze-contributions` - Analyze contribution trends with visualizations (requires R)
- `just graph-contributions-monthly <USER>` - Graph any GitHub user's monthly contribution totals from the GitHub API, with your 12-month average as a purple reference line, into `.cache/` and open it (requires R and `gh`)
- `just analyze-commits` - Analyze commit patterns (by hour, emoji usage) with visualizations (requires R)
- `just commits-db` - Open commits.db in Datasette browser
- `just contributions-db` - Open contributions.db in Datasette browser
- `just comments-db` - Open comments.db in Datasette browser
- `just review-coverage` - Analyze code review bot coverage across all repos
- `just analyze-reviews` - Analyze bot review coverage over time (requires R)
- `just analyze-review-timing` - Analyze bot review timing (requires R)
- `just reviews-db` - Open reviews.db in Datasette browser
- `just github-update-all` - Complete GitHub update cycle: fetch all data, run analyses, stage changes, show db status (requires being on a branch)
- `just trigger-github-update [FORCE]` - Manually trigger the nightly GitHub Update workflow via workflow_dispatch (FORCE=true bypasses the workflow's same-day duplicate guard)

### R package management

- `just install-r-deps` - Install all R packages used in this repository
- `just install-r-package <PACKAGE>` - Install or update a single R package (e.g., zoo, ggplot2, dplyr)

### Restaurant data commands

- `just analyze-restaurants` - Analyze US restaurant density by county (requires Census API key)
- `just map-restaurants [filename]` - Generate restaurant density map by county (requires Census API key)

### YouTube commands

- `just download-youtube-playlist <PLAYLIST> <OUTPUT>` - Download YouTube playlist metadata as JSON (accepts a full playlist URL or bare playlist ID)
- `just download-youtube-playlists` - Recreate all playlist metadata JSON files (cover, fun, learning Spanish, music videos, Sawyer Tonies 1)
- `just extract-youtube-audio <PLAYLIST> [OUTPUT_DIR] [FORMAT] [TRIM]` - Extract audio from a YouTube playlist (default mp3 into individuals/chicks/youtube/audio/, gitignored; accepts full playlist URL or bare playlist ID; trims silence from the start and end of each track unless TRIM is `false`; warns if playlist exceeds the 90-minute Creative-Tonie capacity)
- `just playlist-length <PLAYLIST>` - Calculate total play time of a YouTube playlist (accepts full playlist URL, bare playlist ID, or a saved playlist metadata JSON file; estimates the mp3 length after silence trimming as ~3% shorter, YMMV; notes whether it fits a 90-minute Creative-Tonie)
- `just create-tonies2-playlist [DRY_RUN]` - Create the "All Liked Music Videos" YouTube playlist from music videos liked on YouTube that aren't on "Sawyer Tonies 1" (defaults to --dry-run, pass "" to create; reads liked videos via Chrome cookies; needs one-time `uvx ytmusicapi browser` setup; first run scans every liked video, cached in tonies2-cache.json afterward)
- `just fetch-youtube-videos` - Fetch video metadata from ChristopherHicksFINI YouTube channel
- `just link-youtube-blog-posts [DRY_RUN]` - Link videos to blog posts (defaults to --dry-run, pass "" to update)
- `just generate-blog-posts [DRY_RUN]` - Generate blog posts for videos without posts (6+ months old, defaults to --dry-run, pass "" to generate)
- `just youtube-db` - Open videos.db in Datasette browser
- `just youtube-status` - Show database statistics and recent videos

### Music commands

- `just fetch-lyrics [CSV]` - Fetch song lyrics from LRCLIB into SQLite (default: Liked Songs; accepts any Exportify CSV)
- `just detect-languages` - Detect lyric languages with langdetect and store in lyrics.db
- `just language-breakdown` - Print language breakdown and write language-breakdown.csv
- `just language-playlists [args]` - Sync private Spotify playlists per lyrics-detected language (e.g. `Lang: fr (French)`) plus an `Instrumental Songs` playlist (needs .env credentials; `--dry-run` shows the plan; `--instrumental-only` / `--skip-instrumental`)
- `just lyrics-status` - Show lyrics database statistics
- `just lyrics-db` - Open lyrics.db in Datasette browser

### PDF scans commands

- `just fetch-pdf-metadata [FOLDER_ID]` - Fetch PDF file metadata from a Google Drive folder via `gog` (defaults to `folder_id` in `config.toml`; `--no-recurse` disables subfolder recursion)
- `just count-pdf-pages` - Count pages in scanned PDFs by downloading each file temporarily via `gog` (incremental: unchanged files are skipped; `--limit N` smoke tests, `--dry-run` shows the plan, `--retry-errors` re-attempts encrypted/unparseable files)
- `just analyze-pdf-pages` - Graph pages scanned per month and cumulatively over time (requires R)
- `just pdf-scans-test` - Run the pdf-scans unit tests (fetch + page counter)
- `just pdf-scans-db` - Open pdfs.db in Datasette browser
- `just pdf-scans-status` - Show database statistics (totals, pages counted, trashed count, files by year, largest files; warns when the last fetch recorded failures)

### SwitchBot commands

- `just fetch-switchbot [args]` - Scan for SwitchBot sensors over Bluetooth, record live advert readings, download new on-device history (Meter/Meter Plus/Outdoor Meter) into switchbot.db, and with `--cloud` also download history from SwitchBot's cloud (Hub 2/Meter Plus; needs the account login in `.env`; defaults to 90 days, `--cloud-days N` changes that) (`--dry-run`, `--no-history`, `--device MAC`, `--max-requests N`)
- `just analyze-switchbot` - Graph daily temperature and humidity per sensor, plus an hour-of-day temperature heatmap (requires R; cloud history wins over on-device history for the same day)
- `just switchbot-status` - Show devices, on-device and cloud history ranges, and latest readings
- `just switchbot-test` - Run the switchbot unit tests (no Bluetooth needed)
- `just switchbot-db` - Open switchbot.db in Datasette browser

### Games commands

- `just analyze-the-tower` - Analyze The Tower playlog data (requires R)
- `just fetch-the-tower [FORCE]` - Fetch the PlayLog sheet from Google Sheets with `gog` into the_tower_playlog.tsv (pads rows to 16 columns; refuses to overwrite on a failed fetch, changed header, over-wide rows, or shrinking line count — pass `force` to allow shrinking)
- `just update-the-tower` - Fetch the playlog with `gog` (needs `brew install openclaw/tap/gogcli` and `gog auth setup`), regenerate analysis, stage the-tower changes (creates its own branch)
- `just games-emojis [-v]` - Suggest 3 random emojis not yet used in commit titles touching individuals/chicks/games (`-v`/`--verbose` also lists used emojis with counts)

### GitHub contributor ranking commands

- `just daily-ranking <DIR> [OUTPUT] [BRANCH]` - Generate daily contributor rankings from a repo's git history (outputs JSONL)
- `just daily-ranking-viewer <filename>` - Interactive TUI viewer for daily ranking JSONL files
- `just repo-preview <repo>` - Download a repo and analyze its contributors
- `just repo-to-movie <repo> <logo>` - Create an MP4 animation from repo contributor history

### Other commands

- `just datasette <DB>` - Open any SQLite database in Datasette browser
- `just db-status` - Show age and status of all databases
- `just go-update-modules [MODULE]` - Update Go module dependencies in all modules, or a single one (e.g. lottery), then verify with go-test; complements Renovate's dependency PRs
- `just add_sound_to_movie <input_video> <input_audio>` - Merge audio into a video file
- `just walkthrough-pdf` - Convert LinearWalkthrough.md to PDF
- `just prweb` - Open current branch's PR in browser
- `just release <version>` - Create GitHub release with generated notes
- `just` or `just list` - Show all available commands

## Linting and CI/CD

Markdown linting runs automatically via GitHub Actions on pushes/PRs:

- Uses `markdownlint-cli2-action` on all `*.md` files
- Excludes: `.github/pull_request_template.md`, `duolingo/character_reference.md`
  (plus `.opencode/**`), configured in `.markdownlint-cli2.yaml`
- Local check: `npx markdownlint-cli2 "**/*.md"`

EditorConfig compliance is enforced by `editorconfig.yml`, backed by
`.editorconfig` and `.editorconfig-checker.json` (which only excludes
raw data files — `.tsv`, `review-count.txt`, `DESCRIPTION` — plus the
SVG-template string in `graph-generator.go`).  Local check:
`editorconfig-checker`

zizmor (GitHub Actions security analysis) runs via `zizmor.yml`, configured
by `zizmor.yml` at repo root.  Local check: `zizmor -q .github/workflows`

Go code is guarded by `go.yml`, which runs the `go-test` just recipe so
CI and local checks cannot drift: every module found via `go.mod` runs
`go build ./...`, `go vet ./...`, and `go test -race ./...` (modules that
hold several standalone `main()` programs are compiled per file instead),
the standalone programs in `individuals/chicks/blog` are built
individually, and `gofmt` checks every tracked `.go` file.  The recipe
also writes a merged coverage profile (repo-relative paths) to
`coverage/all.profile`, which `go.yml` uploads to Codecov via OIDC
(no token secret; `codecov.yml` keeps coverage informational with a PR
summary comment).  Local check: `just go-test`

Other automated workflows:

- `claude.yml` - Claude Code responds to @claude mentions in issues/PRs/comments
- `claude-code-review.yml` - Automated code reviews via Claude
- `github-update.yml` - Scheduled GitHub data fetch (runs `just github-update-all`)
- `actionlint.yml` - Lints GitHub Actions workflow files
- `checkov.yml` - Security and compliance scanning
- `scorecards.yml` - OpenSSF Scorecard security posture analysis
- `auto-assign.yml` - Automatically assigns PRs to the repo owner
- `codeql.yml` - CodeQL security scanning (Go, Python)
- `go.yml` - Builds, vets, and tests all Go modules (`go test -race`), plus a gofmt check, and uploads the merged coverage profile to Codecov (OIDC auth, informational status)
- `fuzz.yml` - Weekly scheduled native Go fuzzing of the lottery jackpot-checker (runs `just lottery-fuzz`; seeds run in go.yml)
- `dependency-review.yml` - Scans dependency changes in PRs for vulnerabilities
- `gitleaks.yml` - Secret detection
- `renovate-validate.yml` - Validates `.github/renovate.json`

Files owned locally (not managed by template CHECKSUMS): `.editorconfig`,
`.editorconfig-checker.json`, `zizmor.yml`, `.markdownlint-cli2.yaml`

## Data Operations

### Viewing data

- `datasette <database>.db -o` - Open SQLite database in browser
- Example: `datasette us-states/states.db -o`

### Conversion and build scripts

Individual directories contain build/import scripts:

- `duolingo/build-character.sh` - TOML → markdown character reference
- `us-states/import.sh` - CSV → SQLite database
- `us-cities/scripts/download-census-data.sh` - Download Census Bureau data for states
- `us-cities/scripts/import-to-sqlite.py` - Import Census data into SQLite
- `individuals/chicks/google-maps/process-reviews.sh` - Process Google Maps review data
- `individuals/chicks/youtube/fetch-videos.py` - Fetch YouTube video metadata using yt-dlp

Most data operations are now integrated into the justfile (see commands above).

### Go programs

The repository contains several Go programs:

- `lottery/jackpot-checker.go` - Fetches Mega Millions and Powerball jackpots from California Lottery API
  - Run with: `just fetch-jackpots` (preferred) or `cd lottery && go run jackpot-checker.go`
  - Stores data in `lottery/jackpots.db` SQLite database
  - See lottery/JACKPOT-README.md for full documentation
- `individuals/chicks/blog/post-counter.go` - Counts blog posts per month from chicks.net
  - Run with: `just count-posts`
  - Generates timestamped CSV files with monthly post counts
- `individuals/chicks/blog/graph-generator.go` - Generates PNG graphs from blog post CSV data
  - Run with: `just graph-posts` or `just graph-posts-36`
  - Creates timestamped PNG files visualizing post frequency over time
- `individuals/chicks/github/commit-history.go` - Fetches GitHub commit history via Search API
  - Run with: `just fetch-commits`
  - Incremental by default (30-day lookback, usually 2-3 Search API calls); `just fetch-commits-full` re-sweeps 2020-present
  - Stores commits in `commits.db`
  - See individuals/chicks/github/README.md for full documentation
- `individuals/chicks/github/github-contributions.go` - Fetches complete GitHub contribution history via GraphQL API
  - Run with: `just fetch-contributions`
  - Stores daily contribution counts from 2011-present in `contributions.db`
  - Includes all contribution types (commits, PRs, issues, reviews)
  - See individuals/chicks/github/README.md for full documentation
- `individuals/chicks/github/historical-commits.go` - Fetches GitHub commits from 2008-2019 via hybrid GraphQL+REST approach
  - Run with: `just fetch-historical-commits`
  - Stores historical commits in `commits.db`
  - See individuals/chicks/github/README.md for full documentation
- `individuals/chicks/github/comment-fetcher.go` - Fetches comments on external GitHub projects via GraphQL API
  - Run with: `just fetch-comments`
  - Stores all comment types in `comments.db` (issues, commits, discussions, gists)
  - Filters and marks chicks-net/fini-net organization comments
  - Supports incremental updates
  - See individuals/chicks/github/README.md for full documentation
- `individuals/chicks/github/review-coverage.go` - Analyzes code review bot (Claude, Copilot) coverage across repos
  - Run with: `just review-coverage`
  - Stores coverage data in `reviews.db`
  - See individuals/chicks/github/README.md for full documentation
- `individuals/github-contrib/daily-ranking/daily-ranking.go` - Generates daily contributor rankings from git history
  - Run with: `just daily-ranking`
  - Outputs JSONL format for use with the viewer
- `individuals/github-contrib/daily-ranking-viewer/daily-ranking-viewer.go` - Interactive TUI for animated contributor ranking visualization
  - Run with: `just daily-ranking-viewer`
- `individuals/chicks/youtube/link-blog-posts.go` - Links YouTube videos to blog posts on chicks.net
  - Run with: `just link-youtube-blog-posts` (preferred) or `cd individuals/chicks/youtube && go run link-blog-posts.go --dry-run`
  - Clones www-chicks-net repo and searches for videos in blog posts
  - Updates `blog_url` field in `videos.db` when matches are found
  - Fast local search (processes 370 blog posts in seconds)
  - See individuals/chicks/youtube/README.md for full documentation
- `individuals/chicks/youtube/generate-blog-posts.go` - Generates blog posts for YouTube videos missing posts
  - Run with: `just generate-blog-posts` (preferred) or `cd individuals/chicks/youtube && go run generate-blog-posts.go --dry-run`
  - Finds videos without blog posts that are at least 6 months old
  - Uses template.md to generate markdown blog posts
  - Outputs generated files to `individuals/chicks/youtube/generated/` directory
  - Defaults to dry-run mode (pass empty string to actually generate)
- `individuals/github-contrib/snapshot-contributors/contributor-fetcher.go` - Fetches contributor statistics for any GitHub repo
  - Run with: `cd individuals/github-contrib/snapshot-contributors && go run contributor-fetcher.go <owner/repo>`
  - Uses GitHub `/repos/{owner}/{repo}/stats/contributors` API via `gh` CLI auth
  - Outputs CSV named `<owner>-<repo>-contributors-<YYYYMMDD>.csv` with commits/additions/deletions/rankings
  - Import to SQLite with companion `import-to-sqlite.sh <csv-file>`
  - First API request may be slow (GitHub computes stats on demand; retries if 202 returned)
  - Enable JSON logging with `JSON_LOGS=true`

### Python programs

The repository contains Python programs for data fetching and processing:

- `individuals/chicks/youtube/tonies2-playlist.py` - Creates the "All Liked Music Videos" YouTube playlist from music videos liked on YouTube
  - Run with: `just create-tonies2-playlist` (preferred) or `cd individuals/chicks/youtube && uv run tonies2-playlist.py --dry-run`
  - Source is the Liked Videos list (LL) read via yt-dlp with Chrome cookies; keeps videos YouTube categorizes as Music, minus what's already on "Sawyer Tonies 1" (PLGy4wkCuxqNg)
  - Creates the playlist via ytmusicapi (one-time `uvx ytmusicapi browser` auth; browser.json is gitignored); one-shot by default, `--force` switches to add-only
  - The first run scans every liked video for its category (LL caps at 5000); results cached in tonies2-cache.json (gitignored) so later runs only scan new likes
  - ytmusicapi dependency declared via PEP 723 inline metadata (uv auto-installs)
  - See individuals/chicks/youtube/README.md for full documentation
- `individuals/chicks/youtube/fetch-videos.py` - Fetches YouTube video metadata using yt-dlp
  - Run with: `just fetch-youtube-videos` (preferred) or `cd individuals/chicks/youtube && python3 fetch-videos.py`
  - Stores video metadata in `individuals/chicks/youtube/videos.db` SQLite database
  - Collects: title, description, upload date, duration, view count, like count, comment count, tags, blog_url, etc.
  - No YouTube API key required (uses yt-dlp scraping)
  - Companion Go program `link-blog-posts.go` links videos to blog posts on chicks.net
  - See individuals/chicks/youtube/README.md for full documentation
- `individuals/chicks/music/spotify/fetch-lyrics.py` - Fetches song lyrics from LRCLIB for Spotify playlist CSVs
  - Run with: `just fetch-lyrics` (preferred) or `cd individuals/chicks/music/spotify && uv run fetch-lyrics.py`
  - Stores plain and time-synced lyrics in `individuals/chicks/music/spotify/lyrics.db` SQLite database
  - Matching waterfall: LRCLIB exact match (artist/track/album/duration), then search validated by duration
  - Instrumentals tracked with their own status; the database caches results for incremental runs
  - No API key required; stdlib only
  - See individuals/chicks/music/spotify/README.md for full documentation
- `individuals/chicks/music/spotify/detect-languages.py` - Detects lyric languages with langdetect
  - Run with: `just detect-languages` (preferred) or `cd individuals/chicks/music/spotify && uv run detect-languages.py`
  - Stores top-2 language guesses with probabilities in the `track_languages` table in `lyrics.db`
  - Tags short, repetitive or low-probability results as low confidence; seeded for deterministic runs
  - Instrumentals and misses get no row, so `just language-breakdown` reports them as their own buckets
  - langdetect dependency declared via PEP 723 inline metadata (uv auto-installs)
  - See individuals/chicks/music/spotify/README.md for full documentation
- `individuals/chicks/music/spotify/language-playlists.py` - Syncs one private Spotify playlist per lyrics-detected language
  - Run with: `just language-playlists` (preferred) or `cd individuals/chicks/music/spotify && uv run language-playlists.py`
  - Reads track_languages in lyrics.db; creates/updates `Lang: <code> (<Language>)` playlists (e.g. `Lang: fr (French)`) idempotently (diff-based adds/removes; bare `Lang: <code>` names from earlier runs are renamed)
  - Skips `en` and low-confidence detections by default (`--include-english` / `--include-low-confidence` opt in)
  - Also syncs `Instrumental Songs` from lyrics status `instrumental` (not `not_found`, which often has vocals)
  - spotipy dependency declared via PEP 723 inline metadata (uv auto-installs); Spotify credentials come from gitignored .env
  - See individuals/chicks/music/spotify/README.md for full documentation
- `individuals/chicks/pdf-scans/fetch-pdfs.py` - Fetches scanned PDF metadata from Google Drive via gogcli (`gog drive ls`)
  - Run with: `just fetch-pdf-metadata` (preferred) or `cd individuals/chicks/pdf-scans && uv run fetch-pdfs.py`
  - Stores file metadata in `individuals/chicks/pdf-scans/pdfs.db` SQLite database
  - Collects: file size, created/modified time, trashed status, links, md5 checksum, etc. (no OCR, no downloads; `application/pdf` only)
  - File, folder, and last-modifying-user names are stored as SHA-256 hashes, never in cleartext — the repo is public; the free-text `description` field is not collected at all
  - Drive access via gogcli: one-time `brew install openclaw/tap/gogcli` + `gog auth setup` (guided Google Cloud / OAuth client flow; installation instructions live in the gogcli repo)
  - Reads `config.toml` for default `folder_id` and `recurse` setting; recurses subfolders by default
  - Stdlib only; no third-party dependencies
  - Unit tests in `test_fetch_pdfs.py` (run with `just pdf-scans-test`)
  - See individuals/chicks/pdf-scans/README.md for full documentation
- `individuals/chicks/pdf-scans/count-pages.py` - Counts pages in the scanned PDFs recorded in pdfs.db
  - Run with: `just count-pdf-pages` (preferred) or `cd individuals/chicks/pdf-scans && uv run count-pages.py`
  - Downloads each PDF to a throwaway temp file via `gog drive download`, counts pages with pypdf, deletes the download immediately — no contents are persisted, only the integer page count in the `page_counts` table
  - Incremental by MD5 checksum: unchanged files are never re-downloaded; transient download failures store NULL md5 and retry automatically; unparseable/encrypted PDFs get a `status` row and only re-attempt with `--retry-errors`
  - pypdf dependency declared via PEP 723 inline metadata (uv auto-installs)
  - Unit tests in `test_count_pages.py` (run with `just pdf-scans-test`)
  - Graphs pages over time via `pdf-pages-analysis/analyze-pdf-pages.R` (`just analyze-pdf-pages`, requires R)
  - See individuals/chicks/pdf-scans/README.md for full documentation
- `individuals/chicks/switchbot/fetch-switchbot.py` - Fetches SwitchBot temperature/humidity readings over Bluetooth LE and, with `--cloud`, from SwitchBot's cloud
  - Run with: `just fetch-switchbot` (preferred) or `cd individuals/chicks/switchbot && uv run fetch-switchbot.py`
  - Passive scan records live readings from advertisements (`observations` table), including the Hub 2
  - Downloads on-device history (~67 days at 2-minute intervals on a Meter Plus) over GATT with the unofficial, reverse-engineered read-only commands (`history` table); the Hub 2 doesn't support them
  - Incremental per recording slot; re-checks slot info each batch because the meter drops its oldest readings when full
  - `--cloud` downloads cloud history (one reading a minute, about two years) for each Hub 2 and Meter Plus in the database through the phone app's own undocumented API; it is the Hub 2's only history, runs about an hour behind, and needs the account's `SWITCHBOT_EMAIL`/`SWITCHBOT_PASSWORD` from a gitignored `.env` or the environment (the full-account login, not the Open API token)
  - Cloud readings go in their own `cloud_history` table (epoch milliseconds, plus light level for the Hub 2); asks for a month at a time, remembers when the cloud's oldest reading has been stored, and defaults to the last 90 days because the data is about 60 MB per device per year (`--cloud-days N` changes that)
  - bleak dependency declared via PEP 723 inline metadata (uv auto-installs); bleak is only imported inside the Bluetooth functions, so the unit tests need no dependencies; the cloud calls use the standard library
  - Unit tests in `test_fetch_switchbot.py` (run with `just switchbot-test`), including a FakeMeter for the download loop and a FakeCloud for the cloud download loop
  - See individuals/chicks/switchbot/README.md for full documentation

### R analysis scripts

The repository contains R scripts for statistical analysis and visualization.

**Installing R dependencies:**

- Run `just install-r-deps` to install all required R packages (tidyverse, DBI, RSQLite, zoo, lubridate, scales, censusapi)
- Or install individual packages with `just install-r-package <PACKAGE>`

**Analysis scripts:**

- `us-restaurants/analyze-restaurants.R` - Analyzes US restaurant density by county
  - Run with: `just analyze-restaurants`
  - Uses Census Bureau County Business Patterns (CBP) API
  - Combines restaurant establishment counts with ACS population data
  - Calculates restaurants per 10,000 residents
  - Requires free Census API key: <https://api.census.gov/data/key_signup.html>
  - Set key with: `export CENSUS_KEY=your_key_here` or add to `~/.Renviron`
  - See us-restaurants/README.md for detailed documentation

- `lottery/megamillions-analysis/analyze-megamillions.R` - Analyzes Mega Millions number frequency
  - Run with: `just analyze-megamillions`
  - Requires NY lottery CSV data (download with `just download-lottery-numbers`)
  - Generates frequency tables and visualizations
- `lottery/powerball-analysis/analyze-powerball.R` - Analyzes Powerball number frequency
  - Run with: `just analyze-powerball`
  - Requires NY lottery CSV data (download with `just download-lottery-numbers`)
  - Generates frequency tables and visualizations
- `lottery/jackpots-analysis/analyze-jackpots.R` - Analyzes California lottery jackpot trends
  - Run with: `just analyze-jackpots`
  - Uses `lottery/jackpots.db` (populated by `just fetch-jackpots`)
  - Generates 4 visualizations: trends, cash percentage, distribution, changes
  - See lottery/jackpots-analysis/README.md for details
- `individuals/chicks/pdf-scans/pdf-pages-analysis/analyze-pdf-pages.R` - Analyzes pages scanned over time
  - Run with: `just analyze-pdf-pages`
  - Uses `pdfs.db` (page counts populated by `just count-pdf-pages`)
  - Generates 2 visualizations: pages per month and cumulative pages over time
- `individuals/chicks/switchbot/switchbot-analysis/analyze-switchbot.R` - Analyzes SwitchBot temperature and humidity
  - Run with: `just analyze-switchbot`
  - Uses `switchbot.db` (populated by `just fetch-switchbot`); per sensor and day, prefers `cloud_history` and falls back to the on-device `history`
  - Generates 3 visualizations: daily temperature, daily humidity, and an hour-of-day temperature heatmap
- `individuals/chicks/github/contributions-analysis/analyze-contributions.R` - Analyzes GitHub contribution trends
  - Run with: `just analyze-contributions`
  - Uses `contributions.db` (populated by `just fetch-contributions`)
  - Generates 2 visualizations: recent timeline and all-time weekly trends with running averages

## Data Formats

The repository works with multiple data formats:

- **CSV/TSV** - Raw tabular data
- **SQLite** - Converted databases for analysis
- **TOML** - Structured configuration data (Duolingo characters)
- **JSON** - API responses and structured data
- **Markdown** - Documentation and formatted references

## Architecture Notes

This is a data repository rather than a traditional software project.
Each directory represents a distinct dataset or data collection project.
Most datasets follow a pattern of:

1. Raw data in CSV or similar format
2. Conversion scripts to transform data
3. Output in multiple formats (especially SQLite for Datasette)
4. README documentation explaining data sources and usage

Lottery number CSVs may not be in chronological order due to upstream issues that we cannot fix.

## Reviewing Routine Data-Update PRs

PRs from recipes like `just update-the-tower` are automated data refreshes:
new TSV rows, regenerated PNGs, and README tables replaced between
`<!-- RECENT-...-START/END -->` markers. Unless `analyze-playlog.R`, the
justfile, or a workflow file shows up in the diff, there's no code to
review. The useful checks are internal consistency (README numbers vs. the
new TSV rows), that nothing changed outside the generated markers, and
that the net TSV line count change is small — new rows should mostly
replace blank placeholder rows, so a large jump is worth a look. (One
expected exception: the first `gog`-based update grows the TSV from about
2,000 to about 3,000 lines because the sheet itself has grown; those extra
lines are placeholder rows.)

The Tower playlog is a hand-maintained spreadsheet, fetched with `gog`,
with known quirks — tiny coin values on dissonant runs, `#N/A` tokens, trailing placeholder rows,
manual-entry row order, and more — documented in the "Playlog quirks"
section of `individuals/chicks/games/the-tower/README.md`. The analysis
already handles them, so don't re-flag those quirks on routine update
PRs. The exemption is scoped, though: implausible values on regular
(non-dissonant) runs, README numbers that don't match the TSV, or edits
outside the generated markers are still worth flagging.

PNG diffs are binary — a visual spot-check can't be done from a diff, so
don't request one in review.

If `analyze-playlog.R` itself changes in a PR, review it like any other
code, and update the README's "Playlog quirks" section if the behavior
described there changed. These expectations cover the data refreshes,
not the script.
