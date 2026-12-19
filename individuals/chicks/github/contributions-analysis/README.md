# GitHub Contributions Analysis

## Overview

This directory contains R scripts for analyzing GitHub contribution data from
the `contributions.db` SQLite database.  The analysis visualizes GitHub
contribution patterns over time using daily contribution counts with running
averages to show trends.

## Visualizations

### 1. Recent Activity (Last 2 Years)

Shows daily contribution points with three running averages to identify
short-term, medium-term, and long-term trends.

- **Gray points**: Daily contribution counts
- **Blue line**: 14-day running average (biweekly trend)
- **Purple line**: 30-day running average (monthly trend)
- **Orange line**: 90-day running average (quarterly trend)

![Contributions Timeline](contributions-last2years.png)

### 2. Weekly Totals (2011-Present)

Shows weekly aggregated contributions with running averages scaled to show
the overall activity arc across your entire GitHub history.

- **Gray bars**: Weekly contribution totals
- **Blue line**: 4-week running average (~1 month)
- **Purple line**: 13-week running average (~1 quarter)
- **Orange line**: 26-week running average (~6 months)

![Contributions Weekly](contributions-weekly.png)

### 3. Monthly Totals

Shows monthly contribution totals with multi-month running averages to
identify seasonal patterns and long-term trends.

- **Blue bars**: Monthly contribution totals
- **Grey cap**: Projected month-end total for the current (incomplete) month:
  the month-to-date total plus the remaining days projected at an estimated
  daily pace. In the first week the pace is the average over a trailing
  10-day window (which spans back into the prior month) since extrapolating
  from a couple of days is noisy; after that it is the month-to-date average.
- **Purple line**: 6-month running average (semi-annual trend)
- **Orange line**: 12-month running average (annual trend)

![Contributions Monthly](contributions-monthly.png)

### 4. Monthly Totals for Any GitHub User

Draws the same monthly chart as above for any GitHub user, without the
employment periods. The script fetches the counts live from the GitHub
GraphQL API with your `gh` login, covering whole calendar years from the year
the account was created up to today.

When you graph someone else, a purple line adds the `chicks-net` 12-month
average. It is calculated from `contributions.db` exactly as
`analyze-contributions.R` does, so the other user's trend can be compared
with yours, and it is left out when you graph `chicks-net` itself. On these
charts the graphed user's own averages are blue (6-month) and orange
(12-month).

```bash
just graph-contributions-monthly torvalds
```

The PNG is saved as `.cache/contributions-monthly-<login>.png` (gitignored)
and opened for viewing. The counts are what your `gh` login can see on that
user's profile: public contributions for other users, plus private ones for
your own account. The caption records when they were fetched.

## Prerequisites

```bash
# Install R (macOS)
brew install r

# Install required R packages
Rscript -e 'install.packages(c("DBI", "RSQLite", "ggplot2", "dplyr", "zoo", "lubridate", "scales", "jsonlite"), repos="https://cloud.r-project.org")'

# Or use just to save typing and install required R packages!
just install-r-deps
```

## Running the Analysis

```bash
# Recommended: Use the just command (from anywhere in the repo)
just analyze-contributions

# Or run Rscript directly (from this directory)
Rscript analyze-contributions.R

# Or make it executable and run directly (from this directory)
chmod +x analyze-contributions.R
./analyze-contributions.R
```

## Sample Output

```text
Connecting to database: ../contributions.db
Loaded 5228 records

=== SUMMARY STATISTICS ===

Date range: 2011-10-03 to 2026-01-23
Total days: 5228
Total contributions: 6311
Average contributions per day: 1.21
Median contributions per day: 0
Max contributions in a day: 33
Days with no contributions: 3193
Days with contributions: 2035

=== LAST 90 DAYS ===

Total contributions: 1009
Average per day: 10.97
Active days: 91

Creating contribution graph...
Saved: contributions-last2years.png

Creating weekly contribution graph...
Saved: contributions-weekly.png

Creating monthly contributions graph...
Saved: contributions-monthly.png

Analysis complete!
```

## Analysis Details

### Data Processing

- Fetches most recent contribution count for each date (handles duplicate fetches)
- Calculates rolling averages using the `zoo` package
- Recent view filters to last 730 days for better granularity
- All-time view aggregates by week for readability across 14+ years
- Monthly view aggregates by month to show seasonal patterns and yearly trends

### Running Averages

Running averages are calculated with `align="right"`, meaning each point
represents the average of that day plus the previous N-1 days. This provides
a smoothed view of contribution trends while keeping the data current.

### Key Metrics

- **Total contributions**: Sum of all daily contribution counts
- **Active days**: Days with at least one contribution
- **Average per day**: Mean contributions across all days (including zeros)
- **Peak day**: Maximum contributions recorded in a single day

## Data Source

The analysis uses data from `individuals/chicks/github/contributions.db`,
which is populated by the `github-contributions.go` program that fetches
contribution calendar data from the GitHub GraphQL API.

Run `just fetch-contributions` to update the database with the latest data.

See `individuals/chicks/github/README.md` for details on data collection.
