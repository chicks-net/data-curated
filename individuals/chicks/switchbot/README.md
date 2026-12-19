# SwitchBot temperature and humidity

Temperature and humidity readings from the SwitchBot sensors around the
house, pulled over Bluetooth LE and from SwitchBot's cloud into
`switchbot.db` for Datasette. This replaces the old routine of exporting
a CSV from the phone app and AirDropping it over.

See [issue #722](https://github.com/chicks-net/data-curated/issues/722)
for the research behind this.

## Where the data comes from

`fetch-switchbot.py` has three sources. All are read-only.

- **Advertisements.** Every SwitchBot meter, and the Hub 2, broadcasts
  its current reading every few seconds. A passive scan picks those up
  with no pairing, hub, or cloud account. Each run stores one row per
  device in `observations`, with battery level where the device
  reports it.
- **On-device history.** The Meter, Meter Plus and Outdoor Meter keep
  roughly two months of readings in memory: one every 2 minutes on the
  Meter and Meter Plus, one a minute on the Outdoor Meter. That's the
  data the app's CSV export comes from. The script connects over GATT
  and downloads it into `history`.
- **Cloud history** (with `--cloud`). SwitchBot's cloud holds one
  reading a minute for every sensor linked to a hub, going back about
  two years. That's the only history the Hub 2 has, and it reaches much
  further back than a meter's memory does. The script downloads it
  into `cloud_history`.

The history commands aren't documented by SwitchBot. They were
reverse-engineered from the app in
[OpenWonderLabs/python-host#41](https://github.com/OpenWonderLabs/python-host/issues/41),
and the decoding follows
[UzukiLab/SwitchBot.Meter.Web](https://github.com/UzukiLab/SwitchBot.Meter.Web).
A firmware update could break them. The script never sends the app's
clock-set command or changes any setting.

The **Hub 2 doesn't answer the history commands**, so its history comes
from the cloud instead. The cloud history comes from the phone app's
own API, which is also undocumented. SwitchBot's official API only
returns current readings.

### Supported models

| Model | Ad byte | Live reading | On-device history | Cloud history |
| --- | --- | --- | --- | --- |
| Meter | `T` | yes | yes (unverified here) | no |
| Meter Plus | `i` | yes | yes (verified) | yes (verified) |
| Outdoor Meter | `w` | yes | yes (unverified here) | no |
| Hub 2 | `v` | yes (no battery) | no | yes (verified) |

A "no" for cloud history means the script doesn't ask for that model:
the cloud may well have its data, but the model hasn't been checked
against a real device.

## Usage

```bash
just fetch-switchbot                 # scan, record live readings, download new history
just fetch-switchbot --dry-run       # scan and print what's nearby, write nothing
just fetch-switchbot --no-history    # live readings only (quick, no connections)
just fetch-switchbot --device EF:80:18:B5:27:C4   # only one sensor (repeatable)
just fetch-switchbot --max-requests 10            # smoke test: a few reads per slot
just fetch-switchbot --cloud         # also download history from SwitchBot's cloud
just fetch-switchbot --cloud --cloud-days 365    # ...looking back up to a year
just switchbot-status                # devices, history range, latest readings
just switchbot-db                    # browse in Datasette
just switchbot-test                  # unit tests, no Bluetooth needed
```

The default scan runs 30 seconds. The Meter Plus advertises often
enough, but a 10-second scan missed it about half the time.

### How long it takes

Each read request returns at most 6 readings. The first download from a
full Meter Plus, about 48,000 readings, takes roughly 9 minutes at about
90 readings a second. Later runs only fetch readings newer than the
last stored one, so they finish in a few seconds. An interrupted run
picks up where it stopped.

### Don't wait too long between runs

The meter drops its oldest readings once memory fills, which is about
67 days on a Meter Plus. Run the script at least once a month and
nothing gets lost. The script handles readings being dropped during a
download: it re-checks the slot after each batch and re-reads anything
whose position moved.

The cloud drops its oldest readings too, after about two years. Once
they are in `switchbot.db` they stay there, so a full download makes the
database the long-term record.

## Cloud history

With `--cloud` the script also downloads each device's history from
SwitchBot's cloud. It works for every Hub 2 and Meter Plus in the
database, including ones that are out of Bluetooth range, and it works
on a machine with no Bluetooth at all. The devices come from the
database, so run a scan once first.

It needs the login of the SwitchBot account the devices belong to, as
the email address and password used in the app:

```dotenv
SWITCHBOT_EMAIL=you@example.com
SWITCHBOT_PASSWORD=...
```

Put those in a `.env` file next to the script or at the repository root,
or set them as environment variables. The repository ignores `.env`
files. The login reaches the whole account, not only the readings, so
keep it out of the repository and out of anything shared.

With `--cloud`, a Bluetooth scan that fails doesn't fail the run,
because the cloud part works without Bluetooth. If a scheduled run is
also meant to collect a meter's on-device history, watch for that
warning in its output: the run still exits successfully.

What to expect:

- **What arrives.** One reading a minute, with temperature and humidity
  for meters, plus light level for the Hub 2. The readings are about an
  hour behind, so the newest one turns up on a later run.
- **How far back.** The cloud holds about two years. By default the
  script downloads the last 90 days. When a limit stops a download, it
  says the cloud may hold older readings; it says so when a run reaches
  further back, not on every later run. `--cloud-days N` asks for N days,
  and `--cloud-days 0` for everything the cloud still has. A later run
  with a larger number continues from where the earlier one stopped.
- **How it asks.** The server refuses requests longer than about two
  months, so the script asks for a month at a time. It keeps going until
  a reply comes back empty from further back than the cloud keeps
  readings. An empty stretch newer than that is treated as a gap, for
  example a device that was offline for a while, and the script asks
  further back. Later runs ask only for the time since the newest stored
  reading.
- **Database size.** Cloud readings take about 60 MB of database per
  device per year. Two years for one Hub 2 came to 124 MB. The database
  is tracked in git, and GitHub refuses files over 100 MB, so keep
  `--cloud-days` modest unless you mean to keep a large database out of
  the repository. The script warns when the database is past 80 MB,
  before and after the download.

The cloud history comes from the phone app's own, undocumented API. It
serves the same account's own data, but SwitchBot doesn't offer it for
other programs, so its terms may not allow this use, and SwitchBot could
change the API without notice. The script would then fail for that
device and say why, rather than store wrong data.

## Database

| Table | What's in it |
| --- | --- |
| `devices` | One row per sensor: MAC, model, first and last seen |
| `history` | Readings downloaded from a meter's memory, keyed on `(mac, ts)` |
| `cloud_history` | Readings downloaded from the cloud, keyed on `(mac, ts_ms)` |
| `cloud_backfill` | Devices whose oldest cloud reading has been stored |
| `observations` | Advertisement readings, keyed on `(mac, ts)`, plus battery and RSSI |
| `fetch_history` | One row per download attempt, with errors in `notes` |

`ts` is Unix epoch seconds. `recorded_at` and `observed_at` are the same
times in UTC ISO-8601. Temperatures are stored in both °C and °F.
All observations from one run share the run's start time, not the
moment each advertisement arrived during the 30-second scan.

Cloud readings have their own table because their times differ from
the meter's own log. `ts_ms` is Unix epoch milliseconds: when the cloud
received each reading, a minute apart. `recorded_at` is the same time
in UTC ISO-8601, to the second. `light_level` is set for the Hub 2
and empty for meters.

A download attempt from the cloud is logged in `fetch_history` with
`cloud` in its `notes`.

The readings carry no timestamps of their own. A reading's time is the
slot's oldest timestamp plus its index times the interval. The meter's
clock is set by the app. If someone resets it and the slot's numbers
stop adding up, the script skips that slot rather than guess.

Devices are identified by their Bluetooth MAC, which the sensors
broadcast to anyone nearby anyway. No room names are stored.

## Setup

You need [uv](https://docs.astral.sh/uv/). `bleak` is declared as a
PEP 723 inline dependency, so `uv run` installs it automatically.
Readings only work within Bluetooth range: a sensor at -90 dBm or
weaker may show up in the scan but fail to connect.

### macOS

Bluetooth goes through CoreBluetooth. The first time a terminal app
uses Bluetooth, macOS may ask for permission. If the scan finds nothing,
check System Settings → Privacy & Security → Bluetooth and allow your
terminal (Terminal, iTerm2, Ghostty, and so on). Jobs run from
`launchd` might not inherit that permission, so test a scheduled run
before relying on it.

On macOS, bleak connects using a per-machine UUID rather than the MAC.
The script reads the real MAC from the manufacturer data, so the
database uses the same IDs on every machine.

### Linux

Bluetooth goes through BlueZ over D-Bus. You need the `bluez` package
running (`systemctl status bluetooth`) and a user allowed to use it,
which is usually the default on desktop distros. On a headless box, try
`bluetoothctl power on` first.

## Analysis

`just analyze-switchbot` runs `switchbot-analysis/analyze-switchbot.R`
(needs R; `just install-r-deps` installs the packages). It prints a
summary per sensor, each sensor's hottest and coldest readings, and its
warmest and coolest hour of the day, then writes three graphs into
`switchbot-analysis/`:

- `temperature-daily.png`: daily mean temperature per sensor in °F
  (°C on the right axis), with the day's low and high shaded.
- `humidity-daily.png`: the same for relative humidity.
- `temperature-heatmap.png`: hourly mean temperature by date and hour
  of day, one panel per sensor.

For each sensor and day, the script uses the cloud readings when there
are any and falls back to the on-device history otherwise, so the two
sources never double up. Days and hours are in the machine's local time
zone. Sensors are labelled by model and the last two bytes of the MAC,
since the database stores no room names. The graphs and what they show
are in [switchbot-analysis/README.md](switchbot-analysis/README.md).

## Ideas for later

- An importer for the app's CSV export, for readings older than the
  cloud's two years.
- Running `just fetch-switchbot --cloud` on a schedule to keep the
  cloud history current.
