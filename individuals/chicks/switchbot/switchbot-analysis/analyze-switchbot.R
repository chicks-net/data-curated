#!/usr/bin/env Rscript
# SwitchBot Analysis
# Temperature and humidity over time per sensor, from the readings
# collected in switchbot.db by ../fetch-switchbot.py
#
# Two sources feed the graphs:
#   - cloud_history: one reading a minute from SwitchBot's cloud
#     (Hub 2 and hub-linked meters; only present after `--cloud`)
#   - history: the meter's own two-minute log, downloaded over Bluetooth
# For each sensor and day, cloud readings win when there are any, and
# the on-device log fills in the days the cloud doesn't cover.

library(DBI)
library(RSQLite)
library(ggplot2)
library(dplyr)
library(tidyr)
library(lubridate)
library(scales)

# Database path (relative to script location)
db_path <- "../switchbot.db"

# Readings are stored in UTC; days and hours are grouped in local time,
# so "3 PM" means the afternoon where the sensors live
local_tz <- Sys.timezone()
if (is.na(local_tz) || local_tz == "") local_tz <- "UTC"

if (!file.exists(db_path)) {
    cat("Database not found:", db_path, "\n")
    cat("Run 'just fetch-switchbot' to create it\n")
    quit(save = "no", status = 1)
}

cat("Connecting to database:", db_path, "\n")
con <- dbConnect(SQLite(), db_path)

devices <- dbGetQuery(con, "SELECT mac, model_name FROM devices")

