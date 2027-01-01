from contextlib import redirect_stdout
from datetime import datetime, timezone
import importlib.util
import io
import json
from tempfile import TemporaryDirectory
from unittest.mock import patch
from pathlib import Path
import sys
import unittest


spec = importlib.util.spec_from_file_location(
    "detect_api_changes",
    Path(__file__).resolve().parents[1] / "detect_api_changes.py",
)
changes = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = changes
spec.loader.exec_module(changes)


class ApiChangeDetectionTests(unittest.TestCase):
    def baseline(self):
        return {
            "effects": {
                "1429": {"id": 1429, "effectType": 72, "flags": 1, "values": [1]},
                "1430": {"id": 1430, "effectType": 40, "flags": 0, "values": [10]},
            },
            "planet_effects": {"43": [1429], "44": [1430]},
        }

    def test_detects_new_removed_and_changed_effect_definitions(self):
        current = {
            "1430": {"id": 1430, "effectType": 40, "flags": 1, "values": [10]},
            "1431": {"id": 1431, "effectType": 71, "flags": 0, "values": [20]},
        }
        result = changes.diff_snapshots(
            self.baseline(),
            current,
            {"43": [1429], "44": [1430]},
        )
        self.assertEqual(result.new_effects, ["1431"])
        self.assertEqual(result.removed_effects, ["1429"])
        self.assertEqual(result.removed_effect_defs["1429"]["effectType"], 72)
        self.assertEqual([row[0] for row in result.changed_effects], ["1430"])

    def test_detects_planet_effect_additions_and_removals_as_sets(self):
        current = {
            "1429": {"id": 1429, "effectType": 72, "flags": 1, "values": [1]},
            "1430": {"id": 1430, "effectType": 40, "flags": 0, "values": [10]},
        }
        result = changes.diff_snapshots(
            self.baseline(),
            current,
            {"43": [1429, 1431], "44": []},
        )
        self.assertEqual(result.planet_effects_added, {"43": [1431]})
        self.assertEqual(result.planet_effects_removed, {"44": [1430]})

    def test_normalizes_duplicate_free_effect_list(self):
        payload = [
            {"id": 1430, "effectType": 40, "values": [1]},
            {"id": "1431", "effectType": 71, "values": [2]},
        ]
        result = changes.normalize_effects(payload)
        self.assertEqual(sorted(result), ["1430", "1431"])

    def test_normalizes_planet_effects_and_names(self):
        result, names = changes.normalize_planet_effects(
            {
                "planets": [
                    {"index": 43, "name": "NIVEL 43", "activeEffects": [1431, 1430, 1431]},
                    {"index": 44, "name": "OTHER", "activeEffects": []},
                ]
            }
        )
        self.assertEqual(result, {"43": [1430, 1431], "44": []})
        self.assertEqual(names["43"], "NIVEL 43")

    def test_report_uses_fallback_effect_type_labels(self):
        effect = {"id": 1430, "effectType": 40}
        result = changes.ChangeSet(new_effects=["1430"])
        report = changes.render_report(
            result,
            {"1430": effect},
            {},
            {},
            "2026-10-28T00:00:00Z",
            [],
        )
        self.assertIn("新增的银河效果", report)
        self.assertIn("类型 40（参战部队投入）", report)

    def test_report_combines_latest_short_name_with_chinese_detail(self):
        report = changes.render_report(
            changes.ChangeSet(new_effects=["1426", "1439"]),
            {
                "1426": {"id": 1426, "effectType": 32},
                "1439": {"id": 1439, "effectType": 32},
            },
            {},
            {
                "1426": {
                    "name": "WEAPONS EXPERIMENTATION",
                    "description_cn": "飞鹰掠过战略配备可供所有绝地潜兵使用。",
                },
                # 模拟旧版对照表仅有短名的情况。
            },
            "2026-12-25T03:00:00Z",
            [],
            effect_cn={"1426": "武器试验", "1439": "武器试验"},
        )
        self.assertIn(
            "- `1426` — 武器试验：飞鹰掠过战略配备可供所有绝地潜兵使用。",
            report,
        )
        self.assertIn("- `1439` — 武器试验 · 类型 32", report)
        self.assertNotIn("1439` — 武器试验：", report)
        self.assertIn("- 本地 EffectID 对照表：短名 2 条 · 详情 1 条", report)

    def test_report_prints_beijing_time_below_utc(self):
        report = changes.render_report(
            changes.ChangeSet(), {}, {}, {}, "2026-10-28T16:30:05Z", []
        )
        lines = report.splitlines()
        utc_index = lines.index("- 检测时间（UTC）：2026-10-28T16:30:05Z")
        self.assertEqual(
            lines[utc_index + 1],
            "- 检测时间（UTC+8，北京时间）：2026-10-29 00:30:05",
        )

    def test_beijing_time_handles_bad_input(self):
        self.assertEqual(changes.beijing_time("not-a-timestamp"), "未知")
        self.assertEqual(changes.beijing_time(""), "未知")

    def test_normalizes_global_events_and_remaining_time(self):
        rows, max_id, war_time = changes.normalize_global_events(
            {
                "warStatus": {
                    "time": 1000,
                    "globalEvents": [
                        {
                            "eventId": 7,
                            "title": "INTERROGATION",
                            "message": "<i=1>Archive</i> recovered",
                            "expireTime": 1900,
                            "effectIds": [1430, 1430],
                            "planetIndices": [199],
                        }
                    ],
                }
            }
        )
        self.assertEqual(max_id, 7)
        self.assertEqual(war_time, 1000)
        self.assertEqual(rows[0]["title"], "INTERROGATION")
        self.assertEqual(rows[0]["message"], "Archive recovered")
        self.assertEqual(rows[0]["effect_ids"], [1430])
        self.assertEqual(rows[0]["remaining_seconds"], 900)

    def test_global_event_filter_skips_mo_and_detached_combatant_event(self):
        rows, _max_id, _war_time = changes.normalize_global_events(
            {
                "warStatus": {
                    "time": 1000,
                    "globalEvents": [
                        {
                            "eventId": 10,
                            "title": "BRIEFING",
                            "assignmentId32": 123,
                        },
                        {
                            "eventId": 11,
                            "effectIds": [1430],
                            "planetIndices": [],
                        },
                        {
                            "eventId": 12,
                            "title": "COMPANY MOVES",
                            "effectIds": [1431],
                            "planetIndices": [43],
                        },
                    ],
                }
            }
        )
        effects = {
            "1430": {"id": 1430, "effectType": 40},
            "1431": {"id": 1431, "effectType": 71},
        }
        selected = changes.eligible_global_events(rows, effects, 0)
        self.assertEqual([row["event_id"] for row in selected], [12])

    def test_report_renders_global_event_effects_and_planets(self):
        result = changes.ChangeSet(
            new_global_events=[
                {
                    "event_id": 1501099,
                    "title": "COMPANY MOVES",
                    "message": "Forces have moved.",
                    "flag": 0,
                    "effect_ids": [1431],
                    "planet_indices": [43],
                    "remaining_seconds": 3600,
                }
            ],
            global_events_initial=True,
        )
        report = changes.render_report(
            result,
            {"1431": {"id": 1431, "effectType": 71}},
            {"43": "NIVEL 43"},
            {},
            "2026-10-31T00:00:00Z",
            [],
            effect_cn={"1431": "星图标记"},
            planet_cn={"NIVEL 43": "尼维尔 43"},
        )
        self.assertIn("首次启用全局事件侦测", report)
        self.assertIn("`1431` — 星图标记", report)
        self.assertIn("尼维尔 43", report)

    def test_numeric_encodings_and_aliases_do_not_trigger_changes(self):
        old = {"galacticEffectId": "01219", "values": ["-2500", 0],
               "effectType": "77", "valueTypes": ["1", "0"]}
        new = {"id": 1219, "values": [-2500, 0], "effectType": 77, "valueTypes": [1, 0]}
        current = changes.normalize_effects([old, new])
        baseline = {"effects": {"1219": old}, "planet_effects": {"1": ["1219"]}}
        self.assertEqual(current, {"1219": new})
        self.assertFalse(changes.diff_snapshots(baseline, current, {"1": [1219]}).has_changes)
        with self.assertRaises(ValueError):
            changes.normalize_effects([old, dict(new, values=[0, -2500])])
        for field in ({"flags": 1}, {"valueTypes": [0, 1]}, {"effectType": 71}):
            changed = changes.normalize_effects([dict(new, **field)])
            self.assertEqual(changes.diff_snapshots(baseline, changed, {}).count, 1)

    def test_dynamic_display_and_unmapped_ids(self):
        for kind, detail, values, expected in [
            (77, "旧值 -1.00%", [-12500, 0], "-1.25%/小时"),
            (77, "", [1, 0], "+0.0001%/小时"),
            (63, "增加#V_ONE个", [3, 0], "增加3个"),
            (21, "缩短#V_TWO秒", [0, -55], "缩短55秒"),
            (56, "减少#AMOUNT%", [-1, -15], "减少15%"),
            (25, "减少[动态值]%", [0, 0], "减少[动态值]%"),
            (36, "冷却减少#V_TWO秒。", [4294006725, -45], "冷却减少45秒。"),
            (72, "食腐虫生成调整：+2,900%。", [3478611010, 200], "食腐虫生成调整：+100%。"),
            (32, "#V_ONE战略配备", [2257364273, 3], "[动态值]战略配备"),
            (998, "—", [], "类型 998（未识别类型）"),
        ]:
            with self.subTest(kind=kind):
                label = changes.effect_label("9", {"effectType": kind, "values": values},
                                             {"9": {"description_cn": detail}})
                self.assertIn(expected, label)
                self.assertNotIn("2257364273", label)
                self.assertNotIn("旧值", label)
        self.assertEqual(changes.effect_label("99999", None, {}), "未知银河效果")
        self.assertIn("效果 #1（待补充）", changes.effect_label(
            "1", {"effectType": 43}, {"1": {"_reference": {"t": 43}}}))
        for key in ("1184", "1185"):
            self.assertIn("历史条目（API 无类型）", changes.effect_label(key, None, {}))
        item = {"description_cn": "旧配备", "_reference": {"t": 32, "v": [111, 0]}}
        self.assertNotIn("旧配备", changes.effect_label(
            "9", {"effectType": 32, "values": [222, 0]}, {"9": item}))

    def test_shared_catalogue_drives_status_types_and_templates(self):
        info = {"type_names_cn": {"77": "星球恢复与抵抗度调整", "—": "历史条目"},
                "historical_ids": [1184, 1185], "status_by_id": {"1220": "待补充", "1184": "仅英文"}}
        table = {"_meta": info, "effects": {"1220": {"t": 77, "v": [20000, 0]}}}
        details = {"1313": {"description_cn": "旧值30秒", "template_cn": "延长#V_TWO秒，另加20%。"},
                   "1366": {"template_cn": "减少#V_ONE%"}}
        with patch.object(changes, "_load_json", side_effect=[details, table]):
            meta = changes._load_effect_meta()
        self.assertEqual(len(meta), 3)
        for count, expected in [(20000, "+2.00"), (-12500, "-1.25"), (0, "+0.00")]:
            label = changes.effect_label("1220", {"effectType": 77, "values": [count, 0]}, meta)
            self.assertIn(expected + "%/小时", label)
            self.assertIn("待补充", label)
            self.assertIn("星球恢复与抵抗度调整", label)
        self.assertIn("仅英文） · 历史条目", changes.effect_label("1184", None, meta))
        self.assertIn("延长42秒，另加20%", changes.effect_label(
            "1313", {"effectType": 21, "values": [0, 42]}, meta))
        self.assertIn("减少15%", changes.effect_label(
            "1366", {"effectType": 56, "values": [-15, 0]}, meta))
        self.assertNotIn("123456", changes.effect_label(
            "1366", {"effectType": 56, "values": [123456, 0], "valueTypes": [4, 0]}, meta))

    def test_gloom_report_resolves_companion_event_and_changed_definition(self):
        meta = {"1313": {"template_cn": "撤离时间延长#V_TWO秒，“飞鹰”重新装弹时间延长20%。"}}
        parent = {"id": 1313, "effectType": 21, "valueTypes": [3, 1], "values": [0, 42]}
        linked = {"id": 1314, "effectType": 23, "valueTypes": [2, 0], "values": [37, 0]}
        events, _, _ = changes.normalize_global_events(
            {"warStatus": {"globalEvents": [{"eventId": 11, "effectIds": [1313]}]}})
        result = changes.ChangeSet(changed_effects=[("1313", dict(parent, values=[0, 30]), parent)],
                                   new_global_events=events)
        report = changes.render_report(result, {"1313": parent, "1314": linked}, {}, meta, "", [])
        self.assertEqual(report.count("撤离时间延长42秒，“飞鹰”重新装弹时间延长37%"), 2)
        self.assertNotIn("延长20%", report)
        self.assertEqual(result.count, 2)

    def test_gloom_missing_or_incompatible_links_do_not_use_sample_or_parent_value(self):
        meta = {"1313": {"template_cn": "撤离时间延长#V_TWO秒，重新装弹时间延长20%。"},
                "1314": {"_reference": {"t": 23, "vt": [2, 0], "v": [20, 0]}}}
        parent = {"id": 1313, "effectType": 21, "values": [0, 42]}
        linked = {"id": 1314, "effectType": 23, "valueTypes": [2, 0], "values": [37, 0]}
        for row in (None, dict(linked, values=[0, 0]), dict(linked, values=[-37, 0]),
                    dict(linked, valueTypes=[4, 0]), dict(linked, effectType=32),
                    dict(linked, values=[True, 0]), dict(linked, id=1316)):
            with self.subTest(row=row):
                effects = {"1313": parent}
                if row:
                    effects["1314"] = row
                report = changes.render_report(changes.ChangeSet(new_effects=["1313"]),
                                               effects, {}, meta, "", [])
                self.assertIn("撤离时间延长42秒，重新装弹时间延长[动态值]%", report)
                self.assertNotIn("延长20%", report)

    def test_gloom_other_links_and_removed_snapshot(self):
        detail = "重新装弹时间延长30%，弹药数量减少50%。"
        for key, rearm, ammo in (("1315", "1316", "1317"), ("1318", "1320", "1319")):
            old = {key: {"effectType": 21 if key == "1315" else 69},
                   rearm: {"effectType": 23, "valueTypes": [2, 0], "values": [41, 0]},
                   ammo: {"effectType": 56, "valueTypes": [2, 1], "values": [-62, 0]}}
            new = {rearm: dict(old[rearm], values=[35, 0]), ammo: old[ammo]}
            result = changes.diff_snapshots({"effects": old}, new, {})
            report = changes.render_report(result, new, {}, {key: {"description_cn": detail}}, "", [])
            self.assertIn("重新装弹时间延长41%，弹药数量减少62%", report)

    def test_main_catalogue_refresh_then_real_change_and_duplicate_replay(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            baseline, data, latest, output = [root / n for n in ("base", "data", "latest", "out")]
            original = {"effects": {"1439": {"id": 1439, "effectType": 32, "values": [2257364273, 3]}},
                        "planet_effects": {"1": [1439]}, "global_event_id": 9}
            baseline.write_text(json.dumps(original))
            data.write_text(json.dumps({"fetchedAt": datetime.now(timezone.utc).isoformat(),
                                        "planets": [{"index": 1, "activeEffects": ["1439", 1439]}]}))
            official = list(original["effects"].values())
            events = [{"eventId": 9, "effectIds": [1439]}]
            companion = {"warStatus": {"globalEvents": events}}
            meta = {"1439": {"description_cn": "“秃鹫”迷你核打击战略配备可供所有绝地潜兵使用。"}}
            argv = ["monitor", "--baseline", str(baseline), "--data", str(data),
                    "--latest-report", str(latest), "--github-output", str(output)]

            def run():
                output.write_text("")
                with patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()), \
                     patch.object(changes, "_load_effect_cn", return_value={"1439": "武器试验"}), \
                     patch.object(changes, "_load_effect_meta", return_value=meta), \
                     patch.object(changes, "fetch_json", side_effect=[official, companion]):
                    self.assertEqual(changes.main(), 0)
                return output.read_text()

            self.assertIn("publish_issue=false", run())
            self.assertFalse(latest.exists())
            self.assertEqual(baseline.read_text(), json.dumps(original))
            official[0]["values"][1] = 4
            events.extend([{"eventId": 10, "effectIds": [1439, "1439", 1184, 99999]}] * 2)
            self.assertIn("change_count=2", run())
            report = latest.read_text(encoding="utf8")
            self.assertEqual(report.count("“秃鹫”迷你核打击"), 2)
            self.assertIn("历史条目", report)
            self.assertIn("未知银河效果", report)
            self.assertNotIn("秃鹫", baseline.read_text(encoding="utf8"))
            self.assertIn("append_comment=false", run())

    def test_invalid_empty_effect_payload_is_rejected(self):
        with self.assertRaises(ValueError):
            changes.normalize_effects([])

    def test_publication_mode_refreshes_body_without_comment_noise(self):
        clean = changes.ChangeSet()
        dirty = changes.ChangeSet(new_effects=["1439"])
        self.assertEqual(
            changes.publication_mode(clean, "ok"),
            {"publish_issue": False, "append_comment": False},
        )
        self.assertEqual(
            changes.publication_mode(dirty, "ok"),
            {"publish_issue": True, "append_comment": True},
        )
        self.assertEqual(
            changes.publication_mode(clean, "ok", force=True),
            {"publish_issue": True, "append_comment": False},
        )
        self.assertEqual(
            changes.publication_mode(dirty, "degraded", force=True),
            {"publish_issue": False, "append_comment": False},
        )

    def test_workflow_honours_publication_outputs(self):
        workflow = (
            Path(__file__).resolve().parents[2]
            / ".github"
            / "workflows"
            / "fetch-data.yml"
        ).read_text(encoding="utf-8")
        self.assertIn(
            "if: steps.api-changes.outputs.publish_issue == 'true'", workflow
        )
        self.assertIn(
            'APPEND_COMMENT: ${{ steps.api-changes.outputs.append_comment }}',
            workflow,
        )
        self.assertIn('if [ "$APPEND_COMMENT" = "true" ]; then', workflow)
        self.assertIn("gh issue edit", workflow)
        self.assertIn("gh issue comment", workflow)


if __name__ == "__main__":
    unittest.main()
