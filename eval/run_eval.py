"""对话评测：并发打 POST /api/chat，按 工具/关键词/耗时 判通过。

用法：python eval/run_eval.py [base_url] [cases] [results] [workers]
并发是安全的：服务端每个请求各自 new 一个 PlanSession（需求/候选池/方案互不共享）；
但不能开太大——高德个人 Key QPS≈3、DeepSeek 也有并发限制，默认 4 个 worker 是实测不踩限流的档位。
"""
import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8100"
CASES = sys.argv[2] if len(sys.argv) > 2 else "cases.json"
RESULTS = sys.argv[3] if len(sys.argv) > 3 else "results.json"
WORKERS = int(sys.argv[4]) if len(sys.argv) > 4 else 4


def chat(msg, timeout=300):
    """发一条消息 → (耗时, tools_used, reply)。"""
    req = urllib.request.Request(BASE + "/api/chat", data=json.dumps({"message": msg}).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read().decode())
    return round(time.time() - t0, 1), d.get("tools_used") or [], d.get("reply") or ""


def judge(c, secs, tools, reply):
    """判一条：工具命中 + 关键词命中 + 不超时。"""
    ok_t = (not c.get("tools_any")) or any(t in tools for t in c["tools_any"])
    # 关键词比对去掉空白（“第 1 天” 与 “第1天” 视为同一条，别因空格判死）
    flat = lambda x: "".join(str(x).split())
    ok_r = any(flat(k) in flat(reply) for k in c.get("reply_any", [])) if c.get("reply_any") else True
    ok_s = secs <= c.get("max_s", 120)
    return ok_t and ok_r and ok_s, {"tool": ok_t, "reply": ok_r, "speed": ok_s}


def run_one(c):
    """跑一条用例（可并发）：异常也记成一条失败结果，不影响其他用例。"""
    try:
        secs, tools, reply = chat(c["q"])
        ok, why = judge(c, secs, tools, reply)
        detail = reply[:120].replace("\n", " ")
    except Exception as e:
        secs, tools, ok, why, detail = -1, [], False, str(e)[:60], ""
    return {"id": c["id"], "q": c["q"], "secs": secs, "tools": tools, "ok": ok, "why": why, "reply": detail}


def main():
    """并发跑全部用例（默认 4 并发）→ 按原始顺序打印 + 汇总。"""
    cases = json.load(open(os.path.join(HERE, CASES), encoding="utf-8"))
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        rows = list(ex.map(run_one, cases))
    for r in rows:
        print(f"{'PASS' if r['ok'] else 'FAIL'} {r['id']} {r['secs']}s {r['tools']} {r['why']} | {r['reply']}")
    passed = sum(1 for r in rows if r["ok"])
    print(f"\n通过 {passed}/{len(cases)}；并发 {WORKERS}；总耗时 {round(time.time() - t0, 1)}s")
    json.dump(rows, open(os.path.join(HERE, RESULTS), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
