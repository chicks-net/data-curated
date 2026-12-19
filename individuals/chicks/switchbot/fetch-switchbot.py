#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["bleak>=1.0"]
# ///
"""
Fetch SwitchBot temperature/humidity readings over Bluetooth LE and from
SwitchBot's cloud, and store them in a SQLite database (switchbot.db).

Three sources, all read-only:

Advertisements: Every SwitchBot meter (and the Hub 2) broadcasts its
current temperature and humidity. A passive scan records one
observation per device per run, with battery level where available.
Nothing connects and no hub or cloud account is needed.

On-device history: The Meter, Meter Plus and Outdoor Meter keep about
two months of readings (one every 1-2 minutes). This script connects
over GATT and downloads them with the unofficial, reverse-engineered
history commands from
https://github.com/OpenWonderLabs/python-host/issues/41 and
https://github.com/UzukiLab/SwitchBot.Meter.Web. Only read commands
are sent; the device clock and settings are never touched. Downloads
are incremental: each run only pulls readings newer than what is
already stored for that recording slot.

Cloud history: SwitchBot's cloud holds one reading a minute for every
sensor linked to a hub, going back years. With --cloud the script
downloads it for the devices the database knows. That is the only
history the Hub 2 has, and it reaches further back than a meter's own
memory does. It comes from the phone app's own, undocumented API (see
https://github.com/chicks-net/data-curated/issues/722), so it needs the
SwitchBot account's email address and password, and it runs about an
hour behind. Cloud readings go in their own table, because their
timestamps are not the meter's.

See README.md for setup on macOS and Linux.
"""

from __future__ import annotations

import argparse
import asyncio
import functools
import http.client
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

SCRIPT_DIR = Path(__file__).parent
DB_PATH = SCRIPT_DIR / "switchbot.db"

# SwitchBot's 16-bit service-data UUID and Bluetooth SIG company id.
SERVICE_DATA_UUID = "0000fd3d-0000-1000-8000-00805f9b34fb"
COMPANY_ID = 0x0969

WRITE_CHAR = "cba20002-224d-11e6-9fb8-0002a5d5c51b"
NOTIFY_CHAR = "cba20003-224d-11e6-9fb8-0002a5d5c51b"

# Model byte (first byte of service data, high bit masked off) -> name.
MODELS = {
    "T": "Meter",
    "i": "Meter Plus",
    "w": "Outdoor Meter",
    "v": "Hub 2",
}

# Models known to answer the on-device history commands.
HISTORY_MODELS = {"T", "i", "w"}

# Models with history in SwitchBot's cloud, with the deviceType its API
# expects. Only models checked against a real device are listed.
CLOUD_MODELS = {"v": "WoHub2", "i": "WoMeterPlus"}
CLOUD_LIGHT_TYPES = {"WoHub2"}  # a hub also reports its light level

# The phone app's own API, which serves the cloud history. It isn't
# documented; the paths and formats come from reading the Android app
# (see issue #722).
ACCOUNT_API = "https://account.api.switchbot.net"
CLOUD_API = "https://wonderlabs.{region}.api.switchbot.net"
APP_CLIENT_ID = "5nnwmhmsa9xxskm14hd85lm9bm"  # from the app's switchbot_config.json;
# it's the same in every install, not a secret
CLOUD_TIMEOUT = 60
CLOUD_PAUSE = 0.5  # between requests, one at a time as the app does
# Days of cloud history to download by default. The cloud holds about
# two years, at roughly 60 MB of database per device per year, so the
# default keeps the database small; --cloud-days raises it.
DEFAULT_CLOUD_DAYS = 90

DAY_MS = 86_400_000
CLOUD_WINDOW_MS = 30 * DAY_MS  # a month, as the app asks; 90 days get refused
CLOUD_MAX_WINDOWS = 40  # a first download stops after about 1,200 days
CLOUD_OVERLAP_MS = DAY_MS  # how far before `start` the server returns data
# The cloud keeps about two years. Only an empty window reaching back
# further than this is the end of its record; a newer empty one is a gap,
# such as a device that was offline for a while.
CLOUD_MIN_REACH_MS = 800 * DAY_MS
CLOUD_MB_PER_YEAR = 60  # roughly, in the database

# GitHub refuses files over 100 MB, and the database is tracked in git.
LARGE_DB_BYTES = 80 * 1024 * 1024

CMD_LIST_SLOTS = bytes([0x57, 0x0F, 0x3A])
CMD_SLOT_INFO = bytes([0x57, 0x0F, 0x3B])
CMD_READ = bytes([0x57, 0x0F, 0x3C])

STATUS_OK = 0x01
STATUS_SHIFTED = 0x02  # indices moved (oldest readings dropped) or bad request

MAX_PER_REQUEST = 6  # the meter rejects more, and odd counts
REQUESTS_PER_BATCH = 25  # slot info is re-checked around each batch
MAX_STALLED_BATCHES = 5  # consecutive batches that store nothing

# \r progress lines only make sense on a terminal, not in cron/launchd logs.
PROGRESS = sys.stdout.isatty()


class ProtocolError(RuntimeError):
    """Raised when a meter replies with an unexpected status."""


