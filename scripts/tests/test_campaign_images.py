import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "fetch_site_data",
    ROOT / "scripts" / "fetch_site_data.py",
)
fetch = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = fetch
spec.loader.exec_module(fetch)


class CampaignImageTests(unittest.TestCase):
    def test_companion_media_id_maps_to_news_webp(self):
        banner = fetch.campaign_banner_of(389427183)
        self.assertEqual(banner["name"], "tcsplus6")
        self.assertEqual(banner["path"], "/news/tcsplus6.webp")
        self.assertTrue(banner["url"].endswith("/news/tcsplus6.webp"))
        self.assertNotIn("local", banner)

    def test_local_media_id_has_no_remote_url(self):
        banner = fetch.campaign_banner_of(1156489171)
        self.assertEqual(banner["name"], "sereneg_containment")
        self.assertIsNone(banner["url"])
        self.assertIsNone(banner["path"])
        self.assertTrue(banner["local"])

    def test_unknown_media_id_returns_none(self):
        self.assertIsNone(fetch.campaign_banner_of(1))
        self.assertIsNone(fetch.campaign_banner_of(None))
        self.assertIsNone(fetch.campaign_banner_of("nope"))

    def test_every_local_banner_ships_as_a_real_webp(self):
        for media_id, name in fetch.LOCAL_CAMPAIGN_BANNERS.items():
            path = os.path.join(fetch.CAMPAIGN_ASSET_DIR, f"banner_{name}.webp")
            self.assertTrue(os.path.exists(path), f"missing local art for {media_id}: {path}")
            with open(path, "rb") as handle:
                self.assertEqual(fetch._image_kind(handle.read(16)), "webp")

    def test_resolute_shield_uses_three_distinct_shipped_phase_images(self):
        media_ids = [497070483, 1353566314, 1053129044]
        ep = {
            "id32": 3915187141, "title": "RESOLUTE SHIELD", "status": 0, "race": 3,
            "bannerImageId32": media_ids[0],
            "phases": [{"id32": i, "introTitle": str(i), "introMediaId32": key,
                        "status": 2 if i < 3 else 0} for i, key in enumerate(media_ids, 1)],
        }
        with patch.object(fetch, "discover_companion_media_table") as discover, \
                patch.object(fetch.urllib.request, "urlopen") as download:
            campaign = fetch.build_active_campaign({}, {}, [ep])
        discover.assert_not_called()
        download.assert_not_called()
        expected = [f"./assets/campaign/banner_resolute_shield_{i}.webp" for i in (1, 2, 3)]
        self.assertEqual(campaign["banner_image_local"], expected[0])
        self.assertEqual([p["intro_image_local"] for p in campaign["phases"]], expected)
        self.assertEqual(campaign["current_phase_index"], 2)

    def test_download_campaign_banner_reuses_local_file(self):
        banner = fetch.campaign_banner_of(1156489171)
        rel = fetch.download_campaign_banner(banner)
        self.assertEqual(rel, "assets/campaign/banner_sereneg_containment.webp")

    def test_download_campaign_banner_tolerates_missing_local_file(self):
        banner = {"name": "definitely_not_present", "path": None, "url": None, "local": True}
        self.assertIsNone(fetch.download_campaign_banner(banner))

    def test_parse_companion_media_table(self):
        js = (
            "const Us=(e,t)=>({path:`/news/${e}.webp`,wh:[700,340],id:t});"
            "const Ws={spores3:Us(`spores3`,2778882223),victory7:Us(\"victory7\",3333333333)};"
        )
        table = fetch.parse_companion_media_table(js)
        self.assertEqual(table.get(2778882223), "spores3")
        self.assertEqual(table.get(3333333333), "victory7")
        # 不含 wh:[700,340] 的脚本不是媒体表，不能误匹配
        self.assertEqual(fetch.parse_companion_media_table("var x:foo(\"bar\",12345);"), {})

    def test_script_refs_resolve_entry_and_chunks(self):
        home = '<script>import("./_app/immutable/entry/start.CVXXHC0U.js")</script>'
        refs = fetch._script_refs("https://helldiverscompanion.com/", home)
        self.assertEqual(refs, [
            "https://helldiverscompanion.com/_app/immutable/entry/start.CVXXHC0U.js"])
        app = 'd.f=["../chunks/EIa9G2xB.js","../nodes/0.DGvMCl6b.js"]'
        refs = fetch._script_refs(
            "https://helldiverscompanion.com/_app/immutable/entry/app.zAxpUeC6.js", app)
        self.assertIn("https://helldiverscompanion.com/_app/immutable/chunks/EIa9G2xB.js", refs)
        self.assertIn("https://helldiverscompanion.com/_app/immutable/nodes/0.DGvMCl6b.js", refs)

    def test_dynamic_media_table_is_used_by_banner_lookup(self):
        old_table, old_loaded = fetch._MEDIA_TABLE, fetch._MEDIA_TABLE_LOADED
        try:
            fetch._MEDIA_TABLE_LOADED = True
            fetch._MEDIA_TABLE = {3987000001: "dynamic_test_art"}
            banner = fetch.campaign_banner_of(3987000001)
            self.assertEqual(banner["name"], "dynamic_test_art")
            self.assertEqual(banner["path"], "/news/dynamic_test_art.webp")
            self.assertEqual(banner["url"],
                             "https://helldiverscompanion.com/news/dynamic_test_art.webp")
        finally:
            fetch._MEDIA_TABLE, fetch._MEDIA_TABLE_LOADED = old_table, old_loaded

    def test_media_table_cache_roundtrip(self):
        old = (fetch.MEDIA_TABLE_CACHE, fetch._MEDIA_TABLE,
               fetch._MEDIA_TABLE_LOADED, fetch._MEDIA_TABLE_CHECKED)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                fetch.MEDIA_TABLE_CACHE = os.path.join(tmp, "companion_media_table.json")
                fetch._MEDIA_TABLE = None
                fetch._MEDIA_TABLE_LOADED = False
                fetch._MEDIA_TABLE_CHECKED = 0
                fetch.write_json_atomic(fetch.MEDIA_TABLE_CACHE, {
                    "checked_at": 1700000000,
                    "source": "test",
                    "count": 1,
                    "ids": {"3987000001": "dynamic_test_art"},
                })
                fetch._load_media_table()
                self.assertEqual(fetch._MEDIA_TABLE, {3987000001: "dynamic_test_art"})
                self.assertEqual(fetch._MEDIA_TABLE_CHECKED, 1700000000)
                self.assertEqual(fetch.campaign_banner_of(3987000001)["name"], "dynamic_test_art")
        finally:
            (fetch.MEDIA_TABLE_CACHE, fetch._MEDIA_TABLE,
             fetch._MEDIA_TABLE_LOADED, fetch._MEDIA_TABLE_CHECKED) = old

    def test_episode_list_normalizes_official_payload(self):
        self.assertEqual(fetch._episode_list({"episodes": [{"title": "A"}]})[0]["title"], "A")
        self.assertEqual(fetch._episode_list([{"title": "B"}])[0]["title"], "B")
        self.assertEqual(fetch._episode_list(None), [])

    def test_build_active_campaign_prefers_official_episodes(self):
        phase = {
            "id32": 20, "introTitle": "PHASE A", "introMessage": "brief",
            "outroTitle": "won", "outroMessage": "", "status": 0,
            "introMediaId32": 389427183, "rewards": [{"mixId": 1, "amount": 1}],
        }
        new_ep = {
            "id32": 2, "title": "NEW SHIELD", "description": "d",
            "introMessage": "i", "outroMessage": "o", "race": 3,
            "startWarTime": 200, "status": 0, "bannerImageId32": 389427183,
            "phases": [phase], "rewards": [{"mixId": 2, "amount": 1}],
        }
        old_ep = dict(new_ep, id32=1, title="OLD SHIELD", startWarTime=100, status=2)
        decoy = dict(new_ep, id32=3, title="DECOY", startWarTime=300, status=0)
        camp = fetch.build_active_campaign(
            {"episodes": [decoy]}, {}, [old_ep, new_ep])
        self.assertEqual(camp["title"], "NEW SHIELD")
        self.assertIn("官方 Episode API", camp["source"])
        self.assertEqual(camp["banner_image"],
                         "https://helldiverscompanion.com/news/tcsplus6.webp")


if __name__ == "__main__":
    unittest.main()
