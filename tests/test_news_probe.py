import copy
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import news_probe as p


class Gate(unittest.TestCase):
    def setUp(self):
        def fetch(path, language="zh-Hans"):
            zh = language == "zh-Hans"
            if path.endswith("WarID"):
                return {"id": 801}
            if path.endswith("Status"):
                return dict(time=123, globalEvents=[dict(eventId=1, id32=7, title="令", message="正文")])
            if "NewsFeed" in path:
                return [dict(id=2, published=120, message="官中" if zh else "news")]
            return [dict(id32=3, setting=dict(overrideBrief="简报" if zh else "brief", tasks=[{"type": 9}]))]
        self.now = 1800000000
        self.source = p.live(fetch)
        self.old = copy.deepcopy(self.source)
        self.old["retrieved_at"] = datetime.fromtimestamp(self.now, timezone.utc).isoformat()

    def test_metadata_and_changes(self):
        self.old["assignments"][0].update(progress=[123], expires_in=999)
        self.old["war_time_seconds"] = 1
        self.assertEqual(p.plan(self.source, self.old, {}, self.now), (False, {}))
        for key, field in [("dispatches", "raw_message"), ("dispatches", "original"),
                           ("assignments", "title"), ("assignments", "tasks"),
                           ("global_events", "message")]:
            new = copy.deepcopy(self.source)
            new[key][0][field] = "changed"
            self.assertTrue(p.plan(new, self.old, {}, self.now)[0])
        self.assertTrue(p.plan(self.source, self.old, {}, self.now + 28800)[0])

    def test_retry_budget_and_priority(self):
        self.old["ai_pending"] = True
        probe = Mock(return_value=self.source)
        send, state = p.tick({}, self.now, self.old, probe)
        self.assertTrue(send)
        self.assertFalse(p.tick(state, self.now + 300, self.old, probe)[0])
        probe.assert_called_once()
        self.assertFalse(p.tick(state, self.now + 900, self.old, probe)[0])
        self.assertTrue(p.tick(state, self.now + 1800, self.old, probe)[0])
        self.source["assignments"] = []
        self.assertTrue(p.tick(state, self.now + 900, self.old, probe)[0])
        state["sent"] = [self.now] * 16
        self.assertFalse(p.tick(state, self.now + 900, self.old, probe)[0])
        self.assertTrue(p.tick(state, self.now + 86400, self.old, probe)[0])

    def test_actual_output_and_force(self):
        tick = p.tick
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root / "output"
            with patch.object(p, "ROOT", root), patch.object(p, "STATE", root / "state"), \
                    patch.dict(os.environ, GITHUB_OUTPUT=str(path), FORCE_TRANSLATE_SYNC="false"), \
                    patch.object(p, "get", side_effect=AssertionError), patch.object(
                        p, "tick", side_effect=lambda state, now, published: tick(
                            state, self.now, published, lambda: self.source)):
                p.main()
                p.main()
                self.assertEqual(path.read_text().splitlines(), ["send=true"])
                os.environ["FORCE_TRANSLATE_SYNC"] = "true"
                p.main()
                self.assertEqual(len(path.read_text().splitlines()), 2)

    def test_task_alignment(self):
        data = dict(assignments=dict(id=3, tasks=[{"type": 9}], progress=[42]),
                    major_order=dict(id32=3, tasks=dict(id32=3, items=[dict(index=0)])))
        self.assertTrue(p.refresh_progress(data, self.old))
        self.assertEqual(data["major_order"]["tasks"]["items"][0]["progress"], 42)
        data["assignments"]["tasks"][0]["type"] = 10
        self.assertFalse(p.refresh_progress(data, self.old))
        data["assignments"]["id"] = 5
        self.assertFalse(p.refresh_progress(data, self.old))

    def test_upstream_error(self):
        with self.assertRaises(TimeoutError):
            p.tick({}, self.now, self.old, Mock(side_effect=TimeoutError()))