class CloudError(RuntimeError):
    """Raised when SwitchBot's cloud rejects a request or can't be reached."""


# ---------------------------------------------------------------------------
# Pure parsing helpers (unit-tested; no Bluetooth needed)
# ---------------------------------------------------------------------------


@dataclass
class Reading:
    temperature_c: float
    humidity: int


@dataclass
class Advert:
    mac: str | None
    model_code: str
    temperature_c: float | None = None
    humidity: int | None = None
    battery: int | None = None

    @property
    def model_name(self) -> str:
        return MODELS.get(self.model_code, f"unknown ({self.model_code!r})")


@dataclass
class SlotInfo:
    oldest: int
    newest: int
    count: int
    interval: int
    wide: bool  # Outdoor Meter style: 4-byte counts and indices

    def timestamp(self, index: int) -> int:
        return self.oldest + index * self.interval

    def consistent(self) -> bool:
        """True when oldest/newest/count/interval agree with each other."""
        if self.count == 0:
            return True
        if self.interval <= 0:
            return False
        return self.newest - self.oldest == (self.count - 1) * self.interval


def decode_temp(decimal_byte: int, int_byte: int) -> float:
    """SwitchBot temperature: sign in bit 7 of int_byte (set = positive),
    whole degrees C in its low 7 bits, tenths in the low nibble of
    decimal_byte."""
    sign = 1 if int_byte & 0x80 else -1
    return round(sign * ((int_byte & 0x7F) + (decimal_byte & 0x0F) / 10), 1)


def c_to_f(c: float) -> float:
    return round(c * 9 / 5 + 32, 1)


def format_mac(raw: bytes) -> str:
    return ":".join(f"{b:02X}" for b in raw)


def parse_advert(service_data: bytes | None, mfr_data: bytes | None) -> Advert | None:
    """Parse a SwitchBot advertisement into an Advert, or None if it is
    not a SwitchBot device we can identify."""
    if not service_data:
        return None
    model_code = chr(service_data[0] & 0x7F)
    mac = format_mac(mfr_data[0:6]) if mfr_data and len(mfr_data) >= 6 else None
    adv = Advert(mac=mac, model_code=model_code)

    if model_code in ("T", "i", "w"):
        if len(service_data) >= 3:
            adv.battery = service_data[2] & 0x7F
        # Newer firmware mirrors the reading into manufacturer data
        # bytes 8-10; the Outdoor Meter only has it there.
        if mfr_data and len(mfr_data) >= 11:
            temp = mfr_data[8:11]
        elif len(service_data) >= 6:
            temp = service_data[3:6]
        else:
            return adv
        adv.temperature_c = decode_temp(temp[0], temp[1])
        adv.humidity = temp[2] & 0x7F
    elif model_code == "v":
        # Hub 2: reading lives in manufacturer data bytes 13-15
        # (same layout as pySwitchbot's hub2 parser). No battery.
        if mfr_data and len(mfr_data) >= 16:
            temp = mfr_data[13:16]
            adv.temperature_c = decode_temp(temp[0], temp[1])
            adv.humidity = temp[2] & 0x7F
    return adv


def parse_slots(reply: bytes) -> list[int]:
    """Reply to 57 0f 3a: status, one unknown byte, then slot ids
    newest first."""
    check_status(reply)
    return list(reply[2:])


def parse_slot_info(reply: bytes) -> SlotInfo:
    """Reply to 57 0f 3b <slot>: status, oldest (4 BE), newest (4 BE),
    count (2 BE, or 4 BE on wide devices), interval seconds (2 BE)."""
    check_status(reply)
    wide = len(reply) >= 15
    oldest = int.from_bytes(reply[1:5], "big")
    newest = int.from_bytes(reply[5:9], "big")
    if wide:
        count = int.from_bytes(reply[9:13], "big")
        interval = int.from_bytes(reply[13:15], "big")
    else:
        count = int.from_bytes(reply[9:11], "big")
        interval = int.from_bytes(reply[11:13], "big")
    return SlotInfo(oldest, newest, count, interval, wide)


def read_command(slot: int, index: int, n: int, wide: bool) -> bytes:
    width = 4 if wide else 2
    return CMD_READ + bytes([slot]) + index.to_bytes(width, "big") + bytes([n])


