"""范围功能单测：地理距离/打分/关键词/需求里的“周边几个省”识别（不连外网）。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.features.scope import models
from app.features.scope.services import geo, rank


class TestScope(unittest.TestCase):
    """周边范围打分。"""

    def test_distance(self):
        """成都→重庆直线约 270 公里（容差 20）。"""
        d = geo.distance_km((104.07, 30.67), (106.55, 29.56))
        self.assertTrue(250 < d < 300, d)

    def test_keywords(self):
        """兴趣 + 点名关键词 → 去重，最多 3 个检索词。"""
        kws = rank._keywords(["自然", "夜景"], ["打铁花"])
        self.assertEqual(kws, ["风景名胜", "夜景", "打铁花"])
        self.assertEqual(len(rank._keywords(["自然", "人文", "夜景"], ["a", "b", "c", "d"])), 3)

    def test_score_city(self):
        """近、气候好、内容多、海拔低 → 分高；高原、多雨 → 分低。"""
        c = {"km": 200}
        good = {"temp": 18, "precip": 0.5, "sunshine": 6}
        bad = {"temp": -5, "precip": 8, "sunshine": 1}
        s1, p1 = rank.score_city(c, good, 500, {"自然": 20}, 20)
        s2, p2 = rank.score_city(c, bad, 3800, {"自然": 2}, 20)
        self.assertGreater(s1, s2)
        self.assertGreater(p1["climate"], p2["climate"])
        self.assertEqual(p1["altitude"], 100.0)
        self.assertEqual(p2["altitude"], 0.0)

    def test_brief_scope_parse(self):
        """「成都玩完去周边几个省」→ scope=multi_city + 关键词可识别。"""
        from app.features.plan.services.nodes.brief import _rule_parse
        d = _rule_parse("在成都玩几天然后去周边几个省玩，当季哪里好玩去哪，要自然风景，最好有打铁花，10天，四个人每人1000")
        self.assertEqual(d.get("scope"), "multi_city")
        self.assertEqual(d.get("destination"), "成都")
        self.assertIn("打铁花", d.get("keywords") or [])

    def test_expand_mocked(self):
        """expand：周边 6 城 → 打分 → 推荐 2 个不同省；其余进 others。"""
        orig_anchor, orig_near, orig_cli, orig_alt, orig_hit, orig_rain = (
            geo.anchor, geo.nearby_cities, rank.climate.climate_stats, rank.climate.altitude,
            rank.poi.keyword_hits, rank.climate.forecast_rain)
        geo.anchor = lambda name: {"city": "成都", "province": "四川", "adcode": "510100", "lng": 104.07, "lat": 30.67}
        geo.nearby_cities = lambda info: [
            {"city": "重庆", "province": "重庆", "km": 260, "lng": 106.5, "lat": 29.5},
            {"city": "毕节", "province": "贵州", "km": 385, "lng": 105.3, "lat": 27.3},
            {"city": "汉中", "province": "陕西", "km": 394, "lng": 107.0, "lat": 33.0},
            {"city": "陇南", "province": "甘肃", "km": 322, "lng": 104.9, "lat": 33.4},
        ]
        rank.climate.climate_stats = lambda lng, lat, days, start_date=None: {"window": "w", "temp": 10.0, "precip": 1.0, "sunshine": 4.0}
        rank.climate.altitude = lambda lng, lat: 500.0
        rank.climate.forecast_rain = lambda lng, lat, days, start_date=None: None
        rank.poi.keyword_hits = lambda city, kw: 10 if city != "陇南" else 0
        try:
            r = rank.expand("成都", 10, "", "", ["自然"], ["打铁花"], 2)
        finally:
            geo.anchor, geo.nearby_cities = orig_anchor, orig_near
            rank.climate.climate_stats, rank.climate.altitude = orig_cli, orig_alt
            rank.climate.forecast_rain = orig_rain
            rank.poi.keyword_hits = orig_hit
        self.assertEqual(len(r["picked"]), 2)
        self.assertEqual(len({x["province"] for x in r["picked"]}), 2)
        self.assertEqual(len(r["others"]), 2)
        self.assertTrue(r["picked"][0]["reason"].startswith("推荐"))


if __name__ == "__main__":
    unittest.main()
