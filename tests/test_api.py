"""接口层测试：只剩健康检查、首页、以及「/api/plan 已下线」的断言。

做法：起一个真服务（端口 18097，独立进程），用标准库 urllib 打；强制去掉两个 Key 走降级模式
（示例数据 + 规则排程 + 模板文案），结果确定、不烧高德/DeepSeek 额度。
排程接口只剩对话入口 POST /api/chat，需要真实模型 Key，已由 eval/run_eval.py 的 46 条对话评测覆盖。
"""
import json
import os
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 18097
BASE = f"http://127.0.0.1:{PORT}"


def http(method, path, payload=None, timeout=15):
    """发 HTTP 请求，返回 (状态码, 文本)；HTTP 错误不抛异常。"""
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


class TestApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """整组共用一个服务进程。"""
        env = dict(os.environ, PORT=str(PORT))
        env.pop("AMAP_KEY", None)
        env.pop("DEEPSEEK_API_KEY", None)
        cls.proc = subprocess.Popen([sys.executable, "main.py"], cwd=str(ROOT), env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(80):
            try:
                if http("GET", "/health", timeout=2)[0] == 200:
                    return
            except Exception:
                time.sleep(0.25)
        raise RuntimeError("测试服务没起来")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=10)
        except Exception:
            cls.proc.kill()

    def test_health(self):
        """GET /health：降级模式字段。"""
        st, body = http("GET", "/health")
        d = json.loads(body)
        self.assertEqual(st, 200)
        self.assertTrue(d["ok"])
        self.assertFalse(d["amap"])
        self.assertEqual(d["mode"], "sample-degraded")
        self.assertEqual(d["transport"], "estimate")

    def test_index_html(self):
        """GET /：单页前端。"""
        st, body = http("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn("智能旅行助手", body)
        self.assertIn("/api/chat", body)

    def test_plan_endpoints_removed(self):
        """自动排程已下线：POST /api/plan 与两个查询端点都应 404。"""
        st, _b = http("POST", "/api/plan", {"text": "成都3天2人预算4000"})
        self.assertEqual(st, 404)
        st, _b = http("GET", "/api/plan/deadbeef")
        self.assertEqual(st, 404)
        st, _b = http("GET", "/api/plan/deadbeef/stream")
        self.assertEqual(st, 404)


if __name__ == "__main__":
    unittest.main()
