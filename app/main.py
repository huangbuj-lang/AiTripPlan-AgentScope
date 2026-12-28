"""应用组装：创建 FastAPI、请求日志中间件、全局异常兜底、挂载各功能路由。"""
import time
import traceback

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.core.logging_setup import emit_log
from app.features.chat.router import router as chat_router
from app.features.evidence.router import router as evidence_router
from app.features.memory.router import router as memory_router
from app.features.plan.router import router as plan_router
from app.features.scope.router import router as scope_router
from app.features.portal.router import router as portal_router
from app.features.ticket.router import router as ticket_router
from app.features.trip.router import router as trip_router
from app.features.weather.router import router as weather_router


def create_app():
    """创建应用（测试可重复调用）。"""
    application = FastAPI(title="AiTripPlan 智能旅行助手")

    @application.middleware("http")
    async def request_log(request: Request, call_next):
        """每个请求记一条日志（方法/路径/状态码/耗时）。"""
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

    @application.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        """兜底：未处理异常统一 500 + JSON（堆栈只进日志）。"""
        emit_log({"stage": "unhandled", "method": request.method, "path": request.url.path,
                  "error": str(exc), "traceback": traceback.format_exc()})
        return JSONResponse({"error": f"服务器内部错误：{exc}"}, status_code=500)

    for r in (portal_router, plan_router, chat_router, weather_router, ticket_router, trip_router, memory_router, scope_router, evidence_router):
        application.include_router(r)
    return application


app = create_app()

__all__ = ["app", "create_app"]