def parse_readings(reply: bytes, n: int) -> list[Reading]:
    """Reply to 57 0f 3c: status, then 5-byte groups T1 H1 D T2 H2 where
    D's high nibble is T1's tenths digit and its low nibble is T2's."""
    check_status(reply)
    data = reply[1:]
    if len(data) < (n // 2) * 5:
        raise ProtocolError(f"short reply for {n} readings: {reply.hex(' ')}")
    out = []
    for i in range(0, (n // 2) * 5, 5):
        t1, h1, d, t2, h2 = data[i : i + 5]
        out.append(Reading(decode_temp(d >> 4, t1), h1 & 0x7F))
        out.append(Reading(decode_temp(d & 0x0F, t2), h2 & 0x7F))
    return out


def check_status(reply: bytes) -> None:
    if not reply:
        raise ProtocolError("empty reply")
    if reply[0] == STATUS_SHIFTED:
        raise IndexShifted()
    if reply[0] != STATUS_OK:
        raise ProtocolError(f"status {reply[0]:#04x}: {reply.hex(' ')}")


class IndexShifted(ProtocolError):
    def __init__(self) -> None:
        super().__init__("status 0x02 (indices shifted or bad request)")


def plan_request(index: int, count: int) -> tuple[int, int, int]:
    """Choose (start, n, skip) for the next read starting at index.

    The meter only accepts an even n of at most 6. For an odd tail of one
    reading, step back one index and drop the first result (skip=1)."""
    remaining = count - index
    n = min(MAX_PER_REQUEST, remaining)
    if n % 2 == 0:
        return index, n, 0
    if n > 1:
        return index, n - 1, 0
    if index == 0:  # a slot holding exactly one reading
        return 0, 2, 0  # caller truncates to count
    return index - 1, 2, 1


def first_index_after(info: SlotInfo, last_ts: int | None) -> int:
    """Index of the first reading newer than last_ts (0 if none stored)."""
    if last_ts is None or last_ts < info.oldest:
        return 0
    return min(info.count, (last_ts - info.oldest) // info.interval + 1)


@dataclass
class CloudReading:
    """One point from SwitchBot's cloud. ts_ms is epoch milliseconds."""

    ts_ms: int
    temperature_c: float
    humidity: int
    light_level: int | None


def parse_cloud_reply(data: dict, with_light: bool) -> list[CloudReading]:
    """Turn the `data` object of a cloud history reply into readings.

    It holds one list per metric, each of {timestamp, info} objects and
    all the same length, aligned by index. Temperature and humidity are
    required; light level is only present for hubs."""
    temperature = data.get("temperature") or []
    humidity = data.get("humidity") or []
    light = data.get("light") if with_light else None
    out = []
    for i, temp in enumerate(temperature):
        if i >= len(humidity):
            break  # a series without its pair can't be placed in time
        out.append(
            CloudReading(
                ts_ms=int(temp["timestamp"]),
                temperature_c=float(temp["info"]),
                humidity=int(humidity[i]["info"]),
                light_level=int(light[i]["info"]) if light and i < len(light) else None,
            )
        )
    return out


def new_cloud_windows(
    now_ms: int, newest_ms: int, floor_ms: int | None = None
) -> Iterator[tuple[int, int]]:
    """Yield request windows in milliseconds, newest first, covering the
    time since the newest stored reading.

    The first window spans that time plus half a day of overlap, at least
    a day and at most a month. The server returns data from about a day
    before `start` (CLOUD_OVERLAP_MS), so a later window only needs to
    start a day after the newest stored reading, or a day after the
    lookback limit when that is nearer. The first window itself always
    ends at now, since the newest reading is usually less than a day
    old."""
    reach = max(newest_ms, floor_ms) if floor_ms is not None else newest_ms
    span = min(CLOUD_WINDOW_MS, max(DAY_MS, now_ms - newest_ms - DAY_MS // 2))
    start, end = now_ms - span, now_ms
    while start - CLOUD_OVERLAP_MS > reach:
        yield start, end
        end, start = start, start - span
    if reach + CLOUD_OVERLAP_MS < end:
        start = max(start, reach + CLOUD_OVERLAP_MS)
    if start < end:
        yield start, end


def old_cloud_windows(
    now_ms: int, oldest_ms: int | None, lookback_ms: int | None
) -> Iterator[tuple[int, int]]:
    """Yield month-long request windows in milliseconds, going back from
    the oldest stored reading, or from now when nothing is stored.

    The caller stops at the first window that stores nothing, which is
    where the cloud's record ends. With a lookback limit the last window
    is trimmed so that its reach, a day before `start`, stops at the
    limit, and windows also end at CLOUD_MAX_WINDOWS, so a first download
    can't run forever."""
    floor = now_ms - lookback_ms if lookback_ms else None
    end = now_ms if oldest_ms is None else min(oldest_ms + CLOUD_OVERLAP_MS, now_ms)
    start = end - CLOUD_WINDOW_MS
    for _ in range(CLOUD_MAX_WINDOWS):
        if floor is not None and start < floor + CLOUD_OVERLAP_MS:
            start = floor + CLOUD_OVERLAP_MS
            if start >= end:
                return
            yield start, end
            return
        yield start, end
        end, start = start, start - CLOUD_WINDOW_MS


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    mac TEXT PRIMARY KEY,
    model_code TEXT NOT NULL,
    model_name TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL
);

-- Readings downloaded from the meter's own memory. ts is the reading's
-- epoch time as computed from the slot's oldest timestamp and interval.
CREATE TABLE IF NOT EXISTS history (
    mac TEXT NOT NULL REFERENCES devices(mac),
    ts INTEGER NOT NULL,
    recorded_at TEXT NOT NULL,
    temperature_c REAL NOT NULL,
    temperature_f REAL NOT NULL,
    humidity INTEGER NOT NULL,
    PRIMARY KEY (mac, ts)
);

-- Readings downloaded from SwitchBot's cloud: one a minute. They get
-- their own table, because their timestamps are when the cloud received
-- each reading, which is not the meter's own two-minute clock behind
-- `history`. ts_ms is epoch milliseconds.
CREATE TABLE IF NOT EXISTS cloud_history (
    mac TEXT NOT NULL REFERENCES devices(mac),
    ts_ms INTEGER NOT NULL,
    recorded_at TEXT NOT NULL,
    temperature_c REAL NOT NULL,
    temperature_f REAL NOT NULL,
    humidity INTEGER NOT NULL,
    light_level INTEGER,
    PRIMARY KEY (mac, ts_ms)
);

-- Devices whose oldest cloud reading has been stored. Once a device is
-- listed here, later runs only ask the cloud for readings newer than the
-- newest stored one.
CREATE TABLE IF NOT EXISTS cloud_backfill (
    mac TEXT PRIMARY KEY REFERENCES devices(mac),
    complete_at TEXT NOT NULL
);

-- Point-in-time readings from advertisements (one per device per run).
CREATE TABLE IF NOT EXISTS observations (
    mac TEXT NOT NULL REFERENCES devices(mac),
    ts INTEGER NOT NULL,
    observed_at TEXT NOT NULL,
    temperature_c REAL,
    temperature_f REAL,
    humidity INTEGER,
    battery INTEGER,
    rssi INTEGER,
    PRIMARY KEY (mac, ts)
);

CREATE TABLE IF NOT EXISTS fetch_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fetched_at TEXT NOT NULL,
    mac TEXT,
    history_added INTEGER NOT NULL DEFAULT 0,
    success INTEGER NOT NULL,
    notes TEXT
);
"""


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def open_db(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    return conn


def upsert_device(conn: sqlite3.Connection, adv: Advert, now: str) -> None:
    conn.execute(
        """INSERT INTO devices (mac, model_code, model_name, first_seen, last_seen)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(mac) DO UPDATE SET
                model_code = excluded.model_code,
                model_name = excluded.model_name,
                last_seen = excluded.last_seen""",
        (adv.mac, adv.model_code, adv.model_name, now, now),
    )


def insert_observation(
    conn: sqlite3.Connection, adv: Advert, ts: int, rssi: int | None
) -> None:
    conn.execute(
        """INSERT OR IGNORE INTO observations
            (mac, ts, observed_at, temperature_c, temperature_f, humidity, battery, rssi)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            adv.mac,
            ts,
            iso(ts),
            adv.temperature_c,
            c_to_f(adv.temperature_c) if adv.temperature_c is not None else None,
            adv.humidity,
            adv.battery,
            rssi,
        ),
    )


def insert_history(
    conn: sqlite3.Connection, mac: str, rows: list[tuple[int, Reading]]
) -> int:
    before = conn.total_changes
    conn.executemany(
        """INSERT OR IGNORE INTO history
            (mac, ts, recorded_at, temperature_c, temperature_f, humidity)
            VALUES (?, ?, ?, ?, ?, ?)""",
        [
            (mac, ts, iso(ts), r.temperature_c, c_to_f(r.temperature_c), r.humidity)
            for ts, r in rows
        ],
    )
    return conn.total_changes - before


def last_history_ts(conn: sqlite3.Connection, mac: str, info: SlotInfo) -> int | None:
    row = conn.execute(
        "SELECT MAX(ts) FROM history WHERE mac = ? AND ts BETWEEN ? AND ?",
        (mac, info.oldest, info.newest),
    ).fetchone()
    return row[0]


def insert_cloud_history(
    conn: sqlite3.Connection, mac: str, rows: list[CloudReading]
) -> int:
    before = conn.total_changes  # rowcount isn't set reliably after executemany
    conn.executemany(
        """INSERT OR IGNORE INTO cloud_history
            (mac, ts_ms, recorded_at, temperature_c, temperature_f, humidity, light_level)
            VALUES (?, ?, ?, ?, ?, ?, ?)""",
        [
            (
                mac,
                r.ts_ms,
                iso(r.ts_ms / 1000),
                r.temperature_c,
                c_to_f(r.temperature_c),
                r.humidity,
                r.light_level,
            )
            for r in rows
        ],
    )
    return conn.total_changes - before


def cloud_range(conn: sqlite3.Connection, mac: str) -> tuple[int | None, int | None]:
    """Newest and oldest stored cloud timestamps for a device, in ms."""
    row = conn.execute(
        "SELECT MAX(ts_ms), MIN(ts_ms) FROM cloud_history WHERE mac = ?", (mac,)
    ).fetchone()
    newest, oldest = row[0], row[1]
    return (newest, oldest) if newest is not None else (None, None)


def cloud_backfill_complete(conn: sqlite3.Connection, mac: str) -> bool:
    row = conn.execute("SELECT 1 FROM cloud_backfill WHERE mac = ?", (mac,)).fetchone()
    return row is not None


def mark_cloud_backfill_complete(conn: sqlite3.Connection, mac: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO cloud_backfill (mac, complete_at) VALUES (?, ?)",
        (mac, iso(time.time())),
    )
    conn.commit()


def record_fetch(
    conn: sqlite3.Connection,
    mac: str,
    added: int,
    success: bool,
    notes: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO fetch_history (fetched_at, mac, history_added, success, notes) VALUES (?, ?, ?, ?, ?)",
        (iso(time.time()), mac, added, int(success), notes),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Bluetooth
# ---------------------------------------------------------------------------


@dataclass
class Seen:
    ble_address: str  # what bleak connects to (a UUID on macOS)
    advert: Advert
    rssi: int | None


async def scan(seconds: float) -> list[Seen]:
    from bleak import BleakScanner

    seen: dict[str, Seen] = {}

    def callback(device, adv_data):
        svc = adv_data.service_data.get(SERVICE_DATA_UUID)
        mfr = adv_data.manufacturer_data.get(COMPANY_ID)
        adv = parse_advert(svc, mfr)
        if adv is None or adv.mac is None:
            return
        seen[device.address] = Seen(device.address, adv, adv_data.rssi)

    async with BleakScanner(callback):
        await asyncio.sleep(seconds)
    return sorted(seen.values(), key=lambda s: s.advert.mac)


class MeterLink:
    """Request/response over the SwitchBot write + notify characteristics."""

    def __init__(self, client) -> None:
        self.client = client
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()

    async def start(self) -> None:
        await self.client.start_notify(
            NOTIFY_CHAR, lambda _c, data: self.queue.put_nowait(bytes(data))
        )

    async def command(
        self, payload: bytes, timeout: float = 3.0, retries: int = 2
    ) -> bytes:
        for attempt in range(retries + 1):
            while not self.queue.empty():
                self.queue.get_nowait()
            await self.client.write_gatt_char(WRITE_CHAR, payload, response=True)
            try:
                return await asyncio.wait_for(self.queue.get(), timeout)
            except TimeoutError:
                if attempt == retries:
                    raise
                await asyncio.sleep(0.2)
        raise AssertionError("unreachable")

    async def slot_info(self, slot: int) -> SlotInfo:
        return parse_slot_info(await self.command(CMD_SLOT_INFO + bytes([slot])))


async def download_slot(
    link: MeterLink, conn, mac: str, slot: int, max_requests: int | None
) -> int:
    info = await link.slot_info(slot)
    if info.count < 2:
        # Reads come in pairs, so a slot with a single reading (a fresh
        # recording period) waits for the next run.
        return 0
    if not info.consistent():
        print(
            f"  slot {slot}: timestamps don't line up with count x interval "
            f"({iso(info.oldest)}..{iso(info.newest)}, {info.count} @ {info.interval}s); skipping",
            file=sys.stderr,
        )
        return 0

    index = first_index_after(info, last_history_ts(conn, mac, info))
    todo = info.count - index
    print(
        f"  slot {slot}: {info.count} readings {iso(info.oldest)}..{iso(info.newest)} every {info.interval}s, {todo} new"
    )

    added = 0
    requests = 0
    stalls = 0
    started = time.monotonic()
    while index < info.count:
        if max_requests is not None and requests >= max_requests:
            print(f"  stopping after {requests} requests (--max-requests)")
            break
        before = info
        batch_start = index
        rows: list[tuple[int, Reading]] = []
        try:
            for _ in range(REQUESTS_PER_BATCH):
                if index >= before.count or (
                    max_requests is not None and requests >= max_requests
                ):
                    break
                start, n, skip = plan_request(index, before.count)
                readings = parse_readings(
                    await link.command(read_command(slot, start, n, before.wide)), n
                )
                requests += 1
                for offset, reading in enumerate(readings):
                    i = start + offset
                    if offset < skip or i >= before.count:
                        continue
                    rows.append((before.timestamp(i), reading))
                index = start + n
            info = await link.slot_info(slot)
        except IndexShifted:
            info = await link.slot_info(slot)
            rows = []
        if info.oldest != before.oldest:
            # The meter dropped old readings mid-batch, so this batch's
            # indices may point at different times. Redo it.
            rows = []
        if not info.consistent():
            raise ProtocolError(f"slot {slot} became inconsistent mid-download")
        added += insert_history(conn, mac, rows)
        conn.commit()
        index = first_index_after(info, last_history_ts(conn, mac, info))
        # A batch can legitimately make no progress when the meter drops
        # old readings mid-batch, but not over and over: give up rather
        # than spin forever against a meter that misbehaves.
        if index > batch_start:
            stalls = 0
        else:
            stalls += 1
            if stalls > MAX_STALLED_BATCHES:
                raise ProtocolError(
                    f"slot {slot}: no progress after {stalls} batches at index {batch_start}"
                )
        if PROGRESS:
            rate = added / max(time.monotonic() - started, 1e-6)
            print(
                f"\r  slot {slot}: {added} added, {info.count - index} to go ({rate:.0f}/s)   ",
                end="",
                flush=True,
            )
    if PROGRESS:
        print()
    return added


async def download_history(seen: Seen, conn, max_requests: int | None) -> int:
    from bleak import BleakClient, BleakScanner

    device = await BleakScanner.find_device_by_address(seen.ble_address, timeout=15)
    if device is None:
        raise ProtocolError("device disappeared before connecting")
    # Each slot only covers its own [oldest, newest] range, and slots are
    # separate recording periods, so their ranges don't overlap; that is
    # what lets last_history_ts() scope progress to one slot.
    async with BleakClient(device, timeout=20) as client:
        link = MeterLink(client)
        await link.start()
        slots = parse_slots(await link.command(CMD_LIST_SLOTS))
        added = 0
        for slot in reversed(slots):  # oldest slot first
            added += await download_slot(
                link, conn, seen.advert.mac, slot, max_requests
            )
        return added


# ---------------------------------------------------------------------------
# Cloud: the phone app's own API (see issue #722)
# ---------------------------------------------------------------------------


def read_env_file(path: Path) -> dict[str, str]:
    """Read SWITCHBOT_* values from a .env file.

    Only SWITCHBOT_-prefixed keys are honored, so an unrelated .env found
    higher up can't put anything else into this process. Lines are
    KEY=VALUE, with an optional `export` prefix. Blank lines and lines
    starting with # are skipped, and one pair of matching quotes around a
    value is removed. Inline comments aren't supported: a # can be part
    of a password."""
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key.startswith("SWITCHBOT_"):
            values[key] = value
    return values


def find_env_file(starts: tuple[Path, ...] | None = None) -> Path | None:
    """Find a .env file, from the script's directory up as far as the
    repository root.

    Only the script's own tree is searched. A .env found by walking up
    from some other working directory could belong to another project
    and would still be allowed to supply the account login."""
    seen: set[Path] = set()
    for start in starts or (SCRIPT_DIR,):
        for directory in (start.resolve(), *start.resolve().parents):
            if directory in seen:
                break
            seen.add(directory)
            candidate = directory / ".env"
            if candidate.is_file():
                return candidate
            if (directory / ".git").exists():
                break
    return None


def cloud_credentials() -> tuple[str, str] | None:
    """Account email and password from the environment or a .env file,
    or None. Environment variables win over the file."""
    values = dict(os.environ)
    path = find_env_file()
    if path:
        for key, value in read_env_file(path).items():
            values.setdefault(key, value)
    email, password = values.get("SWITCHBOT_EMAIL"), values.get("SWITCHBOT_PASSWORD")
    if email and password:
        return email, password
    return None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects, so the account token is never sent to another
    host than the one it was meant for."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(NoRedirect)


def cloud_post(url: str, body: dict, token: str | None = None) -> dict:
    """POST JSON to SwitchBot's API and return the parsed reply.

    Errors name the host and status only. They end up in the database and
    on the terminal, and a reply could echo credentials."""
    headers = {"Content-Type": "application/json; charset=utf8"}
    if token:
        headers["authorization"] = token  # the app sends it bare, no "Bearer"
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(), headers=headers, method="POST"
    )
    host = url.split("/")[2]
    try:
        with _OPENER.open(request, timeout=CLOUD_TIMEOUT) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        raise CloudError(f"HTTP {exc.code} from {host}") from None
    except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
        # HTTPException covers a connection that drops mid-reply; it
        # isn't an OSError.
        raise CloudError(f"can't reach {host}: {getattr(exc, 'reason', exc)}") from None
    except ValueError:
        raise CloudError(f"{host} sent something that isn't JSON") from None


def cloud_session(email: str, password: str) -> tuple[str, str]:
    """Log in to the SwitchBot account; return (API base URL, token)."""
    reply = cloud_post(
        f"{ACCOUNT_API}/account/api/v1/user/login",
        {
            "clientId": APP_CLIENT_ID,
            "username": email,
            "password": password,
            "grantType": "password",
            "verifyCode": "",
        },
    )
    body = reply.get("body") if isinstance(reply, dict) else None
    token = body.get("access_token") if isinstance(body, dict) else None
    if not token:
        code = reply.get("statusCode") if isinstance(reply, dict) else "?"
        raise CloudError(f"login was refused (statusCode {code})")
    reply = cloud_post(f"{ACCOUNT_API}/account/api/v1/user/userinfo", {}, token)
    userinfo = reply.get("body") if isinstance(reply, dict) else None
    region = userinfo.get("botRegion") if isinstance(userinfo, dict) else None
    return CLOUD_API.format(region=region or "us"), token


def cloud_readings(
    base: str, token: str, mac: str, device_type: str, start: int, end: int
) -> list[CloudReading]:
    """Read one window of a device's history from the cloud."""
    metrics = ["temperature", "humidity"]
    if device_type in CLOUD_LIGHT_TYPES:
        metrics.append("light")
    reply = cloud_post(
        f"{base}/devicedata/v1/data/detail",
        {
            "deviceID": mac.replace(":", "").upper(),
            "deviceType": device_type,
            "dataMetricsTypes": metrics,
            "start": start,
            "end": end,
        },
        token,
    )
    code = (
        reply.get("resultCode", reply.get("statusCode"))
        if isinstance(reply, dict)
        else None
    )
    data = reply.get("data", reply.get("body")) if isinstance(reply, dict) else None
    if code != 100 or not isinstance(data, dict):
        raise CloudError(f"history request was refused (resultCode {code})")
    try:
        return parse_cloud_reply(data, "light" in metrics)
    except (KeyError, TypeError, ValueError) as exc:
        # A changed reply shape is a failed device, not a failed run.
        raise CloudError(
            f"history reply has an unexpected shape ({type(exc).__name__})"
        ) from None


def download_cloud(
    conn: sqlite3.Connection,
    mac: str,
    read: Callable[[int, int], list[CloudReading]],
    now_ms: int | None = None,
    lookback_ms: int | None = None,
) -> int:
    """Store the cloud readings the database doesn't have yet.

    `read(start_ms, end_ms)` fetches one window, which lets the tests
    stand in for the network. Windows come in two groups: new readings,
    then, unless the cloud's oldest reading is known to be stored, older
    ones.

    The group for new readings stops at the first window that stores
    nothing: there are no new readings. For older readings a window that
    stores nothing only counts as the end of the cloud's record when it
    reaches back further than the cloud keeps data (CLOUD_MIN_REACH_MS).
    A newer empty window is a gap, for example a device that was offline
    for a month, and one cut short by the lookback limit says nothing
    about what lies beyond the limit. Either way the loop keeps asking
    for older windows. When the record's end is found it gets
    remembered."""
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    newest, oldest = cloud_range(conn, mac)
    floor = now_ms - lookback_ms if lookback_ms else None
    groups: list[tuple[bool, Iterator[tuple[int, int]]]] = []
    if newest is not None:
        groups.append((False, new_cloud_windows(now_ms, newest, floor)))
    if not cloud_backfill_complete(conn, mac):
        groups.append((True, old_cloud_windows(now_ms, oldest, lookback_ms)))

    added = 0
    windows = 0
    started = time.monotonic()
    for older, window_list in groups:
        for start, end in window_list:
            if windows:
                # A plain sleep: the cloud download runs after the Bluetooth
                # work is finished, so nothing else is waiting on the loop.
                time.sleep(CLOUD_PAUSE)
            stored = insert_cloud_history(conn, mac, read(start, end))
            conn.commit()
            added += stored
            windows += 1
            if PROGRESS:
                rate = added / max(time.monotonic() - started, 1e-6)
                print(
                    f"\r  {mac}: {added} added in {windows} window(s) ({rate:.0f}/s)   ",
                    end="",
                    flush=True,
                )
            if stored:
                continue
            if not older:
                break
            reach = start - CLOUD_OVERLAP_MS
            past_record = reach <= now_ms - CLOUD_MIN_REACH_MS
            cut_by_limit = floor is not None and reach <= floor
            if past_record and not cut_by_limit:
                mark_cloud_backfill_complete(conn, mac)
                break
    if PROGRESS and windows:
        print()
    return added


def fetch_cloud(
    conn: sqlite3.Connection, only: set[str] | None, lookback_days: int | None
) -> int:
    """Download cloud history for every supported device the database
    knows, and return how many of them failed.

    The devices come from the database rather than from this run's scan,
    so cloud history still arrives when a sensor is out of Bluetooth
    range or there is no Bluetooth at all."""
    known = conn.execute("SELECT mac, model_code FROM devices ORDER BY mac").fetchall()
    wanted = [
        (mac, CLOUD_MODELS[code])
        for mac, code in known
        if code in CLOUD_MODELS and (only is None or mac in only)
    ]
    if not wanted:
        print("No device in the database has cloud history yet; run a scan first.")
        return 0
    credentials = cloud_credentials()
    if credentials is None:
        print(
            "--cloud needs the account's SWITCHBOT_EMAIL and SWITCHBOT_PASSWORD, "
            "from the environment or a .env file. See README.md.",
            file=sys.stderr,
        )
        for mac, _ in wanted:
            record_fetch(conn, mac, 0, False, "cloud: account login not configured")
        return len(wanted)
    try:
        base, token = cloud_session(*credentials)
    except CloudError as exc:
        # Logged for each device, like the other failures, so that
        # switchbot-status sees that the last fetch failed.
        for mac, _ in wanted:
            record_fetch(conn, mac, 0, False, f"cloud: {type(exc).__name__}: {exc}")
        print(f"Cloud login failed: {exc}", file=sys.stderr)
        return len(wanted)
    print(f"Downloading cloud history for {len(wanted)} device(s)...")
    lookback_ms = lookback_days * DAY_MS if lookback_days else None
    if not lookback_days or lookback_days > 365:
        days = f"{lookback_days}" if lookback_days else "About 800"
        print(
            f"Note: {days} days of cloud history is roughly "
            f"{(lookback_days or 800) * CLOUD_MB_PER_YEAR / 365:.0f} MB of database per device."
        )
    failures = 0
    for mac, device_type in wanted:
        read = functools.partial(cloud_readings, base, token, mac, device_type)
        oldest_before = cloud_range(conn, mac)[1]
        try:
            added = download_cloud(conn, mac, read, lookback_ms=lookback_ms)
            record_fetch(conn, mac, added, True, "cloud")
            print(f"  {mac}: {added} new readings stored")
            oldest_after = cloud_range(conn, mac)[1]
            reached_further = oldest_after is not None and (
                oldest_before is None or oldest_after < oldest_before
            )
            if reached_further and not cloud_backfill_complete(conn, mac):
                # Said when a download reaches further back than before,
                # not on every later run. Within a limit the script can't
                # know whether the cloud holds anything older.
                if lookback_days:
                    print(
                        "    stopped at the --cloud-days limit; the cloud may have "
                        "older readings"
                    )
                else:
                    print(
                        "    stopped at the built-in limit of about 1,200 days; the "
                        "cloud may have older readings"
                    )
        except CloudError as exc:  # keep going with other devices
            failures += 1
            record_fetch(conn, mac, 0, False, f"cloud: {type(exc).__name__}: {exc}")
            print(f"  {mac} failed: {type(exc).__name__}: {exc}", file=sys.stderr)
    return failures


def warn_if_large(db: Path, before_download: bool = False) -> None:
    """Say when the database is close to GitHub's limit for a file.

    The database is tracked in git, and a full cloud history can take it
    past 100 MB, which GitHub refuses. With `before_download` the warning
    comes before the cloud download adds to an already large file."""
    try:
        size = db.stat().st_size
    except OSError:
        return
    if size < LARGE_DB_BYTES:
        return
    if before_download:
        print(
            f"Warning: {db.name} is already {size / 1e6:.0f} MB and this run will add "
            "to it.",
            file=sys.stderr,
        )
    else:
        print(
            f"Warning: {db.name} is {size / 1e6:.0f} MB. GitHub refuses files over "
            "100 MB, so keep it out of the repository past that point.",
            file=sys.stderr,
        )


async def run(args) -> int:
    conn = open_db(args.db)
    only = {m.upper() for m in args.device} if args.device else None

    print(f"Scanning {args.scan_seconds:g}s for SwitchBot devices...")
    found: list[Seen] = []
    try:
        found = await scan(args.scan_seconds)
        if only:
            found = [s for s in found if s.advert.mac in only]
    except Exception as exc:  # bleak raises backend-specific errors
        if not args.cloud:
            print(
                f"Bluetooth scan failed ({type(exc).__name__}: {exc}). Is Bluetooth on, "
                "and is this terminal allowed to use it? See README.md.",
                file=sys.stderr,
            )
            return 1
        print(
            f"Bluetooth scan failed ({type(exc).__name__}: {exc}); continuing with the cloud.",
            file=sys.stderr,
        )
    if not found:
        if not args.cloud:
            print(
                "No SwitchBot devices found. Is Bluetooth on and the terminal allowed to use it?"
            )
            return 1
        print("No SwitchBot devices found over Bluetooth; continuing with the cloud.")

    failures = 0
    if found:
        now_ts = int(time.time())
        now = iso(now_ts)
        for s in found:
            a = s.advert
            reading = (
                f"{a.temperature_c} °C / {c_to_f(a.temperature_c)} °F, {a.humidity}%"
                if a.temperature_c is not None
                else "no reading"
            )
            battery = f", battery {a.battery}%" if a.battery is not None else ""
            print(f"  {a.mac}  {a.model_name:<13} {reading}{battery}  (rssi {s.rssi})")
            if not args.dry_run:
                upsert_device(conn, a, now)
                insert_observation(conn, a, now_ts, s.rssi)
        conn.commit()

        if not args.dry_run and not args.no_history:
            for s in found:
                if s.advert.model_code not in HISTORY_MODELS:
                    continue
                print(
                    f"Downloading history from {s.advert.mac} ({s.advert.model_name})..."
                )
                try:
                    added = await download_history(s, conn, args.max_requests)
                    record_fetch(conn, s.advert.mac, added, True)
                    print(f"  {added} new readings stored")
                except Exception as exc:  # keep going with other devices
                    failures += 1
                    record_fetch(
                        conn, s.advert.mac, 0, False, f"{type(exc).__name__}: {exc}"
                    )
                    print(f"  failed: {type(exc).__name__}: {exc}", file=sys.stderr)

    if args.dry_run:
        if args.cloud:
            print("Dry run: not downloading from the cloud.")
        return 0
    if args.cloud:
        warn_if_large(args.db, before_download=True)
        failures += fetch_cloud(conn, only, args.cloud_days)
        warn_if_large(args.db)
    return 1 if failures else 0


def nonnegative_days(text: str) -> int:
    """argparse type for --cloud-days: 0 means no limit, so no negatives."""
    try:
        days = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"{text!r} isn't a whole number of days"
        ) from None
    if days < 0:
        raise argparse.ArgumentTypeError("the number of days can't be negative")
    return days


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DB_PATH,
        help="SQLite database path (default: %(default)s)",
    )
    parser.add_argument(
        "--scan-seconds",
        type=float,
        default=30,
        help="how long to listen for adverts (default: %(default)s)",
    )
    parser.add_argument(
        "--device",
        action="append",
        metavar="MAC",
        help="only these devices (repeatable)",
    )
    parser.add_argument(
        "--no-history", action="store_true", help="only record advertisement readings"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="scan and print, write nothing"
    )
    parser.add_argument(
        "--max-requests",
        type=int,
        help="stop each slot after N read requests (smoke test)",
    )
    parser.add_argument(
        "--cloud",
        action="store_true",
        help="also download history from SwitchBot's cloud; needs the account "
        "login (see README.md)",
    )
    parser.add_argument(
        "--cloud-days",
        type=nonnegative_days,
        metavar="N",
        default=DEFAULT_CLOUD_DAYS,
        help="with --cloud, look no further back than N days (default: %(default)s). "
        "The cloud holds about two years; 0 asks for all of it",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
