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
import http.client
import importlib.util
import io
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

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

    It holds one reading a minute from first_ms to last_ms, except
    inside `absent`, a (start, end) interval with none, and answers a
    request the way the server does: everything from about a day before
    `start` up to shortly before `end`."""

    def __init__(self, first_ms, last_ms, absent=None):
        self.first_ms = first_ms
        self.last_ms = last_ms
        self.absent = absent
        self.reads = 0
        self.last_request = None

    def holds(self, ts):
        return not (self.absent and self.absent[0] <= ts < self.absent[1])

    def read(self, start, end):
        self.reads += 1
        self.last_request = (start, end)
        low = max(start - fs.CLOUD_OVERLAP_MS, self.first_ms)
        high = min(end - MINUTE, self.last_ms)
        points = range(low, high + 1, MINUTE)
        if self.absent:
            points = [ts for ts in points if self.holds(ts)]
        return [fs.CloudReading(ts, 20.0, 40, None) for ts in points]

    def deliverable(self, end_ms):
        """How many readings a request ending at end_ms can return."""
        last = min(self.last_ms, end_ms - MINUTE)
        count = max(0, (last - self.first_ms) // MINUTE + 1)
        if self.absent and count:
            # Subtract the readings inside `absent`.
            start = max(self.absent[0], self.first_ms)
            stop = min(self.absent[1], last + MINUTE)
            if start < stop:
                first_missing = start - (start - self.first_ms) % MINUTE
                last_missing = stop - MINUTE - (stop - MINUTE - self.first_ms) % MINUTE
                if last_missing >= first_missing:
                    count -= (last_missing - first_missing) // MINUTE + 1
        return count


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
        # Four windows hold data. The empty ones after them don't count
        # as the end of the record until one reaches back further than
        # the cloud keeps readings.
        self.assertGreater(cloud.reads, 4)
        reach = cloud.last_request[0] - fs.CLOUD_OVERLAP_MS
        self.assertLessEqual(reach, self.NOW - fs.CLOUD_MIN_REACH_MS)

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

    def test_a_run_after_several_days_gets_all_the_new_readings(self):
        # The last run stored readings that end four days ago.
        cloud = FakeCloud(self.NOW - 100 * DAY, self.NOW - 4 * DAY)
        before = self.download(cloud)
        self.assertEqual(before, cloud.deliverable(self.NOW))
        # Since then the cloud has collected three days more, but, as
        # ever, nothing from the last hour.
        cloud.last_ms = self.NOW - 3_600_000
        cloud.reads = 0
        self.assertEqual(self.download(cloud), cloud.deliverable(self.NOW) - before)
        self.assertEqual(cloud.reads, 1)
        self.assertEqual(self.stored()[0], cloud.deliverable(self.NOW))

    def test_a_device_offline_for_months_is_backfilled_past_the_gap(self):
        offline = (self.NOW - 200 * DAY, self.NOW - 150 * DAY)  # 50 days, no readings
        cloud = FakeCloud(self.NOW - 300 * DAY, self.NOW - 3_600_000, absent=offline)
        self.assertEqual(self.download(cloud), cloud.deliverable(self.NOW))
        self.assertEqual(self.stored()[0], cloud.deliverable(self.NOW))
        self.assertTrue(fs.cloud_backfill_complete(self.conn, self.MAC))

    def test_a_limit_ending_in_a_gap_is_not_mistaken_for_the_clouds_start(self):
        floor = self.NOW - 60 * DAY
        # No readings for five days around where the limit lands.
        cloud = FakeCloud(
            self.NOW - 100 * DAY,
            self.NOW - 3_600_000,
            absent=(floor - DAY, floor + 4 * DAY),
        )
        self.download(cloud, lookback_ms=60 * DAY)
        self.assertGreater(
            self.stored()[1], floor + 3 * DAY
        )  # the oldest is after the gap
        self.assertFalse(fs.cloud_backfill_complete(self.conn, self.MAC))

        # Soon after, the same limit asks for a window that only repeats
        # stored readings. That must not count as the record's end.
        later = self.NOW + 3_600_000
        fs.download_cloud(
            self.conn, self.MAC, cloud.read, now_ms=later, lookback_ms=60 * DAY
        )
        self.assertFalse(fs.cloud_backfill_complete(self.conn, self.MAC))

        # So raising the limit later still gets the older readings.
        fs.download_cloud(self.conn, self.MAC, cloud.read, now_ms=later)
        self.assertEqual(self.stored()[0], cloud.deliverable(later))
        self.assertTrue(fs.cloud_backfill_complete(self.conn, self.MAC))


class EnvFileTest(unittest.TestCase):
    def test_only_switchbot_keys_are_read(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text(
                "# a comment\n"
                "SPOTIPY_CLIENT_ID=not-mine\n"
                'SWITCHBOT_EMAIL="me@example.com"\n'
                "SWITCHBOT_PASSWORD = 'p a s s'\n"
                "export SWITCHBOT_TOKEN=abc\n"
                "\n",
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


class EnvFileLocationTest(unittest.TestCase):
    """Where the account login is looked for, and what wins."""

    def test_search_starts_nearest_and_stops_at_the_repo_root(self):
        with tempfile.TemporaryDirectory() as folder:
            above = Path(folder)  # stands in for a directory above the repo
            (above / ".env").write_text("SWITCHBOT_EMAIL=outside\n")
            repo = above / "repo"
            (repo / ".git").mkdir(parents=True)
            script = repo / "a" / "b"
            script.mkdir(parents=True)
            self.assertIsNone(fs.find_env_file((script,)))  # not outside the repo
            (repo / ".env").write_text("SWITCHBOT_EMAIL=repo-root\n")
            self.assertEqual(fs.find_env_file((script,)), (repo / ".env").resolve())
            (script / ".env").write_text("SWITCHBOT_EMAIL=next-to-script\n")
            self.assertEqual(fs.find_env_file((script,)), (script / ".env").resolve())

    def test_environment_wins_over_the_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text(
                "SWITCHBOT_EMAIL=file@example.com\nSWITCHBOT_PASSWORD=from-file\n"
            )
            with (
                mock.patch.object(fs, "find_env_file", return_value=path),
                mock.patch.dict(
                    os.environ, {"SWITCHBOT_EMAIL": "env@example.com"}, clear=False
                ),
            ):
                # The environment's email, the file's password.
                self.assertEqual(
                    fs.cloud_credentials(), ("env@example.com", "from-file")
                )

    def test_both_from_the_file_when_the_environment_has_neither(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            mock.patch.object(fs, "find_env_file") as find,
            mock.patch.dict(os.environ, {}, clear=True),
        ):
            path = Path(folder) / ".env"
            path.write_text("SWITCHBOT_EMAIL=file@example.com\nSWITCHBOT_PASSWORD=p\n")
            find.return_value = path
            self.assertEqual(fs.cloud_credentials(), ("file@example.com", "p"))

    def test_none_when_only_the_email_is_known(self):
        with (
            mock.patch.object(fs, "find_env_file", return_value=None),
            mock.patch.dict(os.environ, {"SWITCHBOT_EMAIL": "a@b.c"}, clear=True),
        ):
            self.assertIsNone(fs.cloud_credentials())

    def test_the_working_directory_is_not_searched(self):
        # A .env belonging to whatever directory the script is run from
        # must not supply the account login.
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "repo" / "sub"
            script.mkdir(parents=True)
            (script.parent / ".git").mkdir()
            elsewhere = Path(folder) / "elsewhere"
            elsewhere.mkdir()
            (elsewhere / ".env").write_text("SWITCHBOT_EMAIL=stray\n")
            cwd = os.getcwd()
            try:
                os.chdir(elsewhere)
                with mock.patch.object(fs, "SCRIPT_DIR", script):
                    self.assertIsNone(fs.find_env_file())
                    (script.parent / ".env").write_text("SWITCHBOT_EMAIL=repo-root\n")
                    self.assertEqual(
                        fs.find_env_file(), (script.parent / ".env").resolve()
                    )
            finally:
                os.chdir(cwd)


class CloudErrorTest(unittest.TestCase):
    def test_unexpected_reply_shape_fails_the_device_not_the_run(self):
        reply = {
            "resultCode": 100,
            # A temperature point with a humidity partner but no timestamp.
            "data": {
                "temperature": [{"info": 20.5}],
                "humidity": [{"timestamp": 1797476169532, "info": 40}],
            },
        }
        with (
            mock.patch.object(fs, "cloud_post", return_value=reply),
            self.assertRaises(fs.CloudError),
        ):
            fs.cloud_readings(
                "https://example.invalid",
                "t",
                mac="AA:BB",
                device_type="WoMeterPlus",
                start=0,
                end=1,
            )

    def test_refused_reply_is_a_cloud_error(self):
        reply = {"resultCode": 500, "message": "Internal server error"}
        with (
            mock.patch.object(fs, "cloud_post", return_value=reply),
            self.assertRaises(fs.CloudError),
        ):
            fs.cloud_readings(
                "https://example.invalid",
                "t",
                mac="AA:BB",
                device_type="WoHub2",
                start=0,
                end=1,
            )

    def test_request_contents(self):
        replies = iter(
            [
                {"resultCode": 100, "data": CLOUD_REPLY_DATA},
                {
                    "resultCode": 100,
                    "data": {
                        key: [{"timestamp": 1797476169532, "info": value}]
                        for key, value in (
                            ("temperature", 20.4),
                            ("humidity", 47),
                            ("light", 4),
                        )
                    },
                },
            ]
        )
        with mock.patch.object(
            fs, "cloud_post", side_effect=lambda *a, **k: next(replies)
        ) as post:
            meter = fs.cloud_readings(
                "https://example.invalid",
                "t",
                mac="aa:bb:cc:dd:ee:ff",
                device_type="WoMeterPlus",
                start=10,
                end=20,
            )
            hub = fs.cloud_readings(
                "https://example.invalid",
                "t",
                mac="AA:BB:CC:DD:EE:FF",
                device_type="WoHub2",
                start=10,
                end=20,
            )
        self.assertEqual([r.light_level for r in meter], [None, None])
        self.assertEqual([r.light_level for r in hub], [4])
        self.assertEqual(
            post.call_args_list[0].args[1],
            {
                "deviceID": "AABBCCDDEEFF",
                "deviceType": "WoMeterPlus",
                "dataMetricsTypes": ["temperature", "humidity"],
                "start": 10,
                "end": 20,
            },
        )
        self.assertEqual(
            post.call_args_list[1].args[1]["dataMetricsTypes"],
            ["temperature", "humidity", "light"],
        )

    def test_login_uses_the_account_api_and_the_users_region(self):
        replies = iter(
            [
                {"statusCode": 100, "body": {"access_token": "token-123"}},
                {"statusCode": 100, "body": {"botRegion": "jp"}},
            ]
        )
        with mock.patch.object(
            fs, "cloud_post", side_effect=lambda *a, **k: next(replies)
        ) as post:
            base, token = fs.cloud_session("me@example.com", "secret")
        self.assertEqual(
            (base, token), ("https://wonderlabs.jp.api.switchbot.net", "token-123")
        )
        login = post.call_args_list[0]
        self.assertEqual(login.args[0], f"{fs.ACCOUNT_API}/account/api/v1/user/login")
        self.assertEqual(
            login.args[1],
            {
                "clientId": fs.APP_CLIENT_ID,
                "username": "me@example.com",
                "password": "secret",
                "grantType": "password",
                "verifyCode": "",
            },
        )
        self.assertEqual(len(login.args), 2)  # the login itself carries no token
        self.assertEqual(
            post.call_args_list[1].args[0],
            f"{fs.ACCOUNT_API}/account/api/v1/user/userinfo",
        )
        self.assertEqual(
            post.call_args_list[1].args[2], "token-123"
        )  # bare, no "Bearer"

    def test_refused_login_is_a_cloud_error(self):
        with (
            mock.patch.object(fs, "cloud_post", return_value={"statusCode": 401}),
            self.assertRaises(fs.CloudError),
        ):
            fs.cloud_session("me@example.com", "wrong")

    def test_http_and_network_failures_name_the_host_only(self):
        for failure in (
            fs.urllib.error.HTTPError("url", 500, "boom", {}, None),
            fs.urllib.error.URLError("offline"),
            http.client.IncompleteRead(b"partial"),  # a connection that drops mid-reply
        ):
            with (
                mock.patch.object(fs.urllib.request, "urlopen", side_effect=failure),
                self.assertRaises(fs.CloudError) as caught,
            ):
                fs.cloud_post(
                    "https://example.invalid/wonder/x",
                    {"password": "secret"},
                    "token",
                )
            self.assertNotIn("secret", str(caught.exception))
            self.assertNotIn("token", str(caught.exception))
            self.assertIn("example.invalid", str(caught.exception))


class FetchCloudTest(unittest.TestCase):
    """The per-device driver around download_cloud."""

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(fs.SCHEMA)
        now = "2026-12-18T00:00:00Z"
        fs.upsert_device(self.conn, fs.parse_advert(HUB2_SVC, HUB2_MFR), now)
        fs.upsert_device(
            self.conn, fs.parse_advert(METER_PLUS_SVC, METER_PLUS_MFR), now
        )
        self.pause = fs.CLOUD_PAUSE
        fs.CLOUD_PAUSE = 0

    def tearDown(self):
        fs.CLOUD_PAUSE = self.pause
        self.conn.close()

    def notes(self):
        return [
            row[0]
            for row in self.conn.execute("SELECT notes FROM fetch_history ORDER BY id")
        ]

    def test_a_missing_login_is_logged_for_each_device(self):
        out = io.StringIO()
        with (
            mock.patch.object(fs, "cloud_credentials", return_value=None),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(fs.fetch_cloud(self.conn, None, None), 2)
        self.assertEqual(self.notes(), ["cloud: account login not configured"] * 2)

    def test_cloud_failures_are_logged_and_the_other_devices_continue(self):
        def readings(base, token, mac, device_type, start, end):
            if device_type == "WoMeterPlus":
                raise fs.CloudError("HTTP 500 from example.invalid")
            return []

        with (
            mock.patch.object(fs, "cloud_credentials", return_value=("e", "p")),
            mock.patch.object(
                fs, "cloud_session", return_value=("https://example.invalid", "t")
            ),
            mock.patch.object(fs, "cloud_readings", side_effect=readings),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(fs.fetch_cloud(self.conn, None, None), 1)
        # The Hub 2 sorts first and succeeded with nothing new; the Meter Plus failed.
        self.assertEqual(
            self.notes(), ["cloud", "cloud: CloudError: HTTP 500 from example.invalid"]
        )

    def test_only_supported_devices_are_asked_and_a_filter_narrows_it(self):
        # A Meter has no cloud download, so it must never be asked.
        self.conn.execute(
            "INSERT INTO devices (mac, model_code, model_name, first_seen, last_seen) "
            "VALUES ('11:22:33:44:55:66', 'T', 'Meter', 'x', 'x')"
        )
        asked = []

        def readings(base, token, mac, device_type, start, end):
            asked.append(mac)
            return []

        def run(only):
            asked.clear()
            with (
                mock.patch.object(fs, "cloud_credentials", return_value=("e", "p")),
                mock.patch.object(
                    fs, "cloud_session", return_value=("https://example.invalid", "t")
                ),
                mock.patch.object(fs, "cloud_readings", side_effect=readings),
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(fs.fetch_cloud(self.conn, only, None), 0)

        # Windows keep going back until one reaches further than the cloud
        # keeps readings; only then does an empty reply end the search.
        windows_before_the_end = next(
            k
            for k in range(1, fs.CLOUD_MAX_WINDOWS + 1)
            if fs.CLOUD_WINDOW_MS * k + fs.CLOUD_OVERLAP_MS >= fs.CLOUD_MIN_REACH_MS
        )

        run({"EF:80:18:B5:27:C4"})
        self.assertEqual(set(asked), {"EF:80:18:B5:27:C4"})
        self.assertEqual(len(asked), windows_before_the_end)

        run(None)
        # The Meter Plus is already known to have nothing older, so only
        # the Hub 2 is asked, and the Meter never is.
        self.assertEqual(set(asked), {"DE:F7:B5:E2:7C:1C"})
        self.assertEqual(len(asked), windows_before_the_end)
        self.assertNotIn("11:22:33:44:55:66", asked)
        for mac in ("DE:F7:B5:E2:7C:1C", "EF:80:18:B5:27:C4"):
            self.assertTrue(fs.cloud_backfill_complete(self.conn, mac))

    def test_a_failed_login_is_logged_for_each_device(self):
        with (
            mock.patch.object(fs, "cloud_credentials", return_value=("e", "p")),
            mock.patch.object(
                fs,
                "cloud_session",
                side_effect=fs.CloudError("login was refused (statusCode 401)"),
            ),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(fs.fetch_cloud(self.conn, None, None), 2)
        self.assertEqual(
            self.notes(),
            ["cloud: CloudError: login was refused (statusCode 401)"] * 2,
        )

    def test_the_note_names_what_stopped_the_download(self):
        # One reading per window, at the window's start, so each run
        # reaches further back and the note has reason to appear.
        def one_reading(base, token, mac, device_type, start, end):
            return [fs.CloudReading(start, 20.0, 40, None)]

        out = io.StringIO()
        only = {"DE:F7:B5:E2:7C:1C"}
        with (
            mock.patch.object(fs, "cloud_credentials", return_value=("e", "p")),
            mock.patch.object(
                fs, "cloud_session", return_value=("https://example.invalid", "t")
            ),
            mock.patch.object(fs, "cloud_readings", side_effect=one_reading),
            # Two windows at most, so an unlimited run is cut short
            # before it can reach the end of a cloud's record.
            mock.patch.object(fs, "CLOUD_MAX_WINDOWS", 2),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            fs.fetch_cloud(self.conn, only, None)
            self.assertIn(
                "stopped at the built-in limit of about 1,200 days; the cloud may have "
                "older readings",
                out.getvalue(),
            )
            self.assertNotIn("--cloud-days", out.getvalue())
            out.seek(0)
            out.truncate()
            fs.fetch_cloud(self.conn, only, 90)
            self.assertIn(
                "stopped at the --cloud-days limit; the cloud may have older readings",
                out.getvalue(),
            )
            # The default limit doesn't bring a note about database size.
            self.assertNotIn("MB of database", out.getvalue())

    def test_a_note_gives_the_size_to_expect_for_a_large_limit(self):
        out = io.StringIO()
        only = {"DE:F7:B5:E2:7C:1C"}
        with (
            mock.patch.object(fs, "cloud_credentials", return_value=("e", "p")),
            mock.patch.object(
                fs, "cloud_session", return_value=("https://example.invalid", "t")
            ),
            mock.patch.object(fs, "cloud_readings", return_value=[]),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            for days, expected in (
                (400, "400 days"),
                (0, "About 800 days"),
            ):  # 0 = no limit
                out.seek(0)
                out.truncate()
                fs.fetch_cloud(self.conn, only, days)
                self.assertIn(
                    f"Note: {expected} of cloud history is roughly", out.getvalue()
                )
                size = ((days or 800) * fs.CLOUD_MB_PER_YEAR / 365).__round__()
                self.assertIn(f"{size} MB of database per device", out.getvalue())

    def test_the_note_about_a_limit_is_only_printed_when_a_run_reaches_further(self):
        # The cloud holds 300 days, more than the 90-day limit, so the
        # download never reaches the record's end while the limit stands.
        # The download works from the real clock, so does the fake.
        now = int(time.time() * 1000)
        cloud = FakeCloud(now - 300 * DAY, now - 3_600_000)
        out = io.StringIO()

        def run():
            out.seek(0)
            out.truncate()
            with (
                mock.patch.object(
                    fs,
                    "cloud_readings",
                    side_effect=lambda *a: cloud.read(a[-2], a[-1]),
                ),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                fs.fetch_cloud(self.conn, {"DE:F7:B5:E2:7C:1C"}, 90)

        with (
            mock.patch.object(fs, "cloud_credentials", return_value=("e", "p")),
            mock.patch.object(
                fs, "cloud_session", return_value=("https://example.invalid", "t")
            ),
        ):
            run()
            self.assertFalse(fs.cloud_backfill_complete(self.conn, "DE:F7:B5:E2:7C:1C"))
            self.assertIn("the cloud may have older readings", out.getvalue())
            # A later run reaches no further back and stays quiet about it.
            run()
            self.assertNotIn("older readings", out.getvalue())


class OptionsTest(unittest.TestCase):
    def test_cloud_days_cant_be_negative(self):
        parser = fs.build_parser()
        self.assertEqual(parser.parse_args([]).cloud_days, fs.DEFAULT_CLOUD_DAYS)
        self.assertEqual(parser.parse_args(["--cloud-days", "0"]).cloud_days, 0)
        for bad in ("-5", "soon"):
            with (
                self.assertRaises(SystemExit),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                parser.parse_args(["--cloud-days", bad])


class RedirectTest(unittest.TestCase):
    def test_redirects_are_refused(self):
        # A redirect handler that returns nothing makes urllib raise the
        # 3xx as an error instead of following it with the token attached.
        request = fs.urllib.request.Request("https://example.invalid/a")
        handler = fs.NoRedirect()
        self.assertIsNone(
            handler.redirect_request(
                request, None, 302, "Found", {}, "https://evil.example/"
            )
        )
        self.assertNotIn(
            fs.urllib.request.HTTPRedirectHandler,
            [type(h) for h in fs._OPENER.handlers],
        )


class LargeDatabaseTest(unittest.TestCase):
    def warnings_from(self, db, **kwargs):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            fs.warn_if_large(db, **kwargs)
        return err.getvalue()

    def test_warns_before_and_after_a_download_that_adds_to_a_large_database(self):
        with tempfile.TemporaryDirectory() as folder:
            small, large = Path(folder) / "small.db", Path(folder) / "large.db"
            small.write_bytes(b"x")
            with open(large, "wb") as f:
                f.truncate(fs.LARGE_DB_BYTES)
            self.assertEqual(self.warnings_from(small), "")
            self.assertIn("100 MB", self.warnings_from(large))
            self.assertIn("already", self.warnings_from(large, before_download=True))
            self.assertEqual(self.warnings_from(small, before_download=True), "")
            # Nothing to measure: no warning and no error.
            self.assertEqual(self.warnings_from(Path(folder) / "missing.db"), "")


if __name__ == "__main__":
    unittest.main()
