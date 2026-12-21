"""接口层：FastAPI 路由、任务编排、SSE 进度、请求日志。"""
import json, threading, time, traceback, uuid
from shared import config  # 先加载配置（注入 vendor 路径）再导入 fastapi
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from .brief import normalize_brief
from .frontend import HTML
from .llm import express, review
from shared.logging_setup import emit_log
from .models import ClarificationNeeded
from .planner import build_skeleton, compute_transport, validate
from .recall import recall
from .region import build_region, express_region, review_region

app = FastAPI(title="智能旅行规划·轻量版")
TASKS = {}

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
        if issues and "空壳" in issues[0]:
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

@app.get("/health")
def health():
    return {"ok": True, "amap": bool(config.AMAP_KEY), "deepseek": bool(config.DEEPSEEK_KEY),
            "mode": "live" if config.AMAP_KEY else "sample-degraded",
            "transport": "amap-driving" if config.AMAP_KEY else "estimate"}

@app.post("/api/plan")
async def create_plan(request: Request):
    raw = await request.json()
    try:
        brief = normalize_brief(raw)
    except ClarificationNeeded as e:
        emit_log({"stage": "clarification", "questions": e.questions})
        return {"status": "needs_clarification", "questions": e.questions,
                "brief": e.brief, "assumptions": e.brief.get("assumptions", [])}
    except ValueError as e:
        emit_log({"stage": "brief_rejected", "error": str(e)})
        return JSONResponse({"error": str(e)}, status_code=400)
    task_id = uuid.uuid4().hex[:12]
    emit_log({"trace_id": task_id, "stage": "accepted", "brief": brief})
    TASKS[task_id] = {"task_id": task_id, "status": "pending", "brief": brief, "events": []}
    threading.Thread(target=run_task, args=(task_id, brief), daemon=True).start()
    return {"task_id": task_id, "brief": brief}

@app.get("/api/plan/{task_id}")
def get_plan(task_id: str):
    t = TASKS.get(task_id)
    if not t:
        return JSONResponse({"error": "任务不存在"}, status_code=404)
    return {k: v for k, v in t.items() if k != "events"}

@app.get("/api/plan/{task_id}/stream")
def stream(task_id: str):
    if task_id not in TASKS:
        return JSONResponse({"error": "任务不存在"}, status_code=404)
    def gen():
        sent = 0
        while True:
            t = TASKS[task_id]
            while sent < len(t["events"]):
                yield f"data: {json.dumps(t['events'][sent], ensure_ascii=False)}\n\n"
                sent += 1
            if t["status"] in ("done", "failed"):
                yield f"data: {json.dumps({'stage':'end','status':t['status']}, ensure_ascii=False)}\n\n"
                break
            time.sleep(0.2)
    return StreamingResponse(gen(), media_type="text/event-stream")

@app.get("/", response_class=HTMLResponse)
def index():
    return HTML

