#!/usr/bin/env python3
"""Unit tests for fetch-switchbot.py's parsing and bookkeeping.

Run with: python3 -m unittest test_fetch_switchbot
(or: just switchbot-test)

No Bluetooth or bleak needed: bleak is only imported inside the
functions that talk to hardware. The byte fixtures are real replies
captured from a Meter Plus and a Hub 2.
"""

import asyncio
import contextlib
import importlib.util
import io
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

_SCRIPT_PATH = Path(__file__).parent / "fetch-switchbot.py"
_spec = importlib.util.spec_from_file_location("fetch_switchbot", _SCRIPT_PATH)
fs = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = fs  # dataclasses look the module up by name
_spec.loader.exec_module(fs)

METER_PLUS_SVC = bytes.fromhex("6900470296aa")
METER_PLUS_MFR = bytes.fromhex("ef8018b527c4db030296aa")
HUB2_SVC = bytes.fromhex("7600")
HUB2_MFR = bytes.fromhex("def7b5e27c1c00ff6b25d235850995af00")

SLOT_LIST_REPLY = bytes.fromhex("01330201000403")
SLOT_INFO_REPLY = bytes.fromhex("016acd6c376b25d11fbc940078")
EMPTY_SLOT_REPLY = bytes.fromhex("016b25d1e56b25d1e500000078")
READ_REPLY = bytes.fromhex("01982966982998297798299829779829")


class DecodeTest(unittest.TestCase):
    def test_positive(self):
        self.assertEqual(fs.decode_temp(0x02, 0x96), 22.2)

    def test_negative(self):
        self.assertEqual(fs.decode_temp(0x05, 0x03), -3.5)

    def test_c_to_f(self):
        self.assertEqual(fs.c_to_f(22.2), 72.0)
        self.assertEqual(fs.c_to_f(-40), -40.0)


class AdvertTest(unittest.TestCase):
    def test_meter_plus(self):
        adv = fs.parse_advert(METER_PLUS_SVC, METER_PLUS_MFR)
        self.assertEqual(adv.mac, "EF:80:18:B5:27:C4")
        self.assertEqual(adv.model_name, "Meter Plus")
        self.assertEqual((adv.temperature_c, adv.humidity, adv.battery), (22.2, 42, 71))

    def test_meter_plus_service_data_only(self):
        adv = fs.parse_advert(METER_PLUS_SVC, None)
        self.assertIsNone(adv.mac)
        self.assertEqual((adv.temperature_c, adv.humidity), (22.2, 42))

    def test_hub2(self):
        adv = fs.parse_advert(HUB2_SVC, HUB2_MFR)
        self.assertEqual(adv.mac, "DE:F7:B5:E2:7C:1C")
        self.assertEqual(adv.model_name, "Hub 2")
        self.assertEqual(
            (adv.temperature_c, adv.humidity, adv.battery), (21.9, 47, None)
        )

    def test_not_switchbot(self):
        self.assertIsNone(fs.parse_advert(None, METER_PLUS_MFR))


class ProtocolTest(unittest.TestCase):
    def test_slots(self):
        self.assertEqual(fs.parse_slots(SLOT_LIST_REPLY), [2, 1, 0, 4, 3])

    def test_slot_info(self):
        info = fs.parse_slot_info(SLOT_INFO_REPLY)
        self.assertEqual(info.oldest, 1791847479)
        self.assertEqual(info.newest, 1797640479)
        self.assertEqual(info.count, 48276)
        self.assertEqual(info.interval, 120)
        self.assertFalse(info.wide)
        self.assertTrue(info.consistent())
        self.assertEqual(info.timestamp(info.count - 1), info.newest)

    def test_empty_slot(self):
        info = fs.parse_slot_info(EMPTY_SLOT_REPLY)
        self.assertEqual(info.count, 0)
        self.assertTrue(info.consistent())

    def test_wide_slot_info(self):
        reply = bytes([1]) + (100).to_bytes(4, "big") + (160).to_bytes(4, "big")
        reply += (2).to_bytes(4, "big") + (60).to_bytes(2, "big")
        info = fs.parse_slot_info(reply)
        self.assertTrue(info.wide)
        self.assertEqual((info.count, info.interval), (2, 60))

    def test_read_command(self):
        self.assertEqual(fs.read_command(2, 0x1234, 6, False).hex(), "570f3c02123406")
        self.assertEqual(fs.read_command(2, 5, 4, True).hex(), "570f3c020000000504")

    def test_readings(self):
        readings = fs.parse_readings(READ_REPLY, 6)
        self.assertEqual(
            [(r.temperature_c, r.humidity) for r in readings],
            [(24.6, 41), (24.6, 41), (24.7, 41), (24.7, 41), (24.7, 41), (24.7, 41)],
        )

    def test_status_shifted(self):
        with self.assertRaises(fs.IndexShifted):
            fs.parse_readings(bytes([0x02]), 6)

    def test_status_error(self):
        with self.assertRaises(fs.ProtocolError):
            fs.parse_slots(bytes([0x05]))


