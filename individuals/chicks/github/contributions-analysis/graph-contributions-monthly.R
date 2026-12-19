#!/usr/bin/env Rscript
# GitHub Contributions Monthly Graph
#
# Graphs any GitHub user's monthly contribution totals, fetched live from the
# GitHub GraphQL API with the gh CLI's own login. It draws the monthly chart
# from analyze-contributions.R without the employment-period overlay, so it
# needs no job history. A contributions.db passed as a third argument adds the
# 12-month average from that database as a purple reference line.
#
# Usage: Rscript graph-contributions-monthly.R <github-login> <output.png>
#        Rscript graph-contributions-monthly.R <github-login> <output.png> <contributions.db>

# Load required libraries
library(DBI)
library(RSQLite)
library(ggplot2)
library(dplyr)
library(zoo)
library(lubridate)
library(jsonlite)

args <- commandArgs(trailingOnly = TRUE)
if (length(args) < 2 || length(args) > 3) {
  stop(
    paste("Usage: Rscript graph-contributions-monthly.R <github-login> <output.png>",
          "[<contributions.db>]"),
    call. = FALSE
  )
}
login_arg <- args[1]
output_file <- args[2]
baseline_db <- if (length(args) == 3) args[3] else NULL
if (!is.null(baseline_db) && !file.exists(baseline_db)) {
  stop("Contributions database not found: ", baseline_db,
      "\nRun 'just fetch-contributions' first.", call. = FALSE)
}

# Years of contribution calendar per GraphQL request
years_per_request <- 5

# The account whose history a contributions.db holds: it names the reference
# line, which is left out when that account is the one being graphed
baseline_login <- "chicks-net"

# Projection settings for the current month's grey cap (same as
# analyze-contributions.R)
first_week_days <- 7        # days 1-7 project from a trailing pace
trailing_window_days <- 10  # size of the trailing pace window
projection_bar_width <- 25  # grey cap width in days (approximately one month)

# Y-axis labels: always multiples of 100, using the smallest step (100, 200,
# 500, 1000, ...) that keeps it to ~8 labels
monthly_y_breaks <- function(limits) {
  steps <- 100 * c(1, 2, 5, 10, 20, 50, 100)
  top <- max(limits, na.rm = TRUE)
  step <- steps[which(top / steps <= 8)[1]]
  seq(0, ceiling(top / step) * step, by = step)
}

# Send one GraphQL query through the gh CLI and return the parsed response.
# stderr goes to a temp file so gh's own messages (unknown login, expired
# login, rate limit) stay out of the JSON and can be reported as they are.
gh_graphql <- function(query, variables) {
  request <- list(query = query, variables = variables)
  body <- jsonlite::toJSON(request, auto_unbox = TRUE)
  err_file <- tempfile()
  on.exit(unlink(err_file), add = TRUE)
  gh_args <- c("api", "graphql", "--input", "-")
  # gh's own message is reported below, so R's generic "had status 1"
  # warning would only repeat it
  out <- suppressWarnings(
    system2("gh", gh_args, input = body, stdout = TRUE, stderr = err_file))
  status <- attr(out, "status")
  if (!is.null(status) && status != 0) {
    gh_error <- paste(readLines(err_file, warn = FALSE), collapse = "\n")
    if (!nzchar(gh_error)) {
      gh_error <- paste("gh exited with status", status)
    }
    stop("GitHub API request failed:\n", gh_error, call. = FALSE)
  }
  jsonlite::fromJSON(paste(out, collapse = "\n"))
}