on_device <- dbGetQuery(con, "
    SELECT mac, ts, temperature_c, temperature_f, humidity
    FROM history
")
on_device$source <- rep("on-device", nrow(on_device))

# cloud_history only exists once `just fetch-switchbot --cloud` has run
if (dbExistsTable(con, "cloud_history")) {
    cloud <- dbGetQuery(con, "
        SELECT mac, ts_ms / 1000 AS ts, temperature_c, temperature_f, humidity
        FROM cloud_history
    ")
} else {
    cloud <- on_device[0, c("mac", "ts", "temperature_c", "temperature_f", "humidity")]
    cat("Note: no cloud_history table yet; run 'just fetch-switchbot --cloud' for it\n")
}
cloud$source <- rep("cloud", nrow(cloud))

dbDisconnect(con)

cat("Loaded", format(nrow(cloud), big.mark = ","), "cloud reading(s) and",
    format(nrow(on_device), big.mark = ","), "on-device reading(s)\n")

readings <- bind_rows(cloud, on_device)
if (nrow(readings) == 0) {
    cat("\nNo history readings available yet; nothing to analyze.\n")
    quit(save = "no", status = 1)
}

# Label sensors by model plus the end of the MAC, since there can be
# more than one of the same model and the database holds no room names
devices <- devices %>%
    mutate(sensor = paste(model_name, substr(mac, nchar(mac) - 4, nchar(mac))))

readings <- readings %>%
    mutate(
        time = as_datetime(ts, tz = local_tz),
        day = as_date(time, tz = local_tz),
        hour = hour(time)
    ) %>%
    left_join(devices %>% select(mac, sensor), by = "mac") %>%
    mutate(sensor = coalesce(sensor, mac))

# Per sensor and day, keep the cloud readings if there are any
readings <- readings %>%
    group_by(mac, day) %>%
    filter(source == "cloud" | !any(source == "cloud")) %>%
    ungroup()

daily <- readings %>%
    group_by(sensor, day) %>%
    summarise(
        readings = n(),
        source = first(source),
        temp_mean = mean(temperature_f),
        temp_min = min(temperature_f),
        temp_max = max(temperature_f),
        hum_mean = mean(humidity),
        hum_min = min(humidity),
        hum_max = max(humidity),
        .groups = "drop"
    )

# Summary Statistics
cat("\n=== SUMMARY BY SENSOR ===\n\n")
by_sensor <- readings %>%
    group_by(sensor) %>%
    summarise(
        readings = n(),
        from = format(min(day)),
        to = format(max(day)),
        days = n_distinct(day),
        mean_f = round(mean(temperature_f), 1),
        min_f = min(temperature_f),
        max_f = max(temperature_f),
        mean_rh = round(mean(humidity), 1),
        min_rh = min(humidity),
        max_rh = max(humidity),
        .groups = "drop"
    )
print(as.data.frame(by_sensor), row.names = FALSE)

# Hottest and coldest single readings, with when they happened
cat("\n=== EXTREMES ===\n\n")
for (s in sort(unique(readings$sensor))) {
    r <- readings %>% filter(sensor == s)
    hot <- r %>% slice_max(temperature_f, n = 1, with_ties = FALSE)
    cold <- r %>% slice_min(temperature_f, n = 1, with_ties = FALSE)
    cat(s, "\n")
    cat("  Hottest:", hot$temperature_f, "°F at", format(hot$time, "%Y-%m-%d %H:%M"), "\n")
    cat("  Coldest:", cold$temperature_f, "°F at", format(cold$time, "%Y-%m-%d %H:%M"), "\n")
}

# Average by hour of day: when does each room run warm or cool?
hourly <- readings %>%
    group_by(sensor, hour) %>%
    summarise(
        temp_mean = mean(temperature_f),
        hum_mean = mean(humidity),
        .groups = "drop"
    )

cat("\n=== WARMEST AND COOLEST HOUR OF DAY (", local_tz, ") ===\n\n", sep = "")
hourly %>%
    group_by(sensor) %>%
    summarise(
        warmest_hour = hour[which.max(temp_mean)],
        warmest_f = round(max(temp_mean), 1),
        coolest_hour = hour[which.min(temp_mean)],
        coolest_f = round(min(temp_mean), 1),
        .groups = "drop"
    ) %>%
    as.data.frame() %>%
    print(row.names = FALSE)

# Create visualizations
cat("\nGenerating visualizations...\n")

# R's format() has no %-d, so drop the leading zero by hand
fmt_day <- function(d) sub(" 0", " ", format(d, "%b %d, %Y"))
date_range <- paste(fmt_day(min(readings$day)), "to", fmt_day(max(readings$day)))
caption <- "Source: switchbot.db (cloud history where available, otherwise on-device history)"

base_theme <- theme_minimal() +
    theme(
        plot.title = element_text(size = 16, face = "bold"),
        plot.subtitle = element_text(size = 12),
        legend.position = "bottom"
    )

# Pick a date break that keeps the x axis readable for any history length
span_days <- as.numeric(max(readings$day) - min(readings$day))
date_breaks <- if (span_days > 365) "2 months" else if (span_days > 120) "1 month" else "2 weeks"
date_labels <- if (span_days > 120) "%b %Y" else "%b %d"

hour_label <- function(h) {
    ifelse(h == 0, "12 AM",
        ifelse(h < 12, paste(h, "AM"),
            ifelse(h == 12, "12 PM", paste(h - 12, "PM"))))
}

# 1. Daily temperature: mean line with min/max band
p1 <- ggplot(daily, aes(x = day, color = sensor, fill = sensor)) +
    geom_ribbon(aes(ymin = temp_min, ymax = temp_max), alpha = 0.15, color = NA) +
    geom_line(aes(y = temp_mean), linewidth = 0.9) +
    scale_y_continuous(
        name = "Temperature (°F)",
        sec.axis = sec_axis(~ (. - 32) * 5 / 9, name = "Temperature (°C)")
    ) +
    scale_x_date(date_labels = date_labels, date_breaks = date_breaks) +
    labs(
        title = "Daily Temperature by Sensor",
        subtitle = paste("Daily mean, with the day's low and high shaded —", date_range),
        x = NULL, color = "Sensor", fill = "Sensor",
        caption = caption
    ) +
    base_theme

ggsave("temperature-daily.png", p1, width = 12, height = 6, dpi = 300)

# 2. Daily humidity: same layout
p2 <- ggplot(daily, aes(x = day, color = sensor, fill = sensor)) +
    geom_ribbon(aes(ymin = hum_min, ymax = hum_max), alpha = 0.15, color = NA) +
    geom_line(aes(y = hum_mean), linewidth = 0.9) +
    scale_y_continuous(
        labels = function(x) paste0(x, "%")
    ) +
    scale_x_date(date_labels = date_labels, date_breaks = date_breaks) +
    labs(
        title = "Daily Relative Humidity by Sensor",
        subtitle = paste("Daily mean, with the day's low and high shaded —", date_range),
        x = NULL, y = "Relative humidity", color = "Sensor", fill = "Sensor",
        caption = caption
    ) +
    base_theme

ggsave("humidity-daily.png", p2, width = 12, height = 6, dpi = 300)

# 3. Heatmap of temperature by day and hour, one panel per sensor
heat <- readings %>%
    group_by(sensor, day, hour) %>%
    summarise(temp = mean(temperature_f), .groups = "drop")

n_sensors <- n_distinct(heat$sensor)
p3 <- ggplot(heat, aes(x = day, y = hour, fill = temp)) +
    geom_tile() +
    facet_wrap(~sensor, ncol = 1) +
    scale_fill_distiller(palette = "RdYlBu", direction = -1, name = "°F") +
    scale_y_continuous(
        breaks = seq(0, 21, by = 3),
        labels = hour_label,
        expand = c(0, 0),
        trans = "reverse"
    ) +
    scale_x_date(date_labels = date_labels, date_breaks = date_breaks, expand = c(0, 0)) +
    labs(
        title = "Temperature by Hour of Day",
        subtitle = paste("Hourly mean,", local_tz, "time —", date_range),
        x = NULL, y = "Hour of day",
        caption = caption
    ) +
    base_theme +
    theme(legend.position = "right", panel.grid = element_blank())

ggsave("temperature-heatmap.png", p3, width = 12, height = 2 + 3 * n_sensors, dpi = 300)

cat("\nSaved: temperature-daily.png, humidity-daily.png, temperature-heatmap.png\n")