class PlanTest(unittest.TestCase):
    def test_full_block(self):
        self.assertEqual(fs.plan_request(0, 100), (0, 6, 0))

    def test_even_tail(self):
        self.assertEqual(fs.plan_request(96, 100), (96, 4, 0))

    def test_odd_tail(self):
        self.assertEqual(fs.plan_request(95, 100), (95, 4, 0))

    def test_single_tail_steps_back(self):
        self.assertEqual(fs.plan_request(99, 100), (98, 2, 1))

    def test_first_index_after(self):
        info = fs.SlotInfo(
            oldest=1000, newest=1000 + 9 * 120, count=10, interval=120, wide=False
        )
        self.assertEqual(fs.first_index_after(info, None), 0)
        self.assertEqual(fs.first_index_after(info, 500), 0)
        self.assertEqual(fs.first_index_after(info, 1000), 1)
        self.assertEqual(fs.first_index_after(info, 1000 + 4 * 120), 5)
        self.assertEqual(fs.first_index_after(info, info.newest), 10)


class DatabaseTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(fs.SCHEMA)
        adv = fs.parse_advert(METER_PLUS_SVC, METER_PLUS_MFR)
        fs.upsert_device(self.conn, adv, "2026-12-18T00:00:00Z")
        self.mac = adv.mac

    def test_history_is_idempotent(self):
        rows = [(1000, fs.Reading(20.0, 40)), (1120, fs.Reading(20.1, 41))]
        self.assertEqual(fs.insert_history(self.conn, self.mac, rows), 2)
        self.assertEqual(fs.insert_history(self.conn, self.mac, rows), 0)

    def test_last_ts_scoped_to_slot(self):
        rows = [(1000, fs.Reading(20.0, 40)), (5000, fs.Reading(20.0, 40))]
        fs.insert_history(self.conn, self.mac, rows)
        info = fs.SlotInfo(oldest=900, newest=2000, count=10, interval=120, wide=False)
        self.assertEqual(fs.last_history_ts(self.conn, self.mac, info), 1000)


def encode_pair(a, b):
    """Inverse of parse_readings for one pair of Readings."""

    def t_byte(c):
        return (0x80 if c >= 0 else 0) | int(abs(c))

    def tenths(c):
        return round(abs(c) * 10) % 10

    return bytes(
        [
            t_byte(a.temperature_c),
            a.humidity,
            (tenths(a.temperature_c) << 4) | tenths(b.temperature_c),
            t_byte(b.temperature_c),
            b.humidity,
        ]
    )


