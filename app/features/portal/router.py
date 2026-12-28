"""门户功能：HTTP 路由（首页单页）。"""
from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from .data.page import PAGE

router = APIRouter(tags=["portal"])


@router.get("/", response_class=HTMLResponse)
def index():
    """返回产品单页（行程规划 + 智能助手）。"""
    return PAGE
