#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["bleak>=1.0"]
# ///
"""
Fetch SwitchBot temperature/humidity readings over Bluetooth LE and store
them in a SQLite database (switchbot.db).

Two sources, both read-only:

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

The Hub 2 does not answer the history commands, so its history has to be
built up from advertisement observations by running this on a schedule.

See README.md for setup on macOS and Linux.
"""

from __future__ import annotations

import argparse
import asyncio
import sqlite3
import sys
import time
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


async def run(args) -> int:
    conn = open_db(args.db)
    print(f"Scanning {args.scan_seconds:g}s for SwitchBot devices...")
    try:
        found = await scan(args.scan_seconds)
    except Exception as exc:  # bleak raises backend-specific errors
        print(
            f"Bluetooth scan failed ({type(exc).__name__}: {exc}). Is Bluetooth on, "
            "and is this terminal allowed to use it? See README.md.",
            file=sys.stderr,
        )
        return 1
    if args.device:
        wanted = {m.upper() for m in args.device}
        found = [s for s in found if s.advert.mac in wanted]
    if not found:
        print(
            "No SwitchBot devices found. Is Bluetooth on and the terminal allowed to use it?"
        )
        return 1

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

    if args.dry_run or args.no_history:
        return 0

    failures = 0
    for s in found:
        if s.advert.model_code not in HISTORY_MODELS:
            continue
        print(f"Downloading history from {s.advert.mac} ({s.advert.model_name})...")
        try:
            added = await download_history(s, conn, args.max_requests)
            record_fetch(conn, s.advert.mac, added, True)
            print(f"  {added} new readings stored")
        except Exception as exc:  # keep going with other devices
            failures += 1
            record_fetch(conn, s.advert.mac, 0, False, f"{type(exc).__name__}: {exc}")
            print(f"  failed: {type(exc).__name__}: {exc}", file=sys.stderr)
    return 1 if failures else 0


def main() -> int:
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
    args = parser.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