class FakeMeter:
    """Stands in for MeterLink: one slot of scripted readings.

    drop_after maps a read-request number to how many of the oldest
    readings the meter drops just before answering it, the way a full
    meter does while it keeps recording."""

    SLOT = 2

    def __init__(
        self, count, oldest=1_000_000, interval=120, drop_after=None, always_shift=False
    ):
        self.interval = interval
        self.oldest = oldest
        self.readings = [
            fs.Reading(round(10 + (i % 100) / 10, 1), 30 + i % 50) for i in range(count)
        ]
        self.drop_after = drop_after or {}
        self.always_shift = always_shift
        self.reads = 0

    def ts(self, i):
        return self.oldest + i * self.interval

    def truth(self):
        return {
            self.ts(i): (r.temperature_c, r.humidity)
            for i, r in enumerate(self.readings)
        }

    def info(self):
        n = len(self.readings)
        return fs.SlotInfo(self.oldest, self.ts(max(n - 1, 0)), n, self.interval, False)

    async def slot_info(self, slot):
        return self.info()

    async def command(self, payload):
        assert payload[:3] == fs.CMD_READ and payload[3] == self.SLOT
        self.reads += 1
        drop = self.drop_after.get(self.reads, 0)
        if drop:
            del self.readings[:drop]
            self.oldest += drop * self.interval
        if self.always_shift:
            return bytes([fs.STATUS_SHIFTED])
        index = int.from_bytes(payload[4:6], "big")
        n = payload[6]
        if n % 2 or n > 6 or index + n > len(self.readings):
            return bytes([fs.STATUS_SHIFTED])
        chunk = self.readings[index : index + n]
        body = b"".join(encode_pair(chunk[i], chunk[i + 1]) for i in range(0, n, 2))
        return bytes([fs.STATUS_OK]) + body


class DownloadSlotTest(unittest.TestCase):
    MAC = "EF:80:18:B5:27:C4"

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(fs.SCHEMA)

    def download(self, meter, max_requests=None):
        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            return asyncio.run(
                fs.download_slot(
                    meter, self.conn, self.MAC, FakeMeter.SLOT, max_requests
                )
            )

    def stored(self):
        rows = self.conn.execute(
            "SELECT ts, temperature_c, humidity FROM history ORDER BY ts"
        )
        return {ts: (t, h) for ts, t, h in rows}

    def test_full_download_with_odd_tail(self):
        meter = FakeMeter(count=401)  # 401 = odd, exercises the step-back read
        self.assertEqual(self.download(meter), 401)
        self.assertEqual(self.stored(), meter.truth())

    def test_resume_after_interruption(self):
        meter = FakeMeter(count=200)
        self.assertEqual(self.download(meter, max_requests=5), 30)
        self.assertEqual(self.download(meter), 170)
        self.assertEqual(self.stored(), meter.truth())

    def test_incremental_run_gets_only_new_readings(self):
        meter = FakeMeter(count=100)
        self.download(meter)
        meter.readings += [fs.Reading(30.0, 60)] * 7
        self.assertEqual(self.download(meter), 7)
        self.assertEqual(self.stored(), meter.truth())

    def test_meter_drops_oldest_mid_download(self):
        # Full meter: drops readings while recording, shifting indices.
        meter = FakeMeter(count=500, drop_after={3: 4, 40: 1, 41: 2})
        before = meter.truth()
        self.download(meter)
        stored = self.stored()
        # Every stored reading has the timestamp it really had...
        for ts, value in stored.items():
            self.assertEqual(before[ts], value)
        # ...and everything still on the meter got stored.
        self.assertLessEqual(meter.truth().keys(), stored.keys())

    def test_single_reading_slot_waits(self):
        self.assertEqual(self.download(FakeMeter(count=1)), 0)
        self.assertEqual(self.stored(), {})

    def test_no_progress_gives_up(self):
        with self.assertRaises(fs.ProtocolError):
            self.download(FakeMeter(count=100, always_shift=True))


# The shape of one real reply from the cloud's history endpoint (the
# values are from a Hub 2): one list per metric, aligned by index.
CLOUD_REPLY_DATA = {
    "temperature": [
        {"timestamp": 1797476169532, "info": 20.4},
        {"timestamp": 1797476229532, "info": 20.5},
    ],
    "humidity": [
        {"timestamp": 1797476169532, "info": 47},
        {"timestamp": 1797476229532, "info": 48},
    ],
    "light": [
        {"timestamp": 1797476169532, "info": 4},
        {"timestamp": 1797476229532, "info": 5},
    ],
}

MINUTE = 60_000
DAY = fs.DAY_MS
MONTH = fs.CLOUD_WINDOW_MS


