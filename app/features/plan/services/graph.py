"""业务层编排（graph）：LangGraph 状态图 + 条件边（校验 → 修复循环）+ run_task。

图结构：
               ┌────────── 区域游 ──────────┐
 START → recall ┤                            ├→ render → END
               └─ propose → verify ─┬─ 有问题且次数<MAX → propose（修复）
                                    └─ 通过 / 次数用完 ──→ render
"""
import time
import traceback
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from app.core.logging_setup import emit_log
from .. import repository
from ..models import has_fatal, texts
from . import nodes

MAX_ATTEMPTS = 3   # 最多排 3 次：首版 + 2 轮修复


class PlanState(TypedDict, total=False):
    """图状态：task 是任务对象引用（节点往它写产物与事件，SSE 读它）。"""
    task_id: str
    text: str
    brief: dict
    pois: list
    by_pid: dict
    plan: dict
    issues: list
    attempts: int
    route_info: dict
    plan_source: str
    text_out: str
    task: dict


def _after_recall(state):
    """区域游直接渲染；城市游去排程。"""
    return "render" if state["brief"]["trip_type"] == "region" else "propose"


def _after_verify(state):
    """有问题且还有次数 → 回去修；通过或次数用完 → 渲染。"""
    if state.get("issues") and int(state.get("attempts") or 0) < MAX_ATTEMPTS:
        return "propose"
    return "render"


def build_graph():
    """组装并编译 LangGraph。"""
    g = StateGraph(PlanState)
    g.add_node("recall", nodes.recall_node)
    g.add_node("propose", nodes.propose_node)
    g.add_node("verify", nodes.verify_node)
    g.add_node("render", nodes.render_node)
    g.add_edge(START, "recall")
    g.add_conditional_edges("recall", _after_recall, {"propose": "propose", "render": "render"})
    g.add_edge("propose", "verify")
    g.add_conditional_edges("verify", _after_verify, {"propose": "propose", "render": "render"})
    g.add_edge("render", END)
    return g.compile()


GRAPH = build_graph()


def run_task(task_id):
    """后台线程入口：取任务 → 跑图 → 写 done/failed → 记完成时间（给 TaskStore 清理用）。"""
    task = repository.tasks.get(task_id)
    if not task:
        return
    brief = task["brief"]
    task["_t0"] = time.time()

    def log(stage, **kw):
        rec = {"trace_id": task_id, "stage": stage, "ts": round(time.time() - task["_t0"], 3), **kw}
        task["events"].append(rec)
        emit_log(rec)

    state = {"task_id": task_id, "text": brief.get("text") or "", "brief": brief,
             "task": task, "attempts": 0, "issues": []}
    try:
        out = GRAPH.invoke(state)
        final_issues = out.get("issues") or []
        if not out.get("plan"):
            task["status"] = "failed"
            task["error"] = "未产出方案"
            log("failed", error="未产出方案")
        elif has_fatal(final_issues):
            task["status"] = "failed"
            task["error"] = "校验FAIL：" + "；".join(texts(final_issues)[:2])
            log("failed", error=task["error"])
        else:
            task["status"] = "done"
            task["total_seconds"] = round(time.time() - task["_t0"], 3)
            log("done", total_seconds=task["total_seconds"], attempts=out.get("attempts"))
    except Exception as e:
        task["status"] = "failed"
        task["error"] = str(e)
        log("failed", error=str(e), traceback=traceback.format_exc())
    finally:
        task["_finished_at"] = time.time()
