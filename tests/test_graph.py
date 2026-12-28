"""LangGraph 流程单测（强制降级模式，不调外部接口）：
1) 城市游：recall → propose → verify → express → done，且骨架天数正确；
2) 修复循环：LLM 第一版违规（4 个点）→ 第二版合规 → attempts=2、plan_source=deepseek；
3) 区域游：recall → express → done（不排程）；
4) 需求解析：必去点/午休/车程上限/占用时段能从原话里解析出来（规则）。
"""
import os
import unittest
import uuid

os.environ.pop("AMAP_KEY", None)
os.environ.pop("DEEPSEEK_API_KEY", None)

from app.core import config
from app.features.plan import repository
from app.features.plan.services import nodes
from app.features.plan.services.graph import run_task


def run(brief):
    """建任务并入图跑完，返回任务对象。"""
    tid = uuid.uuid4().hex[:8]
    task = {"task_id": tid, "status": "pending", "brief": brief, "events": [], "_created_at": 0}
    repository.tasks.add(tid, task)
    run_task(tid)
    return task


class TestGraph(unittest.TestCase):
    def test_city_degraded(self):
        """无 Key 降级：规则解析 + 规则排程 + 模板文案，照样 done。"""
        brief = nodes.parse_brief({"text": "成都3天2人预算5000"})
        task = run(brief)
        self.assertEqual(task["status"], "done", task.get("error"))
        stages = [e["stage"] for e in task["events"]]
        self.assertEqual(stages, ["recall", "propose", "verify", "express", "done"])
        self.assertEqual(len(task["skeleton"]["days"]), 3)
        self.assertEqual(task["express_source"], "template")
        self.assertEqual(task["review"]["source"], "rule")

    def test_region_shortcut(self):
        """区域游：不走 propose/verify，直接出环线骨架。"""
        brief = nodes.parse_brief({"text": "川西5天2人预算8000"})
        self.assertEqual(brief["trip_type"], "region")
        task = run(brief)
        self.assertEqual(task["status"], "done", task.get("error"))
        stages = [e["stage"] for e in task["events"]]
        self.assertEqual(stages[0], "recall")
        self.assertNotIn("propose", stages)
        self.assertEqual(task["skeleton"]["trip_type"], "region")
        self.assertEqual(len(task["skeleton"]["days"]), 5)

    def test_repair_loop_with_fake_llm(self):
        """假 LLM：第一版违规 → 回灌修复 → 第二版通过；验证 attempts=2、plan_source=deepseek。"""
        brief = nodes.parse_brief({"text": "成都2天2人预算4000"})
        pois, by_pid, _src = nodes.build_pool(brief)
        two_pids = [p["pid"] for p in pois[:2]]
        calls = {"n": 0}
        bad = {"days": [{"day": 1, "stops": [{"pid": two_pids[0], "minutes": 60}]},   # 第1天只有1点
                        {"day": 2, "stops": []}]}                                        # 第2天空 → empty_day
        good = {"days": [{"day": 1, "stops": [{"pid": two_pids[0], "minutes": 90}]},
                         {"day": 2, "stops": [{"pid": two_pids[1], "minutes": 90}]}]}

        def fake_deepseek(prompt, max_tokens=0, json_mode=False):
            import json
            if json_mode:                       # 排程/修复提示
                calls["n"] += 1
                if calls["n"] == 1:
                    return json.dumps(bad, ensure_ascii=False)
                self.assertIn("上一版违规", prompt)   # 第二版必须带回灌的违规
                return json.dumps(good, ensure_ascii=False)
            return "这是一段由假模型生成的行程文案"

        orig_key = config.DEEPSEEK_KEY
        orig_ds = (nodes.planner.deepseek, nodes.render.deepseek)
        config.DEEPSEEK_KEY = "fake-key"
        nodes.planner.deepseek = fake_deepseek     # 排程/修复走假模型
        nodes.render.deepseek = fake_deepseek      # 文案也走假模型
        try:
            task = run(brief)
        finally:
            config.DEEPSEEK_KEY = orig_key
            nodes.planner.deepseek, nodes.render.deepseek = orig_ds
        self.assertEqual(task["status"], "done", task.get("error"))
        self.assertEqual(calls["n"], 2)
        propose_events = [e for e in task["events"] if e["stage"] == "propose"]
        self.assertEqual([e["attempt"] for e in propose_events], [1, 2])
        self.assertEqual(propose_events[-1]["source"], "deepseek")
        self.assertEqual(task["express_source"], "deepseek")

    def test_parse_brief_degraded_fields(self):
        """规则解析：午休 1 小时、每天开车不超过 90 分钟、必去、占用时段。"""
        b = nodes.parse_brief({"text": "成都3天2人，中午回酒店午休1小时，每天开车不超过90分钟，必去宽窄巷子，"
                                      "第二天下午2点到5点有事，预算6000"})
        self.assertEqual(b["lunch_break_min"], 60)
        self.assertEqual(b["max_drive_min"], 90)
        self.assertEqual(b["must_see"], ["宽窄巷子"])
        self.assertEqual(b["blocked"][0]["day"], 2)
        self.assertEqual(b["blocked"][0]["start"], "14:00")
        self.assertEqual(b["budget"], 6000)

    def test_parse_brief_multi_total_days(self):
        """多城："成都玩2天…一共5天" → 总天数取 5；scope=multi_city。"""
        from unittest import mock
        from app.features.plan.services.nodes import brief as B
        with mock.patch.object(B, "_llm_parse", return_value={}):
            b = nodes.parse_brief({"text": "在成都玩2天，再去周边几个省玩3天，一共5天2人预算4000，慢节奏"})
        self.assertEqual(b["days"], 5)
        self.assertEqual(b["scope"], "multi_city")

    def test_destination_not_confused_by_must_see(self):
        """“必去中山陵”不能被认成目的地中山市（规则解析）。"""
        from unittest import mock
        from app.features.plan.services.nodes import brief as B
        with mock.patch.object(B, "_llm_parse", return_value={}), \
                mock.patch.object(B.config, "AMAP_KEY", "test-key"):
            b = nodes.parse_brief({"text": "南京2天2人总预算2500，必去中山陵"})
        self.assertEqual(b["destination"], "南京")
        self.assertEqual(b["must_see"], ["中山陵"])

    def test_parse_brief_prices_and_date(self):
        """用户给的实际单价与出发日期能解析出来。"""
        from unittest import mock
        from app.features.plan.services.nodes import brief as B
        with mock.patch.object(B, "_llm_parse", return_value={}):
            b = nodes.parse_brief({"text": "成都2天2人预算3000，住宿150一晚，餐饮80元/人/天，2026-05-01出发"})
        self.assertEqual(b["room_price"], 150)
        self.assertEqual(b["meal_price"], 80)
        self.assertEqual(b["start_date"], "2026-05-01")

    def test_parse_must_see_variants(self):
        """“必须去大熊猫基地”这类说法也进 must_see（不只“必去”）。"""
        from unittest import mock
        from app.features.plan.services.nodes import brief as B
        with mock.patch.object(B, "_llm_parse", return_value={}):
            b = nodes.parse_brief({"text": "成都2天2人预算3000，第一天必须去大熊猫基地"})
        self.assertEqual(b["must_see"], ["大熊猫基地"])

    def test_parse_brief_clarifies_and_rejects(self):
        """缺目的地 → 追问；火星 → 400。"""
        from app.features.plan.models import ClarificationNeeded
        with self.assertRaises(ClarificationNeeded):
            nodes.parse_brief({"text": "第二天下午2点到5点有事"})
        with self.assertRaises(ValueError):
            nodes.parse_brief({"text": "自驾去火星环线5天"})


if __name__ == "__main__":
    unittest.main()