class CloudReplyTest(unittest.TestCase):
    def test_aligned_series(self):
        readings = fs.parse_cloud_reply(CLOUD_REPLY_DATA, with_light=True)
        self.assertEqual(
            [(r.ts_ms, r.temperature_c, r.humidity, r.light_level) for r in readings],
            [
                (1797476169532, 20.4, 47, 4),
                (1797476229532, 20.5, 48, 5),
            ],
        )

    def test_meter_has_no_light(self):
        readings = fs.parse_cloud_reply(CLOUD_REPLY_DATA, with_light=False)
        self.assertEqual([r.light_level for r in readings], [None, None])

    def test_unpaired_temperature_is_dropped(self):
        data = dict(CLOUD_REPLY_DATA, humidity=CLOUD_REPLY_DATA["humidity"][:1])
        self.assertEqual(len(fs.parse_cloud_reply(data, False)), 1)

    def test_empty(self):
        self.assertEqual(fs.parse_cloud_reply({}, True), [])


class CloudWindowTest(unittest.TestCase):
    NOW = 1_800_000_000_000

    def test_recent_reading_needs_one_short_window(self):
        newest = self.NOW - 2 * 3_600_000
        self.assertEqual(
            list(fs.new_cloud_windows(self.NOW, newest)), [(self.NOW - DAY, self.NOW)]
        )

    def test_gap_longer_than_a_month_needs_more_windows(self):
        newest = self.NOW - 40 * DAY
        windows = list(fs.new_cloud_windows(self.NOW, newest))
        self.assertEqual(
            windows,
            [
                (self.NOW - MONTH, self.NOW),
                (newest + fs.CLOUD_OVERLAP_MS, self.NOW - MONTH),
            ],
        )

    def test_lookback_limit_also_bounds_new_readings(self):
        newest = self.NOW - 100 * DAY
        floor = self.NOW - 60 * DAY
        windows = list(fs.new_cloud_windows(self.NOW, newest, floor))
        self.assertEqual(
            windows,
            [
                (self.NOW - MONTH, self.NOW),
                (floor + fs.CLOUD_OVERLAP_MS, self.NOW - MONTH),
            ],
        )

    def test_first_download_steps_back_a_month_at_a_time(self):
        windows = list(fs.old_cloud_windows(self.NOW, None, None))
        self.assertEqual(len(windows), fs.CLOUD_MAX_WINDOWS)
        self.assertEqual(windows[0], (self.NOW - MONTH, self.NOW))
        self.assertEqual(windows[1], (self.NOW - 2 * MONTH, self.NOW - MONTH))

    def test_lookback_limit_trims_the_last_window(self):
        windows = list(fs.old_cloud_windows(self.NOW, None, 60 * DAY))
        self.assertEqual(
            windows,
            [(self.NOW - MONTH, self.NOW), (self.NOW - 59 * DAY, self.NOW - MONTH)],
        )

    def test_nothing_older_within_the_limit_is_requested(self):
        oldest = self.NOW - 60 * DAY  # stored as far back as the limit allows
        self.assertEqual(list(fs.old_cloud_windows(self.NOW, oldest, 60 * DAY)), [])

    def test_older_windows_start_before_the_oldest_stored_reading(self):
        oldest = self.NOW - 100 * DAY
        first = next(fs.old_cloud_windows(self.NOW, oldest, None))
        self.assertEqual(
            first, (oldest + fs.CLOUD_OVERLAP_MS - MONTH, oldest + fs.CLOUD_OVERLAP_MS)
        )


class FakeCloud:
    """Stands in for the cloud's history endpoint.

    It holds one reading a minute from first_ms to last_ms and answers a
    request the way the server does: everything from about a day before
    `start` up to shortly before `end`."""

    def __init__(self, first_ms, last_ms):
        self.first_ms = first_ms
        self.last_ms = last_ms
        self.reads = 0

    def read(self, start, end):
        self.reads += 1
        low = max(start - fs.CLOUD_OVERLAP_MS, self.first_ms)
        high = min(end - MINUTE, self.last_ms)
        return [
            fs.CloudReading(ts, 20.0, 40, None) for ts in range(low, high + 1, MINUTE)
        ]

    def deliverable(self, end_ms):
        """How many readings a request ending at end_ms can return."""
        return max(
            0, (min(self.last_ms, end_ms - MINUTE) - self.first_ms) // MINUTE + 1
        )


