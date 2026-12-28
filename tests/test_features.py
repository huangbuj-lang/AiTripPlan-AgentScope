"""新功能单测：票务/天气/工具分发/对话 agent 循环（不连外网，用假数据）。"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.features.chat.services import agent, tools
from app.features.ticket import repository as ticket_repo
from app.features.ticket.services import query as ticket_query
from app.features.weather.services import qweather


class TestTicketWeather(unittest.TestCase):
    """票务文字格式化 + 天气文字拼接。"""

    def test_trains_text(self):
        """有票 → 逐行列出；无票 → 给提示。"""
        orig = ticket_repo.query_trains
        ticket_repo.query_trains = lambda *a, **k: [{"train_number": "G351", "seat_type": "二等座",
                                                     "departure_time": "2026-05-01 06:30:00",
                                                     "arrival_time": "2026-05-01 14:45:00",
                                                     "price": 796.0, "remaining_seats": 128}]
        try:
            txt = ticket_query.trains_text("北京", "成都", "2026-05-01")
        finally:
            ticket_repo.query_trains = orig
        self.assertIn("G351", txt)
        self.assertIn("二等座", txt)
        self.assertIn("¥796", txt)

        ticket_repo.query_trains = lambda *a, **k: []
        try:
            self.assertIn("没查到", ticket_query.trains_text("北京", "成都", "2026-05-01"))
        finally:
            ticket_repo.query_trains = orig

    def test_weather_text(self):
        """天气工具结果按天拼成文字。"""
        orig = qweather.forecast
        qweather.forecast = lambda city, days=3: {"city": "成都", "days": [
            {"date": "2026-12-28", "temp": "4~10℃", "day": "晴", "night": "多云", "wind": "北风2级",
             "humidity": "60", "precip": "0"}]}
        try:
            txt = qweather.brief_text("成都", 3)
        finally:
            qweather.forecast = orig
        self.assertIn("成都", txt)
        self.assertIn("2026-12-28", txt)
        self.assertIn("4~10℃", txt)


class TestChatAgent(unittest.TestCase):
    """对话 agent：LLM 调工具 → 回填结果 → 生成最终回复。"""

    def test_tool_round_trip(self):
        """假模型第一轮要求查天气，第二轮给答案。"""
        from app.core import config, llm
        orig_key, orig_chat, orig_exec = config.DEEPSEEK_KEY, llm.chat, tools.execute
        calls = {"n": 0}

        def fake_chat(messages, tools=None, max_tokens=0):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"role": "assistant", "content": "", "tool_calls": [
                    {"id": "t1", "type": "function", "function": {"name": "query_weather", "arguments": json.dumps({"city": "成都"})}}]}
            return {"role": "assistant", "content": "成都明天晴，4~10℃。"}

        config.DEEPSEEK_KEY = "fake"
        llm.chat = fake_chat
        tools.execute = lambda name, args, session=None: "成都 明天 晴 4~10℃" if name == "query_weather" else "?"
        try:
            reply, used = agent.handle("成都明天天气")
        finally:
            config.DEEPSEEK_KEY, llm.chat, tools.execute = orig_key, orig_chat, orig_exec
        self.assertIn("成都", reply)
        self.assertEqual(used, ["query_weather"])


class TestPlanSession(unittest.TestCase):
    """排程工具会话：需求解析 → 试排 → 提交校验（无 Key 走示例数据）。"""

    def test_start_preview_submit(self):
        from app.features.chat.services.plan_tools import PlanSession
        s = PlanSession()
        start = s.start("成都3天2人预算3000，第一天必须去大熊猫基地，慢节奏")
        self.assertIn("需求：成都 3天 2人", start)
        self.assertIn("候选池", start)
        names = [p["name"] for p in s.pois[:2]]
        pv = s.preview(1, [f"{n} 120" for n in names])
        self.assertIn("第1天试排", pv)
        bad = s.submit([{"day": 1, "stops": [f"{names[0]} 120"]}])   # 只排 1 天（应为 3 天）
        self.assertIn("未通过校验", bad)
        self.assertIn("天数", bad)

    def test_preview_limit(self):
        """day_preview 每会话最多 3 次，第 4 次提示改用 submit_plan。"""
        from app.features.chat.services.plan_tools import PlanSession
        s = PlanSession()
        s.start("成都2天2人预算2000")
        name = s.pois[0]["name"]
        for _ in range(3):
            self.assertIn("第1天试排", s.preview(1, [f"{name} 120"]))
        self.assertIn("试排次数已用完", s.preview(1, [f"{name} 120"]))

    def test_leg_limit(self):
        """drive_leg 每会话最多 6 次，第 7 次提示直接提交。"""
        from app.features.chat.services.plan_tools import PlanSession
        s = PlanSession()
        s.start("成都2天2人预算2000")
        a, b = s.pois[0]["name"], s.pois[1]["name"]
        for _ in range(6):
            self.assertIn("分钟", s.leg(a, b))
        self.assertIn("查车程次数已用完", s.leg(a, b))


class TestMultiCity(unittest.TestCase):
    """多城天数分配与预算按天分摊。"""

    def test_allocate_days(self):
        """每城至少 2 天，总天数守恒，分高的多分。"""
        from app.features.plan.services.multi import allocate_days
        cities = [{"city": "成都", "score": 90}, {"city": "毕节", "score": 81}, {"city": "汉中", "score": 80}]
        a = allocate_days(cities, 10)
        self.assertEqual(sum(a), 10)
        self.assertTrue(all(x >= 2 for x in a))
        self.assertGreaterEqual(a[0], a[1])
        self.assertEqual(allocate_days(cities, 3), [1, 1, 1])
        self.assertEqual(allocate_days(cities, 4), [2, 1, 1])

    def test_sub_brief_budget_and_blocked(self):
        """子需求：预算按天摊；blocked 全局天换算成本地天。"""
        from app.features.plan.services.multi import _sub_brief
        brief = {"destination": "成都", "days": 10, "people": 4, "budget": 4000, "scope": "multi_city",
                 "blocked": [{"day": 2, "start": "15:00", "end": "23:00", "title": "回酒店"},
                             {"day": 5, "start": "10:00", "end": "12:00", "title": "占用"},
                             {"day": 9, "start": "10:00", "end": "12:00", "title": "占用"}]}
        sb = _sub_brief(brief, "毕节", 3, offset=4, total_days=10)
        self.assertEqual(sb["destination"], "毕节")
        self.assertEqual(sb["days"], 3)
        self.assertEqual(sb["budget"], 1200)
        self.assertEqual(sb["scope"], "single_city")
        self.assertEqual(sb["blocked"], [{"day": 1, "start": "10:00", "end": "12:00", "title": "占用"}])


class TestEvidence(unittest.TestCase):
    """活动线索：高德为空时走网页检索，并标注“线索”。"""

    def test_events_web_fallback(self):
        from app.features.evidence.services import events
        orig_amap, orig_web = events.amap.search_poi, events.web_search
        events.amap.search_poi = lambda city, kw, n=25: []
        events.web_search = lambda q, must_have="", limit=5: [
            {"title": "成都灯会 打铁花", "snippet": "每晚 19:00 开演", "url": "http://x"}]
        try:
            txt = events.events_text("成都", "打铁花")
        finally:
            events.amap.search_poi, events.web_search = orig_amap, orig_web
        self.assertIn("线索", txt)
        self.assertIn("成都灯会", txt)
        self.assertIn("官方", txt)


class TestCityGuard(unittest.TestCase):
    """候选池串市防护。"""

    def test_same_city(self):
        from app.features.plan.services.nodes.pool import _same_city
        self.assertTrue(_same_city({"area": "玄武区"}, "南京"))
        self.assertTrue(_same_city({"area": "中山市"}, "中山"))
        self.assertFalse(_same_city({"area": "中山市"}, "南京"))
        self.assertTrue(_same_city({"area": ""}, "南京"))


class TestGlobalChecks(unittest.TestCase):
    """多城全局终验与人群海拔阈值。"""

    def test_clean_reply(self):
        """模型吐出的伪工具调用标记被截掉。"""
        from app.features.chat.services.agent import _clean_reply
        self.assertEqual(_clean_reply("你好<｜｜DSML｜｜ calls>"), "你好")
        self.assertEqual(_clean_reply("正常回答"), "正常回答")

    def test_handle_llm_error(self):
        """模型服务异常（如 402/429）不抛 500，返回可读提示。"""
        from unittest import mock
        from app.features.chat.services import agent
        with mock.patch.object(agent, "_run", side_effect=RuntimeError("boom")):
            reply, used = agent.handle("hi")
        self.assertIn("模型服务暂时不可用", reply)
        self.assertEqual(used, [])

    def test_hard_soft_split(self):
        """硬约束（天数/必去/重复）与软风险（转场）分开；硬失败不产出方案。"""
        from app.features.plan.services.multi import _hard_soft, _sub_brief
        brief = {"days": 3, "must_see": ["西湖"]}
        by_pid = {"p1": {"name": "西湖"}, "p2": {"name": "人民公园"}}
        parts = [({"city": "杭州"}, 2, {}, {"days": [{"day": 1, "stops": [{"pid": "p1"}, {"pid": "p2"}]},
                                                    {"day": 2, "stops": [{"pid": "p2"}]}]}, by_pid, "rule", {})]
        hard, soft = _hard_soft(brief, parts, [{"day": 1}, {"day": 2}], [{"from": "杭州", "to": "黄山", "minutes": 300}])
        self.assertTrue(any("总天数不符" in x for x in hard))
        self.assertTrue(any("重复" in x for x in hard))
        self.assertTrue(any("转场" in x for x in soft))
        sb = _sub_brief(brief, "黄山", 2, offset=2, total_days=3)
        self.assertEqual(sb["must_see"], [])              # 非锚点城市不强制必去

    def test_alt_limits(self):
        """带老人/小孩收紧海拔；否则默认。"""
        from app.features.plan.services.multi import _alt_limits
        self.assertEqual(_alt_limits("带父母去玩"), (2000.0, 2800.0))
        self.assertEqual(_alt_limits("和女朋友去"), (1500.0, 3500.0))

    def test_verify_global(self):
        """总天数不符 / 必去缺失 / 跨城重复 / 长转场 都能查出来。"""
        from app.features.plan.services.multi import _verify_global
        brief = {"days": 3, "must_see": ["西湖"]}
        by_pid = {"p1": {"name": "西湖"}, "p2": {"name": "人民公园"}}
        parts = [({"city": "杭州"}, 2, {}, {"days": [{"day": 1, "stops": [{"pid": "p1"}, {"pid": "p2"}]},
                                                    {"day": 2, "stops": [{"pid": "p2"}]}]}, by_pid, "rule", {})]
        all_days = [{"day": 1}, {"day": 2}]
        legs = [{"from": "杭州", "to": "黄山", "minutes": 300}]
        issues = _verify_global(brief, parts, all_days, legs)
        txt = "；".join(issues)
        self.assertIn("总天数不符", txt)
        self.assertNotIn("必去点", txt)
        self.assertIn("重复出现", txt)
        self.assertIn("转场", txt)


class TestCitySelect(unittest.TestCase):
    """混合选城：程序备数据 → 模型定城数/天数 → 程序校验，不合法回落程序排序。"""

    ROWS = [
        {"city": "成都", "province": "四川省", "km": 0, "score": 99.0, "lng": 104.07, "lat": 30.57, "altitude": 500.0,
         "temp": 8.0, "precip_mm": 0.3, "sunshine_h": 5.0, "hits": {"自然": 10}, "reason": "出发城市"},
        {"city": "陇南", "province": "甘肃省", "km": 322, "score": 64.2, "lng": 104.9, "lat": 33.4, "altitude": 997.0,
         "temp": 4.1, "precip_mm": 0.2, "sunshine_h": 7.8, "hits": {"自然": 6}, "reason": "推荐"},
        {"city": "昭通", "province": "云南省", "km": 361, "score": 62.8, "lng": 103.7, "lat": 27.3, "altitude": 1934.0,
         "temp": 6.0, "precip_mm": 0.1, "sunshine_h": 7.8, "hits": {}, "reason": "推荐"},
    ]

    def _brief(self, text="成都玩2天，再去周边几个省玩5天，7天2人预算6000"):
        return {"text": text, "days": 7, "people": 2, "pace": "slow", "interests": ["自然"], "keywords": [],
                "must_see": [], "budget_tier": "标准"}

    def test_est_days(self):
        from app.features.scope.services import select
        self.assertEqual(select.est_days({"hits": {"自然": 16}}), 3)
        self.assertEqual(select.est_days({"hits": {"自然": 12}}), 2)
        self.assertEqual(select.est_days({"hits": {"自然": 6}}), 2)
        self.assertEqual(select.est_days({"hits": {}}), 1)

    def test_normalize_days(self):
        """模型给的天数加起来不对时，按规定总数重新分配（每城至少 1 天）。"""
        from app.features.scope.services import select
        self.assertEqual(select._normalize_days([{"days": 9}], 7), [7])
        self.assertEqual(select._normalize_days([{"days": 5}, {"days": 1}], 7), [5, 2])
        self.assertEqual(select._normalize_days([{"days": 1}, {"days": 1}], 2), [1, 1])
        out = select._normalize_days([{"days": 3}, {"days": 2}, {"days": 1}], 9)
        self.assertEqual(sum(out), 9)
        self.assertTrue(all(x >= 1 for x in out))

    def test_fallback_without_llm(self):
        """没模型 Key：走程序兜底（出发地 + 综合分前 2 城），天数留给 multi 去分。"""
        from unittest import mock
        from app.features.scope.services import select
        with mock.patch.object(select, "collect_candidates", return_value=(list(self.ROWS), {"picked": [], "note": ""})), \
             mock.patch.object(select, "named_cities", return_value=[]), \
             mock.patch.object(select.config, "DEEPSEEK_KEY", ""):
            sel = select.choose_cities(self._brief(), "成都", 7, "", 1500.0, 3500.0)
        self.assertEqual(sel["source"], "program")
        self.assertEqual([c["city"] for c in sel["cities"]], ["成都", "陇南", "昭通"])
        self.assertIsNone(sel["cities"][0]["days"])

    def test_llm_pick_ok(self):
        """模型选了城市和天数：出发地排第一，天数被校成正好 7 天。"""
        from unittest import mock
        from app.features.scope.services import select
        fake = '{"cities":[{"name":"昭通","days":3,"why":"气候好"},{"name":"成都","days":4,"why":"出发地"}],' \
               '"skipped":[{"name":"陇南","why":"海拔偏高"}],"summary":"少城慢玩"}'
        with mock.patch.object(select, "collect_candidates", return_value=(list(self.ROWS), {"picked": [], "note": ""})), \
             mock.patch.object(select, "named_cities", return_value=[]), \
             mock.patch.object(select.config, "DEEPSEEK_KEY", "x"), \
             mock.patch.object(select, "deepseek", return_value=fake):
            sel = select.choose_cities(self._brief(), "成都", 7, "", 1500.0, 3500.0)
        self.assertEqual(sel["source"], "llm")
        self.assertEqual([c["city"] for c in sel["cities"]], ["成都", "昭通"])
        self.assertEqual(sum(c["days"] for c in sel["cities"]), 7)
        self.assertEqual(sel["skipped"][0]["name"], "陇南")
        self.assertTrue(sel["summary"])

    def test_llm_pick_invalid_falls_back(self):
        """模型漏了点名城市 → 判不合法 → 回落程序兜底。"""
        from unittest import mock
        from app.features.scope.services import select
        fake = '{"cities":[{"name":"成都","days":7,"why":"x"}],"skipped":[]}'
        rows = self.ROWS + [{"city": "西安", "province": "陕西省", "km": 600, "score": 60.0, "lng": 108.9, "lat": 34.3,
                             "altitude": 385.0, "temp": 5.0, "precip_mm": 0.2, "sunshine_h": 6.0, "hits": {}, "named": True}]
        with mock.patch.object(select, "collect_candidates", return_value=(rows, {"picked": [], "note": ""})), \
             mock.patch.object(select, "named_cities", return_value=[{"city": "西安", "province": "陕西省", "lng": 108.9, "lat": 34.3}]), \
             mock.patch.object(select.config, "DEEPSEEK_KEY", "x"), \
             mock.patch.object(select, "deepseek", return_value=fake):
            sel = select.choose_cities(self._brief("成都玩2天，再去西安玩"), "成都", 7, "", 1500.0, 3500.0)
        self.assertEqual(sel["source"], "program")
        self.assertIn("西安", [c["city"] for c in sel["cities"]])


class TestRegionVariant(unittest.TestCase):
    """内置环线：模型/规则挑变体（4 天川西 → 最短的小环线），点名节点能命中对应变体。"""

    def test_text_named_variant(self):
        from unittest import mock
        from app.features.plan.services.nodes import region
        b = {"destination": "川西", "days": 4, "text": "川西4天，想去稻城亚丁", "people": 2, "pace": "slow",
             "interests": [], "must_see": ["稻城亚丁"]}
        with mock.patch.object(region.config, "DEEPSEEK_KEY", ""):
            v, why, src = region.choose_variant(b)
        self.assertIn("稻城亚丁", v["name"])
        self.assertEqual(src, "text")

    def test_short_days_picks_shortest(self):
        from unittest import mock
        from app.features.plan.services.nodes import region
        b = {"destination": "川西", "days": 4, "text": "川西4天2人预算4000", "people": 2, "pace": "slow",
             "interests": [], "must_see": []}
        with mock.patch.object(region.config, "DEEPSEEK_KEY", ""):
            v, why, src = region.choose_variant(b)
        self.assertEqual(v["name"], "川西小环线")
        plan, by_pid, info = region.build_region_plan(b, variant=v)
        self.assertEqual(len(plan["days"]), 4)
        self.assertEqual(info["route_name"], "川西小环线")


class TestWideScope(unittest.TestCase):
    """大范围/长时间：省份→省会多城、全国→分段总览、30 天不静默夹 15、过年→日期、7-14 取上限。"""

    def _p(self, text):
        from unittest import mock
        from app.features.plan.services.nodes import brief
        with mock.patch.object(brief.config, "DEEPSEEK_KEY", ""):
            return brief.parse_brief({"text": text})

    def test_month_30_days_not_clamped(self):
        b = self._p("从四川出发去旅行一个月，就在过年这一个月的时间里，你有什么推荐吗")
        self.assertEqual(b["destination"], "成都")
        self.assertEqual(b["trip_type"], "city")
        self.assertEqual(b["days"], 30)
        self.assertEqual(b["scope"], "multi_city")
        self.assertEqual(b["start_date"], "2027-02-06")
        self.assertTrue(any("四川" in a for a in b["assumptions"]))

    def test_overview_nationwide(self):
        b = self._p("全国旅行安排，时间不定，预算不定，要把中国全部体验一个遍")
        self.assertEqual(b["trip_type"], "overview")
        self.assertEqual(b["destination"], "全国")
        self.assertIsNone(b["days"])

    def test_days_range_takes_upper(self):
        b = self._p("我想去川西旅行大概7-14天吧")
        self.assertEqual(b["trip_type"], "region")
        self.assertEqual(b["days"], 14)
        self.assertEqual(b.get("days_range"), "7-14")

    def test_20_days_not_clamped(self):
        self.assertEqual(self._p("成都出发旅行20天，2人")["days"], 20)

    def test_overview_fallback_text(self):
        from app.features.plan.services.nodes import overview
        from unittest import mock
        with mock.patch.object(overview.config, "DEEPSEEK_KEY", ""):
            t = overview.build_overview({"text": "全国旅行", "days": None})
        self.assertIn("分段总览", t)
        self.assertGreaterEqual(t.count("- **"), 8)


class TestRegionNights(unittest.TestCase):
    """环线长天数：每站按分配住多晚，不再把最后一站堆满；含起点/终点；预算门票去重。"""

    def _b(self, days):
        return {"destination": "川西", "days": days, "text": "川西14天自驾", "people": 2, "pace": "normal",
                "interests": [], "must_see": [], "budget_tier": "标准", "budget": 9000}

    def test_14_days_distributed(self):
        from app.features.plan.services.nodes import region
        from unittest import mock
        b = self._b(14)
        with mock.patch.object(region.config, "DEEPSEEK_KEY", ""):
            v = region.ROUTES["川西"]["variants"][1]          # 川西南线·稻城亚丁（8 个中间节点）
            plan, by_pid, info = region.build_region_plan(b, variant=v)
        self.assertEqual(len(plan["days"]), 14)
        nights = region.allocate_nights(b, v)
        self.assertEqual(sum(nights), 14)
        self.assertTrue(all(n >= 1 for n in nights))
        self.assertLessEqual(max(nights), 5)
        names = [[by_pid[s["pid"]]["name"] for s in d["stops"]] for d in plan["days"]]
        self.assertEqual(names[0], ["雅安"])
        run, best = 1, 1
        for a, c in zip(names, names[1:]):
            run = run + 1 if a == c else 1
            best = max(best, run)
        self.assertLessEqual(best, 3)                      # 同站连续停留不超过 3 天（不堆成 7 天）
        self.assertEqual(info["start"], "成都")
        self.assertTrue(info["nights"])

    def test_region_budget_dedup_ticket(self):
        from app.features.plan.services.nodes import region
        from unittest import mock
        b = self._b(14)
        with mock.patch.object(region.config, "DEEPSEEK_KEY", ""):
            v = region.ROUTES["川西"]["variants"][1]
            plan, by_pid, info = region.build_region_plan(b, variant=v)
            bud = region.region_budget(b, plan, by_pid)
        self.assertIn("门票", bud["detail"])
        self.assertTrue(bud["basis"]["住宿"])
        self.assertEqual(bud["detail"]["门票"], 266 * 2)   # 南线只有稻城亚丁收费，连住多日也只算一次


if __name__ == "__main__":
    unittest.main()
