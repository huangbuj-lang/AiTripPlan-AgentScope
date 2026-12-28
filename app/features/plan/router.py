"""路由层（router）：只做 HTTP 入参 → 调业务 → 出参；不写业务规则。

端点：GET /health。
已下线：POST /api/plan、GET /api/plan/{task_id}、GET /api/plan/{task_id}/stream——
排程只走对话入口 POST /api/chat（内置环线也由对话入口 plan_start 直接返回骨架）。
"""
from fastapi import APIRouter

from app.core import config
from .schemas import HealthResponse

router = APIRouter()


@router.get("/health", response_model=HealthResponse)
def health():
    """健康检查：两个 Key 是否就绪、当前 live 还是示例降级模式。"""
    return {"ok": True, "amap": bool(config.AMAP_KEY), "deepseek": bool(config.DEEPSEEK_KEY),
            "mode": "live" if config.AMAP_KEY else "sample-degraded",
            "transport": "amap-driving" if config.AMAP_KEY else "estimate"}