class DownloadCloudTest(unittest.TestCase):
    NOW = 1_800_000_000_000
    MAC = "DE:F7:B5:E2:7C:1C"

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(fs.SCHEMA)
        self.pause = fs.CLOUD_PAUSE
        fs.CLOUD_PAUSE = 0
        fs.upsert_device(
            self.conn, fs.parse_advert(HUB2_SVC, HUB2_MFR), "2026-12-18T00:00:00Z"
        )

    def tearDown(self):
        fs.CLOUD_PAUSE = self.pause
        self.conn.close()

    def download(self, cloud, **kwargs):
        return fs.download_cloud(
            self.conn, self.MAC, cloud.read, now_ms=self.NOW, **kwargs
        )

    def stored(self):
        row = self.conn.execute(
            "SELECT COUNT(*), MIN(ts_ms), MAX(ts_ms) FROM cloud_history WHERE mac = ?",
            (self.MAC,),
        ).fetchone()
        return row

    def test_first_download_stores_everything_and_finds_the_start(self):
        cloud = FakeCloud(self.NOW - 100 * DAY, self.NOW - 3_600_000)
        self.assertEqual(self.download(cloud), cloud.deliverable(self.NOW))
        self.assertEqual(
            self.stored(), (cloud.deliverable(self.NOW), cloud.first_ms, cloud.last_ms)
        )
        self.assertTrue(fs.cloud_backfill_complete(self.conn, self.MAC))
        self.assertEqual(cloud.reads, 5)  # four months of data, then an empty window

    def test_lookback_limit_is_exact_and_holds_on_later_runs(self):
        cloud = FakeCloud(self.NOW - 100 * DAY, self.NOW - 3_600_000)
        self.assertLess(
            self.download(cloud, lookback_ms=60 * DAY), cloud.deliverable(self.NOW)
        )
        count, oldest, _ = self.stored()
        self.assertEqual(oldest, self.NOW - 60 * DAY)
        self.assertFalse(fs.cloud_backfill_complete(self.conn, self.MAC))
        # A later run with the same limit only asks about new readings.
        cloud.reads = 0
        self.assertEqual(self.download(cloud, lookback_ms=60 * DAY), 0)
        self.assertEqual(cloud.reads, 1)
        self.assertEqual(self.stored()[0], count)

    def test_interrupted_download_resumes_with_the_older_readings(self):
        cloud = FakeCloud(self.NOW - 100 * DAY, self.NOW - 3_600_000)
        self.download(cloud, lookback_ms=60 * DAY)
        self.download(cloud)
        self.assertEqual(self.stored()[0], cloud.deliverable(self.NOW))
        self.assertTrue(fs.cloud_backfill_complete(self.conn, self.MAC))

    def test_later_runs_only_ask_for_new_readings(self):
        cloud = FakeCloud(self.NOW - 100 * DAY, self.NOW - 3_600_000)
        self.download(cloud)
        cloud.last_ms += 3_600_000  # an hour of readings since the last run
        cloud.reads = 0
        # The fake, like the server, returns nothing from right at `end`.
        self.assertEqual(self.download(cloud), 59)
        self.assertEqual(cloud.reads, 1)
        self.assertEqual(self.stored()[0], cloud.deliverable(self.NOW))

    def test_nothing_new_stores_nothing(self):
        cloud = FakeCloud(self.NOW - 100 * DAY, self.NOW - 3_600_000)
        self.download(cloud)
        self.assertEqual(self.download(cloud), 0)


class EnvFileTest(unittest.TestCase):
    def test_only_switchbot_keys_are_read(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text(
                "# a comment\n"
                "SPOTIPY_CLIENT_ID=not-mine\n"
                'SWITCHBOT_EMAIL="me@example.com"\n'
                "SWITCHBOT_PASSWORD = 'p a s s'\n"
                "\n"
                "SWITCHBOT_TOKEN=abc\n",
                encoding="utf-8",
            )
            values = fs.read_env_file(path)
        self.assertEqual(
            values,
            {
                "SWITCHBOT_EMAIL": "me@example.com",
                "SWITCHBOT_PASSWORD": "p a s s",
                "SWITCHBOT_TOKEN": "abc",
            },
        )


if __name__ == "__main__":
    unittest.main()
