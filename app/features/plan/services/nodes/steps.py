"""LangGraph 节点（薄壳）：recall / propose / verify / render。"""
import time

from app.core.logging_setup import emit_log
from .. import rules
from ..rules import build_transport, city_budget, verify
from .planner import propose_plan
from .pool import build_pool, route_leg
from .region import build_region_plan
from .render import llm_text, template_text

# =====================================================================
# 6) LangGraph 节点
# =====================================================================
def _log(state, stage, **kw):
    """写一条进度事件到任务对象（SSE 读它）并打日志。"""
    task = state["task"]
    rec = {"trace_id": state["task_id"], "stage": stage,
           "ts": round(time.time() - task.get("_t0", time.time()), 3), **kw}
    task["events"].append(rec)
    emit_log(rec)


def recall_node(state):
    """阶段 1：区域游直接出环线骨架；城市游 → 高德候选池。"""
    brief = state["brief"]
    task = state["task"]
    task["status"] = "recalling"
    if brief["trip_type"] == "region":
        plan, by_pid, info = build_region_plan(brief)
        task["data_source"] = "region-seed"
        _log(state, "recall", source="region-seed", route=info["route_name"], total_km=info["total_km"])
        return {"plan": plan, "by_pid": by_pid, "route_info": info, "pois": []}
    pois, by_pid, src = build_pool(brief)
    task["data_source"] = src
    _log(state, "recall", source=src, pois=len(pois))
    return {"pois": pois, "by_pid": by_pid, "route_info": None}


def propose_node(state):
    """阶段 2：LLM 排程（或修复），失败回退规则排程。"""
    brief, pois, by_pid = state["brief"], state.get("pois") or [], state["by_pid"]
    prev = state.get("plan") if state.get("issues") else None
    plan, source, err = propose_plan(brief, pois, by_pid, prev, brief.get("issues_text") if prev else None)
    attempts = int(state.get("attempts") or 0) + 1
    state["task"]["status"] = "proposing"
    _log(state, "propose", attempt=attempts, source=source, error=err or None)
    return {"plan": plan, "attempts": attempts, "plan_source": source}


def verify_node(state):
    """阶段 3：硬约束校验（规则裁决）。"""
    brief, plan, by_pid = state["brief"], state.get("plan"), state["by_pid"]
    issues = verify(brief, plan, by_pid)
    brief["issues_text"] = [i["text"] for i in issues]
    _log(state, "verify", attempt=state.get("attempts"), issues=brief["issues_text"])
    return {"issues": issues}


def render_node(state):
    """阶段 4：真实车程骨架 + 预算 + 文案 + 评审 → done。"""
    brief, plan, by_pid = state["brief"], state.get("plan") or {"days": []}, state["by_pid"]
    task = state["task"]
    issues = state.get("issues") or []
    mode = brief.get("transport_mode") or "driving"          # 出行方式：driving 走高德驾车，transit/walking 按对应时速估算
    route_fn = lambda a, b: route_leg(a, b, mode)
    if brief["trip_type"] == "region":
        transport = build_transport(brief, plan, by_pid, route_fn)
        budget = {"tier": brief.get("budget_tier"), "total": 0, "contingency": 0, "over": 0, "detail": {}, "downgraded": []}
    else:
        transport = build_transport(brief, plan, by_pid, route_fn)
        budget = city_budget(brief, plan, by_pid)
        issues = issues + rules.budget_issue(budget)
        task["skeleton_seconds"] = round(time.time() - task.get("_t0", time.time()), 3)
    outline = template_text(brief, plan, by_pid, state.get("route_info"))
    text = llm_text(brief, outline)
    task["skeleton"] = {"days": [[by_pid[s["pid"]]["name"] for s in d.get("stops") or [] if s.get("pid") in by_pid]
                                  for d in plan.get("days") or []],
                        "budget": budget, "transport": transport, "trip_type": brief["trip_type"],
                        "route": state.get("route_info")}
    task["plan"] = text or outline
    task["express_source"] = "deepseek" if text else "template"
    task["review"] = {"source": "rule", "issues": [i["text"] for i in issues],
                      "verdict": "FAIL" if any(i.get("fatal") for i in issues) else ("有问题" if issues else "通过")}
    _log(state, "express", source=task["express_source"], transport=transport["source"],
         budget_total=budget["total"], issues=[i["text"] for i in issues])
    return {"text_out": task["plan"]}