# Contribution days (date, contributionCount) for whole calendar years,
# fetched a few years per request. The last year stops at the current moment,
# so no future days come back.
fetch_calendar <- function(login, years, now) {
  rows <- list()
  starts <- seq(1, length(years), by = years_per_request)
  for (start in starts) {
    chunk <- years[start:min(start + years_per_request - 1, length(years))]
    fields <- vapply(chunk, function(year) {
      from <- sprintf("%04d-01-01T00:00:00Z", year)
      if (year == year(now)) {
        to <- format(now, "%Y-%m-%dT%H:%M:%SZ", tz = "UTC")
      } else {
        to <- sprintf("%04d-12-31T23:59:59Z", year)
      }
      sprintf(paste0(
        'y%d: contributionsCollection(from: "%s", to: "%s") { ',
        'contributionCalendar { weeks { ',
        'contributionDays { date contributionCount } } } }'),
        year, from, to)
    }, character(1))
    query <- paste0(
      'query($login: String!) { user(login: $login) { ',
      paste(fields, collapse = " "), " } }")
    # One element per year, each holding that year's weeks
    calendars <- lapply(
      gh_graphql(query, list(login = login))$data$user,
      function(entry) entry$contributionCalendar$weeks$contributionDays)
    has_days <- function(days) is.data.frame(days) && nrow(days) > 0
    days <- Filter(has_days, unlist(calendars, recursive = FALSE))
    rows <- c(rows, days)
    cat("Fetched", min(chunk), "-", max(chunk), ":", length(days), "days\n")
  }
  do.call(rbind, rows)
}

# Monthly totals with trailing 6- and 12-month averages. The averages stop
# before the last month, which is typically incomplete
monthly_totals <- function(contributions) {
  contributions %>%
    mutate(month = floor_date(date, "month")) %>%
    group_by(month) %>%
    summarize(
      contributions = sum(contribution_count),
      .groups = "drop"
    ) %>%
    arrange(month) %>%
    mutate(
      avg_6month = rollmean(contributions, k=6, fill=NA, align="right"),
      avg_12month = rollmean(contributions, k=12, fill=NA, align="right"),
      avg_6month = ifelse(month == max(month), NA, avg_6month),
      avg_12month = ifelse(month == max(month), NA, avg_12month)
    )
}

