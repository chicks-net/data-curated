#!/usr/bin/env python3
"""Unit tests for fetch-switchbot.py's parsing and bookkeeping.

Run with: python3 -m unittest test_fetch_switchbot
(or: just switchbot-test)

No Bluetooth or bleak needed: bleak is only imported inside the
functions that talk to hardware. The byte fixtures are real replies
captured from a Meter Plus and a Hub 2.
"""

import importlib.util
import sqlite3
import unittest
from pathlib import Path

_SCRIPT_PATH = Path(__file__).parent / "fetch-switchbot.py"
_spec = importlib.util.spec_from_file_location("fetch_switchbot", _SCRIPT_PATH)
fs = importlib.util.module_from_spec(_spec)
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


if __name__ == "__main__":
    unittest.main()
