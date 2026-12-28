"""rules.py 单测：时间线模拟、硬约束校验。"""
import unittest

from app.features.plan.services import rules


def make_by_pid():
    """两个近点 + 一个远点 + 一个博物馆。"""
    return {
        "p1": {"pid": "p1", "name": "宽窄巷子", "lng": 104.056, "lat": 30.663, "intensity": 1, "hours": 2, "tags": ["人文"]},
        "p2": {"pid": "p2", "name": "人民公园", "lng": 104.063, "lat": 30.657, "intensity": 1, "hours": 2, "tags": ["自然"]},
        "p3": {"pid": "p3", "name": "青城山", "lng": 103.567, "lat": 30.900, "intensity": 3, "hours": 6, "tags": ["自然"]},
        "p4": {"pid": "p4", "name": "成都博物馆", "lng": 104.063, "lat": 30.657, "intensity": 1, "hours": 2, "tags": ["室内"]},
    }


BASE_BRIEF = {"days": 1, "people": 2, "pace": "normal", "day_start": "09:00", "day_end": "20:00",
              "blocked": [], "lunch_break_min": 0, "max_drive_min": None, "must_see": [], "avoid": []}


class TestVerifier(unittest.TestCase):
    def test_schedule_basic(self):
        """首站 15 分钟 + 游览 120 分钟 → 09:15 开始、11:15 结束。"""
        tl = rules.schedule_day(BASE_BRIEF, 1, [{"pid": "p1", "minutes": 120}], make_by_pid())
        self.assertEqual(rules.min_to_hhmm(tl["rows"][0]["start"]), "09:15")
        self.assertEqual(rules.min_to_hhmm(tl["rows"][0]["end"]), "11:15")
        self.assertEqual(tl["drive_total"], 15)

    def test_lunch_inserted(self):
        """lunch_break_min=60：跨过 12:00 后插一次午休，结束时间因此顺延 60 分钟。"""
        brief = dict(BASE_BRIEF, lunch_break_min=60)
        stops = [{"pid": "p1", "minutes": 150}, {"pid": "p2", "minutes": 120}]
        tl = rules.schedule_day(brief, 1, stops, make_by_pid())
        self.assertGreaterEqual(tl["end"], 12 * 60 + 60)
        no_lunch = rules.schedule_day(BASE_BRIEF, 1, stops, make_by_pid())
        self.assertEqual(tl["end"] - no_lunch["end"], 60)

    def test_blocked_shifts(self):
        """占用时段 14:00-17:00：与它重叠的景点顺延到 17:00 开始。"""
        brief = dict(BASE_BRIEF, blocked=[{"day": 1, "start": "14:00", "end": "17:00", "title": "有事"}])
        stops = [{"pid": "p1", "minutes": 240}, {"pid": "p2", "minutes": 120}]
        tl = rules.schedule_day(brief, 1, stops, make_by_pid())
        self.assertEqual(rules.min_to_hhmm(tl["rows"][1]["start"]), "17:00")

    def test_over_pace_and_missing_must_see(self):
        """normal 节奏每天最多 3 个点；必去点没排进 → 两条违规。"""
        brief = dict(BASE_BRIEF, must_see=["成都博物馆"])
        plan = {"days": [{"day": 1, "stops": [{"pid": p, "minutes": 60} for p in ("p1", "p2", "p3", "p4")]}]}
        codes = [i["code"] for i in rules.verify(brief, plan, make_by_pid())]
        self.assertIn("over_pace", codes)

    def test_avoid_hit(self):
        """用户说"不想去博物馆"：行程里出现名字含博物馆的 → avoid_hit。"""
        brief = dict(BASE_BRIEF, avoid=["博物馆"])
        plan = {"days": [{"day": 1, "stops": [{"pid": "p1", "minutes": 60}, {"pid": "p4", "minutes": 60}]}]}
        codes = [i["code"] for i in rules.verify(brief, plan, make_by_pid())]
        self.assertIn("avoid_hit", codes)

    def test_max_drive(self):
        """每日车程上限 40 分钟：宽窄巷子→青城山 估算超 40 → over_max_drive。"""
        brief = dict(BASE_BRIEF, max_drive_min=40)
        plan = {"days": [{"day": 1, "stops": [{"pid": "p1", "minutes": 60}, {"pid": "p3", "minutes": 120}]}]}
        codes = [i["code"] for i in rules.verify(brief, plan, make_by_pid())]
        self.assertIn("over_max_drive", codes)

    def test_clean_plan_passes(self):
        """正常两天两点的行程：无违规。"""
        brief = dict(BASE_BRIEF, days=2)
        plan = {"days": [{"day": 1, "stops": [{"pid": "p1", "minutes": 120}]},
                         {"day": 2, "stops": [{"pid": "p2", "minutes": 120}]}]}
        self.assertEqual(rules.verify(brief, plan, make_by_pid()), [])

    def test_infeasibility(self):
        """必去点 4 个、1 天 normal（每天 3 个）→ 判不可行。"""
        by_pid = make_by_pid()
        for p in by_pid.values():
            p["must_keys"] = ["x"]
        out = rules.infeasibility(dict(BASE_BRIEF, must_see=["a", "b", "c", "d"]), by_pid)
        self.assertTrue(out)

    def test_closed_on_parse(self):
        """高德 open_week 文本 → 周几闭馆：周一闭馆/区间/无信息。"""
        poi = {"open_week": "周二至周日 09:00-17:00；周一闭馆"}
        self.assertTrue(rules.closed_on(poi, 1))
        self.assertFalse(rules.closed_on(poi, 3))
        self.assertFalse(rules.closed_on({"open_week": "周一至周日 00:00-24:00"}, 1))
        self.assertIsNone(rules.closed_on({"open_week": "09:00-17:00"}, 1))

    def test_verify_closed_day(self):
        """给了出发日期：把周一闭馆的博物馆排在第1天(周一) → 报闭馆违规。"""
        by_pid = make_by_pid()
        by_pid["p4"]["open_week"] = "周二至周日 09:00-17:00；周一闭馆"
        plan = {"days": [{"day": 1, "stops": [{"pid": "p4", "minutes": 120}]}]}
        brief = dict(BASE_BRIEF, start_date="2026-12-28")       # 2026-12-28 是周一
        v = rules.verify(brief, plan, by_pid)
        self.assertTrue(any(x["code"] == "closed_day" for x in v))
        brief2 = dict(BASE_BRIEF, start_date="2026-12-29")      # 周二 → 不违规
        v2 = rules.verify(brief2, plan, by_pid)
        self.assertFalse(any(x["code"] == "closed_day" for x in v2))
        # 没给日期 → 不判闭馆
        v3 = rules.verify(dict(BASE_BRIEF), plan, by_pid)
        self.assertFalse(any(x["code"] == "closed_day" for x in v3))


if __name__ == "__main__":
    unittest.main()