# Daily counts from a contributions.db, read the way analyze-contributions.R
# reads it: the most recent fetch for each date
load_contributions_db <- function(db_path) {
  con <- dbConnect(SQLite(), db_path)
  on.exit(dbDisconnect(con), add = TRUE)
  daily <- dbGetQuery(con, "
    SELECT date, contribution_count
    FROM contributions
    WHERE fetched_at = (
      SELECT MAX(fetched_at)
      FROM contributions c2
      WHERE c2.date = contributions.date
    )
    ORDER BY date
  ")
  mutate(daily, date = as.Date(date))
}

now <- with_tz(Sys.time(), "UTC")
today <- as.Date(now)

# Calendar years from the year the account was created up to today
user <- gh_graphql(
  "query($login: String!) { user(login: $login) { login createdAt } }",
  list(login = login_arg))$data$user
if (is.null(user)) {
  stop("GitHub user '", login_arg, "' not found", call. = FALSE)
}
login <- user$login  # GitHub's own spelling of the login
created <- as.POSIXct(user$createdAt, format = "%Y-%m-%dT%H:%M:%SZ", tz = "UTC")
years <- year(created):year(now)
cat(login, "account created", format(created, "%Y-%m-%d"),
    "- fetching", length(years), "years\n")

calendar <- fetch_calendar(login, years, now)
if (is.null(calendar) || nrow(calendar) == 0) {
  stop("GitHub returned no contribution days for '", login, "'", call. = FALSE)
}

# A calendar week that straddles two requests shows up in both, so keep one
# row per day
contributions <- calendar %>%
  mutate(date = as.Date(date)) %>%
  rename(contribution_count = contributionCount) %>%
  distinct(date, .keep_all = TRUE) %>%
  arrange(date)
total_contributions <- sum(contributions$contribution_count)
fetched_formatted <- format(now, "%Y-%m-%d %H:%M:%S %Z", tz = "UTC")
cat("Loaded", nrow(contributions), "days,",
    format(min(contributions$date)), "to", format(max(contributions$date)), "\n\n")

cat("Note: You may see warnings about 'Removed N rows containing missing values'.\n")
cat("      These are expected - moving averages need enough months to calculate.\n\n")

monthly_data <- monthly_totals(contributions)

# The reference line: the 12-month average from the contributions.db given on
# the command line, left out when that account is the one being graphed
has_baseline <- !is.null(baseline_db) &&
  tolower(login) != tolower(baseline_login)
baseline <- NULL
baseline_label <- paste0(baseline_login, " 12-month average")
if (has_baseline) {
  baseline <- monthly_totals(load_contributions_db(baseline_db))
  cat(baseline_login, "12-month average drawn as a reference line\n\n")
}

# Project the month-end total for the current (incomplete) month: what is
# banked so far plus the remaining days at the daily pace so far. In the first
# week the pace is a trailing 10-day average (which reaches back into the
# prior month) since a couple of days extrapolate wildly; after that it is
# the month-to-date average. Days are counted from the latest date in the
# data rather than the wall clock.
current_month <- floor_date(today, "month")
empty_projection <- data.frame(
  xmin = as.Date(character()),
  xmax = as.Date(character()),
  ymin = numeric(),
  ymax = numeric()
)
monthly_projection <- empty_projection
if (current_month %in% monthly_data$month) {
  data_date <- max(contributions$date)
  days_elapsed <- day(data_date)
  total_days_in_month <- days_in_month(current_month)

  actual_contributions <- monthly_data %>%
    filter(month == current_month) %>%
    pull(contributions)

  if (days_elapsed <= first_week_days) {
    trailing_window <- contributions %>%
      filter(date > data_date - trailing_window_days, date <= data_date)
    pace <- sum(trailing_window$contribution_count) / max(nrow(trailing_window), 1)
  } else {
    pace <- actual_contributions / days_elapsed
  }

  projected_total <- actual_contributions +
    pace * (total_days_in_month - days_elapsed)
  cat("Current month projection:", format(round(projected_total), big.mark = ","),
      "projected vs", format(actual_contributions, big.mark = ","), "actual\n\n")

  monthly_projection <- data.frame(
    xmin = current_month - projection_bar_width / 2,
    xmax = current_month + projection_bar_width / 2,
    ymin = actual_contributions,
    ymax = projected_total
  )
}

# Blue and orange for the graphed user's own averages; purple is kept for the
# reference line
series <- c(
  "6-month average" = "#2E86AB",   # Blue
  "12-month average" = "#F18F01"   # Orange
)

p <- ggplot(monthly_data, aes(x = month)) +
  # Monthly bars
  geom_col(aes(y = contributions),
            alpha = 0.6,
            fill = "steelblue") +
  # Projected portion for current month (greyed out)
  geom_rect(data = monthly_projection,
            aes(xmin = xmin, xmax = xmax,
                ymin = ymin, ymax = ymax),
            alpha = 0.3,
            fill = "gray60",
            inherit.aes = FALSE) +
  # Running average lines
  geom_line(aes(y = avg_6month, color = "6-month average"),
            linewidth = 0.8) +
  geom_line(aes(y = avg_12month, color = "12-month average"),
            linewidth = 1.0)

# Reference line, drawn on top of the graphed user's averages
if (has_baseline) {
  series <- c(series, setNames("#A23B72", baseline_label))  # Purple
  p <- p + geom_line(data = baseline,
                    aes(y = avg_12month, color = !!baseline_label),
                    linewidth = 1.0)
}

p <- p +
  # Color scheme
  scale_color_manual(
    name = "Moving Averages",
    breaks = names(series),
    values = series
  ) +
  # Labels and theme
  labs(
    title = paste0("GitHub Contributions for ", login, " - Monthly Totals"),
    subtitle = "Monthly contribution totals with running averages",
    x = "Date",
    y = "Contributions per Month",
    caption = paste0(
      "Total contributions: ", format(total_contributions, big.mark = ","),
      " | Fetched: ", fetched_formatted
    )
  ) +
  scale_y_continuous(breaks = monthly_y_breaks, minor_breaks = seq(0, 1e6, 100)) +
  theme_minimal() +
  theme(
    plot.title = element_text(size = 16, face = "bold"),
    plot.subtitle = element_text(size = 10, color = "gray40"),
    legend.position = "top",
    legend.title = element_text(size = 10, face = "bold")
  ) +
  scale_x_date(date_breaks = "1 year", date_labels = "%Y")

ggsave(output_file, p, width = 14, height = 6, dpi = 300)
cat("Saved:", output_file, "\n")
