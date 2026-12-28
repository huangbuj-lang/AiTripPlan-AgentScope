"""范围功能：HTTP 路由（POST /api/scope）。"""
from fastapi import APIRouter

from .schemas import ScopeIn, ScopeOut
from .services import rank

router = APIRouter(tags=["scope"])


@router.post("/api/scope", response_model=ScopeOut)
def expand_scope(payload: ScopeIn):
    """把「周边几个省、当季好玩」展开成候选城市排名（含理由与数据依据）。"""
    r = rank.expand(payload.anchor, payload.days, payload.start_date, payload.end_date,
                    payload.interests, payload.keywords, payload.hop)
    return ScopeOut(**r)
