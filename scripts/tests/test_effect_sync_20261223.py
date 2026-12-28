import json
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]
TABLES = ROOT / "HD2-Galatic_war-Map" / "tables"


class EffectSync20261223Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.names = json.loads(
            (TABLES / "effect_id_cn.json").read_text(encoding="utf-8")
        )
        cls.details = json.loads(
            (TABLES / "galactic_effects.json").read_text(encoding="utf-8")
        )
        cls.values_doc = json.loads(
            (TABLES / "effect_values.json").read_text(encoding="utf-8")
        )
        cls.values = cls.values_doc["effects"]
        cls.variables = json.loads(
            (TABLES / "hd2_variables.json").read_text(encoding="utf-8")
        )

    def test_catalog_counts_and_numeric_shapes(self):
        self.assertEqual(len(self.values), 322)
        self.assertEqual(self.values_doc["_meta"]["count"], 322)
        self.assertEqual(self.values_doc["_meta"]["live_count"], 322)
        self.assertEqual(
            self.values_doc["_meta"]["app_version"]["HD2"], "01.008.001"
        )
        self.assertEqual(
            self.values_doc["_meta"]["retained_historical_ids"], []
        )
        self.assertNotIn("1184", self.values)
        self.assertNotIn("1185", self.values)
        self.assertEqual(len(self.names), 257)
        self.assertEqual(len(self.details), 251)

        for effect_id, row in self.values.items():
            with self.subTest(effect_id=effect_id):
                self.assertEqual(set(row), {"t", "vt", "v"})
                self.assertIsInstance(row["t"], int)
                self.assertEqual(len(row["vt"]), 2)
                self.assertEqual(len(row["v"]), 2)
                self.assertTrue(all(isinstance(value, int) for value in row["vt"]))
                self.assertTrue(all(isinstance(value, int) for value in row["v"]))

    def test_values_and_name_corrections(self):
        expected_values = {
            "1129": {"t": 32, "vt": [4, 1], "v": [1520012896, 3]},
            "1426": {"t": 32, "vt": [4, 1], "v": [2381989410, 4]},
            "1427": {"t": 32, "vt": [4, 1], "v": [376245393, 0]},
            "1429": {"t": 72, "vt": [16, 2], "v": [3478611010, 3000]},
            "1437": {"t": 32, "vt": [4, 1], "v": [1427614189, 2]},
            "1438": {"t": 32, "vt": [4, 1], "v": [4252990341, 0]},
            "1439": {"t": 32, "vt": [4, 1], "v": [2257364273, 3]},
            "1440": {"t": 32, "vt": [4, 1], "v": [1402882285, 3]},
        }
        for effect_id, row in expected_values.items():
            self.assertEqual(self.values[effect_id], row)

        expected_names = {
            "1129": "武器试验",
            "1145": "武器试验",
            "1152": "武器试验",
            "1154": "武器试验",
            "1189": "“阴霾”云",
            "1207": "武器试验",
            "1214": "星球轰炸",
            "1231": "武器试验",
            "1237": "武器试验",
            "1289": "战略配备冷却时间调整",
            "1384": "战略配备冷却时间调整",
            "1385": "战略配备冷却时间调整",
            "1426": "武器试验",
            "1427": "武器试验",
            "1428": "武器试验",
            "1429": "敌方生成调整",
            "1437": "武器试验",
            "1438": "武器试验",
            "1439": "武器试验",
            "1440": "武器试验",
            "1441": "“秃鹫”重新武装冷却调整",
        }
        for effect_id, name in expected_names.items():
            self.assertEqual(self.names[effect_id], name)
        self.assertFalse(
            any(re.fullmatch(r"效果 #\d+", name) for name in self.names.values())
        )

    def test_details_use_published_chinese_and_only_available_english(self):
        resolved = {
            "1129": "轨道激光炮战略配备可供所有绝地潜兵使用。",
            "1178": "FX-12 防护罩生成中继器战略配备可供所有绝地潜兵使用。",
            "1189": "“阴霾”云作用强度：+85%。",
            "1210": "绝地喷射舱空间优化强化资源在全部任务中自动激活。",
            "1289": "轨道炮攻击战略配备的冷却时间缩短120秒。",
            "1384": "EXO-51“伐木者”外骨骼装甲战略配备的冷却时间缩短35%。",
            "1385": "EXO-55“突破”外骨骼装甲战略配备的冷却时间缩短35%。",
            "1423": "TD-110“风暴漩涡”战略配备可供所有绝地潜兵使用。",
            "1426": "飞鹰掠过战略配备可供所有绝地潜兵使用。",
            "1427": "轨道彩纸秀战略配备可供所有绝地潜兵使用。",
            "1428": "轨道炮攻击战略配备可供所有绝地潜兵使用。",
            "1429": "食腐虫生成调整：+2,900%。",
            "1437": "“飞鹰”凝固汽油弹空袭战略配备可供所有绝地潜兵使用。",
            "1438": "AX/FLAM-75“热狗”（AX/FLAM-75 HOT DOG）战略配备可供所有绝地潜兵使用。",
        }
        for effect_id, description in resolved.items():
            self.assertEqual(self.details[effect_id]["description_cn"], description)

        for effect_id in ("1395", "1400", "1401", "1402", "1403", "1404",
                          "1405", "1413", "1414", "1417", "1435", "1436"):
            self.assertNotIn("description", self.details[effect_id])

    def test_effect_updates_20261228(self):
        self.assertEqual(self.values["1441"], {"t": 36, "vt": [4, 1], "v": [4294006725, -90]})
        self.assertEqual(self.names["1272"], "增援预算调整")
        self.assertEqual(self.names["1333"], "711元素开采设施")
        self.assertIn("中继塔", self.details["1387"]["description_cn"])
        self.assertIn("联机效果待确认", self.details["1441"]["description_cn"])
        self.assertIn("90秒", self.details["1441"]["description_cn"])
        self.assertIn("轨道电磁冲击波攻击", self.details["1160"]["description_cn"])
        self.assertIn("掷弹兵防卫墙", self.names["1256"])
        expected = {
            "1331": ("唯一真旗", "ONE TRUE FLAG"),
            "1347": ("悬浮背包", "HOVER PACK"),
            "1348": ("缓和使者", "DE-ESCALATOR"),
            "1349": ("K-9", "K-9"),
            "1351": ("便携式地狱火炸弹", "PORTABLE HELLBOMB"),
            "1383": ("轨道加特林火力网", "ORBITAL GATLING BARRAGE"),
            "1388": ("唯一真旗", "ONE TRUE FLAG"),
            "1389": ("暗液体容器", "DARK FLUID VESSEL"),
            "1390": ("破门锤", "BREACHING HAMMER"),
            "1392": ("补给型快速侦察载具", "SUPPLY FRV"),
            "1393": ("炽灼型快速侦察载具", "INCINERATOR FRV"),
            "1397": ("腐息", "DOG BREATH"),
            "1398": ("瓦斯迫击哨戒炮", "GAS MORTAR SENTRY"),
            "1399": ("灭菌器", "STERILIZER"),
            "1416": ("防护罩生成包", "SHIELD GENERATOR PACK"),
            "1419": ("“飞鹰”毒气空袭", "EAGLE GAS AIRSTRIKE"),
            "1439": ("“秃鹫”迷你核打击", "BUZZARD MINI-NUKE STRIKE"),
            "1440": ("“秃鹫”凝固汽油弹火力网", "BUZZARD NAPALM BARRAGE"),
        }
        for key, (cn, en) in expected.items():
            with self.subTest(effect_id=key):
                self.assertEqual(self.names[key], "武器试验")
                self.assertEqual(self.details[key]["description_cn"], f"{cn}战略配备可供所有绝地潜兵使用。")
                self.assertEqual(self.details[key]["description"], f"The {en} stratagem is available to all Helldivers.")

    def test_variable_catalog_uses_corrected_grouping(self):
        categories = {category["key"]: category for category in self.variables["categories"]}
        cosmic = {
            effect_id: entry
            for entry in categories["cosmic_horror"]["entries"]
            for effect_id in entry.get("effect_ids", [])
        }
        expected = {
            1189: ("Gloom clouds", "“阴霾”云"),
            1313: ("MODERATE GLOOM BLANKET", "中度“阴霾”笼罩"),
            1315: ("HEAVY GLOOM SHROUD", "重度“阴霾”笼罩"),
            1318: ("GLOOM SOURCE", "“阴霾”源头"),
            1373: ("CLASS 1 EXOSTORM", "1级异界风暴"),
            1376: ("The Void", "寂域"),
        }
        for effect_id, (name, cn) in expected.items():
            self.assertEqual(cosmic[effect_id]["name"], name)
            self.assertEqual(cosmic[effect_id]["cn"], cn)
            self.assertEqual(
                cosmic[effect_id]["desc"], self.details[str(effect_id)]["description_cn"]
            )

        restrictions = {
            effect_id
            for entry in categories["combat_restriction"]["entries"]
            for effect_id in entry.get("effect_ids", [])
        }
        self.assertTrue({1313, 1315, 1318}.isdisjoint(restrictions))
        hellfire_keys = {
            entry["key"] for entry in categories["friendly_hellfire"]["entries"]
        }
        self.assertNotIn("SEAF Garrison", hellfire_keys)
        self.assertIn("SEAF Forces in Region", hellfire_keys)

        # DSS 面板的战术行动名称是面板专用标签，不应被通用行动变量名覆盖。
        tactical = {
            effect_id: entry
            for entry in categories["tactical_action"]["entries"]
            for effect_id in entry.get("effect_ids", [])
        }
        self.assertEqual(tactical[1214]["cn"], "💣 重型军械分发")
        self.assertEqual(tactical[1425]["cn"], "“飞鹰”风暴")

        all_ids = {
            effect_id
            for category in self.variables["categories"]
            for entry in category.get("entries", [])
            for effect_id in entry.get("effect_ids", [])
        }
        self.assertEqual(len(all_ids), 91)


if __name__ == "__main__":
    unittest.main()
