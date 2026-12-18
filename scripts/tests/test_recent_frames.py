import importlib.util
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("recent", Path(__file__).resolve().parents[1] / "fetch_recent_frames.py")
recent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recent)


def frames(when, field="health"):
    return json.dumps({"data": [{"timestampUtc": (when - timedelta(minutes=15 * i)).isoformat(),
                                 field: 900 + i if field == "health" else []} for i in (1, 0)]}).encode()


class RecentFramesTests(unittest.TestCase):
    def test_each_history_is_monotonic_and_the_probe_cannot_relabel_stale_data(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            out = root / "recent"
            out.mkdir()
            data = root / "data.json"
            data.write_text(json.dumps({"planets": [{"index": i, "players": 100} for i in (7, 8, 9)]}))
            index = {"generatedAt": (now - timedelta(minutes=10)).isoformat(), "planets": [7, 8]}
            (out / "index.json").write_text(json.dumps(index))
            saved = frames(now - timedelta(minutes=15))
            for name, field in [("planet_7.json", "health"), ("planet_8.json", "health"),
                                ("planet_regions.json", "planetRegions"), ("assignments.json", "assignments")]:
                (out / name).write_bytes(frames(now - timedelta(minutes=15), field))
            with patch.object(recent, "OUT", out), patch.object(recent, "DATA_JSON", data), \
                    patch.object(recent, "fetch") as fetch:
                for bad in (frames(now - timedelta(days=1)), frames(now + timedelta(hours=1)), b'{"data":[]}'):
                    fetch.return_value = bad
                    self.assertEqual(recent.main(), 0)
                    self.assertEqual((out / "planet_7.json").read_bytes(), saved)
                    self.assertEqual(json.loads((out / "index.json").read_text()), index)

                incoming = frames(now - timedelta(minutes=1))
                fetch.side_effect = lambda url: incoming if "/planets/7/" in url else frames(now - timedelta(days=1))
                self.assertEqual(recent.main(), 0)
                self.assertEqual((out / "planet_7.json").read_bytes(), incoming)
                self.assertEqual((out / "planet_8.json").read_bytes(), saved)
                self.assertEqual((out / "assignments.json").read_bytes(), frames(now - timedelta(minutes=15), "assignments"))
                self.assertEqual(json.loads((out / "index.json").read_text())["planets"], [7, 8])
                self.assertFalse((out / "planet_9.json").exists())
                manifest = json.loads((out / "index.json").read_bytes())
                bundle = json.loads((out / manifest["homeBundle"]).read_bytes())
                self.assertEqual(bundle["generatedAt"], manifest["generatedAt"])
                self.assertEqual(bundle["schema"], 1)
                self.assertEqual(bundle["files"], {
                    name: json.loads((out / name).read_bytes()) for name in
                    ("planet_7.json", "planet_8.json", "planet_regions.json", "assignments.json")
                })

    def test_home_bundle_skips_unavailable_frames(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            index = {"generatedAt": "2026-12-18T00:00:00Z", "planets": [7]}
            (out / "planet_7.json").write_text('{"data":[]}')
            (out / "assignments.json").write_text("invalid")
            with patch.object(recent, "OUT", out):
                recent.save_home_bundle(index)
            pack = json.loads((out / index["homeBundle"]).read_bytes())
            self.assertEqual(pack["files"], {"planet_7.json": {"data": []}})


if __name__ == "__main__":
    unittest.main()
