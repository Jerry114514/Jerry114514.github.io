import importlib.util
import json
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

    def test_parse_wiki_campaign_section_extracts_banner_and_phase_images(self):
        wikitext = """
== Previous ==
{{Campaign|name=Old|banner_image=Old.png}}
=== Incandescent Wrath ===
{{Campaign
| name = Incandescent Wrath
| description = d
| banner_image = Galactic War Campaigns Header Incandescent Wrath.png
| 1_mo = {{Campaign MO
 | name = Scheduled Vengeance
 | image = Galactic War Campaigns Header Incandescent Wrath.png
}}
}}
== Trivia ==
{{Gallery|image=Wrong.png}}
"""
        files = fetch.parse_wiki_campaign_images(
            wikitext, "INCANDESCENT WRATH", ["SCHEDULED VENGEANCE"])
        self.assertEqual(files["banner"], "Galactic War Campaigns Header Incandescent Wrath.png")
        self.assertEqual(files["phases"]["SCHEDULED VENGEANCE"],
                         "Galactic War Campaigns Header Incandescent Wrath.png")
        self.assertEqual(fetch.parse_wiki_campaign_images(wikitext, "ABSENT", []), {})

    def test_wiki_api_resolves_missing_episode_media_and_mime(self):
        ep = {
            "id32": 9, "title": "INCANDESCENT WRATH", "bannerImageId32": 2987361113,
            "phases": [{"introTitle": "SCHEDULED VENGEANCE", "introMediaId32": 2987361113}],
        }
        pages = [
            {"parse": {"wikitext": """
=== Incandescent Wrath ===
{{Campaign
| banner_image = Galactic War Campaigns Header Incandescent Wrath.png
| 1_mo = {{Campaign MO
 | name = Scheduled Vengeance
 | image = Galactic War Campaigns Header Incandescent Wrath.png
}}
}}
"""}},
            {"query": {"pages": [{
                "title": "File:Galactic War Campaigns Header Incandescent Wrath.png",
                "imageinfo": [{"url": "https://helldivers.wiki.gg/images/Incandescent.png",
                               "mime": "image/png", "width": 752, "height": 348}],
            }]}},
        ]
        with patch.object(fetch, "_wiki_api", side_effect=pages) as api:
            art = fetch.resolve_wiki_campaign_images(ep, [2987361113])
        banner = art[2987361113]
        self.assertEqual(banner["url"], "https://helldivers.wiki.gg/images/Incandescent.png")
        self.assertEqual((banner["ext"], banner["media_id"], banner["remember_local"]),
                         ("png", 2987361113, True))
        self.assertTrue(banner["name"].startswith("wiki_galactic_war_campaigns_header_incandescent_"))
        self.assertEqual(api.call_count, 2)

    def test_active_campaign_uses_wiki_fallback_when_companion_lacks_new_id(self):
        ep = {
            "id32": 9, "title": "NEW CAMPAIGN", "status": 0, "race": 1,
            "bannerImageId32": 3987000001, "rewards": [],
            "phases": [{"id32": 10, "introTitle": "NEW PHASE", "introMessage": "b",
                        "status": 0, "introMediaId32": 3987000001, "rewards": []}],
        }
        wiki = {3987000001: {
            "name": "wiki_new_campaign_123456", "path": None,
            "url": "https://helldivers.wiki.gg/images/New.png", "ext": "png",
            "media_id": 3987000001, "local": False, "remember_local": True,
            "source": "helldivers.wiki.gg MediaWiki API",
        }}
        with patch.object(fetch, "_ensure_media_table_for"), \
                patch.object(fetch, "resolve_wiki_campaign_images", return_value=wiki), \
                patch.object(fetch, "download_campaign_banner",
                             return_value="assets/campaign/banner_wiki_new_campaign_123456.png"):
            camp = fetch.build_active_campaign({}, {}, [ep])
        self.assertEqual(camp["banner_image_local"],
                         "./assets/campaign/banner_wiki_new_campaign_123456.png")
        self.assertEqual(camp["phases"][0]["intro_image_local"], camp["banner_image_local"])
        self.assertIn("wiki.gg 媒体 API 兜底", camp["source"])

    def test_wiki_download_preserves_png_and_remembers_local_mapping(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *_args): pass
            def read(self): return b"\x89PNG\r\n\x1a\n" + b"x" * 2048

        old_dir, old_manifest = fetch.CAMPAIGN_ASSET_DIR, fetch.LOCAL_CAMPAIGN_MANIFEST
        media_id = 3987000099
        try:
            with tempfile.TemporaryDirectory() as tmp:
                fetch.CAMPAIGN_ASSET_DIR = tmp
                fetch.LOCAL_CAMPAIGN_MANIFEST = os.path.join(tmp, "local.json")
                banner = {
                    "name": "wiki_test_art_abcdef", "url": "https://example.invalid/art.png",
                    "ext": "png", "media_id": media_id, "remember_local": True,
                }
                with patch.object(fetch.urllib.request, "urlopen", return_value=Response()):
                    rel = fetch.download_campaign_banner(banner, retries=1, delay=0)
                self.assertEqual(rel, "assets/campaign/banner_wiki_test_art_abcdef.png")
                with open(os.path.join(tmp, "banner_wiki_test_art_abcdef.png"), "rb") as stream:
                    self.assertEqual(fetch._image_kind(stream.read(16)), "png")
                with open(fetch.LOCAL_CAMPAIGN_MANIFEST, encoding="utf-8") as stream:
                    manifest = json.load(stream)
                self.assertEqual(manifest[str(media_id)],
                                 {"name": "wiki_test_art_abcdef", "ext": "png"})
                self.assertEqual(fetch.LOCAL_CAMPAIGN_EXTS[media_id], "png")
                self.assertEqual(fetch.campaign_banner_of(media_id)["ext"], "png")
        finally:
            fetch.CAMPAIGN_ASSET_DIR, fetch.LOCAL_CAMPAIGN_MANIFEST = old_dir, old_manifest
            fetch.LOCAL_CAMPAIGN_BANNERS.pop(media_id, None)
            fetch.LOCAL_CAMPAIGN_EXTS.pop(media_id, None)


if __name__ == "__main__":
    unittest.main()
