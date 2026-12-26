import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from services.workflow import brief as brief_mod
from services.workflow import issues as issues_mod
from services.workflow.models import ClarificationNeeded
from services.workflow.region import build_region, express_region, review_region

# 与 区域游测试集.md 一一对应：generate / clarify / reject
CASES = [
 ("自驾川西5天2人预算6000","generate"),("包车西北大环线7天4人预算16000","generate"),
 ("新疆伊犁环线6天2人预算9000自驾","generate"),("云南环线6天2人预算8000","generate"),
 ("川藏线10天2人预算15000包车","generate"),("呼伦贝尔5天3人预算9000包车","generate"),
 ("江南水乡4天2人预算5000","generate"),
 ("想去川西玩，预算平民价，天数不确定","clarify"),("川西自驾游","clarify"),
 ("新疆旅行7天","generate"),("云南玩一圈，预算宽裕","clarify"),
 ("西北大环线，两个人，越便宜越好","clarify"),
 ("川西5天2人，不想开车，包车多少钱","generate"),("川西跟团5天2人预算4000","generate"),
 ("新疆自驾10天，两个人轮换开","generate"),("川西5天，坐大巴自由行","generate"),
 ("带父母去川西5天，怕高原反应","generate"),("川西5天带5岁孩子","generate"),
 ("西藏7天2人预算12000","generate"),("川西3天特种兵打卡稻城亚丁","generate"),
 ("冬天自驾川西5天，1月出发","generate"),("7月雨季去川西5天","generate"),
 ("冬天去新疆北疆6天看雪","generate"),("独库公路什么时候开，想6月自驾新疆","clarify"),
 ("川西6天，只想看雪山和草原，不要古镇","generate"),
 ("川西5天必去稻城亚丁和色达","generate"),
 ("云南6天避开大理丽江人多的地方，想去小众的","generate"),
 ("西北大环线5天想玩遍所有景点","generate"),("川西2天周末自驾","generate"),
 ("川藏线3天","reject"),
 ("川西5天2人预算2000含油费住宿","generate"),("新疆10天2人预算3000","generate"),
 ("川西预算无上限，住最好的","clarify"),
 ("自驾去火星环线5天","reject"),("川西-5天预算-100","reject"),
 ("川西川西川西","clarify"),("明天出发川西，车还没租","clarify"),
 ("从成都出发去川西5天2人","generate"),
]

def run(text):
    b = brief_mod.normalize_brief({"text": text})
    days, budget, tr, issues, info = build_region(b)
    return b, days, budget, tr, issues, info

class TestRegionCases(unittest.TestCase):
    def test_all_38(self):
        self.assertEqual(len(CASES), 38)
        for i, (text, exp) in enumerate(CASES, 1):
            with self.subTest(case=i, text=text):
                try:
                    b, days, budget, tr, issues, info = run(text)
                except ClarificationNeeded:
                    self.assertEqual(exp, "clarify"); continue
                except ValueError:
                    self.assertEqual(exp, "reject"); continue
                self.assertEqual(exp, "generate")
                self.assertEqual(b["trip_type"], "region")
                self.assertEqual(len(days), b["days"])          # 天数对齐
                self.assertEqual(len(tr["nights"]), b["days"])  # 逐晚住宿齐全
                self.assertGreater(budget["total"], 0)
                self.assertIn("transit_label", budget)          # 车辆口径分项
                for row in tr["days"]:                          # 超驾驶上限必告警
                    if row["total_minutes"] > tr["drive_limit_minutes"]:
                        self.assertTrue(any("驾驶" in x and "超上限" in x
                                            for x in issues_mod.texts(issues)))
                plan, src = express_region(b, days, budget, tr, info)
                self.assertIn("第1天", plan)
                self.assertIn(review_region(b, days, budget, issues, plan)["verdict"],
                              ("通过", "有问题", "FAIL"))

    def test_loop_closed_and_altitude_warn(self):
        b, days, budget, tr, issues, info = run("自驾川西5天2人预算6000")
        self.assertTrue(info["loop"])
        self.assertTrue(any("睡高爬升" in x for x in issues_mod.texts(issues)))
        self.assertEqual(budget["transit_label"], "油费+过路费")

    def test_charter_and_group_budget_labels(self):
        _, _, budget, _, _, _ = run("川西5天2人，不想开车，包车多少钱")
        self.assertEqual(budget["transit_label"], "包车费")
        b, _, budget, _, _, _ = run("川西跟团5天2人预算4000")
        self.assertIn("团费", budget["transit_label"])
        self.assertTrue(any("跟团" in w for w in b["warnings"]))

    def test_must_nodes_tradeoff_explicit(self):
        b, days, *_ = run("川西5天必去稻城亚丁和色达")
        flat = " ".join(d[0] for d in days)
        self.assertIn("稻城亚丁", flat)
        self.assertTrue(any("色达" in w and "取舍" in w for w in b["warnings"]))

    def test_avoid_nodes_not_slept(self):
        b, days, budget, tr, issues, info = run("云南6天避开大理丽江人多的地方，想去小众的")
        sleeps = [n["sleep_at"] for n in tr["nights"][:-1]]  # 末晚丽江为返程点
        self.assertNotIn("大理", sleeps)
        self.assertNotIn("丽江", sleeps)

    def test_season_and_public_warnings(self):
        b, *_ = run("冬天自驾川西5天，1月出发")
        self.assertTrue(any("冰雪" in w for w in b["warnings"]))
        b, *_ = run("7月雨季去川西5天")
        self.assertTrue(any("塌方" in w for w in b["warnings"]))
        b, *_ = run("川西5天，坐大巴自由行")
        self.assertTrue(any("班次" in w for w in b["warnings"]))

    def test_over_budget_honest(self):
        _, _, budget, _, issues, _ = run("新疆10天2人预算3000")
        self.assertGreater(budget["over"], 0)
        self.assertTrue(any("超预算" in x for x in issues_mod.texts(issues)))

    def test_from_city_not_destination(self):
        b, *_ = run("从成都出发去川西5天2人")
        self.assertEqual(b["destination"], "川西")
        self.assertEqual(b["from_city"], "成都")

    def test_api_region_flow(self):
        import json, os, subprocess, time, urllib.request
        env = dict(os.environ, PORT="18096")
        proc = subprocess.Popen([sys.executable, "main.py"], cwd=str(Path(__file__).resolve().parent.parent),
                                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            base = "http://127.0.0.1:18096"
            for _ in range(50):
                try:
                    urllib.request.urlopen(base + "/health", timeout=2); break
                except Exception:
                    time.sleep(0.2)
            req = urllib.request.Request(base + "/api/plan",
                data=json.dumps({"text": "自驾川西5天2人预算6000"}).encode(),
                headers={"Content-Type": "application/json"})
            tid = json.loads(urllib.request.urlopen(req, timeout=10).read())["task_id"]
            d = {}
            for _ in range(50):
                d = json.loads(urllib.request.urlopen(f"{base}/api/plan/{tid}", timeout=5).read())
                if d["status"] in ("done", "failed"):
                    break
                time.sleep(0.1)
            self.assertEqual(d["status"], "done")
            self.assertEqual(d["skeleton"]["trip_type"], "region")
            self.assertEqual(len(d["skeleton"]["days"]), 5)
            self.assertIn("川西", d["plan"])
        finally:
            proc.terminate()

if __name__ == "__main__":
    unittest.main()
