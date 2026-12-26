"""接口层测试：5 个接口 + 异常分支。

为什么不用 FastAPI TestClient：.venv 里没装 httpx（TestClient 依赖它），
所以按 tests/test_region.py 的老办法——起一个真服务（独立端口 18097），用标准库 urllib 打。
测试里强制清空 AMAP_KEY / DEEPSEEK_API_KEY：走"示例数据 + 模板"降级模式，
结果确定、不烧高德/DeepSeek 额度；真实 Key 链路由手工全链路演练覆盖（见下）。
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
    """发一个 HTTP 请求，返回 (状态码, 文本)；HTTP 错误不抛异常，便于断言 4xx。"""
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
        """整组测试共用同一个服务进程，省得起停 10 次。"""
        env = dict(os.environ, PORT=str(PORT))
        env.pop("AMAP_KEY", None)
        env.pop("DEEPSEEK_API_KEY", None)      # 强制降级：示例数据 + 模板表达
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

    def _wait(self, tid, tries=200):
        """轮询任务直到 done/failed，返回任务字典。"""
        for _ in range(tries):
            st, body = http("GET", f"/api/plan/{tid}")
            self.assertEqual(st, 200)
            d = json.loads(body)
            if d["status"] in ("done", "failed"):
                return d
            time.sleep(0.1)
        self.fail("任务超时未结束")

    def _plan(self, payload):
        st, body = http("POST", "/api/plan", payload)
        self.assertEqual(st, 200, body)
        return json.loads(body)["task_id"]

    # 1) GET /health
    def test_health(self):
        st, body = http("GET", "/health")
        d = json.loads(body)
        self.assertEqual(st, 200)
        self.assertTrue(d["ok"])
        self.assertFalse(d["amap"])                       # 测试环境无 Key
        self.assertEqual(d["mode"], "sample-degraded")
        self.assertEqual(d["transport"], "estimate")

    # 5) GET /（单页前端）
    def test_index_html(self):
        st, body = http("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn("智能旅行规划", body)
        self.assertIn("<html", body.lower())

    # 2) POST /api/plan + 3) GET /api/plan/{task_id} —— 城市游
    def test_city_flow(self):
        tid = self._plan({"text": "成都4天2人预算6000"})
        d = self._wait(tid)
        self.assertEqual(d["status"], "done", d.get("error"))
        self.assertEqual(d["skeleton"]["trip_type"], "city")
        self.assertEqual(len(d["skeleton"]["days"]), 4)
        self.assertEqual(d["express_source"], "template")
        self.assertIn("成都", d["plan"])
        self.assertEqual(d["review"]["source"], "rule")

    # 2)+3) 区域游链路
    def test_region_flow(self):
        tid = self._plan({"text": "川西5天2人预算8000"})
        d = self._wait(tid)
        self.assertEqual(d["status"], "done", d.get("error"))
        self.assertEqual(d["skeleton"]["trip_type"], "region")
        self.assertEqual(len(d["skeleton"]["days"]), 5)
        self.assertIn("route", d["skeleton"])

    # 分支：追问（缺目的地）——200 + needs_clarification，不建任务
    def test_clarification(self):
        st, body = http("POST", "/api/plan", {"text": "想去川西玩，预算平民价，天数不确定"})
        d = json.loads(body)
        self.assertEqual(st, 200)
        self.assertEqual(d["status"], "needs_clarification")
        self.assertTrue(d["questions"])
        self.assertNotIn("task_id", d)

    # 分支：非法需求 → 400（注意 ClarificationNeeded 是 ValueError 子类，追问也走 200，不能用它测 400）
    def test_invalid_400(self):
        for text in ("自驾去火星环线5天", "川西-5天预算-100"):
            st, body = http("POST", "/api/plan", {"text": text})
            self.assertEqual(st, 400, f"{text} -> {st} {body[:80]}")
            self.assertIn("error", json.loads(body))

    # 分支：任务不存在 → 404（详情 + SSE 两个入口都要 404）
    def test_unknown_task_404(self):
        st, body = http("GET", "/api/plan/deadbeef")
        self.assertEqual(st, 404)
        self.assertIn("任务不存在", body)
        st, body = http("GET", "/api/plan/deadbeef/stream")
        self.assertEqual(st, 404)

    # 4) GET /api/plan/{task_id}/stream（SSE）
    def test_sse_stream(self):
        tid = self._plan({"text": "成都3天2人预算4000"})
        req = urllib.request.Request(f"{BASE}/api/plan/{tid}/stream")
        stages = []
        with urllib.request.urlopen(req, timeout=30) as r:
            self.assertIn("text/event-stream", r.headers.get("content-type", ""))
            for raw in r:                       # 按行读，直到出现 stage=end
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                ev = json.loads(line[5:].strip())
                stages.append(ev.get("stage"))
                if ev.get("stage") == "end":
                    self.assertIn(ev["status"], ("done", "failed"))
                    break
        # 正常链路应依次出现：brief → recall → skeleton → express → review → done → end
        for must in ("brief", "skeleton", "express", "review", "done", "end"):
            self.assertIn(must, stages)


if __name__ == "__main__":
    unittest.main()
