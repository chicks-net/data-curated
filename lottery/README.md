# data-curated/lottery

Kudos to the great State of New York for their
[awesome data sources](https://catalog.data.gov/dataset/?tags=winning)
for the winning lottery numbers.

## Quick Start

### Prerequisites

Install required tools (Go, wget, sqlite3):

```bash
just install-lottery-deps
```

This checks for missing prerequisites and installs them automatically using your
system's package manager (Homebrew on macOS, apt/yum/dnf on Linux).

### Running the Tools

Using the project's justfile workflow:

```bash
# Check California lottery jackpots (Powerball, Mega Millions)
just fetch-jackpots

# Download New York lottery winning numbers
just download-lottery-numbers
```

## California Lottery Jackpot Checker

The `jackpot-checker.go` program fetches current Mega Millions and Powerball
jackpot amounts from the California State Lottery API and stores them in a
SQLite database.

See [JACKPOT-README.md](JACKPOT-README.md) for details on usage.

## New York Lottery Data

Download historical winning numbers for Powerball and Mega Millions:

```bash
just download-lottery-numbers
```

This fetches CSV files from New York State's open data portal:

- `Lottery_Powerball_Winning_Numbers__Beginning_2010.csv`
- `Lottery_Mega_Millions_Winning_Numbers__Beginning_2002.csv`

The recipe uses the Socrata v3 export endpoint
(`https://data.ny.gov/api/v3/views/<id>/export.csv`), which needs no API
token. The older `/api/views/<id>/rows.csv?accessType=DOWNLOAD` URL was
deprecated on 2026-10-06 and shut off on 2026-12-21; it now returns
HTTP 410 Gone. The v3 export quotes every field, lists the newest drawings
first, and adds a `double_play_winning_numbers` column to the Powerball file.

### Other automatable sources

If the NY export ever goes away for good, these are the fallbacks:

- **SODA JSON API on the same datasets**:
  `https://data.ny.gov/resource/d6yy-54nr.json?$limit=50000` (Powerball) and
  `https://data.ny.gov/resource/5xaw-6ayf.json?$limit=50000` (Mega Millions).
  Its field names are snake_case (`draw_date`, `winning_numbers`) instead of
  the CSV's display names. The `.csv` flavor of this endpoint gave a 503
  when we tested it in December 2026, which is why the recipe uses the v3 export.
- **Official game sites**: powerball.com and megamillions.com have results
  pages, but those are HTML for humans, so using them means scraping.
- **California Lottery API**: the same API `jackpot-checker.go` uses also
  returns recent draw results. That makes it a reasonable fallback for new
  drawings, but it doesn't have the full archive that NY's datasets go back to.
