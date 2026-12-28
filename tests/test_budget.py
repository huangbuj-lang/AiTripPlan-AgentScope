"""rules.py 预算单测：超预算逐档下调、10% 预留、超支数。"""
import unittest

from app.features.plan.services import rules


class TestBudget(unittest.TestCase):
    def test_downgrade_when_over(self):
        """预算 500、标准档小计 3000 → 一直降到不超或穷游。"""
        brief = {"budget": 500, "budget_tier": "标准"}
        res = rules.solve_budget(brief, lambda t: (3000, {"x": 1}), lambda a, b: f"{a}->{b}")
        self.assertEqual(res["tier"], "穷游")
        self.assertEqual(len(res["downgraded"]), 2)   # 标准→平民→穷游 两次降档
        self.assertGreater(res["over"], 0)

    def test_no_downgrade_when_fits(self):
        """预算足够：不降档，total = 小计 × 1.1。"""
        brief = {"budget": 10000, "budget_tier": "标准"}
        res = rules.solve_budget(brief, lambda t: (1000, {}), lambda a, b: "")
        self.assertEqual(res["tier"], "标准")
        self.assertEqual(res["total"], 1100)
        self.assertEqual(res["over"], 0)

    def test_city_budget_components(self):
        """门票×人数 + 餐饮 + 住宿 三项分项存在且合计等于小计。"""
        brief = {"budget": 99999, "budget_tier": "标准", "people": 2, "days": 3}
        by_pid = {"p1": {"pid": "p1", "ticket": 50}}
        plan = {"days": [{"day": 1, "stops": [{"pid": "p1", "minutes": 120}]}]}
        res = rules.city_budget(brief, plan, by_pid)
        d = res["detail"]
        self.assertEqual(d["门票"], 100)
        self.assertEqual(d["餐饮"], 120 * 2 * 3)
        self.assertEqual(d["住宿"], 320 * 3)
        self.assertEqual(res["total"], round(sum(d.values()) * 1.1))

    def test_user_prices_override(self):
        """用户给的实际单价覆盖档位估算，并在 basis 里标口径。"""
        brief = {"budget": 99999, "budget_tier": "标准", "people": 2, "days": 3,
                 "room_price": 180, "meal_price": 60}
        by_pid = {"p1": {"pid": "p1", "ticket": 50}}
        plan = {"days": [{"day": 1, "stops": [{"pid": "p1", "minutes": 120}]}]}
        res = rules.city_budget(brief, plan, by_pid)
        self.assertEqual(res["detail"]["餐饮"], 60 * 2 * 3)
        self.assertEqual(res["detail"]["住宿"], 180 * 3)
        self.assertIn("按你给的 180 元/间/晚", res["basis"]["住宿"])
        self.assertIn("按你给的 60 元/人/天", res["basis"]["餐饮"])


if __name__ == "__main__":
    unittest.main()
