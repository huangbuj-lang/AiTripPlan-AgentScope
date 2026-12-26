"""接口层：FastAPI 路由、任务编排、SSE 进度、请求日志。"""
import asyncio, json, os, threading, time, traceback, uuid
from collections import defaultdict

from shared import config  # 先加载配置（注入 vendor 路径）再导入 fastapi
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
from .brief import normalize_brief
from .frontend import HTML
from .llm import express, review
from shared.logging_setup import emit_log
from .models import ClarificationNeeded, has_fatal
from .planner import build_skeleton, compute_transport, validate
from .recall import recall
from .region import build_region, express_region, review_region

app = FastAPI(title="智能旅行规划·轻量版")

# ---- 任务表：带 TTL 与上限，防内存只增不减（见 _prune_tasks） ----
TASKS = {}
TASK_TTL = 3600            # 已完成任务保留 1 小时（够前端轮询/回看）
MAX_TASKS = 200            # 最多 200 个，超了先淘汰最老的已完成任务

# ---- 保护：可选 token + 按 IP 限流（公网无保护会被人扫掉高德/DeepSeek 额度） ----
PLAN_API_TOKEN = os.getenv("PLAN_API_TOKEN", "")                 # 设了才校验；不设=本地默认不校验
PLAN_RATE_LIMIT = int(os.getenv("PLAN_RATE_LIMIT", "300") or 0)  # 每 IP 每小时最多提交数；0=不限
_RATE = defaultdict(list)   # ip -> [提交时间戳]


def _prune_tasks(now=None):
    """清掉过期的已完成任务，并把任务数压到上限内。"""
    now = now or time.time()
    for k, t in list(TASKS.items()):
        done_at = t.get("_finished_at")
        if done_at and now - done_at > TASK_TTL:
            TASKS.pop(k, None)
    if len(TASKS) > MAX_TASKS:
        finished = sorted((k for k, t in TASKS.items() if t.get("_finished_at")),
                          key=lambda k: TASKS[k]["_finished_at"])
        for k in finished[: len(TASKS) - MAX_TASKS]:
            TASKS.pop(k, None)


def _rate_ok(ip):
    """按 IP 的滑动窗口限流（1 小时）；返回 True=放行。"""
    if PLAN_RATE_LIMIT <= 0:
        return True
    now = time.time()
    hits = [t for t in _RATE[ip] if now - t < 3600]
    if len(hits) >= PLAN_RATE_LIMIT:
        _RATE[ip] = hits
        return False
    hits.append(now)
    _RATE[ip] = hits
    return True


def _authorized(request):
    """配了 PLAN_API_TOKEN 就要求 X-Api-Token 请求头或 ?token= 一致。"""
    if not PLAN_API_TOKEN:
        return True
    given = request.headers.get("x-api-token") or request.query_params.get("token") or ""
    return given == PLAN_API_TOKEN


@app.middleware("http")
async def request_log(request: Request, call_next):
    t0 = time.time()
    try:
        resp = await call_next(request)
    except Exception as e:
        emit_log({"stage": "http_error", "method": request.method, "path": request.url.path,
                  "error": str(e), "traceback": traceback.format_exc()})
        raise
    emit_log({"stage": "http", "method": request.method, "path": request.url.path,
              "status": resp.status_code, "seconds": round(time.time() - t0, 3)})
    return resp


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    emit_log({"stage": "unhandled", "method": request.method, "path": request.url.path,
              "error": str(exc), "traceback": traceback.format_exc()})
    return JSONResponse({"error": f"服务器内部错误：{exc}"}, status_code=500)


