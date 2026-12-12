#!/usr/bin/env Rscript
# PDF Pages Analysis
# Pages scanned per month and cumulative pages over time, from the page
# counts collected in pdfs.db by ../count-pages.py

library(DBI)
library(RSQLite)
library(ggplot2)
library(dplyr)
library(tidyr)
library(lubridate)
library(scales)

# Database path (relative to script location)
db_path <- "../pdfs.db"

cat("Connecting to database:", db_path, "\n")
con <- dbConnect(SQLite(), db_path)

# Load counted files (active only, with a usable page count)
pages <- dbGetQuery(con, "
    SELECT f.created_time, p.page_count
    FROM files f
    JOIN page_counts p ON p.file_id = f.id
    WHERE f.trashed = 0
      AND p.page_count IS NOT NULL
")

# How many active files are still uncounted?
uncounted <- dbGetQuery(con, "
    SELECT COUNT(*) AS n
    FROM files f
    LEFT JOIN page_counts p ON p.file_id = f.id
    WHERE f.trashed = 0
      AND p.page_count IS NULL
")

dbDisconnect(con)

cat("Loaded", nrow(pages), "counted file(s)\n")
if (uncounted$n > 0) {
    cat("Note:", uncounted$n, "active file(s) have no page count yet\n")
    cat("Run 'just count-pdf-pages' to fill them in\n")
}

if (nrow(pages) == 0) {
    cat("\nNo page counts available yet; nothing to analyze.\n")
    quit(save = "no", status = 1)
}

# Convert Drive created_time (ISO 8601 UTC) and floor to month
pages$month <- floor_date(ymd_hms(pages$created_time, tz = "UTC"), unit = "month")

# Aggregate per month, zero-filling months with no scans so the time
# axis shows gaps as true zeros instead of skipping them
monthly <- pages %>%
    group_by(month) %>%
    summarise(
        pages = sum(page_count),
        files = n(),
        .groups = "drop"
    ) %>%
    complete(
        month = seq(min(month), max(month), by = "month"),
        fill = list(pages = 0, files = 0)
    ) %>%
    arrange(month) %>%
    mutate(
        cumulative = cumsum(pages),
        month_label = format(month, "%Y-%m")
    )

# Summary Statistics
cat("\n=== SUMMARY STATISTICS ===\n\n")
cat("Total pages:", format(sum(pages$page_count), big.mark = ","), "\n")
cat("Files counted:", nrow(pages), "\n")
cat("Average pages per file:", round(mean(pages$page_count), 1), "\n")
cat("Median pages per file:", median(pages$page_count), "\n")
cat("Largest single PDF:", max(pages$page_count), "pages\n")
cat(
    "Date range:", format(min(monthly$month), "%B %Y"), "to",
    format(max(monthly$month), "%B %Y"), "\n\n"
)

peak <- monthly %>% filter(pages == max(monthly$pages)) %>% head(1)
cat(
    "Peak month:", format(peak$month[1], "%B %Y"), "—",
    peak$pages[1], "pages across", peak$files[1], "file(s)\n\n"
)

cat("=== TOP 10 MONTHS BY PAGES SCANNED ===\n\n")
monthly %>%
    select(month_label, files, pages) %>%
    arrange(desc(pages)) %>%
    head(10) %>%
    print()

# Create visualizations
cat("\nGenerating visualizations...\n")

# 1. Pages per month
p1 <- ggplot(monthly, aes(x = month, y = pages)) +
    geom_col(fill = "#002868", width = 22) +
    geom_text(
        data = peak,
        aes(label = paste0(
            format(month, "%b %Y"), "\n",
            format(pages, big.mark = ","), " pages"
        )),
        vjust = -0.3, size = 3.5, fontface = "bold", lineheight = 0.9
    ) +
    scale_y_continuous(
        labels = comma,
        expand = expansion(mult = c(0, 0.12))
    ) +
    scale_x_date(date_labels = "%b %Y", date_breaks = "3 months") +
    labs(
        title = "Pages Scanned per Month",
        subtitle = paste(
            "Scanned PDFs by Drive creation date —",
            format(min(monthly$month), "%b %Y"), "to",
            format(max(monthly$month), "%b %Y")
        ),
        x = "Month",
        y = "Pages scanned",
        caption = "Source: pdfs.db (page counts from count-pages.py)"
    ) +
    theme_minimal() +
    theme(
        plot.title = element_text(size = 16, face = "bold"),
        plot.subtitle = element_text(size = 12),
        axis.text.x = element_text(angle = 45, hjust = 1)
    )

ggsave("pages-by-month.png", p1, width = 12, height = 6, dpi = 300)

# 2. Cumulative pages over time
p2 <- ggplot(monthly, aes(x = month, y = cumulative)) +
    geom_area(fill = "#002868", alpha = 0.25) +
    geom_line(color = "#002868", linewidth = 1) +
    scale_y_continuous(labels = comma) +
    scale_x_date(date_labels = "%b %Y", date_breaks = "3 months") +
    labs(
        title = "Cumulative Pages Scanned",
        subtitle = paste(
            format(sum(monthly$pages), big.mark = ","), "total pages since",
            format(min(monthly$month), "%B %Y")
        ),
        x = "Month",
        y = "Cumulative pages",
        caption = "Source: pdfs.db (page counts from count-pages.py)"
    ) +
    theme_minimal() +
    theme(
        plot.title = element_text(size = 16, face = "bold"),
        plot.subtitle = element_text(size = 12),
        axis.text.x = element_text(angle = 45, hjust = 1)
    )

ggsave("pages-cumulative.png", p2, width = 12, height = 6, dpi = 300)

cat("\nSaved: pages-by-month.png, pages-cumulative.png\n")
cat("Total pages:", format(sum(monthly$pages), big.mark = ","), "\n")
