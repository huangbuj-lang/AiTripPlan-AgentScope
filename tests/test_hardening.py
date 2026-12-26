"""回归测试（第 2 批）：字段归一化、目的地白名单、天数文本校验、高德缓存 TTL/重试、
问题码、任务表与限流器、召回缓存键带兴趣。"""
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from services.workflow import api, brief as brief_mod, planner, recall, textcheck
from services.workflow import issues as issues_mod
from services.workflow.models import ClarificationNeeded
from services.workflow.store import RateLimiter, TaskStore
from shared import config
from shared.ttl_cache import TTLCache


class FakeRequest:
    """给 _authorized 用的最小请求替身（headers / query_params 两个属性够）。"""
    def __init__(self, headers=None, query=None):
        self.headers = headers or {}
        self.query_params = query or {}


class TestHardening(unittest.TestCase):
    def test_budget_string_normalized(self):
        """LLM 把 budget 写成"平民价"时归一化成档位，不再 int() 崩。"""
        b = brief_mod.normalize_brief({"destination": "成都", "days": 3, "people": 2,
                                       "budget": "平民价"})
        self.assertEqual(b["budget_tier"], "平民")
        self.assertIsInstance(b["budget"], int)
        self.assertTrue(any("非数字" in a for a in b["assumptions"]))

    def test_numeric_string_budget_ok(self):
        """表单用字符串传数字也认（"8000" → 8000）。"""
        b = brief_mod.normalize_brief({"destination": "成都", "days": 3, "people": 2,
                                       "budget": "8000"})
        self.assertEqual(b["budget"], 8000)

    def test_vague_budget_asks_not_errors(self):
        """预算只说"平民价"、天数不确定：应当追问（ClarificationNeeded），不再 400 崩。"""
        with self.assertRaises(ClarificationNeeded):
            brief_mod.normalize_brief({"text": "想去川西玩，预算平民价，天数不确定"})

    def test_unknown_destination_dropped(self):
        """推断不出的目的地（"去个南方城市"）丢弃 → 走追问，不瞎猜。"""
        with self.assertRaises(ClarificationNeeded):
            brief_mod.normalize_brief({"text": "我想年底去个南方城市玩五六天，两个人，预算一万左右"})

    def test_days_mentioned_accepts_variants(self):
        """天数校验认"第 1 天/第一天/第三天"，不再因空格或中文数字误判截断。"""
        self.assertEqual(textcheck.missing_days("第 1 天 成都\n第二天 西安\n第三天 杭州", 3), [])
        self.assertEqual(textcheck.missing_days("第1天 成都\n第三天 杭州", 3), [2])

    def test_route_cache_negative_is_short(self):
        """高德路线失败只短 TTL 负缓存，且会先重试——不再永久降级。"""
        orig = planner._amap_route
        calls = {"n": 0}

        def boom(a, b):
            calls["n"] += 1
            raise ValueError("rate limit")

        planner._ROUTE_CACHE.clear()
        planner._amap_route = boom
        try:
            a, b = {"lng": 1.0, "lat": 2.0}, {"lng": 3.0, "lat": 4.0}
            self.assertIsNone(planner._cached_route(a, b))
            self.assertEqual(calls["n"], planner.ROUTE_RETRY + 1)   # 重试 2 次后才放弃
            planner._cached_route(a, b)                            # 负缓存期内不再打接口
            self.assertEqual(calls["n"], planner.ROUTE_RETRY + 1)
            planner._ROUTE_CACHE.set((1.0, 2.0, 3.0, 4.0), None, -1)  # 手动拨到过期
            planner._amap_route = lambda x, y: (5.0, 10)           # 恢复后应立刻拿到真值
            self.assertEqual(planner._cached_route(a, b), (5.0, 10))
        finally:
            planner._amap_route = orig
            planner._ROUTE_CACHE.clear()

    def test_ttl_cache_lookup_distinguishes_none(self):
        """TTLCache：负缓存值 None 也要能命中；过期后查不到。"""
        c = TTLCache(max_size=4)
        c.set("k", None, 60)
        self.assertEqual(c.lookup("k"), (True, None))
        c.set("k", 123, -1)                       # ttl<=0 立即过期
        self.assertEqual(c.lookup("k"), (False, None))
        c.set("k2", 7, 60)
        self.assertEqual(c.lookup("k2"), (True, 7))

    def test_issues_structured(self):
        """校验问题：code 判断、text 展示、fatal 标记。"""
        xs = [issues_mod.mk(issues_mod.SHELL, "空壳行程：x"),
              issues_mod.mk(issues_mod.BUDGET_OVER, "超预算1元")]
        self.assertTrue(issues_mod.has_fatal(xs))
        self.assertFalse(issues_mod.has_fatal(xs[1:]))
        self.assertEqual(issues_mod.codes(xs), ["shell", "budget_over"])
        self.assertTrue(issues_mod.texts(xs)[1].startswith("超预算"))

    def test_task_store_ttl_and_cap(self):
        """任务表：过期已完成任务被清；总数超上限先淘汰最老已完成任务。"""
        store = TaskStore(ttl=10, max_tasks=2)
        now = time.time()
        store.add("old", {"status": "done", "_finished_at": now - 11})
        store.add("new", {"status": "done", "_finished_at": now})
        store.add("run", {"status": "recalling"})
        self.assertNotIn("old", store)
        self.assertIn("new", store)
        self.assertIn("run", store)
        store.add("new2", {"status": "done", "_finished_at": now})
        self.assertLessEqual(len(store), 2)       # 压到上限；"run" 进行中不能删
        self.assertIn("run", store)

    def test_rate_limiter(self):
        """按 IP 限流：同一 IP 超限被拒，别的 IP 不受影响；limit=0 不限。"""
        rl = RateLimiter(limit=2, window=3600)
        self.assertTrue(rl.allow("1.2.3.4"))
        self.assertTrue(rl.allow("1.2.3.4"))
        self.assertFalse(rl.allow("1.2.3.4"))
        self.assertTrue(rl.allow("5.6.7.8"))
        self.assertTrue(RateLimiter(limit=0).allow("x"))

    def test_token_guard(self):
        """配了 PLAN_API_TOKEN 就必须带对；没配则不校验。"""
        orig = api.PLAN_API_TOKEN
        api.PLAN_API_TOKEN = "secret123"
        try:
            self.assertFalse(api._authorized(FakeRequest()))
            self.assertFalse(api._authorized(FakeRequest(headers={"x-api-token": "wrong"})))
            self.assertTrue(api._authorized(FakeRequest(headers={"x-api-token": "secret123"})))
            self.assertTrue(api._authorized(FakeRequest(query={"token": "secret123"})))
            api.PLAN_API_TOKEN = ""
            self.assertTrue(api._authorized(FakeRequest()))
        finally:
            api.PLAN_API_TOKEN = orig

    def test_recall_cache_key_uses_interests(self):
        """召回缓存键带上兴趣关键词：不同兴趣两份缓存，同兴趣才命缓存。"""
        orig_dir, orig_search, orig_key = config.CACHE_DIR, recall._amap_search, config.AMAP_KEY
        tmp = Path(tempfile.mkdtemp())
        config.CACHE_DIR = tmp
        config.AMAP_KEY = "fake"
        calls = {"n": 0}

        def fake(city, kw):
            calls["n"] += 1
            return [{"name": kw + "点", "tags": ["自然"], "popularity": 6.0, "rating": 4.5,
                     "ticket": 0, "hours": 2.5, "intensity": 1, "lng": 104.0, "lat": 30.6,
                     "area": "市中心", "source": "amap"}]

        recall._amap_search = fake
        log = lambda *a, **k: None
        try:
            recall.recall({"destination": "成都", "interests": []}, log)
            recall.recall({"destination": "成都", "interests": ["自然"]}, log)
            self.assertEqual(len(list(tmp.glob("*.json"))), 2)
            n0 = calls["n"]
            recall.recall({"destination": "成都", "interests": []}, log)
            self.assertEqual(calls["n"], n0)
        finally:
            recall._amap_search = orig_search
            config.CACHE_DIR = orig_dir
            config.AMAP_KEY = orig_key


if __name__ == "__main__":
    unittest.main()
