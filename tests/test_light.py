import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from shared import config
from services.workflow import issues as issues_mod, llm, planner, recall
from services.workflow import brief as brief_mod
from services.workflow.models import ClarificationNeeded
from services.workflow.sample_data import SAMPLE

class TestLight(unittest.TestCase):
    def test_parse_cold_avoid(self):
        b = brief_mod.parse_text("成都4天2人预算6000，想去冷门自然风景好的地方，不要商业街")
        self.assertEqual(b["destination"], "成都")
        self.assertEqual(b["popularity_pref"], "cold")
        self.assertIn("购物", b["avoid"])
        self.assertIn("自然", b["interests"])

    def test_brief_intercept(self):
        with self.assertRaises(ValueError):
            brief_mod.normalize_brief({"text": "帮我规划4天旅行预算6000"})

    def test_cold_skeleton_avoids_commercial(self):
        brief = brief_mod.normalize_brief({"text": "成都4天2人预算6000，想去冷门自然风景好的地方，不要商业街", "pace": "slow"})
        days, budget = planner.build_skeleton(brief, SAMPLE["成都"])
        names = [p["name"] for d in days for p in d]
        for bad in ["宽窄巷子", "锦里", "太古里"]:
            self.assertNotIn(bad, names)
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(all(len(d) <= 2 for d in days))

    def test_validate_empty_shell(self):
        issues = planner.validate({"destination": "成都", "pace": "slow"}, [[], []], {"over": 0})
        self.assertTrue(issues_mod.has_fatal(issues))
        self.assertTrue(any("空壳" in t for t in issues_mod.texts(issues)))

    def test_budget_over_honest(self):
        brief = brief_mod.normalize_brief({"destination": "成都", "days": 4, "people": 2, "budget": 500})
        days, budget = planner.build_skeleton(brief, SAMPLE["成都"])
        self.assertGreater(budget["over"], 0)

    def test_template_degrade(self):
        brief = brief_mod.normalize_brief({"destination": "杭州", "days": 3, "people": 2, "budget": 4000})
        days, budget = planner.build_skeleton(brief, SAMPLE["杭州"])
        text, src = llm.express(brief, days, budget)
        self.assertIn("杭州", text)
        self.assertIn("交通：", text)
        self.assertIn("分钟", text)

    def _chengdu_cold(self):
        brief = brief_mod.normalize_brief(
            {"text": "成都4天2人预算6000，想去冷门自然风景好的地方，不要商业街", "pace": "slow"})
        days, budget = planner.build_skeleton(brief, SAMPLE["成都"])
        return brief, days, budget, planner.compute_transport(days, brief, use_amap=False)

    def test_transport_counted_in_daily_total(self):
        brief, days, budget, tr = self._chengdu_cold()
        self.assertEqual(tr["source"], "estimate")
        self.assertEqual(tr["anchor"]["source"], "estimate")
        self.assertIn("非具体酒店", tr["anchor"]["method"])
        for day, row in zip(days, tr["days"]):
            self.assertEqual(len(row["legs"]), len(day) + 1)  # 锚点往返+相邻段
            self.assertEqual(row["legs"][0]["from_name"], "住宿锚点（估算）")
            self.assertEqual(row["legs"][-1]["to_name"], "住宿锚点（估算）")
            self.assertGreater(row["total_minutes"], 0)
            self.assertTrue(all(l["minutes"] > 0 and l["source"] == "estimate"
                                for l in row["legs"]))
            self.assertEqual(row["total_minutes_with_visit"],
                             row["visit_minutes"] + row["total_minutes"])
            # 游览+交通≤pace上限（本场景无大景点独占例外）
            self.assertLessEqual(row["total_minutes_with_visit"], row["pace_limit_minutes"])
        self.assertEqual(tr["total_minutes"], sum(r["total_minutes"] for r in tr["days"]))

    def test_cross_day_fields(self):
        brief, days, budget, tr = self._chengdu_cold()
        self.assertEqual(len(tr["cross_day"]), len(days) - 1)
        for c in tr["cross_day"]:
            for k in ["after_day", "from_name", "to_name", "night_return",
                      "morning_departure", "direct_distance_km", "direct_straight_km",
                      "direct_minutes", "warning"]:
                self.assertIn(k, c)
            self.assertGreater(c["night_return"]["minutes"], 0)
            self.assertGreater(c["morning_departure"]["minutes"], 0)
            self.assertGreater(c["direct_straight_km"], 0)

    def test_transport_warning_and_exemption(self):
        def poi(name, lng, lat, area="市中心", hours=2):
            return dict(name=name, tags=["自然"], popularity=5, rating=4.5, ticket=0,
                        hours=hours, intensity=1, lng=lng, lat=lat, area=area, source="sample")
        brief = {"destination": "成都", "pace": "normal"}
        # 两站相距约30km且非远郊 → 交通告警进 issues
        far_days = [[poi("甲", 104.0, 30.6), poi("乙", 104.3, 30.6)], [poi("丙", 104.0, 30.61)]]
        tr = planner.compute_transport(far_days, brief, use_amap=False)
        self.assertTrue(any(l["warning"] for r in tr["days"] for l in r["legs"]))
        issues = planner.validate(brief, far_days, {"over": 0}, tr)
        self.assertTrue(any("交通过长" in i or "跨天距离过大" in i
                            for i in issues_mod.texts(issues)))
        # 远郊大景点同等距离 → 豁免告警（但时长仍计入）
        big_days = [[poi("远郊大景点", 104.3, 30.6, area="远郊", hours=5)],
                    [poi("丙", 104.0, 30.61), poi("丁", 104.01, 30.6)]]
        tr2 = planner.compute_transport(big_days, brief, use_amap=False)
        self.assertFalse(any(l["warning"] for r in tr2["days"] for l in r["legs"]))
        self.assertTrue(any(l["exempt"] for r in tr2["days"] for l in r["legs"]))
        self.assertGreater(tr2["days"][0]["total_minutes"], 0)

    def test_amap_route_cached_and_fallback(self):
        brief, days, budget, _ = self._chengdu_cold()
        old_key, old_route = config.AMAP_KEY, planner._amap_route
        calls = []
        try:
            config.AMAP_KEY = "test-only-not-real"
            planner._ROUTE_CACHE.clear()
            planner._amap_route = lambda a, b: (calls.append(1), (5.0, 20))[1]
            tr = planner.compute_transport(days, brief, use_amap=True)
            n_calls = len(calls)
            self.assertEqual(tr["source"], "amap")
            self.assertTrue(all(l["minutes"] == 20 for r in tr["days"] for l in r["legs"]))
            planner.compute_transport(days, brief, use_amap=True)  # 第二次全走缓存
            self.assertEqual(len(calls), n_calls)
            # 高德失败 → 降级估算，不抛错
            planner._ROUTE_CACHE.clear()
            def boom(a, b):
                raise RuntimeError("down")
            planner._amap_route = boom
            tr2 = planner.compute_transport(days, brief, use_amap=True)
            self.assertEqual(tr2["source"], "estimate")
            self.assertGreater(tr2["total_minutes"], 0)
        finally:
            config.AMAP_KEY, planner._amap_route = old_key, old_route
            planner._ROUTE_CACHE.clear()

if __name__ == "__main__":
    unittest.main()

class TestBriefRegression(unittest.TestCase):
    def test_text_only_empty_form_fields(self):
        b = brief_mod.normalize_brief({"text": "成都4天2人预算6000，想去冷门自然风景好的地方，不要商业街",
            "destination": "", "days": None, "people": None, "budget": None,
            "pace": None, "popularity_pref": None})
        self.assertEqual((b["destination"], b["days"], b["people"], b["budget"]), ("成都", 4, 2, 6000))

    def test_whitespace_form_does_not_override(self):
        b = brief_mod.normalize_brief({"text": "成都4天2人预算6000", "destination": "  ",
                                 "days": 0, "people": 0, "budget": 0, "pace": " "})
        self.assertEqual((b["destination"], b["days"], b["budget"]), ("成都", 4, 6000))

    def test_other_city_recognized(self):
        # 重庆已入示例种子城市；未入种子城市应明确报示例模式限制
        b = brief_mod.normalize_brief({"text": "去重庆玩3天", "destination": ""})
        self.assertEqual(b["destination"], "重庆")
        with self.assertRaisesRegex(ValueError, "已识别目的地「上海」"):
            brief_mod.normalize_brief({"text": "去上海玩3天", "destination": ""})
