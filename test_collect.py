import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import collect as c


class CollectionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        target = patch.object(c, "DATA_DIR", self.root)
        target.start()
        self.addCleanup(target.stop)

    def test_rollover(self):
        for wall, cycle in (
            ("04:59", "2026-12-31T18"),
            ("05:00", "2027-01-01T00"),
            ("10:59", "2027-01-01T00"),
            ("11:00", "2027-01-01T06"),
        ):
            stamp = dt.datetime.fromisoformat(f"2027-01-01T{wall}:00Z")
            self.assertEqual(c.eligible_synoptic_cycle(stamp), f"{cycle}:00:00Z")

    def test_payload_and_cycle(self):
        day = "2026-12-27"
        cycle = day + "T00:00:00Z"
        stamp = day + "T05:12:00Z"
        start = dt.datetime.fromisoformat(cycle)
        items = []
        for lat, lon in c.AIRPORTS.values():
            grid = {"time": [(start + dt.timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(72)]}
            units = {}
            for model in c.MODELS.split(","):
                units[f"wind_speed_10m_{model}"] = "m/s"
                for field in c.FIELDS:
                    grid[f"{field}_{model}"] = [0.0] * 72
            items.append(
                dict(latitude=lat, longitude=lon, utc_offset_seconds=0, hourly=grid, hourly_units=units)
            )
        path = self.root / "nwp" / f"{day}.jsonl"
        path.parent.mkdir()
        path.write_bytes(
            b'null\n\xff\n[]\n{"bad"\n'
            + b"".join(json.dumps(dict(icaoId=k, targetCycleUtc=cycle)).encode() + b"\n" for k in c.AIRPORTS)
        )
        self.assertFalse(c._has_nwp_for_cycle(day, cycle))
        with (
            patch.object(c, "fetch_json", return_value=items),
            patch.object(c, "utc_now", return_value=stamp),
        ):
            self.assertEqual(c.collect_nwp(day, stamp, cycle), 19)
        self.assertTrue(c._has_nwp_for_cycle(day, cycle))
        lines = path.read_bytes().splitlines()
        last = json.loads(lines[-1])
        self.assertEqual(last["data"]["hourly"]["time"][0], day + "T06:00")
        last["data"]["hourly"]["temperature_2m_gfs_seamless"] = []
        path.write_bytes(b"\n".join(lines[:-1] + [json.dumps(last).encode()]))
        self.assertFalse(c._has_nwp_for_cycle(day, cycle))

    def test_midnight_dedup(self):
        key = lambda r: (r["id"],)
        for day, expected in [("2026-12-31", 1), ("2027-01-01", 0)]:
            n = c.append_deduped(self.root / f"{day}.jsonl", [{"id": "test"}], key, day)
            self.assertEqual(n, expected)

    def test_partial_failure(self):
        with (
            patch.object(c, "collect_awc", side_effect=[TimeoutError(), 1]) as awc,
            patch.object(c, "collect_nwp"),
        ):
            self.assertEqual(c.main(), 1)
            self.assertEqual(awc.call_count, 2)


if __name__ == "__main__":
    unittest.main()
