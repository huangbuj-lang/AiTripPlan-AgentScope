"""回归测试：本轮修的 4 个问题，改回去会立刻变红。

1. 城市长天数崩溃（KeyError 锚点自环）
2. 区域游门票按 variant 全量收（跳过节点也收钱）
3. 停留日 visit_minutes=0（整天当地游览却记 0 分钟）
4. 预算档位/降档逻辑两套 → 统一到 budget.py
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from services.workflow import budget as budget_mod
from services.workflow import brief as brief_mod
from services.workflow import issues as issues_mod, planner, region
from services.workflow.planner import build_skeleton, validate
from services.workflow.region import build_region
from services.workflow.region_data import ROUTES
from services.workflow.sample_data import SAMPLE


class TestRegressions(unittest.TestCase):
    def test_city_long_days_no_crash(self):
        """长天数城市游不再崩；出现空天必须带告警与校验条目（不静默交付）。"""
        for text, city in (("杭州9天2人预算5000", "杭州"),
                           ("成都10天2人预算8000", "成都"),
                           ("成都12天2人预算8000", "成都")):
            b = brief_mod.normalize_brief({"text": text})
            days, bg = build_skeleton(b, SAMPLE[city])          # 以前这里 KeyError
            self.assertEqual(len(days), b["days"])
            empty = [i for i, d in enumerate(days, 1) if not d]
            if empty:
                self.assertTrue(any("候选景点不足" in w for w in b["warnings"]))
                issues = validate(b, days, bg, None)
                for i in empty:
                    self.assertTrue(any(f"第{i}天空缺" in x
                                        for x in issues_mod.texts(issues)))

    def test_region_tickets_only_visited(self):
        """区域游门票只按实际到达节点收，跳过的节点不算钱。"""
        b = brief_mod.normalize_brief({"text": "川西4天2人预算8000"})
        variant = region._pick_variant(ROUTES[b["destination"]], b)
        itinerary = region._fit_days(variant, b, ROUTES[b["destination"]])
        visited = {x["from"]["name"] for x in itinerary} | {x["to"]["name"] for x in itinerary}
        expect = sum(s["ticket"] for s in variant["stops"] if s["name"] in visited) * b["people"]
        full = sum(s["ticket"] for s in variant["stops"]) * b["people"]
        days, bg, tr, issues, info = build_region(b)
        self.assertEqual(bg["tickets"], expect)
        self.assertLess(bg["tickets"], full)   # 4 天装不下全部节点，必须比全量少

    def test_stay_day_visit_minutes(self):
        """停留日按当地游览计时长（不再是 0）。"""
        b = brief_mod.normalize_brief({"text": "川西8天2人预算8000"})
        days, bg, tr, issues, info = build_region(b)
        stays = [r for r in tr["days"] if r["legs"][0]["source"] == "stay"]
        self.assertTrue(stays, "川西8天应出现停留日")
        for r in stays:
            self.assertEqual(r["visit_minutes"], region.STAY_VISIT_MINUTES)
            self.assertEqual(r["total_minutes_with_visit"], r["visit_minutes"])

    def test_budget_shared_single_source(self):
        """两引擎共用 budget.py（单价表同一对象），降档链路仍生效。"""
        self.assertIs(planner.RATES, budget_mod.RATES)
        self.assertIs(region.RATES, budget_mod.RATES)
        self.assertEqual(budget_mod.TIER_ORDER[0], "高端")
        b = brief_mod.normalize_brief({"text": "杭州9天2人预算5000"})
        days, bg = build_skeleton(b, SAMPLE["杭州"])
        self.assertEqual(bg["tier"], "穷游")
        self.assertTrue(bg["downgraded"])


if __name__ == "__main__":
    unittest.main()
