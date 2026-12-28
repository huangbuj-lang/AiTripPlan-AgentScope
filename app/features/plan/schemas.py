"""HTTP 入参/出参模型（Pydantic）。请求体里只有 text 要求字符串，其余值字段给 Any，
交给业务层归一化（"三天"/"平民价"这类），不在 HTTP 层直接 422。"""
from typing import Any

from pydantic import BaseModel, ConfigDict


class PlanRequest(BaseModel):
    """POST /api/plan 入参。"""
    model_config = ConfigDict(extra="allow")

    text: str | None = None
    destination: str | None = None
    days: Any = None
    people: Any = None
    budget: Any = None
    pace: str | None = None
    interests: Any = None
    avoid: Any = None
    must_see: Any = None
    popularity_pref: str | None = None
    transport_mode: str | None = None


class HealthResponse(BaseModel):
    """GET /health 出参。"""
    ok: bool
    amap: bool
    deepseek: bool
    mode: str
    transport: str


class ErrorResponse(BaseModel):
    """统一错误体（400/401/404/429/500）。"""
    error: str
