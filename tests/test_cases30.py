import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from shared import config
from services.workflow import llm, planner, recall
from services.workflow import brief as brief_mod
from services.workflow.models import ClarificationNeeded
from services.workflow.sample_data import SAMPLE
# 期望行为: generate / clarify / reject
CASES = [
 ("成都4天2人预算6000慢节奏，喜欢美食和老街","generate"),("三亚5天一家三口预算12000，孩子6岁，想玩海","generate"),
 ("西安3天1人预算2000，特种兵打卡历史景点","generate"),("三亚旅行，预算平民价，天数不确定","clarify"),
 ("想去成都玩","clarify"),("周末去杭州散散心","generate"),("带父母去北京，预算宽裕","clarify"),
 ("穷游重庆，越便宜越好","clarify"),("成都4天，想去冷门自然风景好的地方，不要商业街","generate"),
 ("杭州3天摄影之旅，想拍日出和老建筑，避开人多的地方","generate"),("三亚蜜月5天，浪漫安静，不要跟团感","generate"),
 ("西安美食之旅，只吃不逛景点","generate"),("成都带老人，腿脚不便，少走路多休息","generate"),
 ("亲子游北京，孩子3岁，要午睡","generate"),("三亚2天想玩遍所有景点预算1000","generate"),
 ("成都7天预算3000含住宿","generate"),("一天逛完北京所有著名景点","generate"),
 ("带老人又想特种兵打卡","clarify"),("下雨天成都3天，室内为主","generate"),
 ("凌晨到成都，晚上飞机走，4天","generate"),("自驾川西5天","generate"),
 ("出差顺便玩西安1天半","generate"),("不想去网红店，本地人去哪我去哪","clarify"),
 ("预算无上限，住最好的吃最好的","clarify"),("帮我规划旅行","clarify"),
 ("去火星旅行5天","reject"),("成都-3天预算-100","reject"),("asdfghjkl","reject"),
 ("成都成都成都成都","clarify"),("明天就出发去三亚，机票还没买","generate")]
class TestCases30(unittest.TestCase):
    def test_all(self):
        for i,(text,exp) in enumerate(CASES,1):
            with self.subTest(case=i):
                try:
                    b=brief_mod.normalize_brief({"text":text})
                except ClarificationNeeded:
                    self.assertEqual(exp,"clarify"); continue
                except ValueError:
                    self.assertEqual(exp,"reject"); continue
                self.assertEqual(exp,"generate")
                if b.get("trip_type")=="region":
                    from services.workflow.region import build_region
                    days,budget,tr,issues,info=build_region(b)
                    self.assertEqual(len(days),b["days"]); self.assertGreater(budget["total"],0)
                    continue
                pois,_=recall.recall(b,lambda *a,**k:None)
                days,budget=planner.build_skeleton(b,pois)
                names=[p["name"] for d in days for p in d]
                self.assertTrue(names); self.assertEqual(len(names),len(set(names)))
                self.assertGreater(budget["total"],0)
                if b["budget"]: self.assertEqual(budget["limit"],b["budget"])
    def test_budget_tier_and_assumptions(self):
        b=brief_mod.normalize_brief({"text":"周末去杭州散散心"})
        self.assertEqual(b["days"],2); self.assertTrue(b["assumptions"])
    def test_conflict_warning(self):
        with self.assertRaises(ClarificationNeeded) as cm:
            brief_mod.normalize_brief({"text":"带老人又想特种兵打卡"})
        self.assertTrue(any("冲突" in q for q in cm.exception.questions))
    def test_coastal_priority(self):
        b=brief_mod.normalize_brief({"text":"三亚5天一家三口预算12000，孩子6岁，想玩海"})
        days,_=planner.build_skeleton(b,SAMPLE["三亚"])
        tags=[t for d in days for p in d for t in p["tags"]]
        self.assertIn("海滨",tags)
if __name__=="__main__": unittest.main()
