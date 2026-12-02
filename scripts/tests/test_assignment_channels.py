import importlib.util
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "fetch_site_data_channels", ROOT / "scripts" / "fetch_site_data.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class AssignmentChannelTest(unittest.TestCase):
    def test_lagging_companion_cannot_rewind_live_snapshot_or_major_order(self):
        def source(order, start):
            return {"war": {"time": 9000}, "planets": [{"index": 7, "health": 1, "maxHealth": 1}],
                    "campaigns": [], "dispatches": [], "assignments": {"id": order, "startTime": start}}

        now = int(time.time())
        old = source(111, 100)
        old.update(_currentWarTime=8000, _clientTimeMs=(now - 86400) * 1000)
        with tempfile.TemporaryDirectory() as folder, patch.object(MODULE, "SITE_ROOT", folder), \
                patch.object(MODULE, "fetch_official", return_value=None) as official, \
                patch.object(MODULE, "fetch_companion", return_value=old), \
                patch.object(MODULE, "fetch_hd2dev", return_value=None), \
                patch.object(MODULE, "fetch_player_records", return_value=[]), \
                patch.object(MODULE, "_load_snapshot", return_value={}), patch.object(MODULE, "_save_snapshot"), \
                patch.object(MODULE, "_save_maxh_cache"), patch.object(MODULE, "_ensure_reward_types"):
            target = Path(folder) / "HD2-Galatic_war-Map/data.json"
            target.parent.mkdir()
            saved = json.dumps({"fetchedAt": MODULE.norm_time(now - 300), "planets": [{"index": 7}]})
            target.write_text(saved, encoding="utf-8")
            for age in (86400, -600, 600):
                old["_clientTimeMs"] = (now - age) * 1000
                MODULE.main()
                self.assertEqual(target.read_text(encoding="utf-8"), saved)
            old["_clientTimeMs"] = (now - 60) * 1000
            MODULE.main()
            self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["fetchedAt"], MODULE.norm_time(now - 60))
            official.return_value = source(222, 8500)
            MODULE.main()
            self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["assignments"]["id"], 222)
            old["_currentWarTime"] = 8999
            MODULE.main()
            self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["assignments"]["id"], 111)
            del old["_clientTimeMs"]
            del old["_currentWarTime"]
            official.return_value = None
            MODULE.main()
            self.assertTrue(json.loads(target.read_text(encoding="utf-8"))["fetchedAt"].endswith("+08:00"))

    def test_fetch_drops_old_translation_at_rollover_and_preserves_current_one(self):
        active = {"id": 222, "title": "Current order", "briefing": "Current briefing"}
        source = {"war": {"time": 200}, "planets": [{"index": 7, "name": "Test", "health": 1,
                  "maxHealth": 1}], "campaigns": [], "dispatches": [], "assignments": active}
        news = [{"id": 111}]
        with tempfile.TemporaryDirectory() as folder, patch.object(MODULE, "SITE_ROOT", folder), \
                patch.object(MODULE, "fetch_official", return_value=source), \
                patch.object(MODULE, "fetch_companion", return_value=None), \
                patch.object(MODULE, "fetch_hd2dev", return_value=None), \
                patch.object(MODULE, "fetch_player_records", return_value=[]), \
                patch.object(MODULE, "_load_snapshot", return_value={}), patch.object(MODULE, "_save_snapshot"), \
                patch.object(MODULE, "_save_maxh_cache"), patch.object(MODULE, "_ensure_reward_types"):
            target = Path(folder) / "HD2-Galatic_war-Map/data.json"
            target.parent.mkdir()
            for major, retained in [({"id32": 111, "translated_brief": "old"}, False),
                                    ({"id32": "222", "translated_brief": "current"}, True),
                                    ({"brief": "Current briefing", "translated_brief": "legacy"}, True),
                                    ({"brief": "Old briefing", "translated_brief": "old"}, False)]:
                with self.subTest(major=major):
                    target.write_text(json.dumps({"assignments": {"id": 111}, "major_order": major,
                                                  "news": news}), encoding="utf-8")
                    MODULE.main()
                    doc = json.loads(target.read_text(encoding="utf-8"))
                    self.assertEqual(doc["assignments"]["id"], 222)
                    self.assertEqual(doc.get("major_order"), major if retained else None)
                    self.assertEqual(doc["news"], news)

    def test_normalize_keeps_strategic_assignment_and_clock(self):
        raw = {
            "id32": 3504692473,
            "startTime": 85856280,
            "expiresIn": 315706,
            "progress": [0, 0, 0, 0],
            "setting": {
                "overrideTitle": "STRATEGIC THREAT",
                "overrideBrief": "Investigate TCS+ breach reports.",
                "tasks": [{"type": 13}] * 4,
                "rewards": [],
            },
        }
        out = MODULE.normalize_assignment(raw, clock=1793740000, war_now=85857000)
        self.assertEqual(out["id"], 3504692473)
        self.assertEqual(out["title"], "STRATEGIC THREAT")
        self.assertEqual(len(out["tasks"]), 4)
        self.assertTrue(out["startedAt"].endswith("Z"))
        self.assertTrue(out["deadline"].endswith("Z"))
        self.assertEqual(out["rewards"], [])


if __name__ == "__main__":
    unittest.main()
