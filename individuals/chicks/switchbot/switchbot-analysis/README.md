# SwitchBot Analysis

`analyze-switchbot.R` graphs temperature and humidity over time for each
SwitchBot sensor in `../switchbot.db`. That database is filled by
`just fetch-switchbot`, and by `just fetch-switchbot --cloud` for the cloud
history.

## Running it

```bash
# From anywhere in the repo
just analyze-switchbot

# Or from this directory
Rscript analyze-switchbot.R
```

It needs R with DBI, RSQLite, ggplot2, dplyr, tidyr, lubridate and scales.
`just install-r-deps` installs them all.

## Where the readings come from

The database has two kinds of history:

- `cloud_history`: one reading a minute from SwitchBot's cloud, for the
  Hub 2 and for meters linked to it.
- `history`: the meter's own two-minute log, downloaded over Bluetooth.

The two overlap, and their timestamps don't line up, so the script never
mixes them within a day. For each sensor and day it uses the cloud readings
if there are any, and the on-device log if there aren't. Days and hours are
in the local time zone of the machine running the script.

The database doesn't store room names, so each sensor is labelled with
its model and the last two bytes of its MAC address, such as
`Meter Plus 27:C4`.

## Text output

The script prints:

- a summary per sensor: number of readings, date range, and the mean,
  minimum and maximum of temperature (°F) and humidity
- each sensor's hottest and coldest single reading, with the time
- each sensor's warmest and coolest hour of the day, on average

## Graphs

### Daily temperature

The daily mean temperature per sensor in °F, with °C on the right axis.
The shaded band runs from the day's low to its high.

![Daily temperature by sensor](temperature-daily.png)

### Daily humidity

The same layout for relative humidity.

![Daily relative humidity by sensor](humidity-daily.png)

### Temperature by hour of day

A heatmap of the hourly mean temperature by date (across) and hour of the
day (down), one panel per sensor. Daily cycles show up as horizontal
bands, and the change of season as a shift in color from left to right.

![Temperature by hour of day](temperature-heatmap.png)

## What the graphs show

As of the December 18, 2026 run (September 19 to December 18, 2026, with
cloud history for all three sensors):

- The Hub 2 (`7C:1C`) and the Meter Plus `27:C4` track each other within
  about a degree all season, so they are probably in the same part of the
  house. The Meter Plus runs a little warmer.
- The Meter Plus `1A:97` averages about 6°F cooler than the other two and
  is the only one with its coolest hour after sunrise, at 8 AM. It's also
  the most humid, averaging 57% against 46–51% for the others.
- All three show the same hot spell in the first week of October. It peaked
  at 84.9°F on the afternoon of October 5.
- From mid-November the early mornings cool off: around 6 AM on the two
  warmer sensors, and later in the morning on `1A:97`.