def run_task(task_id, brief):
    t = TASKS[task_id]; t0 = time.time()
    def log(stage, **kw):
        rec = {"trace_id": task_id, "stage": stage, "ts": round(time.time() - t0, 3), **kw}
        t["events"].append(rec)
        emit_log(rec)
    try:
        t["status"] = "recalling"; log("brief", brief=brief)
        if brief.get("trip_type") == "region":
            days, budget, transport, issues, route_info = build_region(brief)
            t["data_source"] = "amap" if transport["source"] == "amap" else "region-seed"
            t["skeleton"] = {"days": days, "budget": budget, "transport": transport,
                             "trip_type": "region", "route": route_info}
            log("recall", source=t["data_source"], route=route_info["route_name"],
                total_km=route_info["total_km"])
        else:
            pois, src = recall(brief, log); t["data_source"] = src
            days, budget = build_skeleton(brief, pois)
            transport = compute_transport(days, brief)  # 有Key调高德驾车（并发+缓存），否则估算
            issues = validate(brief, days, budget, transport)
            route_info = None
            t["skeleton"] = {"days": [[p["name"] for p in d] for d in days], "budget": budget,
                             "transport": transport, "trip_type": "city"}
        t["skeleton_seconds"] = round(time.time() - t0, 3)
        t["status"] = "skeleton_ready"
        log("skeleton", seconds=t["skeleton_seconds"], issues=issues,
            transport_source=transport["source"], transport_minutes=transport["total_minutes"])
        if has_fatal(issues):   # 致命问题（空壳行程）不交付；不再靠字符串位置判断
            t["status"] = "failed"; t["error"] = "校验FAIL：空壳行程不交付"; log("failed"); return
        t["status"] = "expressing"
        if brief.get("trip_type") == "region":
            plan, esrc = express_region(brief, days, budget, transport, route_info)
            t["plan"] = plan; t["express_source"] = esrc; log("express", source=esrc)
            t["review"] = review_region(brief, days, budget, issues, plan)
        else:
            plan, esrc = express(brief, days, budget, transport)
            t["plan"] = plan; t["express_source"] = esrc; log("express", source=esrc)
            t["review"] = review(brief, days, budget, issues, plan)
        log("review", source=(t["review"] or {}).get("source"))
        t["status"] = "done"; t["total_seconds"] = round(time.time() - t0, 3)
        log("done", total_seconds=t["total_seconds"], skeleton_seconds=t.get("skeleton_seconds"))
    except Exception as e:
        t["status"] = "failed"; t["error"] = str(e)
        log("failed", error=str(e), traceback=traceback.format_exc())
    finally:
        t["_finished_at"] = time.time()   # 给 _prune_tasks 用（完成时间）


@app.get("/health")
def health():
    return {"ok": True, "amap": bool(config.AMAP_KEY), "deepseek": bool(config.DEEPSEEK_KEY),
            "mode": "live" if config.AMAP_KEY else "sample-degraded",
            "transport": "amap-driving" if config.AMAP_KEY else "estimate"}


@app.post("/api/plan")
async def create_plan(request: Request):
    if not _authorized(request):
        return JSONResponse({"error": "未授权：缺少或错误的 X-Api-Token"}, status_code=401)
    ip = request.client.host if request.client else "-"
    if not _rate_ok(ip):
        return JSONResponse({"error": f"请求过于频繁：每 IP 每小时最多 {PLAN_RATE_LIMIT} 次"},
                            status_code=429)
    raw = await request.json()
    try:
        # normalize_brief 里有同步 LLM 调用：丢进线程池，避免堵住事件循环（实测能卡满整个服务）
        brief = await run_in_threadpool(normalize_brief, raw)
    except ClarificationNeeded as e:
        emit_log({"stage": "clarification", "questions": e.questions})
        return {"status": "needs_clarification", "questions": e.questions,
                "brief": e.brief, "assumptions": e.brief.get("assumptions", [])}
    except ValueError as e:
        emit_log({"stage": "brief_rejected", "error": str(e)})
        return JSONResponse({"error": str(e)}, status_code=400)
    _prune_tasks()
    task_id = uuid.uuid4().hex[:12]
    emit_log({"trace_id": task_id, "stage": "accepted", "brief": brief})
    TASKS[task_id] = {"task_id": task_id, "status": "pending", "brief": brief, "events": [],
                      "_created_at": time.time()}
    threading.Thread(target=run_task, args=(task_id, brief), daemon=True).start()
    return {"task_id": task_id, "brief": brief}


@app.get("/api/plan/{task_id}")
def get_plan(task_id: str):
    t = TASKS.get(task_id)
    if not t:
        return JSONResponse({"error": "任务不存在"}, status_code=404)
    return {k: v for k, v in t.items() if k != "events" and not k.startswith("_")}


@app.get("/api/plan/{task_id}/stream")
async def stream(task_id: str, request: Request):
    """SSE 进度流：异步生成器，支持断连退出与 10 秒心跳（防代理掐断长连接）。"""
    if task_id not in TASKS:
        return JSONResponse({"error": "任务不存在"}, status_code=404)

    async def gen():
        sent, idle = 0, 0.0
        while True:
            if await request.is_disconnected():   # 客户端断开就结束，不再空转
                break
            t = TASKS.get(task_id)
            if not t:
                break
            while sent < len(t["events"]):
                yield f"data: {json.dumps(t['events'][sent], ensure_ascii=False)}\n\n"
                sent += 1
                idle = 0.0
            if t["status"] in ("done", "failed"):
                yield f"data: {json.dumps({'stage': 'end', 'status': t['status']}, ensure_ascii=False)}\n\n"
                break
            await asyncio.sleep(0.2)     # 让出事件循环，别用 time.sleep 占线程
            idle += 0.2
            if idle >= 10:               # 心跳注释行，防止网关/代理 60s 掐断
                yield ": ping\n\n"
                idle = 0.0

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/", response_class=HTMLResponse)
def index():
    return HTML
